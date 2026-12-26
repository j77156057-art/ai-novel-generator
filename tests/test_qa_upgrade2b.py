# -*- coding: utf-8 -*-
"""QA 独立验证（upgrade2b / T7.1–T7.6）：大纲引擎通用化（S1–S9）+ 时间系作上限验收。

与实现者自测互不引用：通用大纲、时间大纲都换成我自己的一组；只照
`docs/ARCH-upgrade2b.md`（S1–S9、§1.3 边界表、§5.4 核对表）与 `docs/PRD-upgrade2.md` §6 写。

跑法：pytest tests/test_qa_upgrade2b.py -q
"""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from app.agents import story_plan_pipeline as pipeline
from app.generation import story_plan as sp
from app.outline_qa import gate as qa_gate
from app.outline_qa import structure_consistency as sc
from app.outline_qa import time_consistency as tc

HERE = Path(__file__).resolve().parent


# ── 我自己的一份「非时间」复杂结构大纲（无 time_model）────────────────────

def generic_plan() -> dict:
    return {
        "overview": {"premise": "一个修钟人替人找回丢失的时间。",
                     "synopsis": "他在旧钟里发现一根不属于任何钟的铜线，顺着它查到一座停摆的塔。",
                     "ending": "他把塔上的钟重新拨动，自己留在塔里。"},
        "volumes": [{"title": "铜线", "start": 1, "end": 3, "goal": "g", "turn": "t"},
                    {"title": "停摆", "start": 4, "end": 6, "goal": "g2", "turn": "t2"}],
        "timeline": [
            {"chapter": 1, "time": "清晨", "cause": "送修的旧钟", "tension": 2,
             "event": "修钟人拆开旧钟，发现一根缠在齿轮上的铜线，铜线上的刻痕很新"},
            {"chapter": 6, "time": "夜里", "cause": "铜线指向塔", "tension": 5,
             "event": "塔顶的钟被拨动，旧灯罩里掉出第二根铜线"},
        ],
        "characters": [{"name": "沈配", "debut": 1, "desire": "d", "motive": "m",
                        "flaw": "f", "change": "c"}],
        "relationships": [],
        "threads": [{"question": "谁把铜线缠进旧钟", "plant": 1, "clue": "铜线上的刻痕",
                     "echo": 3, "escalation": "e", "resolve": 6,
                     "answer": "是塔上的守钟人", "evidence": ["铜线上的刻痕"]}],
        "loop_layers": [],
        "trick_points": [{"id": "k1", "kind": "unreliable", "plant": 1, "reveal": 6,
                          "fair_clues": ["铜线上的刻痕", "旧灯罩"],
                          "reader_believed": "旧钟是客人送来的",
                          "truth": "旧钟本来就是塔上那只", "layer": 0}],
        # 通用因果网：非时间题材只写 5 个通用键（layer/pass_no/time_label 全靠默认值）
        "time_events": [
            {"id": "t1", "chapter": 1, "kind": "plant", "effect": ["t2"]},
            {"id": "t2", "chapter": 3, "kind": "echo", "cause": ["t1"], "effect": ["t3"]},
            {"id": "t3", "chapter": 6, "kind": "resolve", "cause": ["t2"]},
        ],
    }


def _codes(plan: dict) -> list[str]:
    return [item.code for item in sc.structure_gate(plan).violations]


def test_my_generic_plan_passes_all_structure_checks():
    result = sc.structure_gate(generic_plan())
    assert result.status == "pass", [v.code for v in result.violations]
    assert result.violations == ()
    assert set(result.checks) == set(sc.CHECK_KEYS)
    assert len(result.checks) == 9
    assert all("ok" in value for value in result.checks.values())     # 9 条都真跑过
    assert result.checks["S9_head_tail_and_lines"]["ok"] is True
    # 通用题材：无环也不报（no_loop 是时间专属）→ S3 有 cycles 字段且为 0
    assert result.checks["S3_loop_claim"]["cycles"] == 0


def test_checks_shapes_are_either_ok_or_explicitly_skipped():
    for plan in (generic_plan(), {}, {"time_model": {"kind": "branching"}}):
        result = sc.structure_gate(plan)
        for key in sc.CHECK_KEYS:
            assert key in result.checks
            value = result.checks[key]
            assert ("ok" in value) or value.get("skipped"), (key, value)


# ── S1 引用完整性 ────────────────────────────────────────────────────────

def test_s1_dangling_reference():
    plan = generic_plan()
    plan["time_events"][0]["effect"] = ["t2", "t99"]
    assert "dangling_ref" in _codes(plan)


# ── S2 因果不倒流（只在无 time_model 时判）───────────────────────────────

def test_s2_causal_backflow_only_without_time_model():
    plan = generic_plan()
    plan["time_events"][2]["effect"] = ["t1"]           # 第 6 章的后果指向第 1 章
    assert "causal_backflow" in _codes(plan)
    # 有时间模型时：倒流是循环语义 → 让位，不报
    timed = copy.deepcopy(plan)
    timed["time_model"] = {"kind": "branching", "rules": [], "rewinds": []}
    assert "causal_backflow" not in _codes(timed)
    assert sc.structure_gate(timed).checks["S2_causal_order"] == {
        "skipped": "covered_by_time"}


# ── S3 环被认领（无环不报错）───────────────────────────────────────────

def test_s3_cycle_needs_reveal_or_a_claiming_trick():
    plan = generic_plan()
    plan["time_events"][0]["cause"] = ["t3"]            # t1←t3←t2←t1 成环，环内无 reveal
    plan["trick_points"] = []                           # 也没人认领
    assert "orphan_loop" in _codes(plan)

    claimed = copy.deepcopy(plan)
    claimed["trick_points"] = [{                      # plant 1 ≤ 环上最大章 6 ≤ reveal 6
        "id": "k1", "kind": "unreliable", "plant": 1, "reveal": 6,
        "fair_clues": ["铜线上的刻痕", "旧灯罩"],
        "reader_believed": "a", "truth": "b", "layer": 0}]
    assert "orphan_loop" not in _codes(claimed)

    revealed = copy.deepcopy(plan)
    revealed["time_events"][2]["kind"] = "reveal"       # 环里有 reveal → 视为已认领
    assert "orphan_loop" not in _codes(revealed)


def test_s3_does_not_require_a_loop_at_all():
    """普通故事没有因果环是常态：无环不报任何错（与 C3 `no_loop` 刻意不同）。"""
    plan = generic_plan()                               # 默认就是无环
    assert "no_loop" not in _codes(plan)
    assert sc.structure_gate(plan).checks["S3_loop_claim"]["n"] == 0


# ── S4 诡计公平线索 ──────────────────────────────────────────────────────

def test_s4_fair_clue_rules():
    short = generic_plan()
    short["trick_points"][0]["fair_clues"] = ["铜线上的刻痕"]
    assert "unfair_trick" in _codes(short)

    unseen = generic_plan()
    unseen["trick_points"][0]["fair_clues"] = ["铜线上的刻痕", "从未出现过的东西"]
    assert "unfair_trick" in _codes(unseen)

    inverted = generic_plan()
    inverted["trick_points"][0]["plant"] = 4
    inverted["trick_points"][0]["reveal"] = 4
    assert "unfair_trick" in _codes(inverted)


# ── S5 信息差 / S6 矛盾 / S7 回收 / S8 末章收束 ──────────────────────────

def test_s5_deception_must_be_real():
    plan = generic_plan()
    plan["trick_points"][0]["reader_believed"] = plan["trick_points"][0]["truth"]
    assert "no_deception" in _codes(plan)


def test_s6_thread_must_not_contradict_the_trick_truth():
    plan = generic_plan()
    plan["trick_points"][0]["truth"] = "谁把铜线缠进旧钟的其实是塔上的守钟人"
    plan["threads"][0]["answer"] = "不是塔上的守钟人"
    assert "contradiction" in _codes(plan)


def test_s7_threads_must_resolve_inside_the_book():
    late = generic_plan()
    late["threads"][0]["resolve"] = 9
    assert "unresolved_thread" in _codes(late)
    early = generic_plan()
    early["threads"][0]["resolve"] = 2                  # 没一条落在末卷（4–6）
    assert "unresolved_thread" in _codes(early)


def test_s8_last_chapter_needs_a_payoff_node():
    plan = generic_plan()
    plan["time_events"][2]["kind"] = "echo"             # 末章没有 reveal/resolve/loop_exit
    assert "no_final_payoff" in _codes(plan)


# ── S9 首尾呼应 + 多线交织（最易误报，两种情形都跑）───────────────────

def test_s9a_needs_a_thread_from_first_volume_to_last_volume():
    plan = generic_plan()
    plan["threads"][0]["plant"] = 4                     # 埋在末卷 → 谈不上首尾呼应
    assert "no_head_tail_echo" in _codes(plan)


def test_s9b_two_threads_must_not_share_plant_or_clue():
    same_plant = generic_plan()
    same_plant["threads"] = [
        {**same_plant["threads"][0]},
        {**same_plant["threads"][0], "question": "另一条线", "clue": "另一个线索"},
    ]
    assert "parallel_line_missing" in _codes(same_plant)

    same_clue = generic_plan()
    same_clue["threads"] = [
        {**same_clue["threads"][0]},
        {**same_clue["threads"][0], "question": "另一条线", "plant": 2},
    ]
    assert "parallel_line_missing" in _codes(same_clue)

    two_lines = generic_plan()
    two_lines["threads"] = [
        {**two_lines["threads"][0]},
        {"question": "谁拨停了塔上的钟", "plant": 2, "clue": "旧灯罩",
         "echo": 4, "escalation": "e2", "resolve": 6,
         "answer": "是守钟人自己", "evidence": ["旧灯罩"]},
    ]
    assert _codes(two_lines) == []
    assert sc.structure_gate(two_lines).checks["S9_head_tail_and_lines"]["ok"] is True


def test_single_thread_skips_the_parallel_line_half():
    """只有一条伏笔时不判「多线交织」（否则单线故事会被误报）。"""
    plan = generic_plan()
    assert len(plan["threads"]) == 1
    assert "parallel_line_missing" not in _codes(plan)
    assert sc.structure_gate(plan).checks["S9_head_tail_and_lines"]["ok"] is True


# ── 让位语义 / 全 skip / 常量口径 ────────────────────────────────────────

def test_with_time_model_the_first_eight_checks_yield_to_time_layer():
    timed = generic_plan()
    timed["time_model"] = {"kind": "branching", "rules": [], "rewinds": []}
    # 故意把通用层会报的东西弄坏：悬空引用 + 诡计不公
    timed["time_events"][0]["effect"] = ["t99"]
    timed["trick_points"][0]["fair_clues"] = ["只有一条"]
    result = sc.structure_gate(timed)
    assert result.violations == ()                      # 通用层一条都不报（交接给时间层）
    for key in ("S1_reference", "S2_causal_order", "S3_loop_claim", "S4_fair_clues",
                "S5_deception", "S6_contradiction", "S7_threads_resolved",
                "S8_final_payoff"):
        assert result.checks[key] == {"skipped": "covered_by_time"}, key
    assert "ok" in result.checks["S9_head_tail_and_lines"]   # S9 仍真跑
    assert result.status == "pass"


def test_all_skipped_is_skipped_not_pass():
    """空大纲：9 条全跳 → status == skipped（不伪装成 pass）。"""
    result = sc.structure_gate({})
    assert result.status == "skipped"
    assert all("skipped" in value for value in result.checks.values())
    assert sc.structure_gate(None).status == "skipped"


def test_covered_by_time_constant_is_seven_and_does_not_include_s2():
    """偏离 1 的实况：常量是 7 条（不含 S2），行为是 8 条（S2 因另一条理由也 skip）。"""
    assert len(sc.COVERED_BY_TIME) == 7
    assert "S2_causal_order" not in sc.COVERED_BY_TIME
    assert set(sc.COVERED_BY_TIME) == {
        "S1_reference", "S3_loop_claim", "S4_fair_clues", "S5_deception",
        "S6_contradiction", "S7_threads_resolved", "S8_final_payoff"}


def test_structure_module_reuses_time_helpers_and_stays_pure():
    import inspect

    source = inspect.getsource(sc)
    assert "sqlalchemy" not in source and "app.llm" not in source
    assert "SessionLocal" not in source
    # 「同一算法只有一份实现」：直接复用 time_consistency 的私有工具
    assert sc._find_cycles is tc._find_cycles
    assert sc._common_run is tc._common_run
    assert sc._events is tc._events


def test_time_consistency_is_untouched_and_still_fourteen_checks():
    """Z1/Z5：时间层一行未改 —— 14 个 checks 键、skipped 口径都在。"""
    assert len(tc.time_gate({"time_model": {"kind": "branching"}}).checks) == 14
    assert tc.time_gate({}).status == "skipped"


# ── gate.py：两层同前提 / plan=None 不多键 / blocking 不重复 ─────────────

OUTLINE = ["第1章《铜线》：修钟人拆开旧钟。", "第2章《刻痕》：铜线上有刻痕。"]
TIMELINE = [{"chapter": 1, "event": "拆开旧钟"}]
CHARS = [{"name": "沈配", "debut": 1}]


def test_plan_none_adds_no_key_at_all():
    plain = qa_gate.evaluate_gate(OUTLINE, TIMELINE, CHARS)
    assert "structure" not in plain.checks
    assert "time" not in plain.checks


def test_structure_and_time_share_the_same_precondition():
    g = qa_gate.evaluate_gate(OUTLINE, TIMELINE, CHARS, plan=generic_plan())
    assert "structure" in g.checks and "time" in g.checks
    assert g.checks["structure"]["status"] == "pass"
    assert g.checks["time"]["status"] == "skipped"       # 无 time_model


def test_blocking_does_not_repeat_the_same_code_for_a_timed_plan():
    """有 time_model 时 S1 让位 → `dangling_ref` 只由时间层报一次。"""
    timed = generic_plan()
    timed["time_model"] = {"kind": "branching", "rules": [], "rewinds": []}
    timed["time_events"][0]["effect"] = ["t99"]
    g = qa_gate.evaluate_gate(OUTLINE, TIMELINE, CHARS, plan=timed)
    hits = [item for item in g.blocking if "dangling_ref" in item]
    assert len(hits) == 1, hits
    assert g.checks["time"]["status"] == "block"
    assert g.checks["structure"]["status"] != "block"


def test_non_time_plan_is_reported_by_the_structure_layer_only():
    broken = generic_plan()
    broken["time_events"][0]["effect"] = ["t99"]
    g = qa_gate.evaluate_gate(OUTLINE, TIMELINE, CHARS, plan=broken)
    assert g.checks["structure"]["status"] == "block"
    assert g.checks["time"]["status"] == "skipped"
    assert any("dangling_ref" in item for item in g.blocking)
    assert all("dangling_ref" not in item for item in g.warnings)


# ── T7.1：TimeEvent 三个时间字段的默认值（非时间节点只写 5 键）───────────

def test_time_event_defaults_allow_a_five_key_generic_node():
    node = sp.TimeEvent.model_validate({
        "id": "t1", "chapter": 1, "kind": "plant", "cause": [], "effect": []})
    assert node.layer == 0 and node.pass_no == 1 and node.time_label == ""
    assert node.anchored is False and node.failed_attempt is False
    # 既有时间题材 JSON（三个字段都显式写）反序列化逐字节不变
    explicit = sp.TimeEvent.model_validate({
        "id": "t1", "chapter": 1, "layer": 2, "pass_no": 3,
        "time_label": "雨夜·第三轮", "kind": "anchor", "anchored": True,
        "cause": [], "effect": []})
    assert (explicit.layer, explicit.pass_no, explicit.time_label) == (2, 3, "雨夜·第三轮")


# ── T7.4：prompt 通用化与别名 ────────────────────────────────────────────

def test_pipeline_keeps_time_alias_and_four_reviewers():
    assert hasattr(pipeline, "_TIME")
    assert pipeline._TIME is pipeline._STRUCTURE
    assert len(pipeline._REVIEWERS) == 4
    assert "time_review" in pipeline._REVIEWERS
    review = pipeline._REVIEWERS["time_review"]
    assert "S1" in review and "S9" in review                     # 通用层进审查
    assert "C1" in review and "C14" in review                    # 时间层仍在
    assert 'area 用 "structure"' in review and 'area 用 "time"' in review


def test_structure_prompt_covers_non_time_guidance():
    text = pipeline._STRUCTURE
    for token in ("narrator_identity", "dual_pov", "unreliable"):
        assert token in text, token
    assert "time_model 写 null" in text
    assert "任何题材" in text


def test_finding_area_accepts_structure():
    finding = pipeline.Finding.model_validate({
        "severity": "high", "area": "structure", "reference": "threads[0].resolve",
        "issue": "末卷没有回收伏笔", "consequence": "收束感缺失", "suggestion": "把回收挪到末卷"})
    assert finding.area == "structure"
    ok = pipeline.Finding.model_validate({
        "severity": "low", "area": "time", "reference": "time_events[0]",
        "issue": "x", "consequence": "y", "suggestion": "z"})
    assert ok.area == "time"


# ── T7.5：独立复核两条上限验收（导入它的 plan 原文，自己跑门禁）────────

def _upper_bound_module():
    spec = importlib.util.spec_from_file_location(
        "upper_bound_impl", HERE / "test_structure_upper_bound.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)          # type: ignore[union-attr]
    return module


def _merge(module, prefix: str) -> dict:
    arch = copy.deepcopy(getattr(module, f"_{prefix}_ARCH"))
    plan = {**arch}
    plan.update(copy.deepcopy(getattr(module, f"_{prefix}_CHARS")))
    plan.update(copy.deepcopy(getattr(module, f"_{prefix}_RELS")))
    plan.update(copy.deepcopy(getattr(module, f"_{prefix}_THREADS")))
    plan.update(copy.deepcopy(getattr(module, f"_{prefix}_STRUCTURE")))
    return plan


def test_upper_bound_time_case_really_passes_both_layers():
    module = _upper_bound_module()
    plan = _merge(module, "TIME")
    assert plan["time_model"] is not None
    sres = sc.structure_gate(plan)
    tres = tc.time_gate(plan)
    assert sres.status == "pass", [v.code for v in sres.violations]
    assert tres.status == "pass", [v.code for v in tres.violations]
    assert len(tres.checks) == 14 and all(c["ok"] for c in tres.checks.values())
    # 上层：structure 让位 8 条、仍报 pass；时间层 pass
    g = qa_gate.evaluate_gate(OUTLINE, TIMELINE, CHARS, plan=plan)
    assert g.checks["structure"]["status"] == "pass"
    assert g.checks["time"]["status"] == "pass"
    assert all("dangling_ref" not in item for item in g.blocking)


def test_upper_bound_scifi_case_is_generic_and_time_layer_is_skipped():
    module = _upper_bound_module()
    plan = _merge(module, "SCI")
    assert plan.get("time_model") is None                 # 非时间题材
    assert plan.get("loop_layers") == []
    sres = sc.structure_gate(plan)
    assert sres.status == "pass", [v.code for v in sres.violations]
    # **不是 skipped**：8 条通用判定真的跑过（有 ok 键）
    assert sum(1 for value in sres.checks.values() if "ok" in value) >= 8
    assert tc.time_gate(plan).status == "skipped"
    g = qa_gate.evaluate_gate(OUTLINE, TIMELINE, CHARS, plan=plan)
    assert g.checks["structure"]["status"] == "pass"
    assert g.checks["time"]["status"] == "skipped"
