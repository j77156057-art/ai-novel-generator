# -*- coding: utf-8 -*-
"""ModePack 自动模拟：用真实运行时 + 种子随机玩家跑完整局。

用途：
1. 生成/修改模式包后的自动体检（死路、越界、非有限数、结局不可达）；
2. 工坊预览里的「跑 20 局看看」；
3. 平衡性观察（各动作/结局分布）。它不代替真人试玩，也不调用模型。
"""
from __future__ import annotations

import random
from collections import Counter
from typing import Any

from app.mode_packs import engine
from app.mode_packs.schema import ModePack


def _pick_action(pack: ModePack, state: dict[str, Any], rng: random.Random,
                 ambitious: bool = False, preferred: list[str] | None = None) -> str | None:
    actions = [a for a in engine.available_actions(pack, state) if a["available"]]
    if not actions:
        return None
    if preferred:
        available_ids = {str(item["id"]) for item in actions}
        for candidate in preferred:
            if candidate in available_ids:
                return candidate
        # 优先列表里的动作此刻都不可用时，按「条件最多」兜底，避免直接退回纯随机。
        ambitious = True
    if ambitious:
        # 通用「贪心探索」策略：优先选条件最多、最可能触发稀有分支的行动。
        # 不依赖任何具体模式包的 id，纯粹按规则结构做覆盖探索。
        req_count = {a.id: len(a.requirements) for a in pack.actions}
        top = max(req_count.get(str(item["id"]), 0) for item in actions)
        pool = [item for item in actions if req_count.get(str(item["id"]), 0) == top]
        return str(rng.choice(pool)["id"])
    return str(rng.choice(actions)["id"])


def simulate_pack(pack: ModePack, *, runs: int = 24, base_seed: int = 20261227,
                  max_turns: int | None = None,
                  strategy: str = "mixed") -> dict[str, Any]:
    run_count = max(1, int(runs))
    if strategy not in {"mixed", "random", "ambitious"}:
        raise ValueError(f"未知自动模拟策略：{strategy}")
    cap = pack.turn.max_turns if max_turns is None else max(1, min(int(max_turns), pack.turn.max_turns))
    anomalies: list[dict[str, Any]] = []
    ending_counts: Counter[str] = Counter()
    ending_titles: dict[str, str] = {
        e.id: e.title for e in pack.endings
    }
    action_counts: Counter[str] = Counter()
    used_actions: set[str] = set()
    turns_total = 0
    completed_runs = 0
    sample_events: list[dict[str, Any]] = []
    sample_projection = ""
    sample_text = ""
    first_run_trace: list[dict[str, Any]] = []
    max_observed_turn = 0

    for run_index in range(run_count):
        seed = int(base_seed) + run_index
        state = engine.initial_state(pack)
        rng = random.Random(seed * 7919 + 17)
        trace: list[dict[str, Any]] = []
        last_turn_seen = 0
        for _step in range(min(cap + 2, pack.turn.max_turns + 2)):
            if state.get("status") == "ended":
                break
            current_turn = int(state.get("turn") or 1)
            last_turn_seen = max(last_turn_seen, current_turn)
            ambitious = strategy == "ambitious" or (
                strategy == "mixed" and run_index % 2 == 1
            )
            preferred = None
            if ambitious and pack.autoplay is not None and pack.autoplay.priority:
                preferred = list(pack.autoplay.priority)
            action_id = _pick_action(pack, state, rng, ambitious=ambitious,
                                     preferred=preferred)
            if action_id is None:
                anomalies.append({
                    "kind": "dead_end", "seed": seed, "turn": current_turn,
                    "message": f"第 {current_turn} {pack.turn.label}没有任何可执行行动，玩家卡死",
                })
                break
            action_counts[action_id] += 1
            used_actions.add(action_id)
            try:
                result = engine.resolve_action(
                    pack, state, action_id,
                    rng_seed=f"sim:{seed}:{current_turn}:{action_id}",
                )
            except Exception as exc:  # noqa: BLE001 —— 把引擎/规则错误记成可读异常
                anomalies.append({
                    "kind": "runtime_error", "seed": seed, "turn": current_turn,
                    "action_id": action_id,
                    "message": f"第 {current_turn} {pack.turn.label}执行「{action_id}」失败：{exc}",
                })
                break
            state = result["state"]
            event = result["event"]
            trace.append({
                "turn": current_turn,
                "action_id": action_id,
                "action_label": event["action_label"],
                "outcome_label": event["outcome_label"],
                "changes": event["changes"],
                "text": event["text"],
                "ended": event["ended"],
            })
            if not trace or len(trace) > 60:
                trace = trace[-60:]
        max_observed_turn = max(max_observed_turn, last_turn_seen)
        # 结局 / 轮次检查
        ending = state.get("ending") if isinstance(state.get("ending"), dict) else None
        if state.get("status") == "ended" and ending is not None:
            eid = str(ending.get("id") or "unknown")
            ending_counts[eid] += 1
            ending_titles.setdefault(eid, str(ending.get("title") or eid))
            completed_runs += 1
        else:
            anomalies.append({
                "kind": "not_ended", "seed": seed,
                "turn": int(state.get("turn") or 1),
                "message": f"种子 {seed} 在 {cap} 个上限内没有结束（回合推进/结局条件可能缺失）",
            })
        turns_total += len(trace)
        # 基础属性域检查（引擎自身也会 clamp；这里复核结果没有越界/NaN）
        for attr in pack.attributes:
            value = state["attrs"].get(attr.id)
            if not isinstance(value, (int, float)):
                anomalies.append({
                    "kind": "non_numeric", "seed": seed, "message": f"{attr.label} 不是数字",
                })
                continue
            if not (attr.min - 1e-6 <= float(value) <= ((attr.max if attr.max is not None else value) + 1e-6)):
                anomalies.append({
                    "kind": "out_of_bounds", "seed": seed,
                    "message": f"{attr.label}={value} 超出 [{attr.min}, {attr.max}]",
                })
        if run_index == 0:
            sample_events = list(state.get("log") or [])[-6:]
            sample_projection = str(engine.render_snapshot(pack, state)["writer_projection"]["text"])
            sample_text = (
                f"种子 {seed}：共 {len(trace)} 手；结局「{ending.get('title') if ending else '未结束'}」"
            )
            first_run_trace = trace[-12:]
        # 保存最后一个种子（通常已结束）的投影，便于 UI 展示收束态
        if run_index == run_count - 1:
            sample_projection = str(engine.render_snapshot(pack, state)["writer_projection"]["text"])

    checks: list[dict[str, Any]] = [
        {
            "id": "engine_completed",
            "label": "引擎完整跑完",
            "ok": not any(a["kind"] == "runtime_error" for a in anomalies),
            "detail": "没有公式/效果/结局求值异常" if not anomalies else "存在运行时异常，见 anomalies",
        },
        {
            "id": "no_dead_end",
            "label": "每回合都有行动可做",
            "ok": not any(a["kind"] == "dead_end" for a in anomalies),
            "detail": "随机策略下未出现无可用行动的死路",
        },
        {
            "id": "attribute_bounds",
            "label": "属性始终在边界内",
            "ok": not any(a["kind"] in {"out_of_bounds", "non_numeric"} for a in anomalies),
            "detail": "基础属性按 min/max 截断且均为有限数字",
        },
        {
            "id": "runs_finished",
            "label": "全部模拟局正常结束",
            "ok": completed_runs == run_count and not any(a["kind"] == "not_ended" for a in anomalies),
            "detail": f"{completed_runs}/{run_count} 局在 {pack.turn.max_turns} {pack.turn.label}内触达结局",
        },
    ]
    warnings: list[str] = []
    for action in pack.actions:
        if action.id not in used_actions:
            warnings.append(f"自动模拟中从未选中动作「{action.label}」（{action.id}）")
    for ending in pack.endings:
        if ending_counts.get(ending.id, 0) == 0:
            warnings.append(f"自动模拟中未出现结局「{ending.title}」（{ending.id}）")
    # 只有随机策略时，稀有结局可能本来就不出现；这是提醒而不是阻断。
    if not anomalies:
        warnings.append("自动模拟只验证结构健壮性（死路/越界/结局收敛），不能证明玩法平衡或有趣，仍需真人试玩")

    endings_out = [
        {"id": eid, "title": ending_titles.get(eid, eid), "count": count}
        for eid, count in sorted(ending_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    actions_out = [
        {"id": a.id, "label": a.label, "count": action_counts.get(a.id, 0)}
        for a in pack.actions
    ]
    return {
        "ok": bool(not anomalies and completed_runs == run_count),
        "runs": run_count,
        "strategy": strategy,
        "completed_runs": completed_runs,
        "base_seed": int(base_seed),
        "avg_turns": round(turns_total / max(1, run_count), 2),
        "max_observed_turn": max_observed_turn,
        "endings": endings_out,
        "actions": actions_out,
        "anomalies": anomalies[:30],
        "checks": checks,
        "warnings": warnings,
        "sample_events": sample_events,
        "sample_projection": sample_projection,
        "sample_text": sample_text,
        "sample_trace": first_run_trace,
    }


__all__ = ["simulate_pack"]
