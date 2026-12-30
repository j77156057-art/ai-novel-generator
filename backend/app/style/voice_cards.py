# -*- coding: utf-8 -*-
"""人物声纹卡：参考书里每个主要角色「怎么说话」。

## 它解决什么

现有规则卡讲的是「怎么写」（句长/对白/场景），讲不了「**这个人**怎么说话」。
参考书的人物声音是分层结构里被挡掉的一层（`CHARACTER_VOICE_DIMENSION` 含
参考书人名，进动态块会泄漏），于是生成时人物对白容易千人一面。

声纹卡把这一层补回来，但**只借说话方式**：

- 存：每个角色的 5–8 条原台词 + 说话习惯（自称/句长/语气/口头禅）；
- 用：按项目人物的性别/年龄/身份映射到参考角色，渲染时把参考人名换成
  项目人名，含未映射专名的台词直接丢掉。

## 台词确定性抽取，LLM 只做标注

台词归属在参考书里是**可正则**的（`X说：“…”` / `“…”X说`）。用 jieba 的
`nr` 词性 + 归属句前缀 + 句内最近主语，三本书实测能稳定抽到主要角色：
云边 刘十三 238 句 / 程霜 128 / 王莺莺 64；青梅 陈白 1697 / 林婉秋 607；
你凭什么 陈路 691 / 梁芷柔 428。

LLM 只做三件事：标性别/年龄段/身份、写一句说话习惯、从候选台词里挑 2 句
语气样本。台词本身仍由确定性抽取，模型改不了；没有 provider 或调用失败时，
属性退回代词窗口 + 台词年龄线索，习惯退回自称/句长/问句比例/重复 n-gram。

## 泄漏防线

1. 渲染前把已映射的参考人名替换成项目人名；
2. 台词里若还剩**未映射**的参考人名/地名/专名，整条丢掉；
3. 台词长度上限 28 字，超过的多半在讲情节；
4. 习惯描述只写「自称/句长/语气」，不写人名与剧情。

任何一步失败都返回空串：声纹卡是增强，不能阻断生成。
"""
from __future__ import annotations

import bisect
import hashlib
import json
import logging
import os
import re
import statistics
from collections import Counter, defaultdict

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import KgEntity, NovelChunk, Project, StyleVoiceCard
from app.style.story_map import _LOCATION_WORDS, _SURNAMES, _merge_group

logger = logging.getLogger(__name__)

#: A/B 对照开关：设 1 时整块不注入（提示词与加声纹卡之前逐字节一致）。
DISABLE_ENV = "DISABLE_VOICE_CARDS"

#: 卡 id 前缀：与规则卡（ind_/manual_/哈希）区分，重建时互不覆盖。
CARD_PREFIX = "voice_"

#: 参考书少于这么多字就不建卡（空语料/残卷没有抽声纹的价值）。
MIN_NOVEL_CHARS = 200

#: 每本书最多留几个角色（主要角色通常 3–6 个，留 8 个给配角）。
MAX_CARDS_PER_NOVEL = 8

#: 每个角色至少要有几句台词才值得建卡。
MIN_LINES_PER_CARD = 5

#: 每张卡存几句原台词（用户口径：5–8 条）。
MAX_LINES_PER_CARD = 8

#: 渲染时每个角色最多给几句语气样本（存得多、给得少，省提示词）。
MAX_SAMPLES_PER_CHARACTER = 2

#: 声纹块总字数上限。
MAX_BLOCK_CHARS = 900

#: 台词样本长度上限：超过这个长度多半在讲情节，不是「说话方式」。
MAX_SAMPLE_CHARS = 28

#: 归属动词。长词必须在前（「说道」先于「说」）。
_SPEECH_VERBS = (
    "说道|问道|答道|笑道|叹道|低声道|沉声道|冷声道|怒道|喝道|喊道|"
    "说|道|问|答|喊|叫|嘟囔|嘀咕|骂|笑"
)

#: 前置归属：`X（+状语）说：“…”`。冒号可省（`他说“…”`）。
_FRONT_RE = re.compile(
    r"(?P<prefix>[^\s，。！？：；、“”]{0,16})(?P<verb>" + _SPEECH_VERBS + r")[：:]?\s*"
    r"[“「『](?P<line>[^”」』]{1,80})[”」』]"
)

#: 后置归属：`“…”X说。`。
_BACK_RE = re.compile(
    r"[“「『](?P<line>[^”」』]{1,80})[”」』][。！？]?\s*"
    r"(?P<speaker>[\u4e00-\u9fa5]{2,4})(?P<verb>" + _SPEECH_VERBS + r")[。！？]"
)

#: 归属动词前的状语。抽说话人前先剥掉，否则「陈白柔声说」会被认成「柔声」。
_ADVERBS = (
    "忍不住", "不由自主", "下意识", "沉默片刻", "过了一会儿", "片刻后",
    "顿了顿", "想了想", "愣了愣", "怔了怔", "叹了口气", "点点头", "摇摇头",
    "轻声", "小声", "大声", "柔声", "低声", "沉声", "冷声", "温声", "淡声",
    "淡淡", "认真", "好奇", "轻笑", "微笑", "坏笑", "笑着", "哭着", "垂眸",
    "挑眉", "皱眉", "点头", "摇头", "叹气", "半晌", "终于", "忽然", "突然",
    "连忙", "赶紧", "继续", "开口", "接着", "随后", "然后", "这时", "此时",
    "才", "又", "也", "便", "就", "忙", "地", "的", "着", "了",
)

#: 明确不是人名的词（情绪/动作/语气/泛称）。这些词即使高频也不建卡。
_STOP_NAMES = set(
    "什么 自己 我们 你们 他们 她们 大家 一个 没有 就是 还是 因为 所以 如果 "
    "时候 现在 已经 知道 觉得 看着 说道 问道 笑道 声音 女孩 男生 女生 "
    "妈妈 爸爸 母亲 父亲 爷爷 奶奶 同学 朋友 医生 护士 老板 经理 "
    "浅笑 微笑 轻笑 坏笑 冷笑 安静 谢谢 明白 闻言 沉默 认真 好奇 无奈 疑惑 "
    "解释 起身 补充 嘟囔 玩笑 委屈 淡然 轻轻 继续 只能 还是 一声 小姐 "
    "缓缓 沉吟 打字 表情 好意思 结巴巴 字一顿 冷冰冰 本正经 支支吾吾 "
    "一劳永逸 愿赌服输 何方神圣 盖世英雄 车水马龙 楚楚可怜 爸爸妈妈 "
    "三姑六婆 平竖直 通知书 马克笔 卡布奇诺 保时捷 西瓜汁 幼儿园 西红柿 "
    "凡尔赛 杰尼龟 木止木 大小姐 学姐 老太太 小女孩 民警 有人 巴巴 齐齐 "
    "严肃 师傅 连忙喊 若蚊吟 秦始皇 支吾吾".split()
)

#: 角色词：不是人名，但可以当「声纹原型」用（外婆/老师/经理…）。
_ROLE_WORDS = set(
    "外婆 奶奶 爷爷 姥爷 妈妈 爸爸 母亲 父亲 姐姐 妹妹 哥哥 弟弟 老师 老板 "
    "经理 医生 护士 警察 司机 店员 同学 朋友 学姐 学长 班长 主任 阿姨 叔叔 "
    "嫂子 婶婶 师傅 老太 老太太".split()
)

#: 角色词后缀：`侯经理`、`罗老师` 这类「姓 + 身份」也保留。
_ROLE_SUFFIXES = ("经理", "老师", "医生", "护士", "老板", "警察", "司机", "主任")

#: 人名里几乎不会出现的字（虚词/身体/动作/代词）。出现即判为句子碎片。
_BAD_CHARS = set(
    "的了着过说道问答笑哭声口脸眼耳嘴手脚头边角气心想看听站坐走跑来去上下出进回起开关拿放"
    "又也都就才便再还却而但因为所以和与跟同向从到对把被让给在有无个这那什么谁哪里外中内前后左右旁"
    "很太更最只不没是我你他她它们老太小女男喊叫骂嘟囔嘀咕"
)

#: 常见名词后缀：`段时间`/`宿舍楼`/`银行卡`/`安全带` 这类不是人名。
_NOUN_SUFFIXES = (
    "时间", "时候", "地方", "东西", "事情", "样子", "感觉", "声音", "眼睛",
    "目光", "表情", "语气", "动作", "身体", "世界", "生活", "宿舍", "学校",
    "公司", "医院", "银行", "车站", "教室", "办公室", "楼", "卡", "带", "机",
    "车", "店", "票", "钱", "书", "本", "子", "儿", "头", "面", "饭", "菜",
    "水", "酒", "茶", "烟", "糖", "药", "碗", "锅", "柜", "箱", "袋", "瓶",
    "罐", "盒", "椅", "桌", "床", "灯", "伞", "衣", "鞋", "帽", "作文", "作业",
)

#: 人名后面跟这些动词，说明它被当作「人」在叙述（而不是形容词/副词）。
_ACTION_VERBS = (
    "说", "道", "问", "答", "看", "走", "站", "坐", "笑", "点", "摇", "皱",
    "抬", "低", "转", "伸", "摆", "想", "愣", "怔", "咬", "叹", "拿", "放",
    "推", "拉", "开", "关", "穿", "脱", "吃", "喝", "睡", "醒", "跑", "停",
    "回", "进", "出", "上", "下", "抱", "拍", "摸",
)

#: 自称候选。只收「有辨识度」的，`我` 兜底。
_SELF_REFS = ("我", "俺", "咱", "老子", "本座", "本少爷", "本小姐", "在下", "本人", "小的")

#: 口头禅 n-gram 的停用词（高频虚词，不是个人习惯）。
_TIC_STOP = set(
    "什么 怎么 这个 那个 一个 没有 就是 还是 因为 所以 如果 可是 但是 然后 "
    "已经 现在 时候 知道 觉得 可以 可能 应该 我们 你们 他们 她们 自己 一样 "
    "一起 一直 一定 不是 不会 不能 不要 只是 还有 都是 于是 就是 这样 那样 "
    "这里 那里 什么 怎么 多少 为什么".split()
)

#: 句末语气词。
_PARTICLES = "啊吧呢嘛呗哦呀哈咯喽嘞"

#: 强身份词：映射打分时才算「身份对上了」。`朋友/同学/邻居` 太泛，只算弱信号。
_STRONG_ROLE_WORDS = set(
    "外婆 奶奶 爷爷 姥爷 妈妈 爸爸 母亲 父亲 姐姐 妹妹 哥哥 弟弟 老师 老板 "
    "经理 医生 护士 警察 司机 店员 学姐 学长 班长 主任 阿姨 叔叔 嫂子 婶婶 "
    "师傅 老太 老太太 主角 男主 女主 长辈 孩子 配角".split()
)

#: 项目人物身份关键词（用于映射打分）。
_ROLE_KEYWORDS = (
    "主角", "男主", "女主", "主人公", "外婆", "奶奶", "爷爷", "姥爷", "妈妈",
    "爸爸", "母亲", "父亲", "老师", "老板", "经理", "医生", "护士", "警察",
    "司机", "店员", "同学", "朋友", "邻居", "同事", "学长", "学姐", "班长",
    "主任", "阿姨", "叔叔", "孩子", "少年", "少女", "长辈", "配角",
)


# --------------------------------------------------------------------------- #
# 文本与候选
# --------------------------------------------------------------------------- #

def _load_novel_text(db: Session, novel_id: int) -> tuple[str, list[tuple[int, int, int]]]:
    """按章拼参考书正文，并返回每章在全文里的 `(start, end, chapter_no)`。

    章节区间用来给台词标章号：主角小时候的台词和成年后的台词不是同一种
    声纹，选样本时优先靠后的章节。
    """
    rows = db.scalars(
        select(NovelChunk)
        .where(NovelChunk.novel_id == novel_id)
        .order_by(NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.id)
    ).all()
    by_chapter: dict[int, list[NovelChunk]] = defaultdict(list)
    for row in rows:
        by_chapter[int(row.chapter_no or 0)].append(row)

    parts: list[str] = []
    spans: list[tuple[int, int, int]] = []
    cursor = 0
    for chapter_no in sorted(by_chapter):
        body = _merge_group(by_chapter[chapter_no])
        if not body:
            continue
        if parts:
            parts.append("\n")
            cursor += 1
        start = cursor
        parts.append(body)
        cursor += len(body)
        spans.append((start, cursor, chapter_no))
    return "".join(parts), spans


def _chapter_at(spans: list[tuple[int, int, int]], pos: int) -> int:
    if not spans:
        return 0
    starts = [item[0] for item in spans]
    index = bisect.bisect_right(starts, pos) - 1
    return spans[max(0, index)][2]


def _strip_adverbs(prefix: str) -> str:
    """剥掉归属动词前的状语，留下说话人。"""
    text = prefix
    for _ in range(6):
        before = text
        for adverb in _ADVERBS:
            if text.endswith(adverb):
                text = text[: -len(adverb)]
                break
        if text == before:
            break
    return text


def _shape_ok(name: str) -> bool:
    """字形关：2–3 个汉字、不含虚词/身体/动作字、不是常见名词。"""
    if not (2 <= len(name) <= 3):
        return False
    if re.fullmatch(r"[\u4e00-\u9fa5]+", name) is None:
        return False
    # 角色词优先：「外婆」含方向字「外」、「老太太」含「老/太」，
    # 按字形关会被误杀，但它们正是要建卡的声纹原型。
    if name in _ROLE_WORDS:
        return True
    if name in _STOP_NAMES:
        return False
    if any(ch in _BAD_CHARS for ch in name):
        return False
    if any(name.endswith(suffix) for suffix in _NOUN_SUFFIXES):
        return False
    return True


def _subject_hits(text: str, name: str, limit: int = 80) -> int:
    """名字后面 0–4 字内出现动作动词的次数（判断它是不是「人」）。"""
    hits = 0
    checked = 0
    pos = text.find(name)
    while pos != -1 and checked < limit:
        tail = text[pos + len(name): pos + len(name) + 4]
        if any(verb in tail for verb in _ACTION_VERBS):
            hits += 1
        checked += 1
        pos = text.find(name, pos + len(name))
    return hits


def _collect_candidates(text: str) -> tuple[Counter, Counter]:
    """两路候选：归属句前缀 + jieba 人名（nr）。"""
    prefix_counts: Counter = Counter()
    for match in _FRONT_RE.finditer(text):
        core = _strip_adverbs(match.group("prefix"))
        for size in (3, 2):
            name = core[-size:]
            if _shape_ok(name):
                prefix_counts[name] += 1

    nr_counts: Counter = Counter()
    try:
        import jieba.posseg as pseg

        for word, flag in pseg.cut(text):
            if flag.startswith("nr") and 2 <= len(word) <= 4 and _shape_ok(word):
                nr_counts[word] += 1
    except Exception as exc:  # noqa: BLE001 —— 分词不可用时只用前缀候选
        logger.warning("声纹卡分词失败，退回前缀候选: %s", exc)

    counts = prefix_counts + nr_counts
    return counts, nr_counts


def _keep_candidates(text: str, counts: Counter, nr_counts: Counter) -> Counter:
    """过滤候选：必须像人名，且至少两次被当作「人」在叙述。"""
    kept: Counter = Counter()
    for name, hits in counts.items():
        if hits < 3:
            continue
        if text.count(name) < 5:
            continue
        is_nr = nr_counts.get(name, 0) >= 3
        is_surname = name[0] in _SURNAMES
        is_role = name in _ROLE_WORDS or any(
            name.endswith(suffix) for suffix in _ROLE_SUFFIXES
        )
        is_reduplicated = len(name) == 2 and name[0] == name[1]
        if not (is_nr or is_surname or is_role or is_reduplicated):
            if hits < 20:
                continue
        # 只靠姓氏进来的词要求更多证据：「严肃」这种形容词 hits 只有 4。
        if not (is_nr or is_role or is_reduplicated) and hits < 5:
            continue
        if _subject_hits(text, name) < 2:
            continue
        kept[name] = hits
    return kept


def _canonicalize(counts: Counter) -> tuple[dict[str, str], Counter]:
    """别名归并：`十三`→`刘十三`、`莺莺`→`王莺莺`、`婉秋`→`林婉秋`。

    规则：同组里取「最长且计数不低」的名字作 canonical；短名计数远高于
    长名时（`陈白` 16513 vs `陈小白` 360）取短名。
    """
    names = [name for name in counts if counts[name] >= 3]
    groups: list[list[str]] = []
    for name in sorted(names, key=lambda item: (-counts[item], -len(item))):
        for group in groups:
            if any(name in other or other in name for other in group):
                group.append(name)
                break
        else:
            groups.append([name])

    alias_to_canon: dict[str, str] = {}
    canon_counts: Counter = Counter()
    for group in groups:
        top = max(group, key=lambda item: counts[item])
        longest = max(group, key=lambda item: (len(item), counts[item]))
        best = longest if counts[longest] >= 0.5 * counts[top] else top
        for name in group:
            alias_to_canon[name] = best
            canon_counts[best] += counts[name]
    return alias_to_canon, canon_counts


def _sentence_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    left = max(text.rfind(ch, 0, start) for ch in "。！？\n") + 1
    rights = [text.find(ch, end) for ch in "。！？\n"]
    rights = [pos for pos in rights if pos != -1]
    right = min(rights) + 1 if rights else len(text)
    return left, right


def _extract_lines(
    text: str,
    alias_to_canon: dict[str, str],
    spans: list[tuple[int, int, int]],
) -> dict[str, list[dict]]:
    """按归属句抽每个 canonical 角色的台词，并标上章号。"""
    lines: dict[str, list[dict]] = defaultdict(list)
    aliases = sorted(alias_to_canon, key=len, reverse=True)
    if not aliases:
        return lines
    alias_re = re.compile("|".join(re.escape(name) for name in aliases))

    for match in _FRONT_RE.finditer(text):
        left, right = _sentence_bounds(text, match.start(), match.end())
        sentence = text[left:right]
        verb_pos = match.start("verb") - left
        name = ""
        for hit in alias_re.finditer(sentence):
            if hit.end() <= verb_pos:
                name = alias_to_canon.get(hit.group(0), "")
            else:
                break
        if not name:
            core = _strip_adverbs(match.group("prefix"))
            name = alias_to_canon.get(core, "")
        if not name:
            continue
        line = match.group("line").strip()
        if "\n" not in line and 2 <= len(line) <= 60:
            lines[name].append({
                "text": line,
                "chapter": _chapter_at(spans, match.start()),
            })

    for match in _BACK_RE.finditer(text):
        name = alias_to_canon.get(match.group("speaker"), "")
        if not name:
            continue
        line = match.group("line").strip()
        if "\n" not in line and 2 <= len(line) <= 60:
            lines[name].append({
                "text": line,
                "chapter": _chapter_at(spans, match.start()),
            })
    return lines


# --------------------------------------------------------------------------- #
# 说话习惯
# --------------------------------------------------------------------------- #

def _proper_nouns(line: str) -> list[str]:
    """台词里的专名（人名/地名/机构/其他专名），渲染时用来挡泄漏。"""
    nouns: set[str] = set()
    try:
        import jieba.posseg as pseg

        for word, flag in pseg.cut(line):
            if flag.startswith(("nr", "ns", "nt", "nz")):
                nouns.add(word)
    except Exception:  # noqa: BLE001
        pass
    return sorted(nouns)


def _length_bucket(line: str) -> str:
    size = len(line)
    if size <= 6:
        return "short"
    if size <= 15:
        return "mid"
    return "long"


def _punct_kind(line: str) -> str:
    if "？" in line or "?" in line:
        return "question"
    if "！" in line or "!" in line:
        return "exclaim"
    if "…" in line or "..." in line:
        return "ellipsis"
    return "statement"


def _line_score(line: str, speaker_aliases: set[str],
                chapter: int, total_chapters: int, rank: int) -> float:
    score = 0.0
    size = len(line)
    if 3 <= size <= 18:
        score += 3
    elif size > 30:
        score -= 3
    if any(token in line for token in _SELF_REFS):
        score += 1
    if _punct_kind(line) in ("question", "exclaim", "ellipsis"):
        score += 1
    if re.search(r"\d", line):
        score -= 2
    if any(word in line for word in _LOCATION_WORDS):
        score -= 4
    nouns = _proper_nouns(line)
    foreign = [word for word in nouns if word not in speaker_aliases]
    if foreign:
        score -= 2 * len(foreign)
    # 主角小时候的台词与成年后不是同一种声纹：优先靠后的章节。
    # 配角可能只在前面出场，所以只对前三位（通常是主角团）压前段。
    if total_chapters >= 6 and chapter:
        ratio = chapter / total_chapters
        if ratio >= 0.35:
            score += 2
        elif ratio <= 0.15 and rank <= 2:
            score -= 3
    return score


def _select_lines(lines: list[dict], speaker_aliases: set[str],
                  *, total_chapters: int = 0, rank: int = 0,
                  limit: int = MAX_LINES_PER_CARD) -> list[dict]:
    """从候选台词里挑 5–8 条：先按分数，再按长度/语气铺开。"""
    unique: dict[str, dict] = {}
    for item in lines:
        line = str(item.get("text") or "").strip()
        norm = re.sub(r"\s+", "", line)
        if not norm:
            continue
        # 同一句在多个章节出现时留靠后的那一章（声纹更成熟）。
        old = unique.get(norm)
        if old is None or int(item.get("chapter") or 0) >= int(old.get("chapter") or 0):
            unique[norm] = {"text": line, "chapter": int(item.get("chapter") or 0)}

    scored: list[tuple[float, dict]] = [
        (
            _line_score(
                item["text"], speaker_aliases,
                item["chapter"], total_chapters, rank,
            ),
            item,
        )
        for item in unique.values()
    ]
    scored.sort(key=lambda pair: -pair[0])

    picked: list[dict] = []
    buckets: Counter = Counter()
    puncts: Counter = Counter()
    for _, item in scored:
        line = item["text"]
        bucket = _length_bucket(line)
        punct = _punct_kind(line)
        if buckets[bucket] >= 3:
            continue
        if punct != "statement" and puncts[punct] >= 3:
            continue
        picked.append(item)
        buckets[bucket] += 1
        if punct != "statement":
            puncts[punct] += 1
        if len(picked) >= limit:
            break
    # 短对白型角色可能全是「短句」，上面的多样性上限会让卡不够 5 条；
    # 不够就从剩余候选里按分数补齐（至少保证 5–8 条原台词）。
    if len(picked) < limit:
        chosen = {id(item) for item in picked}
        for _, item in scored:
            if id(item) in chosen:
                continue
            picked.append(item)
            chosen.add(id(item))
            if len(picked) >= limit:
                break
    return picked


def _top_self_ref(lines: list[str]) -> str:
    joined = "\n".join(lines)
    for token in _SELF_REFS[1:]:
        count = joined.count(token)
        if count >= 3 and count >= len(lines) * 0.2:
            return token
    return "我" if "我" in joined else ""


def _top_tics(lines: list[str], forbidden: set[str],
              limit: int = 2) -> list[str]:
    """跨行重复的 2–4 字片段，当口头禅候选。"""
    counts: Counter = Counter()
    line_hits: Counter = Counter()
    for line in lines:
        seen: set[str] = set()
        for size in (2, 3, 4):
            for start in range(0, max(0, len(line) - size + 1)):
                gram = line[start:start + size]
                if gram in _TIC_STOP or any(ch in gram for ch in "的了着过"):
                    continue
                # 纯语气词/标点不是口头禅（「吗？」「……」这类会被模型当习惯照抄）。
                if any(ch in "？！」…，。、；： " for ch in gram):
                    continue
                if all(ch in "吗呢吧啊呀哈哦嘛呗咯喽嘞" for ch in gram):
                    continue
                if gram in ("你是", "我是", "他是", "她是", "这是", "那是"):
                    continue
                if any(name in gram for name in forbidden):
                    continue
                counts[gram] += 1
                if gram not in seen:
                    seen.add(gram)
                    line_hits[gram] += 1
    ranked = [
        (gram, count, line_hits[gram]) for gram, count in counts.items()
        if line_hits[gram] >= 2 and count >= 3
    ]
    ranked.sort(key=lambda item: (-item[2], -item[1], -len(item[0])))
    picked: list[str] = []
    for gram, _, _ in ranked:
        if any(gram in other or other in gram for other in picked):
            continue
        picked.append(gram)
        if len(picked) >= limit:
            break
    return picked


def _dialogue_stats(lines: list[str]) -> dict:
    """一组台词的声纹统计（句长/短句率/问句率/感叹率/省略率）。"""
    lengths = [len(line) for line in lines]
    total = max(1, len(lines))
    return {
        "avg_len": round(statistics.mean(lengths), 2) if lengths else 0.0,
        "short_ratio": round(
            sum(1 for length in lengths if length <= 8) / total, 3
        ),
        "question_ratio": round(
            sum(1 for line in lines if _punct_kind(line) == "question") / total, 3
        ),
        "exclaim_ratio": round(
            sum(1 for line in lines if _punct_kind(line) == "exclaim") / total, 3
        ),
        "ellipsis_ratio": round(
            sum(1 for line in lines if _punct_kind(line) == "ellipsis") / total, 3
        ),
        "line_count": len(lines),
    }


def _build_voice(lines: list[str], forbidden: set[str],
                 stats: dict | None = None) -> tuple[dict, str]:
    """`stats` 传整角色全量台词统计；不传就按 `lines`（挑出的样本）现量。"""
    base = stats if isinstance(stats, dict) and stats.get("line_count") else None
    if base is None:
        base = _dialogue_stats(lines)
    avg = float(base.get("avg_len") or 0.0)
    short_ratio = float(base.get("short_ratio") or 0.0)
    question_ratio = float(base.get("question_ratio") or 0.0)
    exclaim_ratio = float(base.get("exclaim_ratio") or 0.0)
    ellipsis_ratio = float(base.get("ellipsis_ratio") or 0.0)

    self_ref = _top_self_ref(lines)
    tics = _top_tics(lines, forbidden)
    if avg <= 6:
        sentence = f"句子很短（平均 {avg:.0f} 字），常一句一顿"
    elif avg <= 12:
        sentence = f"句子偏短（平均 {avg:.0f} 字），口语化"
    elif avg <= 20:
        sentence = f"句子中等（平均 {avg:.0f} 字）"
    else:
        sentence = f"句子偏长（平均 {avg:.0f} 字）"

    parts: list[str] = []
    if self_ref:
        parts.append(f"自称「{self_ref}」")
    parts.append(sentence)
    if question_ratio >= 0.3:
        parts.append("爱用反问/追问")
    if exclaim_ratio >= 0.35:
        parts.append("语气急，感叹句多")
    if ellipsis_ratio >= 0.15:
        parts.append("常把话说到一半停住")
    if tics:
        parts.append("口头禅「" + "」「".join(tics) + "」")

    voice = {
        "self_ref": self_ref,
        "sentence": sentence,
        "tics": tics,
        "avg_len": round(avg, 1),
        "short_ratio": round(short_ratio, 2),
        "question_ratio": round(question_ratio, 2),
        "exclaim_ratio": round(exclaim_ratio, 2),
        "ellipsis_ratio": round(ellipsis_ratio, 2),
        "line_count": int(base.get("line_count") or len(lines)),
    }
    return voice, "；".join(parts)


def voice_target_stats(card: StyleVoiceCard) -> dict:
    """从声纹卡量出「目标声纹」：句长 / 短句率 / 问句率 / 感叹率。

    新卡在 `voice` 里直接存了**整角色全量台词**的统计；老卡没有就退回
    挑出来的台词样本现量，保证加这个字段之前建的卡也能参与一致性检查。
    """
    voice = card.voice if isinstance(card.voice, dict) else {}
    lines = [
        str(item.get("text") or "").strip()
        for item in (card.lines or [])
        if isinstance(item, dict) and str(item.get("text") or "").strip()
    ]
    lengths = [len(line) for line in lines]
    avg = voice.get("avg_len")
    short = voice.get("short_ratio")
    question = voice.get("question_ratio")
    exclaim = voice.get("exclaim_ratio")
    if avg is None:
        avg = statistics.mean(lengths) if lengths else 0.0
    if short is None:
        short = (
            sum(1 for length in lengths if length <= 8) / len(lengths)
            if lengths else 0.0
        )
    if question is None:
        question = (
            sum(1 for line in lines if "？" in line or "?" in line) / len(lines)
            if lines else 0.0
        )
    if exclaim is None:
        exclaim = (
            sum(1 for line in lines if "！" in line or "!" in line) / len(lines)
            if lines else 0.0
        )
    return {
        "avg_len": float(avg or 0.0),
        "short_ratio": float(short or 0.0),
        "question_ratio": float(question or 0.0),
        "exclaim_ratio": float(exclaim or 0.0),
        # 全量统计时给整角色台词数；老卡退回挑出来的样本数。
        "lines": int(voice.get("line_count") or len(lines)),
    }


#: 没有书级基线时的退回阈值（云边标定值，保证老卡行为不变）。
DEFAULT_VOICE_GATE = {
    "long_ratio": 1.6,
    "short_target": 0.45,
    "short_floor": 0.25,
    "question_target": 0.30,
    "question_floor": 0.08,
    "exclaim_target": 0.30,
    "exclaim_floor": 0.08,
    "min_lines": 3,
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return round(ordered[index], 2)


def voice_gate_thresholds(book: dict | None) -> dict:
    """按一本参考书自己的声纹分布推闸门阈值。

    - 句长上限：书内角色句长越分散（p75-p25 相对均值），容忍越大；
    - 短句/问句/感叹：以书均值为基线——角色明显高于书均才当作他的特征，
      实际明显低于书均才判「没写出来」；
    - 书本身几乎不用感叹句（青梅 5%），就不拿感叹率当硬指标；
    - 没有书级基线时退回云边标定值，老卡行为不变。
    """
    book = book if isinstance(book, dict) else {}
    avg = float(book.get("avg_len") or 0.0)
    short = float(book.get("short_ratio") or 0.0)
    question = float(book.get("question_ratio") or 0.0)
    exclaim = float(book.get("exclaim_ratio") or 0.0)
    if avg <= 0 or not book.get("line_count"):
        return dict(DEFAULT_VOICE_GATE)
    p25 = float(book.get("avg_len_p25") or avg)
    p75 = float(book.get("avg_len_p75") or avg)
    spread = max(0.0, (p75 - p25) / avg)
    return {
        "long_ratio": round(_clamp(1.45 + spread, 1.35, 2.0), 3),
        "short_target": round(_clamp(1.2 * short, 0.38, 0.50), 3),
        "short_floor": round(_clamp(0.5 * short, 0.12, 0.25), 3),
        "question_target": round(_clamp(1.15 * question, 0.20, 0.45), 3),
        "question_floor": round(_clamp(0.2 * question, 0.05, 0.12), 3),
        "exclaim_target": round(_clamp(1.6 * exclaim, 0.12, 0.35), 3),
        "exclaim_floor": round(_clamp(0.2 * exclaim, 0.02, 0.10), 3),
        "min_lines": 3,
    }


def voice_book_profile(cards: list[StyleVoiceCard]) -> dict:
    """一本书的声纹基线：优先用建卡时存的全量统计，老卡从卡面统计估。"""
    for card in cards:
        voice = card.voice if isinstance(card.voice, dict) else {}
        book = voice.get("book")
        if isinstance(book, dict) and book.get("line_count"):
            return book
    stats = [
        voice_target_stats(card)
        for card in cards
        if len(card.lines or []) >= MIN_LINES_PER_CARD
    ]
    stats = [item for item in stats if int(item.get("lines") or 0) > 0]
    if not stats:
        return {}
    avg_values = [float(item["avg_len"]) for item in stats]
    short_values = [float(item["short_ratio"]) for item in stats]

    def median(key: str) -> float:
        return float(statistics.median([float(item.get(key) or 0.0) for item in stats]))

    return {
        "avg_len": round(median("avg_len"), 2),
        "short_ratio": round(median("short_ratio"), 3),
        "question_ratio": round(median("question_ratio"), 3),
        "exclaim_ratio": round(median("exclaim_ratio"), 3),
        "line_count": sum(int(item.get("lines") or 0) for item in stats),
        "characters": len(stats),
        "avg_len_p25": _quantile(avg_values, 0.25),
        "avg_len_p75": _quantile(avg_values, 0.75),
        "short_ratio_p25": _quantile(short_values, 0.25),
        "short_ratio_p75": _quantile(short_values, 0.75),
        "source": "cards",
    }


def _book_profile(lines: dict[str, list[dict]], names: list[str]) -> dict:
    """一本书的声纹基线：全书台词整体统计 + 角色间句长分位。

    用**全部抽到的台词**，不是挑进卡的 8 句样本：样本为了覆盖长短句/
    语气刻意压过长句，拿它当闸门目标会把正常台词判成偏长。
    """
    all_texts: list[str] = []
    per_char: list[dict] = []
    for name in names:
        texts = [
            str(item.get("text") or "").strip()
            for item in lines.get(name, [])
        ]
        texts = [text for text in texts if text]
        if not texts:
            continue
        all_texts.extend(texts)
        if len(texts) >= MIN_LINES_PER_CARD:
            per_char.append(_dialogue_stats(texts))
    if not all_texts:
        return {}
    overall = _dialogue_stats(all_texts)
    avg_values = [float(item["avg_len"]) for item in per_char]
    short_values = [float(item["short_ratio"]) for item in per_char]
    overall.update({
        "characters": len(per_char),
        "avg_len_p25": _quantile(avg_values, 0.25),
        "avg_len_p75": _quantile(avg_values, 0.75),
        "short_ratio_p25": _quantile(short_values, 0.25),
        "short_ratio_p75": _quantile(short_values, 0.75),
        "source": "corpus",
    })
    return overall


# --------------------------------------------------------------------------- #
# 角色属性
# --------------------------------------------------------------------------- #

def _infer_gender(text: str, aliases: list[str]) -> str:
    male = female = 0
    for alias in aliases:
        start = 0
        while True:
            pos = text.find(alias, start)
            if pos == -1:
                break
            window = text[max(0, pos - 24): pos + len(alias) + 24]
            male += window.count("他")
            female += window.count("她")
            start = pos + len(alias)
    if female >= male * 1.3 and female > 0:
        return "女"
    if male >= female * 1.3 and male > 0:
        return "男"
    return ""


def _infer_age_band(name: str, lines: list[str]) -> str:
    joined = "\n".join(lines)
    if any(word in name for word in ("外婆", "奶奶", "爷爷", "姥爷", "阿婆", "老太")):
        return "老年"
    if re.search(r"(外孙|孙子|孙女|一把年纪|老了|年纪大|七十|六十|五十)", joined):
        return "老年"
    if re.search(r"(幼儿园|小朋友|小学|几岁)", joined) and len(lines) < 30:
        return "孩子"
    if re.search(r"(高考|中考|作业|老师|同学|宿舍|大学|学长|学姐|班长|校园|毕业|班主任)", joined):
        return "少年"
    if re.search(r"(儿子|女儿|老公|老婆|结婚|离婚|妈|爸|上班|公司)", joined):
        return "中年"
    return ""


def _infer_role(name: str, gender: str, age_band: str, rank: int) -> str:
    if name in _ROLE_WORDS:
        return name
    if age_band == "老年":
        return "长辈"
    if age_band == "孩子":
        return "孩子"
    if rank == 0:
        return "主角"
    if rank == 1 and gender == "女":
        return "女主"
    if rank == 1 and gender == "男":
        return "男主"
    return "配角"


def _card_profile(card: StyleVoiceCard, rank: int = 0) -> dict:
    scope = card.scope if isinstance(card.scope, dict) else {}
    keywords = set(scope.get("keywords") or [])
    if card.role:
        keywords.add(card.role)
    return {
        "name": card.name,
        "gender": card.gender or "",
        "age_band": card.age_band or "",
        "role": card.role or "",
        "keywords": keywords,
        "rank": rank,
    }


def _build_card(novel_id: int, name: str, aliases: list[str],
                lines: list[dict], text: str, rank: int,
                *, total_chapters: int = 0,
                label: dict | None = None,
                book: dict | None = None) -> StyleVoiceCard | None:
    selected = _select_lines(
        lines, set(aliases), total_chapters=total_chapters, rank=rank,
    )
    if len(selected) < MIN_LINES_PER_CARD:
        return None
    label = label if isinstance(label, dict) else {}
    texts = [item["text"] for item in selected]
    # LLM 挑的语气样本排在最前：渲染时优先取这两句，比按分数挑的更像本人。
    llm_samples = [
        sample for sample in (label.get("samples") or []) if sample in texts
    ]
    if llm_samples:
        by_text = {item["text"]: item for item in selected}
        ordered = llm_samples + [text for text in texts if text not in llm_samples]
        selected = [by_text[text] for text in ordered]
        texts = ordered
    gender = str(label.get("gender") or "") or _infer_gender(text, aliases)
    age_band = str(label.get("age_band") or "") or _infer_age_band(name, texts)
    role = str(label.get("role") or "") or _infer_role(name, gender, age_band, rank)
    forbidden = set(aliases)
    # 统计用整角色全量台词（不是挑出来的样本），否则闸门目标会偏短。
    line_texts = [str(item.get("text") or "").strip() for item in lines]
    full_stats = _dialogue_stats([item for item in line_texts if item])
    voice, habits = _build_voice(texts, forbidden, stats=full_stats)
    if book:
        voice["book"] = book
    # LLM 的一句习惯比「句子偏短、口语化」更有辨识度；保留确定性句长作为量化补充。
    llm_habits = str(label.get("habits") or "").strip()
    if llm_habits:
        habits = llm_habits.rstrip("。")
        sentence = str(voice.get("sentence") or "")
        if sentence and sentence not in habits:
            habits += "；" + sentence
    payload = [
        {
            "text": item["text"],
            "chapter": item.get("chapter") or 0,
            "nouns": _proper_nouns(item["text"]),
        }
        for item in selected
    ]
    card_id = CARD_PREFIX + hashlib.sha1(
        f"{novel_id}\x00{name}".encode("utf-8")
    ).hexdigest()[:16]
    return StyleVoiceCard(
        novel_id=novel_id,
        card_id=card_id,
        name=name,
        role=role,
        gender=gender,
        age_band=age_band,
        habits=habits,
        voice=voice,
        lines=payload,
        scope={
            "characters": [name],
            "aliases": aliases,
            "gender": gender,
            "age_band": age_band,
            "keywords": sorted({role} | {word for word in _ROLE_KEYWORDS if word in name}),
        },
        status="active",
    )


#: LLM 只做「属性标注 + 一句习惯」；台词本身仍由确定性抽取，模型改不了。
_LABEL_SYSTEM = """你是中文小说编辑。下面是从一本参考书里抽出的角色台词样本。
请判断每个角色的性别、年龄段、身份，用一句中文写他的说话习惯，并从 lines 里挑 2 句最能体现说话方式的台词。

要求：
- 只依据台词判断，不要编造；
- 说话习惯里不要写人名、地名、剧情，只写语气、句长、称呼、口头习惯；
- 挑出的 2 句必须**逐字复制** lines 里的原句，不要改写；优先短句、口语、能看出语气的话，不要挑讲具体关系/情节的；
- `rank` 按台词数量排序（1 = 台词最多）；台词最多的一两个通常是主角/女主；
- 台词里出现「爸/妈/儿子/女儿」称呼的，不一定是孩子，也可能是父母在对孩子说话。

性别：男/女/未知；年龄段：孩子/少年/青年/中年/老年/未知；
身份：主角/女主/男主/长辈/孩子/朋友/配角/老师/上司/同事/邻居/其他。
只输出 JSON：{"characters":[{"name":"...","gender":"...","age_band":"...","role":"...","habits":"...","samples":["...","..."]}]}"""


def _parse_json(raw: str) -> dict:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {}
    try:
        parsed = json.loads(match.group(0))
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _label_characters(provider, entries: list[dict],
                      forbidden: set[str]) -> dict[str, dict]:
    """让 LLM 标注性别/年龄/身份/一句习惯；失败返回空（退回确定性属性）。"""
    if provider is None or not entries:
        return {}
    try:
        raw = provider.chat(
            _LABEL_SYSTEM,
            json.dumps({"characters": entries}, ensure_ascii=False, indent=1),
        )
    except Exception as exc:  # noqa: BLE001 —— 标注失败不该阻断建卡
        logger.warning("声纹卡 LLM 标注失败，退回确定性属性: %s", exc)
        return {}
    parsed = _parse_json(raw)
    entry_lines = {
        str(entry.get("name") or ""): list(entry.get("lines") or [])
        for entry in entries
    }
    out: dict[str, dict] = {}
    for item in parsed.get("characters") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        gender = str(item.get("gender") or "").strip()
        age_band = str(item.get("age_band") or "").strip()
        role = str(item.get("role") or "").strip()
        habits = str(item.get("habits") or "").strip()
        if gender not in ("男", "女"):
            gender = ""
        if age_band not in ("孩子", "少年", "青年", "中年", "老年"):
            age_band = ""
        if habits and (
            len(habits) > 80
            or any(word in habits for word in forbidden)
            or any(word in habits for word in _LOCATION_WORDS)
        ):
            habits = ""
        # 样本必须是原句（防止模型改写），且不能带未映射的专名/地名。
        candidates = entry_lines.get(name) or []
        samples: list[str] = []
        for raw_sample in item.get("samples") or []:
            sample = str(raw_sample or "").strip()
            if not sample or sample not in candidates:
                continue
            if len(sample) > MAX_SAMPLE_CHARS:
                continue
            if any(word in sample for word in forbidden):
                continue
            if any(word in sample for word in _LOCATION_WORDS):
                continue
            if sample not in samples:
                samples.append(sample)
            if len(samples) >= MAX_SAMPLES_PER_CHARACTER:
                break
        out[name] = {
            "gender": gender,
            "age_band": age_band,
            "role": role,
            "habits": habits,
            "samples": samples,
        }
    return out


# --------------------------------------------------------------------------- #
# 建卡
# --------------------------------------------------------------------------- #

def build_voice_cards_for_novel(
    db: Session,
    novel_id: int,
    *,
    force: bool = False,
    max_cards: int = MAX_CARDS_PER_NOVEL,
    provider=None,
) -> dict:
    """从一本参考书抽人物声纹卡；返回统计。

    幂等：同一本书已有卡且 `force=False` 时直接返回，不重扫语料。
    `provider` 只用于给角色标性别/年龄/身份 + 写一句习惯；不传就退回确定性
    推断（代词窗口 + 台词里的年龄线索），不影响台词抽取。
    """
    existing = db.scalars(
        select(StyleVoiceCard).where(StyleVoiceCard.novel_id == novel_id)
    ).all()
    if existing and not force:
        return {"novel_id": novel_id, "cards": len(existing), "built": False}

    text, spans = _load_novel_text(db, novel_id)
    if len(text) < MIN_NOVEL_CHARS:
        return {"novel_id": novel_id, "cards": 0, "built": False,
                "reason": f"语料太短（<{MIN_NOVEL_CHARS} 字）"}

    counts, nr_counts = _collect_candidates(text)
    kept = _keep_candidates(text, counts, nr_counts)
    alias_to_canon, canon_counts = _canonicalize(kept)
    lines = _extract_lines(text, alias_to_canon, spans)
    total_chapters = len(spans)

    ranked = sorted(
        canon_counts,
        key=lambda name: (-len(lines.get(name, [])), -canon_counts[name]),
    )
    # 只给真正会建卡的角色送 LLM 标注（台词太少的不送，省调用）。
    entries: list[dict] = []
    for rank, name in enumerate(ranked[:max_cards]):
        selected = _select_lines(
            lines.get(name, []), {name},
            total_chapters=total_chapters, rank=rank,
        )
        if len(selected) < MIN_LINES_PER_CARD:
            continue
        entries.append({
            "name": name,
            "rank": rank + 1,
            "line_count": len(lines.get(name, [])),
            "lines": [item["text"] for item in selected],
        })
    labels = _label_characters(provider, entries, set(alias_to_canon))
    # 书级基线：闸门阈值按这本书自己的声纹分布标定，不再沿用云边分位。
    book = _book_profile(lines, ranked[:max_cards])

    db.execute(delete(StyleVoiceCard).where(StyleVoiceCard.novel_id == novel_id))
    written = 0
    for rank, name in enumerate(ranked[:max_cards]):
        aliases = sorted(
            [alias for alias, canon in alias_to_canon.items() if canon == name],
            key=len,
            reverse=True,
        )
        card = _build_card(
            novel_id, name, aliases, lines.get(name, []), text, rank,
            total_chapters=total_chapters,
            label=labels.get(name),
            book=book,
        )
        if card is None:
            continue
        db.add(card)
        written += 1
    db.commit()
    return {"novel_id": novel_id, "cards": written, "built": True,
            "candidates": len(kept), "characters": [name for name in ranked[:max_cards]],
            "labeled": len(labels), "book": book}


def refresh_voice_card_stats(db: Session, novel_id: int) -> dict:
    """给已有声纹卡补全量统计与书级基线（不调模型，不动台词/习惯/属性）。

    老卡的 avg_len/short_ratio 是从挑出来的 8 句样本量的；样本为了覆盖
    长短句/语气刻意压过长句，拿它当闸门目标会把正常台词判成偏长。
    这里按整本台词重算，并把书级基线一起写回。
    """
    cards = db.scalars(
        select(StyleVoiceCard).where(StyleVoiceCard.novel_id == novel_id)
    ).all()
    if not cards:
        return {"novel_id": novel_id, "updated": 0, "reason": "没有声纹卡"}
    text, spans = _load_novel_text(db, novel_id)
    if len(text) < MIN_NOVEL_CHARS:
        return {"novel_id": novel_id, "updated": 0, "reason": "语料太短"}

    counts, nr_counts = _collect_candidates(text)
    kept = _keep_candidates(text, counts, nr_counts)
    alias_to_canon, canon_counts = _canonicalize(kept)
    lines = _extract_lines(text, alias_to_canon, spans)
    ranked = sorted(
        canon_counts,
        key=lambda name: (-len(lines.get(name, [])), -canon_counts[name]),
    )
    book = _book_profile(lines, ranked[:MAX_CARDS_PER_NOVEL])

    updated = 0
    for card in cards:
        name = card.name if card.name in lines else alias_to_canon.get(card.name, "")
        texts = [
            str(item.get("text") or "").strip()
            for item in lines.get(name, [])
        ]
        texts = [item for item in texts if item]
        voice = dict(card.voice or {})
        if len(texts) >= MIN_LINES_PER_CARD:
            voice.update(_dialogue_stats(texts))
        if book:
            voice["book"] = book
        card.voice = voice
        updated += 1
    db.commit()
    return {"novel_id": novel_id, "updated": updated, "book": book}


def _reference_novel_ids(project: Project) -> list[int]:
    ids: list[int] = []
    for value in list(getattr(project, "reference_novel_ids", None) or []):
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            continue
    for value in (
        getattr(project, "active_novel_id", None),
        getattr(project, "continuation_novel_id", None),
    ):
        try:
            if value is not None:
                ids.append(int(value))
        except (TypeError, ValueError):
            continue
    return list(dict.fromkeys(ids))


def build_voice_cards_for_project(
    db: Session,
    project: Project,
    *,
    novel_id: int | None = None,
    force: bool = False,
    provider=None,
) -> dict:
    """给项目的参考书建声纹卡（可指定一本）。"""
    ids = [int(novel_id)] if novel_id else _reference_novel_ids(project)
    if not ids:
        raise ValueError("项目没有参考语料，无法建人物声纹卡")
    results = [
        build_voice_cards_for_novel(db, nid, force=force, provider=provider)
        for nid in ids
    ]
    return {
        "novels": results,
        "cards": sum(int(item.get("cards") or 0) for item in results),
    }


# --------------------------------------------------------------------------- #
# 映射到项目人物
# --------------------------------------------------------------------------- #

def _project_characters(db: Session, project: Project) -> list[dict]:
    """项目人物：优先剧情圣经，其次图谱实体。"""
    bible = getattr(project, "plot_bible", None)
    characters = bible.get("characters") if isinstance(bible, dict) else None
    out: list[dict] = []
    if isinstance(characters, list):
        for card in characters:
            if isinstance(card, dict) and str(card.get("name") or "").strip():
                out.append(card)
    if out:
        return out

    rows = db.scalars(
        select(KgEntity)
        .where(KgEntity.project_id == project.id, KgEntity.kind == "character")
        .order_by(KgEntity.mention_count.desc())
        .limit(20)
    ).all()
    for row in rows:
        attrs = row.attrs if isinstance(row.attrs, dict) else {}
        out.append({"name": row.canonical_name, **attrs})
    return out


def _gender_from_text(text: str) -> str:
    male = text.count("他") + text.count("男")
    female = text.count("她") + text.count("女")
    if female > male:
        return "女"
    if male > female:
        return "男"
    return ""


def _age_from_text(text: str) -> str:
    match = re.search(r"(\d{1,2})\s*岁", text)
    if match:
        age = int(match.group(1))
        if age <= 12:
            return "孩子"
        if age <= 22:
            return "少年"
        if age <= 40:
            return "青年"
        if age <= 60:
            return "中年"
        return "老年"
    if re.search(r"(外婆|奶奶|爷爷|姥爷|老人|老太|七十|六十)", text):
        return "老年"
    if re.search(r"(孩子|小朋友|小学|幼儿园)", text):
        return "孩子"
    if re.search(r"(高考|中考|大学|学生|少年|少女|高中|初中|十九|十八|二十岁)", text):
        return "少年"
    if re.search(r"(中年|父亲|母亲|爸爸|妈妈|离婚|结婚|工作|上班)", text):
        return "中年"
    return ""


def _char_profile(card: dict, index: int = 0) -> dict:
    name = str(card.get("name") or "").strip()
    text = " ".join(
        str(card.get(key) or "") for key in
        ("role", "motivation", "background", "arc", "当前目标", "身份", "性别")
    )
    gender = str(card.get("性别") or "").strip()
    if gender not in ("男", "女"):
        gender = _gender_from_text(text)
    age_band = _age_from_text(text)
    keywords = {word for word in _ROLE_KEYWORDS if word in text}
    # 剧情圣经通常把主角写在第一条；不写「主角」两个字也要认出来。
    is_lead = index == 0 or any(
        word in text for word in ("主角", "男主", "女主", "主人公")
    )
    return {
        "name": name,
        "gender": gender,
        "age_band": age_band,
        "keywords": keywords,
        "is_lead": is_lead,
    }


def _match_score(project_char: dict, ref: dict) -> float:
    score = 0.0
    if project_char["name"] and project_char["name"] == ref["name"]:
        score += 100
    if project_char["gender"] and ref["gender"]:
        score += 5 if project_char["gender"] == ref["gender"] else -8
    if project_char["age_band"] and ref["age_band"]:
        score += 5 if project_char["age_band"] == ref["age_band"] else -3
    if ref["role"] == "长辈" and project_char["age_band"] == "老年":
        score += 8
    if ref["role"] == "孩子" and project_char["age_band"] == "孩子":
        score += 8
    if project_char["is_lead"] and ref["role"] in ("主角", "男主", "女主"):
        score += 4
    if not project_char["is_lead"] and ref["role"] in ("主角", "男主", "女主"):
        score -= 4
    # 台词数量 rank 比 LLM 标的身份更稳：前两名通常就是主角团。
    if project_char["is_lead"]:
        if int(ref.get("rank", 99)) <= 1:
            score += 4
        elif int(ref.get("rank", 99)) >= 3:
            score -= 3
    # 「朋友/同学/邻居」这类泛关系词在人物简介里很常见，权重压低；
    # 真正的身份词（长辈/老师/经理/医生…）才值得加分。
    overlap = project_char["keywords"] & ref["keywords"]
    strong = overlap & _STRONG_ROLE_WORDS
    score += 3 * len(strong) + 1 * len(overlap - strong)
    return score


def _find_ref_index(cards: list[StyleVoiceCard], ref_name: str) -> int | None:
    for index, card in enumerate(cards):
        if str(card.name or "").strip() == ref_name:
            return index
        scope = card.scope if isinstance(card.scope, dict) else {}
        aliases = [str(a).strip() for a in (scope.get("aliases") or [])]
        if ref_name in aliases:
            return index
    return None


def _map_cards_to_characters(
    cards: list[StyleVoiceCard],
    characters: list[dict],
    limit: int = 4,
    mapping: dict[str, str] | None = None,
) -> list[dict]:
    """项目人物 ↔ 参考角色。`mapping`（项目名→参考名）优先于自动打分。"""
    refs = [_card_profile(card, rank) for rank, card in enumerate(cards)]
    chars = [_char_profile(char, index) for index, char in enumerate(characters)]
    forced: list[dict] = []
    forced_chars: set[int] = set()
    forced_refs: set[int] = set()
    if isinstance(mapping, dict):
        by_char = {str(c.get("name") or "").strip(): i
                   for i, c in enumerate(characters)}
        for project_name, ref_name in mapping.items():
            project_name = str(project_name or "").strip()
            ref_name = str(ref_name or "").strip()
            ci = by_char.get(project_name)
            if ci is None or ci in forced_chars or not ref_name:
                continue
            ri = _find_ref_index(cards, ref_name)
            if ri is None or ri in forced_refs:
                continue
            forced.append({"project": characters[ci], "card": cards[ri],
                           "score": 99, "forced": True})
            forced_chars.add(ci)
            forced_refs.add(ri)
    # 剧情圣经第一条是主角；前三条里第一个「异性」通常是女主/男主。
    lead_gender = chars[0]["gender"] if chars else ""
    for index, char in enumerate(chars[:3]):
        if index == 0:
            char["is_lead"] = True
        elif (
            char["gender"]
            and lead_gender
            and char["gender"] != lead_gender
            and not any(
                other["is_lead"] and other["gender"] == char["gender"]
                for other in chars[:index]
            )
        ):
            char["is_lead"] = True
    scored: list[tuple[float, int, int]] = []
    for ci, char in enumerate(chars):
        for ri, ref in enumerate(refs):
            scored.append((_match_score(char, ref), ci, ri))
    scored.sort(key=lambda item: -item[0])

    used_chars: set[int] = set()
    used_refs: set[int] = set()
    used_chars.update(forced_chars)
    used_refs.update(forced_refs)
    out: list[dict] = list(forced)
    for score, ci, ri in scored:
        if score < 4:
            break
        if ci in used_chars or ri in used_refs:
            continue
        used_chars.add(ci)
        used_refs.add(ri)
        out.append({"project": characters[ci], "card": cards[ri], "score": score})
        if len(out) >= limit:
            break
    return out


def retrieve_voice_cards(
    db: Session,
    project: Project,
    *,
    query: str = "",
    limit: int = 4,
    mapping: dict[str, str] | None = None,
) -> tuple[list[dict], set[str]]:
    """按项目人物取声纹卡；返回 `(配对, 未映射的参考名)`。"""
    novel_ids = _reference_novel_ids(project)
    if not novel_ids:
        return [], set()
    cards = db.scalars(
        select(StyleVoiceCard).where(
            StyleVoiceCard.novel_id.in_(novel_ids),
            StyleVoiceCard.status == "active",
        )
    ).all()
    if not cards:
        return [], set()
    characters = _project_characters(db, project)
    if not characters:
        return [], set()

    pairs = _map_cards_to_characters(
        list(cards), characters, limit=limit, mapping=mapping)
    if query:
        pairs.sort(
            key=lambda pair: (
                str(pair["project"].get("name") or "") in query,
                pair["score"],
            ),
            reverse=True,
        )

    forbidden: set[str] = set()
    for card in cards:
        scope = card.scope if isinstance(card.scope, dict) else {}
        for alias in scope.get("aliases") or [card.name]:
            forbidden.add(str(alias))
    for pair in pairs:
        scope = pair["card"].scope if isinstance(pair["card"].scope, dict) else {}
        for alias in scope.get("aliases") or [pair["card"].name]:
            forbidden.discard(str(alias))
    return pairs, forbidden


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #

def _render_samples(card: StyleVoiceCard, alias_map: dict[str, str],
                    forbidden: set[str]) -> list[str]:
    """渲染台词样本：替换已映射人名，含未映射专名的整条丢掉。"""
    out: list[str] = []
    aliases = sorted(alias_map, key=len, reverse=True)
    for item in card.lines or []:
        line = item.get("text") if isinstance(item, dict) else str(item)
        line = str(line or "").strip()
        if not line or len(line) > MAX_SAMPLE_CHARS:
            continue
        text = line
        for alias in aliases:
            if alias in text:
                text = text.replace(alias, alias_map[alias])
        if any(name in text for name in forbidden):
            continue
        if any(word in text for word in _LOCATION_WORDS):
            continue
        nouns = item.get("nouns") if isinstance(item, dict) else []
        if any(str(noun) in forbidden for noun in (nouns or [])):
            continue
        out.append(text)
        if len(out) >= MAX_SAMPLES_PER_CHARACTER:
            break
    return out


def render_voice_block(
    pairs: list[dict],
    *,
    forbidden_names: set[str] | None = None,
    max_chars: int = MAX_BLOCK_CHARS,
) -> str:
    """把配对渲染成提示块；没有配对时返回空串。"""
    if not pairs:
        return ""
    alias_map: dict[str, str] = {}
    for pair in pairs:
        card = pair["card"]
        name = str(pair["project"].get("name") or "").strip()
        scope = card.scope if isinstance(card.scope, dict) else {}
        for alias in scope.get("aliases") or [card.name]:
            alias_map[str(alias)] = name

    lines = [
        "【人物声纹（按参考书写法，只学说话方式；样本台词不要原样照搬，"
        "不同人物的句长/语气要拉开）】",
    ]
    for pair in pairs:
        card = pair["card"]
        name = str(pair["project"].get("name") or "").strip()
        labels = [
            str(item) for item in (card.role, card.gender, card.age_band)
            if str(item or "").strip()
        ]
        if pair.get("forced"):
            labels.append(f"对应参考角色：{card.name}，只借语气不照搬人名")
        label = f"（{'，'.join(labels)}）" if labels else ""
        lines.append(f"- {name}{label}：{card.habits}")
        samples = _render_samples(card, alias_map, forbidden_names or set())
        if samples:
            lines.append("  语气样本：" + " / ".join(f"“{text}”" for text in samples))
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[:max_chars].rstrip() + "…"


def render_voice_block_for_project(
    db: Session,
    project: Project,
    *,
    query: str = "",
    max_chars: int = MAX_BLOCK_CHARS,
) -> str:
    """项目级入口：取卡 → 映射 → 渲染；任何异常都退回空串。"""
    if os.environ.get(DISABLE_ENV) == "1":
        return ""
    try:
        mapping = getattr(project, "character_map", None)
        pairs, forbidden = retrieve_voice_cards(
            db, project, query=query,
            mapping=mapping if isinstance(mapping, dict) else None,
        )
        return render_voice_block(
            pairs, forbidden_names=forbidden, max_chars=max_chars
        )
    except Exception as exc:  # noqa: BLE001 —— 声纹卡是增强，不阻断生成
        logger.warning("人物声纹卡渲染失败: %s", exc)
        return ""


def list_voice_cards(db: Session, project: Project) -> list[dict]:
    """列出项目参考书的声纹卡（调试/前端用）。"""
    ids = _reference_novel_ids(project)
    if not ids:
        return []
    rows = db.scalars(
        select(StyleVoiceCard)
        .where(StyleVoiceCard.novel_id.in_(ids))
        .order_by(StyleVoiceCard.novel_id, StyleVoiceCard.id)
    ).all()
    out = []
    for row in rows:
        lines = [
            item.get("text") if isinstance(item, dict) else str(item)
            for item in (row.lines or [])
        ]
        out.append({
            "novel_id": row.novel_id,
            "name": row.name,
            "role": row.role,
            "gender": row.gender,
            "age_band": row.age_band,
            "habits": row.habits,
            "line_count": len(lines),
            "lines": lines,
            "status": row.status,
        })
    return out
