# -*- coding: utf-8 -*-
"""U-E 时间题材：C1–C14（time_consistency）+ 14 项上限（validate_limits）。

跑法：pytest tests/test_time_consistency.py -q
"""
from __future__ import annotations

import copy
import pathlib

import pytest

from app.outline_qa import time_consistency as tc
from app.outline_qa.gate import evaluate_gate
from app.generation import story_plan as sp


def _event(eid, chapter, layer, kind, *, cause=None, effect=None,
           anchored=False, label=None, pass_no=1):
    return {"id": eid, "chapter": chapter, "layer": layer, "pass_no": pass_no,
            "time_label": label or f"{eid}时刻", "kind": kind, "anchored": anchored,
            "cause": list(cause or []), "effect": list(effect or [])}


def sample_plan() -> dict:
    """干净样本：3 层循环 / 10 个时间节点 / 2 个诡计点 / 2 条伏笔。"""
    return {
        "overview": {"premise": "回港", "synopsis": "回到那一天", "ending": "留在岸上"},
        "volumes": [
            {"title": "去", "start": 1, "end": 6, "goal": "上船", "turn": "船开了"},
            {"title": "回", "start": 7, "end": 12, "goal": "回溯", "turn": "旧船票出现"},
            {"title": "留", "start": 13, "end": 18, "goal": "收束", "turn": "决定留下"},
        ],
        "timeline": [
            {"chapter": 1, "time": "夜", "cause": "回家", "event": "他上了船", "tension": 2},
            {"chapter": 6, "time": "夜", "cause": "风起", "event": "船靠岸", "tension": 3},
            {"chapter": 7, "time": "夜", "cause": "重来", "event": "旧船票出现在抽屉里", "tension": 3},
            {"chapter": 12, "time": "夜", "cause": "查票", "event": "码头钟响了三下", "tension": 4},
            {"chapter": 13, "time": "夜", "cause": "再回", "event": "铜铃在雨夜响起", "tension": 4},
            {"chapter": 18, "time": "晨", "cause": "收束", "event": "雨夜过去，铜铃停在窗台", "tension": 5},
        ],
        "characters": [{"name": "阿澄", "debut": 1, "desire": "回家", "motive": "失约",
                        "flaw": "回避", "change": "承担"}],
        "relationships": [],
        "threads": [
            {"question": "谁拿走了船票", "plant": 1, "clue": "旧船票", "echo": 7,
             "escalation": "票还在", "resolve": 18, "answer": "老周放的",
             "evidence": ["旧船票"]},
            {"question": "钟为什么响", "plant": 12, "clue": "码头钟", "echo": 13,
             "escalation": "又响", "resolve": 18, "answer": "潮水撞的",
             "evidence": ["码头钟"]},
        ],
        "time_model": {"kind": "branching", "rules": [], "rewinds": []},
        "loop_layers": [
            {"depth": 0, "span_start": 1, "span_end": 6, "rounds": 3, "entry": "trigger",
             "exit": "resolve", "carry": "none", "reset": ["memory"], "exclusive": []},
            {"depth": 1, "span_start": 7, "span_end": 12, "rounds": 4, "entry": "death",
             "exit": "resolve", "carry": "knowledge", "reset": ["item"], "exclusive": []},
            {"depth": 2, "span_start": 13, "span_end": 18, "rounds": 5, "entry": "voluntary",
             "exit": "resolve", "carry": "memory", "reset": ["scene"], "exclusive": []},
        ],
        "time_events": [
            _event("t1", 1, 0, "plant", cause=["t4"], effect=["t2"]),
            _event("t2", 6, 0, "echo", cause=["t1"], effect=["t3"]),
            _event("t3", 7, 1, "loop_enter", cause=["t2", "t8"], effect=["t4"]),
            _event("t4", 12, 1, "reveal", cause=["t3"], effect=["t5", "t10"]),
            _event("t5", 13, 2, "loop_enter", cause=["t4"], effect=["t6"]),
            _event("t6", 15, 2, "anchor", cause=["t5"], effect=["t7"], anchored=True),
            _event("t7", 18, 2, "reveal", cause=["t6"], effect=["t8"]),
            _event("t8", 18, 2, "loop_exit", cause=["t7"]),
            _event("t10", 18, 2, "anchor", cause=["t10_prev"] if False else ["t4"], anchored=True),
        ],
        "trick_points": [
            {"id": "k1", "kind": "narrator_identity", "plant": 7, "reveal": 12,
             "fair_clues": ["旧船票", "码头钟"], "reader_believed": "他一直在船上",
             "truth": "他早就下船了", "layer": 1},
            {"id": "k2", "kind": "time_displacement", "plant": 13, "reveal": 18,
             "fair_clues": ["铜铃", "雨夜"], "reader_believed": "时间是顺的",
             "truth": "时间被折了一段", "layer": 2},
        ],
    }


def codes(result) -> set[str]:
    return {item.code for item in result.violations}


# ── VE5 / VE2：干净样本通过 + code 稳定枚举 ───────────────────────────────


def test_clean_sample_passes_and_codes_are_stable():
    plan = sample_plan()
    result = tc.time_gate(plan)
    assert result.status == "pass", [(v.code, v.message) for v in result.violations]
    assert result.violations == ()
    assert codes(result) <= set(tc.CODES)
    assert sp.validate_limits(plan) == []


def test_plan_without_time_model_is_skipped_not_failed():
    """VE4：老 Plan（无 time_model）→ skipped，**不是** fail。"""
    old = {k: v for k, v in sample_plan().items()
           if k not in ("time_model", "loop_layers", "time_events", "trick_points")}
    assert tc.time_gate(old).status == "skipped"
    assert tc.time_gate(None).status == "skipped"
    assert tc.time_gate(old).violations == ()


def test_gate_pass_without_plan_is_unchanged():
    """VE4：`evaluate_gate(plan=None)` 走原路径（与不传 plan 完全一致）。"""
    outline = ["第1章《起》：上船", "第2章《承》：靠岸"]
    timeline = [{"chapter": 1, "event": "上船"}, {"chapter": 2, "event": "靠岸"}]
    plain = evaluate_gate(outline, timeline, [])
    with_plan = evaluate_gate(outline, timeline, [], plan=None)
    assert plain.to_dict() == with_plan.to_dict()
    assert "time" not in plain.to_dict()["checks"]


def test_gate_records_skipped_for_old_plan_and_blocks_for_broken_time():
    outline = ["第1章《起》：上船", "第2章《承》：靠岸"]
    timeline = [{"chapter": 1, "event": "上船"}, {"chapter": 2, "event": "靠岸"}]
    old = {k: v for k, v in sample_plan().items()
           if k not in ("time_model", "loop_layers", "time_events", "trick_points")}
    skipped = evaluate_gate(outline, timeline, [], plan=old)
    assert skipped.to_dict()["checks"]["time"]["status"] == "skipped"

    broken = sample_plan()
    broken["time_events"] = [dict(e, cause=["不存在的id"]) if e["id"] == "t1" else e
                             for e in broken["time_events"]]
    blocked = evaluate_gate(outline, timeline, [], plan=broken)
    assert blocked.status == "block"
    assert blocked.to_dict()["checks"]["time"]["status"] == "block"
    assert any("[dangling_ref]" in item for item in blocked.blocking)


# ── VE1：每条条件都有 正例（通过）+ 反例（命中 code） ─────────────────────


def _drop_anchored(plan):
    for event in plan["time_events"]:
        if event["chapter"] == 18:
            event["anchored"] = False


def _drop_final_reveal(plan):
    for event in plan["time_events"]:
        if event["chapter"] == 18 and event["kind"] in ("reveal", "loop_exit"):
            event["kind"] = "echo"


def _break_cycle(plan):
    plan["time_events"] = [_event("t1", 1, 0, "plant"),
                           _event("t2", 18, 0, "reveal", cause=["t1"])]


def _merge_layers(plan):
    plan["loop_layers"].pop()


def _dup_pass(plan):
    plan["time_events"].append(
        _event("t11", 6, 0, "echo", cause=["t2"], label="t2时刻"))


def _same_plant_reveal(plan):
    plan["trick_points"][0].update(plant=12, reveal=12)


def _zero_deception(plan):
    plan["trick_points"][0].update(reader_believed="他早就下船了")


def _late_resolve(plan):
    plan["threads"][0].update(resolve=20)


def _carry_in_reset(plan):
    plan["loop_layers"][1].update(reset=["knowledge"])


def _dangling(plan):
    plan["time_events"].append(_event("t99", 18, 2, "echo", cause=["ghost"]))


@pytest.mark.parametrize("mutate, expected", [
    (_dangling, "dangling_ref"),          # C1 悬空引用
    (_merge_layers, "layer_gap"),         # C2 层断层
    (_break_cycle, "no_loop"),            # C3 无环
    (_carry_in_reset, "carry_reset_conflict"),   # C6 carry/reset 相交
    (_dup_pass, "pass_identical"),        # C8 每轮重复
    (_same_plant_reveal, "unfair_trick"),  # C9 plant >= reveal
    (_zero_deception, "no_deception"),    # C10 信息差为零
    (_late_resolve, "unresolved_thread"),  # C12 伏笔晚于末章回收
    (_drop_anchored, "no_final_anchor"),  # C13 末章缺 anchor
    (_drop_final_reveal, "loop_not_closed"),  # C14 末章缺 reveal / loop_exit
])
def test_each_condition_reports_its_code(mutate, expected):
    plan = copy.deepcopy(sample_plan())
    mutate(plan)
    result = tc.time_gate(plan)
    assert expected in codes(result), (expected, [(v.code, v.message) for v in result.violations])
    assert result.status == "block"


def test_fixed_loop_requires_a_failed_attempt():
    """C4：fixed_loop 的 anchor 必须有「注定失败的企图」指向它。"""
    plan = copy.deepcopy(sample_plan())
    plan["time_model"]["kind"] = "fixed_loop"
    result = tc.time_gate(plan)
    assert "fixed_loop_without_tension" in codes(result)

    # 给两个 anchored 的 anchor 各补一个「注定失败的企图」
    for eid, anchor_id, chapter in (("t12", "t6", 15), ("t13", "t10", 18)):
        extra = _event(eid, chapter, 2, "echo", effect=[anchor_id])
        extra["failed_attempt"] = True
        plan["time_events"].append(extra)
    again = tc.time_gate(plan)
    assert "fixed_loop_without_tension" not in codes(again)


def test_fixed_loop_rejects_escape_exit():
    plan = copy.deepcopy(sample_plan())
    plan["time_model"]["kind"] = "fixed_loop"
    plan["loop_layers"][0]["exit"] = "escape"
    assert "model_conflict" in codes(tc.time_gate(plan))


def test_same_body_only_rewind_rejects_pre_debut_events():
    plan = copy.deepcopy(sample_plan())
    plan["time_model"]["rewinds"] = [
        {"id": "w1", "name": "回魂", "reach": "same_body_only",
         "cost": "折寿", "precondition": "濒死"}]
    plan["characters"][0]["debut"] = 5
    assert "reach_violation" in codes(tc.time_gate(plan))


def test_trick_clue_must_appear_in_the_window():
    plan = copy.deepcopy(sample_plan())
    plan["trick_points"][0]["fair_clues"] = ["旧船票", "查无此物"]
    assert "unfair_trick" in codes(tc.time_gate(plan))


def test_bootstrap_contradicting_a_trick_is_flagged():
    plan = copy.deepcopy(sample_plan())
    plan["trick_points"][0]["truth"] = "他早就下船了根本没上过那条船"
    plan["threads"].append({
        "question": "他早就下船了根本没上过那条船吗", "plant": 1, "clue": "船票",
        "echo": 7, "escalation": "票根", "resolve": 18,
        "answer": "并非他早就下船了根本没上过那条船", "evidence": ["船票"]})
    assert "contradiction" in codes(tc.time_gate(plan))


# ── VE3：validate_limits 的 5 类超限 ──────────────────────────────────────


def test_validate_limits_reports_five_codes():
    plan = sample_plan()
    plan["loop_layers"] = [
        dict(plan["loop_layers"][0], depth=i, rounds=13) for i in range(5)]
    plan["time_events"] = [_event(f"t{i}", 1, 0, "plant") for i in range(1, 122)]
    plan["time_events"][0]["cause"] = ["a", "b", "c", "d", "e"]
    plan["trick_points"] = [dict(plan["trick_points"][0], id=f"k{i}") for i in range(1, 7)]
    found = {item.code for item in sp.validate_limits(plan)}
    assert {"too_many_loop_layers", "rounds_over_limit", "too_many_time_events",
            "edges_over_limit", "too_many_trick_points"} <= found


def test_validate_limits_reports_bad_span_and_duplicates():
    plan = sample_plan()
    plan["loop_layers"][0]["span_start"] = 9
    plan["time_events"][1]["id"] = "t1"
    found = {item.code for item in sp.validate_limits(plan)}
    assert {"bad_span", "duplicate_id"} <= found


def test_validate_limits_never_truncates():
    """超限只报违规，不改数据（不静默截断）。"""
    plan = sample_plan()
    plan["time_events"] = [_event(f"t{i}", 1, 0, "plant") for i in range(1, 130)]
    before = len(plan["time_events"])
    sp.validate_limits(plan)
    assert len(plan["time_events"]) == before


# ── 源码级（VE6） + 模型默认值（UE7） ────────────────────────────────────


def test_time_consistency_has_no_db_or_llm_imports():
    source = pathlib.Path(tc.__file__).read_text(encoding="utf-8")
    for word in ("sqlalchemy", "provider", "llm"):
        assert word not in source


def test_old_plan_json_still_validates():
    """UE7：老大纲 JSON（无时间结构）→ Plan 仍能反序列化（字段有默认值）。"""
    legacy = {k: v for k, v in sample_plan().items()
              if k not in ("time_model", "loop_layers", "time_events", "trick_points")}
    plan = sp.Plan.model_validate(legacy)
    assert plan.time_model is None
    assert plan.loop_layers == [] and plan.time_events == [] and plan.trick_points == []
    assert sp.PATCH_SECTIONS == ("overview", "volumes", "timeline", "characters",
                                 "relationships", "threads")
