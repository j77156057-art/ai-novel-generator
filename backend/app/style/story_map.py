# -*- coding: utf-8 -*-
"""故事底图：把一本参考书压成可检索的结构快照。

产物是**只读快照**（存 `novel_story_maps`），生成时按项目引用的语料现查：

- `chapters`：逐章统计（句长/短句/对白/比喻/情绪/段落/字每段）
- `scenes`：章内按 chunk 分组的场景片段（对白密度、句长、字数）
- `motifs`：跨章复现的低频意象（低频 × 跨章 × 词频）
- `beats`：按章标注「情绪峰 / 对白密集 / 铺陈 / 推进」

设计口径：先做**确定性**统计，不调 LLM；LLM 只在后续规则归纳层使用。
底图的作用不是「总结剧情」，而是回答「这一章在全书什么位置、有哪些可复用意象」。
"""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import NovelChunk, NovelStoryMap, RawNovel

SENT_RE = re.compile(r"[。！？!?…]+")
SIMILE_RE = re.compile(
    r"(?<![图影想录雕像])像|似的|仿佛|如同|宛如|犹如|般(?!配|一|这|那)"
)
EMOTION_RE = re.compile(
    r"哭|泪|死|病|癌|手术|肿瘤|葬礼|遗像|骨灰|台风|洪水|车祸|抢救|分手|失恋"
)
WORD_RE = re.compile(r"[\u4e00-\u9fa5]{2,3}")

#: 词里出现这些高频虚字/动词，基本是跨词碎片（「刘十三说」「着他」「过脸」），
#: 不是可复现意象。
_BAD_CHARS = set(
    "的了着过说看问答道他她我你是不有个这那就都也很还又把被让给对从到和与"
    "而但却才只再更最能要去来上下出进回起开关走跑站坐拿放笑哭想觉得"
)

#: 常见姓氏：2–3 字且以姓氏开头，按人名过滤（底图是书级，没有实体表）。
_SURNAMES = set(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
    "谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳鲍史唐费廉"
    "岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄穆萧"
    "尹姚邵汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵"
    "席季麻强贾路娄江童颜郭梅盛林钟徐邱骆高夏蔡田樊胡凌霍虞万支柯管卢"
    "莫房裘解应宗丁宣邓郁单杭洪包诸左石崔吉龚程邢裴陆荣翁荀羊惠甄曲封"
    "芮储靳段富巫乌焦巴牧山谷车侯全班秋仲伊宫宁仇甘厉祖武符刘景詹龙叶"
    "幸司黎薄印宿白怀蒲鄂索咸赖卓屠蒙池乔阴胥苍闻党翟谭劳姬申扶冉雍桑"
    "桂牛寿通边燕冀浦尚农温庄晏柴阎慕连茹习宦艾鱼容向古易慎戈廖庾居衡"
    "步都耿满弘匡国文寇广禄阙东欧沃利蔚越隆师巩聂晁勾敖融冷辛简饶曾沙"
    "鞠丰巢关蒯相查后荆红游权盖益桓"
)

#: 意象提取的停用词：高频虚词、泛化动词、叙事框架词。
#: 不做词性标注（项目没有中文 POS 依赖），用「低频 + 跨章 + 长度 2–4」兜住噪声。
_STOP = set(
    "他们 她们 我们 你们 自己 什么 怎么 这样 那样 这个 那个 一个 一种 一些 没有 "
    "就是 还是 但是 因为 所以 如果 虽然 然后 已经 可以 可能 应该 知道 觉得 看着 "
    "说道 问道 回答 时候 现在 过去 起来 出来 进来 回来 过来 下来 上去 下去 上去 "
    "一眼 一边 一声 一句 一下 一点 一天 一年 一次 一样 一起 一直 一定 这里 那里 "
    "心里 脸上 手里 身上 眼里 嘴里 头上 脚下 面前 后面 前面 里面 外面 上面 下面 "
    "时候 地方 东西 事情 样子 感觉 声音 眼睛 目光 表情 语气 动作 身体 世界 生活 "
    "不会 不能 不要 不是 不是 还有 只是 就是 也是 都是 却是 便是 于是 可是 但是 "
    "母亲 父亲 外婆 老头 姑娘 孩子 男人 女人 老人 医生 护士 老师 同学 朋友 "
    "为什么 一会儿 好吧 没什么 之后 口气 意思 好意思 第一次 点点头 女孩子 女孩声 "
    "十三 一定 可能 已经 现在 时候 地方 东西 事情 样子 感觉 声音 "
    "大家 女孩 妈妈 爸爸 工作 神色 眼眶 无力 面孔 话题 耳朵 睫毛 麻烦 柔声 "
    "嘴唇 抿嘴 习惯 体验 感情 无表情 力气 目光 视线 语气 表情 心情".split()
) - {""}

#: 可触碰物件/固定场景的后缀：意象优先给这些词，而不是身体部位与神态。
_OBJECT_SUFFIX = (
    "笔", "树", "肉", "酒", "面", "门", "板", "车", "机", "店", "钱", "票",
    "信", "照片", "药", "碗", "筷", "锅", "柜", "箱", "袋", "瓶", "罐", "盒",
    "椅", "桌", "床", "灯", "伞", "烟", "糖", "茶", "饭", "菜", "衣", "鞋",
    "帽", "眼镜", "手表", "手机", "电话", "书包", "作文", "试卷", "成绩单",
    "火车", "汽车", "自行车", "摩托", "船", "桥", "河", "山", "田", "院子",
    "巷子", "街", "站台", "医院", "学校", "教室", "办公室", "礼堂", "电影院",
    "录像厅", "越剧团", "拖拉机", "红烧肉", "方便面", "干脆面",
)

#: 以这些字开头的 2–3 字词，多是介词/动词 + 人名/宾语的碎片（「在陈路」「见陈路」）。
_BAD_PREFIX = set(
    "在见从到对把被给让和与跟向往于为因由比像如当就才只又再也都还很更最不没别"
)


def _merge_group(chunks: list[NovelChunk]) -> str:
    """把同一章内连续 chunk 拼起来，按固定 overlap 去掉重复尾巴。"""
    if not chunks:
        return ""
    overlap = max(0, int(getattr(settings, "chunk_overlap", 200) or 0))
    parts = [chunks[0].text or ""]
    for chunk in chunks[1:]:
        body = chunk.text or ""
        parts.append(body[overlap:] if len(body) > overlap else "")
    return "\n".join(p for p in parts if p)


def _stats(text: str) -> dict:
    n = max(1, len(text))
    sents = [x.strip() for x in SENT_RE.split(text) if x.strip()]
    lens = [len(x) for x in sents]
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    dialogue = sum(len(x) for x in re.findall(r"[“「](.*?)[”」]", text, flags=re.S))
    return {
        "chars": len(text),
        "sentence": round(statistics.mean(lens), 1) if lens else 0.0,
        "short5": round(
            sum(1 for x in lens if x <= 5) / max(1, len(lens)) * 100, 1
        ),
        "dialogue": round(dialogue / n * 100, 1),
        "simile": round(len(SIMILE_RE.findall(text)) / n * 1000, 2),
        "emotion": round(len(EMOTION_RE.findall(text)) / n * 1000, 2),
        "paras": len(paras),
        "chars_per_para": round(
            statistics.mean(len(p) for p in paras), 1
        ) if paras else 0.0,
    }


def _chapter_rows(db: Session, novel_id: int) -> list[dict]:
    rows = db.scalars(
        select(NovelChunk)
        .where(NovelChunk.novel_id == novel_id)
        .order_by(NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.id)
    ).all()
    by_chapter: dict[int, list[NovelChunk]] = defaultdict(list)
    for row in rows:
        by_chapter[int(row.chapter_no or 0)].append(row)
    out = []
    for chapter_no in sorted(by_chapter):
        chunks = by_chapter[chapter_no]
        text = _merge_group(chunks)
        item = {"chapter_no": chapter_no, **_stats(text)}
        item["chunk_count"] = len(chunks)
        out.append(item)
    return out


#: 场景边界信号：地点词、时间词。命中即视为「换场」候选。
_LOCATION_WORDS = (
    "小卖部", "柜台", "货架", "冰柜", "后屋", "院子", "桃树", "巷口", "巷子",
    "街上", "门口", "屋里", "阁楼", "屋顶", "阳台", "厨房", "卧室", "堂屋",
    "医院", "车站", "站台", "学校", "教室", "办公室", "礼堂", "电影院",
    "面馆", "茶馆", "理发店", "澡堂", "银行", "菜市场", "田里", "山上",
    "河边", "码头", "电话里", "车里", "路上",
)
_TIME_WORDS = (
    "第二天", "次日", "早上", "上午", "中午", "下午", "傍晚", "晚上", "夜里",
    "半夜", "天黑", "天亮", "过了一会儿", "没多久", "后来", "那天", "昨天",
    "今天", "明天", "小时候", "那年", "冬天", "夏天", "春天", "秋天",
)


def _dialogue_ratio(text: str) -> float:
    n = max(1, len(text))
    quoted = sum(len(x) for x in re.findall(r"[“「](.*?)[”」]", text, flags=re.S))
    return quoted / n


def _locations_in(text: str) -> set[str]:
    return {word for word in _LOCATION_WORDS if word in text}


def _has_time_hint(text: str) -> bool:
    return any(word in text for word in _TIME_WORDS)


def _split_scene_groups(paras: list[str]) -> list[dict]:
    """按段落切场景：时间/地点变化、对白密度突变、段落长度突变、场景过长。

    阈值按「场景至少 250 字」设计：段落级信号很敏感，不设最小长度会把
    一章切成几十个 100 字碎片（实测 780 个场景 / 平均 153 字）。
    """
    groups: list[dict] = []
    current: list[str] = []
    locations: set[str] = set()
    dialogue_sum = 0.0
    current_chars = 0
    for para in paras:
        loc = _locations_in(para)
        time_hit = _has_time_hint(para)
        dialogue = _dialogue_ratio(para)
        reason = ""
        if current:
            avg_dialogue = dialogue_sum / len(current)
            avg_len = current_chars / len(current)
            if time_hit and current_chars >= 200 and len(current) >= 2:
                reason = "时间变化"
            elif loc and locations and not (loc & locations) and current_chars >= 300:
                reason = "地点变化"
            elif current_chars >= 400 and abs(dialogue - avg_dialogue) > 0.55:
                reason = "对白密度突变"
            elif current_chars >= 500 and (
                len(para) > avg_len * 2.2 or len(para) < avg_len * 0.45
            ):
                reason = "段落长度突变"
            elif len(current) >= 20 or current_chars >= 1600:
                reason = "场景过长"
        if reason:
            groups.append({"paras": current, "reason": reason})
            current, locations, dialogue_sum, current_chars = [], set(), 0.0, 0
        current.append(para)
        locations |= loc
        dialogue_sum += dialogue
        current_chars += len(para)
    if current:
        groups.append({"paras": current, "reason": "章尾"})
    # 合并过短场景：<200 字的碎片并进前一个场景，避免底图全是「一句话场景」。
    merged: list[dict] = []
    for group in groups:
        chars = sum(len(p) for p in group["paras"])
        if merged and chars < 200:
            merged[-1]["paras"].extend(group["paras"])
        else:
            merged.append(group)
    return merged


def _scene_rows(db: Session, novel_id: int, *, with_text: bool = False) -> list[dict]:
    """按真实场景边界切分：不再「每 2 个 chunk 一组」。

    chunk 是固定 1200 字窗口，与场景边界无关；这里回到自然段，用时间/地点/
    对白密度/段落长度四类信号切场。字段改为 `start_para/end_para/boundary_reason`。
    `with_text=True` 时额外带 `text`（完整场景正文），用于定向归纳/验证。
    """
    rows = db.scalars(
        select(NovelChunk)
        .where(NovelChunk.novel_id == novel_id)
        .order_by(NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.id)
    ).all()
    by_chapter: dict[int, list[NovelChunk]] = defaultdict(list)
    for row in rows:
        by_chapter[int(row.chapter_no or 0)].append(row)
    scenes = []
    for chapter_no in sorted(by_chapter):
        paras: list[str] = []
        seen: set[str] = set()
        for chunk in by_chapter[chapter_no]:
            for para in (chunk.text or "").split("\n"):
                para = para.strip()
                if not para:
                    continue
                # chunk 有 200 字重叠：按前 40 字去重，避免同一段被算两次。
                key = para[:40]
                if key in seen:
                    continue
                seen.add(key)
                paras.append(para)
        cursor = 0
        for group in _split_scene_groups(paras):
            body = "\n".join(group["paras"])
            item = {
                "chapter_no": chapter_no,
                "start_para": cursor,
                "end_para": cursor + len(group["paras"]) - 1,
                "boundary_reason": group["reason"],
                "preview": (group["paras"][0][:80] if group["paras"] else ""),
                **_stats(body),
            }
            if with_text:
                item["text"] = body
            scenes.append(item)
            cursor += len(group["paras"])
    return scenes


def load_scene_bodies(db: Session, novel_id: int) -> dict[tuple[int, int], str]:
    """场景正文索引：`(chapter_no, start_para)` → 完整场景文本。

    故事底图只存 80 字 preview，定向补卡/验证拿 preview 当正负例太薄；
    这里按底图同一套段落切分还原完整场景。没有 chunk 时返回空字典。
    """
    return {
        (int(item["chapter_no"]), int(item["start_para"])): str(item.get("text") or "")
        for item in _scene_rows(db, novel_id, with_text=True)
    }


def _is_motif_word(word: str, flag: str = "") -> bool:
    """意象候选：2–4 字、名词性、非人名/地名/专名、非虚词碎片。"""
    if not (2 <= len(word) <= 4):
        return False
    if word in _STOP:
        return False
    if any(ch in _BAD_CHARS for ch in word):
        return False
    if word[0] in _BAD_PREFIX:
        return False
    # 姓氏开头一律按人名过滤（jieba 对虚构人名常标成普通名词）。
    if word[0] in _SURNAMES and len(word) <= 3:
        return False
    if flag:
        # nr 人名 / ns 地名 / nt 机构 / nz 其他专名：都可能是参考书身份信息。
        if flag.startswith(("nr", "ns", "nt", "nz")):
            return False
        # 只留名词、名形词、名动词；动词/时间/数量词不是「可复现意象」。
        if not flag.startswith(("n", "an", "vn")):
            return False
    return True


def _motif_rows(chapters: list[dict], texts: dict[int, str]) -> list[dict]:
    try:
        import jieba.posseg as pseg
    except Exception:  # noqa: BLE001 - 分词不可用时退回 n-gram
        pseg = None
    df: Counter = Counter()
    count: Counter = Counter()
    where: dict[str, set[int]] = defaultdict(set)
    for chapter_no, text in texts.items():
        seen: set[str] = set()
        if pseg is not None:
            tokens = list(pseg.cut(text))
        else:
            tokens = [(word, "") for word in WORD_RE.findall(text)]
        for word, flag in tokens:
            if not _is_motif_word(word, flag):
                continue
            count[word] += 1
            if word not in seen:
                df[word] += 1
                where[word].add(chapter_no)
                seen.add(word)
    rows = []
    for word, times in count.items():
        chapters_n = df[word]
        # 低频跨章：出现 >=2 章、全书不超过 30 次。上限压到 30 是为了让
        # 「录音笔 6 次/2 章」这类回收物进榜，而不是被「眼泪 53 次」挤掉。
        if chapters_n < 2 or times > 30:
            continue
        score = math.log1p(times) * math.log1p(chapters_n)
        if any(word.endswith(suffix) for suffix in _OBJECT_SUFFIX):
            score *= 1.6
        rows.append({
            "term": word,
            "count": times,
            "chapters": sorted(where[word]),
            "score": round(score, 3),
        })
    rows.sort(key=lambda row: (-row["score"], row["term"]))
    return rows[:40]


def _beat_rows(chapters: list[dict]) -> list[dict]:
    if not chapters:
        return []
    emotions = [c["emotion"] for c in chapters]
    dialogues = [c["dialogue"] for c in chapters]
    chars = [c["chars"] for c in chapters]
    emo_mean, emo_std = statistics.mean(emotions), statistics.pstdev(emotions)
    dlg_mean, dlg_std = statistics.mean(dialogues), statistics.pstdev(dialogues)
    chr_mean, chr_std = statistics.mean(chars), statistics.pstdev(chars)
    out = []
    for c in chapters:
        if emo_std and c["emotion"] >= emo_mean + emo_std:
            beat = "情绪峰"
        elif dlg_std and c["dialogue"] >= dlg_mean + dlg_std:
            beat = "对白密集"
        elif chr_std and c["chars"] >= chr_mean + chr_std:
            beat = "铺陈"
        else:
            beat = "推进"
        out.append({
            "chapter_no": c["chapter_no"],
            "beat": beat,
            "emotion": c["emotion"],
            "dialogue": c["dialogue"],
            "chars": c["chars"],
        })
    return out


def build_story_map(db: Session, novel_id: int) -> dict:
    """构建并落库一本参考书的故事底图（确定性，零 LLM）。"""
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise ValueError(f"novel_id={novel_id} 不存在")
    chapters = _chapter_rows(db, novel_id)
    if not chapters:
        raise ValueError(f"novel_id={novel_id} 没有分片，无法建底图")
    rows = db.scalars(
        select(NovelChunk)
        .where(NovelChunk.novel_id == novel_id)
        .order_by(NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.id)
    ).all()
    by_chapter: dict[int, list[NovelChunk]] = defaultdict(list)
    for row in rows:
        by_chapter[int(row.chapter_no or 0)].append(row)
    texts = {
        chapter_no: _merge_group(chunks)
        for chapter_no, chunks in by_chapter.items()
    }
    payload = {
        "novel_id": novel_id,
        "title": novel.title or f"novel:{novel_id}",
        "chapters": chapters,
        "scenes": _scene_rows(db, novel_id),
        "motifs": _motif_rows(chapters, texts),
        "beats": _beat_rows(chapters),
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    latest = db.scalars(
        select(NovelStoryMap)
        .where(NovelStoryMap.novel_id == novel_id)
        .order_by(NovelStoryMap.version.desc())
        .limit(1)
    ).first()
    version = int(latest.version or 0) + 1 if latest else 1
    payload["version"] = version
    db.add(NovelStoryMap(novel_id=novel_id, version=version, payload=payload))
    db.commit()
    return payload


def load_story_map(db: Session, novel_id: int) -> dict | None:
    row = db.scalars(
        select(NovelStoryMap)
        .where(NovelStoryMap.novel_id == novel_id)
        .order_by(NovelStoryMap.version.desc())
        .limit(1)
    ).first()
    return row.payload if row else None


def render_story_map_block(
    payload: dict | None,
    *,
    chapter_no: int | None = None,
    max_chars: int = 900,
) -> str:
    """把底图渲染成提示块：当前章位置 + 邻近 beat + 可复用意象。

    只给「结构位置」与「意象线索」，不写剧情摘要，避免把参考书情节带进正文。
    """
    if not isinstance(payload, dict):
        return ""
    chapters = payload.get("chapters") or []
    if not chapters:
        return ""
    total = len(chapters)
    current = None
    if chapter_no:
        current = next(
            (c for c in chapters if int(c.get("chapter_no") or 0) == int(chapter_no)),
            None,
        )
    lines = [f"【参考书结构位置（共 {total} 章，只借编排，不搬剧情）】"]
    if current:
        beats = {
            int(b.get("chapter_no") or 0): b.get("beat")
            for b in (payload.get("beats") or [])
        }
        idx = chapters.index(current)
        lo = max(0, idx - 1)
        hi = min(total, idx + 2)
        window = chapters[lo:hi]
        lines.append(
            "当前位置：第 {}/{} 章；邻近章节功能：{}".format(
                current.get("chapter_no"),
                total,
                "、".join(
                    f"第{c.get('chapter_no')}章={beats.get(int(c.get('chapter_no') or 0), '推进')}"
                    for c in window
                ),
            )
        )
        lines.append(
            f"本章参考统计：句长 {current.get('sentence')} / 短句 {current.get('short5')}% "
            f"/ 对白 {current.get('dialogue')}% / 字每段 {current.get('chars_per_para')}"
        )
    motifs = payload.get("motifs") or []
    if motifs:
        picks = motifs[:6]
        lines.append(
            "跨章复现意象（可作铺垫/回收线索，不要照搬原情节）："
            + "；".join(
                f"{m.get('term')}（{m.get('count')}次/{len(m.get('chapters') or [])}章）"
                for m in picks
            )
        )
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[:max_chars].rstrip() + "…"
