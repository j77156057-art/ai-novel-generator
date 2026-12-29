"""连续性守卫：人物关系 / 金额 / 物件 / 规则 / 时空的跨章台账。

## 它解决什么问题（2026-12 项目 50 复盘）

第 19～22 章出现的不是单句笔误，而是同一夜被写了两遍：

- 第 20 章结尾陈默已站在六号楼楼下（2:47），第 21 章开头他又在奶茶店后厨；
- 第 22 章 2:51 在奶茶店，骑车到六号楼要 20 分钟，送单截止却是 03:00，
  文中还让他在 3:01 才出发，并说「我现在还有时间」；
- 周小雨在第 12 章是周大勇的闺女，第 13 章变成他姐，她闺女叫周晓；
- 手术费在第 11 章还差八千，第 12 章「全款」，第 20 章又「还差一截」；
- 后门钥匙第 16 章给了陈默，第 19 章他用它开门，第 20 章却在林甜甜围裙兜里。

现有 `time_anchor` 只看「第几天」，`punct_guard` 只看标点，KG 只抽实体/事件，
都不回答「同一事实在不同章是否自相矛盾」。本模块补这一层。

## 设计原则

1. **纯函数**：输入章节正文与已知人名，输出台账与冲突；不读写数据库、不改正文。
2. **确定性**：检测全部用正则与计数，不调模型；因此可以在每次落库后零成本跑。
   只有 `continuity_guard_mode="rewrite"` 且命中 high 冲突时，才额外调一次
   **定向改写**（`continuity_rewrite_once`），且只允许改冲突句。
3. **可执行**：`report` 只写 `quality_json.continuity_check`；`rewrite` 先定向
   改写、仍有 high 才阻断；`block` 不改写直接阻断。阻断由
   `ContinuityBlocked` 在写库前抛出。
4. **冲突保留证据**：每条冲突都带章号、原文片段、互相矛盾的两个值，
   避免「模型说有问题但说不出哪里」。

## 口径

- 关系：只认「我/你/他 + 亲属词 + 已知人名」和「已知人名 + 是 + 谁的 + 亲属词」，
  不做全量 NER；宁可漏，不可把路人甲认成亲属。
- 金额：只认「手术费/押金/住院费」语境下的「还差/全款/先付一半」，
  三个月前的群消息标 `historical`，不参与当前值裁决。
- 物件：只认钥匙/小票/杯/黑伞，且必须在同一句里出现「在谁手里/递给谁/
  谁拿走」；「空手」只记「没拿杯」，不记成杯数为 0。
- 规则：只抽「救人」「零点靠近」「归零」三类高频规则句，冲突标为
  `rule_conflict`，交给人工确认——这类句子的对错常常是剧情意图，不宜自动改。
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

LEDGER_VERSION = "continuity-ledger-v1"

_NAME = r"[\u4e00-\u9fff]{2,4}"
_SENT_SPLIT = re.compile(r"(?<=[。！？!?])\s*")
_SPEECH = re.compile(
    rf"(?P<name>{_NAME})(?:低声|沉声|压着声|声音压低|声音往下压)?"
    r"(?:道|说|问|答|喊|叫|笑道|问道|答道|说道|开口道|喃喃道|嘟囔道)"
    r"[：:，,]?\s*[“\"「]"
)

_REL_MAP = {
    "闺女": "daughter", "女儿": "daughter", "儿子": "son",
    "姐": "sister", "姐姐": "sister", "妹妹": "sister",
    "哥": "brother", "哥哥": "brother", "弟弟": "brother",
    "媳妇": "wife", "老婆": "wife", "妻子": "wife",
    "妈": "mother", "母亲": "mother", "爸": "father", "父亲": "father",
    "外甥女": "niece", "侄子": "nephew",
}

_ITEM_CANON = (
    ("后门钥匙", "后门钥匙"), ("钥匙", "后门钥匙"),
    ("取餐小票", "小票"), ("小票", "小票"),
    ("空杯", "杯"), ("杯子", "杯"), ("杯", "杯"),
    ("黑伞", "黑伞"), ("伞", "黑伞"),
)

_REL_LABEL = {
    "daughter": "女儿", "son": "儿子",
    "sister": "姐姐/妹妹", "brother": "哥哥/弟弟",
    "wife": "妻子", "mother": "母亲", "father": "父亲",
    "niece": "外甥女", "nephew": "侄子",
}

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

#: 「X点」只有在后面跟分钟/半/整，或后面是句读/常见时间副词时才算时间。
#: 这样能排除「一点奶茶渍」「看了一眼」「一点蓝」这类非时间用法。
_TIME_RE = re.compile(
    r"(?:(凌晨|清早|清晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里|深夜|半夜))?"
    r"(?P<h>[0-9零〇一二两三四五六七八九十]{1,3})\s*[点時时]"
    # 中文口语常省略「分」：两点五十一 / 三点零一。分钟部分允许 1–3 位，
    # 但必须是数字，所以「一点奶茶渍 / 看了一眼」不会误匹配。
    r"(?:(?P<m>[0-9零〇一二两三四五六七八九十]{1,3})\s*分?"
    r"|(?P<half>半)|(?P<sharp>整))?"
)
_TIME_FOLLOW_OK = set("，。！？、；：”’）」』 \n到了整多钟半")
_TIME_FOLLOW_BAD = set("奶茶渍眼蓝儿小东西杯纸烟风汗血雨雪水光")
_HHMM_RE = re.compile(r"(?<!\d)(?P<h>[01]?\d|2[0-3])[:：](?P<m>[0-5]\d)(?!\d)")
_DAY_RE = re.compile(r"第([0-9零〇一二两三四五六七八九十百]+)[天日]")
_LOC_RE = re.compile(
    r"(?:在|到|走进|回到|站在|停在|拐进|进了|出了)"
    r"(?P<loc>[\u4e00-\u9fff]{2,8}?"
    r"(?:奶茶店|后厨|巷口|巷子|店门口|门口|台阶|后门|前门|走廊|住院部|导诊台|"
    r"手术室|六号楼|三号厅|3号厅|殡仪馆|站点|车棚|安全通道|电梯口|负一层))"
)
_TRAVEL_RE = re.compile(
    r"(?:"
    r"(?:从|由)(?P<origin>[\u4e00-\u9fff]{2,10}?)(?:到|去)"
    r"(?P<dest>[\u4e00-\u9fff]{2,10}?)[^。！？\n]{0,24}?"
    r"|(?:骑|走|开|赶|跑)(?!过来|了)[^。！？\n]{0,18}?"
    r")"
    r"(?P<n>[0-9零〇一二两三四五六七八九十]+)\s*(?P<more>多)?\s*分钟"
)


def _cn_int(raw: str) -> int | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)
    if raw == "十":
        return 10
    if "十" in raw:
        left, _, right = raw.partition("十")
        tens = 1 if left == "" else _CN_DIGITS.get(left)
        ones = 0 if right == "" else _CN_DIGITS.get(right)
        if tens is None or ones is None:
            return None
        return tens * 10 + ones
    if all(c in _CN_DIGITS for c in raw):
        return int("".join(str(_CN_DIGITS[c]) for c in raw))
    return None


def _cn_amount(raw: str) -> int | None:
    """把「两万三 / 八千 / 一万三 / 23000」折成整数。"""
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)
    if "万" in raw:
        left, _, right = raw.partition("万")
        base = (_cn_int(left) or 1) * 10000
        if not right:
            return base
        if any(u in right for u in "千百十"):
            return base + (_cn_int(right) or 0)
        return base + (_cn_int(right) or 0) * 1000
    if "千" in raw:
        left, _, right = raw.partition("千")
        return (_cn_int(left) or 1) * 1000 + (_cn_int(right) or 0)
    if "百" in raw:
        left, _, right = raw.partition("百")
        return (_cn_int(left) or 1) * 100 + (_cn_int(right) or 0)
    return _cn_int(raw)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text or "") if s.strip()]


def _speaker(para: str, known: set[str]) -> str | None:
    match = _SPEECH.search(para)
    if not match:
        return None
    name = match.group("name")
    if not known:
        return name
    if name in known:
        return name
    for candidate in known:
        if name.startswith(candidate) or candidate.startswith(name):
            return candidate
    return None


def _names_in(text: str, known: set[str]) -> list[str]:
    """只返回已知人名；不把「大勇低声」这类说话动词前的碎片当人名。"""
    return [n for n in known if n and n in (text or "")]


def _nearest_name(text: str, names: list[str], pos: int | None = None) -> str | None:
    if not names:
        return None
    if pos is None:
        return names[0]
    best, best_dist = None, 10 ** 9
    for name in names:
        idx = text.find(name)
        while idx >= 0:
            dist = abs(idx - pos)
            if dist < best_dist:
                best, best_dist = name, dist
            idx = text.find(name, idx + 1)
    return best


def _relation_claims(para: str, index: int, chapter: int,
                     speaker: str | None, names: list[str],
                     recent_names: list[str],
                     default_subject: str | None) -> list[dict]:
    out: list[dict] = []
    subject = speaker or default_subject or ""
    known = set(names) | set(recent_names)

    for sent in _sentences(para):
        # 我闺女周小雨 / 我姐就一个闺女
        for match in re.finditer(
            r"(?:我|俺)(?:的)?"
            r"(?P<rel>闺女|女儿|儿子|姐|姐姐|妹妹|哥|哥哥|弟弟|媳妇|老婆|妻子|妈|爸)"
            r"(?P<obj>[\u4e00-\u9fff]{2,3})?",
            sent,
        ):
            rel = _REL_MAP.get(match.group("rel"))
            if not rel:
                continue
            raw_obj = match.group("obj") or ""
            obj = raw_obj if raw_obj in known else None
            if rel == "wife":
                out.append({
                    "kind": "relation", "chapter": chapter, "paragraph": index,
                    "subject": subject, "relation": rel,
                    "object": "", "value": "alive", "evidence": sent[:160],
                })
                continue
            if obj:
                out.append({
                    "kind": "relation", "chapter": chapter, "paragraph": index,
                    "subject": subject, "relation": rel,
                    "object": obj, "value": obj, "evidence": sent[:160],
                })
        # 你姐 / 他闺女：只有关系词后面紧跟已知人名才记对象；
        # 「你姐」允许用最近提到的人名补全（第13章：周小雨 = 周大勇的姐）。
        for match in re.finditer(
            r"(?:你|他|她)(?:的)?(?P<rel>闺女|女儿|儿子|姐|姐姐|妹妹|哥|哥哥|弟弟|媳妇|老婆|妻子)",
            sent,
        ):
            rel = _REL_MAP.get(match.group("rel"))
            if not rel:
                continue
            after = sent[match.end():match.end() + 4]
            obj = next((n for n in known if n and after.startswith(n)), None)
            if obj:
                out.append({
                    "kind": "relation", "chapter": chapter, "paragraph": index,
                    "subject": subject, "relation": rel,
                    "object": obj, "value": obj, "evidence": sent[:160],
                })
        # 周小雨是周大勇的闺女 / 周晓是她的闺女
        for match in re.finditer(
            rf"(?P<obj>{_NAME})(?:是|就是)(?P<subj>我|俺|他|她|{_NAME})(?:的)?"
            r"(?P<rel>闺女|女儿|儿子|姐|姐姐|妹妹|哥|哥哥|弟弟|媳妇|老婆|妻子)",
            sent,
        ):
            rel = _REL_MAP.get(match.group("rel"))
            obj = match.group("obj")
            if rel and obj in known:
                out.append({
                    "kind": "relation", "chapter": chapter, "paragraph": index,
                    "subject": match.group("subj"), "relation": rel,
                    "object": obj, "value": obj, "evidence": sent[:160],
                })
        # 她妈走得早 / 她妈陪着
        if "她妈" in sent or "他妈" in sent:
            if any(w in sent for w in ("走得早", "没了", "去世", "不在了", "死了")):
                out.append({
                    "kind": "relation", "chapter": chapter, "paragraph": index,
                    "subject": subject, "relation": "wife",
                    "object": "", "value": "dead", "evidence": sent[:160],
                })
            elif any(w in sent for w in ("陪着", "守着", "在病房", "在医院")):
                out.append({
                    "kind": "relation", "chapter": chapter, "paragraph": index,
                    "subject": subject, "relation": "wife",
                    "object": "", "value": "alive", "evidence": sent[:160],
                })
        # 我媳妇 / 我老婆
        if re.search(r"(?:我|俺)(?:媳妇|老婆|妻子)", sent):
            out.append({
                "kind": "relation", "chapter": chapter, "paragraph": index,
                "subject": subject, "relation": "wife",
                "object": "", "value": "alive", "evidence": sent[:160],
            })
    return out


def _money_claims(para: str, index: int, chapter: int,
                  speaker: str | None, default_subject: str | None,
                  names: list[str]) -> list[dict]:
    if not re.search(r"手术|押金|住院费|手术费", para):
        return []
    out: list[dict] = []
    historical = bool(re.search(r"三个月前|去年|群里|当初|上回", para))
    subject = speaker or default_subject or ""
    # 钱的主语优先取「手术费」附近最近的人名：第20章那句「手术费还差一截」
    # 的说话人标记不明显，但同段有「周大勇抬起头」，不能再落到陈默头上。
    idx = para.find("手术费")
    if idx < 0:
        idx = para.find("手术")
    if idx >= 0:
        near = _nearest_name(para, names, idx)
        if near:
            subject = near
    key = f"{subject}手术费" if subject else "手术费"
    for sent in _sentences(para):
        status = None
        amount = None
        method = None
        m = re.search(r"(?:还差|差)(?P<a>[0-9零〇一二两三四五六七八九十百千万]+)", sent)
        if m:
            status = "short"
            amount = _cn_amount(m.group("a"))
        if re.search(r"全款|一分不少|付清|付完了|付完|钱已到", sent):
            status = "full"
        if re.search(r"先付了一半|先付一半|付了一半", sent):
            status = "half"
        if re.search(r"现金", sent):
            method = "cash"
        elif re.search(r"打到我卡上|打过来|转账|到账", sent):
            method = "transfer"
        if status or method:
            out.append({
                "kind": "money", "chapter": chapter, "paragraph": index,
                "key": key, "status": status, "amount": amount,
                "method": method, "historical": historical,
                "evidence": sent[:160],
            })
    return out


def _holder_alt(known: set[str]) -> str:
    names = sorted([n for n in known if n], key=len, reverse=True)
    return "|".join(re.escape(n) for n in names) if names else _NAME


def _item_claims(para: str, index: int, chapter: int,
                 names: list[str], recent_names: list[str]) -> list[dict]:
    out: list[dict] = []
    known = set(names) | set(recent_names)
    holder_alt = _holder_alt(known)

    def canon(name: str) -> str:
        for raw, target in _ITEM_CANON:
            if name == raw:
                return target
        return name

    # 在谁手里 / 谁兜里
    for match in re.finditer(
        r"(?P<item>后门钥匙|钥匙|取餐小票|小票|空杯|杯子|杯|黑伞|伞)"
        r"(?:就)?(?:在|放在|塞在|揣在)(?P<holder>" + holder_alt + r")"
        r"(?:的)?(?:手里|手上|兜里|口袋里|围裙兜里|包里|怀中|怀里)",
        para,
    ):
        out.append({
            "kind": "item", "chapter": chapter, "paragraph": index,
            "item": canon(match.group("item")), "holder": match.group("holder"),
            "count": None, "evidence": match.group(0)[:120],
        })
    # 「在她围裙兜里」：代词归还给本段/近两段唯一人名
    for match in re.finditer(
        r"(?:在|塞在|揣在)(?P<pron>他|她)(?:的)?"
        r"(?:围裙兜里|口袋里|兜里|手里|包里|怀里)",
        para,
    ):
        candidates = [n for n in recent_names if n not in ("陈默",)] or recent_names
        if len(candidates) == 1:
            item = "后门钥匙" if "钥匙" in para else (
                "杯" if "杯" in para else "小票")
            out.append({
                "kind": "item", "chapter": chapter, "paragraph": index,
                "item": item, "holder": candidates[0],
                "count": None, "evidence": match.group(0)[:120],
            })
    # 递给谁 / 交给谁 / 塞给谁
    for match in re.finditer(
        r"(?:把|将)?(?P<item>后门钥匙|钥匙|取餐小票|小票|空杯|杯子|杯|黑伞|伞)"
        r"(?:递给|交给|塞给)(?P<holder>" + holder_alt + r")",
        para,
    ):
        out.append({
            "kind": "item", "chapter": chapter, "paragraph": index,
            "item": canon(match.group("item")), "holder": match.group("holder"),
            "count": None, "transfer": True, "evidence": match.group(0)[:120],
        })
    # 谁拿走 / 收起 / 揣进 / 抽走
    for match in re.finditer(
        r"(?P<holder>" + holder_alt + r")[^。！？\n]{0,8}(?:把|将|从[^。！？\n]{0,8})"
        r"(?P<item>后门钥匙|钥匙|取餐小票|小票|空杯|杯子|杯|黑伞|伞)"
        r"(?:拿走|收起|揣进|塞进|提起来|捡起|攥住|抽走|取走)",
        para,
    ):
        out.append({
            "kind": "item", "chapter": chapter, "paragraph": index,
            "item": canon(match.group("item")), "holder": match.group("holder"),
            "count": None, "acquire": True, "evidence": match.group(0)[:120],
        })
    if "空手" in para:
        out.append({
            "kind": "item", "chapter": chapter, "paragraph": index,
            "item": "杯", "holder": "", "count": None, "empty_handed": True,
            "evidence": "空手",
        })
    for match in re.finditer(r"(?P<num>[一二两三四五六七八九十\d]+)只(?:空)?杯",
                             para):
        count = _cn_int(match.group("num"))
        if count is not None:
            out.append({
                "kind": "item", "chapter": chapter, "paragraph": index,
                "item": "杯", "holder": None, "count": count,
                "evidence": match.group(0)[:120],
            })
    for match in re.finditer(r"第(?P<num>[一二三四五六七八九十\d]+)张(?:小票)?",
                             para):
        count = _cn_int(match.group("num"))
        if count is not None:
            out.append({
                "kind": "item", "chapter": chapter, "paragraph": index,
                "item": "小票", "holder": None, "count": count,
                "evidence": match.group(0)[:120],
            })
    return out


def _rule_claims(para: str, index: int, chapter: int) -> list[dict]:
    out: list[dict] = []
    for sent in _sentences(para):
        if re.search(r"救人|救了|救下|拽出来|拉出来", sent):
            if "七天" in sent:
                value = "gain"
            elif re.search(r"少一截|掉到|少了|减|没了一截", sent):
                value = "loss"
            elif "转" in sent:
                value = "transfer"
            else:
                continue
            out.append({
                "kind": "rule", "chapter": chapter, "paragraph": index,
                "rule": "救人的代价", "value": value, "evidence": sent[:160],
            })
        if "零点前后" in sent and re.search(r"别靠近|不要靠近|别凑", sent):
            out.append({
                "kind": "rule", "chapter": chapter, "paragraph": index,
                "rule": "零点靠近归零者", "value": "avoid", "evidence": sent[:160],
            })
        if re.search(r"替死|替他死|替她死", sent):
            out.append({
                "kind": "rule", "chapter": chapter, "paragraph": index,
                "rule": "零点靠近归零者", "value": "transfer", "evidence": sent[:160],
            })
    return out


def _clock_minutes(hour_raw: str, minute_raw: str,
                   phase: str | None, half: bool = False) -> int | None:
    hour = _cn_int(hour_raw)
    minute = 30 if half else (_cn_int(minute_raw) if minute_raw else 0)
    if hour is None or minute is None or not (0 <= minute < 60):
        return None
    if phase in ("下午", "傍晚", "晚上", "夜里", "深夜") and hour < 12:
        hour += 12
    if phase == "中午" and hour < 11:
        hour += 12
    if not (0 <= hour <= 23):
        return None
    return hour * 60 + minute


def _is_reference_time(para: str) -> bool:
    """这一段里的钟点是「参考时间」而非当前叙事时间。

    小票/杯底/订单上的时间、停摆的挂钟、手术排期、倒计时剩余小时、
    「快三点了」这类近似说法，都不该参与章内时钟单调性比较。
    """
    if re.search(r"现在|到了|手机", para) and not re.search(
            r"小票|杯底|单子|订单|App|那单|送单|地址|还有一单|明天|今天凌晨|的单|挂钟|闹钟|时钟|钟面|钟摆|钟停|指针|秒针|停在|"
            r"手术|手术室|七点半到|头顶|倒计时|小时|快[0-9零〇一二两三四五六七八九十]+[点时]|将近|马上|不到|"
            r"过了.*零点|到零点|零点前|零点之前|第一单|第二单|第三单|路线|途经|送达|03[:：]00|凌晨三点|"
            r"打印字|排期|群里|病房的钟|心外科|\d{2}:\d{2}:\d{2}|数字.{0,4}跳|倒计时|读秒|"
            r"剩余|关机|开门|营业|刚看了|改成|改到|延到|推到|留话|处理掉|别回来", para):
        return False
    return bool(re.search(
        r"小票|杯底|单子|订单|App|那单|送单|地址|还有一单|明天|今天凌晨|的单|挂钟|闹钟|时钟|钟面|钟摆|钟停|指针|秒针|停在|"
        r"手术|手术室|七点半到|头顶|倒计时|小时|快[0-9零〇一二两三四五六七八九十]+[点时]|将近|马上|不到|"
        r"过了.*零点|到零点|零点前|零点之前|第一单|第二单|第三单|路线|途经|送达|03[:：]00|凌晨三点|"
        r"打印字|排期|群里|病房的钟|心外科|\d{2}:\d{2}:\d{2}|数字.{0,4}跳|倒计时|读秒|"
        r"剩余|关机|开门|营业|刚看了|改成|改到|延到|推到|留话|处理掉|别回来", para))


#: 引号内的整段引语（中文双引号 / 直角引号）。
_QUOTE_SPAN_RE = re.compile(r"“[^”]*”|「[^」]*」")

#: 「十七号二十三点」「十八号零点」这类**带日期的钟点**。
#:
#: 台账只按「第X天」跟踪日期，不认「X号」；于是同一段里「十七号二十三点」
#: 与「十八号零点」会被当成章内 23:00 → 00:00 的倒退。真机第 34 章：
#: 人物念杯底日期「十七号二十三点，十八号零点」，整章重写被拦下、无法落库。
#: 带日期的钟点是绝对时间戳，不参与章内单调性比较。
#: 排除「三号厅 / 五号楼 / 二号床」这类地点/物件编号（号后紧跟量词）。
_DATE_CLOCK_RE = re.compile(
    r"[0-9零〇一二两三四五六七八九十]{1,3}\s*号"
    r"(?!\s*[厅房楼院门桌床柜车线机窗口排座])"
    r"[^。！？\n]{0,6}?"
    r"(?:[0-9零〇一二两三四五六七八九十]{1,3}\s*[点時时]|零点|凌晨|早上|上午|中午|下午|晚上)"
)


_DAY_MARK_RE = re.compile(
    r"(次日|翌日|第二天)|第([0-9零〇一二两三四五六七八九十百]+)[天日]"
)


def _day_sequence_by_paragraph(text: str) -> dict[int, int | None]:
    """按段落推「第几天」：次日/翌日/第二天 = 相对 +1；第X天/日 = 绝对。

    钟点单调性只在同一 effective day 内比较；跨天（次日凌晨 01:45）不是倒退。
    旧实现虽然保存了 claim["day"]，但单调性循环完全没用它，导致
    「下午两点 → 第二天凌晨一点四十五」被误报为章内时间倒退。
    """
    current: int | None = None
    out: dict[int, int | None] = {}
    # 与 extract_claims 同口径：过滤空段，段落编号从 1 开始。
    paras = [p.strip() for p in (text or "").split("\n") if p.strip()]
    for idx, para in enumerate(paras, 1):
        for m in _DAY_MARK_RE.finditer(para):
            if m.group(1):
                current = (current + 1) if current is not None else 2
            else:
                current = _cn_int(m.group(2))
        out[idx] = current
    return out


def _is_date_qualified_time(para: str) -> bool:
    """这一段里的钟点是否带「X号」日期前缀（绝对时间戳，不参与章内比较）。"""
    return bool(_DATE_CLOCK_RE.search(para or ""))


def _in_quoted_question(para: str, pos: int) -> bool:
    """`pos` 处的钟点是否落在「引号内的疑问句」里。

    人物问「三点？」是在质疑小票/订单上的时间，不是叙事当前时间——
    真机（项目 50 第 33 章）：「陈默把手机换了个手，问：“三点？”」被读成
    11:00 → 03:00 的章内倒退，整章被拦下，重写轮也修不掉（问题本身不存在）。

    只排除**疑问句**：引号内的陈述（「三点到了」）仍是当前时间，不能一并放过
    ——`test_chapter_clock_deadline_and_travel` 依赖它判截止冲突。
    """
    for match in _QUOTE_SPAN_RE.finditer(para):
        if match.start() <= pos < match.end():
            span = match.group(0)
            return "？" in span or "?" in span
    return False


_QUOTE_FUTURE_RE = re.compile(
    r"准时|待会|等会儿|一会儿|回头|稍后|晚点|改天|下次|明天|后天|明早|今晚|明晚|"
    r"到时|不见不散|这就(?:到|来|去)|马上(?:到|来|去)|"
    r"就行|就好|过来|歇会儿|干完|搬完|老地方|迟到|约[好的]?|"
    r"(?:我|咱们|我们|你)[^。！？\n]{0,10}(?:到|来|见|去|出发|碰头|集合)(?!了)"
)


def _in_quoted_future_plan(para: str, pos: int) -> bool:
    """`pos` 处的钟点是否落在「引号内的未来计划/约定」里。

    真机（Round 29 第 2 章）：下午两点已到公司，后文人物说
    「两点，我准时到」是另约的时间；被当成叙事当前 02:00，触发
    14:00→02:00 的 chapter-internal regression，整章无法落库。
    只排除明确计划/未来标记（准时/待会/明天/我到/你来…）；
    引号内的「三点到了」仍算当前时间（见 test_quoted_statement_clock_still_counts）。
    """
    for match in _QUOTE_SPAN_RE.finditer(para):
        if match.start() <= pos < match.end():
            return bool(_QUOTE_FUTURE_RE.search(match.group(0)))
    return False


#: 假设/计划/估算语境。命中这些词的分句（或紧邻的前一分句）里的钟点，
#: 是人物盘算、约定或估计，不是叙事当前时间。
#: R34 真机（剑来×都市系统 ch2）：候选里「干完差不多六点半」「要是干到七点半」
#: 被判成 07:00→06:30、07:30→07:00 的章内倒退，整章被误拦。
_PLAN_MARKERS_RE = re.compile(
    r"要是|如果|假如|假设|万一|倘若|若是|"
    r"差不多|大约|大概|估计|约莫|(?:[点時时]|[:：]\d{2})\s*左右|"
    r"能赶上|赶得上|赶不上|赶过去|赶回|赶在|来得及|来不及|"
    r"准时|迟到|约的|约了|约好|约定|老地方|待会|等会|稍后|改天|下次|"
    r"就行|就好|歇会儿|"
    r"盘算|琢磨|寻思|"
    r"(?:我|咱们|我们|你)[^，。！？\n]{0,10}(?:到|来|见|去|出发|碰头|集合)(?!了)"
)
_CLAUSE_RE = re.compile(r"[^，,。！？!?；;\n]+")
_TIME_ONLY_RE = re.compile(
    r"^[\s“”\"'「」『』]*"
    r"(?:(?:[0-9零〇一二两三四五六七八九十]{1,3}\s*[点時时]"
    r"(?:[0-9零〇一二两三四五六七八九十]{1,3}\s*分?|半|整)?)"
    r"|[0-9]{1,2}[:：][0-5]\d)"
    r"[\s”\"'」』]*$"
)


def _in_clause_plan(para: str, start: int, end: int) -> bool:
    """钟点是否处在假设/计划/估算分句（或紧跟这类分句）里。"""
    clauses = list(_CLAUSE_RE.finditer(para or ""))
    idx = next((i for i, m in enumerate(clauses) if m.start() <= start < m.end()), None)
    if idx is None:
        return False
    clause = clauses[idx].group(0)
    if _PLAN_MARKERS_RE.search(clause):
        return True
    if idx > 0:
        prev = clauses[idx - 1]
        sep = (para or "")[prev.end():clauses[idx].start()]
        # 只在同一句内继承：句号/问号/换行后的上一句不是当前分句的语境。
        if not re.search(r"[。！？!?；;\n]", sep) and _PLAN_MARKERS_RE.search(prev.group(0)):
            return True
    # 段首独立成句的钟点（「七点半。陈小北心里咯噔一下，苏晴约的七点……」）
    # 若紧接着就是约定/假设，则是人物心里的时间，不是已发生的当前时间。
    if idx == 0 and not (para or "")[:clauses[0].start()].strip() \
            and _TIME_ONLY_RE.match(clause.strip()):
        after = (para or "")[clauses[0].end():clauses[0].end() + 120]
        if _PLAN_MARKERS_RE.search(after):
            return True
    return False


def _clock_claims(para: str, index: int, chapter: int) -> list[dict]:
    out: list[dict] = []
    day = None
    dm = _DAY_RE.search(para)
    if dm:
        day = _cn_int(dm.group(1))
    for match in _TIME_RE.finditer(para):
        has_detail = bool(match.group("m") or match.group("half")
                          or match.group("sharp") or match.group(1))
        follow = para[match.end():match.end() + 1]
        hour = _cn_int(match.group("h"))
        if not has_detail:
            # 裸「一点」几乎都是副词（举高了一点 / 差了一点），不是 1:00。
            if hour == 1:
                continue
            if follow and (follow in _TIME_FOLLOW_BAD or follow not in _TIME_FOLLOW_OK):
                continue
        minutes = _clock_minutes(
            match.group("h"), match.group("m") or "", match.group(1),
            bool(match.group("half")))
        if minutes is None:
            continue
        reference = _is_reference_time(para)
        if _in_quoted_question(para, match.start()):
            reference = True
        if _in_quoted_future_plan(para, match.start()):
            reference = True
        if _is_date_qualified_time(para):
            reference = True
        sent = next((s for s in _sentences(para) if match.group(0) in s), para)
        if re.search(r"之前[^。！？\n]{0,12}?(?:到|赶到|必须到)", sent):
            reference = True
        # 「十点前把单子处理掉」是截止/计划，不是叙事当前时间。钟点紧跟「前」
        # 时必须排除，否则会被读成先发生 10:00、再叙述 08:33 的章内倒退。
        if para[match.end():match.end() + 2].startswith(("前", "之前")):
            reference = True
        if _in_clause_plan(para, match.start(), match.end()):
            reference = True
        out.append({
            "kind": "clock", "chapter": chapter, "paragraph": index,
            "minutes": minutes, "raw": match.group(0).strip(),
            "day": day, "reference": reference,
            # 取钟点所在句/窗口，不能只截段首：长段落里钟点常在后半段，
            # R33 的 04:20→01:01 失败证据因此看不到 01:01（无法复核真伪）。
            "evidence": _sentence_around(para, match.start()),
        })
    for match in _HHMM_RE.finditer(para):
        minutes = int(match.group("h")) * 60 + int(match.group("m"))
        reference = _is_reference_time(para)
        if _in_quoted_question(para, match.start()):
            reference = True
        if _in_quoted_future_plan(para, match.start()):
            reference = True
        if _is_date_qualified_time(para):
            reference = True
        sent = next((s for s in _sentences(para) if match.group(0) in s), para)
        if re.search(r"之前[^。！？\n]{0,12}?(?:到|赶到|必须到)", sent):
            reference = True
        if para[match.end():match.end() + 2].startswith(("前", "之前")):
            reference = True
        if _in_clause_plan(para, match.start(), match.end()):
            reference = True
        out.append({
            "kind": "clock", "chapter": chapter, "paragraph": index,
            "minutes": minutes, "raw": match.group(0),
            "day": day, "reference": reference,
            "evidence": _sentence_around(para, match.start()),
        })
    for sent in _sentences(para):
        if re.search(r"03[:：]00|三点", sent) and re.search(
                r"之前|截止|必须|送到|到点|归零", sent):
            out.append({
                "kind": "deadline", "chapter": chapter, "paragraph": index,
                "minutes": 3 * 60, "raw": "03:00", "evidence": sent[:160],
            })
        if "手术" in sent:
            if re.search(r"进手术室|第一台|手术在|手术是|做手术", sent):
                name = "手术"
            elif re.search(r"之前站到|到手术室门口|家属", sent):
                name = "手术到达"
            else:
                name = None
            if name:
                for match in _TIME_RE.finditer(sent):
                    minutes = _clock_minutes(
                        match.group("h"), match.group("m") or "", match.group(1))
                    if minutes is not None:
                        out.append({
                            "kind": "schedule", "chapter": chapter,
                            "paragraph": index, "name": name,
                            "minutes": minutes, "raw": match.group(0).strip(),
                            "evidence": sent[:160],
                        })
                        break
    return out


def _travel_claims(para: str, index: int, chapter: int) -> list[dict]:
    """车程：从 A 到 B 要 N 分钟；「二十多分钟」按 25 分钟保守估。"""
    out: list[dict] = []
    for match in _TRAVEL_RE.finditer(para):
        minutes = _cn_int(match.group("n"))
        if not minutes:
            continue
        if match.group("more"):
            minutes += 5
        out.append({
            "kind": "travel", "chapter": chapter, "paragraph": index,
            "minutes": minutes,
            "origin": match.group("origin"),
            "dest": match.group("dest"),
            "evidence": match.group(0)[:160],
        })
    return out


def _local_deadline_claims(para: str, index: int, chapter: int) -> list[dict]:
    """章内自定截止：如「七点半之前到医院」。"""
    out: list[dict] = []
    for sent in _sentences(para):
        if not re.search(r"之前[^。！？\n]{0,12}?(?:到|赶到|必须到)", sent):
            continue
        match = _TIME_RE.search(sent)
        if not match:
            continue
        minutes = _clock_minutes(
            match.group("h"), match.group("m") or "", match.group(1),
            bool(match.group("half")))
        if minutes is None:
            continue
        out.append({
            "kind": "local_deadline", "chapter": chapter, "paragraph": index,
            "minutes": minutes, "raw": match.group(0).strip(),
            "evidence": sent[:160],
        })
    return out


def _scene_claims(para: str, index: int, chapter: int) -> list[dict]:
    match = _LOC_RE.search(para)
    if not match:
        return []
    # 引号里的「站到手术室门口」是计划，不是当前所在地；
    # 小票/订单上的地址同理，只作参考，不能拿来判断章界接续。
    before = para[:match.start()]
    quoted = before.count("“") > before.count("”")
    reference = bool(re.search(r"小票|杯底|单子|订单|App|地址", para)) or (
        quoted and bool(re.search(r"之前|必须|要|去|回|赶到|站到", para)))
    return [{
        "kind": "scene", "chapter": chapter, "paragraph": index,
        "location": match.group("loc"), "reference": reference,
        "evidence": para[:120],
    }]


def extract_claims(text: str, chapter: int,
                   known_names=None) -> list[dict]:
    """从一章正文抽取可核事实；不调用模型，失败返回空列表。"""
    if not text:
        return []
    known = {n for n in (known_names or []) if n}
    claims: list[dict] = []
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    chapter_counts: Counter = Counter()
    for para in paras:
        for name in known:
            if name and name in para:
                chapter_counts[name] += 1
    default_subject = chapter_counts.most_common(1)[0][0] if chapter_counts else None
    recent: list[str] = []
    for index, para in enumerate(paras, 1):
        speaker = _speaker(para, known)
        names = _names_in(para, known)
        if speaker and speaker not in names:
            names.append(speaker)
        # 「她妈」在周大勇谈闺女的段落里：主语归周大勇，而不是本章出现最多的陈默
        subject = speaker or default_subject
        if re.search(r"闺女|小雨|她妈", para) and "周大勇" in known \
                and "周大勇" in text:
            subject = "周大勇"
        claims.extend(_relation_claims(
            para, index, chapter, speaker, names, recent, subject))
        claims.extend(_money_claims(para, index, chapter, speaker, subject, names))
        claims.extend(_item_claims(para, index, chapter, names, recent))
        claims.extend(_rule_claims(para, index, chapter))
        claims.extend(_clock_claims(para, index, chapter))
        claims.extend(_travel_claims(para, index, chapter))
        claims.extend(_local_deadline_claims(para, index, chapter))
        claims.extend(_scene_claims(para, index, chapter))
        recent = (recent + names)[-6:]
    return claims


def _first_chapter(chapters: list[int]) -> int | None:
    return min(chapters) if chapters else None


def _latest_chapter(chapters: list[int]) -> int | None:
    return max(chapters) if chapters else None


def _apply_canon_overrides(ledger: dict, overrides: dict | None) -> None:
    """作者校正：把 plot_bible.continuity_overrides 覆盖到 canon 上。

    这是「不改正文、只改平台事实」的入口：当旧稿里同一事实有两个版本，
    作者选定一个后写在这里，后续章节的提示词与检查都以它为准。
    """
    if not isinstance(overrides, dict) or not overrides:
        return
    canon = ledger.setdefault("canon", {})
    for obj, info in (overrides.get("relations") or {}).items():
        if not isinstance(info, dict):
            continue
        if str(obj).endswith(":妻子"):
            state = info.get("state") or "alive"
            detail = {
                "subject": info.get("subject") or str(obj)[:-3],
                "relation": "wife", "state": state,
            }
            canon.setdefault("relations", {})[obj] = state
        else:
            relation = info.get("relation") or "daughter"
            detail = {"subject": info.get("subject") or "",
                      "relation": relation}
            canon.setdefault("relations", {})[obj] = relation
        canon.setdefault("relations_detail", {})[obj] = detail
    for key, status in (overrides.get("money") or {}).items():
        canon.setdefault("money", {})[key] = status
    for item, data in (overrides.get("items") or {}).items():
        if not isinstance(data, dict):
            continue
        target = canon.setdefault("items", {}).setdefault(item, {})
        if data.get("holder"):
            target["holder"] = data["holder"]
        if data.get("count") is not None:
            target["count"] = data["count"]
    for rule, value in (overrides.get("rules") or {}).items():
        canon.setdefault("rules", {})[rule] = value
    for name, info in (overrides.get("schedule") or {}).items():
        if not isinstance(info, dict) or info.get("minutes") is None:
            continue
        ledger.setdefault("schedule", {})[name] = {
            "chapter": int(info.get("chapter") or 0),
            "minutes": int(info["minutes"]),
            "raw": info.get("raw"),
            "evidence": "作者覆盖",
        }
    ledger["overrides"] = overrides
    ledger["money_stages"] = list(overrides.get("money_stages") or [])


def build_ledger(chapters: list[dict], *, known_names=None,
                 canon_overrides: dict | None = None) -> dict:
    """把若干章正文折成一份「canon + 冲突」台账。

    `chapters`: `[{"chapter": 1, "text": "..."}]`，按章节正序。
    """
    ordered = sorted(
        [c for c in (chapters or []) if c.get("text")],
        key=lambda c: int(c.get("chapter") or 0),
    )
    claims: list[dict] = []
    for row in ordered:
        claims.extend(extract_claims(
            row.get("text") or "", int(row.get("chapter") or 0), known_names))

    ledger: dict = {
        "version": LEDGER_VERSION,
        "chapters": [int(c.get("chapter") or 0) for c in ordered],
        "known_names": sorted({n for n in (known_names or []) if n}),
        "relations": {}, "money": {}, "items": {}, "rules": {},
        "schedule": {}, "conflicts": [], "canon": {},
        "last_state": {},
    }

    # 关系：同一个「对象」出现两种亲属关系 → 冲突
    rel_by_object: dict[str, dict[str, list[dict]]] = defaultdict(
        lambda: defaultdict(list))
    wife_by_subject: dict[str, dict[str, list[dict]]] = defaultdict(
        lambda: defaultdict(list))
    for claim in claims:
        if claim["kind"] != "relation":
            continue
        if claim["relation"] == "wife" and claim.get("value") in ("alive", "dead"):
            key = claim.get("subject") or "?"
            wife_by_subject[key][claim["value"]].append(claim)
        elif claim.get("object"):
            rel_by_object[claim["object"]][claim["relation"]].append(claim)

    for obj, rels in rel_by_object.items():
        values = {k: [c["chapter"] for c in v] for k, v in rels.items()}
        ledger["relations"][obj] = values
        if len(values) > 1:
            ledger["conflicts"].append({
                "kind": "relation", "subject": obj,
                "values": values, "severity": "high",
                "note": f"{obj}在不同章被写成不同亲属关系",
                "evidence": [rels[k][0]["evidence"] for k in values],
            })
    for subject, states in wife_by_subject.items():
        values = {k: [c["chapter"] for c in v] for k, v in states.items()}
        ledger["relations"][f"{subject}:妻子"] = values
        if len(values) > 1:
            ledger["conflicts"].append({
                "kind": "relation", "subject": f"{subject}:妻子",
                "values": values, "severity": "high",
                "note": f"{subject}的妻子在不同章生死相反",
                "evidence": [states[k][0]["evidence"] for k in values],
            })

    # 金额：同一笔费用出现「全款 / 还差」→ 冲突；先合并「手术费」与「周大勇手术费」
    money_by_key: dict[str, dict[str, list[dict]]] = defaultdict(
        lambda: defaultdict(list))
    for claim in claims:
        if claim["kind"] == "money" and claim.get("status"):
            money_by_key[claim["key"]][claim["status"]].append(claim)
    # 同一本书通常只有一条「手术费」主线：把「陈默手术费 / 顾长生手术费」
    # 这类因说话人识别漂移产生的键并入出现次数最多的那个。
    surgery_keys = [k for k in money_by_key if k.endswith("手术费")]
    if len(surgery_keys) > 1:
        target = ("周大勇手术费" if "周大勇手术费" in surgery_keys
                  else max(surgery_keys,
                           key=lambda k: sum(len(v) for v in money_by_key[k].values())))
        for key in surgery_keys:
            if key == target:
                continue
            for status, rows in money_by_key[key].items():
                money_by_key[target][status].extend(rows)
            money_by_key.pop(key, None)
    keys = sorted(money_by_key, key=len, reverse=True)
    for long_key in list(keys):
        for short_key in list(keys):
            if long_key == short_key or short_key not in money_by_key:
                continue
            if long_key.endswith(short_key) and long_key != short_key:
                for status, rows in money_by_key[short_key].items():
                    money_by_key[long_key][status].extend(rows)
                money_by_key.pop(short_key, None)
    for key, states in money_by_key.items():
        current = {
            status: rows for status, rows in states.items()
            if not all(c.get("historical") for c in rows)
        }
        if not current:
            current = states
        values = {k: [c["chapter"] for c in v] for k, v in current.items()}
        ledger["money"][key] = values
        if len(values) > 1:
            ledger["conflicts"].append({
                "kind": "money", "subject": key,
                "values": values, "severity": "high",
                "note": f"{key}的付款状态在不同章互相矛盾",
                "evidence": [current[k][0]["evidence"] for k in values],
            })

    # 物件：按「状态断言 + 交接事件」的时间线走。
    # - 「递给 / 拿走」是合法的持有人变更，更新当前持有人；
    # - 没有交接动作、却写成另一个持有人，才是矛盾。
    item_events: dict[str, list[dict]] = defaultdict(list)
    item_counts: dict[str, dict[int, list[dict]]] = defaultdict(
        lambda: defaultdict(list))
    for claim in claims:
        if claim["kind"] != "item":
            continue
        if claim.get("holder"):
            item_events[claim["item"]].append(claim)
        if claim.get("count") is not None:
            item_counts[claim["item"]][claim["count"]].append(claim)
    for item, events in item_events.items():
        events.sort(key=lambda c: (
            int(c.get("chapter") or 0), int(c.get("paragraph") or 0)))
        holders: dict[str, list[int]] = defaultdict(list)
        current = None
        seen_pairs: set[tuple[str, str]] = set()
        for event in events:
            holder = event["holder"]
            holders[holder].append(event["chapter"])
            changed = bool(event.get("transfer") or event.get("acquire"))
            if current and not changed and current != holder:
                pair = (current, holder)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    ledger["conflicts"].append({
                        "kind": "item", "subject": item,
                        "values": {current: [event["chapter"]],
                                   holder: [event["chapter"]]},
                        "severity": "high",
                        "note": f"{item}的持有人在没有交接动作的情况下变了",
                        "evidence": [event["evidence"]],
                    })
            current = holder
        ledger["items"][item] = {
            "holders": {k: v for k, v in holders.items()},
            "current": current,
        }
    for item, counts in item_counts.items():
        values = {k: [c["chapter"] for c in v] for k, v in counts.items()}
        ledger["items"].setdefault(item, {})["counts"] = values
        if len(values) > 1:
            ledger["conflicts"].append({
                "kind": "item", "subject": f"{item}数量",
                "values": values, "severity": "medium",
                "note": f"{item}的数量在不同章不一致",
                "evidence": [counts[k][0]["evidence"] for k in values],
            })

    # 规则：同一规则出现两种值 → 冲突
    rule_values: dict[str, dict[str, list[dict]]] = defaultdict(
        lambda: defaultdict(list))
    for claim in claims:
        if claim["kind"] == "rule":
            rule_values[claim["rule"]][claim["value"]].append(claim)
    for rule, values in rule_values.items():
        v = {k: [c["chapter"] for c in rows] for k, rows in values.items()}
        ledger["rules"][rule] = v
        if len(v) > 1:
            ledger["conflicts"].append({
                "kind": "rule", "subject": rule,
                "values": v, "severity": "low",
                "note": f"{rule}在不同章的表述互相矛盾",
                "evidence": [values[k][0]["evidence"] for k in v],
            })

    # 手术 / 截止：取最后一次明确值（「手术到达」不参与手术时间裁决）
    schedules: dict[str, dict] = {}
    for claim in claims:
        if claim["kind"] in ("schedule", "deadline"):
            name = claim.get("name") or "送单截止"
            prev = schedules.get(name)
            if prev is None or claim["chapter"] >= prev["chapter"]:
                schedules[name] = {
                    "chapter": claim["chapter"], "minutes": claim["minutes"],
                    "raw": claim.get("raw"), "evidence": claim.get("evidence"),
                }
    ledger["schedule"] = schedules

    # canon：多数值优先，平票取最新
    canon: dict = {"relations": {}, "relations_detail": {},
                   "money": {}, "items": {}, "rules": {}}
    for obj, values in ledger["relations"].items():
        counts = Counter({k: len(v) for k, v in values.items()})
        best = max(counts.items(), key=lambda kv: (kv[1], _latest_chapter(values[kv[0]]) or 0))
        canon["relations"][obj] = best[0]
        if obj.endswith(":妻子"):
            canon["relations_detail"][obj] = {
                "subject": obj[:-3], "relation": "wife",
                "state": best[0],
            }
        else:
            subject = ""
            if rel_by_object.get(obj):
                rows = rel_by_object[obj].get(best[0]) or []
                if rows:
                    subject = rows[0].get("subject") or ""
            canon["relations_detail"][obj] = {
                "subject": subject, "relation": best[0],
            }
    for key, values in ledger["money"].items():
        counts = Counter({k: len(v) for k, v in values.items()})
        best = max(counts.items(), key=lambda kv: (kv[1], _latest_chapter(values[kv[0]]) or 0))
        canon["money"][key] = best[0]
    for item, data in ledger["items"].items():
        current = data.get("current")
        if current:
            canon["items"].setdefault(item, {})["holder"] = current
        if data.get("counts"):
            counts = data["counts"]
            best = max(counts.items(), key=lambda kv: (len(kv[1]), _latest_chapter(kv[1]) or 0))
            canon["items"].setdefault(item, {})["count"] = best[0]
    for rule, values in ledger["rules"].items():
        counts = Counter({k: len(v) for k, v in values.items()})
        canon["rules"][rule] = counts.most_common(1)[0][0]
    ledger["canon"] = canon
    _apply_canon_overrides(ledger, canon_overrides)

    # 最后一章末尾状态：给下一章开头做接续
    if ordered:
        last_text = ordered[-1].get("text") or ""
        last_claims = extract_claims(
            last_text, int(ordered[-1].get("chapter") or 0), known_names)
        tail = "\n".join(
            [p for p in last_text.split("\n") if p.strip()][-3:])
        clocks = [c for c in last_claims
                  if c["kind"] == "clock" and not c.get("reference")]
        scenes = [c for c in last_claims
                  if c["kind"] == "scene" and not c.get("reference")]
        last_state = {"chapter": int(ordered[-1].get("chapter") or 0)}
        if clocks:
            last_state["time"] = clocks[-1]["raw"]
        if scenes:
            last_state["location"] = scenes[-1]["location"]
        last_state["tail"] = tail[:200]
        ledger["last_state"] = last_state
    return ledger


def _money_status_label(status: str) -> str:
    return {"short": "还差钱", "full": "已付全款", "half": "只付了一半"}.get(
        status, status)


def _rule_value_label(value: str) -> str:
    return {
        "gain": "救人会得到时间", "loss": "救人会损失自己的时间",
        "transfer": "会把死期转给别人",
        "avoid": "零点前后不要靠近归零者",
    }.get(value, value)


def render_ledger_block(ledger: dict, *, max_lines: int = 14) -> str:
    """把台账渲染成写前提示块；空台账返回空串。"""
    if not ledger or not ledger.get("chapters"):
        return ""
    lines = ["【连续性硬事实（已落库，本章必须遵守；冲突处按“以…为准”写）】"]
    canon = ledger.get("canon") or {}
    detail = canon.get("relations_detail") or {}

    rels = canon.get("relations") or {}
    if rels:
        items = []
        for obj, relation in list(rels.items())[:6]:
            info = detail.get(obj) or {}
            if obj.endswith(":妻子"):
                subject = info.get("subject") or obj[:-3]
                state = "在世" if relation == "alive" else "已故"
                items.append(f"{subject}的妻子{state}")
            else:
                subject = info.get("subject") or ""
                label = _REL_LABEL.get(relation, relation)
                items.append(f"{obj}是{subject}的{label}" if subject else f"{obj}是{label}")
        lines.append("- 人物关系：" + "；".join(items) + "。")

    money = canon.get("money") or {}
    if money:
        items = [f"{k}{_money_status_label(v)}" for k, v in list(money.items())[:4]]
        lines.append("- 金额：" + "；".join(items) + "。")
    stages = ledger.get("money_stages") or []
    if stages:
        lines.append("- 手术费分阶段：" + "；".join(str(s) for s in stages[:6]) + "。")

    items = canon.get("items") or {}
    if items:
        parts = []
        for name, data in list(items.items())[:6]:
            if data.get("holder"):
                parts.append(f"{name}在{data['holder']}手里")
            if data.get("count") is not None:
                parts.append(f"{name}数量为{data['count']}")
        if parts:
            lines.append("- 物件：" + "；".join(parts) + "。")

    rules = canon.get("rules") or {}
    if rules:
        parts = [f"{rule}：{_rule_value_label(value)}"
                 for rule, value in list(rules.items())[:4]]
        lines.append("- 规则：" + "；".join(parts) + "。")

    schedules = ledger.get("schedule") or {}
    if schedules:
        parts = []
        for name, info in schedules.items():
            minutes = info.get("minutes")
            if minutes is None or name == "手术到达":
                continue
            parts.append(f"{name} {minutes // 60:02d}:{minutes % 60:02d}")
        if parts:
            lines.append("- 时间锚点：" + "；".join(parts) + "。")

    last = ledger.get("last_state") or {}
    if last.get("chapter"):
        pieces = [f"上一章为第{last['chapter']}章"]
        if last.get("time"):
            pieces.append(f"结尾时间「{last['time']}」")
        if last.get("location"):
            pieces.append(f"结尾地点「{last['location']}」")
        lines.append(
            "- " + "，".join(pieces)
            + "；本章从这之后接，若时间/地点有跳跃，开头一句要交代清楚。")

    # 冲突项：明确列出「不要采用」的旧写法
    conflicts = ledger.get("conflicts") or []
    if conflicts:
        notes = []
        for conflict in conflicts[:6]:
            values = conflict.get("values") or {}
            if len(values) < 2:
                continue
            kind = conflict.get("kind")
            keep = (canon.get("relations") if kind == "relation"
                    else canon.get("money") if kind == "money"
                    else canon.get("rules") if kind == "rule"
                    else {}).get(conflict.get("subject"))
            if kind == "item" and str(conflict.get("subject") or "").endswith("数量"):
                keep = ((canon.get("items") or {})
                        .get(str(conflict["subject"])[:-2]) or {}).get("count")
            losers = [k for k in values if k != keep]
            if not losers:
                continue
            if kind == "relation":
                if str(conflict.get("subject") or "").endswith(":妻子"):
                    losers = ["在世" if x == "alive" else "已故" for x in losers]
                    keep_label = ("在世" if keep == "alive" else "已故") if keep else ""
                else:
                    losers = [_REL_LABEL.get(x, x) for x in losers]
                    keep_label = _REL_LABEL.get(keep, keep) if keep else ""
            elif kind == "money":
                losers = [_money_status_label(x) for x in losers]
                keep_label = _money_status_label(keep) if keep else ""
            elif kind == "rule":
                losers = [_rule_value_label(x) for x in losers]
                keep_label = _rule_value_label(keep) if keep else ""
            else:
                keep_label = str(keep)
            notes.append(
                f"{conflict.get('subject')}：以「{keep_label}」为准，不要写「{('、'.join(map(str, losers)))}」")
        if notes:
            lines.append("- 冲突裁决：" + "；".join(notes) + "。")

    return "\n".join(lines[:max_lines + 1])


def _sentence_around(text: str, pos: int, radius: int = 60) -> str:
    """取命中位置附近的一段原文，作为冲突证据（换行压成空格）。"""
    start = max(0, int(pos) - radius)
    end = min(len(text), int(pos) + radius)
    return text[start:end].replace("\n", " ").strip()


def _conflict(kind: str, severity: str, subject: str, canon: str,
              got: str, evidence: str, paragraph: int | None = None) -> dict:
    return {
        "kind": kind, "severity": severity, "subject": subject,
        "canon": canon, "got": got, "evidence": (evidence or "")[:200],
        "paragraph": paragraph,
    }


def check_continuity(text: str, ledger: dict, *, chapter: int | None = None,
                     prior_text: str | None = None) -> dict:
    """用台账检查一章正文；返回 `{"checked", "conflicts", "high", ...}`。"""
    result = {
        "version": LEDGER_VERSION, "checked": False, "conflicts": [],
        "high": 0, "medium": 0, "low": 0,
    }
    if not text or not ledger:
        return result
    result["checked"] = True
    chapter = int(chapter or (max(ledger.get("chapters") or [0]) + 1))
    # 人名优先取台账建库时的已知名单：只从 relations/items 的键反推会漏掉
    # 陈默、林甜甜这类「只持有物件/只说话、不在关系表里」的角色，导致
    # 金额与物件的持有人无法识别，冲突被静默放过。
    known = {n for n in (ledger.get("known_names") or []) if n}
    for obj in (ledger.get("relations") or {}):
        known.add(obj.replace(":妻子", ""))
    # 只补「物品持有人」，**不能**把物品名（杯/小票/黑伞）当人名加进来。
    # 旧写法 `known.update(items.keys())` 让「黑伞」成了合法人名，于是
    # 「杯在他怀里」的代词规则把 recent_names 里的「黑伞」认成持有人，
    # 报出「杯（台账陈默，本章黑伞）」这种 high 冲突——真机第 34 章重写
    # 因此被连续性守卫拦下、整章无法落库。
    for data in (ledger.get("items") or {}).values():
        if isinstance(data, dict):
            known.update(h for h in (data.get("holders") or {}) if h)
    claims = extract_claims(text, chapter, known)

    # 独立成段的「07:42。」「05:31。」常是倒计时读数；若相邻段落提到
    # 数字/倒计时/头顶，就不把它当成叙事当前时间。
    paras = text.split("\n")
    for claim in claims:
        if claim["kind"] != "clock" or claim.get("reference"):
            continue
        if len((claim.get("evidence") or "").strip()) > 14:
            continue
        idx = int(claim.get("paragraph") or 0)
        window = " ".join(paras[max(0, idx - 4):min(len(paras), idx + 2)])
        if re.search(r"数字|倒计时|头顶|读秒", window):
            claim["reference"] = True

    canon = ledger.get("canon") or {}

    # 关系
    for claim in claims:
        if claim["kind"] != "relation":
            continue
        if claim["relation"] == "wife" and claim.get("value") in ("alive", "dead"):
            key = f"{claim.get('subject')}:妻子"
            expected = (canon.get("relations") or {}).get(key)
            if expected and expected != claim["value"]:
                result["conflicts"].append(_conflict(
                    "relation", "high", key,
                    "在世" if expected == "alive" else "已故",
                    "在世" if claim["value"] == "alive" else "已故",
                    claim["evidence"], claim.get("paragraph")))
            continue
        obj = claim.get("object")
        if not obj:
            continue
        expected = (canon.get("relations") or {}).get(obj)
        if expected and expected != claim["relation"]:
            result["conflicts"].append(_conflict(
                "relation", "high", obj,
                _REL_LABEL.get(expected, expected),
                _REL_LABEL.get(claim["relation"], claim["relation"]),
                claim["evidence"], claim.get("paragraph")))

    # 金额
    for claim in claims:
        if claim["kind"] != "money" or not claim.get("status"):
            continue
        expected = (canon.get("money") or {}).get(claim["key"])
        if expected and expected != claim["status"]:
            result["conflicts"].append(_conflict(
                "money", "high", claim["key"],
                _money_status_label(expected), _money_status_label(claim["status"]),
                claim["evidence"], claim.get("paragraph")))

    # 物件
    for claim in claims:
        if claim["kind"] != "item":
            continue
        expected = ((canon.get("items") or {}).get(claim["item"]) or {})
        if claim.get("holder") and expected.get("holder") \
                and not (claim.get("transfer") or claim.get("acquire")) \
                and expected["holder"] != claim["holder"]:
            result["conflicts"].append(_conflict(
                "item", "high", claim["item"], expected["holder"],
                claim["holder"], claim["evidence"], claim.get("paragraph")))
        if claim.get("count") is not None and expected.get("count") is not None \
                and expected["count"] != claim["count"]:
            result["conflicts"].append(_conflict(
                "item", "medium", f"{claim['item']}数量",
                str(expected["count"]), str(claim["count"]),
                claim["evidence"], claim.get("paragraph")))

    # 规则
    for claim in claims:
        if claim["kind"] != "rule":
            continue
        expected = (canon.get("rules") or {}).get(claim["rule"])
        if expected and expected != claim["value"]:
            result["conflicts"].append(_conflict(
                "rule", "low", claim["rule"],
                _rule_value_label(expected), _rule_value_label(claim["value"]),
                claim["evidence"], claim.get("paragraph")))

    # 章内时钟单调性（跳过小票/杯底/订单上的参考时间，只比叙述当前时间）
    clocks = [c for c in claims
              if c["kind"] == "clock" and not c.get("reference")]
    day_by_para = _day_sequence_by_paragraph(text)
    flashback = re.compile(r"昨晚|昨天|前天|回忆|想起|闪回|梦里|上一次|上回")
    for prev, cur in zip(clocks, clocks[1:]):
        prev_day = day_by_para.get(int(prev.get("paragraph") or 0), prev.get("day"))
        cur_day = day_by_para.get(int(cur.get("paragraph") or 0), cur.get("day"))
        # 前一段没写「第几天」时按第 1 天处理；当前段明确进入第 N 天
        # （N>1）就属于跨天，不能拿 01:45 和昨天的 14:00 比。
        baseline_day = prev_day if prev_day is not None else 1
        if cur_day is not None and cur_day != baseline_day:
            continue  # 跨天：01:45 不早于昨天的 14:00
        if cur["minutes"] + 5 < prev["minutes"]:
            context = cur.get("evidence") or ""
            if flashback.search(context):
                continue
            conflict = _conflict(
                "clock", "high", "章内时间倒退",
                f"{prev['minutes'] // 60:02d}:{prev['minutes'] % 60:02d}",
                f"{cur['minutes'] // 60:02d}:{cur['minutes'] % 60:02d}",
                context, cur.get("paragraph"))
            # 同时保留前一个锚点所在句，复核时不必只靠截断后的当前段。
            conflict["prev_evidence"] = prev.get("evidence") or ""
            conflict["prev_paragraph"] = prev.get("paragraph")
            result["conflicts"].append(conflict)

    # 截止时间：已到截止仍说「还有时间」，或出发 + 车程 > 截止
    travels = [c for c in claims if c["kind"] == "travel"]
    deadlines = [c for c in claims if c["kind"] == "deadline"]
    deadline = deadlines[-1]["minutes"] if deadlines else None
    if deadline is None:
        sched = (ledger.get("schedule") or {}).get("送单截止")
        deadline = sched.get("minutes") if sched else None
    if deadline is not None and clocks:
        last = clocks[-1]["minutes"]
        # 「还有时间」是明确的剩余时间声明，到点即冲突；
        # 「来得及/赶得上」在正好到点时常用来描述「刚好卡点完成」，
        # 只在严格过点后才算冲突，避免把 03:00 的「送达完成」误判成
        # 「还有时间」。匹配句会写进证据，便于事后核对。
        matched = re.search(r"还有时间", text)
        if matched is None and last > deadline:
            # 「没来得及」是没赶上，不是「还有时间」；否定式不能当成截止声明。
            matched = re.search(r"(?<!没)来得及|赶得上", text)
        if last >= deadline and matched:
            result["conflicts"].append(_conflict(
                "clock", "high", "截止后仍称还有时间",
                f"{deadline // 60:02d}:{deadline % 60:02d}",
                f"{last // 60:02d}:{last % 60:02d}",
                _sentence_around(text, matched.start()), None))
        # 用「车程所在段」的当前时刻判断出发，而不是全章最后一个时钟：
        # 「三点整……骑过来不到十分钟」是事后陈述，不代表三点才出发。
        for tr in travels:
            same_para = [c for c in clocks if c["paragraph"] == tr["paragraph"]]
            prior_clocks = [c for c in clocks if c["paragraph"] < tr["paragraph"]]
            if same_para:
                start = same_para[0]["minutes"]
            elif prior_clocks:
                start = prior_clocks[-1]["minutes"]
            else:
                continue
            # 已过截止后的行程不再是在「赶这一单」：04:20 去殡仪馆不该拿
            # 03:00 的送单截止来判。截止后的「还有时间」由上面那条单独处理。
            if start > deadline:
                continue
            # 只比较同一段夜间窗口：早上出发去赶次日 03:00 的单不算“赶不上”。
            same_night = start <= deadline + 180 or start >= 20 * 60
            if tr["minutes"] and same_night and start + tr["minutes"] > deadline:
                result["conflicts"].append(_conflict(
                    "clock", "high", "出发后赶不上截止",
                    f"{deadline // 60:02d}:{deadline % 60:02d}",
                    f"{start // 60:02d}:{start % 60:02d} + {tr['minutes']}分钟",
                    tr["evidence"], tr.get("paragraph")))
                break

    # 章内自定截止：出发时刻 + 车程 > 「X点之前到」
    local_deadlines = [c for c in claims if c["kind"] == "local_deadline"]
    for tr in travels:
        same_para = [c for c in clocks if c["paragraph"] == tr["paragraph"]]
        prior_clocks = [c for c in clocks if c["paragraph"] < tr["paragraph"]]
        if same_para:
            start = same_para[0]["minutes"]
        elif prior_clocks:
            start = prior_clocks[-1]["minutes"]
        else:
            continue
        later = [d for d in local_deadlines if d["paragraph"] >= tr["paragraph"]]
        if not later:
            continue
        target = later[0]
        target_min = target["minutes"]
        while target_min < start - 6 * 60:
            target_min += 12 * 60
        if start + tr["minutes"] > target_min:
            result["conflicts"].append(_conflict(
                "clock", "high", "车程赶不上自定截止",
                f"{target_min // 60:02d}:{target_min % 60:02d}",
                f"{start // 60:02d}:{start % 60:02d} + {tr['minutes']}分钟",
                tr["evidence"], tr["paragraph"]))

    # 手术时间：台账写 08:00，正文却把手术写成凌晨正在做。
    # 只认「正在发生」的明确表述；「八点才进手术室」「进不了手术室」
    # 「门口有门禁」都是计划/静态事实，不构成时间冲突。
    surgery = (ledger.get("schedule") or {}).get("手术")
    if surgery and surgery.get("minutes", 0) >= 6 * 60:
        surgery_text = f"{surgery['minutes'] // 60:02d}:{surgery['minutes'] % 60:02d}"
        happening = re.search(
            r"(?:正在|已经在|里面)(?:做|进行)?手术"
            r"|(?:刚|刚刚|已经|现在)(?:进|推进)了?手术室"
            r"|手术(?:正在|还在)进行",
            text)
        if happening and clocks \
                and clocks[-1]["minutes"] < surgery["minutes"] - 60:
            result["conflicts"].append(_conflict(
                "schedule", "high", "手术时间",
                surgery_text, "正文把手术写成当前正在发生",
                _sentence_around(text, happening.start()), None))

    # 场景接续：上一章结尾地点 vs 本章开头地点
    if prior_text:
        prior_claims = extract_claims(prior_text, max(0, chapter - 1), known)
        prior_scenes = [c for c in prior_claims
                        if c["kind"] == "scene" and not c.get("reference")]
        prior_clocks = [c for c in prior_claims
                        if c["kind"] == "clock" and not c.get("reference")]
        head_scenes = [c for c in claims
                       if c["kind"] == "scene" and not c.get("reference")][:2]
        head_clocks = clocks[:2]
        if prior_scenes and head_scenes:
            if prior_scenes[-1]["location"] != head_scenes[0]["location"]:
                gap = None
                if prior_clocks and head_clocks:
                    gap = abs(prior_clocks[-1]["minutes"] - head_clocks[0]["minutes"])
                    gap = min(gap, 24 * 60 - gap)
                if gap is not None and gap <= 30:
                    result["conflicts"].append(_conflict(
                        "scene", "medium", "章界地点",
                        prior_scenes[-1]["location"], head_scenes[0]["location"],
                        "上一章结尾与本章开头地点不同，时间间隔不超过 30 分钟",
                        head_scenes[0].get("paragraph")))

    result["high"] = sum(1 for c in result["conflicts"] if c["severity"] == "high")
    result["medium"] = sum(1 for c in result["conflicts"] if c["severity"] == "medium")
    result["low"] = sum(1 for c in result["conflicts"] if c["severity"] == "low")
    return result


def render_conflict_evidence(check: dict, limit: int = 8) -> str:
    """把检查结果渲染成可回喂模型的证据文本。"""
    lines: list[str] = []
    for conflict in (check.get("conflicts") or [])[:limit]:
        lines.append(
            f"- [{conflict['severity']}] {conflict['kind']}：{conflict['subject']}；"
            f"台账要求「{conflict['canon']}」，本章写成「{conflict['got']}」；"
            f"原文：{conflict['evidence']}"
        )
    return "\n".join(lines)


#: 定向改写的验收口径（与用户约定的「不低于原文 92%」一致）。
_REWRITE_MIN_RATIO = 0.92
_REWRITE_MAX_RATIO = 1.08
_REWRITE_PARAGRAPH_TOLERANCE = 0.10
_REWRITE_DIALOGUE_MIN_RATIO = 0.90
_DIALOGUE_CHARS_RE = re.compile(r"“[^”]*”|「[^」]*」")
_SECTION_END_RE = re.compile(
    r"【\s*(?:本节|本章|全文|全篇)?\s*(?:完|结束|终)\s*】\s*$"
)


class ContinuityBlocked(RuntimeError):
    """本章仍有 high 连续性冲突：不保存，旧正文不动。

    与 `StructureBlocked` / `LengthBlocked` 同一条纪律——在写库前抛出，
    异常自带 `to_dict()`，路由把它翻成 422 + blocked 明细。
    """

    def __init__(self, *, segment_no: int, label: str, check: dict,
                 rewrite: dict | None = None, candidate_text: str | None = None,
                 diagnostics: dict | None = None):
        self.segment_no = int(segment_no)
        self.label = label or f"段{segment_no}"
        self.check = check or {}
        self.rewrite = rewrite
        # 失败候选正文/完整诊断只挂异常对象，供实验脚本与日志留痕；
        # 不进 to_dict()（422 响应不返回整章正文，避免泄漏与体积膨胀）。
        self.candidate_text = candidate_text
        self.diagnostics = diagnostics or {}
        high = int(self.check.get("high") or 0)
        details: list[str] = []
        for conflict in self.check.get("conflicts") or []:
            if conflict.get("severity") != "high":
                continue
            details.append(
                f"{conflict.get('subject')}（台账「{conflict.get('canon')}」，"
                f"本章「{conflict.get('got')}」）")
            if len(details) >= 2:
                break
        suffix = "；".join(details)
        super().__init__(
            f"第 {self.segment_no} 段（{self.label}）没有保存："
            f"连续性检测仍有 {high} 条 high 冲突"
            + (f"：{suffix}" if suffix else "")
        )

    def to_dict(self) -> dict:
        conflicts = [
            {key: conflict.get(key) for key in (
                "kind", "severity", "subject", "canon", "got",
                "evidence", "paragraph", "prev_evidence", "prev_paragraph")}
            for conflict in (self.check.get("conflicts") or [])[:8]
        ]
        return {
            "status": "blocked",
            "blocked_by": "continuity_conflict",
            "segment_no": self.segment_no,
            "chapter_label": self.label,
            "high": int(self.check.get("high") or 0),
            "conflicts": conflicts,
            "rewrite": self.rewrite,
        }


def _strip_output(text: str) -> str:
    """剥掉思维链与常见收尾 marker，只留正文。"""
    text = text or ""
    if " </think>" in text:
        text = text.rsplit(" </think>", 1)[-1]
    text = re.sub(r"^\s*【\s*(?:本章)?正文\s*】\s*\n*", "", text, count=1)
    text = _SECTION_END_RE.sub("", text)
    return text.strip()


def _paragraph_count(text: str) -> int:
    return len([line for line in (text or "").split("\n") if line.strip()])


def _dialogue_chars(text: str) -> int:
    return sum(len(m.group(0)) for m in _DIALOGUE_CHARS_RE.finditer(text or ""))


def _rewrite_prompt(text: str, check: dict, ledger: dict) -> tuple[str, str]:
    """定向改写提示：只改冲突句，禁止新增情节/人物/场景/物品。"""
    ledger_block = render_ledger_block(ledger) or "（无台账）"
    evidence = render_conflict_evidence(check, limit=12) or "（无冲突证据）"
    system = (
        "你是小说连续性校对员。任务不是重写，而是只修矛盾句："
        "保持原有情节、人物、场景、物品和段落顺序，禁止新增任何原文没有的"
        "剧情、设定、人物或场景。只输出修改后的完整正文，不要解释。"
    )
    user = f"""下面是一章正文，连续性台账与冲突证据已列出。

【连续性台账】
{ledger_block}

【冲突证据】
{evidence}

【硬性要求】
1. 只改与上面冲突直接相关的句子；不冲突的句子逐字保留。
2. 不得增删段落；不得改变段落顺序；不得新增人物、场景、物品或情节。
3. 修改后正文字数必须在原文的 92%～108% 之间。
4. 对白引号统一用中文双引号“”。
5. 只输出完整正文，不要目录、不要解释、不要 Markdown 标记。

【原文】
{text}
"""
    return system, user


def continuity_rewrite_once(
    provider,
    text: str,
    check: dict,
    ledger: dict,
    *,
    max_chars: int | None = None,
    chapter: int | None = None,
    prior_text: str | None = None,
) -> tuple[str, dict]:
    """只改冲突句的定向改写；不达标保留原稿。

    与 `simile_rewrite_once` 同一条纪律：最多两次尝试，每一条验收都只看
    可测事实（high 是否下降、字数、段数、对白），任一不满足就丢弃候选稿。
    """
    before_high = int((check or {}).get("high") or 0)
    info = {
        "applied": False, "attempt": 0,
        "before_high": before_high, "after_high": before_high,
        "reason": "",
    }
    if not text or not text.strip():
        info["reason"] = "正文为空"
        return text, info
    if before_high <= 0:
        info["reason"] = "无 high 冲突"
        return text, info

    try:
        from app.style.consistency import length_limits

        limit_max = int(length_limits(max_chars or len(text))["max"])
    except Exception:  # noqa: BLE001 —— 取不到上限时只按原文比例约束
        limit_max = max(len(text), 1)

    before_len = len(text)
    lo = max(1, int(before_len * _REWRITE_MIN_RATIO))
    growth_hi = max(lo + 1, int(before_len * _REWRITE_MAX_RATIO))
    hi = min(limit_max, growth_hi) if limit_max > before_len else growth_hi
    hi = max(hi, lo + 1)
    before_paras = _paragraph_count(text)
    before_dialogue = _dialogue_chars(text)
    before_keys = {
        (conflict.get("kind"), conflict.get("subject"))
        for conflict in (check.get("conflicts") or [])
        if conflict.get("severity") == "high"
    }

    system, user = _rewrite_prompt(text, check, ledger)
    try:
        prov = provider.variant(thinking_off=True, max_tokens=131072)
    except Exception:  # noqa: BLE001
        prov = provider

    last: dict = {"reason": "未执行", "check": None}
    for attempt in (1, 2):
        info["attempt"] = attempt
        user_try = user if attempt == 1 else user + (
            f"\n\n【重试】上一次输出不合格（{last.get('reason')}）。"
            f"这次只改冲突句，其余逐字保留；字数 {lo}–{hi}；不得新增情节。"
        )
        try:
            try:
                got = (prov.chat(system, user_try, temperature=0.25) or "")
            except TypeError:
                got = (prov.chat(system, user_try) or "")
        except Exception as exc:  # noqa: BLE001
            last = {"reason": f"调用失败 {type(exc).__name__}", "check": None}
            continue

        got = _strip_output(got)
        if not got:
            last = {"reason": "空输出", "check": None}
            continue
        if not (lo <= len(got) <= hi):
            last = {"reason": f"字数越界 {len(got)}（允许 {lo}–{hi}）", "check": None}
            continue
        after_paras = _paragraph_count(got)
        if before_paras and not (
            before_paras * (1 - _REWRITE_PARAGRAPH_TOLERANCE)
            <= after_paras
            <= before_paras * (1 + _REWRITE_PARAGRAPH_TOLERANCE)
        ):
            last = {
                "reason": f"段数变化过大 {before_paras} → {after_paras}",
                "check": None,
            }
            continue
        after_dialogue = _dialogue_chars(got)
        if before_dialogue and after_dialogue < before_dialogue * _REWRITE_DIALOGUE_MIN_RATIO:
            last = {"reason": "对白被删减", "check": None}
            continue

        after_check = check_continuity(
            got, ledger, chapter=chapter, prior_text=prior_text)
        after_high = int(after_check.get("high") or 0)
        if after_high >= before_high:
            last = {
                "reason": f"high 未下降 {before_high} → {after_high}",
                "check": after_check,
            }
            continue
        after_keys = {
            (conflict.get("kind"), conflict.get("subject"))
            for conflict in (after_check.get("conflicts") or [])
            if conflict.get("severity") == "high"
        }
        added = after_keys - before_keys
        if added:
            last = {
                "reason": "新增 high 冲突主体：" + "、".join(
                    map(str, sorted(added)[:2])),
                "check": after_check,
            }
            continue

        info.update({
            "applied": True,
            "attempt": attempt,
            "after_high": after_high,
            "before_chars": before_len,
            "after_chars": len(got),
            "reason": "",
            "check": after_check,
        })
        return got, info

    info["reason"] = last.get("reason") or "改写未采纳"
    final_check = last.get("check") or check or {}
    info["after_high"] = int(final_check.get("high") or before_high)
    return text, info
