# -*- coding: utf-8 -*-
"""ClosureContract v2 的确定性闭合性门禁（纯函数、不读库、不调用模型）。

输入是**完整 plan 字典**（含可选 ``closure`` 键）。没有 closure（或 closure 为
None）时返回 ``status="skipped"``，不把「没查」伪装成「通过」，也不影响 legacy。

判定范围：
- closure 与既有 plan 字段（time_events / loop_layers / trick_points / threads /
  time_model / timeline / volumes）的逐项对齐；
- 因果图：cause/effect 互为逆、无悬空引用、普通边不得成环（Kahn 残余拓扑），
  所有回边必须由 ``closure.loops[].transitions`` 中合法 rewind/close 授权；
- 轮次与真嵌套：RoundSpec 归属、编号连续、事件归属、child 在 parent round 内；
- 时间理论：kind/rules/rewinds 对齐、rewind 前置条件与代价、carry/reset；
- 公平线索：至少 2 条去重线索、[plant, reveal) 章号、timeline 原文命中、
  premise fact 绑定、reader 知识授予见证、禁止提前授予 truth；
- 收束：thread payoff、trick reveal、loop close/exit 均落到合法事件并沿因果
  链到达 ``ending.final_event``；cutoff 不晚于末章且无 cutoff 后义务；S9a 首尾。

预算超限由 ``closure_budget_violations`` 统一报出（与 story_plan.validate_limits
共用同一组常量与 code），本模块再把它们折算为 ``closure_budget_exceeded``。
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import hashlib
import json

# ── 预算常量（单一口径；story_plan.validate_limits 复用同一组数值）──────────
CLOSURE_TOTAL_ROUNDS_MAX = 48
CLOSURE_LAYERS_MAX = 4
CLOSURE_ROUNDS_PER_LOOP_MAX = 12
CLOSURE_FRAMES_MAX = 120
CLOSURE_FACTS_MAX = 40
CLOSURE_GRANTS_MAX = 80
CLOSURE_CLUES_MAX = 40
CLOSURE_TRICKS_MAX = 20
CLOSURE_PAYOFFS_MAX = 60
CLOSURE_MOTIFS_MAX = 40
CLOSURE_JSON_CHARS_MAX = 24_000

#: 稳定违反码（code 只增不改；前端/测试可直接映射）。
CODES = (
    "closure_alignment_violation",
    "dangling_ref",
    "edge_not_reciprocal",
    "unauthorized_cycle",
    "back_edge_unbound",
    "round_gap",
    "round_event_unassigned",
    "child_outside_parent_round",
    "loop_unclosed",
    "rewind_unbound",
    "rewind_precondition_unmet",
    "carry_reset_mismatch",
    "theory_violation",
    "clue_count_insufficient",
    "clue_after_reveal",
    "clue_not_observed",
    "clue_premise_missing",
    "trick_fact_conflict",
    "early_truth_knowledge",
    "knowledge_without_witness",
    "payoff_unbound",
    "payoff_not_reachable",
    "ending_not_closing",
    "closure_budget_exceeded",
    "no_head_tail_echo",
)

#: checks 分组键（恒有这些键；每个值为 {"ok": bool, "n": int}）。
CHECK_KEYS = (
    "alignment", "causal_graph", "rounds", "loops", "nesting", "theory",
    "fair_clues", "knowledge", "payoffs", "ending", "budget", "head_tail_echo",
)

_GROUP_BY_CODE = {
    "closure_alignment_violation": "alignment",
    "dangling_ref": "causal_graph",
    "edge_not_reciprocal": "causal_graph",
    "unauthorized_cycle": "causal_graph",
    "back_edge_unbound": "causal_graph",
    "round_gap": "rounds",
    "round_event_unassigned": "rounds",
    "loop_unclosed": "loops",
    "child_outside_parent_round": "nesting",
    "rewind_unbound": "theory",
    "rewind_precondition_unmet": "theory",
    "carry_reset_mismatch": "theory",
    "theory_violation": "theory",
    "clue_count_insufficient": "fair_clues",
    "clue_after_reveal": "fair_clues",
    "clue_not_observed": "fair_clues",
    "clue_premise_missing": "fair_clues",
    "trick_fact_conflict": "fair_clues",
    "early_truth_knowledge": "knowledge",
    "knowledge_without_witness": "knowledge",
    "payoff_unbound": "payoffs",
    "payoff_not_reachable": "payoffs",
    "ending_not_closing": "ending",
    "closure_budget_exceeded": "budget",
    "no_head_tail_echo": "head_tail_echo",
}

#: 预算类 LimitViolation code（validate_limits 用；append-only 进 LIMIT_CODES）。
BUDGET_CODES = (
    "too_many_rounds", "too_many_closure_loops", "too_many_closure_frames",
    "too_many_facts", "too_many_grants", "too_many_clues",
    "too_many_closure_tricks", "too_many_payoffs", "too_many_motifs",
    "closure_json_too_large",
)


@dataclass(frozen=True)
class ClosureViolation:
    """一条闭合性违规（稳定 code + 可定位 paths + 可读 message）。"""

    code: str
    paths: tuple[str, ...]
    message: str

    def to_dict(self) -> dict:
        return {"code": self.code, "paths": list(self.paths), "message": self.message}


@dataclass(frozen=True)
class ClosureGateResult:
    """闭合性门禁结果。``semantic="not_run"``：确定性层不冒充语义审计。"""

    status: str                       # "pass" | "block" | "skipped"
    violations: tuple[ClosureViolation, ...] = ()
    checks: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    plan_hash: str = ""
    semantic: str = "not_run"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "violations": [item.to_dict() for item in self.violations],
            "checks": self.checks,
            "stats": self.stats,
            "plan_hash": self.plan_hash,
            "semantic": self.semantic,
        }


# ── 基础工具 ────────────────────────────────────────────────────────────────
def _dicts(raw) -> list[dict]:
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _strs(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if isinstance(item, (str, int)) and str(item)]


def _ints(raw) -> list[int]:
    if not isinstance(raw, list):
        return []
    return [item for item in raw if _int(item)]


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _id_list(raw) -> list[str]:
    """把 ["w1"] 或 [{"id":"w1"}] 统一成 id 列表。"""
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and item:
            out.append(item)
        elif isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]:
            out.append(item["id"])
    return out


def _plan_hash(plan) -> str:
    try:
        canonical = json.dumps(plan, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        canonical = repr(plan)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _last_chapter(plan: dict) -> int:
    volumes = _dicts(plan.get("volumes"))
    if volumes and _int(volumes[-1].get("end")):
        return volumes[-1]["end"]
    timeline = _dicts(plan.get("timeline"))
    chapters = [item.get("chapter") for item in timeline if _int(item.get("chapter"))]
    return max(chapters) if chapters else 0


# ── 预算（与 validate_limits 共用）──────────────────────────────────────────
def closure_budget_violations(closure) -> list[tuple[str, str, int, int, str]]:
    """返回 ``(code, path, limit, actual, message)``；超限不截断、不抛异常。"""
    if not isinstance(closure, dict):
        return []
    out: list[tuple[str, str, int, int, str]] = []

    def add(code: str, path: str, limit: int, actual: int, message: str) -> None:
        out.append((code, path, limit, actual, message))

    rounds = _dicts(closure.get("rounds"))
    if len(rounds) > CLOSURE_TOTAL_ROUNDS_MAX:
        add("too_many_rounds", "closure.rounds", CLOSURE_TOTAL_ROUNDS_MAX, len(rounds),
            f"closure 总轮次最多 {CLOSURE_TOTAL_ROUNDS_MAX}，当前 {len(rounds)}")
    groups: dict[str, int] = {}
    for round_item in rounds:
        loop_id = str(round_item.get("loop") or "")
        groups[loop_id] = groups.get(loop_id, 0) + 1
    for loop_id, count in sorted(groups.items()):
        if count > CLOSURE_ROUNDS_PER_LOOP_MAX:
            add("too_many_rounds", f"closure.rounds[{loop_id}]",
                CLOSURE_ROUNDS_PER_LOOP_MAX, count,
                f"循环 {loop_id or '?'} 的轮次最多 {CLOSURE_ROUNDS_PER_LOOP_MAX}，当前 {count}")
    for loop_item in _dicts(closure.get("loops")):
        declared = loop_item.get("rounds")
        if _int(declared) and declared > CLOSURE_ROUNDS_PER_LOOP_MAX:
            loop_id = str(loop_item.get("id") or "?")
            add("too_many_rounds", f"closure.loops[{loop_id}].rounds",
                CLOSURE_ROUNDS_PER_LOOP_MAX, declared,
                f"循环 {loop_id} 的 rounds 最多 {CLOSURE_ROUNDS_PER_LOOP_MAX}，当前 {declared}")

    checks = (
        ("loops", "too_many_closure_loops", CLOSURE_LAYERS_MAX),
        ("frames", "too_many_closure_frames", CLOSURE_FRAMES_MAX),
        ("facts", "too_many_facts", CLOSURE_FACTS_MAX),
        ("grants", "too_many_grants", CLOSURE_GRANTS_MAX),
        ("clues", "too_many_clues", CLOSURE_CLUES_MAX),
        ("tricks", "too_many_closure_tricks", CLOSURE_TRICKS_MAX),
        ("payoffs", "too_many_payoffs", CLOSURE_PAYOFFS_MAX),
        ("motifs", "too_many_motifs", CLOSURE_MOTIFS_MAX),
    )
    for key, code, limit in checks:
        raw = closure.get(key)
        if isinstance(raw, list) and len(raw) > limit:
            add(code, f"closure.{key}", limit, len(raw),
                f"closure.{key} 最多 {limit} 条，当前 {len(raw)} 条")
    try:
        size = len(json.dumps(closure, ensure_ascii=False, separators=(",", ":")))
    except (TypeError, ValueError):
        size = 0
    if size > CLOSURE_JSON_CHARS_MAX:
        add("closure_json_too_large", "closure", CLOSURE_JSON_CHARS_MAX, size,
            f"closure JSON {size} 字符，超过上限 {CLOSURE_JSON_CHARS_MAX}")
    return out


# ── 图工具 ──────────────────────────────────────────────────────────────────
def _reachable(adjacency: dict[str, list[str]], starts, target: str) -> bool:
    if target not in adjacency:
        return False
    seen = set(starts)
    queue = deque(starts)
    while queue:
        node = queue.popleft()
        if node == target:
            return True
        for nxt in adjacency.get(node, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return False


def _reach_to_final(adjacency: dict[str, list[str]], final_id: str) -> set[str]:
    """反向 BFS：能沿 cause 链到达 final 的节点集合。"""
    if final_id not in adjacency:
        return set()
    reverse: dict[str, list[str]] = {node: [] for node in adjacency}
    for node, targets in adjacency.items():
        for target in targets:
            if target in reverse:
                reverse[target].append(node)
    seen = {final_id}
    queue = deque([final_id])
    while queue:
        node = queue.popleft()
        for prev in reverse.get(node, ()):
            if prev not in seen:
                seen.add(prev)
                queue.append(prev)
    return seen


def _cyclic_scc_count(nodes: list[str], edges: set[tuple[str, str]]) -> int:
    """迭代 Kosaraju：统计含环 SCC（size>1 或自环）的数量。"""
    adj: dict[str, list[str]] = {node: [] for node in nodes}
    rev: dict[str, list[str]] = {node: [] for node in nodes}
    for left, right in edges:
        if left in adj and right in adj:
            adj[left].append(right)
            rev[right].append(left)
    order: list[str] = []
    visited: set[str] = set()
    for root in sorted(nodes):
        if root in visited:
            continue
        stack: list[tuple[str, int]] = [(root, 0)]
        visited.add(root)
        while stack:
            node, index = stack[-1]
            if index < len(adj[node]):
                stack[-1] = (node, index + 1)
                nxt = adj[node][index]
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append((nxt, 0))
            else:
                order.append(node)
                stack.pop()
    assigned: set[str] = set()
    count = 0
    for root in reversed(order):
        if root in assigned:
            continue
        component: list[str] = []
        stack = [root]
        assigned.add(root)
        while stack:
            node = stack.pop()
            component.append(node)
            for prev in rev[node]:
                if prev not in assigned:
                    assigned.add(prev)
                    stack.append(prev)
        if len(component) > 1:
            count += 1
        elif any(edge == (root, root) for edge in edges):
            count += 1
    return count


def _kahn_residual(nodes: list[str], edges: set[tuple[str, str]]) -> list[str]:
    """Kahn 拓扑：返回未能入队的节点（非空 => 普通边中存在有向环）。"""
    adjacency: dict[str, list[str]] = {node: [] for node in nodes}
    indegree: dict[str, int] = {node: 0 for node in nodes}
    for left, right in edges:
        if left in adjacency and right in adjacency:
            adjacency[left].append(right)
            indegree[right] += 1
    queue = deque(sorted(node for node in nodes if indegree[node] == 0))
    ordered = 0
    while queue:
        node = queue.popleft()
        ordered += 1
        for nxt in adjacency[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    return sorted(node for node in nodes if indegree[node] > 0)


def _round_bounds(round_item: dict, by_id: dict[str, dict]) -> tuple[int, int] | None:
    chapters: list[int] = []
    for key in ("start_event", "end_event"):
        event = by_id.get(str(round_item.get(key) or ""))
        if event and _int(event.get("chapter")):
            chapters.append(event["chapter"])
    if len(chapters) == 2:
        return min(chapters), max(chapters)
    return None


def _skipped(plan) -> ClosureGateResult:
    return ClosureGateResult(
        status="skipped",
        violations=(),
        checks={},
        stats={"closure_present": False},
        plan_hash=_plan_hash(plan) if isinstance(plan, dict) else "",
        semantic="not_run",
    )


def closure_gate(plan: dict | None) -> ClosureGateResult:
    """对完整 plan 的 closure 契约做确定性闭合性判定。"""
    if not isinstance(plan, dict):
        return _skipped(plan)
    raw_closure = plan.get("closure")
    if raw_closure is None:
        return _skipped(plan)
    plan_hash = _plan_hash(plan)
    if not isinstance(raw_closure, dict):
        violation = ClosureViolation(
            "closure_alignment_violation", ("closure",),
            "closure 必须是 ClosureContract 对象（不能是标量或数组）")
        checks = {key: {"ok": key != "alignment", "n": 1 if key == "alignment" else 0}
                  for key in CHECK_KEYS}
        return ClosureGateResult(
            status="block", violations=(violation,), checks=checks,
            stats={"closure_present": True}, plan_hash=plan_hash, semantic="not_run")

    closure = raw_closure
    events = _dicts(plan.get("time_events"))
    by_id = {str(event.get("id")): event for event in events
             if isinstance(event.get("id"), str) and event.get("id")}
    event_ids = set(by_id)
    event_index = {str(event.get("id")): index for index, event in enumerate(events)}
    timeline = _dicts(plan.get("timeline"))
    timeline_text: dict[int, str] = {}
    for item in timeline:
        chapter = item.get("chapter")
        if _int(chapter):
            timeline_text[chapter] = (timeline_text.get(chapter, "")
                                      + " " + str(item.get("event") or "")).strip()
    layers = _dicts(plan.get("loop_layers"))
    layers_by_depth = {layer.get("depth"): layer for layer in layers
                       if _int(layer.get("depth"))}
    trick_points = _dicts(plan.get("trick_points"))
    tricks_by_id = {str(trick.get("id")): trick for trick in trick_points
                    if isinstance(trick.get("id"), str)}
    threads = _dicts(plan.get("threads"))
    volumes = _dicts(plan.get("volumes"))
    last = _last_chapter(plan)
    first_end = volumes[0].get("end") if volumes and _int(volumes[0].get("end")) else None
    prev_end = (volumes[-2].get("end") if len(volumes) >= 2
                and _int(volumes[-2].get("end")) else 0)
    time_model = plan.get("time_model") if isinstance(plan.get("time_model"), dict) else None

    frames = _dicts(closure.get("frames"))
    rounds = _dicts(closure.get("rounds"))
    loops = _dicts(closure.get("loops"))
    facts = _dicts(closure.get("facts"))
    grants = _dicts(closure.get("grants"))
    clues = _dicts(closure.get("clues"))
    trick_bindings = _dicts(closure.get("tricks"))
    motifs = _dicts(closure.get("motifs"))
    payoffs = _dicts(closure.get("payoffs"))
    ending = _dict(closure.get("ending"))
    theory = _dict(closure.get("theory"))

    facts_by_id = {str(fact.get("id")): fact for fact in facts
                   if isinstance(fact.get("id"), str)}
    bindings_by_id = {str(binding.get("id")): binding for binding in trick_bindings
                      if isinstance(binding.get("id"), str)}

    violations: list[ClosureViolation] = []

    def add(code: str, paths, message: str) -> None:
        violations.append(ClosureViolation(code=code, paths=tuple(str(p) for p in paths),
                                           message=message))

    # ── 1. closure 与 plan 顶层对齐 ──────────────────────────────────────
    version = closure.get("version", 2)
    if version != 2:
        add("closure_alignment_violation", ("closure.version",),
            f"closure.version 必须为 2，当前为 {version!r}")
    profile = closure.get("profile")
    if profile not in ("time", "general"):
        add("closure_alignment_violation", ("closure.profile",),
            f"closure.profile 必须是 time 或 general，当前为 {profile!r}")
        profile = "time" if time_model is not None else "general"
    if profile == "time" and time_model is None:
        add("closure_alignment_violation", ("closure.profile",),
            "profile=time 要求 plan.time_model 存在（固定时间理论）")
    if profile == "general" and time_model is not None:
        add("closure_alignment_violation", ("closure.profile",),
            "profile=general 要求 plan.time_model 为 null（时间题材请用 profile=time）")

    # 事件 / frames 一一对应
    seen_events: list[str] = []
    frame_by_event: dict[str, dict] = {}
    for index, frame in enumerate(frames):
        event_id = frame.get("event")
        if event_id not in event_ids:
            add("closure_alignment_violation", (f"closure.frames[{index}].event",),
                f"frame 引用了不存在的 time_event：{event_id!r}")
            continue
        if event_id in frame_by_event:
            add("closure_alignment_violation", (f"closure.frames[{index}].event",),
                f"time_event {event_id} 被多个 frame 重复覆盖")
            continue
        frame_by_event[event_id] = frame
        seen_events.append(event_id)
    if len(frames) != len(events):
        add("closure_alignment_violation", ("closure.frames",),
            f"len(frames)={len(frames)} 必须等于 len(time_events)={len(events)}")
    for event_id in sorted(event_ids - set(seen_events)):
        add("closure_alignment_violation", ("closure.frames",),
            f"time_event {event_id} 没有对应的 frame")
    if len(frames) != len(seen_events) and len(frames) == len(events):
        add("closure_alignment_violation", ("closure.frames",),
            "frames 与 time_events 不是一一对应（存在重复或悬空映射）")

    # 理论 / 时间模型对齐
    expected_kind = time_model.get("kind") if time_model else "none"
    if theory.get("model_kind") != expected_kind:
        add("closure_alignment_violation", ("closure.theory.model_kind",),
            f"theory.model_kind={theory.get('model_kind')!r} 与 time_model.kind="
            f"{expected_kind!r} 不一致")
    tm_rewinds = set(_id_list((time_model or {}).get("rewinds")))
    th_rewinds = _id_list(theory.get("rewinds"))
    if len(th_rewinds) != len(set(th_rewinds)):
        add("closure_alignment_violation", ("closure.theory.rewinds",),
            "theory.rewinds 存在重复 id")
    if set(th_rewinds) != tm_rewinds:
        add("closure_alignment_violation", ("closure.theory.rewinds",),
            f"theory.rewinds={sorted(set(th_rewinds))} 与 time_model.rewinds="
            f"{sorted(tm_rewinds)} 不一致")
    th_rules = _id_list(theory.get("rules"))
    tm_rules = set(_id_list((time_model or {}).get("rules")))
    if set(th_rules) != tm_rules:
        add("closure_alignment_violation", ("closure.theory.rules",),
            f"theory.rules={sorted(set(th_rules))} 与 time_model.rules="
            f"{sorted(tm_rules)} 不一致")

    # ── 2. loops 与 loop_layers 对齐 + 轮次编号 ──────────────────────────
    has_loop_structure = bool(loops or rounds or layers)
    loops = sorted(loops, key=lambda item: (item.get("depth") if _int(item.get("depth")) else 999))
    ordered_layers = sorted(layers, key=lambda item: (item.get("depth") if _int(item.get("depth")) else 999))
    if len(loops) > CLOSURE_LAYERS_MAX or len(layers) > CLOSURE_LAYERS_MAX:
        add("closure_budget_exceeded", ("closure.loops",),
            f"循环层最多 {CLOSURE_LAYERS_MAX} 层")
    layer_depths = [layer.get("depth") for layer in ordered_layers]
    if layers and layer_depths != list(range(len(layers))):
        add("round_gap", ("loop_layers",),
            f"loop_layers depth 必须从 0 连续递增，当前 {layer_depths}")
    if len(loops) != len(layers):
        add("closure_alignment_violation", ("closure.loops",),
            f"closure.loops={len(loops)} 必须与 loop_layers={len(layers)} 一一对应")
    loop_depths = [loop.get("depth") for loop in loops]
    if loops and loop_depths != list(range(len(loops))):
        add("round_gap", ("closure.loops",),
            f"closure.loops depth 必须从 0 连续递增，当前 {loop_depths}")
    loop_by_id: dict[str, dict] = {}
    loop_index_by_id: dict[str, int] = {}
    for index, loop in enumerate(loops):
        loop_id = loop.get("id")
        if not isinstance(loop_id, str) or not loop_id:
            add("closure_alignment_violation", (f"closure.loops[{index}].id",),
                "loop.id 必须是非空字符串")
            continue
        if loop_id in loop_by_id:
            add("closure_alignment_violation", (f"closure.loops[{index}].id",),
                f"loop.id 重复：{loop_id}")
        loop_by_id[loop_id] = loop
        loop_index_by_id[loop_id] = index
        depth = loop.get("depth")
        layer = layers_by_depth.get(depth) if _int(depth) else None
        if layer is not None:
            if loop.get("rounds") != layer.get("rounds"):
                add("closure_alignment_violation",
                    (f"closure.loops[{index}].rounds", f"loop_layers[{depth}].rounds"),
                    f"loop {loop_id} rounds={loop.get('rounds')!r} 与 loop_layers "
                    f"rounds={layer.get('rounds')!r} 不一致")
        elif _int(depth) and depth < len(layers):
            add("closure_alignment_violation", (f"closure.loops[{index}].depth",),
                f"loop {loop_id} 的 depth={depth} 没有对应的 loop_layers 项")
    if profile == "time" and time_model is not None and not loops:
        add("round_gap", ("closure.loops",),
            "profile=time 的 closure 必须声明至少一层 loop 与 RoundSpec")
    if profile == "time" and time_model is not None and loops and not rounds:
        add("round_gap", ("closure.rounds",),
            "profile=time 的 closure 必须声明 RoundSpec 轮次")

    round_by_id: dict[str, dict] = {}
    round_index: dict[str, int] = {}
    for index, round_item in enumerate(rounds):
        rid = round_item.get("id")
        if not isinstance(rid, str) or not rid:
            add("round_gap", (f"closure.rounds[{index}].id",), "round.id 必须是非空字符串")
            continue
        expected_loop = round_item.get("loop")
        no = round_item.get("no")
        if rid in round_by_id:
            add("round_gap", (f"closure.rounds[{index}].id",), f"round.id 重复：{rid}")
            continue
        round_by_id[rid] = round_item
        round_index[rid] = index
        if expected_loop not in loop_by_id:
            add("round_gap", (f"closure.rounds[{index}].loop",),
                f"round {rid} 引用了不存在的 loop：{expected_loop!r}")
            continue
        if not _int(no):
            add("round_gap", (f"closure.rounds[{index}].no",),
                f"round {rid} 的 no 必须是整数")
            continue
        if rid != f"{expected_loop}.R{no}":
            add("round_gap", (f"closure.rounds[{index}].id",),
                f"round id 必须为 {expected_loop}.R{no}，当前 {rid}")

    rounds_by_loop: dict[str, list[dict]] = {}
    for round_item in rounds:
        rounds_by_loop.setdefault(str(round_item.get("loop") or ""), []).append(round_item)
    for loop in loops:
        loop_id = loop.get("id")
        if not isinstance(loop_id, str) or loop_id not in loop_by_id:
            continue
        declared_rounds = loop.get("rounds")
        own = rounds_by_loop.get(loop_id, [])
        if not _int(declared_rounds) or len(own) != declared_rounds:
            add("round_gap", (f"closure.loops[{loop_index_by_id[loop_id]}].rounds",),
                f"loop {loop_id} 声明 rounds={declared_rounds!r}，实际 RoundSpec {len(own)} 个")
        nos = sorted(item.get("no") for item in own if _int(item.get("no")))
        expected_nos = list(range(1, (declared_rounds if _int(declared_rounds) else len(own)) + 1))
        if nos != expected_nos:
            add("round_gap", (f"closure.loops[{loop_index_by_id[loop_id]}].transitions",),
                f"loop {loop_id} 的 round.no 必须 1..{len(expected_nos)} 连续且唯一，当前 {nos}")
        if _int(declared_rounds) and declared_rounds > CLOSURE_ROUNDS_PER_LOOP_MAX:
            add("closure_budget_exceeded", (f"closure.loops[{loop_index_by_id[loop_id]}].rounds",),
                f"loop {loop_id} 的 rounds={declared_rounds} 超过上限 "
                f"{CLOSURE_ROUNDS_PER_LOOP_MAX}")
    for loop_id in rounds_by_loop:
        if loop_id not in loop_by_id:
            add("round_gap", ("closure.rounds",),
                f"RoundSpec 引用了不存在的 loop：{loop_id!r}")

    # 轮次事件归属
    for rid, round_item in round_by_id.items():
        index = round_index[rid]
        start_id = round_item.get("start_event")
        end_id = round_item.get("end_event")
        assigned = [event_id for event_id, frame in frame_by_event.items()
                    if frame.get("round") == rid]
        if not assigned:
            add("round_event_unassigned", (f"closure.rounds[{index}]",),
                f"round {rid} 没有任何事件（每轮必须非空）")
        for key, event_id in (("start_event", start_id), ("end_event", end_id)):
            if not isinstance(event_id, str) or event_id not in event_ids:
                add("round_event_unassigned", (f"closure.rounds[{index}].{key}",),
                    f"round {rid} 的 {key}={event_id!r} 不存在")
                continue
            frame = frame_by_event.get(event_id)
            if frame is None or frame.get("round") != rid:
                add("round_event_unassigned", (f"closure.rounds[{index}].{key}",),
                    f"round {rid} 的 {key}={event_id} 未归属到该 round")
        start_event = by_id.get(str(start_id or ""))
        end_event = by_id.get(str(end_id or ""))
        if (start_event is not None and end_event is not None
                and _int(start_event.get("chapter")) and _int(end_event.get("chapter"))):
            low, high = sorted((start_event["chapter"], end_event["chapter"]))
            for event_id in assigned:
                chapter = by_id[event_id].get("chapter")
                if _int(chapter) and not low <= chapter <= high:
                    add("round_event_unassigned", (f"closure.rounds[{index}]",),
                        f"事件 {event_id}（第 {chapter} 章）不在 round {rid} 的 "
                        f"start_event/end_event 章号范围 [{low}, {high}] 内")
        loop = loop_by_id.get(str(round_item.get("loop") or ""))
        if loop is not None and _int(loop.get("depth")):
            for event_id in assigned:
                layer = by_id[event_id].get("layer")
                if _int(layer) and layer != loop["depth"]:
                    add("round_event_unassigned", (f"time_events[{event_index.get(event_id, 0)}].layer",),
                        f"事件 {event_id} 的 layer={layer} 与 round {rid} 所在层 "
                        f"{loop['depth']} 不一致")
                layer_rule = layers_by_depth.get(loop["depth"])
                chapter = by_id[event_id].get("chapter")
                if (layer_rule is not None and _int(layer_rule.get("span_start"))
                        and _int(layer_rule.get("span_end")) and _int(chapter)
                        and not layer_rule["span_start"] <= chapter <= layer_rule["span_end"]):
                    add("round_event_unassigned", (f"time_events[{event_index.get(event_id, 0)}].chapter",),
                        f"事件 {event_id}（第 {chapter} 章）超出所在 loop {loop.get('id')} 的 "
                        f"span [{layer_rule['span_start']}, {layer_rule['span_end']}]")
    for event_id, frame in frame_by_event.items():
        if not has_loop_structure:
            continue
        rid = frame.get("round")
        if rid not in round_by_id:
            add("round_event_unassigned", ("closure.frames",),
                f"事件 {event_id} 的 frame.round={rid!r} 不是已声明的 RoundSpec")

    # ── 3. 真嵌套（child 在 parent 某个 RoundSpec 内，且章号真实落入）────
    event_loop: dict[str, str] = {}
    for loop in loops:
        loop_id = loop.get("id")
        if not isinstance(loop_id, str):
            continue
        own_round_ids = {rid for rid, item in round_by_id.items()
                         if item.get("loop") == loop_id}
        for event_id, frame in frame_by_event.items():
            if frame.get("round") in own_round_ids:
                event_loop[event_id] = loop_id

    if has_loop_structure:
        actual_children: dict[str, set[str]] = {}
        for loop in loops:
            loop_id = loop.get("id")
            depth = loop.get("depth")
            if not isinstance(loop_id, str) or not _int(depth) or depth <= 0:
                continue
            parent_loop = next((item for item in loops
                                if _int(item.get("depth")) and item.get("depth") == depth - 1), None)
            if parent_loop is not None and isinstance(parent_loop.get("id"), str):
                actual_children.setdefault(parent_loop["id"], set()).add(loop_id)
        for loop in loops:
            loop_id = loop.get("id")
            if not isinstance(loop_id, str) or loop_id not in loop_by_id:
                continue
            declared_children = _strs(loop.get("children"))
            expected_children = actual_children.get(loop_id, set())
            if declared_children and (set(declared_children) != expected_children
                                      or len(declared_children) != len(expected_children)):
                add("child_outside_parent_round",
                    (f"closure.loops[{loop_index_by_id[loop_id]}].children",),
                    f"loop {loop_id} 的 children={sorted(set(declared_children))} 与 "
                    f"depth/parent_round 推出的直接子循环 {sorted(expected_children)} 不一致")
        for loop in loops:
            loop_id = loop.get("id")
            if not isinstance(loop_id, str) or loop_id not in loop_by_id:
                continue
            lindex = loop_index_by_id[loop_id]
            depth = loop.get("depth")
            own_rounds = rounds_by_loop.get(loop_id, [])
            if depth == 0:
                if loop.get("parent_round"):
                    add("child_outside_parent_round",
                        (f"closure.loops[{lindex}].parent_round",),
                        f"depth 0 的 loop {loop_id} 的 parent_round 必须为空")
                for round_item in own_rounds:
                    if round_item.get("parent_round"):
                        add("child_outside_parent_round",
                            (f"closure.rounds[{round_index.get(str(round_item.get('id')), 0)}].parent_round",),
                            f"depth 0 的 round {round_item.get('id')} 的 parent_round 必须为空")
                continue
            if not _int(depth) or depth <= 0:
                continue
            parent_loop = next((item for item in loops
                                if _int(item.get("depth")) and item.get("depth") == depth - 1), None)
            if parent_loop is None:
                add("child_outside_parent_round", (f"closure.loops[{lindex}].depth",),
                    f"loop {loop_id} 的 depth={depth} 缺少 depth={depth - 1} 的父层")
                continue
            parent_id = parent_loop.get("id")
            parent_round_ids = {str(item.get("id")) for item in rounds_by_loop.get(str(parent_id), [])}
            parent_round = loop.get("parent_round")
            if not parent_round or parent_round not in parent_round_ids:
                add("child_outside_parent_round",
                    (f"closure.loops[{lindex}].parent_round",),
                    f"loop {loop_id} 的 parent_round={parent_round!r} 不是父层 "
                    f"{parent_id} 的真实 RoundSpec")
                continue
            parent_round_item = round_by_id.get(parent_round, {})
            bounds = _round_bounds(parent_round_item, by_id)
            child_chapters = [by_id[event_id].get("chapter") for event_id in event_loop
                              if event_loop[event_id] == loop_id and event_id in by_id
                              and _int(by_id[event_id].get("chapter"))]
            for round_item in own_rounds:
                if round_item.get("parent_round") != parent_round:
                    add("child_outside_parent_round",
                        (f"closure.rounds[{round_index.get(str(round_item.get('id')), 0)}].parent_round",),
                        f"子循环 {loop_id} 的 round {round_item.get('id')} 的 parent_round="
                        f"{round_item.get('parent_round')!r} 与 loop.parent_round={parent_round!r} 不一致")
            if bounds is None:
                add("child_outside_parent_round", ("closure.rounds",),
                    f"父轮 {parent_round} 缺少有效 start/end 事件，无法证明子循环 {loop_id} 嵌套其中")
            else:
                low, high = bounds
                for chapter in child_chapters:
                    if not low <= chapter <= high:
                        add("child_outside_parent_round",
                            (f"closure.loops[{lindex}]",),
                            f"子循环 {loop_id} 的事件章号 {chapter} 不在父轮 "
                            f"{parent_round} 的范围 [{low}, {high}] 内")
                        break
            parent_layer = layers_by_depth.get(depth - 1)
            child_layer = layers_by_depth.get(depth)
            if parent_layer and child_layer:
                ps, pe = parent_layer.get("span_start"), parent_layer.get("span_end")
                cs, ce = child_layer.get("span_start"), child_layer.get("span_end")
                if all(_int(v) for v in (ps, pe, cs, ce)) and (cs < ps or ce > pe):
                    add("child_outside_parent_round",
                        (f"loop_layers[{depth}].span_start",),
                        f"子层 span [{cs}, {ce}] 不在父层 span [{ps}, {pe}] 内（伪嵌套）")

    # ── 4. 因果图：悬空 / 互补 / 回边授权 / 无未授权环 ────────────────────
    edges: set[tuple[str, str]] = set()
    for index, event in enumerate(events):
        node = str(event.get("id"))
        if node not in event_ids:
            continue
        for ref in _strs(event.get("effect")):
            if ref not in event_ids:
                add("dangling_ref", (f"time_events[{index}].effect",),
                    f"节点 {node} 的 effect 引用了不存在的 id：{ref}")
            else:
                edges.add((node, ref))
        for ref in _strs(event.get("cause")):
            if ref not in event_ids:
                add("dangling_ref", (f"time_events[{index}].cause",),
                    f"节点 {node} 的 cause 引用了不存在的 id：{ref}")
            else:
                edges.add((ref, node))
    for left, right in sorted(edges):
        left_event, right_event = by_id.get(left), by_id.get(right)
        if left_event is None or right_event is None:
            continue
        if left not in _strs(right_event.get("cause")):
            add("edge_not_reciprocal", (f"time_events[{event_index.get(left, 0)}].effect",
                                        f"time_events[{event_index.get(right, 0)}].cause"),
                f"因果边 {left}→{right} 未在 {right}.cause 中互为逆声明")
        if right not in _strs(left_event.get("effect")):
            add("edge_not_reciprocal", (f"time_events[{event_index.get(right, 0)}].cause",
                                        f"time_events[{event_index.get(left, 0)}].effect"),
                f"因果边 {left}→{right} 未在 {left}.effect 中互为逆声明")

    def order_key(event_id: str) -> tuple[int, int]:
        event = by_id.get(event_id, {})
        chapter = event.get("chapter") if _int(event.get("chapter")) else 0
        return chapter, event_index.get(event_id, 0)

    def is_back(left: str, right: str) -> bool:
        if left == right:
            return True
        return order_key(right) < order_key(left)

    adjacency: dict[str, list[str]] = {event_id: [] for event_id in event_ids}
    for left, right in sorted(edges):
        if left in adjacency and right in adjacency:
            adjacency[left].append(right)

    rule_by_id: dict[str, dict] = {}
    for rule in _dicts(theory.get("rewind_rules")):
        rid = rule.get("id")
        if isinstance(rid, str) and rid:
            if rid in rule_by_id:
                add("rewind_precondition_unmet", ("closure.theory.rewind_rules",),
                    f"rewind rule id 重复：{rid}")
            rule_by_id[rid] = rule
    for rid in sorted(set(th_rewinds) | tm_rewinds):
        if rid not in rule_by_id:
            add("rewind_precondition_unmet", ("closure.theory.rewind_rules",),
                f"回溯方式 {rid} 缺少 rewind_rules 声明（precondition_facts/cost_facts 不可为空）")

    valid_auth_back: set[tuple[str, str]] = set()
    witness: dict[str, bool] = {lid: False for lid in loop_by_id}
    has_close_exit: dict[str, bool] = {lid: False for lid in loop_by_id}
    boundary_events: list[tuple[str, str]] = []       # (path, event_id) for ending reach
    rewind_usages: list[tuple[str, str, str]] = []    # (rewind_id, from_event, path)
    close_exit_transitions: list[tuple[str, str]] = []  # (loop_id, from_event)

    for loop in loops:
        loop_id = loop.get("id")
        if not isinstance(loop_id, str) or loop_id not in loop_by_id:
            continue
        lindex = loop_index_by_id[loop_id]
        transitions = _dicts(loop.get("transitions"))
        for tindex, transition in enumerate(transitions):
            path = f"closure.loops[{lindex}].transitions[{tindex}]"
            kind = transition.get("kind")
            source = transition.get("from_event")
            target = transition.get("to_event") or ""
            if kind not in ("rewind", "close", "exit"):
                add("back_edge_unbound", (path,),
                    f"loop {loop_id} 的 transition.kind={kind!r} 非法（只能是 rewind/close/exit）")
                continue
            if not isinstance(source, str) or source not in event_ids:
                add("back_edge_unbound", (f"{path}.from_event",),
                    f"loop {loop_id} 的 transition.from_event={source!r} 不存在")
                if kind == "rewind":
                    add("rewind_unbound", (f"{path}.from_event",),
                        f"rewind transition 的 from_event={source!r} 不存在")
                continue
            if event_loop.get(source) != loop_id:
                add("back_edge_unbound", (f"{path}.from_event",),
                    f"loop {loop_id} 的 transition.from_event={source} 不属于该 loop")
            if kind in ("close", "exit"):
                has_close_exit[loop_id] = True
                close_exit_transitions.append((loop_id, source))
                boundary_events.append((f"{path}.from_event", source))
            if kind == "rewind":
                rewind_id = transition.get("rewind_id")
                if not isinstance(rewind_id, str):
                    rewind_id = ""
                authorized_id = bool(rewind_id) and rewind_id in tm_rewinds and rewind_id in th_rewinds
                if not authorized_id:
                    add("rewind_unbound", (f"{path}.rewind_id",),
                        f"rewind transition 的 rewind_id={rewind_id!r} 必须同时存在于 "
                        f"time_model.rewinds 与 closure.theory.rewinds")
                rewind_usages.append((rewind_id, source, path))
                if not target or target not in event_ids:
                    add("back_edge_unbound", (f"{path}.to_event",),
                        f"rewind transition 的 to_event={target!r} 不存在")
                    add("rewind_unbound", (f"{path}.to_event",),
                        f"rewind transition 的 to_event={target!r} 不存在")
                    continue
                if target == source or (source, target) not in edges:
                    add("back_edge_unbound", (f"{path}.to_event", f"{path}.from_event"),
                        f"rewind {source}→{target} 不是时间事件中真实存在的 cause/effect 边")
                    add("rewind_unbound", (f"{path}.to_event", f"{path}.from_event"),
                        f"rewind {source}→{target} 未绑定到真实 cause/effect 回边")
                    continue
                if event_loop.get(target) != loop_id:
                    add("back_edge_unbound", (f"{path}.to_event",),
                        f"rewind 目标 {target} 不属于 loop {loop_id}")
                    add("rewind_unbound", (f"{path}.to_event",),
                        f"rewind 目标 {target} 不属于 loop {loop_id}")
                    continue
                if not is_back(source, target):
                    add("back_edge_unbound", (f"{path}.to_event",),
                        f"rewind {source}→{target} 不是回边（目标在源之后）")
                    add("rewind_unbound", (f"{path}.to_event",),
                        f"rewind {source}→{target} 不是回边（目标在源之后）")
                    continue
                if authorized_id:
                    valid_auth_back.add((source, target))
                    witness[loop_id] = True
            elif kind == "close":
                if target:
                    close_rewind_id = transition.get("rewind_id")
                    if not isinstance(close_rewind_id, str):
                        close_rewind_id = ""
                    if (not close_rewind_id or close_rewind_id not in tm_rewinds
                            or close_rewind_id not in th_rewinds):
                        add("rewind_unbound", (f"{path}.rewind_id",),
                            f"close transition 以 to_event 授权回边时，rewind_id={close_rewind_id!r} "
                            f"必须同时存在于 time_model.rewinds 与 closure.theory.rewinds")
                        add("back_edge_unbound", (f"{path}.rewind_id",),
                            f"close transition 缺少合法 rewind_id，不能授权回边 {source}→{target}")
                        continue
                    if (not isinstance(target, str) or target not in event_ids
                            or target == source or (source, target) not in edges):
                        add("back_edge_unbound", (f"{path}.to_event",),
                            f"close transition {source}→{target!r} 不是真实因果边")
                        continue
                    if event_loop.get(target) != loop_id:
                        add("back_edge_unbound", (f"{path}.to_event",),
                            f"close 目标 {target} 不属于 loop {loop_id}")
                        continue
                    if is_back(source, target):
                        valid_auth_back.add((source, target))
                        witness[loop_id] = True
                        rewind_usages.append((close_rewind_id, source, path))
                    else:
                        add("back_edge_unbound", (f"{path}.to_event",),
                            f"close {source}→{target} 不是回边（应为回边或留空作终点收束）")

    # reward/precondition: rewind rules 结构 + 穿越前事实是否已满足
    for rid, rule in rule_by_id.items():
        pre = _strs(rule.get("precondition_facts"))
        cost = _strs(rule.get("cost_facts"))
        if not pre:
            add("rewind_precondition_unmet", ("closure.theory.rewind_rules", f"rewind:{rid}"),
                f"回溯方式 {rid} 的 precondition_facts 不能为空")
        if not cost:
            add("rewind_precondition_unmet", ("closure.theory.rewind_rules", f"rewind:{rid}"),
                f"回溯方式 {rid} 的 cost_facts 不能为空")
        for fid in pre:
            if fid not in facts_by_id:
                add("rewind_precondition_unmet", ("closure.theory.rewind_rules", f"rewind:{rid}"),
                    f"回溯方式 {rid} 的 precondition_fact {fid!r} 未在 closure.facts 中声明")
        for fid in cost:
            if fid not in facts_by_id:
                add("rewind_precondition_unmet", ("closure.theory.rewind_rules", f"rewind:{rid}"),
                    f"回溯方式 {rid} 的 cost_fact {fid!r} 未在 closure.facts 中声明")
    for rewind_id, source, path in rewind_usages:
        rule = rule_by_id.get(rewind_id)
        if rule is None:
            continue
        source_event = by_id.get(source, {})
        from_chapter = source_event.get("chapter") if _int(source_event.get("chapter")) else None
        for fid in _strs(rule.get("precondition_facts")):
            fact = facts_by_id.get(fid)
            if fact is None:
                continue
            if fact.get("initial") is True:
                continue
            granted = any(
                str(grant.get("fact") or "") == fid
                and _int(grant.get("chapter"))
                and from_chapter is not None
                and grant["chapter"] <= from_chapter
                for grant in grants
            )
            if not granted:
                add("rewind_precondition_unmet", (path, f"rewind:{rewind_id}"),
                    f"回溯方式 {rewind_id} 在 {source}（第 {from_chapter} 章）穿越前，"
                    f"前置事实 {fid} 既非 initial 也未由 grants 满足")

    # carry / reset 冲突（layer 为唯一真相源）
    for depth, layer in sorted(layers_by_depth.items()):
        carry = layer.get("carry")
        reset = _strs(layer.get("reset"))
        if carry and carry != "none" and carry in reset:
            add("carry_reset_mismatch", (f"loop_layers[{depth}].carry",),
                f"第 {depth} 层 carry={carry} 同时出现在本层 reset 中")
        if _int(depth) and depth > 0:
            parent_layer = layers_by_depth.get(depth - 1)
            parent_carry = parent_layer.get("carry") if parent_layer else None
            if parent_carry and parent_carry != "none" and parent_carry in reset:
                add("carry_reset_mismatch", (f"loop_layers[{depth}].reset",),
                    f"子层 {depth} 的 reset 包含父层 carry={parent_carry}（禁止内层抹掉外层保留）")
    if time_model is not None and expected_kind == "fixed_loop":
        for depth, layer in sorted(layers_by_depth.items()):
            if layer.get("exit") == "escape":
                add("theory_violation", (f"loop_layers[{depth}].exit",),
                    "fixed_loop 不允许 escape 出口")

    # 自环 / 未授权普通环 / 未授权回边
    for left, right in sorted(edges):
        if is_back(left, right) and (left, right) not in valid_auth_back:
            label = "自环" if left == right else "回边"
            add("back_edge_unbound", (f"time_events[{event_index.get(left, 0)}]",),
                f"因果{label} {left}→{right} 未由 closure.loops[].transitions 中合法 "
                f"rewind/close 授权")
    residual_edges = {(left, right) for (left, right) in edges
                      if (left, right) not in valid_auth_back}
    residual_nodes = _kahn_residual(sorted(event_ids), residual_edges)
    if residual_nodes:
        add("unauthorized_cycle", ("time_events", "closure.loops"),
            f"去除已授权回边后，普通因果边仍存在有向环（Kahn 剩余节点：{residual_nodes[:12]}）")

    # 每层至少一个真实回边/闭合 witness；每条 loop 必须有 close/exit transition
    for loop in loops:
        loop_id = loop.get("id")
        if not isinstance(loop_id, str) or loop_id not in loop_by_id:
            continue
        lindex = loop_index_by_id[loop_id]
        if not has_close_exit.get(loop_id):
            add("loop_unclosed", (f"closure.loops[{lindex}].transitions",),
                f"loop {loop_id} 缺少 close/exit transition")
        terminal_ok = False
        for lid, source in close_exit_transitions:
            if lid != loop_id:
                continue
            source_round = (frame_by_event.get(source) or {}).get("round")
            if source_round in round_by_id and round_by_id[source_round].get("loop") == loop_id:
                terminal_ok = True
        if not witness.get(loop_id) and not terminal_ok:
            add("loop_unclosed", (f"closure.loops[{lindex}].transitions",),
                f"loop {loop_id} 没有真实回边（合法 rewind/close）或闭合 witness")
        if not witness.get(loop_id) and terminal_ok:
            # 仅 terminal close/exit 还需 from_event 能走到 final（在 ending 阶段验证）
            pass

    # ── 5. 公平线索 / 知识授予 ────────────────────────────────────────────
    def grant_witness_ok(grant: dict) -> bool:
        event = by_id.get(str(grant.get("event") or ""))
        return (event is not None and _int(grant.get("chapter"))
                and event.get("chapter") == grant.get("chapter"))

    for index, grant in enumerate(grants):
        holder = grant.get("holder")
        fact_id = grant.get("fact")
        event_id = grant.get("event")
        chapter = grant.get("chapter")
        if (not isinstance(holder, str) or not holder or fact_id not in facts_by_id
                or not isinstance(event_id, str) or event_id not in event_ids
                or not _int(chapter) or chapter < 1 or not grant_witness_ok(grant)):
            add("knowledge_without_witness", (f"closure.grants[{index}]",),
                f"grant {grant.get('id')!r} 缺少有效的 holder/fact/event/chapter 见证"
                f"（event 必须存在且 chapter 与事件章号一致）")

    # trick 绑定与 plan.trick_points 对齐
    if set(bindings_by_id) != set(tricks_by_id) or len(trick_bindings) != len(tricks_by_id):
        add("closure_alignment_violation", ("closure.tricks",),
            f"closure.tricks 必须与 plan.trick_points 一一对应："
            f"closure={sorted(bindings_by_id)} plan={sorted(tricks_by_id)}")

    truth_reveal: dict[str, tuple[int | None, str]] = {}
    trick_reveal_events: list[tuple[str, str]] = []
    for binding in trick_bindings:
        tid = str(binding.get("id") or "")
        trick = tricks_by_id.get(tid)
        if trick is None:
            continue
        bidx = next((i for i, item in enumerate(trick_bindings) if item is binding), 0)
        plant, reveal = trick.get("plant"), trick.get("reveal")
        truth_fact = binding.get("truth_fact")
        belief_fact = binding.get("belief_fact")
        premise = _strs(binding.get("premise_facts"))
        truth = facts_by_id.get(str(truth_fact)) if isinstance(truth_fact, str) else None
        belief = facts_by_id.get(str(belief_fact)) if isinstance(belief_fact, str) else None
        if truth is None or truth.get("kind") != "truth":
            add("trick_fact_conflict", (f"closure.tricks[{bidx}].truth_fact",),
                f"诡计 {tid} 的 truth_fact={truth_fact!r} 必须是 kind=truth 的已声明事实")
        if belief is None or belief.get("kind") != "belief":
            add("trick_fact_conflict", (f"closure.tricks[{bidx}].belief_fact",),
                f"诡计 {tid} 的 belief_fact={belief_fact!r} 必须是 kind=belief 的已声明事实")
        if truth_fact == belief_fact:
            add("trick_fact_conflict", (f"closure.tricks[{bidx}]",),
                f"诡计 {tid} 的 truth_fact 不能等于 belief_fact")
        if isinstance(truth_fact, str):
            truth_reveal[truth_fact] = (reveal if _int(reveal) else None, tid)
        if not premise:
            add("clue_premise_missing", (f"closure.tricks[{bidx}].premise_facts",),
                f"诡计 {tid} 必须声明 premise_facts")
        for fid in premise:
            fact = facts_by_id.get(fid)
            if fact is None or fact.get("kind") != "premise":
                add("clue_premise_missing", (f"closure.tricks[{bidx}].premise_facts",),
                    f"诡计 {tid} 的 premise_fact {fid!r} 未声明或不是 kind=premise")

        own_clues = [(index, clue) for index, clue in enumerate(clues)
                     if clue.get("trick") == tid]
        clue_ids = {clue.get("id") for _, clue in own_clues if isinstance(clue.get("id"), str)}
        clue_contents = {(clue.get("chapter"), str(clue.get("quote") or "").strip())
                         for _, clue in own_clues if str(clue.get("quote") or "").strip()}
        if len(clue_ids) < 2 or len(clue_contents) < 2:
            add("clue_count_insufficient", (f"closure.tricks[{bidx}]",),
                f"诡计 {tid} 至少需要 2 条去重的 ClueUse（不同 id 且不同 quote/章），"
                f"当前 id={len(clue_ids)} 去重内容={len(clue_contents)}")
        for cindex, clue in own_clues:
            cpath = f"closure.clues[{cindex}]"
            chapter = clue.get("chapter")
            quote = str(clue.get("quote") or "").strip()
            fact_id = clue.get("fact")
            if not _int(chapter) or not _int(reveal) or chapter < plant or chapter >= reveal:
                add("clue_after_reveal", (f"{cpath}.chapter",),
                    f"线索 {clue.get('id')!r} 章号 {chapter!r} 必须满足 "
                    f"plant({plant}) ≤ chapter < reveal({reveal})")
            text = timeline_text.get(chapter) if _int(chapter) else None
            if text is None:
                add("clue_not_observed", (f"{cpath}.chapter",),
                    f"线索 {clue.get('id')!r} 所在第 {chapter} 章在 timeline 中不存在"
                    f"（v2 要求 timeline 有对应章且 event 文本包含 quote）")
            elif not quote or quote not in text:
                add("clue_not_observed", (f"{cpath}.quote",),
                    f"线索 {clue.get('id')!r} 的 quote 未出现在第 {chapter} 章 timeline.event 文本中")
            if (not isinstance(fact_id, str) or fact_id not in premise
                    or fact_id not in facts_by_id
                    or facts_by_id[fact_id].get("kind") != "premise"):
                add("clue_premise_missing", (f"{cpath}.fact",),
                    f"线索 {clue.get('id')!r} 的 fact={fact_id!r} 必须属于诡计 {tid} 的 "
                    f"premise_facts 且为已声明 premise 事实")
            # reader 获得该线索事实的知识授予见证
            reader_grants = [
                grant for grant in grants
                if grant.get("holder") == "reader" and grant.get("fact") == fact_id
                and _int(grant.get("chapter")) and _int(reveal)
                and grant["chapter"] < reveal and grant_witness_ok(grant)
            ]
            if not reader_grants:
                add("knowledge_without_witness", (f"{cpath}.fact", f"closure.grants"),
                    f"线索 {clue.get('id')!r} 缺少 reader 对该 premise fact {fact_id!r} 的"
                    f"有效 knowledge grant（holder=reader、event/chapter 见证、且早于揭示章 {reveal}）")

        reveal_event = binding.get("reveal_event")
        event = by_id.get(str(reveal_event)) if isinstance(reveal_event, str) else None
        if (event is None or not _int(reveal)
                or event.get("chapter") != reveal):
            add("payoff_unbound", (f"closure.tricks[{bidx}].reveal_event",),
                f"诡计 {tid} 的 reveal_event={reveal_event!r} 不存在或其章号 "
                f"{event.get('chapter') if event else None!r} 不等于 reveal={reveal!r}")
        else:
            trick_reveal_events.append((f"closure.tricks[{bidx}].reveal_event", str(reveal_event)))

    # 提前知道 truth：任何 reader 在 reveal 前获得 truth_fact → 违规
    for index, grant in enumerate(grants):
        if grant.get("holder") != "reader":
            continue
        fact_id = grant.get("fact")
        if fact_id not in truth_reveal:
            continue
        reveal, tid = truth_reveal[fact_id]
        chapter = grant.get("chapter")
        if _int(chapter) and _int(reveal) and chapter < reveal:
            add("early_truth_knowledge", (f"closure.grants[{index}]",),
                f"reader 在第 {chapter} 章获得诡计 {tid} 的 truth_fact {fact_id!r}，"
                f"早于揭示章 {reveal}（plant 已明确揭示前不应知道 truth）")

    # ── 6. 收束：thread payoffs / motif / ending / cutoff / S9a ──────────
    payoffs_by_thread: dict[int, dict] = {}
    for index, payoff in enumerate(payoffs):
        thread_no = payoff.get("thread")
        if not _int(thread_no) or thread_no < 1 or thread_no > len(threads):
            add("payoff_unbound", (f"closure.payoffs[{index}].thread",),
                f"PayoffBinding 指向不存在的 thread：{thread_no!r}")
            continue
        if thread_no in payoffs_by_thread:
            add("payoff_unbound", (f"closure.payoffs[{index}].thread",),
                f"thread {thread_no} 有多个 PayoffBinding")
            continue
        payoffs_by_thread[thread_no] = payoff

    thread_close: dict[int, str] = {}
    payoff_closes: list[tuple[str, str, int]] = []
    for thread_no, thread in enumerate(threads, start=1):
        payment = payoffs_by_thread.get(thread_no)
        if payment is None:
            add("payoff_unbound", (f"threads[{thread_no - 1}]", "closure.payoffs"),
                f"第 {thread_no} 条 thread 缺少 PayoffBinding")
            continue
        close_id = payment.get("close_event")
        close_event = by_id.get(str(close_id)) if isinstance(close_id, str) else None
        resolve = thread.get("resolve")
        if close_event is None:
            add("payoff_unbound", (f"closure.payoffs", f"threads[{thread_no - 1}].resolve"),
                f"thread {thread_no} 的 close_event={close_id!r} 不存在")
            continue
        thread_close[thread_no] = str(close_id)
        payoff_closes.append((f"threads[{thread_no - 1}].resolve", str(close_id), thread_no))
        if not _int(resolve) or close_event.get("chapter") != resolve:
            add("payoff_unbound", (f"closure.payoffs", f"threads[{thread_no - 1}].resolve"),
                f"thread {thread_no} 的 close_event {close_id} 章号 "
                f"{close_event.get('chapter')!r} 必须等于 thread.resolve={resolve!r}")
        # 可达性：优先 start_events；否则 plant 章事件；再无则直接 close 也可
        starts = _strs(payment.get("start_events"))
        sources: list[str] = []
        if starts:
            for start in starts:
                if start not in event_ids:
                    add("payoff_unbound", ("closure.payoffs",),
                        f"thread {thread_no} 的 start_event={start!r} 不存在")
                else:
                    sources.append(start)
        else:
            plant = thread.get("plant")
            if _int(plant):
                sources = [event_id for event_id, event in by_id.items()
                           if event.get("chapter") == plant]
            if not sources:
                sources = [str(close_id)]  # 直接 close witness 也接受
        if not sources or not any(_reachable(adjacency, [source], str(close_id))
                                  for source in sources):
            add("payoff_not_reachable", (f"threads[{thread_no - 1}]", "closure.payoffs"),
                f"thread {thread_no} 的 close_event {close_id} 无法从 plant/clue 事件 "
                f"{sources or ['(无)']} 沿 cause/effect 链到达")

    for index, motif in enumerate(motifs):
        thread_no = motif.get("thread")
        if not _int(thread_no) or thread_no < 1 or thread_no > len(threads):
            add("closure_alignment_violation", (f"closure.motifs[{index}].thread",),
                f"motif 指向不存在的 thread：{thread_no!r}")
            continue
        for key in ("plant_event", "payoff_event"):
            value = motif.get(key)
            if value and value not in event_ids:
                add("closure_alignment_violation", (f"closure.motifs[{index}].{key}",),
                    f"motif 的 {key}={value!r} 不存在")
        expected_close = thread_close.get(thread_no)
        if (motif.get("payoff_event") and expected_close
                and motif.get("payoff_event") != expected_close):
            add("closure_alignment_violation", (f"closure.motifs[{index}].payoff_event",),
                f"motif 的 payoff_event={motif.get('payoff_event')!r} 与 thread "
                f"{thread_no} 的 close_event {expected_close} 不一致")

    final_id = ending.get("final_event")
    final_event = by_id.get(str(final_id)) if isinstance(final_id, str) else None
    cutoff = ending.get("cutoff_chapter")
    can_reach_final = _reach_to_final(adjacency, str(final_id)) if final_event else set()
    if not isinstance(final_id, str) or final_event is None:
        add("ending_not_closing", ("closure.ending.final_event",),
            f"EndingSpec.final_event={final_id!r} 不存在")
    elif not _int(final_event.get("chapter")) or final_event.get("chapter") != last:
        add("ending_not_closing", ("closure.ending.final_event",),
            f"final_event {final_event.get('id')} 章号 {final_event.get('chapter')!r} "
            f"必须等于全书末章 {last}")
    if not _int(cutoff) or cutoff != last:
        add("ending_not_closing", ("closure.ending.cutoff_chapter",),
            f"EndingSpec.cutoff_chapter={cutoff!r} 必须等于全书末章 {last}")

    # 所有 thread close / trick reveal / loop close-exit 事件都必须能到达 final
    for path, close_id, thread_no in payoff_closes:
        if final_event is not None and close_id not in can_reach_final:
            add("ending_not_closing", (path,),
                f"thread {thread_no} 的 close_event {close_id} 无法沿 cause 链到达 "
                f"final_event {final_id}")
    for path, event_id in trick_reveal_events:
        if final_event is not None and event_id not in can_reach_final:
            add("ending_not_closing", (path,),
                f"诡计 reveal_event {event_id} 无法沿 cause 链到达 final_event {final_id}")
    for loop_id, source in close_exit_transitions:
        if final_event is not None and source not in can_reach_final:
            add("ending_not_closing", (f"closure.loops[{loop_index_by_id.get(loop_id, 0)}].transitions",),
                f"loop {loop_id} 的 close/exit 事件 {source} 无法沿 cause 链到达 "
                f"final_event {final_id}")

    # cutoff 后不得还有新义务
    if _int(cutoff):
        if any(_int(t.get("resolve")) and t["resolve"] > cutoff for t in threads):
            add("ending_not_closing", ("threads", "closure.ending.cutoff_chapter"),
                f"存在 cutoff_chapter={cutoff} 之后才回收的 thread（cutoff 后不得有新义务）")
        if any(_int(k.get("reveal")) and k["reveal"] > cutoff for k in trick_points):
            add("ending_not_closing", ("trick_points", "closure.ending.cutoff_chapter"),
                f"存在 cutoff_chapter={cutoff} 之后才揭示的 trick（cutoff 后不得有新义务）")
        for depth, layer in sorted(layers_by_depth.items()):
            if _int(layer.get("span_end")) and layer["span_end"] > cutoff:
                add("ending_not_closing", (f"loop_layers[{depth}].span_end",),
                    f"loop_layers[{depth}].span_end={layer['span_end']} 晚于 cutoff={cutoff}")
        for path, close_id, _thread_no in payoff_closes:
            event = by_id.get(close_id, {})
            if _int(event.get("chapter")) and event["chapter"] > cutoff:
                add("ending_not_closing", (path,),
                    f"{close_id} 的章号 {event['chapter']} 晚于 cutoff={cutoff}")

    # S9a：至少一条 thread 埋在首卷、收在末卷
    head_tail = any(
        _int(t.get("plant")) and _int(t.get("resolve"))
        and first_end is not None and t["plant"] <= first_end and t["resolve"] > prev_end
        for t in threads
    )
    if not head_tail:
        add("no_head_tail_echo", ("threads", "closure.ending"),
            "没有任何 thread 同时满足「埋在首卷」且「收在末卷」——首尾没有呼应")

    # ── 7. 预算（与 validate_limits 共用 closure_budget_violations）──────
    for code, path, limit, actual, message in closure_budget_violations(closure):
        add("closure_budget_exceeded", (path,),
            f"[{code}] {message}（limit={limit}, actual={actual}）")

    # ── 汇总 checks / stats ────────────────────────────────────────────────
    checks = {key: {"ok": True, "n": 0} for key in CHECK_KEYS}
    for violation in violations:
        group = _GROUP_BY_CODE.get(violation.code, "alignment")
        checks[group]["ok"] = False
        checks[group]["n"] += 1
    cycles = _cyclic_scc_count(sorted(event_ids), edges)
    checks["causal_graph"].update({
        "cycles": cycles,
        "authorized_back_edges": len(valid_auth_back),
        "residual_cycle": bool(residual_nodes),
    })
    stats = {
        "closure_present": True,
        "profile": profile,
        "events": len(events),
        "frames": len(frames),
        "loops": len(loops),
        "rounds": len(rounds),
        "facts": len(facts),
        "grants": len(grants),
        "clues": len(clues),
        "tricks": len(trick_bindings),
        "motifs": len(motifs),
        "payoffs": len(payoffs),
        "edges": len(edges),
        "authorized_back_edges": len(valid_auth_back),
        "cycles": cycles,
        "timeline_chapters": len(timeline_text),
    }
    status = "block" if violations else "pass"
    return ClosureGateResult(
        status=status,
        violations=tuple(violations),
        checks=checks,
        stats=stats,
        plan_hash=plan_hash,
        semantic="not_run",
    )
