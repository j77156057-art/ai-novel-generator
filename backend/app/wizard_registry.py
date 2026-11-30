"""向导步骤登记表：把散落在流程分支里的「步骤元数据」收成一份数据。

为什么单独一个模块
==================

流程引擎（`wizard_flow`）负责「按已选项算序列、渲染、校验」，故事阶段顺序
在 `wizard_story`，动作白名单在 `wizard_actions`。三处各写一份「哪些步骤
存在、哪些能跳、哪些不能动」，新增一个步骤要同时改三处，容易漏。

这里只描述**元数据**：某个步骤属于哪些分支/形态、是否受保护、能否跳过、
人话标签。渲染、校验、落库一律不在这里——它们仍是 `wizard_flow` 与
`routers/assistant_wizard` 的职责。

后续 agent 驱动向导时，模型只能从 `STEP_SPECS` 里选步骤，校验器直接查
这张表；新增题材族只改 `FAMILY_ORDER`，不改流程分支代码。

不做的事
========

- 不计算某个项目「实际走哪些步骤」——那是 `wizard_flow._base_step_order`
  结合已选项（有没有语料、是不是短篇）算的。
- 不渲染问题卡、不校验答案、不写项目字段。
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# 分支 / 形态
# ---------------------------------------------------------------------------

PHASE_ORIGINAL = "original"
PHASE_SHORT = "short"
PHASE_CONTINUATION = "continuation"
PHASE_ROLE = "role_chat"

PHASES: tuple[str, ...] = (
    PHASE_ORIGINAL,
    PHASE_SHORT,
    PHASE_CONTINUATION,
    PHASE_ROLE,
)


@dataclass(frozen=True)
class StepSpec:
    """一个向导步骤的静态描述（与项目状态无关）。"""

    key: str
    #: 该步骤会出现在哪些分支/形态里。短篇不排大纲/章节，所以只列 original。
    phases: tuple[str, ...]
    #: 受保护：不允许跳过，也不被 `overrides.order` 挪走。
    protected: bool = False
    #: 有默认值、可以「跳过」按默认处理。
    skippable: bool = False
    #: 人话标签（回执 / 汇总 / 规划器提示词共用）。
    label: str = ""


#: 全部步骤。key 与 `wizard_flow.build_question` / `_q_*` 一一对应。
STEP_SPECS: dict[str, StepSpec] = {
    spec.key: spec
    for spec in (
        StepSpec("branch", (PHASE_ORIGINAL, PHASE_CONTINUATION, PHASE_ROLE),
                 protected=True, label="创作方向"),
        StepSpec("work_type", (PHASE_ORIGINAL,), protected=True, label="篇幅类型"),
        StepSpec("corpus", (PHASE_ORIGINAL,), protected=True, skippable=True, label="语料"),
        StepSpec("book_scope", (PHASE_ORIGINAL, PHASE_CONTINUATION),
                 skippable=True, label="事实来源书"),
        StepSpec("distill", (PHASE_ORIGINAL, PHASE_CONTINUATION), label="提炼"),
        StepSpec("genre", (PHASE_ORIGINAL,), skippable=True, label="题材"),
        StepSpec("pov", (PHASE_ORIGINAL,), skippable=True, label="写法"),
        StepSpec("premise", (PHASE_ORIGINAL,), skippable=True, label="核心冲突"),
        StepSpec("protagonist", (PHASE_ORIGINAL,), skippable=True, label="主角"),
        StepSpec("world", (PHASE_ORIGINAL,), skippable=True, label="世界观约束"),
        StepSpec("power", (PHASE_ORIGINAL,), skippable=True, label="金手指边界"),
        StepSpec("tone", (PHASE_ORIGINAL,), skippable=True, label="整体调性"),
        StepSpec("scale", (PHASE_ORIGINAL,), skippable=True, label="篇幅与更新"),
        StepSpec("system", (PHASE_ORIGINAL, PHASE_CONTINUATION),
                 skippable=True, label="力量体系"),
        StepSpec("style", (PHASE_ORIGINAL,), skippable=True, label="风格"),
        StepSpec("length", (PHASE_ORIGINAL, PHASE_CONTINUATION),
                 skippable=True, label="字数"),
        StepSpec("chapters", (PHASE_ORIGINAL, PHASE_CONTINUATION),
                 skippable=True, label="段数"),
        StepSpec("outline", (PHASE_ORIGINAL,), skippable=True, label="大纲"),
        StepSpec("cards", (PHASE_ORIGINAL,), protected=True, label="角色卡"),
        StepSpec("confirm", (PHASE_ORIGINAL, PHASE_CONTINUATION, PHASE_ROLE),
                 protected=True, label="确认"),
        StepSpec("continue_from", (PHASE_CONTINUATION,), label="续写起点"),
        StepSpec("character", (PHASE_ROLE,), label="角色"),
        StepSpec("scene", (PHASE_ROLE,), skippable=True, label="情境"),
    )
}

#: 合法步骤全集（含顺序无关）。规划器只能从这里选。
STEP_KEYS: tuple[str, ...] = tuple(STEP_SPECS)

#: 受保护步骤：不可跳过、不可被换序挪走。
#: `cards` 也在集合里，但它属于尾部步骤——换序时由 `HEAD_ANCHOR` 区分。
PROTECTED_STEPS: frozenset[str] = frozenset(
    key for key, spec in STEP_SPECS.items() if spec.protected
)

#: 换序时固定在头部的锚点。`cards` 虽受保护，但不在这里——
#: 它必须保持在 outline 之后、confirm 之前（见 `wizard_flow._apply_overrides`）。
HEAD_ANCHOR: frozenset[str] = frozenset({"branch", "work_type", "corpus"})

#: 可按默认值跳过的步骤（与 `PROTECTED_STEPS` 互斥）。
SKIPPABLE: frozenset[str] = frozenset(
    key for key, spec in STEP_SPECS.items() if spec.skippable
)

# ---------------------------------------------------------------------------
# 题材族 → 故事阶段追问顺序
# ---------------------------------------------------------------------------
#
# 顺序即理由：先问这个题材里最容易写崩的那一项。`scale`（篇幅/更新）
# 统一放最后，由 `wizard_story.plan_steps` 再兜一次。
FAMILY_ORDER: dict[str, list[str]] = {
    "mystery": ["premise", "pov", "protagonist", "world", "tone", "scale"],
    "speculative": ["world", "premise", "protagonist", "power", "pov", "tone", "scale"],
    "fantasy": ["power", "world", "protagonist", "premise", "pov", "tone", "scale"],
    "game": ["power", "world", "protagonist", "premise", "pov", "tone", "scale"],
    "romance": ["protagonist", "premise", "pov", "world", "tone", "scale"],
    "history": ["world", "protagonist", "premise", "pov", "tone", "scale"],
    "urban": ["premise", "protagonist", "world", "pov", "tone", "scale"],
    "generic": ["pov", "premise", "protagonist", "world", "tone", "scale"],
}


def phase_steps(phase: str) -> tuple[str, ...]:
    """某个分支/形态可能出现的步骤全集（不保证顺序，不含条件裁剪）。"""
    return tuple(key for key, spec in STEP_SPECS.items() if phase in spec.phases)


def is_registered(step: str) -> bool:
    """步骤是否登记在册。自定义问题（`custom:*`）不在此列，另行判断。"""
    return step in STEP_SPECS
