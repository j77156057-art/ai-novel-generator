# -*- coding: utf-8 -*-
"""ModePack 校验：Pydantic 结构 + 语义 + 公式可计算性。

不运行完整自动模拟（那是 simulate.py 的职责）；这里负责把「形式错误」和
「一定会崩/引用不存在的变量/动作写派生属性」这类规则错误在校验阶段挡住。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from app.mode_packs.expressions import (
    FormulaError, check_formula, evaluate_formula,
)
from app.mode_packs.migrations import MigrationError, migrate_pack_payload
from app.mode_packs.schema import (
    RESERVED_NAMES, RESERVED_VARS, ModePack,
)


@dataclass
class ValidationResult:
    pack: ModePack | None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.pack is not None and not self.errors


def _pydantic_errors(exc: ValidationError, limit: int = 40) -> list[str]:
    out: list[str] = []
    for item in exc.errors()[:limit]:
        loc = ".".join(str(part) for part in item.get("loc", ())) or "<root>"
        msg = str(item.get("msg") or "不合法")
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        out.append(f"{loc}: {msg}")
    if len(exc.errors()) > limit:
        out.append(f"另有 {len(exc.errors()) - limit} 条结构错误未展开")
    return out


def _duplicates(items: list[str]) -> list[str]:
    seen: set[str] = set()
    dup: list[str] = []
    for item in items:
        if item in seen and item not in dup:
            dup.append(item)
        seen.add(item)
    return dup


def _initial_base(pack: ModePack) -> dict[str, float]:
    return {attr.id: float(attr.initial) for attr in pack.attributes}


def _derive_all(pack: ModePack, base: dict[str, float]) -> tuple[dict[str, float], list[str]]:
    errors: list[str] = []
    values = dict(base)
    for idx, item in enumerate(pack.derived):
        where = f"derived[{idx}]({item.id}).formula"
        allowed = set(base) | {
            d.id for d in pack.derived[:idx]
        }
        problem = check_formula(item.formula, allowed, where)
        if problem:
            errors.append(problem)
            values[item.id] = 0.0
            continue
        try:
            result = evaluate_formula(item.formula, values, where)
        except FormulaError as exc:
            errors.append(f"{where}: 初始状态无法计算（{exc}）")
            values[item.id] = 0.0
            continue
        if item.min is not None:
            result = max(result, item.min)
        if item.max is not None:
            result = min(result, item.max)
        values[item.id] = float(result)
    return values, errors


def _context(pack: ModePack, base: dict[str, float], derived: dict[str, float],
             turn: float = 1.0) -> dict[str, float]:
    return {
        **base,
        **derived,
        "turn": float(turn),
        "turns_left": float(max(0, pack.turn.max_turns - turn)),
    }


def validate_pack_dict(raw: Any) -> ValidationResult:
    if not isinstance(raw, dict):
        return ValidationResult(None, ["模式包必须是一个 JSON 对象"])
    # 旧版本（如 mode-pack.v1）先迁移到当前 schema，再走同一套校验；
    # 返回的 pack 永远是当前版本，调用方不需要自己分支。
    try:
        raw = migrate_pack_payload(raw)
    except MigrationError as exc:
        return ValidationResult(None, [str(exc)])
    try:
        pack = ModePack.model_validate(raw)
    except ValidationError as exc:
        return ValidationResult(None, _pydantic_errors(exc))

    errors: list[str] = []
    warnings: list[str] = []

    # ── 全局 id 唯一性 / 保留字 ───────────────────────────────────────────
    group_ids = [g.id for g in pack.groups]
    for dup in _duplicates(group_ids):
        errors.append(f"分组 id 重复：{dup}")
    known_groups = set(group_ids)

    attr_ids = [a.id for a in pack.attributes]
    for dup in _duplicates(attr_ids):
        errors.append(f"属性 id 重复：{dup}")
    for attr in pack.attributes:
        if attr.id in RESERVED_NAMES:
            errors.append(f"属性 {attr.id} 使用了保留名")
        if attr.group not in known_groups:
            errors.append(f"属性 {attr.id} 引用了不存在的分组 {attr.group}")
        if attr.display == "bar" and attr.max is None:
            errors.append(f"属性 {attr.id} 的 display=bar 时必须指定 max")
        if attr.display == "badge" and not attr.labels:
            warnings.append(f"属性 {attr.id} 是 badge，但没有 labels 中文标签")

    derived_ids = [d.id for d in pack.derived]
    for dup in _duplicates(derived_ids):
        errors.append(f"派生属性 id 重复：{dup}")
    for item in pack.derived:
        if item.id in RESERVED_NAMES or item.id in attr_ids:
            errors.append(f"派生属性 {item.id} 与属性或保留名冲突")
        if item.group not in known_groups:
            errors.append(f"派生属性 {item.id} 引用了不存在的分组 {item.group}")
        if item.display == "bar" and item.max is None and item.min is None:
            warnings.append(f"派生属性 {item.id} 的 display=bar 未指定上下界")

    base = _initial_base(pack)
    derived_values, derive_errors = _derive_all(pack, base)
    errors.extend(derive_errors)

    # 空分组：不渲染空壳面板。
    used_groups = {a.group for a in pack.attributes} | {d.group for d in pack.derived}
    for group in pack.groups:
        if group.id not in used_groups:
            errors.append(f"分组 {group.id} 没有任何属性或派生属性")

    if len(pack.attributes) + len(pack.derived) > 36:
        warnings.append(
            f"共有 {len(pack.attributes) + len(pack.derived)} 个属性/派生指标，"
            "界面会按组折叠显示；超过 36 项时请确认玩家能快速抓住重点"
        )

    base_allowed = set(attr_ids)
    full_values = {**base, **derived_values}
    full_allowed = base_allowed | set(derived_ids) | set(RESERVED_VARS)
    action_ids: list[str] = []

    def check_effect(effect, where: str) -> None:
        if effect.target not in base_allowed:
            if effect.target in set(derived_ids):
                errors.append(f"{where}: {effect.target} 是派生属性，效果不能直接修改它")
            else:
                errors.append(f"{where}: 目标属性 {effect.target} 不存在")
            return
        for key in ("add", "set"):
            text = getattr(effect, key)
            if text is None:
                continue
            problem = check_formula(text, full_allowed, f"{where}.{key}")
            if problem:
                errors.append(problem)
                continue
            try:
                evaluate_formula(text, _context(pack, base, derived_values),
                                 f"{where}.{key}")
            except FormulaError as exc:
                errors.append(f"{where}.{key}: 初始状态下无法计算（{exc}）")

    # ── 动作 ───────────────────────────────────────────────────────────────
    for a_idx, action in enumerate(pack.actions):
        action_ids.append(action.id)
        where_action = f"actions[{a_idx}]({action.id})"
        for r_idx, req in enumerate(action.requirements):
            where = f"{where_action}.requirements[{r_idx}].when"
            problem = check_formula(req.when, full_allowed, where)
            if problem:
                errors.append(problem)
                continue
            try:
                evaluate_formula(req.when, _context(pack, base, derived_values),
                                 where)
            except FormulaError as exc:
                errors.append(f"{where}: 初始状态下无法计算（{exc}）")

        if not action.effects and not any(o.effects for o in action.outcomes):
            errors.append(f"{where_action}: 至少要有一条效果")
        for e_idx, effect in enumerate(action.effects):
            check_effect(effect, f"{where_action}.effects[{e_idx}]")

        outcome_ids = [o.id for o in action.outcomes]
        for dup in _duplicates(outcome_ids):
            errors.append(f"{where_action}: 结果分支 id 重复：{dup}")
        weight_positive = False
        weight_broken = False
        for o_idx, outcome in enumerate(action.outcomes):
            where_o = f"{where_action}.outcomes[{o_idx}]({outcome.id})"
            problem = check_formula(outcome.weight, full_allowed, f"{where_o}.weight")
            if problem:
                errors.append(problem)
                weight_broken = True
            else:
                try:
                    weight = evaluate_formula(outcome.weight, _context(pack, base, derived_values),
                                              f"{where_o}.weight")
                    if weight < 0:
                        errors.append(f"{where_o}.weight: 初始权重为负数（{weight}）")
                        weight_broken = True
                    elif weight > 0:
                        weight_positive = True
                except FormulaError as exc:
                    errors.append(f"{where_o}.weight: 初始状态下无法计算（{exc}）")
                    weight_broken = True
            for e_idx, effect in enumerate(outcome.effects):
                check_effect(effect, f"{where_o}.effects[{e_idx}]")
        if action.outcomes and not weight_positive and not weight_broken:
            errors.append(f"{where_action}: 所有结果分支的初始权重都是 0，动作将没有有效结果")
    for dup in _duplicates(action_ids):
        errors.append(f"动作 id 重复：{dup}")

    # ── 局部规则钩子（受 permissions.rule_hooks 授权；不是任意脚本）──────────
    hook_ids = [h.id for h in pack.hooks]
    for dup in _duplicates(hook_ids):
        errors.append(f"规则钩子 id 重复：{dup}")
    if pack.hooks and not pack.permissions.rule_hooks:
        errors.append(
            "模式包含 hooks，但 permissions.rule_hooks 未设为 true（请显式声明权限）"
        )
    for h_idx, hook in enumerate(pack.hooks):
        where_h = f"hooks[{h_idx}]({hook.id})"
        where = f"{where_h}.when"
        problem = check_formula(hook.when, full_allowed, where)
        if problem:
            errors.append(problem)
        else:
            try:
                evaluate_formula(hook.when, _context(pack, base, derived_values), where)
            except FormulaError as exc:
                errors.append(f"{where}: 初始状态下无法计算（{exc}）")
        for e_idx, effect in enumerate(hook.effects):
            check_effect(effect, f"{where_h}.effects[{e_idx}]")
    # ── 结局 ───────────────────────────────────────────────────────────────
    ending_ids = [e.id for e in pack.endings]
    for dup in _duplicates(ending_ids):
        errors.append(f"结局 id 重复：{dup}")
    for e_idx, ending in enumerate(pack.endings):
        where = f"endings[{e_idx}]({ending.id}).when"
        problem = check_formula(ending.when, full_allowed, where)
        if problem:
            errors.append(problem)
            continue
        try:
            hit = evaluate_formula(ending.when, _context(pack, base, derived_values), where)
            if hit:
                warnings.append(
                    f"初始状态已满足结局「{ending.title}」；第一次行动后可能立即结束"
                )
        except FormulaError as exc:
            errors.append(f"{where}: 初始状态下无法计算（{exc}）")

    # ── 声明式自定义面板（受 permissions.custom_panels 授权；只绑定属性 id）──
    panel_ids = [p.id for p in pack.panels]
    for dup in _duplicates(panel_ids):
        errors.append(f"自定义面板 id 重复：{dup}")
    if pack.panels and not pack.permissions.custom_panels:
        errors.append(
            "模式包含 panels，但 permissions.custom_panels 未设为 true（请显式声明权限）"
        )
    known_metrics = set(attr_ids) | set(derived_ids)
    for p_idx, panel in enumerate(pack.panels):
        where_p = f"panels[{p_idx}]({panel.id})"
        for mid in panel.metrics:
            if mid not in known_metrics:
                errors.append(f"{where_p}.metrics: 未知属性/派生 id {mid}")
        for dup in _duplicates(panel.metrics):
            errors.append(f"{where_p}.metrics: 指标重复 {dup}")

    # ── 权限声明的一致性提醒（不阻断） ─────────────────────────────────────
    if pack.permissions.custom_panels and not pack.panels:
        warnings.append("已声明 custom_panels 权限但未使用 panels（不阻断）")
    if pack.permissions.rule_hooks and not pack.hooks:
        warnings.append("已声明 rule_hooks 权限但未使用 hooks（不阻断）")

    # ── 写作投影 ───────────────────────────────────────────────────────────
    known_projection = set(attr_ids) | set(derived_ids)
    for fid in pack.writer_projection.focus:
        if fid not in known_projection:
            errors.append(f"writer_projection.focus: 未知属性/派生 id {fid}")
    if len(set(pack.writer_projection.focus)) != len(pack.writer_projection.focus):
        warnings.append("writer_projection.focus 有重复项，投影时会自动去重")

    # ── 自动模拟优先顺序（可选） ───────────────────────────────────────────
    if pack.autoplay is not None and pack.autoplay.priority:
        unknown_actions = [aid for aid in pack.autoplay.priority if aid not in set(action_ids)]
        if unknown_actions:
            errors.append(f"autoplay.priority: 未知动作 id {', '.join(unknown_actions)}")
        if len(set(pack.autoplay.priority)) != len(pack.autoplay.priority):
            warnings.append("autoplay.priority 有重复项，将按首次出现顺序处理")

    return ValidationResult(pack, errors, warnings)


__all__ = ["ValidationResult", "validate_pack_dict"]
