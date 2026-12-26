# -*- coding: utf-8 -*-
"""上限验收（upgrade2b / T7.5）：大纲引擎能**产出**复杂结构，不只是校验器能判。

两条完整链路（不调真模型）：
  pipeline.run() → story.Plan → validate_limits → structure_gate / time_gate → evaluate_gate

- 用例 A：时间系 24 章 / 3 卷 / 3 层嵌套 fixed_loop / 12 因果节点含环 / 2 非时间诡计 / 伏笔 2 条。
- 用例 B：**非时间**科幻 18 章 / time_model=None / 6 通用因果节点 / 2 诡计 / 2 伏笔
  → `structure_gate.status == "pass"`（**不是 skipped**）、`time_gate.status == "skipped"`。

跑法：pytest tests/test_structure_upper_bound.py -q
"""
from __future__ import annotations

import copy
import json

from app.agents import story_plan_pipeline as pipeline
from app.generation import story_plan as sp
from app.outline_qa import structure_consistency as sc
from app.outline_qa import time_consistency as tc
from app.outline_qa.gate import evaluate_gate

#: 整合 Agent（`run()` 的最后一步）的 system prompt 前缀。
_INTEGRATOR_PREFIX = "你是全书总纲整合 Agent"

# ── 用例 A：时间系 24 章 / 3 层 fixed_loop（ARCH §5.2 逐字字面量）───────────

_TIME_ARCH = {
    "overview": {"premise": "渡口回摆", "synopsis": "他在同一天来过三次。",
                 "ending": "他留下守渡口。"},
    "volumes": [
        {"title": "雨夜", "start": 1, "end": 8, "goal": "上船", "turn": "船开了"},
        {"title": "回摆", "start": 9, "end": 16, "goal": "回到更早", "turn": "旧船票出现"},
        {"title": "落定", "start": 17, "end": 24, "goal": "收束", "turn": "决定留下"},
    ],
    "timeline": [
        {"chapter": 1,  "time": "夜", "cause": "旧信", "event": "雨夜靠岸，抽屉里躺着旧船票", "tension": 2},
        {"chapter": 8,  "time": "夜", "cause": "查票", "event": "褪色印章从票背掉出来", "tension": 3},
        {"chapter": 9,  "time": "夜", "cause": "回摆", "event": "钟声从水下传来", "tension": 3},
        {"chapter": 16, "time": "夜", "cause": "追问", "event": "灰衣人始终站在渡口", "tension": 4},
        {"chapter": 17, "time": "夜", "cause": "再回", "event": "雨又落下来", "tension": 4},
        {"chapter": 24, "time": "晨", "cause": "收束", "event": "铜铃停在窗台，雨夜收束", "tension": 5},
    ],
}
_TIME_CHARS = {"characters": [{"name": "阿澄", "debut": 1, "desire": "回家",
                               "motive": "失约", "flaw": "回避", "change": "承担"}]}
_TIME_RELS = {"relationships": []}
_TIME_THREADS = {"threads": [                       # ThreadDraft 形状
    {"question": "抽屉里的票是谁放的", "plant": 1, "clue": "旧船票",
     "echo_points": [{"chapter": 8, "escalation": "票背有褪色印章"},
                     {"chapter": 16, "escalation": "钟声证实了这点"}],
     "resolve": 24, "answer": "上一轮的他自己", "evidence": ["旧船票"]},
    {"question": "灰衣人是谁", "plant": 9, "clue": "灰衣人",
     "echo_points": [{"chapter": 16, "escalation": "他从不眨眼"}],
     "resolve": 24, "answer": "另一轮的阿澄", "evidence": ["灰衣人"]},
]}
_TIME_STRUCTURE = {
    "time_model": {
        "kind": "fixed_loop",
        "rules": [{"id": "r1", "kind": "carry", "text": "每轮只留知识与记忆，不留物件"}],
        "rewinds": [{"id": "w1", "name": "渡口回摆", "reach": "same_body_only",
                     "cost": "忘掉一个人的名字", "precondition": "手里握着旧船票"}],
    },
    "loop_layers": [
        {"depth": 0, "span_start": 1,  "span_end": 8,  "rounds": 3, "entry": "trigger",
         "exit": "resolve", "carry": "knowledge", "reset": ["item"],
         "exclusive": ["渡口只在雨夜出现"]},
        {"depth": 1, "span_start": 9,  "span_end": 16, "rounds": 4, "entry": "death",
         "exit": "resolve", "carry": "memory", "reset": ["scene"], "exclusive": []},
        {"depth": 2, "span_start": 17, "span_end": 24, "rounds": 5, "entry": "voluntary",
         "exit": "collapse", "carry": "none", "reset": ["memory", "item"], "exclusive": []},
    ],
    "time_events": [
        {"id": "t1",  "chapter": 1,  "layer": 0, "pass_no": 1, "time_label": "雨夜·初",
         "kind": "plant",      "anchored": False, "failed_attempt": False,
         "cause": ["t11"], "effect": ["t2"]},
        {"id": "t2",  "chapter": 4,  "layer": 0, "pass_no": 2, "time_label": "雨夜·再",
         "kind": "echo",       "anchored": False, "failed_attempt": False,
         "cause": ["t1"],  "effect": ["t3"]},
        {"id": "t3",  "chapter": 8,  "layer": 0, "pass_no": 3, "time_label": "夜·入二重",
         "kind": "loop_enter", "anchored": False, "failed_attempt": False,
         "cause": ["t2"],  "effect": ["t4"]},
        {"id": "t4",  "chapter": 9,  "layer": 1, "pass_no": 1, "time_label": "回摆·初",
         "kind": "plant",      "anchored": False, "failed_attempt": False,
         "cause": ["t3"],  "effect": ["t5"]},
        {"id": "t5",  "chapter": 12, "layer": 1, "pass_no": 2, "time_label": "回摆·再",
         "kind": "echo",       "anchored": False, "failed_attempt": False,
         "cause": ["t4"],  "effect": ["t6"]},
        {"id": "t6",  "chapter": 16, "layer": 1, "pass_no": 3, "time_label": "夜·入三重",
         "kind": "loop_enter", "anchored": False, "failed_attempt": False,
         "cause": ["t5"],  "effect": ["t7"]},
        {"id": "t7",  "chapter": 17, "layer": 2, "pass_no": 1, "time_label": "落定前",
         "kind": "plant",      "anchored": False, "failed_attempt": False,
         "cause": ["t6"],  "effect": ["t8"]},
        {"id": "t8",  "chapter": 20, "layer": 2, "pass_no": 2, "time_label": "落定·二",
         "kind": "echo",       "anchored": False, "failed_attempt": False,
         "cause": ["t7"],  "effect": ["t9"]},
        {"id": "t9",  "chapter": 23, "layer": 2, "pass_no": 3, "time_label": "落定·三",
         "kind": "reveal",     "anchored": False, "failed_attempt": False,
         "cause": ["t8"],  "effect": ["t10"]},
        {"id": "t10", "chapter": 24, "layer": 2, "pass_no": 4, "time_label": "落定",
         "kind": "anchor",     "anchored": True,  "failed_attempt": False,
         "cause": ["t9"],  "effect": ["t11"]},
        {"id": "t11", "chapter": 24, "layer": 2, "pass_no": 5, "time_label": "收束",
         "kind": "loop_exit",  "anchored": False, "failed_attempt": False,
         "cause": ["t10"], "effect": ["t12"]},
        {"id": "t12", "chapter": 24, "layer": 2, "pass_no": 6, "time_label": "徒劳",
         "kind": "echo",       "anchored": False, "failed_attempt": True,
         "cause": ["t11"], "effect": ["t10"]},
    ],
    "trick_points": [
        {"id": "k1", "kind": "unreliable", "plant": 1, "reveal": 8,
         "fair_clues": ["旧船票", "褪色印章"], "reader_believed": "船票是别人塞给他的",
         "truth": "船票是他上一轮自己放的", "layer": 0},
        {"id": "k2", "kind": "dual_pov", "plant": 9, "reveal": 16,
         "fair_clues": ["钟声", "灰衣人"], "reader_believed": "阿澄一直是一个人",
         "truth": "灰衣人是另一轮的阿澄", "layer": 1},
    ],
}

# ── 用例 B：非时间科幻 18 章（ARCH §5.3 逐字字面量）───────────────────────

_SCI_ARCH = {
    "overview": {"premise": "两个人写一本日记", "synopsis": "叙述者到底是谁。",
                 "ending": "他承认自己是弟弟。"},
    "volumes": [
        {"title": "码头", "start": 1,  "end": 6,  "goal": "等人", "turn": "船没来"},
        {"title": "缺页", "start": 7,  "end": 12, "goal": "查日记", "turn": "整章被撕"},
        {"title": "对不上", "start": 13, "end": 18, "goal": "对时间", "turn": "他承认了"},
    ],
    "timeline": [
        {"chapter": 1,  "time": "晨", "cause": "约",
         "event": "哥哥在码头等他，左手的疤很显眼", "tension": 2},
        {"chapter": 9,  "time": "午", "cause": "翻",
         "event": "日记本缺页了，缺的正是那一天", "tension": 3},
        {"chapter": 16, "time": "夜", "cause": "问",
         "event": "药瓶和医生的话对不上", "tension": 4},
        {"chapter": 18, "time": "晨", "cause": "认",
         "event": "他终于承认自己是谁，走出舱门", "tension": 5},
    ],
}
_SCI_THREADS = {"threads": [
    {"question": "左手的疤是谁的", "plant": 1, "clue": "左手的疤",
     "echo_points": [{"chapter": 9, "escalation": "缺页的日记"}],
     "resolve": 18, "answer": "弟弟一直在写日记", "evidence": ["左手的疤"]},
    {"question": "那天他到底在不在", "plant": 7, "clue": "药瓶",
     "echo_points": [{"chapter": 16, "escalation": "医生的话"}],
     "resolve": 18, "answer": "那天他在昏迷", "evidence": ["药瓶"]},
]}
_SCI_STRUCTURE = {
    "time_model": None,
    "loop_layers": [],
    "time_events": [
        {"id": "t1", "chapter": 1,  "kind": "plant",   "time_label": "码头等待",
         "cause": [],    "effect": ["t2"]},
        {"id": "t2", "chapter": 4,  "kind": "echo",    "time_label": "第二次等",
         "cause": ["t1"], "effect": ["t3"]},
        {"id": "t3", "chapter": 9,  "kind": "reveal",  "time_label": "日记缺页",
         "cause": ["t2"], "effect": ["t4"]},
        {"id": "t4", "chapter": 13, "kind": "echo",    "time_label": "对时间",
         "cause": ["t3"], "effect": ["t5"]},
        {"id": "t5", "chapter": 16, "kind": "echo",    "time_label": "药瓶",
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
_SCI_CHARS = copy.deepcopy(_TIME_CHARS)
_SCI_RELS = {"relationships": []}


class _StubProvider:
    """按 system prompt 前缀分发的桩 provider。顺序无关，可断言哪个阶段真的被调过。"""

    def __init__(self, by_prefix: list[tuple[str, dict]]):
        # 前缀从长到短，避免短前缀遮住长前缀
        self._by_prefix = sorted(by_prefix, key=lambda item: -len(item[0]))
        self.calls: list[str] = []

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls.append(system)
        for prefix, payload in self._by_prefix:
            if system.startswith(prefix):
                return json.dumps(payload, ensure_ascii=False)
        # 所有 reviewer / 章纲审读默认空 findings
        return json.dumps({"findings": []}, ensure_ascii=False)


def _run_pipeline(monkeypatch, provider, chapters: int):
    monkeypatch.setattr(
        pipeline, "_expand_chapters",
        lambda *_: [f"第{i}章《章{i}》：第{i}段摘要" for i in range(1, chapters + 1)])
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))
    result, artifacts = pipeline.run(
        provider, {"project": object()}, {}, lambda *_: None)
    return result, artifacts


def _assert_plan_passes_every_gate(plan_raw: dict, *, chapters: int, with_time: bool):
    sp.Plan.model_validate(plan_raw)                        # 1) Plan 反序列化
    assert sp.validate_limits(plan_raw) == []               # 2) 14 项上限

    sres = sc.structure_gate(plan_raw)                      # 3) 通用结构层
    assert sres.status == "pass", [(v.code, v.message) for v in sres.violations]
    assert set(sres.checks) == {
        "S1_reference", "S2_causal_order", "S3_loop_claim", "S4_fair_clues",
        "S5_deception", "S6_contradiction", "S7_threads_resolved",
        "S8_final_payoff", "S9_head_tail_and_lines"}

    tres = tc.time_gate(plan_raw)                           # 4) 时间层（有才跑）
    if with_time:
        assert tres.status == "pass", [(v.code, v.message) for v in tres.violations]
        assert len(tres.checks) == 14
    else:
        assert tres.status == "skipped" and tres.violations == ()

    # 5) 端到端：outline-qa 的 gate（plan 非 None → 两层都进 checks）
    g = evaluate_gate(
        [f"第{i}章《第{i}幕》：第{i}段摘要，各不相同{i}" for i in range(1, chapters + 1)],
        plan_raw["timeline"], plan_raw["characters"], plan=plan_raw)
    assert "structure" in g.checks
    assert g.checks["structure"]["status"] == "pass"
    assert g.checks["structure"].get("violations", []) == []
    for code in sc.STRUCTURE_CODES:
        assert not any(f"[{code}]" in item for item in g.blocking), (code, g.blocking)
    if with_time:
        assert g.checks["time"]["status"] == "pass"
        assert g.checks["time"].get("violations", []) == []
    else:
        assert g.checks["time"]["status"] == "skipped"
    return g


# ── 用例 A：时间系（上限）───────────────────────────────────────────────


def test_time_heavy_outline_is_produced_end_to_end(monkeypatch):
    provider = _StubProvider([
        (pipeline._ARCHITECT, _TIME_ARCH),
        (pipeline._CHARACTER, _TIME_CHARS),
        (pipeline._RELATIONSHIPS, _TIME_RELS),
        (pipeline._THREADS, _TIME_THREADS),
        (pipeline._STRUCTURE, _TIME_STRUCTURE),
        (_INTEGRATOR_PREFIX, {"answer": "骨架保留", "memo": "保留未决项", "patch": {}}),
    ])
    result, artifacts = _run_pipeline(monkeypatch, provider, 24)
    plan = result["plan"]

    # 3 层循环 / 12 因果节点 / 2 诡计 / 2 伏笔 都出自 `time` 阶段产物
    assert any(call.startswith(pipeline._STRUCTURE) for call in provider.calls)
    assert [layer["depth"] for layer in plan["loop_layers"]] == [0, 1, 2]
    assert [layer["rounds"] for layer in plan["loop_layers"]] == [3, 4, 5]
    assert len(plan["time_events"]) == 12
    assert any(e.get("failed_attempt") for e in plan["time_events"])
    assert {k["kind"] for k in plan["trick_points"]} == {"unreliable", "dual_pov"}
    assert len(plan["threads"]) == 2
    # 是真数据（pipeline 产出后落进 artifacts），不是手写的
    assert len(artifacts["time"]["loop_layers"]) == 3
    assert len(artifacts["time"]["time_events"]) == 12
    assert plan["time_model"]["kind"] == "fixed_loop"

    g = _assert_plan_passes_every_gate(plan, chapters=24, with_time=True)
    assert g.checks["time"]["status"] == "pass"
    # 时间层 14 条一条不多一条不少
    assert len(g.checks["time"]["checks"]) == 14


# ── 用例 B：非时间科幻（通用性）──────────────────────────────────────────


def test_generic_sci_fi_outline_passes_structure_layer(monkeypatch):
    provider = _StubProvider([
        (pipeline._ARCHITECT, _SCI_ARCH),
        (pipeline._CHARACTER, _SCI_CHARS),
        (pipeline._RELATIONSHIPS, _SCI_RELS),
        (pipeline._THREADS, _SCI_THREADS),
        (pipeline._STRUCTURE, _SCI_STRUCTURE),
        (_INTEGRATOR_PREFIX, {"answer": "骨架保留", "memo": "保留未决项", "patch": {}}),
    ])
    result, artifacts = _run_pipeline(monkeypatch, provider, 18)
    plan = result["plan"]

    assert any(call.startswith(pipeline._STRUCTURE) for call in provider.calls)
    assert plan["time_model"] is None
    assert plan["loop_layers"] == []
    assert len(plan["time_events"]) == 6
    # 非时间题材的节点只写五键 + 摘要：layer / pass_no 退化到默认值
    assert all(e["layer"] == 0 and e["pass_no"] == 1 for e in plan["time_events"])
    # 而诡计点照样产出（不是时间题材也能有叙述者身份 / 不可靠叙述）
    assert {k["kind"] for k in plan["trick_points"]} == {"narrator_identity", "unreliable"}
    assert len(artifacts["time"]["time_events"]) == 6

    g = _assert_plan_passes_every_gate(plan, chapters=18, with_time=False)
    # 关键：通用层**真的跑了**（不是 skipped），时间层 skipped
    assert g.checks["structure"]["status"] == "pass"
    assert g.checks["structure"]["checks"]["S1_reference"]["ok"] is True
    assert g.checks["structure"]["checks"]["S2_causal_order"]["ok"] is True
    assert g.checks["structure"]["checks"]["S8_final_payoff"]["ok"] is True
    assert g.checks["time"]["status"] == "skipped"


def test_non_time_nodes_need_only_five_keys(monkeypatch):
    """§1.2 的 schema 放宽真的可用：只写 id/chapter/kind/cause/effect 也能过。"""
    minimal = copy.deepcopy(_SCI_STRUCTURE)
    minimal["time_events"] = [
        {"id": e["id"], "chapter": e["chapter"], "kind": e["kind"],
         "cause": e["cause"], "effect": e["effect"]}
        for e in minimal["time_events"]
    ]
    provider = _StubProvider([
        (pipeline._ARCHITECT, _SCI_ARCH),
        (pipeline._CHARACTER, _SCI_CHARS),
        (pipeline._RELATIONSHIPS, _SCI_RELS),
        (pipeline._THREADS, _SCI_THREADS),
        (pipeline._STRUCTURE, minimal),
        (_INTEGRATOR_PREFIX, {"answer": "骨架保留", "memo": "保留未决项", "patch": {}}),
    ])
    result, _ = _run_pipeline(monkeypatch, provider, 18)
    plan = result["plan"]
    assert all(e["time_label"] == "" for e in plan["time_events"])
    assert sc.structure_gate(plan).status == "pass"
    assert tc.time_gate(plan).status == "skipped"
