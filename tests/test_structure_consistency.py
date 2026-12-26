# -*- coding: utf-8 -*-
"""通用结构层（S1–S9，upgrade2b T7.2）：每条正例 + 反例、让位语义、全 skip。

跑法：pytest tests/test_structure_consistency.py -q
"""
from __future__ import annotations

import copy
import pathlib

import pytest

from app.outline_qa import structure_consistency as sc
from app.outline_qa import time_consistency as tc


def base() -> dict:
    """干净的**非时间**复杂大纲：18 章 / 3 卷 / 6 因果节点 / 2 诡计点 / 2 伏笔。"""
    return {
        "overview": {"premise": "两个人写一本日记", "synopsis": "叙述者到底是谁。",
                     "ending": "他承认自己是弟弟。"},
        "volumes": [
            {"title": "码头", "start": 1, "end": 6, "goal": "等人", "turn": "船没来"},
            {"title": "缺页", "start": 7, "end": 12, "goal": "查日记", "turn": "整章被撕"},
            {"title": "对不上", "start": 13, "end": 18, "goal": "对时间", "turn": "他承认了"},
        ],
        "timeline": [
            {"chapter": 1, "time": "晨", "cause": "约",
             "event": "哥哥在码头等他，左手的疤很显眼", "tension": 2},
            {"chapter": 9, "time": "午", "cause": "翻",
             "event": "日记本缺页了，缺的正是那一天", "tension": 3},
            {"chapter": 16, "time": "夜", "cause": "问",
             "event": "药瓶和医生的话对不上", "tension": 4},
            {"chapter": 18, "time": "晨", "cause": "认",
             "event": "他终于承认自己是谁，走出舱门", "tension": 5},
        ],
        "characters": [{"name": "阿澄", "debut": 1, "desire": "回家",
                        "motive": "失约", "flaw": "回避", "change": "承担"}],
        "relationships": [],
        "threads": [
            {"question": "左手的疤是谁的", "plant": 1, "clue": "左手的疤",
             "echo": 9, "escalation": "缺页的日记", "resolve": 18,
             "answer": "弟弟一直在写日记", "evidence": ["左手的疤"]},
            {"question": "那天他到底在不在", "plant": 7, "clue": "药瓶",
             "echo": 16, "escalation": "医生的话", "resolve": 18,
             "answer": "那天他在昏迷", "evidence": ["药瓶"]},
        ],
        "time_model": None,
        "loop_layers": [],
        "time_events": [
            {"id": "t1", "chapter": 1, "kind": "plant", "time_label": "码头等待",
             "cause": [], "effect": ["t2"]},
            {"id": "t2", "chapter": 4, "kind": "echo", "time_label": "第二次等",
             "cause": ["t1"], "effect": ["t3"]},
            {"id": "t3", "chapter": 9, "kind": "reveal", "time_label": "日记缺页",
             "cause": ["t2"], "effect": ["t4"]},
            {"id": "t4", "chapter": 13, "kind": "echo", "time_label": "对时间",
             "cause": ["t3"], "effect": ["t5"]},
            {"id": "t5", "chapter": 16, "kind": "echo", "time_label": "药瓶",
             "cause": ["t4"], "effect": ["t6"]},
            {"id": "t6", "chapter": 18, "kind": "resolve", "time_label": "承认身份",
             "cause": ["t5"], "effect": []},
        ],
        "trick_points": [
            {"id": "k1", "kind": "narrator_identity", "plant": 1, "reveal": 9,
             "fair_clues": ["左手的疤", "日记本缺页"],
             "reader_believed": "叙述者是哥哥", "truth": "叙述者是弟弟", "layer": 0},
            {"id": "k2", "kind": "unreliable", "plant": 7, "reveal": 16,
             "fair_clues": ["药瓶", "医生的话"],
             "reader_believed": "他记得那天发生过", "truth": "那天他在昏迷", "layer": 0},
        ],
    }


def _codes(result) -> list[str]:
    return [item.code for item in result.violations]


# ── 基线：干净样本全绿 ──────────────────────────────────────────────────


def test_clean_plan_passes_with_all_nine_checks():
    result = sc.structure_gate(base())
    assert result.status == "pass", [(v.code, v.message) for v in result.violations]
    assert set(result.checks) == set(sc.CHECK_KEYS)
    assert len(result.checks) == 9
    for key in sc.CHECK_KEYS:
        assert result.checks[key] == {"ok": True, "n": 0} or (
            "ok" in result.checks[key] or "skipped" in result.checks[key])


def test_all_checks_skipped_is_not_a_pass():
    """无 threads / tricks / events → 全 skip → status="skipped"（不伪装 pass）。"""
    empty = {"overview": base()["overview"], "volumes": base()["volumes"],
             "timeline": base()["timeline"], "characters": base()["characters"],
             "relationships": [], "threads": [], "time_events": [],
             "trick_points": [], "loop_layers": [], "time_model": None}
    result = sc.structure_gate(empty)
    assert result.status == "skipped"
    assert result.violations == ()
    assert all("skipped" in value for value in result.checks.values())


def test_missing_plan_is_skipped():
    assert sc.structure_gate(None).status == "skipped"
    assert sc.structure_gate({}).status == "skipped"


# ── S1 因果引用完整性 ──────────────────────────────────────────────────


def test_s1_dangling_reference_blocks():
    plan = base()
    plan["time_events"][1]["cause"] = ["t999"]
    result = sc.structure_gate(plan)
    assert _codes(result) == ["dangling_ref"]
    assert result.status == "block"
    assert result.checks["S1_reference"] == {"ok": False, "n": 1}


# ── S2 因果不倒流 ──────────────────────────────────────────────────────


def test_s2_causal_backflow_only_without_time_model():
    plan = base()
    plan["time_events"][1]["chapter"] = 18     # t2 章号晚于它的后果 t3(9)
    result = sc.structure_gate(plan)
    assert "causal_backflow" in _codes(result)
    assert result.checks["S2_causal_order"]["ok"] is False

    # 有 time_model 时 S2 让位（时间题材的「果在因之前」是循环语义）
    plan["time_model"] = {"kind": "branching", "rules": [], "rewinds": []}
    with_time = sc.structure_gate(plan)
    assert with_time.checks["S2_causal_order"] == {"skipped": "covered_by_time"}


# ── S3 环必须被认领（无环不报错）──────────────────────────────────────


def test_s3_orphan_loop_blocks_but_no_loop_is_fine():
    assert "orphan_loop" not in _codes(sc.structure_gate(base()))

    plan = base()
    plan["time_events"][4]["cause"] = ["t6"]   # 构成 t5↔t6 环，第 18 章，无 reveal、无诡计认领
    result = sc.structure_gate(plan)
    assert "orphan_loop" in _codes(result)


def test_s3_loop_claimed_by_reveal_or_trick_is_fine():
    plan = base()
    plan["time_events"][4]["cause"] = ["t6"]         # 环 t5↔t6
    plan["time_events"][5]["kind"] = "reveal"        # 环内有 reveal
    assert "orphan_loop" not in _codes(sc.structure_gate(plan))

    claimed = base()
    claimed["time_events"][4]["cause"] = ["t6"]
    claimed["trick_points"][1]["reveal"] = 18        # trick 认领（plant 7 ≤ 18 ≤ reveal 18）
    assert "orphan_loop" not in _codes(sc.structure_gate(claimed))


# ── S4 诡计公平线索 ────────────────────────────────────────────────────


def test_s4_unfair_trick_when_clue_missing_from_window():
    plan = base()
    plan["trick_points"][0]["fair_clues"] = ["左手的疤", "不存在的线索"]
    result = sc.structure_gate(plan)
    assert _codes(result) == ["unfair_trick"]


def test_s4_requires_plant_before_reveal_and_two_clues():
    flipped = base()
    flipped["trick_points"][0]["plant"] = 9
    flipped["trick_points"][0]["reveal"] = 1
    assert "unfair_trick" in _codes(sc.structure_gate(flipped))

    thin = base()
    thin["trick_points"][0]["fair_clues"] = ["左手的疤"]
    assert "unfair_trick" in _codes(sc.structure_gate(thin))


# ── S5 信息差真实存在 ──────────────────────────────────────────────────


def test_s5_no_deception_when_believed_equals_truth():
    plan = base()
    plan["trick_points"][0]["truth"] = plan["trick_points"][0]["reader_believed"]
    assert "no_deception" in _codes(sc.structure_gate(plan))

    blank = base()
    blank["trick_points"][1]["reader_believed"] = "   "
    assert "no_deception" in _codes(sc.structure_gate(blank))


# ── S6 伏笔与诡计不矛盾 ────────────────────────────────────────────────


def test_s6_contradiction_needs_both_common_run_and_negation():
    plan = base()
    plan["trick_points"][0]["truth"] = "叙述者其实是弟弟本人"
    plan["threads"][0]["question"] = "叙述者其实是弟弟本人吗"
    plan["threads"][0]["answer"] = "弟弟一直在写日记"        # 无否定词 → 不算矛盾
    assert "contradiction" not in _codes(sc.structure_gate(plan))

    plan["threads"][0]["answer"] = "并非弟弟写的"
    assert "contradiction" in _codes(sc.structure_gate(plan))


# ── S7 伏笔全回收 ──────────────────────────────────────────────────────


def test_s7_unresolved_thread_beyond_last_chapter():
    plan = base()
    plan["threads"][0]["resolve"] = 19
    assert "unresolved_thread" in _codes(sc.structure_gate(plan))


def test_s7_needs_one_thread_resolved_in_last_volume():
    plan = base()
    for thread in plan["threads"]:
        thread["resolve"] = 12
    result = sc.structure_gate(plan)
    # 都收在第二卷 → S7 的「至少一条落在末卷」也失败，S9a 首尾呼应同时失守。
    assert set(_codes(result)) == {"unresolved_thread", "no_head_tail_echo"}
    assert result.checks["S7_threads_resolved"]["n"] == 1


# ── S8 末章有收束节点 ──────────────────────────────────────────────────


def test_s8_no_final_payoff_when_last_chapter_lacks_payoff_node():
    plan = base()
    plan["time_events"][5]["kind"] = "echo"
    result = sc.structure_gate(plan)
    assert _codes(result) == ["no_final_payoff"]


def test_s8_skips_when_there_are_no_events():
    plan = base()
    plan["time_events"] = []
    result = sc.structure_gate(plan)
    assert result.checks["S8_final_payoff"] == {"skipped": "无可查的因果节点"}
    assert result.status == "pass"


# ── S9 首尾呼应 + 多线交织 ─────────────────────────────────────────────


def test_s9a_no_head_tail_echo_when_no_thread_spans_first_to_last():
    plan = base()
    # 两条都埋在首卷之外（8 / 9 章），且埋设章仍不同 → 只失守 S9a，不牵连 S9b。
    plan["threads"][0]["plant"] = 8
    plan["threads"][1]["plant"] = 9
    result = sc.structure_gate(plan)
    assert _codes(result) == ["no_head_tail_echo"]


def test_s9b_parallel_line_missing_when_threads_share_plant_or_clue():
    plan = base()
    plan["threads"][1]["plant"] = 1          # 共用埋设章
    result = sc.structure_gate(plan)
    assert _codes(result) == ["parallel_line_missing"]

    shared = base()
    shared["threads"][1]["clue"] = shared["threads"][0]["clue"]
    assert "parallel_line_missing" in _codes(sc.structure_gate(shared))


def test_s9b_is_not_judged_with_a_single_thread():
    plan = base()
    plan["threads"] = [plan["threads"][0]]
    result = sc.structure_gate(plan)
    assert "parallel_line_missing" not in _codes(result)
    assert result.status == "pass"


def test_s9_still_runs_when_time_model_present():
    """S9 与 time_model 无关：时间题材也查（其余 7 条让位）。"""
    plan = base()
    plan["time_model"] = {"kind": "branching", "rules": [], "rewinds": []}
    result = sc.structure_gate(plan)
    assert result.status == "pass"
    assert "skipped" not in result.checks["S9_head_tail_and_lines"]
    for key in sc.COVERED_BY_TIME:
        assert result.checks[key] == {"skipped": "covered_by_time"}

    # 让 S9a 失败 → 即使有 time_model 也 block
    plan["threads"][0]["plant"] = 7
    blocked = sc.structure_gate(plan)
    assert "no_head_tail_echo" in _codes(blocked)
    assert blocked.status == "block"


# ── 稳定契约：codes / 不 import 持久层 ────────────────────────────────


def test_codes_are_stable_and_overlap_time_codes():
    assert len(sc.STRUCTURE_CODES) == 10
    assert len(set(sc.STRUCTURE_CODES)) == 10
    overlap = set(sc.STRUCTURE_CODES) & set(tc.CODES)
    assert overlap == {"dangling_ref", "orphan_loop", "unfair_trick", "no_deception",
                       "contradiction", "unresolved_thread"}
    # 本层新增的 4 个 code 不在时间层里
    assert set(sc.STRUCTURE_CODES) - set(tc.CODES) == {
        "causal_backflow", "no_final_payoff", "no_head_tail_echo", "parallel_line_missing"}


def test_structure_module_does_not_import_db_or_llm():
    source = pathlib.Path(sc.__file__).read_text(encoding="utf-8")
    for banned in ("sqlalchemy", "app.models", "app.llm", "provider", "openai"):
        assert banned not in source, banned


def test_clean_copy_is_not_mutated():
    plan = base()
    snapshot = copy.deepcopy(plan)
    sc.structure_gate(plan)
    assert plan == snapshot
