# -*- coding: utf-8 -*-
"""时间题材大纲的 14 条可判定条件（C1–C14）。纯函数、零 DB、零 LLM。

## 为什么单独一个模块

`gate.py` 吃的是**章纲**（`project.outline`）。时间题材的结构洞（悬空引用、
层级断层、没有闭环、诡计点不公平…）在章纲里看不出来，它是 `Plan` 上的
`time_model` / `loop_layers` / `time_events` / `trick_points` 之间的关系。

## 边界（写死，不要「顺手」改）

- `plan` 没有 `time_model`（core3 时期的大纲）→ `status="skipped"`，**不是 fail**；
- 任何一条违反 → `status="block"`（都是逻辑洞，不是风格问题）；
- 只读 `plan` dict，**不读 DB、不调模型**（本模块不 import 任何持久层或模型客户端）；
- `time_events` 为空但 `time_model` 存在 → 空心结构，仍 `block`。
"""
from __future__ import annotations

from dataclasses import dataclass

#: 稳定违反码（不拼自然语言，前端可直接映射跳转）。
CODES = (
    "dangling_ref", "layer_gap", "no_loop", "orphan_loop",
    "fixed_loop_without_tension", "model_conflict", "carry_reset_conflict",
    "reach_violation", "pass_identical", "unfair_trick", "no_deception",
    "contradiction", "unresolved_thread", "no_final_anchor", "loop_not_closed",
)

_NEGATIONS = ("不是", "并非", "没有")


@dataclass(frozen=True)
class TimeViolation:
    code: str
    paths: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class TimeGateResult:
    status: str          # "pass" | "block" | "skipped"
    violations: tuple[TimeViolation, ...] = ()
    checks: dict | None = None

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "violations": [
                {"code": item.code, "paths": list(item.paths), "message": item.message}
                for item in self.violations
            ],
            "checks": self.checks or {},
        }


def _events(plan: dict) -> list[dict]:
    raw = plan.get("time_events")
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _layers(plan: dict) -> list[dict]:
    raw = plan.get("loop_layers")
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _tricks(plan: dict) -> list[dict]:
    raw = plan.get("trick_points")
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _last_chapter(plan: dict) -> int:
    volumes = plan.get("volumes")
    if isinstance(volumes, list) and volumes:
        last = volumes[-1]
        if isinstance(last, dict) and isinstance(last.get("end"), int):
            return last["end"]
    timeline = plan.get("timeline")
    if isinstance(timeline, list) and timeline:
        chapters = [item.get("chapter") for item in timeline
                    if isinstance(item, dict) and isinstance(item.get("chapter"), int)]
        if chapters:
            return max(chapters)
    return 0


def _find_cycles(events: list[dict]) -> list[list[str]]:
    """在 `cause → id` 的有向图上找**所有**简单环（三色 DFS）。"""
    graph: dict[str, list[str]] = {str(e.get("id")): [] for e in events}
    for event in events:
        node = str(event.get("id"))
        for pred in (event.get("cause") or []):
            if str(pred) in graph and node in graph:
                graph[str(pred)].append(node)
    color: dict[str, int] = {name: 0 for name in graph}
    stack: list[str] = []
    cycles: list[list[str]] = []
    seen_keys: set[tuple[str, ...]] = set()

    def walk(node: str) -> None:
        color[node] = 1
        stack.append(node)
        for nxt in graph.get(node, ()):
            if color.get(nxt, 0) == 0:
                walk(nxt)
            elif color.get(nxt) == 1:
                index = stack.index(nxt)
                cycle = stack[index:]
                key = tuple(sorted(cycle))
                if key not in seen_keys:
                    seen_keys.add(key)
                    cycles.append(list(cycle))
        stack.pop()
        color[node] = 2

    for name in sorted(graph):
        if color[name] == 0:
            walk(name)
    return cycles


def _sequence_events(events: list[dict]) -> list[dict]:
    """`cause` 链上有 `loop_enter` 的 resolve 事件（C5 用）。"""
    by_id = {str(e.get("id")): e for e in events}
    out: list[dict] = []
    for event in events:
        if event.get("kind") != "resolve":
            continue
        seen: set[str] = set()
        frontier = [str(x) for x in (event.get("cause") or [])]
        hit = False
        while frontier:
            node = frontier.pop()
            if node in seen:
                continue
            seen.add(node)
            prev = by_id.get(node)
            if prev is None:
                continue
            if prev.get("kind") == "loop_enter":
                hit = True
                break
            frontier.extend(str(x) for x in (prev.get("cause") or []))
        if hit:
            out.append(event)
    return out


def _common_run(a: str, b: str, length: int = 8) -> bool:
    text_a, text_b = str(a or ""), str(b or "")
    if len(text_a) < length or len(text_b) < length:
        return False
    return any(text_a[i:i + length] in text_b
               for i in range(len(text_a) - length + 1))


def time_gate(plan: dict | None) -> TimeGateResult:
    """跑 C1–C14。`plan` 无 `time_model` → `skipped`（老大纲，不是 fail）。"""
    data = plan if isinstance(plan, dict) else {}
    if not isinstance(data.get("time_model"), dict):
        return TimeGateResult(status="skipped", violations=(), checks={"reason": "无 time_model"})

    violations: list[TimeViolation] = []
    checks: dict[str, dict] = {}

    def add(code: str, paths, message: str) -> None:
        violations.append(TimeViolation(code=code, paths=tuple(paths), message=message))

    events = _events(data)
    layers = _layers(data)
    tricks = _tricks(data)
    model = data.get("time_model") or {}
    by_id = {str(e.get("id")): e for e in events}
    ids = set(by_id)

    # ── C1 引用完整性 ─────────────────────────────────────────────────
    c1 = 0
    for index, event in enumerate(events):
        for key in ("cause", "effect"):
            for ref in (event.get(key) or []):
                if str(ref) not in ids:
                    c1 += 1
                    add("dangling_ref", (f"time_events[{index}].{key}",),
                        f"节点 {event.get('id')} 的 {key} 引用了不存在的 id：{ref}")
    checks["C1_dangling_ref"] = {"ok": c1 == 0, "n": c1}

    # ── C2 层连通 ─────────────────────────────────────────────────────
    used = sorted({e.get("layer") for e in events if isinstance(e.get("layer"), int)})
    top = max(used) if used else -1
    c2 = 0
    if used and used != list(range(top + 1)):
        c2 += 1
        add("layer_gap", ("time_events",), f"事件层号不连续：{used}")
    if top != len(layers) - 1:
        c2 += 1
        add("layer_gap", ("loop_layers",),
            f"事件最高层 {top} 与循环层数 {len(layers)} 不匹配（应为 {len(layers) - 1}）")
    checks["C2_layer_gap"] = {"ok": c2 == 0, "n": c2}

    # ── C3 环的存在与归属 ─────────────────────────────────────────────
    cycles = _find_cycles(events)
    c3 = 0
    if not cycles:
        c3 += 1
        add("no_loop", ("time_events",), "时间节点里没有任何因果环（时间题材必须有闭环）")
    else:
        for cycle in cycles:
            chapters = [by_id[n].get("chapter") for n in cycle
                        if isinstance(by_id.get(n, {}).get("chapter"), int)]
            has_reveal = any(by_id.get(n, {}).get("kind") == "reveal" for n in cycle)
            top_chapter = max(chapters) if chapters else 0
            claimed = False
            for trick in tricks:
                layer = by_id[cycle[0]].get("layer")
                plant, reveal = trick.get("plant"), trick.get("reveal")
                if (trick.get("layer") == layer and isinstance(plant, int)
                        and isinstance(reveal, int)
                        and plant <= top_chapter <= reveal):
                    claimed = True
                    break
            if not has_reveal and not claimed:
                c3 += 1
                add("orphan_loop", ("time_events",),
                    f"环节点 {sorted(cycle)} 既无 reveal 事件，也未被任何诡计点认领")
    checks["C3_loop"] = {"ok": c3 == 0, "n": c3, "cycles": len(cycles)}

    # ── C4 fixed_loop 下的无效企图 ────────────────────────────────────
    c4 = 0
    if model.get("kind") == "fixed_loop":
        for anchor in events:
            if not (anchor.get("anchored") and anchor.get("kind") == "anchor"):
                continue
            tension = False
            for event in events:
                if event is anchor or event.get("kind") == "anchor" or event.get("anchored"):
                    continue
                if (event.get("chapter", 0) <= anchor.get("chapter", 0)
                        and anchor.get("id") in (event.get("effect") or [])
                        and event.get("failed_attempt") is True):
                    tension = True
                    break
            if not tension:
                c4 += 1
                add("fixed_loop_without_tension",
                    (f"time_events[{events.index(anchor)}]",),
                    f"fixed_loop 下锚点 {anchor.get('id')} 没有任何注定失败的企图指向它")
    checks["C4_fixed_loop_tension"] = {"ok": c4 == 0, "n": c4}

    # ── C5 模型唯一 / 禁用组合 ────────────────────────────────────────
    c5 = 0
    if model.get("kind") == "fixed_loop":
        for index, layer in enumerate(layers):
            if layer.get("exit") == "escape":
                c5 += 1
                add("model_conflict", (f"loop_layers[{index}].exit",),
                    "fixed_loop（定盘循环）不允许 escape 出口")
        for event in _sequence_events(events):
            if not event.get("anchored"):
                c5 += 1
                add("model_conflict", (f"time_events[{events.index(event)}]",),
                    f"fixed_loop 下节点 {event.get('id')} 声称已改写历史")
    checks["C5_model_conflict"] = {"ok": c5 == 0, "n": c5}

    # ── C6 carry / reset 不相交 ───────────────────────────────────────
    c6 = 0
    for index, layer in enumerate(layers):
        carry = layer.get("carry")
        reset = layer.get("reset") or []
        if carry and carry != "none" and carry in reset:
            c6 += 1
            add("carry_reset_conflict", (f"loop_layers[{index}].carry",),
                f"第 {index + 1} 层的 carry({carry}) 同时出现在 reset 里")
    checks["C6_carry_reset"] = {"ok": c6 == 0, "n": c6}

    # ── C7 可达性 ─────────────────────────────────────────────────────
    c7 = 0
    reach = [item.get("reach") for item in (model.get("rewinds") or [])
             if isinstance(item, dict)]
    if "same_body_only" in reach:
        debuts = [c.get("debut") for c in (data.get("characters") or [])
                  if isinstance(c, dict) and isinstance(c.get("debut"), int)]
        if debuts:
            earliest = min(debuts)
            for index, event in enumerate(events):
                chapter = event.get("chapter")
                if isinstance(chapter, int) and chapter < earliest:
                    c7 += 1
                    add("reach_violation", (f"time_events[{index}].chapter",),
                        f"same_body_only 回溯不能回到角色出场前（第 {chapter} 章 < 第 {earliest} 章）")
                    break
    checks["C7_reachability"] = {"ok": c7 == 0, "n": c7}

    # ── C8 每轮必须不同 ───────────────────────────────────────────────
    c8 = 0
    grouped: dict[int, list[dict]] = {}
    for event in events:
        layer = event.get("layer")
        if isinstance(layer, int):
            grouped.setdefault(layer, []).append(event)
    for layer, items in sorted(grouped.items()):
        try:
            ordered = sorted(items, key=lambda e: e.get("pass_no") or 0)
        except TypeError:
            ordered = items
        for prev, cur in zip(ordered, ordered[1:]):
            if (prev.get("time_label") == cur.get("time_label")
                    and prev.get("kind") == cur.get("kind")):
                c8 += 1
                add("pass_identical", (f"time_events[{events.index(cur)}]",),
                    f"第 {layer} 层相邻重复的(label,kind)：{cur.get('time_label')}/{cur.get('kind')}")
    checks["C8_pass_distinct"] = {"ok": c8 == 0, "n": c8}

    # ── C9 公平线索 ───────────────────────────────────────────────────
    timeline = [item for item in (data.get("timeline") or []) if isinstance(item, dict)]
    c9 = 0
    for index, trick in enumerate(tricks):
        plant, reveal = trick.get("plant"), trick.get("reveal")
        clues = trick.get("fair_clues") or []
        if not (isinstance(plant, int) and isinstance(reveal, int) and plant < reveal):
            c9 += 1
            add("unfair_trick", (f"trick_points[{index}].plant",),
                f"诡计点 {trick.get('id')} 必须 plant < reveal")
        if len(clues) < 2:
            c9 += 1
            add("unfair_trick", (f"trick_points[{index}].fair_clues",),
                f"诡计点 {trick.get('id')} 至少要有 2 条公平线索")
        if isinstance(plant, int) and isinstance(reveal, int):
            window = " ".join(str(item.get("event") or "") for item in timeline
                              if isinstance(item.get("chapter"), int)
                              and plant <= item["chapter"] <= reveal)
            for clue in clues:
                if str(clue) and str(clue) not in window:
                    c9 += 1
                    add("unfair_trick", (f"trick_points[{index}].fair_clues",),
                        f"线索「{clue}」没有出现在第 {plant}–{reveal} 章的时间线里")
                    break
    checks["C9_fair_clues"] = {"ok": c9 == 0, "n": c9}

    # ── C10 信息差真实存在 ────────────────────────────────────────────
    c10 = 0
    for index, trick in enumerate(tricks):
        believed = str(trick.get("reader_believed") or "").strip()
        truth = str(trick.get("truth") or "").strip()
        if not believed or not truth or believed == truth:
            c10 += 1
            add("no_deception", (f"trick_points[{index}]",),
                f"诡计点 {trick.get('id')} 的 reader_believed 与 truth 必须都非空且不同")
    checks["C10_deception"] = {"ok": c10 == 0, "n": c10}

    # ── C11 伏笔可回收（与诡计点不得语义相反）────────────────────────
    c11 = 0
    threads = [item for item in (data.get("threads") or []) if isinstance(item, dict)]
    for index, trick in enumerate(tricks):
        truth = str(trick.get("truth") or "").strip()
        if not truth:
            continue
        for thread in threads:
            question = str(thread.get("question") or "").strip()
            answer = str(thread.get("answer") or "").strip()
            if _common_run(question, truth) and any(word in answer for word in _NEGATIONS):
                c11 += 1
                add("contradiction", (f"trick_points[{index}]",),
                    f"伏笔「{question}」的答案与诡计点真相语义相反")
                break
    checks["C11_contradiction"] = {"ok": c11 == 0, "n": c11}

    # ── C12 伏笔全回收 ────────────────────────────────────────────────
    last = _last_chapter(data)
    volumes = [item for item in (data.get("volumes") or []) if isinstance(item, dict)]
    prev_end = volumes[-2].get("end") if len(volumes) >= 2 and isinstance(volumes[-2], dict) else 0
    c12 = 0
    for index, thread in enumerate(threads):
        resolve = thread.get("resolve")
        if isinstance(resolve, int) and resolve > last:
            c12 += 1
            add("unresolved_thread", (f"threads[{index}].resolve",),
                f"伏笔「{thread.get('question')}」在第 {resolve} 章回收，晚于全书末章 {last}")
    if threads and not any(isinstance(t.get("resolve"), int) and t["resolve"] > (prev_end or 0)
                           for t in threads):
        c12 += 1
        add("unresolved_thread", ("threads",), "至少一条伏笔必须在末卷回收")
    checks["C12_threads_resolved"] = {"ok": c12 == 0, "n": c12}

    # ── C13 收束事件在末章 ────────────────────────────────────────────
    c13 = 0
    if not any(e.get("kind") == "anchor" and e.get("anchored")
               and e.get("chapter") == last for e in events):
        c13 += 1
        add("no_final_anchor", ("time_events",),
            f"末章（第 {last} 章）缺少 anchored 的 anchor 收束事件")
    checks["C13_final_anchor"] = {"ok": c13 == 0, "n": c13}

    # ── C14 闭环在末章闭合 ────────────────────────────────────────────
    c14 = 0
    if not any(e.get("chapter") == last and e.get("kind") in ("reveal", "loop_exit")
               for e in events):
        c14 += 1
        add("loop_not_closed", ("time_events",),
            f"末章（第 {last} 章）缺少 reveal / loop_exit 事件")
    if cycles:
        closed = False
        for cycle in cycles:
            chapters = [by_id[n].get("chapter") for n in cycle
                        if isinstance(by_id.get(n, {}).get("chapter"), int)]
            if chapters and max(chapters) == last:
                closed = True
                break
        if not closed:
            c14 += 1
            add("loop_not_closed", ("time_events",),
                f"没有任何因果环的最后一环落在末章（第 {last} 章）")
    checks["C14_loop_closed"] = {"ok": c14 == 0, "n": c14}

    status = "block" if violations else "pass"
    return TimeGateResult(status=status, violations=tuple(violations), checks=checks)
