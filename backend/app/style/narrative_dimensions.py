# -*- coding: utf-8 -*-
"""叙事档案的维度清单与常量（从 `style/narrative.py` 拆出，Round81）。

这些是**产品定义**而不是提炼实现：维度白名单、内置维度定义、
反向禁忌维度、角色声音维度、声音名解析正则。旧蒸馏执行体已冻结；
新引擎（dimension_registry / rule_cards / forbidden_library）与生成侧
只应依赖本模块，不再依赖 8,690 行的旧 `style/narrative.py`。
"""

import re

#: 系统提示里「反向禁忌」段的标题前缀。
FORBIDDEN_SECTION_MARKER = "【反向禁忌"

#: 已停用的维度（2026-11 起）：逐章剧情摘要不是「可复用的场景模板」，
#: 渲染侧每轮只取 1 条，且 `chunk_meta.summary` + `scene_labels` 已覆盖同一用途；
#: 停用后每片少 1 次调用。它仍在历史档案里，但不再进 `NARRATIVE_DIMENSIONS`。
DEPRECATED_DIMENSIONS = ("高频场景模板",)

#: 叙事档案要覆盖的维度（与 writer-novel-style-distiller 的维度设计对齐）。
#: 已停用的维度不在此列，见 `DEPRECATED_DIMENSIONS`。
NARRATIVE_DIMENSIONS = [
    "人物描写手法",
    "对白风格",
    "段落编排",
    "场景构建",
    "情绪表达",
    "节奏控制",
    "世界观呈现",
    # —— v3 新增维度 ——
    "剧情编排模式",
    "角色声音词典",
    "伏笔与悬念设计",
    "文笔量化审计",
    # —— v5 新增维度 ——
    "节拍序列",
    "潜台词模式",
    # —— v8 新增维度（2026-12-07）——
    # 搞怪/幽默手法：语料里的笑点怎么造（内心吐槽/荒诞比喻/错位反应）。
    # 为什么必须单独成维：13 维里没有任何一维回答「怎么让人笑」，搞怪基调
    # 只能靠手写提示词硬塞；而参考语料（《修真聊天群》）的笑点密度是
    # 0.97/千字，这些手法本来就该从语料里提炼出来。
    "幽默手法",
    # —— v9 新增维度（2026-12-07，对齐 StylePrism 28 维的缺口）——
    # 对照 StylePrism（arXiv:2611.27211）的 7 大类 28 个文风维度，现有 14 维
    # 真正缺的是这 4 个。其余（句长/段落结构/跨任务漂移）已被「文笔量化审计」
    # 「段落编排」「文风漂移分析」覆盖，不重复造轮子。
    "比喻与修辞",   # P4：明喻/暗喻/通感/借代，文风指纹的核心
    "用词偏好",     # L1–L5：爱用/回避哪些词、领域词、强调词、模糊语
    "段落过渡",     # D1–D3：怎么起段、怎么收段、怎么衔接
    "语气正式度",   # P1/P2/P5：口语 vs 书面、礼貌策略、确定性
]

#: v9 新增维度的定义（供通用提炼 prompt 使用）。
#:
#: 这 4 维没有专用 prompt 构造器（不像幽默手法那样有专门的分析方向），
#: 用 `_build_dynamic_dimension_prompt` 通用模板 + 这里的定义即可。
#: 定义写得越具体，模型提炼出的规则越可执行。
BUILTIN_DIM_DEFINITIONS: dict[str, str] = {
    "节拍序列": (
        "一场冲突/高潮的 5–7 步结构：铺垫（什么细节暗示冲突）、升温（怎么加压）、"
        "爆发（顶点怎么处理）、余波（怎么收束）、新钩子（怎么引出下一场）。"
        "重点是每步用什么写法推进，不是总结剧情。"
    ),
    "比喻与修辞": (
        "作者怎么打比方、用修辞：明喻（像/如同）、暗喻（是/成了）、"
        "通感（声音有颜色）、借代、夸张、排比。重点看比喻的**取材来源**"
        "（生活化/古典/现代/荒诞）和**密度**，不是复述比喻内容。"
    ),
    "用词偏好": (
        "作者的用词指纹：偏爱哪些动词/形容词/语气词，回避哪些词，"
        "是否爱用四字词、方言词、网络词、行业词；"
        "强调程度（很/极/特别 vs 克制不用程度副词）。"
    ),
    "段落过渡": (
        "段落之间怎么衔接：怎么起段（时间/动作/对白/环境起头）、"
        "怎么收段（动作收/物件收/留白收）、段与段之间靠什么过渡"
        "（时间词/空间移动/话题转折/情绪延续）。"
    ),
    "语气正式度": (
        "叙述与对白的正式程度：口语化还是书面化，"
        "是否用礼貌/委婉说法，语气确定还是留有余地（大概/也许/似乎）。"
    ),
}

#: 有**专用提炼 prompt** 的维度：不再走通用动态模板，否则同一维每片发两次调用。
#: 这里必须与 `extract_narrative_profile` 里专用 prompt 的分支保持同步。
_DEDICATED_PROMPT_DIMS = frozenset({"节拍序列"})


def chunk_call_count(cfg, db, *, first_chunk: bool = False) -> int:
    """一个片会发多少条 LLM 调用（与片内 prompt 构造同源，供增量预估）。

    `first_chunk=True` 时多一条反向禁忌调用（只有全书第一片跑）。
    估算逻辑刻意与 `extract_narrative_profile` 的分支一一对应，
    两边改一处必须同时改另一处。
    """
    from app.style.dimension_registry import active_dimensions

    all_dims = active_dimensions(db)
    tier_dims = [
        dim for dim in all_dims
        if dim in getattr(cfg, "dimensions", tuple(NARRATIVE_DIMENSIONS))
    ]
    if getattr(cfg, "key", "") != TIER_FAST:
        for dim in all_dims:
            if dim not in NARRATIVE_DIMENSIONS and dim not in tier_dims:
                tier_dims.append(dim)
    has_dim = set(tier_dims)

    count = 0
    if has_dim & {"人物描写手法", "对白风格", CHARACTER_VOICE_DIMENSION}:
        count += 1
    if has_dim & {
        "段落编排", "场景构建", "情绪表达", "节奏控制",
        "世界观呈现", "剧情编排模式", "伏笔与悬念设计",
    }:
        count += 1
    if first_chunk:
        count += 1
    for name in ("节拍序列", "高频场景模板", "潜台词模式", "幽默手法"):
        if name in has_dim:
            count += 1
    count += sum(
        1 for name in BUILTIN_DIM_DEFINITIONS
        if name in has_dim and name not in _DEDICATED_PROMPT_DIMS
    )
    count += sum(
        1 for name in all_dims
        if name not in NARRATIVE_DIMENSIONS and name in has_dim
    )
    return max(1, count)


#: 本版不再蒸馏、但历史/跨版本档案里存在的维度（来自 main 的标签体系）。
#: 渲染时**保留**它们：规则已经花过蒸馏额度，静默丢弃会让体检与生成
#: 都看不见这些规则（`describe_narrative` 只遍历白名单，未知维度直接跳过）。
#: 注意：它们**不进** `NARRATIVE_DIMENSIONS`，不改变档位维度数与蒸馏口径。
RENDERABLE_LEGACY_DIMENSIONS = ("语序编排",)

#: 角色声音提取：从图谱取高频角色名，单独分析说话风格。
#: 这些角色的「口头禅/自称/敬语/句长」直接影响生成时角色是否「像本人」。
CHARACTER_VOICE_DIMENSION = "角色声音词典"

#: 「情节承载」维度：这几维讲的是**情节怎么走**，不是文风怎么落笔。
#: 生成与规则反馈用它们区分「文风维度」与「情节维度」的证据要求，
#: 两者的处置不同（前者挡生成，后者只提示补蒸馏）。
_PLOT_BEARING_DIMS = {"节拍序列", "高频场景模板", "潜台词模式"}

#: 反向禁忌维度：作者**从不使用**的表达模式。这是防 AI 腔的关键——
#: LLM 更容易遵循具体的「不要用 X」而不是通用的「忌 AI 腔」。
#: 参考 writer-novel-style-distiller 的「反向禁忌清单」设计 [调研结论]。
FORBIDDEN_DIMENSIONS = [
    "禁用转折词",      # 如「就在这时」「突然」
    "禁用情绪直陈",    # 如「心中充满了」「眼中闪过一丝」
    "禁用段尾拔高",    # 如「他知道」「她明白」+ 总结句
    "禁用解释性对白",  # 如对话交代世界观/设定
]

#: 角色声音文本开头的「名字：」前缀（roleplay 解析用）。
_VOICE_NAME_PREFIX_RE = re.compile(r"^[^\s：:]{1,8}\s*[：:]\s*")
