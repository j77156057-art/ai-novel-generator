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
#: 第三档（upgrade2 / U-D）：只计分的**正向**指标，**永不 enforced**
#: （`scan()` 的 `enforced` 只认 `SEVERITY_HIGH` 且只遍历 `RULES`）。
SEVERITY_INFO = "info"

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

# ── upgrade2（U-D / T6.1）：比喻细分、节奏、词面与抒情解耦 ────────────────
#
# 阈值全部标注「起点·需参考语料校准」：这些是**可算**的度量，不是价值判断；
# 冲突裁决（`scan()` 的 reference 侧）才是最终裁判——参考作者也这么写就不判。

#: 判断式/总结式模板（「意象式收束」的反面）。
_JUDGE_MARKERS = re.compile(
    r"这才是|这就是|这正是|意味着|说明|表明|他终于明白|她终于明白|原来|从此|"
    r"正因如此|由此可见|说到底|归根结底"
)
#: 落在实体上的收束：视觉/听觉/触觉/动作类落点。
_CONCRETE_TAIL = re.compile(
    r"(水滴|雨|雪|风|光|影子|灯|烟|气味|味道|声|响|凉|热|烫|冷|酸|疼|"
    r"手|指|掌|肩|背|脚|步|门|窗|桌|碗|杯|纸|铁皮|木|石|布|茶|酒|饭|"
    r"走|停|坐|站|低|抬|握|按|摸|敲|推|拉|开|关|放下|收回|没说话|没说)[^\n]{0,6}$"
)
#: 6 个比喻词（最长优先：`宛如` 不会再被算成 `如`）。
_SIMILE_WORDS = ("如", "像", "仿佛", "宛如", "好似", "如同")
_SIMILE_WORD_RE = re.compile(r"仿佛|宛如|好似|如同|像|如")
#: 隐喻：判断词 + 名词性喻体（「他是一堵墙」「雨成了帘子」）。
_METAPHOR_RE = re.compile(r"(?:是|成了?|变成了?)[^，。！？\n]{1,8}")
#: 借喻的喻体词（保守：只认这一小撮高频物象）。
_BORROWED_HEADS = ("铁", "石头", "刀", "网", "墙", "井", "钟", "锁")
#: 分句切分（与 `p_syllable_rhythm` 的度量口径配套）。
_CLAUSE_SPLIT = re.compile(r"[，,、；;：。！？\n]")
#: 词块切分（无分词器：按标点/空白切块后取 2 字滑窗 bigram）。
_BIGRAM_SPLIT = re.compile(r"[，,、；;：。！？\n…\s「」“”\"]")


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
    # 2026-12-28（Round14）：对白里的「规矩体/格言体/口号体」——近期 AI 短剧
    # 模板台词（“规矩不能坏”“先把规矩立住，路才能越走越宽”“吃了不烧心”）
    # 的典型人机感。只作 mid 提示，不直接硬判；阈值 2 条起记，避免误伤偶发金句。
    Rule("p_dialogue_maxim", "格言/口号式对白", "prose", SEVERITY_MID,
         "dialogue_maxim_count", threshold=2,
         hint="对白里的格言/口号/对仗道理最容易像 AI 短剧模板（“规矩不能坏”"
              "“先把规矩立住，路才能越走越宽”“吃了不烧心”式金句）；"
              "让人物用具体动作、岔开、反问或半截话表态，把判断留给读者。"),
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
    # ── 2026-12 upgrade2：比喻细分 / 比喻词集中 / 节奏 / 词面 ──────────
    # 阈值均为「起点·需参考语料校准」（与 `reference_texts` 冲突裁决配套）。
    Rule("p_simile_type", "明喻依赖", "prose", SEVERITY_MID, "simile_type_ratio",
         threshold=0.75,
         hint="明喻（像/仿佛/宛如…）占全部比喻的比例过高；把一部分改成直陈或动作，"
              "不用比喻解释心理。阈值起点，需参考语料校准。"),
    Rule("p_simile_word", "比喻词集中", "prose", SEVERITY_MID,
         "simile_word_concentration", threshold=0.6,
         hint="比喻词只用一两个（如/像/仿佛）最像 AI；换词或直接写事实。"
              "阈值起点，需参考语料校准。"),
    Rule("p_syllable_rhythm", "分句等长连段", "prose", SEVERITY_MID,
         "clause_length_run", threshold=5,
         hint="连续多个 2–4 字分句等长叠排像节拍器；长短句交错，留口语毛边。"
              "阈值起点，需参考语料校准。"),
    Rule("p_low_freq", "词面过重复", "prose", SEVERITY_MID, "hapax_ratio",
         threshold=0.03, lower_is_bad=True,
         hint="词面反复出现（单现 bigram 比例过低）；用具体名词与动作替换重复词组。"
              "阈值起点，需参考语料校准。"),
)


#: 正向指标（upgrade2 / UD1）：**不进 `RULES`**，**永不 enforced**，**不能被豁免**。
#: 单独成元组 → ① 规则数恰好 39；② `scan()["enforced"]` 的构造只遍历 `RULES`，
#: 「永不进 enforced」在构造上免费成立；③ `routers/deslop.py` 的豁免候选只读
#: `RULES`，正向指标不会被当成可豁免项。
POSITIVE_RULES: tuple[Rule, ...] = (
    Rule("p_lyric_close", "意象式收束", "prose", SEVERITY_INFO, "lyric_close_ratio",
         threshold=0.30,
         hint="段落收在物件、动作或感官上，是正向的抒情承载；本项只计分，"
              "不触发重写。"),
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


def _is_lyric_close(para: str) -> bool:
    """段落是否为「意象式收束」：不判断、不总结，收在实体/留白上。

    度量口径的**唯一**实现（`_lyric_close_ratio` 与 `_locate_paragraphs` 共用）。
    """
    sentences = _sentences(para)
    if not sentences:
        return False
    last = sentences[-1]
    if _UPLIFT_TAIL.search(last) or _JUDGE_MARKERS.search(last):
        return False
    if _CONCRETE_TAIL.search(last):
        return True
    return len(sentences) == 1 and len(para) <= 12


def _lyric_close_ratio(paras: list[str]) -> tuple[float, int]:
    """意象式收束占比（与 `_uplift_stats` 同门槛：段长 ≥4 才参与统计）。"""
    eligible = [p for p in paras if len(p) >= 4]
    if not eligible:
        return 0.0, 0
    hits = sum(1 for para in eligible if _is_lyric_close(para))
    return hits / len(eligible), hits


def _simile_type_stats(text: str) -> tuple[float, int]:
    """明喻数 / 比喻总数（无比喻 → 0.0）；`count` = 明喻数。"""
    source = text or ""
    explicit = list(_SIMILE_MARKERS.finditer(source))
    metaphors = [
        match for match in _METAPHOR_RE.finditer(source)
        if not _SIMILE_MARKERS.search(match.group(0))
    ]
    borrowed = 0
    for sentence in _sentences(source):
        if _SIMILE_MARKERS.search(sentence):
            continue
        if len({head for head in _BORROWED_HEADS if head in sentence}) >= 2:
            borrowed += 1
    total = len(explicit) + len(metaphors) + borrowed
    if total == 0:
        return 0.0, 0
    return len(explicit) / total, len(explicit)


def _simile_word_stats(text: str) -> tuple[float, int]:
    """前 2 个比喻词频次之和 / 比喻词总数（无比喻词 → 0.0）。"""
    counter: Counter = Counter(
        match.group(0) for match in _SIMILE_WORD_RE.finditer(text or "")
    )
    total = sum(counter.values())
    if total == 0:
        return 0.0, 0
    top2 = sum(count for _word, count in counter.most_common(2))
    return top2 / total, total


def _clause_length_run(text: str) -> tuple[float, int]:
    """最长「2–4 字等长分句」连段长度（全局统计量，不可定位）。"""
    best = 0
    run = 0
    prev = -1
    for piece in _CLAUSE_SPLIT.split(text or ""):
        length = len(piece.strip())
        if 2 <= length <= 4:
            if length == prev:
                run += 1
            else:
                run = 1
                prev = length
            if run > best:
                best = run
        else:
            run = 0
            prev = -1
    return float(best), best


def _hapax_bigrams(text: str) -> tuple[float, int]:
    """单现 bigram 数 / bigram 总数（`lower_is_bad`：越低越是重复）。

    无中文分词器 → 与 `ai_detection/cross_chapter._bigrams` 同口径的 2 字滑窗。
    """
    counter: Counter = Counter()
    for chunk in _BIGRAM_SPLIT.split(text or ""):
        for index in range(len(chunk) - 1):
            counter[chunk[index:index + 2]] += 1
    total = sum(counter.values())
    if total == 0:
        return 1.0, 0
    singles = sum(1 for count in counter.values() if count == 1)
    return singles / total, singles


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
    if rule.metric == "dialogue_maxim_count":
        n = _dialogue_maxim_count(text or "")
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
    # ── upgrade2（U-D）新增分支 ─────────────────────────────────────────
    if rule.metric == "lyric_close_ratio":
        return _lyric_close_ratio(paras)
    if rule.metric == "simile_type_ratio":
        return _simile_type_stats(text)
    if rule.metric == "simile_word_concentration":
        return _simile_word_stats(text)
    if rule.metric == "clause_length_run":
        return _clause_length_run(text)
    if rule.metric == "hapax_ratio":
        return _hapax_bigrams(text)
    return 0.0, 0


def _exceeded(rule: Rule, value: float) -> bool:
    if rule.lower_is_bad:
        return value < rule.threshold
    return value >= rule.threshold


# ── 定位能力（A1）────────────────────────────────────────────────────────
#
# 现状 `_measure()` 只返回 `(value, count)`，35 条规则里只有 4 条能进定向重写
# （`deslop_guard._label()` 的四条硬编码正则）。这里补上「指认到句」的能力：
# **RULES / 阈值 / `_measure` / `scan` 一行不改**，只是把 `findall` 换成
# `finditer`，所以 `scan()` 的 value / count / exceeded / conflict / enforced
# 全部不变——这是「定位没有改变判据」的技术保证。
#
# `p_para_cv`（metric=paragraph_cv）**恒返回 []**：段长变异系数是全局统计量，
# 原理上不存在「命中处」，它只作为提示级约束写进重写提示词。

#: 标记句短标签。**键是 rule_id，不是正则**——判定统一走 `locate()`，
#: 这里只决定提示词与前端显示哪个名字。覆盖历史 `deslop_guard._label()` 的
#: 四类，其余规则回落 `Rule.label`。
FLAG_LABELS: dict[str, str] = {
    "p_gaze": "凝视动作",
    "p_colon_reveal": "冒号揭示",
    "p_emotion_gesture": "情绪配动作",
    "p_dialogue_explain": "对白解释",
    "p_dialogue_maxim": "格言式对白",
}

#: `locate()` / `flag_label()` 认全部规则（含 `POSITIVE_RULES`）；`_RULE_ORDER`
#: 只覆盖 `RULES` —— `locate_all()` 只遍历 `RULES`，正向指标不做标记句。
_RULE_BY_ID: dict[str, Rule] = {rule.id: rule for rule in (*RULES, *POSITIVE_RULES)}
_RULE_ORDER: dict[str, int] = {rule.id: index for index, rule in enumerate(RULES)}

#: `p_gaze` / `p_emotion_gesture` / `p_dialogue_explain` / `p_colon_reveal` 的
#: 内联正则。**与 `_measure()` 里的字面量逐字相同**（`_measure` 一行不改，
#: 这里只是把同一条正则提成模块级常量给 `finditer` 用）。
_GAZE_RE = re.compile(r"看着|盯着|看了一眼|看了眼|望了|瞥了")
_EMOTION_GESTURE_RE = re.compile(
    r"(?:很|非常|有些|有点|十分)[^。！？\n]{0,8}"
    r"(?:怒|气|慌|怕|急|难过|高兴|冷|热)"
    r"[^。！？\n]{0,12}(?:攥|捏|握|咬|皱眉|低头|后退|咽)"
)
_DIALOGUE_EXPLAIN_RE = re.compile(
    r"“[^”]{0,40}(?:因为|所以|就是|意思是|也就是说)[^”]{0,40}”"
)
_DIALOGUE_QUOTE_RE = re.compile(r"“([^”]{2,100})”|「([^」]{2,100})」")
_DIALOGUE_MAXIM_PATTERNS = (
    re.compile(
        r"不烧心|贵是贵点|规矩不能(?:坏|丢|破)|不能坏了规矩|先把规矩立住|路才能越走越宽"
        r"|宁可少?[挣钱赚][^。！？]{0,12}(?:也)?不能|人不能(?:没|丢|忘)良心"
    ),
    re.compile(r"怕[^。！？]{0,8}更怕|图它[^。！？]{0,6}|抢得走[^。！？]{0,8}抢不走"),
    re.compile(r"^[^，。！？]{1,10}是[^，。！？]{1,18}，不是[^，。！？]{1,18}$"),
    re.compile(r"是为了[^。！？]{1,20}，不是为了[^。！？]{1,20}"),
    re.compile(r"先[^。！？]{1,10}(?:立住|定下|说清)[^。！？]{0,6}，[^。！？]{0,12}才"),
)


def _dialogue_maxim_spans(text: str) -> list[tuple[int, int]]:
    """在直接引语中定位“格言/口号/对仗道理”式台词（只认明确模板，宁缺毋滥）。"""
    spans: list[tuple[int, int]] = []
    for match in _DIALOGUE_QUOTE_RE.finditer(text or ""):
        content = (match.group(1) or match.group(2) or "").strip()
        core = content.rstrip("。！？!?…")
        if core and any(pattern.search(core) for pattern in _DIALOGUE_MAXIM_PATTERNS):
            spans.append(match.span())
    return spans


def _dialogue_maxim_count(text: str) -> int:
    return len(_dialogue_maxim_spans(text))


_COLON_REVEAL_RE = re.compile(r"：(?![“「])")
_CLUE_WORDS_RE = re.compile(r"小票|杯底|背面|日期|03:00|时间|写着|备注")

#: 与 `deslop_guard._sentences()` 同口径的切句正则（含「残引号并回上一句」）。
_SENT_SPLIT = re.compile(r"(?<=[。！？!?])\s*")

#: 严重度排序：high 在前。
_SEVERITY_RANK = {SEVERITY_HIGH: 0, SEVERITY_MID: 1}


@dataclass(frozen=True)
class Span:
    """一条规则在 text 中的一次命中。"""

    rule_id: str
    label: str
    category: str
    severity: str
    #: 命中单元在 text 中的 `[start, end)`，左闭右开。
    span: tuple[int, int]
    #: 命中句（截断 160 字）。
    sentence: str
    #: 段序号（`paragraph_spans` 的下标，从 0 起）。
    paragraph: int
    #: "token" | "sentence" | "paragraph"
    granularity: str


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """带偏移的切句。

    口径必须与 `deslop_guard._sentences()` **完全一致**（含「残引号并回上一句」）。
    切句口径一旦漂移，标记句会整体消失，而护栏测试用的是 fake provider，
    **测不出来**——所以这条 parity 由测试守着。
    """
    source = text or ""
    pieces: list[tuple[int, int]] = []
    cursor = 0
    for match in _SENT_SPLIT.finditer(source):
        pieces.append((cursor, match.start()))
        cursor = match.end()
    if cursor < len(source):
        pieces.append((cursor, len(source)))

    stripped: list[tuple[int, int]] = []
    for start, end in pieces:
        while start < end and source[start].isspace():
            start += 1
        while end > start and source[end - 1].isspace():
            end -= 1
        if start < end:
            stripped.append((start, end))

    out: list[tuple[int, int]] = []
    for start, end in stripped:
        if out and source[start] in "”」":
            prev_start, _ = out[-1]
            # 闭合引号并回上一句：上一句的 end 扩到该字符之后。
            out[-1] = (prev_start, start + 1)
            rest = start + 1
            while rest < end and source[rest].isspace():
                rest += 1
            if rest < end:
                out.append((rest, end))
        else:
            out.append((start, end))
    return out


def paragraph_spans(text: str) -> list[tuple[int, int]]:
    """带偏移的切段。与 `_paragraphs()` 同口径：按任意换行切，丢弃空段。"""
    source = text or ""
    spans: list[tuple[int, int]] = []
    cursor = 0
    for line in source.split("\n"):
        start, end = cursor, cursor + len(line)
        cursor = end + 1
        while start < end and source[start].isspace():
            start += 1
        while end > start and source[end - 1].isspace():
            end -= 1
        if start < end:
            spans.append((start, end))
    return spans


def _delim_spans(sub: str) -> list[tuple[int, int]]:
    """`_sentences()`（`_SENTENCE_DELIM` 口径）的带偏移版，段内使用。"""
    pieces: list[tuple[int, int]] = []
    cursor = 0
    for match in _SENTENCE_DELIM.finditer(sub):
        pieces.append((cursor, match.start()))
        cursor = match.end()
    if cursor < len(sub):
        pieces.append((cursor, len(sub)))
    out: list[tuple[int, int]] = []
    for start, end in pieces:
        while start < end and sub[start].isspace():
            start += 1
        while end > start and sub[end - 1].isspace():
            end -= 1
        if start < end:
            out.append((start, end))
    return out


def _sentence_containing(
    sents: list[tuple[int, int]],
    start: int,
    end: int,
) -> tuple[int, int] | None:
    for span in sents:
        if span[0] <= start < span[1]:
            return span
    for span in sents:
        if span[0] < end and span[1] > start:
            return span
    return None


def _paragraph_index(paras: list[tuple[int, int]], offset: int) -> int:
    for index, (start, end) in enumerate(paras):
        if start <= offset < end:
            return index
    for index, (start, end) in enumerate(paras):
        if start > offset:
            return max(0, index - 1)
    return max(0, len(paras) - 1)


def _make_span(
    rule: Rule,
    text: str,
    sents: list[tuple[int, int]],
    paras: list[tuple[int, int]],
    start: int,
    end: int,
    granularity: str,
) -> Span:
    sent = _sentence_containing(sents, start, end) or (start, end)
    return Span(
        rule_id=rule.id,
        label=rule.label,
        category=rule.category,
        severity=rule.severity,
        span=(start, end),
        sentence=text[sent[0]:sent[1]].strip()[:160],
        paragraph=_paragraph_index(paras, start),
        granularity=granularity,
    )


def _finditer_spans(pattern, text: str) -> list[tuple[int, int]]:
    return [match.span() for match in re.finditer(pattern, text)]


def _locate_tokens(rule: Rule, text: str, sents, paras) -> list[Span]:
    metric = rule.metric
    if metric == "literal":
        if not rule.pattern:
            return []
        hits = _finditer_spans(re.escape(rule.pattern), text)
    elif metric == "regex":
        if not rule.pattern:
            return []
        hits = _finditer_spans(rule.pattern, text)
    elif metric == "dash_density":
        hits = _finditer_spans("——", text)
    elif metric == "punct_density":
        hits = _finditer_spans(r"[：；]", text)
    elif metric == "simile_density":
        hits = [m.span() for m in _SIMILE_MARKERS.finditer(text)]
    elif metric == "gaze_density":
        hits = [m.span() for m in _GAZE_RE.finditer(text)]
    elif metric == "colon_reveal":
        hits = [m.span() for m in _COLON_REVEAL_RE.finditer(text)]
    elif metric == "emotion_gesture":
        hits = [m.span() for m in _EMOTION_GESTURE_RE.finditer(text)]
    elif metric == "dialogue_explain":
        hits = [m.span() for m in _DIALOGUE_EXPLAIN_RE.finditer(text)]
    elif metric == "dialogue_maxim_count":
        hits = _dialogue_maxim_spans(text)
    elif metric == "sequence_markers":
        hits = [m.span() for m in _SEQUENCE_MARKERS.finditer(text)]
    elif metric == "simile_type_ratio":
        hits = [m.span() for m in _SIMILE_MARKERS.finditer(text)]
    elif metric == "simile_word_concentration":
        counter = Counter(m.group(0) for m in _SIMILE_WORD_RE.finditer(text))
        top2 = {word for word, _count in counter.most_common(2)}
        hits = [m.span() for m in _SIMILE_WORD_RE.finditer(text)
                if m.group(0) in top2]
    elif metric == "numbering":
        hits = _finditer_spans(rule.pattern or _NUMBERING.pattern, text)
    else:
        return []
    return [
        _make_span(rule, text, sents, paras, start, end, "token")
        for start, end in hits
    ]


def _locate_paragraphs(rule: Rule, text: str, sents, paras) -> list[Span]:
    metric = rule.metric
    out: list[Span] = []

    if metric == "opening_repeat":
        starts: Counter = Counter()
        for start, end in paras:
            body = text[start:end]
            if body.startswith(("“", "「")) or len(body) < 4:
                continue
            starts[body[:4]] += 1
        if not starts:
            return []
        # 出现次数最多；并列取字典序最小（与 `Counter.most_common` 的插入序不同）。
        head = min(starts.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        if starts[head] < 2:
            return []
        for start, end in paras:
            body = text[start:end]
            if body.startswith(("“", "「")) or len(body) < 4 or body[:4] != head:
                continue
            sent = _sentence_containing(sents, start, start + 1) or (start, end)
            out.append(_make_span(rule, text, sents, paras, sent[0], sent[1], "paragraph"))
        return out

    for start, end in paras:
        body = text[start:end]
        if metric == "uplift_ratio":
            if len(body) < 4:
                continue
            pieces = _delim_spans(body)
            if not pieces or not _UPLIFT_TAIL.search(body[pieces[-1][0]:pieces[-1][1]]):
                continue
            abs_span = (start + pieces[-1][0], start + pieces[-1][1])
            out.append(_make_span(rule, text, sents, paras,
                                  abs_span[0], abs_span[1], "paragraph"))
            continue
        if metric == "lyric_close_ratio":
            if len(body) < 4 or not _is_lyric_close(body):
                continue
            pieces = _delim_spans(body)
            if not pieces:
                continue
            abs_span = (start + pieces[-1][0], start + pieces[-1][1])
            out.append(_make_span(rule, text, sents, paras,
                                  abs_span[0], abs_span[1], "paragraph"))
            continue
        if metric == "inventory_count":
            measures = _ITEM_PATTERN.findall(body)
            if len(measures) < 3 or len(set(measures)) < 2:
                continue
            first = _ITEM_PATTERN.search(body)
        elif metric == "recall_count":
            if not _RECALL_HEAD.match(body):
                continue
            first = None
        elif metric == "dialogue_jam_count":
            first = _DIALOGUE_JAM.search(body)
            if first is None:
                continue
        elif metric == "clue_dump_count":
            if len(_CLUE_WORDS_RE.findall(body)) < 3:
                continue
            first = _CLUE_WORDS_RE.search(body)
        else:
            continue
        if first is None:
            sent = _sentence_containing(sents, start, start + 1) or (start, end)
        else:
            offset = start + first.start()
            sent = _sentence_containing(sents, offset, offset + 1) or (start, end)
        out.append(_make_span(rule, text, sents, paras, sent[0], sent[1], "paragraph"))
    return out


_PARAGRAPH_METRICS = frozenset({
    "uplift_ratio", "inventory_count", "recall_count",
    "dialogue_jam_count", "clue_dump_count", "opening_repeat",
    "lyric_close_ratio",
})


def locate(text: str, rule_id: str) -> list[Span]:
    """某条规则在 text 中的全部命中位置，按 span 起点升序。

    Args:
        text: 待检正文。
        rule_id: 规则 id。

    Returns:
        命中列表。`p_para_cv` 恒返回 `[]`（全局统计量，原理上不可定位）。

    Raises:
        KeyError: `rule_id` 不存在（fail loud，不返回 `[]` 掩盖写错 id）。
    """
    rule = _RULE_BY_ID[rule_id]
    source = text or ""
    if rule.metric == "paragraph_cv":
        return []
    sents = sentence_spans(source)
    paras = paragraph_spans(source)
    if rule.metric in _PARAGRAPH_METRICS:
        spans = _locate_paragraphs(rule, source, sents, paras)
    else:
        spans = _locate_tokens(rule, source, sents, paras)
    spans.sort(key=lambda item: (item.span[0], item.span[1]))
    return spans


def locate_all(text: str, *, exempt: Iterable[str] = ()) -> list[Span]:
    """全部 36 条可定位规则的命中，按 (规则优先级, span 起点) 排序。

    `exempt` = 已豁免的 **rule_id** 集合（A9）：被豁免的规则不产生标记句。
    缺省 `()` → 与改造前逐字节相同。
    """
    skip = {str(item) for item in (exempt or ()) if str(item)}
    out: list[Span] = []
    for rule in RULES:
        if rule.metric == "paragraph_cv" or rule.id in skip:
            continue
        out.extend(locate(text, rule.id))
    out.sort(key=lambda item: (
        _SEVERITY_RANK.get(item.severity, 9),
        _RULE_ORDER[item.rule_id],
        item.span[0],
    ))
    return out


def flag_label(rule_id: str) -> str:
    """标记句短标签。`FLAG_LABELS` 覆盖历史四类，其余回落 `Rule.label`。"""
    return FLAG_LABELS.get(rule_id) or _RULE_BY_ID[rule_id].label


def scan(text: str, reference_texts: Iterable[str] | None = None,
         *, exempt: Iterable[str] = (),
         include_positive: bool = True) -> dict:
    """扫描一段正文，返回逐规则命中、是否超标、是否与参考语料冲突。

    Args:
        text: 生成正文。
        reference_texts: 参考语料正文（可选）。给了就做冲突裁决：
            参考侧密度 ≥ 生成侧 × 0.8 且参考侧命中 ≥ 2 ⇒ 视为参考作者
            本来就这么写，不进入强制重写。
        exempt: 已豁免的 **rule_id** 集合（A9，不是 label）。被豁免的规则
            **不进 `rules`**（→ 不进 `enforced` / `rewrite_reasons`）。
            豁免先于冲突裁决（`if rule.id in skip: continue` 在最前），
            两者正交。缺省 `()` → 返回结果与改造前**逐字节相同**。
        include_positive: 是否附带 `positive` 键（`POSITIVE_RULES` 的计分，
            **只增不改**、**永不进 `enforced`**）。
            **默认 `True` → 缺省 `scan(text)` 的返回里就带 `"positive"` 键**
            （`p_lyric_close` 的计分）；只有显式 `include_positive=False` 才没有该键，
            且此时返回值与改造前逐字节相同。

    Returns:
        `{"chars", "reference_chars", "rules": [...], "enforced": [...],
        "conflicts": [...], "positive": [...]}` —— **`positive` 缺省就在**
        （`include_positive=True` 是默认值，显式传 `False` 才不出现）。每条规则带 `value/count/threshold/
        exceeded/conflict/reference_value/reference_count/enforced/verdict`。
    """
    refs = [str(t or "") for t in (reference_texts or []) if str(t or "").strip()]
    ref_text = "\n".join(refs)
    has_ref = bool(ref_text)
    # 豁免放在 scan 内部而不是各调用方：scan 有 5 个消费点，写在调用方
    # = 5 处漂移，其中 after 那一路漏了会直接错判护栏。
    skip = {str(item) for item in (exempt or ()) if str(item)}

    def entry(rule: Rule) -> dict:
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
        return {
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
        }

    # `rules` **只**来自 `RULES` → `enforced` 只可能来自 `RULES`（VD6 的构造保证）。
    rules: list[dict] = [entry(rule) for rule in RULES if rule.id not in skip]

    out = {
        "chars": len(text or ""),
        "reference_chars": len(ref_text),
        "rules": rules,
        "enforced": [r for r in rules if r["enforced"]],
        "conflicts": [r for r in rules if r["conflict"]],
    }
    if include_positive:
        out["positive"] = [entry(rule) for rule in POSITIVE_RULES]
    return out


def rewrite_reasons(text: str, reference_texts: Iterable[str] | None = None,
                    *, exempt: Iterable[str] = ()) -> list[str]:
    """强制重写理由；没有强制项返回空列表。

    只输出「超标 + 未被参考语料豁免 + high 严重度」的规则，最多 3 条，
    让重写提示词可以照着具体项改，而不是笼统说一句「去 AI 腔」。
    """
    report = scan(text, reference_texts=reference_texts, exempt=exempt)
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
        "- 生活细节从人物此刻在意的事中取。避免用盯着、看了一眼、点头轮流填充对白间隙。"
        "每个角色要有自己的句长和回避方式；结尾停在动作、物件或对白上，"
        "不总结情绪、不升华；允许一段低信息密度的闲笔。\n"
        "- 线索不要一次给全：至少让角色看错、漏掉，或先注意到无关细节；"
        "不要把所有小票/日期排成一列一次读完。\n"
        "- 角色不解释隐喻或主题：解释性台词改成动作、反问或不相干的话；"
        "闲笔要合乎当下的情境。\n"
        "- 禁止“规矩体/格言体/金句体”对白：人物不许用完整、对仗、可摘抄的格言、口号或人生道理"
        "总结关系/主题（如“规矩不能坏”“先把规矩立住，路才能越走越宽”“吃了不烧心”式模板）；"
        "不要让人物替作者表态或互相宣讲价值观。\n"
        "- 人物要表态、劝人、辩解时，改成具体动作、推诿、反问、答非所问、改口或半截话，"
        "把判断留给读者。每个角色保持自己的句长、称呼与回避方式，不要全员同一种“短句+道理”腔；"
        "不用网络热梗/流行语制造生活感。\n"
        "- 例外：【叙事档案】明确把某种手法写成作者惯用技法（借喻自嘲、破折号拆穿内心、"
        "瞳孔反应代替回答）时，可以按档案的用法保留一次；仍不许按 AI 的密度堆叠"
        "（每段都用、每段升华、每段排比）。\n"
    )
