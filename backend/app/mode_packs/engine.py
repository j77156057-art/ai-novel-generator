# -*- coding: utf-8 -*-
"""通用数值模拟运行时（mode = numeric_sim）。

职责边界：
- 引擎持有全部数值真值：基础属性是账本，派生属性实时计算，动作效果/随机分支/
  结局全部由这里确定性裁决（同一状态 + 同一随机种子 → 同一结果）。
- 写作模型只拿 `writer_projection` 里投影出的少量状态和最近事件写叙事，
  不允许自行改数或算账。
- 旧 5 个文游模式完全不走这里；它们仍由 `generation.theatre` 负责。
"""
from __future__ import annotations

import math
import random
from typing import Any, Mapping

from app.mode_packs.expressions import FormulaError, evaluate_formula
from app.mode_packs.schema import ModePack

_TEXT_LIMIT = 2000
_NUMBER_EPS = 1e-9


class ModeRuntimeError(ValueError):
    """动作在当前状态不可执行，或包在运行时违反了规则。"""


def _fmt_number(value: float) -> str:
    number = float(value)
    if abs(number - round(number)) < 1e-7:
        return str(int(round(number)))
    text = f"{number:.2f}".rstrip("0").rstrip(".")
    return text


def _fmt_signed(value: float) -> str:
    number = float(value)
    text = _fmt_number(number)
    if number > 0 and not text.startswith("+"):
        return f"+{text}"
    return text


def _clamp_attr(pack: ModePack, attr_id: str, value: float) -> float:
    attr = pack.attr_by_id[attr_id]
    number = float(value)
    if not math.isfinite(number):
        raise ModeRuntimeError(f"属性 {attr_id} 计算出非有限数值")
    if number < attr.min:
        number = float(attr.min)
    if attr.max is not None and number > attr.max:
        number = float(attr.max)
    return number


def _base_values(pack: ModePack, state: Mapping[str, Any]) -> dict[str, float]:
    stored = state.get("attrs") if isinstance(state.get("attrs"), dict) else {}
    out: dict[str, float] = {}
    for attr in pack.attributes:
        raw = stored.get(attr.id, attr.initial)
        try:
            number = float(raw)
        except (TypeError, ValueError):
            number = float(attr.initial)
        if not math.isfinite(number):
            number = float(attr.initial)
        out[attr.id] = _clamp_attr(pack, attr.id, number)
    return out


def compute_context(pack: ModePack, state: Mapping[str, Any]) -> dict[str, float]:
    """基础属性 + 派生属性 + turn / turns_left；派生按声明顺序计算。"""
    values = _base_values(pack, state)
    for idx, item in enumerate(pack.derived):
        result = evaluate_formula(item.formula, {**values}, f"derived[{idx}]({item.id}).formula")
        if item.min is not None:
            result = max(result, item.min)
        if item.max is not None:
            result = min(result, item.max)
        values[item.id] = float(result)
    turn = int(state.get("turn") or 1)
    values["turn"] = float(turn)
    values["turns_left"] = float(max(0, pack.turn.max_turns - turn))
    return values


def initial_state(pack: ModePack) -> dict[str, Any]:
    return {
        "attrs": {attr.id: float(attr.initial) for attr in pack.attributes},
        "turn": 1,
        "status": "active",
        "ending": None,
        "log": [],
    }


def _check_requirements(pack: ModePack, action, context: dict[str, float]) -> list[str]:
    reasons: list[str] = []
    for idx, req in enumerate(action.requirements):
        try:
            passed = evaluate_formula(
                req.when, context,
                f"action[{action.id}].requirements[{idx}].when",
            )
        except FormulaError as exc:
            raise ModeRuntimeError(f"动作「{action.label}」条件无法计算：{exc}") from exc
        if not passed:
            reasons.append(req.message)
    return reasons


def _available_reasons(pack: ModePack, state: Mapping[str, Any], action,
                       context: dict[str, float]) -> list[str]:
    if state.get("status") == "ended":
        return ["这一局已经结束"]
    return _check_requirements(pack, action, context)


def available_actions(pack: ModePack, state: Mapping[str, Any]) -> list[dict[str, Any]]:
    context = compute_context(pack, state)
    out: list[dict[str, Any]] = []
    for action in pack.actions:
        reasons = _available_reasons(pack, state, action, context)
        out.append({
            "id": action.id,
            "label": action.label,
            "description": action.description,
            "icon": action.icon,
            "category": action.category,
            "available": not reasons,
            "reasons": reasons,
        })
    return out


def _apply_effects(pack: ModePack, base: dict[str, float], effects,
                   where: str, turn: int) -> None:
    for idx, effect in enumerate(effects):
        if effect.target not in base:
            raise ModeRuntimeError(f"{where}[{idx}] 目标属性 {effect.target} 不存在")
        context = compute_context(pack, {
            "attrs": base,
            "turn": turn,
            "status": "active",
        })
        # derived 的公式不依赖 turn；上下文里的 turn 只影响用得到它的动作条件，
        # 效果公式不允许引用 turn / turns_left（校验阶段会检查），这里不会泄露。
        if effect.add is not None:
            try:
                delta = evaluate_formula(effect.add, context, f"{where}[{idx}].add")
            except FormulaError as exc:
                raise ModeRuntimeError(f"动作效果无法计算：{exc}") from exc
            base[effect.target] = _clamp_attr(
                pack, effect.target, base[effect.target] + delta)
        elif effect.set is not None:
            try:
                value = evaluate_formula(effect.set, context, f"{where}[{idx}].set")
            except FormulaError as exc:
                raise ModeRuntimeError(f"动作效果无法计算：{exc}") from exc
            base[effect.target] = _clamp_attr(pack, effect.target, value)


def _choose_outcome(pack: ModePack, action, context: dict[str, float],
                    rng: random.Random):
    if not action.outcomes:
        return None, 0.0
    weights: list[float] = []
    for idx, outcome in enumerate(action.outcomes):
        try:
            weight = evaluate_formula(
                outcome.weight, context,
                f"action[{action.id}].outcomes[{idx}].weight",
            )
        except FormulaError as exc:
            raise ModeRuntimeError(f"动作「{action.label}」结果权重无法计算：{exc}") from exc
        weights.append(max(0.0, float(weight)))
    total = sum(weights)
    if total <= 0:
        raise ModeRuntimeError(f"动作「{action.label}」没有可用的结果分支（权重和为 0）")
    pick = rng.random() * total
    upto = 0.0
    for outcome, weight in zip(action.outcomes, weights):
        upto += weight
        if pick < upto or outcome is action.outcomes[-1]:
            return outcome, weight
    return action.outcomes[-1], weights[-1]  # pragma: no cover


def _ending_payload(ending) -> dict[str, Any]:
    return {
        "id": ending.id,
        "title": ending.title,
        "summary": ending.summary,
        "tone": ending.tone,
    }


def _fallback_ending(pack: ModePack) -> dict[str, Any]:
    return {
        "id": "turn_limit",
        "title": "历劫期满",
        "summary": f"第 {pack.turn.max_turns} {pack.turn.label}已尽，这一段故事暂告收束。",
        "tone": "neutral",
    }


def resolve_action(pack: ModePack, state: Mapping[str, Any], action_id: str,
                   rng_seed: int | str | None = None) -> dict[str, Any]:
    """执行一个动作，返回 `{state, event, ending}`（不修改入参）。"""
    if state.get("status") == "ended":
        raise ModeRuntimeError("这一局已经结束，不能再执行行动。")
    action = next((a for a in pack.actions if a.id == action_id), None)
    if action is None:
        raise ModeRuntimeError(f"未知行动：{action_id}")
    before_base = _base_values(pack, state)
    before_context = compute_context(pack, {**state, "attrs": before_base})
    reasons = _check_requirements(pack, action, before_context)
    if reasons:
        raise ModeRuntimeError("；".join(reasons) or "这个行动现在还不能做。")

    seed = rng_seed if rng_seed is not None else 0
    rng = random.Random(seed)
    try:
        outcome, _weight = _choose_outcome(pack, action, before_context, rng)
    except ModeRuntimeError:
        raise

    base = dict(before_base)
    current_turn = int(state.get("turn") or 1)
    triggered: list[dict[str, Any]] = []
    try:
        _apply_effects(pack, base, action.effects,
                       f"action[{action.id}].effects", current_turn)
        if outcome is not None:
            _apply_effects(pack, base, outcome.effects,
                           f"action[{action.id}].outcomes[{outcome.id}].effects",
                           current_turn)
        # 局部规则钩子：动作/结果结算后、结局判定前，按声明顺序各求值一次；
        # 只追加受限效果，不递归、不循环、不执行任意代码。
        for h_idx, hook in enumerate(pack.hooks):
            if hook.on != "after_action":  # pragma: no cover - schema Literal 已限制
                continue
            hook_where = f"hooks[{h_idx}]({hook.id})"
            hook_context = compute_context(pack, {
                "attrs": base, "turn": current_turn, "status": "active",
            })
            try:
                fired = evaluate_formula(hook.when, hook_context, f"{hook_where}.when")
            except FormulaError as exc:
                raise ModeRuntimeError(f"钩子「{hook.label}」条件无法计算：{exc}") from exc
            if not fired:
                continue
            _apply_effects(pack, base, hook.effects,
                           f"{hook_where}.effects", current_turn)
            triggered.append({
                "id": hook.id,
                "label": hook.label,
                "on": hook.on,
                "message": hook.message.strip(),
            })
    except ModeRuntimeError:
        raise
    except FormulaError as exc:
        raise ModeRuntimeError(str(exc)) from exc

    context_after = compute_context(pack, {
        "attrs": base, "turn": current_turn, "status": "active",
    })

    # 结局按声明顺序判定（context 为行动后的当前回合）。
    ending: dict[str, Any] | None = None
    for idx, item in enumerate(pack.endings):
        try:
            hit = evaluate_formula(item.when, context_after,
                                   f"endings[{idx}]({item.id}).when")
        except FormulaError as exc:
            raise ModeRuntimeError(f"结局判定无法计算：{exc}") from exc
        if hit:
            ending = _ending_payload(item)
            break
    if ending is None and current_turn >= pack.turn.max_turns:
        ending = _fallback_ending(pack)
    status = "ended" if ending is not None else "active"
    next_turn = current_turn if ending is not None else current_turn + 1

    changes: list[dict[str, Any]] = []
    for attr in pack.attributes:
        before = float(before_base[attr.id])
        after = float(base[attr.id])
        if abs(after - before) > _NUMBER_EPS:
            changes.append({
                "id": attr.id,
                "label": attr.label,
                "unit": attr.unit,
                "before": round(before, 6),
                "after": round(after, 6),
                "delta": round(after - before, 6),
            })

    label = f"第 {current_turn} {pack.turn.label}"
    outcome_label = outcome.label if outcome is not None else ""
    flavor = outcome.flavor.strip() if outcome is not None and outcome.flavor else ""
    change_text = "，".join(
        f"{item['label']} {_fmt_signed(item['delta'])}" +
        (f" {item['unit']}" if item["unit"] else "")
        for item in changes
    ) or "状态未变化"
    text = f"{label} · {action.label}"
    if outcome_label:
        text += f" → {outcome_label}"
    if flavor:
        text += f"：{flavor}"
    text += f"（{change_text}）"
    trigger_notes = [
        f"{item['label']}：{item['message']}" if item["message"] else item["label"]
        for item in triggered
    ]
    if trigger_notes:
        text += "；触发：" + "；".join(trigger_notes)
    if ending is not None:
        text += f" 【结局：{ending['title']}】"

    event = {
        "seq": len(state.get("log") or []) + 1,
        "turn": current_turn,
        "action_id": action.id,
        "action_label": action.label,
        "outcome_id": outcome.id if outcome is not None else None,
        "outcome_label": outcome_label,
        "flavor": flavor,
        "text": text,
        "changes": changes,
        "triggers": triggered,
        "ended": ending is not None,
        "ending_id": ending["id"] if ending is not None else None,
    }
    new_state = {
        "attrs": {key: round(float(value), 6) for key, value in base.items()},
        "turn": next_turn,
        "status": status,
        "ending": ending,
        "log": list(state.get("log") or []) + [event],
    }
    return {"state": new_state, "event": event, "ending": ending}


# ── 展示快照 / 写作投影 ────────────────────────────────────────────────────

def _attr_view(attr, value: float, kind: str) -> dict[str, Any]:
    number = float(value)
    if attr.display == "badge":
        key = str(int(round(number))) if abs(number - round(number)) < 1e-7 else _fmt_number(number)
        label = attr.labels.get(key) or attr.labels.get(str(number)) or _fmt_number(number)
        value_text = str(label)
        ratio = None
    else:
        unit_text = f" {attr.unit}" if attr.unit else ""
        value_text = f"{_fmt_number(number)}{unit_text}"
        ratio = None
        if attr.display == "bar" and attr.max is not None:
            low = float(attr.min) if attr.min is not None else 0.0
            span = float(attr.max) - low
            if span > 0:
                ratio = round(min(1.0, max(0.0, (number - low) / span)), 4)
    return {
        "id": attr.id,
        "label": attr.label,
        "kind": kind,
        "value": round(number, 6),
        "value_text": value_text,
        "display": attr.display,
        "min": None if attr.min is None else float(attr.min),
        "max": None if attr.max is None else float(attr.max),
        "unit": attr.unit,
        "ratio": ratio,
        "labels": dict(attr.labels or {}),
        "description": attr.description,
    }


def _panel_view(pack: ModePack, panel, context: dict[str, float]) -> dict[str, Any]:
    """自定义面板的只读求值结果：只绑定属性 id；不执行面板里的任何表达式。"""
    metrics: list[dict[str, Any]] = []
    for mid in panel.metrics:
        attr = pack.attr_by_id.get(mid)
        kind = "attribute"
        if attr is None:
            attr = pack.derived_by_id.get(mid)
            kind = "derived"
        if attr is None:  # 校验应已拦截；运行时防御式跳过
            continue
        view = _attr_view(attr, context[mid], kind)
        ratio = view["ratio"]
        if ratio is None:
            high = attr.max
            low = float(attr.min) if attr.min is not None else 0.0
            if high is not None and float(high) - low > 0:
                ratio = round(min(1.0, max(0.0, (float(context[mid]) - low) / (float(high) - low))), 4)
        metrics.append({
            "id": view["id"],
            "label": view["label"],
            "kind": kind,
            "value": view["value"],
            "value_text": view["value_text"],
            "display": view["display"],
            "unit": view["unit"],
            "ratio": ratio,
            "description": view["description"],
        })
    return {
        "id": panel.id,
        "title": panel.title,
        "subtitle": panel.subtitle,
        "style": panel.style,
        "footnote": panel.footnote,
        "metrics": metrics,
    }


def build_writer_projection(pack: ModePack, state: Mapping[str, Any],
                            *, context: dict[str, float] | None = None) -> dict[str, Any]:
    """把账本投影成写作模型可消费的事实块（只含 focus 与最近公开事件）。"""
    context = context or compute_context(pack, state)
    lookup = {a.id: (a, "attribute") for a in pack.attributes}
    lookup.update({d.id: (d, "derived") for d in pack.derived})
    focus: list[dict[str, Any]] = []
    seen: set[str] = set()
    for fid in pack.writer_projection.focus:
        if fid in seen or fid not in lookup:
            continue
        seen.add(fid)
        definition, kind = lookup[fid]
        view = _attr_view(definition, context[fid], kind)
        focus.append({
            "id": fid,
            "label": definition.label,
            "value_text": view["value_text"],
            "value": view["value"],
        })
    turn = int(state.get("turn") or 1)
    ending = state.get("ending") if isinstance(state.get("ending"), dict) else None
    status = str(state.get("status") or "active")
    max_events = int(pack.writer_projection.max_events)
    log = list(state.get("log") or [])
    recent = log[-max_events:] if max_events > 0 else []
    recent_texts = [str(item.get("text") or "") for item in recent]

    lines = [
        f"【文游状态投影 · {pack.name}】",
        f"进度：第 {turn} {pack.turn.label} / 共 {pack.turn.max_turns} {pack.turn.label}"
        + ("（已结束）" if status == "ended" else "（进行中）"),
    ]
    if focus:
        lines.append("当前重点：" + "；".join(
            f"{item['label']} {item['value_text']}" for item in focus
        ))
    if ending is not None:
        lines.append(f"结局：{ending.get('title', '')} — {ending.get('summary', '')}")
    if recent_texts:
        lines.append("最近事件：")
        lines.extend(f"- {text}" for text in recent_texts)
    instruction = pack.writer_projection.instruction.strip()
    lines.append(
        "写作要求：" + (
            instruction if instruction else
            "只依据以上引擎给出的事实写叙事；不要自行增减数值、改写结局或替玩家做决定。"
        )
    )
    text = "\n".join(lines)
    if len(text) > _TEXT_LIMIT:
        text = text[:_TEXT_LIMIT - 1] + "…"
    return {
        "pack_id": pack.id,
        "pack_name": pack.name,
        "text": text,
        "focus": focus,
        "turn": turn,
        "max_turns": pack.turn.max_turns,
        "turn_label": pack.turn.label,
        "status": status,
        "ending": ending,
        "recent_events": recent_texts,
        "instruction": instruction,
        "summary": pack.writer_projection.summary,
    }


def render_snapshot(pack: ModePack, state: Mapping[str, Any], *,
                    session_id: int | None = None, pack_revision: int | None = None,
                    pack_status: str | None = None) -> dict[str, Any]:
    """把内部状态渲染为前端/API 可消费的完整快照。"""
    context = compute_context(pack, state)
    groups: list[dict[str, Any]] = []
    for group in pack.groups:
        items = [
            _attr_view(attr, context[attr.id], "attribute")
            for attr in pack.attributes if attr.group == group.id
        ] + [
            _attr_view(item, context[item.id], "derived")
            for item in pack.derived if item.group == group.id
        ]
        groups.append({
            "id": group.id,
            "label": group.label,
            "description": group.description,
            "items": items,
            "base_count": sum(1 for item in items if item["kind"] == "attribute"),
            "derived_count": sum(1 for item in items if item["kind"] == "derived"),
        })
    actions = available_actions(pack, state)
    ending = state.get("ending") if isinstance(state.get("ending"), dict) else None
    turn = int(state.get("turn") or 1)
    snapshot: dict[str, Any] = {
        "pack_id": pack.id,
        "pack_name": pack.name,
        "pack_glyph": pack.glyph,
        "pack_accent": pack.accent,
        "pack_revision": pack_revision,
        "pack_status": pack_status,
        "session_id": session_id,
        "schema_version": pack.schema_version,
        "mode": pack.mode,
        "turn": turn,
        "max_turns": pack.turn.max_turns,
        "turn_label": pack.turn.label,
        "turns_left": max(0, pack.turn.max_turns - turn),
        "status": str(state.get("status") or "active"),
        "ending": ending,
        "groups": groups,
        "panels": [_panel_view(pack, panel, context) for panel in pack.panels],
        "permissions": pack.permissions.model_dump(),
        "actions": actions,
        "log": list(state.get("log") or []),
        "values": {key: round(float(value), 6) for key, value in context.items()},
        "base_attributes": {a.id: round(float(context[a.id]), 6) for a in pack.attributes},
        "derived_values": {d.id: round(float(context[d.id]), 6) for d in pack.derived},
        "writer_projection": build_writer_projection(pack, state, context=context),
        "pack": {
            "id": pack.id,
            "name": pack.name,
            "description": pack.description,
            "glyph": pack.glyph,
            "accent": pack.accent,
            "turn": pack.turn.model_dump(),
            "writer_projection": pack.writer_projection.model_dump(),
            "endings": [e.model_dump() for e in pack.endings],
        },
    }
    return snapshot


__all__ = [
    "ModeRuntimeError", "compute_context", "initial_state", "available_actions",
    "resolve_action", "render_snapshot", "build_writer_projection",
]
