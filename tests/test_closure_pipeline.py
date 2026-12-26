# -*- coding: utf-8 -*-
"""closure v2 的 pipeline 接线测试：严格 v2 生成/校验/拒绝/重试/写章投影 + legacy 不变。"""
from __future__ import annotations

import copy
import json
from unittest.mock import Mock

import pytest
from app.agents import story_plan_pipeline as pipeline
from app.generation import story_plan as story
from app.outline_qa import closure_consistency as cc
from app.outline_qa.gate import evaluate_gate

from test_closure_consistency import TRUTH_K1, TRUTH_K2, general_fixture, time_fixture

_INTEGRATOR_PREFIX = "你是全书总纲整合 Agent"


class StubProvider:
    """按 system prompt 前缀分发；未匹配的审查/章纲审读调用返回空 findings。"""

    def __init__(self, by_prefix: list[tuple[str, dict]]):
        self._by_prefix = sorted(by_prefix, key=lambda item: -len(item[0]))
        self.calls: list[str] = []

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls.append(system)
        for prefix, payload in self._by_prefix:
            if system.startswith(prefix):
                return json.dumps(payload, ensure_ascii=False)
        return json.dumps({"findings": []}, ensure_ascii=False)


def _arch(plan):
    return {key: copy.deepcopy(plan[key]) for key in ("overview", "volumes", "timeline")}


def _threads_draft(plan):
    return {"threads": [
        {key: copy.deepcopy(thread[key])
         for key in ("question", "plant", "clue", "echo_points", "resolve", "answer", "evidence")}
        for thread in plan["threads"]
    ]}


def _payloads(plan):
    time_payload = {key: copy.deepcopy(plan[key]) for key in
                    ("time_model", "loop_layers", "time_events", "trick_points")
                    if key in plan}
    if "closure" in plan:
        time_payload["closure"] = copy.deepcopy(plan["closure"])
    return {
        "architecture": _arch(plan),
        "characters": {"characters": copy.deepcopy(plan["characters"])},
        "relationships": {"relationships": copy.deepcopy(plan["relationships"])},
        "threads": _threads_draft(plan),
        "time": time_payload,
    }


def _provider_for(plan, *, time=None, integrator_patch=None):
    payloads = _payloads(plan)
    if time is not None:
        payloads["time"] = time
    return StubProvider([
        (pipeline._ARCHITECT, payloads["architecture"]),
        (pipeline._CHARACTER, payloads["characters"]),
        (pipeline._RELATIONSHIPS, payloads["relationships"]),
        (pipeline._THREADS, payloads["threads"]),
        (pipeline._STRUCTURE, payloads["time"]),
        (_INTEGRATOR_PREFIX, {"answer": "保留骨架", "memo": "保留未决项",
                              "patch": integrator_patch or {}}),
    ])


def _artifacts_from_plan(plan, *, with_integrated=True):
    payloads = _payloads(plan)
    artifacts = {
        "architecture": payloads["architecture"],
        "characters": payloads["characters"],
        "relationships": payloads["relationships"],
        "threads": {"threads": copy.deepcopy(plan["threads"])},
        "time": payloads["time"],
    }
    for role in pipeline._REVIEWERS:
        artifacts[role] = {"findings": []}
    if with_integrated:
        artifacts["integrated"] = {"answer": "保留骨架", "memo": "保留未决项",
                                   "plan": copy.deepcopy(plan)}
    return artifacts


def _run(monkeypatch, provider, context=None):
    monkeypatch.setattr(pipeline, "_expand_chapters",
                        lambda *_: [f"第{i}章《渡口{i}》：第{i}段摘要" for i in range(1, 13)])
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))
    return pipeline.run(provider, {"project": object(), **(context or {})}, {}, lambda *_: None)


# ── v2 合法链路 ─────────────────────────────────────────────────────────────


def test_v2_legal_plan_passes_full_pipeline_and_gate(monkeypatch):
    plan = time_fixture()
    provider = _provider_for(plan)
    result, artifacts = _run(monkeypatch, provider, {"protocol_version": 2})
    out = result["plan"]
    assert out["closure"]["version"] == 2
    assert out["closure"]["theory"]["model_kind"] == "branching"
    assert artifacts["time"]["closure"]["ending"]["final_event"] == "t14"
    assert artifacts["assembled"]["closure"] == out["closure"]
    assert any(call.startswith(pipeline._STRUCTURE) for call in provider.calls)
    assert any("closure" in call for call in provider.calls if call.startswith(pipeline._STRUCTURE))

    gate = evaluate_gate(
        [f"第{i}章《渡口{i}》：第{i}段摘要，各不相同{i}" for i in range(1, 13)],
        out["timeline"], out["characters"], plan=out)
    assert gate.checks["closure"]["status"] == "pass", gate.checks["closure"]
    assert gate.checks["structure"]["status"] == "pass"
    assert gate.checks["time"]["status"] == "pass"


def test_v2_closure_v2_flag_is_equivalent_to_protocol_version(monkeypatch):
    plan = time_fixture()
    provider = _provider_for(plan)
    result, artifacts = _run(monkeypatch, provider, {"closure_v2": True})
    assert result["plan"]["closure"]["version"] == 2
    assert artifacts["time"]["closure"]["profile"] == "time"


def test_general_closure_via_pipeline_passes_without_time_model(monkeypatch):
    plan = general_fixture()
    # general fixture 的 time_model 为 None；_payloads 中 time 字段仍完整。
    provider = _provider_for(plan)
    result, artifacts = _run(monkeypatch, provider, {"protocol_version": 2})
    out = result["plan"]
    assert out["time_model"] is None
    assert out["closure"]["profile"] == "general"
    assert out["loop_layers"] == [] and out["closure"]["rounds"] == []
    gate = evaluate_gate(
        [f"第{i}章《旧钟{i}》：第{i}段摘要，各不相同{i}" for i in range(1, 7)],
        out["timeline"], out["characters"], plan=out)
    assert gate.checks["closure"]["status"] == "pass", gate.checks["closure"]


# ── v2 拒绝：缺失 closure / block / 整合损坏 / 复用坏 integrated ─────────────


def test_v2_time_stage_missing_closure_is_retried_and_rejected(monkeypatch):
    plan = time_fixture()
    bad_time = {key: copy.deepcopy(plan[key]) for key in
                ("time_model", "loop_layers", "time_events", "trick_points")}
    bad_time["closure"] = None
    provider = _provider_for(plan, time=bad_time)
    with pytest.raises(pipeline.PlanningError) as excinfo:
        _run(monkeypatch, provider, {"protocol_version": 2})
    assert "闭合协议" in str(excinfo.value) or "closure" in str(excinfo.value)
    assert sum(call.startswith(pipeline._STRUCTURE) for call in provider.calls) == 3


def test_v2_time_stage_blocked_closure_is_retried_and_rejected(monkeypatch):
    plan = time_fixture()
    bad_time = _payloads(plan)["time"]
    bad_time["closure"]["grants"].append({
        "id": "g_early", "holder": "reader", "fact": "tf_returns",
        "event": "t5", "chapter": 5,
    })
    provider = _provider_for(plan, time=bad_time)
    with pytest.raises(pipeline.PlanningError):
        _run(monkeypatch, provider, {"protocol_version": 2})
    assert sum(call.startswith(pipeline._STRUCTURE) for call in provider.calls) == 3


def test_v2_time_stage_budget_overflow_is_rejected(monkeypatch):
    plan = time_fixture()
    bad_time = _payloads(plan)["time"]
    bad_time["closure"]["facts"] = [
        {"id": f"extra_{i}", "kind": "world", "initial": False}
        for i in range(cc.CLOSURE_FACTS_MAX + 1)
    ]
    provider = _provider_for(plan, time=bad_time)
    with pytest.raises(pipeline.PlanningError):
        _run(monkeypatch, provider, {"protocol_version": 2})
    assert sum(call.startswith(pipeline._STRUCTURE) for call in provider.calls) == 3


def test_v2_tampered_integrated_artifact_is_rejected_not_returned(monkeypatch):
    plan = time_fixture()
    bad_plan = copy.deepcopy(plan)
    bad_plan["closure"]["grants"].append({
        "id": "g_early", "holder": "reader", "fact": "tf_returns",
        "event": "t5", "chapter": 5,
    })
    artifacts = _artifacts_from_plan(plan, with_integrated=False)
    artifacts["integrated"] = {"answer": "保留骨架", "memo": "保留未决项", "plan": bad_plan}
    provider = Mock()
    with pytest.raises(pipeline.PlanningError) as excinfo:
        pipeline.run(provider, {"project": object(), "protocol_version": 2},
                     artifacts, lambda *_: None)
    assert "early_truth_knowledge" in str(excinfo.value)
    provider.chat.assert_not_called()


def test_v2_integrator_breaking_closure_is_retried_then_rejected(monkeypatch):
    plan = time_fixture()
    # 整合器用 patch 把 timeline 第 2 章改掉 → 线索 quote 不再在 timeline 中
    provider = _provider_for(plan, integrator_patch={
        "timeline.1.event": "阿澄在灯下看见空白的旧船票",
    })
    with pytest.raises(pipeline.PlanningError):
        _run(monkeypatch, provider, {"protocol_version": 2})
    assert sum(call.startswith(_INTEGRATOR_PREFIX) for call in provider.calls) == 3
    # 整条链路没有返回任何候选
    assert not any(call.startswith("分章") for call in provider.calls)


def test_v2_resume_without_closure_reruns_time_stage(monkeypatch):
    plan = time_fixture()
    artifacts = _artifacts_from_plan(plan, with_integrated=False)
    artifacts["time"] = {key: artifacts["time"][key] for key in
                         ("time_model", "loop_layers", "time_events", "trick_points")}
    monkeypatch.setattr(pipeline, "_expand_chapters",
                        lambda *_: [f"第{i}章《渡口{i}》：第{i}段摘要" for i in range(1, 13)])
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))
    provider = _provider_for(plan)
    result, saved = pipeline.run(
        provider, {"project": object(), "protocol_version": 2},
        artifacts, lambda *_: None)
    assert result["plan"]["closure"]["version"] == 2
    assert any(call.startswith(pipeline._STRUCTURE) for call in provider.calls)
    assert saved["time"]["closure"]["ending"]["cutoff_chapter"] == 12


def test_v2_integrator_cannot_patch_closure_section(monkeypatch):
    # closure 不在 _ALL_SECTIONS（旧六段不变）；整合器越权路径被拒。
    plan = time_fixture()
    provider = _provider_for(plan, integrator_patch={"closure.ending.final_event": "t9"})
    with pytest.raises(pipeline.PlanningError):
        _run(monkeypatch, provider, {"protocol_version": 2})
    assert sum(call.startswith(_INTEGRATOR_PREFIX) for call in provider.calls) == 3


# ── legacy 行为不变 ─────────────────────────────────────────────────────────


def test_legacy_phase_does_not_call_closure_gate_even_with_broken_time(monkeypatch):
    plan = time_fixture()
    payload = {key: plan[key] for key in
               ("time_model", "loop_layers", "time_events", "trick_points")}

    def forbidden(*args, **kwargs):
        raise AssertionError("legacy time stage must not call closure_gate")

    monkeypatch.setattr(cc, "closure_gate", forbidden)
    provider = StubProvider([(pipeline._STRUCTURE, payload)])
    context = {
        "全书骨架": _arch(plan),
        "人物卡": {"characters": plan["characters"]},
        "人物关系": {"relationships": plan["relationships"]},
        "伏笔": {"threads": payload["threads"] if "threads" in payload else plan["threads"]},
    }
    result = pipeline._phase(provider, context, "time")
    assert result["closure"] is None
    assert sum(call.startswith(pipeline._STRUCTURE) for call in provider.calls) == 1


def test_v2_phase_accepts_closure_v2_flag_directly(monkeypatch):
    plan = time_fixture()
    payload = _payloads(plan)["time"]
    provider = StubProvider([(pipeline._STRUCTURE, payload)])
    context = {
        "closure_v2": True,
        "全书骨架": _arch(plan),
        "人物卡": {"characters": plan["characters"]},
        "人物关系": {"relationships": plan["relationships"]},
        "伏笔": {"threads": plan["threads"]},
    }
    result = pipeline._phase(provider, context, "time")
    assert result["closure"]["version"] == 2
    assert sum(call.startswith(pipeline._STRUCTURE) for call in provider.calls) == 1


def test_legacy_run_does_not_enforce_broken_closure(monkeypatch):
    """旧协议（无标记）即使 artifact 带坏 closure 也不调用/不阻断；v2 才会拒绝。"""
    plan = time_fixture()
    broken = time_fixture()
    broken["closure"]["grants"].append({
        "id": "g_early", "holder": "reader", "fact": "tf_returns",
        "event": "t5", "chapter": 5,
    })
    broken_time = _payloads(broken)["time"]
    provider = _provider_for(plan, time=broken_time)
    result, artifacts = _run(monkeypatch, provider)
    assert result["plan"]["closure"]["grants"][-1]["id"] == "g_early"
    assert artifacts["time"]["closure"]["version"] == 2
    assert sum(call.startswith(pipeline._STRUCTURE) for call in provider.calls) == 1
    # 同一份坏 closure 若显式走 v2 会在 time 阶段被拒；legacy 返回候选且不新增 closure checks
    gate = evaluate_gate(
        [f"第{i}章《渡口{i}》：第{i}段摘要，各不相同{i}" for i in range(1, 13)],
        result["plan"]["timeline"], result["plan"]["characters"], plan=result["plan"])
    assert gate.checks["closure"]["status"] == "block"
    assert gate.checks["time"]["status"] == "pass"
    assert pipeline._closure_v2_enabled({}) is False
    assert pipeline._closure_v2_enabled({"protocol_version": 1}) is False
    assert pipeline._closure_v2_enabled({"protocol_version": 2}) is True


# ── 写章投影 / 作者执行卡 ───────────────────────────────────────────────────


def test_chapter_guidance_projects_closure_without_leaking_truth():
    plan = time_fixture()
    before = pipeline._chapter_guidance(plan, 2, 3)
    assert "闭合协议执行卡" in before
    assert "L0.R1" in before
    assert "褪色印章" in before and "钟声敲了十三下" in before
    assert "阿澄是第一次来到渡口" in before
    assert TRUTH_K1 not in before and TRUTH_K2 not in before

    child = pipeline._chapter_guidance(plan, 4, 5)
    assert "L1.R1" in child and "L0.R1" in child  # child round 及 parent_round
    assert "停摆的怀表" in child
    assert TRUTH_K2 not in child and TRUTH_K1 not in child

    reveal = pipeline._chapter_guidance(plan, 9, 9)
    assert "揭示边界" in reveal and "诡计 k1" in reveal
    assert TRUTH_K1 not in reveal  # 章节 guidance 永远不输出 truth 文本
    assert "褪色印章" not in reveal  # 第 9 章不是线索章

    ending = pipeline._chapter_guidance(plan, 12, 12)
    assert "结局收束" in ending and "t14" in ending
    assert TRUTH_K1 not in ending and TRUTH_K2 not in ending


def test_chapter_guidance_legacy_output_unchanged_without_closure():
    plan = time_fixture()
    legacy = {key: value for key, value in plan.items() if key != "closure"}
    text = pipeline._chapter_guidance(legacy, 2, 3)
    assert "闭合协议执行卡" not in text
    assert "L0.R1" not in text
    assert "揭示边界" not in text


def test_writer_execution_card_hides_truth_before_reveal_and_shows_after():
    plan = time_fixture()
    before = "\n".join(story.closure_execution_card(plan, 2, 3))
    assert TRUTH_K1 not in before and TRUTH_K2 not in before
    assert "阿澄是第一次来到渡口" in before
    assert "褪色印章" in before

    reveal_chapter = "\n".join(story.closure_execution_card(plan, 9, 9))
    assert TRUTH_K1 in reveal_chapter
    assert TRUTH_K2 not in reveal_chapter  # k2 第 11 章才揭示
    assert "作者侧真相卡" in reveal_chapter

    # 跨揭示章的多章范围：不把 truth 写进任何章的 guidance
    spanning = "\n".join(story.closure_execution_card(plan, 8, 10))
    assert TRUTH_K1 not in spanning
    # 到达/越过揭示章后（start>=reveal）作者可见
    after = "\n".join(story.closure_execution_card(plan, 11, 11))
    assert TRUTH_K1 in after and TRUTH_K2 in after

    legacy = {key: value for key, value in plan.items() if key != "closure"}
    assert story.closure_execution_card(legacy, 2, 3) == []
    assert story.closure_chapter_guidance(legacy, 2, 3) == []


def test_chapter_guidance_carries_payoff_and_loop_authorization_boundaries():
    plan = time_fixture()
    text = pipeline._chapter_guidance(plan, 7, 9)
    assert "伏笔回收边界" in text and "thread 1" in text and "t9" in text
    assert "闭合授权" in text and "rewind" in text and "w1" in text
    # thread 2 到第 11 章才回收：本段只提示边界，不把它写成已回收
    assert "thread 2 在第11章才回收" in text
    assert TRUTH_K1 not in text and TRUTH_K2 not in text


def test_chapter_brief_adds_author_execution_card_without_pre_reveal_truth():
    """chapter_brief（writer_brief 的底层）在真实 DB 读取路径上附加作者侧执行卡。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.db import Base
    from app.generation.story_plan import ACTIVE, chapter_brief
    from app.models import AssistantMessage, Project

    plan = time_fixture()
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add(Project(id=1, title="雨夜渡口"))
        db.add(AssistantMessage(
            project_id=1, role="assistant", kind=ACTIVE, text="",
            payload={"plan": story.Plan.model_validate(plan).model_dump(), "turn": "t1"},
        ))
    try:
        with factory() as db:
            before = chapter_brief(db, 1, 2)
            assert "闭合协议执行卡" in before
            assert "褪色印章" in before
            assert TRUTH_K1 not in before and TRUTH_K2 not in before
            reveal = chapter_brief(db, 1, 9)
            assert "闭合协议执行卡" in reveal
            assert TRUTH_K1 in reveal
            assert TRUTH_K2 not in reveal
            span = chapter_brief(db, 1, 8)
            assert "闭合协议执行卡" in span
            assert TRUTH_K1 not in span
    finally:
        engine.dispose()
