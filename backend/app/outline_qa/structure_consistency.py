# -*- coding: utf-8 -*-
"""大纲引擎的通用复杂结构判据（S1–S9）。纯函数、零 DB、零 LLM。

## 为什么单独一个模块（upgrade2b / `docs/ARCH-upgrade2b.md` §2）

时间大纲不是「时间系专用的大纲引擎」——`time_events` 是**通用**的叙事因果事件
节点，`trick_points` / `threads` / `timeline` 本来就是通用结构。它们的检查不该
等到有 `time_model` 才跑。本模块把**任何大纲都该成立**的结构条件放在这里；
时间题材专属的（层连通、环闭合、carry/reset、pass 同构…）留给 `time_gate`。

## 「同一条判定只由一层负责」

S1/S3/S4/S5/S6/S7/S8 的判定式与 C1/C3/C9/C10/C11/C12/C14 **同源**。若两层都算，
`evaluate_gate` 会把同一条违规报两遍（`blocking` 里出现两条 `[unfair_trick] …`）。
所以：**有 `time_model` 时这 7 条标 `{"skipped": "covered_by_time"}` 让位**，由时间层
负责；没有 `time_model` 时由本层负责。

**S9（首尾呼应 + 多线交织）两种情形都跑**（C1–C14 里没有这一条）。

## 边界（写死，不要「顺手」改）

- `S10 知情边界单调`**明确不做**：既有 3 处 fixture 的 `echo_points` 只填
  `chapter`+`escalation`（`reader_knows`/`character_knows` 是空串），
  且空串也可能只是作者选择留白 → 必误报。
- `no_loop` 是**时间专属**：普通故事没有因果环是常态，本模块不报。
- S2（因果不倒流）**只在无 `time_model` 时判**：时间题材「果在因之前」正是循环语义。
- 全 skip → `status="skipped"`（「没东西可查」≠「查过零问题」）。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.outline_qa.time_consistency import (
    _NEGATIONS,
    _common_run,
    _events,
    _find_cycles,
    _last_chapter,
    _tricks,
)

#: 稳定违反码（6 个与 `time_consistency.CODES` 同名同义 —— 同一条违规；
#: 4 个是本层新增）。
STRUCTURE_CODES = (
    "dangling_ref", "causal_backflow", "orphan_loop",
    "unfair_trick", "no_deception", "contradiction",
    "unresolved_thread", "no_final_payoff",
    "no_head_tail_echo", "parallel_line_missing",
)

#: 与 time_gate 同源、因此**在有 `time_model` 时让位**的 7 条 checks 键。
COVERED_BY_TIME = (
    "S1_reference", "S3_loop_claim", "S4_fair_clues", "S5_deception",
    "S6_contradiction", "S7_threads_resolved", "S8_final_payoff",
)

#: 9 个 checks 键（S9a + S9b 合成一条）。
CHECK_KEYS = (
    "S1_reference", "S2_causal_order", "S3_loop_claim", "S4_fair_clues",
    "S5_deception", "S6_contradiction", "S7_threads_resolved",
    "S8_final_payoff", "S9_head_tail_and_lines",
)

#: 末章「收束节点」认可的 kind（S8：只要求有收束证据，不挑具体哪一种）。
_PAYOFF_KINDS = ("reveal", "resolve", "loop_exit")


@dataclass(frozen=True)
class StructureViolation:
    code: str
    paths: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class StructureGateResult:
    status: str                       # "pass" | "block" | "skipped"
    violations: tuple[StructureViolation, ...] = ()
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


def _dicts(raw) -> list[dict]:
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def structure_gate(plan: dict | None) -> StructureGateResult:
    """跑 S1–S9。`plan` 里没有 time_model 时由本层接手 7 条通用判定。

    Returns:
        `StructureGateResult(status ∈ {"pass","block","skipped"}, violations, checks)`；
        `checks` 恒有 9 个键（`CHECK_KEYS`），每条是 `{"ok": bool, "n": int}`
        或 `{"skipped": "<reason>"}`。
    """
    data = plan if isinstance(plan, dict) else {}
    has_time = isinstance(data.get("time_model"), dict)
    events = _events(data)
    tricks = _tricks(data)
    threads = _dicts(data.get("threads"))
    volumes = _dicts(data.get("volumes"))
    timeline = _dicts(data.get("timeline"))
    last = _last_chapter(data)
    by_id = {str(event.get("id")): event for event in events}
    ids = set(by_id)

    first_end = (volumes[0].get("end") if volumes and _int(volumes[0].get("end")) else None)
    prev_end = (volumes[-2].get("end") if len(volumes) >= 2
                and _int(volumes[-2].get("end")) else 0)

    violations: list[StructureViolation] = []
    checks: dict[str, dict] = {}

    def add(code: str, paths, message: str) -> None:
        violations.append(StructureViolation(code=code, paths=tuple(paths), message=message))

    # ── S1 因果引用完整性（C1 同式；有 time_model 时让位）──────────────
    if has_time:
        checks["S1_reference"] = {"skipped": "covered_by_time"}
    elif not events:
        checks["S1_reference"] = {"skipped": "无可查的因果节点"}
    else:
        s1 = 0
        for index, event in enumerate(events):
            for key in ("cause", "effect"):
                for ref in (event.get(key) or []):
                    if str(ref) not in ids:
                        s1 += 1
                        add("dangling_ref", (f"time_events[{index}].{key}",),
                            f"节点 {event.get('id')} 的 {key} 引用了不存在的 id：{ref}")
        checks["S1_reference"] = {"ok": s1 == 0, "n": s1}

    # ── S2 因果不倒流（只在无 time_model 时判；时间题材倒流是循环语义）──
    if has_time:
        checks["S2_causal_order"] = {"skipped": "covered_by_time"}
    elif not events:
        checks["S2_causal_order"] = {"skipped": "无可查的因果节点"}
    else:
        s2 = 0
        for index, event in enumerate(events):
            chapter = event.get("chapter")
            if not _int(chapter):
                continue
            for ref in (event.get("effect") or []):
                target = by_id.get(str(ref))
                if target is None:
                    continue            # 悬空引用归 S1
                target_chapter = target.get("chapter")
                if _int(target_chapter) and target_chapter < chapter:
                    s2 += 1
                    add("causal_backflow", (f"time_events[{index}].effect",),
                        f"节点 {event.get('id')}（第 {chapter} 章）的后果 "
                        f"{target.get('id')} 却在第 {target_chapter} 章 —— 因果倒流")
        checks["S2_causal_order"] = {"ok": s2 == 0, "n": s2}

    # ── S3 环必须被认领（无环不报错：no_loop 是时间专属）───────────────
    if has_time:
        checks["S3_loop_claim"] = {"skipped": "covered_by_time"}
    elif not events:
        checks["S3_loop_claim"] = {"skipped": "无可查的因果节点"}
    else:
        cycles = _find_cycles(events)
        s3 = 0
        for cycle in cycles:
            chapters = [by_id[name].get("chapter") for name in cycle
                        if name in by_id and _int(by_id[name].get("chapter"))]
            top_chapter = max(chapters) if chapters else 0
            has_reveal = any(by_id.get(name, {}).get("kind") == "reveal" for name in cycle)
            claimed = False
            for trick in tricks:
                plant, reveal = trick.get("plant"), trick.get("reveal")
                # 不比较 layer：非时间题材 layer 是退化占位（0）。
                if (_int(plant) and _int(reveal)
                        and plant <= top_chapter <= reveal):
                    claimed = True
                    break
            if not has_reveal and not claimed:
                s3 += 1
                add("orphan_loop", ("time_events",),
                    f"环节点 {sorted(cycle)} 既无 reveal 事件，也未被任何诡计点认领")
        checks["S3_loop_claim"] = {"ok": s3 == 0, "n": s3, "cycles": len(cycles)}

    # ── S4 诡计公平线索（C9 同式）──────────────────────────────────────
    if has_time:
        checks["S4_fair_clues"] = {"skipped": "covered_by_time"}
    elif not tricks:
        checks["S4_fair_clues"] = {"skipped": "无诡计点"}
    else:
        s4 = 0
        for index, trick in enumerate(tricks):
            plant, reveal = trick.get("plant"), trick.get("reveal")
            clues = trick.get("fair_clues") or []
            if not (_int(plant) and _int(reveal) and plant < reveal):
                s4 += 1
                add("unfair_trick", (f"trick_points[{index}].plant",),
                    f"诡计点 {trick.get('id')} 必须 plant < reveal")
            if len(clues) < 2:
                s4 += 1
                add("unfair_trick", (f"trick_points[{index}].fair_clues",),
                    f"诡计点 {trick.get('id')} 至少要有 2 条公平线索")
            if _int(plant) and _int(reveal):
                window = " ".join(
                    str(item.get("event") or "") for item in timeline
                    if _int(item.get("chapter")) and plant <= item["chapter"] <= reveal)
                for clue in clues:
                    if str(clue) and str(clue) not in window:
                        s4 += 1
                        add("unfair_trick", (f"trick_points[{index}].fair_clues",),
                            f"线索「{clue}」没有出现在第 {plant}–{reveal} 章的时间线里")
                        break
        checks["S4_fair_clues"] = {"ok": s4 == 0, "n": s4}

    # ── S5 信息差真实存在（C10 同式）──────────────────────────────────
    if has_time:
        checks["S5_deception"] = {"skipped": "covered_by_time"}
    elif not tricks:
        checks["S5_deception"] = {"skipped": "无诡计点"}
    else:
        s5 = 0
        for index, trick in enumerate(tricks):
            believed = str(trick.get("reader_believed") or "").strip()
            truth = str(trick.get("truth") or "").strip()
            if not believed or not truth or believed == truth:
                s5 += 1
                add("no_deception", (f"trick_points[{index}]",),
                    f"诡计点 {trick.get('id')} 的 reader_believed 与 truth 必须都非空且不同")
        checks["S5_deception"] = {"ok": s5 == 0, "n": s5}

    # ── S6 伏笔与诡计不矛盾（C11 同式：8 字公共子串 + 否定词双闸）──────
    if has_time:
        checks["S6_contradiction"] = {"skipped": "covered_by_time"}
    elif not tricks or not threads:
        checks["S6_contradiction"] = {"skipped": "无诡计点或无线索"}
    else:
        s6 = 0
        for index, trick in enumerate(tricks):
            truth = str(trick.get("truth") or "").strip()
            if not truth:
                continue
            for thread in threads:
                question = str(thread.get("question") or "").strip()
                answer = str(thread.get("answer") or "").strip()
                if _common_run(question, truth) and any(word in answer for word in _NEGATIONS):
                    s6 += 1
                    add("contradiction", (f"trick_points[{index}]",),
                        f"伏笔「{question}」的答案与诡计点真相语义相反")
                    break
        checks["S6_contradiction"] = {"ok": s6 == 0, "n": s6}

    # ── S7 伏笔全回收（C12 同式）───────────────────────────────────────
    if has_time:
        checks["S7_threads_resolved"] = {"skipped": "covered_by_time"}
    elif not threads:
        checks["S7_threads_resolved"] = {"skipped": "无伏笔"}
    else:
        s7 = 0
        for index, thread in enumerate(threads):
            resolve = thread.get("resolve")
            if _int(resolve) and resolve > last:
                s7 += 1
                add("unresolved_thread", (f"threads[{index}].resolve",),
                    f"伏笔「{thread.get('question')}」在第 {resolve} 章回收，晚于全书末章 {last}")
        if not any(_int(t.get("resolve")) and t["resolve"] > prev_end for t in threads):
            s7 += 1
            add("unresolved_thread", ("threads",), "至少一条伏笔必须在末卷回收")
        checks["S7_threads_resolved"] = {"ok": s7 == 0, "n": s7}

    # ── S8 末章有收束节点（C13 的时间题材对应物；无 events 时跳过）─────
    if has_time:
        checks["S8_final_payoff"] = {"skipped": "covered_by_time"}
    elif not events:
        checks["S8_final_payoff"] = {"skipped": "无可查的因果节点"}
    else:
        s8 = 0
        if not any(event.get("chapter") == last and event.get("kind") in _PAYOFF_KINDS
                   for event in events):
            s8 += 1
            add("no_final_payoff", ("time_events",),
                f"末章（第 {last} 章）缺少 reveal / resolve / loop_exit 收束节点")
        checks["S8_final_payoff"] = {"ok": s8 == 0, "n": s8}

    # ── S9 首尾呼应 + 多线交织（**永远跑**，与 time_model 无关）────────
    if not threads:
        checks["S9_head_tail_and_lines"] = {"skipped": "无伏笔"}
    else:
        s9 = 0
        # S9a：至少一条伏笔「埋在首卷 / 收在末卷」——用户说的「开头埋在结尾连上」。
        head_tail = any(
            _int(t.get("plant")) and _int(t.get("resolve"))
            and first_end is not None and t["plant"] <= first_end
            and t["resolve"] > prev_end
            for t in threads
        )
        if not head_tail:
            s9 += 1
            add("no_head_tail_echo", ("threads",),
                "没有任何伏笔同时满足「埋在首卷」且「收在末卷」——首尾没有呼应")
        # S9b：两条以上伏笔时，埋设章与线索不能完全重合（假多线）。
        if len(threads) >= 2:
            plants = {t.get("plant") for t in threads if _int(t.get("plant"))}
            clues = {str(t.get("clue") or "") for t in threads if str(t.get("clue") or "")}
            if len(plants) < 2 or len(clues) < 2:
                s9 += 1
                add("parallel_line_missing", ("threads",),
                    "多条伏笔共用同一埋设章或同一线索——不是真的多线交织")
        checks["S9_head_tail_and_lines"] = {"ok": s9 == 0, "n": s9}

    # ── status：有任何 violation → block；否则只要有一条真跑过 → pass；
    #    全部 skipped → skipped（不伪装成 pass）。
    if violations:
        status = "block"
    elif any("ok" in value for value in checks.values()):
        status = "pass"
    else:
        status = "skipped"
    return StructureGateResult(
        status=status, violations=tuple(violations), checks=checks)
