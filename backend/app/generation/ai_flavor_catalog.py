"""AI 腔规则库（腔调 / 写法 / 排序）——可执行、可与参考语料对账。

## 为什么单独建库

平台原有的 `engine.AI_FLAVOR_PATTERNS` 只覆盖 **32 个固定字面串**（仿佛/显然/
就在这时…），属于「腔调」里最表层的一类；`formulaic.py` 覆盖跨段的模板化
（n-gram、句首、句长）。两层之间缺一类**写法与排序**的判据：

- 写法：破折号/冒号密集、比喻过密、每段结尾升华、三连排比；
- 排序：首先/其次/最后、第一/第二/第三、先下结论再举例。

2026-12 汇总公开讨论里被反复点名的 AI 文特征（虎嗅《AI味，AI到底背不背锅》、
社科院语言所《智能写作的“AI味”问题》、36 氪《网文作者困在 AI 味里》、
晋江/微博读者鉴别帖等），按「腔调 / 写法 / 排序」三类固化成这里的规则。

## 和蒸馏语料怎么共存（本模块最重要的一条）

参考作者自己也可能高频使用「仿佛」、破折号、段尾收束——那是他的风格，
不该被当成 AI 腔。所以每条规则都**先量参考语料**：

    reference_density >= generated_density 且参考侧命中 >= 2
        ⇒ conflict=True（参考作者也这么写）
        ⇒ 不进入强制重写，只留在报告里

没有参考语料时才按「高严重度规则」直接执行。这与 `formulaic.py` 的
参考基线哲学一致：**绝对阈值是拍脑袋，参考作者自己的分布才是标尺**；
也与提示词里既有的「与参考语料规则冲突时（优先级）」一致：去 AI 腔是硬
约束，但「参考作者本来就这么写」的项不硬推。

## 三种判据

- `literal`：多字套话（暮色四合、瞳孔骤缩），按出现次数；
- `regex`：句式模板（不是…而是…、首先…其次…最后）；
- `metric`：密度/占比/变异系数（破折号每千字、段尾升华占比、段长 CV）。

所有规则都是**纯函数**：不吃 db、不发 LLM，可逐条单测。
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable

#: 三个维度的中文名（报告/提示词共用）。
CATEGORY_LABELS: dict[str, str] = {
    "tone": "腔调",
    "prose": "写法",
    "order": "排序",
}

#: 严重度：high 才会进入强制重写；mid 只进报告。
SEVERITY_HIGH = "high"
SEVERITY_MID = "mid"

#: 冲突判定：参考侧密度达到生成侧的多少比例即视为「参考作者也这么写」。
_CONFLICT_RATIO = 0.8
#: 冲突判定需要参考侧至少命中几次（低于此数是偶发，不构成风格）。
_CONFLICT_MIN_HITS = 2

_SENTENCE_DELIM = re.compile(r"[。！？；…\n]+")
_UPLIFT_TAIL = re.compile(
    r"(这才是|这就是|正是|终究是|说到底|归根结底|不过是为了|从来不是|"
    r"的意义|的代价|的底色|的分量|最好的|最贵的)[^。！？]{0,14}$"
)
#: 含单独的「像」：单「像」是中文最常用的比喻词，旧集合只收「像一/像是/
#: 就像」，把「像在报天气预报」这类最典型的 AI 比喻漏掉了。
_SIMILE_MARKERS = re.compile(r"仿佛|彷佛|宛如|犹如|好似|如同|像")
_SEQUENCE_MARKERS = re.compile(r"(首先|其次|再次|最后)[，、：]")
_NUMBERING = re.compile(r"第[一二三四][，、：]")
#: 量词表：用于识别「一张桌子、两把椅子、一台录音笔…」式道具/陈设清点。
_MEASURE_WORDS = (
    "个", "张", "把", "台", "截", "本", "支", "样", "只", "条", "颗", "瓶",
    "袋", "页", "根", "间", "扇", "盏", "枚", "块", "片", "副", "双", "对",
    "位", "名", "件", "套",
)
_ITEM_PATTERN = re.compile(
    rf"[一两二三四五六七八九十]+\s*({'|'.join(_MEASURE_WORDS)})[^，。！？；\n]{{0,8}}"
)
#: 排比式回忆：段首「我记得 / 我还记得 / 我甚至记得 / 我想起 / 记忆里…」。
_RECALL_HEAD = re.compile(
    r"^\s*(?:我)?(?:还|甚至|又)?(?:记得|想起)|^\s*记忆里|^\s*回想起来"
)
#: 同段多说话人对白：同一段里出现「…」「…」/ “…”“…” 连排。
_DIALOGUE_JAM = re.compile(r"[」”]\s*[「“]")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_DELIM.split(text or "") if s.strip()]


def _paragraphs(text: str) -> list[str]:
    # 与 `style/stylometry.paragraphs` 同口径：按任意换行切段。
    # 落库正文自 2026-12 起统一单换行；旧实现只认空行（\n\n），
    # 单换行正文会被当成 1 段，段尾升华/段长整齐/道具清点三项全部失真。
    return [p.strip() for p in (text or "").split("\n") if p.strip()]


def _inventory_paragraphs(paras: list[str]) -> int:
    """道具/陈设清点段数：一段里 ≥3 个「一X…」量词短语且至少 2 种量词。"""
    hits = 0
    for para in paras:
        measures = _ITEM_PATTERN.findall(para)
        if len(measures) >= 3 and len(set(measures)) >= 2:
            hits += 1
    return hits


def _recall_paragraphs(paras: list[str]) -> int:
    """排比式回忆段数：段首以「我记得/我还记得/我甚至记得/我想起…」开头。"""
    return sum(1 for para in paras if _RECALL_HEAD.match(para))


def _dialogue_jam_paragraphs(paras: list[str]) -> int:
    """同段多说话人对白段数：一段里出现「…」「…」连排（两个说话人挤一段）。"""
    return sum(1 for para in paras if _DIALOGUE_JAM.search(para))


def _density(count: int, text: str) -> float:
    chars = max(1, len(text or ""))
    return count / chars * 1000.0


def _paragraph_cv(paras: list[str]) -> tuple[float | None, int]:
    """段长变异系数（只算 ≥10 字的段；不足 5 段返回 None）。"""
    lens = [len(p) for p in paras if len(p) >= 10]
    if len(lens) < 5:
        return None, len(lens)
    mean = sum(lens) / len(lens)
    if mean <= 0:
        return None, len(lens)
    var = sum((x - mean) ** 2 for x in lens) / len(lens)
    return (var ** 0.5) / mean, len(lens)


@dataclass(frozen=True)
class Rule:
    """一条 AI 腔规则。

    `metric` 决定怎么量：
    - literal / regex：`value` = 命中次数；
    - dash_density / punct_density / simile_density：`value` = 每千字次数；
    - uplift_ratio：`value` = 段尾升华段占比（0–1）；
    - paragraph_cv：`value` = 段长变异系数（越低越机械，用 `<` 判定）；
    - sequence_markers：`value` = 不同序数词个数（首先/其次/最后…）。
    """

    id: str
    label: str
    category: str
    severity: str
    metric: str
    pattern: str = ""
    threshold: float = 1.0
    #: metric=paragraph_cv 时为 True：低于阈值才算命中（越整齐越可疑）。
    lower_is_bad: bool = False
    hint: str = ""


#: 规则清单。阈值刻意保守：宁可漏报，也不把正常叙事硬判成 AI 腔。
RULES: tuple[Rule, ...] = (
    # ── 腔调：套话与模板情绪 ──────────────────────────────────────────
    Rule("t_muse", "暮色四合", "tone", SEVERITY_MID, "literal",
         pattern="暮色四合", threshold=1,
         hint="直接写光线的变化或人物的动作，不套时间成语。"),
    Rule("t_air_freeze", "空气凝固式套话", "tone", SEVERITY_HIGH, "literal",
         pattern="空气仿佛凝固", threshold=1,
         hint="写在场的人谁先动、谁没动，不写「空气」。"),
    Rule("t_time_stop", "时间静止式套话", "tone", SEVERITY_HIGH, "literal",
         pattern="时间仿佛静止", threshold=1,
         hint="删掉这句判断，用动作的停顿本身表现静止。"),
    Rule("t_pupil", "瞳孔骤缩", "tone", SEVERITY_HIGH, "literal",
         pattern="瞳孔骤缩", threshold=1,
         hint="用手的动作、呼吸或退半步来表现受惊。"),
    Rule("t_eye_flash", "眼底闪过一丝", "tone", SEVERITY_HIGH, "literal",
         pattern="眼底闪过一丝", threshold=1,
         hint="写他接下来做了什么，不替读者总结情绪。"),
    Rule("t_negation", "不是……而是……", "tone", SEVERITY_HIGH, "regex",
         pattern=r"不是[^。！？；\n]{1,18}而是", threshold=3,
         hint="否定转折是 AI 的高频骨架；直接写是的那一面。"),
    Rule("t_wuwei", "五味杂陈", "tone", SEVERITY_MID, "literal",
         pattern="五味杂陈", threshold=1,
         hint="写一个具体的身体反应或动作，不列情绪清单。"),
    Rule("t_ice", "如坠冰窟", "tone", SEVERITY_MID, "literal",
         pattern="如坠冰窟", threshold=1,
         hint="写冷从哪儿来、身体哪一处先感觉到。"),
    Rule("t_smile", "嘴角泛起", "tone", SEVERITY_MID, "literal",
         pattern="嘴角泛起", threshold=1,
         hint="笑要有对象和原因，不写孤立的嘴角。"),
    Rule("t_meaningful", "意味深长地", "tone", SEVERITY_MID, "literal",
         pattern="意味深长地", threshold=1,
         hint="把「意味深长」换成他实际说的那句话。"),
    Rule("t_unnotice", "不易察觉地", "tone", SEVERITY_MID, "literal",
         pattern="不易察觉地", threshold=1,
         hint="要么写出来让人看见，要么干脆不写。"),
    Rule("t_lightheavy", "不轻不重地", "tone", SEVERITY_MID, "literal",
         pattern="不轻不重地", threshold=1,
         hint="给一个可比较的力度（像拍灰、像敲门）。"),
    Rule("t_enough", "这就够了", "tone", SEVERITY_MID, "literal",
         pattern="这就够了", threshold=1,
         hint="删掉这句自我总结，停在动作上。"),
    Rule("t_rhetoric", "何尝不是", "tone", SEVERITY_MID, "literal",
         pattern="何尝不是", threshold=1,
         hint="反问式金句最像 AI；改成陈述或直接删。"),
    Rule("t_summary", "说到底/归根结底", "tone", SEVERITY_MID, "regex",
         pattern=r"(说到底|归根结底|总而言之)[，,]", threshold=2,
         hint="叙述里不要作者出来总结；让事件自己收尾。"),
    Rule("t_jargon", "抽象大词", "tone", SEVERITY_MID, "regex",
         pattern=r"(赋能|闭环|抓手|底层逻辑|颗粒度|对齐颗粒)", threshold=2,
         hint="叙事与台词都不说职场黑话；换成具体的人和事。"),
    Rule("t_yuqi", "与其说……不如说……", "tone", SEVERITY_MID, "regex",
         pattern=r"与其说[^，。！？]{1,18}不如说", threshold=1,
         hint="这是评论腔；直接写判断本身。"),
    # ── 写法：标点、比喻、段尾、排比 ────────────────────────────────
    Rule("p_dash", "破折号过密", "prose", SEVERITY_HIGH, "dash_density",
         threshold=3.0,
         hint="破折号每千字不超过 3 处；停顿优先用句号和逗号。参考书实测"
              "云边 0/千、你凭什么 0.1/千、青梅 0.3/千。"),
    Rule("p_uplift", "段尾升华", "prose", SEVERITY_HIGH, "uplift_ratio",
         threshold=0.20,
         hint="段落收在动作、物件或对白上，不要总结拔高。"),
    Rule("p_punct", "冒号分号密集", "prose", SEVERITY_MID, "punct_density",
         threshold=10.0,
         hint="小说不是提纲；一句里不要多个冒号分号。"),
    Rule("p_simile", "比喻过密", "prose", SEVERITY_MID, "simile_density",
         threshold=3.0,
         hint="比喻要少而准；三本言情实测 0.7–2.1/千字，超过 3/千字就该删；"
              "只允许落在具体物件/动作上，不要用比喻解释心理。"),
    Rule("p_parallel", "三连排比/工整对仗", "prose", SEVERITY_MID, "regex",
         pattern=r"(既[^，。]{1,10}又[^，。]{1,10}还|有的[^，。]{1,12}有的[^，。]{1,12}有的)",
         threshold=1,
         hint="拆掉整齐的三连；长短句交错，留口语毛边。"),
    Rule("p_para_cv", "段落长度过于整齐", "prose", SEVERITY_MID, "paragraph_cv",
         threshold=0.28, lower_is_bad=True,
         hint="段落长短要有变化：该短的地方就一句成段。"),
    Rule("p_inventory", "道具/陈设清点", "prose", SEVERITY_HIGH, "inventory_count",
         threshold=3,
         hint="不要清点陈设与道具：只写推动场景的一两件；动作不要逐个拆解。"),
    # 2026-12-02 降级：排比回忆是合法文学技法（抒情），只有「清单化」才是 AI 腔；
    # mid = 只进质量报告，不强制重写；阈值提到 4 段，给三段式抒情留空间。
    Rule("p_recall_list", "排比式回忆/感官清单", "prose", SEVERITY_MID, "recall_count",
         threshold=4,
         hint="回忆可以抒情，但别连续四段都用「我记得」开头；句式要有变化，不逐条清点。"),
    # 2026-12-02：一段里塞两个人的对白，读者要反复判断谁在说话。只提示不强制改
    # （快节奏对白本身不是错），但命中多时应当让作者看见。
    Rule("p_dialogue_jam", "同段多说话人对白", "prose", SEVERITY_MID,
         "dialogue_jam_count", threshold=5,
         hint="一段只放一个说话人的台词；连续对白必须换行，不要塞进同一段。"),
    # ── 2026-12 人味探查：动作分镜 / 冒号揭示 / 对白访谈化 ─────────────
    Rule("p_gaze", "凝视动作密集", "prose", SEVERITY_MID, "gaze_density",
         threshold=2.5,
         hint="「看着/盯着/看了一眼」全章限次；换别的动作、对白，或直接省略。"),
    Rule("p_opening_repeat", "同主语句首重复", "prose", SEVERITY_MID,
         "opening_repeat", threshold=4,
         hint="相邻段不要都用「X把/X盯着/X没」开头；换主语、换句式，或直接写结果。"),
    Rule("p_colon_reveal", "冒号揭示密集", "prose", SEVERITY_MID,
         "colon_reveal", threshold=3,
         hint="「他看了一眼手机：三点整」拆成两句；信息不要用冒号一次性倒出。"),
    Rule("p_emotion_gesture", "情绪配动作", "prose", SEVERITY_MID,
         "emotion_gesture", threshold=3,
         hint="情绪有上下文撑着时可以直接写；不要每个情绪都配攥手/皱眉/咬唇。"),
    Rule("p_dialogue_explain", "对白解释过满", "prose", SEVERITY_MID,
         "dialogue_explain", threshold=3,
         hint="对白少解释、多留空白；允许人物答非所问、打断、重复。"),
    Rule("p_clue_dump", "线索一次给全", "prose", SEVERITY_MID,
         "clue_dump_count", threshold=1,
         hint="线索不要一次读完：让角色看错、漏掉，或先注意到无关细节。"),
    # ── 排序：分点、结论先行 ────────────────────────────────────────
    Rule("o_sequence", "首先/其次/最后", "order", SEVERITY_HIGH, "sequence_markers",
         threshold=2,
         hint="小说不按条目讲道理；把「首先其次」拆进事件顺序。"),
    Rule("o_numbering", "第一/第二式分点", "order", SEVERITY_MID, "numbering",
         pattern=r"第[一二三四][，、：]", threshold=2,
         hint="不要用编号推进叙事；用时间和因果推进。"),
    Rule("o_conclusion", "结论先行", "order", SEVERITY_MID, "regex",
         pattern=r"(?m)^(总之|总而言之|由此可见|综上)[，,]", threshold=2,
         hint="先给结论再举例是说明文结构；小说从场景切入。"),
)


# ── 逐条度量 ────────────────────────────────────────────────────────────


def _literal_count(text: str, pattern: str) -> int:
    if not pattern:
        return 0
    count = 0
    start = text.find(pattern)
    while start >= 0:
        count += 1
        start = text.find(pattern, start + len(pattern))
    return count


def _regex_count(text: str, pattern: str) -> int:
    if not pattern:
        return 0
    return sum(1 for _ in re.finditer(pattern, text or ""))


def _uplift_stats(paras: list[str]) -> tuple[float, int]:
    """段尾升华：最后一句命中拔高模板的段落数 / 参与统计的段落数。

    4 字起算：独立成段的「这才是代价。」本身就是最典型的升华句，
    用 10 字门槛会正好把它排除掉。
    """
    eligible = [p for p in paras if len(p) >= 4]
    if not eligible:
        return 0.0, 0
    hits = 0
    for para in eligible:
        sentences = _sentences(para)
        if sentences and _UPLIFT_TAIL.search(sentences[-1]):
            hits += 1
    return hits / len(eligible), hits


def _measure(rule: Rule, text: str) -> tuple[float, int]:
    """返回 `(用于判定的值, 原始命中次数)`。"""
    paras = _paragraphs(text)
    if rule.metric == "literal":
        n = _literal_count(text, rule.pattern)
        return float(n), n
    if rule.metric == "regex":
        n = _regex_count(text, rule.pattern)
        return float(n), n
    if rule.metric == "dash_density":
        n = (text or "").count("——")
        return _density(n, text), n
    if rule.metric == "punct_density":
        n = (text or "").count("：") + (text or "").count("；")
        return _density(n, text), n
    if rule.metric == "simile_density":
        n = len(_SIMILE_MARKERS.findall(text or ""))
        return _density(n, text), n
    if rule.metric == "uplift_ratio":
        ratio, n = _uplift_stats(paras)
        return ratio, n
    if rule.metric == "paragraph_cv":
        cv, n = _paragraph_cv(paras)
        return (cv if cv is not None else float("inf")), n
    if rule.metric == "inventory_count":
        n = _inventory_paragraphs(paras)
        return float(n), n
    if rule.metric == "recall_count":
        n = _recall_paragraphs(paras)
        return float(n), n
    if rule.metric == "dialogue_jam_count":
        n = _dialogue_jam_paragraphs(paras)
        return float(n), n
    if rule.metric == "gaze_density":
        n = len(re.findall(r"看着|盯着|看了一眼|看了眼|望了|瞥了", text or ""))
        return _density(n, text), n
    if rule.metric == "opening_repeat":
        starts: Counter = Counter()
        for para in paras:
            if para.startswith(("“", "「")) or len(para) < 4:
                continue
            starts[para[:4]] += 1
        n = max(starts.values()) if starts else 0
        return float(n), n
    if rule.metric == "colon_reveal":
        # 只看「冒号后不是引号」的裸冒号：叙述引出的对白（XX说：“…”）不算
        # 信息倒出。也不依赖句子切分——引号跨句会把整句误伤。
        n = len(re.findall(r"：(?![“「])", text or ""))
        return float(n), n
    if rule.metric == "emotion_gesture":
        n = len(re.findall(
            r"(?:很|非常|有些|有点|十分)[^。！？\n]{0,8}"
            r"(?:怒|气|慌|怕|急|难过|高兴|冷|热)"
            r"[^。！？\n]{0,12}(?:攥|捏|握|咬|皱眉|低头|后退|咽)",
            text or ""))
        return float(n), n
    if rule.metric == "dialogue_explain":
        n = len(re.findall(
            r"“[^”]{0,40}(?:因为|所以|就是|意思是|也就是说)[^”]{0,40}”",
            text or ""))
        return float(n), n
    if rule.metric == "clue_dump_count":
        n = 0
        for para in paras:
            hits = len(re.findall(
                r"小票|杯底|背面|日期|03:00|时间|写着|备注", para))
            if hits >= 3:
                n += 1
        return float(n), n
    if rule.metric == "sequence_markers":
        markers = {m.group(1) for m in _SEQUENCE_MARKERS.finditer(text or "")}
        return float(len(markers)), len(markers)
    if rule.metric == "numbering":
        n = _regex_count(text, rule.pattern or _NUMBERING.pattern)
        return float(n), n
    return 0.0, 0


def _exceeded(rule: Rule, value: float) -> bool:
    if rule.lower_is_bad:
        return value < rule.threshold
    return value >= rule.threshold


def scan(text: str, reference_texts: Iterable[str] | None = None) -> dict:
    """扫描一段正文，返回逐规则命中、是否超标、是否与参考语料冲突。

    Args:
        text: 生成正文。
        reference_texts: 参考语料正文（可选）。给了就做冲突裁决：
            参考侧密度 ≥ 生成侧 × 0.8 且参考侧命中 ≥ 2 ⇒ 视为参考作者
            本来就这么写，不进入强制重写。

    Returns:
        `{"chars", "reference_chars", "rules": [...], "enforced": [...],
        "conflicts": [...]}`。每条规则带 `value/count/threshold/exceeded/
        conflict/reference_value/reference_count/enforced/verdict`。
    """
    refs = [str(t or "") for t in (reference_texts or []) if str(t or "").strip()]
    ref_text = "\n".join(refs)
    has_ref = bool(ref_text)

    rules: list[dict] = []
    for rule in RULES:
        value, count = _measure(rule, text)
        if has_ref:
            ref_value, ref_count = _measure(rule, ref_text)
        else:
            ref_value, ref_count = None, 0
        exceeded = _exceeded(rule, value)
        conflict = False
        if has_ref and exceeded and ref_value is not None:
            if rule.lower_is_bad:
                # 越整齐越可疑：参考侧比生成侧更整齐才算冲突。
                conflict = (
                    ref_value != float("inf")
                    and ref_value <= value
                    and ref_count >= _CONFLICT_MIN_HITS
                )
            else:
                conflict = (
                    ref_value >= value * _CONFLICT_RATIO
                    and ref_count >= _CONFLICT_MIN_HITS
                )
        enforced = bool(
            exceeded and not conflict and rule.severity == SEVERITY_HIGH
        )
        if conflict:
            verdict = "conflict"
        elif exceeded:
            verdict = "hit"
        else:
            verdict = "ok"
        rules.append({
            "id": rule.id,
            "label": rule.label,
            "category": rule.category,
            "severity": rule.severity,
            "metric": rule.metric,
            "value": None if value == float("inf") else round(value, 3),
            "count": count,
            "threshold": rule.threshold,
            "exceeded": exceeded,
            "conflict": conflict,
            "reference_value": (
                None if ref_value in (None, float("inf")) else round(ref_value, 3)
            ),
            "reference_count": ref_count,
            "enforced": enforced,
            "verdict": verdict,
            "hint": rule.hint,
        })

    return {
        "chars": len(text or ""),
        "reference_chars": len(ref_text),
        "rules": rules,
        "enforced": [r for r in rules if r["enforced"]],
        "conflicts": [r for r in rules if r["conflict"]],
    }


def rewrite_reasons(text: str, reference_texts: Iterable[str] | None = None) -> list[str]:
    """强制重写理由；没有强制项返回空列表。

    只输出「超标 + 未被参考语料豁免 + high 严重度」的规则，最多 3 条，
    让重写提示词可以照着具体项改，而不是笼统说一句「去 AI 腔」。
    """
    report = scan(text, reference_texts=reference_texts)
    enforced = sorted(
        report["enforced"],
        key=lambda r: (-float(r["count"]), r["id"]),
    )[:3]
    return [
        f"AI 腔·{CATEGORY_LABELS.get(r['category'], r['category'])}："
        f"{r['label']}（{r['count']} 处）"
        for r in enforced
    ]


def prompt_block() -> str:
    """给系统提示词的固定自查块（与规则库同源，避免两处漂移）。"""
    tone = "、".join(
        r.label for r in RULES if r.category == "tone" and r.severity == SEVERITY_HIGH
    )
    prose = "、".join(
        r.label for r in RULES if r.category == "prose" and r.severity == SEVERITY_HIGH
    )
    order = "、".join(
        r.label for r in RULES if r.category == "order" and r.severity == SEVERITY_HIGH
    )
    return (
        "【AI 腔自查（腔调 / 写法 / 排序）】\n"
        f"- 腔调：避开 {tone} 这类模板情绪与否定转折；情绪用动作、对白、后果承载，"
        "不替人物下判断。\n"
        f"- 写法：避免 {prose}；破折号、冒号、分号节制，比喻少而准，"
        "段落长短要有变化，不堆三连排比与工整对仗。\n"
        f"- 排序：避免 {order} 式分点；小说不是说明文，不从「首先/其次」或结论开始，"
        "不按条目推进，段落收在动作、物件或对白上，不升华、不总结。\n"
        "- 同一个比喻/套话词（像是、仿佛、似乎、宛如、犹如）全章最多用两次；"
        "第三次起换一种写法，或直接写事实。\n"
        "- 不陈设清点、不动作流水账：不要「一张桌子、两把椅子、一台录音笔」式罗列，"
        "只写推动场景的一两件；动作不要逐个拆解（抬头→点行→翻册→推笔），"
        "用结果、反应或一句对白带过。\n"
        "- 回忆可以抒情，但避免连续三段都用「我记得…我还记得…我甚至记得…」开头；"
        "句式要有变化，不要逐条清点回忆。一段里也不要罗列三种以上感官"
        "（看见/听见/闻到/触到）。\n"
        "- 一段只放一个说话人的台词；连续对白必须换行，不要把两个人的对话"
        "塞进同一段（「…」「…」）。\n"
        "- 人味契约（比「别像 AI」更具体）：每章至少 2 处与主线无关的生活细节"
        "或身体感受；至少 1 处对白答非所问/打断/重复；同一反应动作"
        "（盯着/看了一眼/点头）全章不超过 2 次；少用冒号揭示，把信息拆成两句；"
        "每个角色要有自己的句长和回避方式；结尾停在动作、物件或对白上，"
        "不总结情绪、不升华；允许一段低信息密度的闲笔。\n"
        "- 线索不要一次给全：至少让角色看错、漏掉，或先注意到无关细节；"
        "不要把所有小票/日期排成一列一次读完。\n"
        "- 角色不解释隐喻或主题：解释性台词改成动作、反问或不相干的话；"
        "每章至少留一个永远不回收的闲笔（不是伏笔、不推动剧情）。\n"
        "- 例外：【叙事档案】明确把某种手法写成作者惯用技法（借喻自嘲、破折号拆穿内心、"
        "瞳孔反应代替回答）时，可以按档案的用法保留一次；仍不许按 AI 的密度堆叠"
        "（每段都用、每段升华、每段排比）。\n"
    )
