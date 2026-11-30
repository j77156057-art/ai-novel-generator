"""向导规划器：让模型决定「接下来问什么、什么顺序」。

它只负责**产出决策**，不渲染、不写库、不改会话。产出会被
`wizard_guard.compile_decision` 校验并编译成 `overrides`，再交回
`wizard_flow` 生效——因此模型不能发明步骤，也不能绕过校验。

失败一律返回 None：调用方（`routers/assistant_wizard`）据此回落到现有的
确定性流程，绝不把请求打成 500。
"""

from __future__ import annotations

import json
from typing import Any

from app import wizard_flow as flow
from app import wizard_guard as guard
from app import wizard_registry as registry
from app.config import settings
from app.generation.planning import model_json

#: 每个步骤问什么（给模型看的一句话）。受保护步骤不列——模型不能选它们。
_STEP_HINTS: dict[str, str] = {
    "book_scope": "多本参考语料时，物品/实体事实按哪一本书读",
    "distill": "用参考语料提炼文风档案的档位（fast/balanced/full）",
    "genre": "小说题材",
    "pov": "叙述视角与节奏（第一人称/第三人称、快/慢热）",
    "premise": "核心冲突或故事前提",
    "protagonist": "主角是谁、要做什么",
    "world": "世界观约束（时代、规则、舞台）",
    "power": "金手指/力量体系的边界",
    "tone": "整体调性（热血/克制/甜/虐…）",
    "scale": "篇幅与更新节奏",
    "system": "力量体系的境界/代价/上限",
    "style": "写作风格倾向（平台/节奏/语感）",
    "length": "本次生成的字数",
    "chapters": "本次写几段",
    "outline": "是否先出大纲再动笔",
    "continue_from": "从这本书的哪一章往后写",
    "character": "和哪个角色对话",
    "scene": "对话发生的情境",
}

_SYSTEM = (
    "你是小说创作向导的流程编排器。你的唯一任务是：根据用户已经回答的信息，"
    "决定接下来还要问哪些步骤、按什么顺序问。你只输出一个 JSON 对象，"
    "不要输出解释、代码块或任何多余文字。"
)


def _available_steps(phase: str, answers: dict[str, Any]) -> list[str]:
    """当前还值得问的步骤（去掉已答与受保护）。"""
    answered = guard.answered_steps(answers)
    out: list[str] = []
    for step in registry.phase_steps(phase):
        if step in answered or step in flow.PROTECTED_STEPS:
            continue
        if step not in _STEP_HINTS:
            continue
        out.append(step)
    return out


def _answers_digest(answers: dict[str, Any]) -> str:
    """已答答案的短摘要（只取有值的键，长文本截断）。"""
    rows: list[str] = []
    for key, value in (answers or {}).items():
        if value in (None, "", [], {}) or key.startswith("_"):
            continue
        text = json.dumps(value, ensure_ascii=False)
        if len(text) > 120:
            text = text[:120] + "…"
        rows.append(f"- {key}：{text}")
    return "\n".join(rows) or "（还没有回答）"


def build_planner_prompt(
    kind: str | None, answers: dict[str, Any], ctx: dict[str, Any]
) -> tuple[str, str]:
    """构造 (system, user)。只喂步骤清单 + 已答摘要，不喂全文/全角色。"""
    phase = guard.phase_of(kind, answers)
    steps = _available_steps(phase, answers)
    step_lines = "\n".join(
        f"- {step}（{registry.STEP_SPECS[step].label}）：{_STEP_HINTS[step]}"
        for step in steps
    ) or "（没有可问的步骤，可直接 done）"
    skippable = "、".join(sorted(s for s in steps if s in registry.SKIPPABLE)) or "（无）"
    has_corpus = bool(ctx.get("project_corpus_ids") or ctx.get("project_has_corpus"))

    user = (
        f"当前分支：{phase}\n"
        f"是否已有参考语料：{'是' if has_corpus else '否'}\n\n"
        f"用户已答：\n{_answers_digest(answers)}\n\n"
        f"还可以问的步骤（只能从这些里选，且不要重复已答的）：\n{step_lines}\n\n"
        f"这些步骤可以跳过（用户可用默认值）：{skippable}\n\n"
        "规则：\n"
        "1. branch/work_type/corpus/cards/confirm 是受保护步骤，不能出现在 route 里。\n"
        "2. route 里的步骤不能重复、不能是已经答过的，也不能不属于当前分支。\n"
        "3. 只有题材与该题材要求的故事项都答完之后，才能输出 done。\n"
        "4. 不确定是否该跳过的步骤，不要写进 skip——留在 route 里让用户决定。\n"
        "5. length / chapters / outline / style 是生成参数，**绝不能写进 skip**："
        "用户必须看到并确认它们。\n"
        "6. route 里没列出的步骤不会被丢弃，会按默认顺序排在后面；"
        "所以 route 只决定「先问什么」，不必列全。\n\n"
        "输出格式（三选一，严格 JSON）：\n"
        '{"op":"ask","route":["world","premise","protagonist"],"skip":[],"reason":"..."}\n'
        '{"op":"custom","field":"premise","question":"这个故事的悬念核心是什么？","after":"genre","reason":"..."}\n'
        '{"op":"done","reason":"..."}\n'
    )
    return _SYSTEM, user


def _default_provider():
    try:
        from app.llm.provider import get_assistant_provider

        return get_assistant_provider()
    except Exception:  # noqa: BLE001 - 取不到就回落确定性
        return None


def plan_route(
    *,
    kind: str | None,
    answers: dict[str, Any],
    ctx: dict[str, Any],
    provider=None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """规划一条路线。返回 `(新 overrides 或 None, trace)`。

    `None` 表示「这次不用模型路线」：开关关闭、provider 不可用、模型输出
    不合法、或超时。调用方据此继续走确定性流程。
    """
    if str(getattr(settings, "wizard_planner_mode", "off")).lower() != "on":
        return None, {"skipped": "mode_off"}

    provider = provider or _default_provider()
    if provider is None:
        return None, {"skipped": "no_provider"}

    system, user = build_planner_prompt(kind, answers, ctx)
    base_overrides = ctx.get("overrides") or {}

    def _parse_and_validate(raw: Any) -> guard.PlanDecision:
        if isinstance(raw, str):
            raw = json.loads(raw)  # provider 回的是字符串；解析失败由 model_json 重试
        decision = guard.parse_decision(raw)
        # 语义校验放在 parse 里，这样不合法也能触发 model_json 的「回灌重试」。
        guard.compile_decision(
            decision, kind=kind, answers=answers, ctx=ctx,
            base_overrides=base_overrides,
        )
        return decision

    try:
        decision, failures = model_json(
            provider, system, user, _parse_and_validate,
            attempts=max(1, int(getattr(settings, "wizard_planner_attempts", 2))),
        )
    except Exception as exc:  # noqa: BLE001 - 规划失败绝不阻断向导
        return None, {"error": type(exc).__name__}

    if decision is None:
        # 模型没给出可解析的结果（重试也已用尽）：让调用方走确定性流程。
        return None, {"error": "invalid_model_output", "failures": len(failures)}

    try:
        overrides = guard.compile_decision(
            decision, kind=kind, answers=answers, ctx=ctx,
            base_overrides=base_overrides,
        )
    except guard.PlanError as exc:
        return None, {"rejected": exc.code, "message": str(exc)}

    trace = {
        "op": decision.op,
        "route": list(decision.route),
        "skip": list(decision.skip),
        "field": decision.field,
        "reason": decision.reason,
        "failures": len(failures),
    }
    return overrides, trace
