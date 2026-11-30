"""向导规划器的校验器：模型只能在这套规则内改流程。

为什么需要它
============

规划器（`wizard_planner`）让模型决定「接下来问什么、什么顺序」。模型会犯错：
选一个不存在的步骤、把已答的步骤再问一遍、把语料步骤挪到素材之前、`done`
时关键信息还没问。这里的纯函数把这些错误挡在门外——**不合法就抛 `PlanError`，
调用方回落到现有的确定性流程**，绝不把坏路由写进会话。

设计边界
========

- 只做校验与「编译成 overrides」，不渲染问题卡、不写库。
- 编译结果是 `wizard_flow.step_order` 认识的 `overrides`
  （`order` / `skip` / `custom`），因此渲染、校验、回退、提交全部复用现有实现。
- 受保护步骤（branch/work_type/corpus/cards/confirm）永远不由模型重排。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app import wizard_flow as flow
from app import wizard_registry as registry
from app import wizard_story as story

#: 规划器允许的三种动作。
OP_ASK = "ask"
OP_CUSTOM = "custom"
OP_DONE = "done"
OPS = (OP_ASK, OP_CUSTOM, OP_DONE)

#: 每会话最多插入几条自定义问题（与 `wizard_actions.insert_question` 的上限一致）。
MAX_CUSTOM_QUESTIONS = 1
CUSTOM_QUESTION_MIN = 4
CUSTOM_QUESTION_MAX = 200

#: 规划器不能擅自跳过的核心生成参数：字/段/大纲/风格必须让用户看到并确认。
#: 模型常把它们判成「有默认值就跳过」，但跳过等于剥夺用户调整生成参数的机会。
_PLANNER_SKIP_DENY = frozenset({"length", "chapters", "outline", "style"})

#: 空答案哨兵：这些值视为「还没答」。
_EMPTY = (None, "", [], {})


class PlanError(ValueError):
    """规划不合法。调用方据此回落到确定性流程。"""

    def __init__(self, message: str, code: str = "invalid_plan") -> None:
        super().__init__(message)
        self.code = code
        #: 给 `model_json` 的重试提示用：安全摘要（是我们自己写的消息）。
        self.detail = message


@dataclass(frozen=True)
class PlanDecision:
    """规划器的单条决策。"""

    op: str
    route: tuple[str, ...] = ()
    skip: tuple[str, ...] = ()
    field: str = ""
    question: str = ""
    after: str = ""
    reason: str = ""


def phase_of(kind: str | None, answers: dict[str, Any]) -> str:
    """把分支 + 形态映射成登记表里的 phase。"""
    if kind == flow.KIND_ORIGINAL:
        if answers.get("work_type") == flow.WORK_TYPE_SHORT:
            return registry.PHASE_SHORT
        return registry.PHASE_ORIGINAL
    if kind == flow.KIND_CONTINUATION:
        return registry.PHASE_CONTINUATION
    if kind == flow.KIND_ROLE:
        return registry.PHASE_ROLE
    return registry.PHASE_ORIGINAL


def answered_steps(answers: dict[str, Any]) -> set[str]:
    """真正答过的步骤（空值不算答过）。"""
    return {key for key, value in (answers or {}).items() if value not in _EMPTY}


def parse_decision(raw: Any) -> PlanDecision:
    """把模型返回的 dict 解析成 `PlanDecision`；形状不对抛 `PlanError`。

    只做**形状**校验，语义校验交给 `validate_*`。这样重试时能把「少了哪个
    字段」这类结构问题回灌给模型，而不是笼统地说「不合法」。
    """
    if not isinstance(raw, dict):
        raise PlanError("规划结果必须是 JSON 对象", code="not_object")
    op = str(raw.get("op") or "").strip().lower()
    if op not in OPS:
        raise PlanError(f"未知动作 {op!r}，可选：{'、'.join(OPS)}", code="unknown_op")
    reason = str(raw.get("reason") or "").strip()[:200]

    if op == OP_DONE:
        return PlanDecision(op=op, reason=reason)

    if op == OP_CUSTOM:
        field = str(raw.get("field") or "").strip()
        question = str(raw.get("question") or "").strip()
        after = str(raw.get("after") or "").strip()
        if not field or not question:
            raise PlanError("custom 必须同时给出 field 与 question", code="custom_missing")
        return PlanDecision(
            op=op, field=field, question=question, after=after, reason=reason
        )

    # ask
    raw_route = raw.get("route")
    if not isinstance(raw_route, list) or not raw_route:
        raise PlanError("ask 必须给出非空 route 数组", code="route_missing")
    route = tuple(str(x).strip() for x in raw_route if str(x).strip())
    raw_skip = raw.get("skip") or []
    if not isinstance(raw_skip, list):
        raise PlanError("skip 必须是数组", code="skip_not_list")
    skip = tuple(str(x).strip() for x in raw_skip if str(x).strip())
    return PlanDecision(op=op, route=route, skip=skip, reason=reason)


def validate_route(
    route: tuple[str, ...], *, phase: str, answers: dict[str, Any]
) -> None:
    """校验 ask 的 route：已登记、属于当前 phase、非受保护、未答、不重复。"""
    allowed = set(registry.phase_steps(phase))
    answered = answered_steps(answers)
    seen: set[str] = set()
    for step in route:
        if not registry.is_registered(step):
            raise PlanError(f"未登记的步骤 {step!r}", code="unknown_step")
        if step not in allowed:
            raise PlanError(f"步骤 {step!r} 不属于当前流程（{phase}）", code="wrong_phase")
        if step in flow.PROTECTED_STEPS:
            raise PlanError(f"受保护步骤 {step!r} 不能由规划器重排", code="protected_step")
        if step in answered:
            raise PlanError(f"步骤 {step!r} 已经答过", code="already_answered")
        if step in seen:
            raise PlanError(f"步骤 {step!r} 在 route 里重复", code="duplicate_step")
        seen.add(step)


def validate_skip(
    skip: tuple[str, ...], *, phase: str, answers: dict[str, Any]
) -> None:
    """校验 skip：必须可跳过、非受保护、未答。"""
    allowed = set(registry.phase_steps(phase))
    answered = answered_steps(answers)
    for step in skip:
        if not registry.is_registered(step):
            raise PlanError(f"未登记的步骤 {step!r}", code="unknown_step")
        if step not in allowed:
            raise PlanError(f"步骤 {step!r} 不属于当前流程（{phase}）", code="wrong_phase")
        if step in flow.PROTECTED_STEPS or step not in registry.SKIPPABLE:
            raise PlanError(f"步骤 {step!r} 不可跳过", code="not_skippable")
        if step in answered:
            raise PlanError(f"步骤 {step!r} 已经答过，不能跳过", code="skip_answered")


def validate_custom(
    decision: PlanDecision, *, answers: dict[str, Any], existing_custom: int
) -> None:
    """校验 custom：字段在白名单、问题长度合规、没有超量。"""
    if decision.field not in flow.CUSTOM_FIELDS:
        valid = "、".join(sorted(flow.CUSTOM_FIELDS))
        raise PlanError(
            f"自定义问题只能落到这些字段：{valid}", code="field_not_allowed"
        )
    if not (CUSTOM_QUESTION_MIN <= len(decision.question) <= CUSTOM_QUESTION_MAX):
        raise PlanError(
            f"自定义问题长度必须在 {CUSTOM_QUESTION_MIN}–{CUSTOM_QUESTION_MAX} 字",
            code="question_length",
        )
    if existing_custom >= MAX_CUSTOM_QUESTIONS:
        raise PlanError(
            f"每轮最多插入 {MAX_CUSTOM_QUESTIONS} 条自定义问题", code="custom_limit"
        )
    if decision.after and decision.after not in answered_steps(answers):
        raise PlanError(
            f"after 步骤 {decision.after!r} 还没答过，插不进去", code="bad_after"
        )


def compile_decision(
    decision: PlanDecision,
    *,
    kind: str | None,
    answers: dict[str, Any],
    ctx: dict[str, Any],
    base_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把决策编译成新的 `overrides`；不合法抛 `PlanError`。

    返回的 dict 可直接赋给 `session.overrides`，交给 `wizard_flow.step_order`
    生效。只覆盖 `order` / `skip` / `custom` 三个键，其余键原样保留。
    """
    phase = phase_of(kind, answers)
    overrides: dict[str, Any] = dict(base_overrides or {})

    if decision.op == OP_DONE:
        # 只有信息真的够了才允许「结束追问」。没答全就让调用方继续按默认问。
        if not story.is_sufficient(answers, tuple(flow.GENRE_HINTS)):
            raise PlanError("信息还不够，不能宣告 done", code="not_sufficient")
        return overrides

    if decision.op == OP_CUSTOM:
        existing = len(overrides.get("custom") or [])
        validate_custom(decision, answers=answers, existing_custom=existing)
        custom = list(overrides.get("custom") or [])
        custom.append({
            "key": f"{flow.CUSTOM_PREFIX}{existing + 1}",
            "field": decision.field,
            "question": decision.question,
            "after": decision.after or "",
        })
        overrides["custom"] = custom
        return overrides

    # ask
    validate_route(decision.route, phase=phase, answers=answers)
    validate_skip(decision.skip, phase=phase, answers=answers)
    overrides["order"] = list(decision.route)
    # 核心生成参数不允许被模型跳过（过滤而非整条拒绝：不因一个越权 skip 丢掉好路线）。
    safe_skip = [s for s in decision.skip if s not in _PLANNER_SKIP_DENY]
    if safe_skip:
        overrides["skip"] = safe_skip
    return overrides


def fallback_overrides(base_overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """确定性兜底：清掉模型给的 order/skip，回到 `_base_step_order`。

    `custom` 保留——那是用户显式要求加的问题，不该因为一次规划失败被抹掉。
    """
    overrides: dict[str, Any] = dict(base_overrides or {})
    overrides.pop("order", None)
    overrides.pop("skip", None)
    return overrides
