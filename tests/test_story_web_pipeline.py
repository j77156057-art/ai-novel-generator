# -*- coding: utf-8 -*-
"""StoryWeb v3 在 story_plan_pipeline 中的严格生成/重试/续跑与 legacy/v2 回归测试。"""
from __future__ import annotations

from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from app.agents import story_plan_pipeline as pipeline
from app.generation import story_plan as story
from app.outline_qa import closure_consistency as cc
from app.outline_qa import story_web_consistency as swc
from app.outline_qa import time_consistency as tc
from app.outline_qa.gate import evaluate_gate

from test_closure_consistency import time_fixture
from test_story_web_consistency import (
    non_time_plan,
    outline_for,
    qa_characters,
    time_romance_plan,
)

_INTEGRATOR_PREFIX = "你是全书总纲整合 Agent"


class StubProvider:
    """按 system prompt 前缀分发；未匹配的审阅/章纲调用返回空 findings。"""

    def __init__(self, by_prefix: list[tuple[str, dict]]):
        self._by_prefix = sorted(by_prefix, key=lambda item: -len(item[0]))
        self.calls: list[tuple[str, str]] = []

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls.append((system, user))
        for prefix, payload in self._by_prefix:
            if system.startswith(prefix):
                return json.dumps(payload, ensure_ascii=False)
        return json.dumps({"findings": []}, ensure_ascii=False)

    def calls_starting(self, prefix: str) -> list[tuple[str, str]]:
        return [(system, user) for system, user in self.calls if system.startswith(prefix)]


def _arch(plan: dict) -> dict:
    return {key: deepcopy(plan[key]) for key in ("overview", "volumes", "timeline")}


def _threads_draft(plan: dict) -> dict:
    rows = []
    for thread in plan["threads"]:
        points = deepcopy(thread.get("echo_points") or [{
            "chapter": thread["echo"], "escalation": thread["escalation"],
        }])
        row = {key: deepcopy(thread[key]) for key in
               ("question", "plant", "clue", "resolve", "answer", "evidence")}
        row["echo_points"] = points
        rows.append(row)
    return {"threads": rows}


def _time_payload(plan: dict) -> dict:
    return {key: deepcopy(plan[key]) for key in
            ("time_model", "loop_layers", "time_events", "trick_points", "closure")
            if key in plan}


def _stage_payloads(plan: dict, *, web=None, integrator_patch: dict | None = None,
                    include_story_web: bool = True) -> list[tuple[str, dict]]:
    payloads: list[tuple[str, dict]] = [
        (pipeline._ARCHITECT, _arch(plan)),
        (pipeline._CHARACTER, {"characters": deepcopy(plan["characters"])}),
        (pipeline._RELATIONSHIPS, {"relationships": deepcopy(plan["relationships"])}),
        (pipeline._THREADS, _threads_draft(plan)),
        (_INTEGRATOR_PREFIX, {"answer": "保留织网", "memo": "保留未决项",
                              "patch": integrator_patch or {}}),
    ]
    if include_story_web:
        web_value = plan["story_web"] if web is None else web
        payloads.append((pipeline._STORY_WEB, {"story_web": deepcopy(web_value)}))
    if isinstance(plan.get("time_model"), dict) or isinstance(plan.get("closure"), dict):
        payloads.append((pipeline._STRUCTURE, _time_payload(plan)))
    return payloads


def _full_artifacts(plan: dict, *, with_integrated: bool = True) -> dict:
    artifacts = {
        "architecture": _arch(plan),
        "characters": {"characters": deepcopy(plan["characters"])},
        "relationships": {"relationships": deepcopy(plan["relationships"])},
        "threads": {"threads": deepcopy(plan["threads"])},
    }
    if isinstance(plan.get("story_web"), dict):
        artifacts["story_web"] = {"story_web": deepcopy(plan["story_web"])}
    if isinstance(plan.get("time_model"), dict) or isinstance(plan.get("closure"), dict):
        artifacts["time"] = _time_payload(plan)
    for role in pipeline._REVIEWERS:
        artifacts[role] = {"findings": []}
    if with_integrated:
        artifacts["integrated"] = {"answer": "保留织网", "memo": "保留未决项",
                                   "plan": deepcopy(plan)}
    return artifacts


def _stub_post(monkeypatch, *, expand_calls: list | None = None) -> None:
    """避开后续分章/章纲审阅的外部模型调用与线程事实构建。"""
    monkeypatch.setattr(pipeline, "_registry", lambda *_: {"facts": []})

    def expand(*_args, **_kwargs):
        if expand_calls is not None:
            expand_calls.append(1)
        return [f"第{i}章《试读{i}》：第{i}段摘要，各不相同{i}" for i in range(1, 13)]

    monkeypatch.setattr(pipeline, "_expand_chapters", expand)
    monkeypatch.setattr(pipeline, "_review_blueprint", lambda *a, **k: [])
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *a, **k: ([], 0))
    monkeypatch.setattr(pipeline, "_review_thread_boundaries", lambda *a, **k: ([], 0))


def _run_v3(monkeypatch, provider, *, context: dict | None = None,
            expand_calls: list | None = None, artifacts: dict | None = None,
            patch_post: bool = True):
    if patch_post:
        _stub_post(monkeypatch, expand_calls=expand_calls)
    full_context = {
        "project": object(),
        "protocol_version": 3,
        "planning_complexity": "intricate",
    }
    full_context.update(context or {})
    return pipeline.run(provider, full_context, artifacts if artifacts is not None else {},
                        lambda *_: None)


# ── v3 合法链路 ──────────────────────────────────────────────────────────────


def test_v3_non_time_pipeline_passes_without_calling_time_stage(monkeypatch):
    plan = non_time_plan()
    provider = StubProvider(_stage_payloads(plan, web=plan["story_web"]))
    context = {
        "本轮要求": "都市奇幻群像悬疑：旧楼里的秘密与三个人的选择",
        "规划章数": 12,
    }
    result, artifacts = _run_v3(monkeypatch, provider, context=context)
    out = result["plan"]
    assert out["story_web"] == plan["story_web"]
    assert out["time_model"] is None
    assert out.get("closure") is None
    assert isinstance(artifacts["story_web"], dict)
    assert artifacts["story_web"]["story_web"] == plan["story_web"]
    assert artifacts["assembled"]["story_web"] == plan["story_web"]
    assert "time" not in artifacts
    assert artifacts["chapter_outline_plan_fingerprint"] == pipeline._plan_fingerprint(out)
    assert result["chapter_outline"] == artifacts["chapter_outline"]

    story_web_calls = provider.calls_starting(pipeline._STORY_WEB)
    assert len(story_web_calls) == 1
    time_calls = provider.calls_starting(pipeline._STRUCTURE)
    assert time_calls == []  # 非时间 v3 不调用 time 阶段
    # story_web 阶段拿到了设计任务书/复杂度，复杂度与计划一致
    web_context = json.loads(story_web_calls[0][1])
    assert web_context["叙事复杂度"] == "intricate"
    assert web_context["叙事设计任务书"]["complexity"] == "intricate"
    assert web_context["protocol_version"] == 3
    # 4 个 reviewer 仍全部运行，v3 附加审查写入 prompt
    for role in pipeline._REVIEWERS:
        calls = provider.calls_starting(pipeline._REVIEWERS[role])
        assert calls, role
        assert "StoryWeb v3 附加审查" in calls[0][0]
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 1

    gate = evaluate_gate(outline_for(out), out["timeline"], qa_characters(out), plan=out)
    assert gate.status == "pass", gate.blocking + gate.warnings
    assert gate.checks["story_web"]["status"] == "pass"
    assert "closure" not in gate.checks
    assert gate.checks["time"]["status"] == "skipped"


def test_v3_time_loop_romance_runs_story_web_then_time_with_closure_and_passes(monkeypatch):
    plan = time_romance_plan()
    provider = StubProvider(_stage_payloads(plan, web=plan["story_web"]))
    context = {
        "本轮要求": "写一个时间循环里的恋爱故事：每次回到雨夜，她都要重新选择如何告别",
        "规划章数": 12,
    }
    result, artifacts = _run_v3(monkeypatch, provider, context=context)
    out = result["plan"]
    assert out["time_model"]["kind"] == "branching"
    assert out["closure"]["version"] == 2 and out["closure"]["profile"] == "time"
    assert out["story_web"] == plan["story_web"]
    assert artifacts["time"]["closure"] == plan["closure"]
    assert artifacts["assembled"]["story_web"] == plan["story_web"]

    web_calls = provider.calls_starting(pipeline._STORY_WEB)
    time_calls = provider.calls_starting(pipeline._STRUCTURE)
    assert len(web_calls) == 1 and len(time_calls) == 1
    # 顺序：先织网，再补齐 closure v2 时间结构
    assert provider.calls.index(web_calls[0]) < provider.calls.index(time_calls[0])
    time_context = json.loads(time_calls[0][1])
    assert time_context["closure_v2"] is True
    assert time_context["叙事织网"]["story_web"] == plan["story_web"]
    assert time_context["protocol_version"] == 3
    assert time_context["planning_complexity"] == "intricate"
    # 任务书识别出时间循环并确实要求保留 time_loop 装置
    web_context = json.loads(web_calls[0][1])
    assert web_context["叙事设计任务书"]["temporal_loop_required"] is True

    assert story.validate_limits(out) == []
    assert tc.time_gate(out).status == "pass"
    assert cc.closure_gate(out).status == "pass"
    assert swc.story_web_gate(out).status == "pass"
    gate = evaluate_gate(outline_for(out), out["timeline"], qa_characters(out), plan=out)
    assert gate.status == "pass", gate.blocking + gate.warnings
    for key in ("structure", "time", "closure", "story_web"):
        assert gate.checks[key]["status"] == "pass", (key, gate.checks[key])
    for role in pipeline._REVIEWERS:
        assert provider.calls_starting(pipeline._REVIEWERS[role])
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 1


# ── v3 拒绝与重试 ───────────────────────────────────────────────────────────


def test_v3_missing_story_web_is_retried_three_times_then_rejected(monkeypatch):
    plan = non_time_plan()
    payloads = _stage_payloads(plan, include_story_web=False)
    payloads.append((pipeline._STORY_WEB, {}))  # 缺少 story_web 字段
    provider = StubProvider(payloads)
    with pytest.raises(pipeline.PlanningError):
        _run_v3(monkeypatch, provider, patch_post=False)
    assert len(provider.calls_starting(pipeline._STORY_WEB)) == 3
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 0


def test_v3_story_web_structure_violation_is_retried_then_rejected(monkeypatch):
    plan = non_time_plan()
    bad_web = deepcopy(plan["story_web"])
    bad_web["clues"][0]["quote"] = "根本不存在的线索"
    provider = StubProvider(_stage_payloads(plan, web=bad_web))
    with pytest.raises(pipeline.PlanningError) as excinfo:
        _run_v3(monkeypatch, provider, patch_post=False)
    assert len(provider.calls_starting(pipeline._STORY_WEB)) == 3
    assert "story_web_clue_quote_missing" in str(excinfo.value)
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 0


def test_v3_complexity_self_downgrade_is_retried_then_rejected(monkeypatch):
    plan = non_time_plan()
    bad_web = deepcopy(plan["story_web"])
    bad_web["complexity"] = "standard"  # 任务要求 intricate
    provider = StubProvider(_stage_payloads(plan, web=bad_web))
    with pytest.raises(pipeline.PlanningError) as excinfo:
        _run_v3(monkeypatch, provider, patch_post=False)
    assert len(provider.calls_starting(pipeline._STORY_WEB)) == 3
    assert "复杂度" in str(excinfo.value)
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 0


def test_v3_temporal_brief_requires_time_loop_device(monkeypatch):
    # 任务书识别为时间循环×恋爱，但模型返回的 story_web 没有 time_loop/nested_temporal_loop
    plan = non_time_plan()
    context = {"本轮要求": "写一个时间循环里的恋爱故事，她每次回到雨夜都要重新选择"}
    provider = StubProvider(_stage_payloads(plan, web=plan["story_web"]))
    with pytest.raises(pipeline.PlanningError) as excinfo:
        _run_v3(monkeypatch, provider, context=context, patch_post=False)
    assert len(provider.calls_starting(pipeline._STORY_WEB)) == 3
    assert "时间循环" in str(excinfo.value)
    assert len(provider.calls_starting(pipeline._STRUCTURE)) == 0
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 0


def test_v3_integrator_breaking_clue_quote_is_retried_then_rejected_without_expansion(monkeypatch):
    plan = non_time_plan()
    patch = {"timeline.0.event": "林桥在旧楼收到一只裂口灯罩，却再也没有别的线索了"}
    provider = StubProvider(_stage_payloads(plan, integrator_patch=patch))
    expanded: list[int] = []
    with pytest.raises(pipeline.PlanningError) as excinfo:
        _run_v3(monkeypatch, provider, expand_calls=expanded, patch_post=True)
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 3
    assert "story_web_clue_quote_missing" in str(excinfo.value)
    assert expanded == []  # 没有进入分章扩展
    assert len(provider.calls_starting(pipeline._STORY_WEB)) == 1
    assert provider.calls_starting(pipeline._STRUCTURE) == []


def test_v3_integrator_can_patch_story_web_within_gate(monkeypatch):
    # 真实审查会指出 story_web 的公平线索/知情问题；整合器需要能外科式修 story_web.*，
    # 补完仍过完整终态门禁，而不是只能把问题留在 answer/memo。
    plan = non_time_plan()
    new_question = "旧楼停电夜被掩去的账页，最后到底护住了谁，又该由谁把灯点着？"
    patch = {"story_web.central_question": new_question}
    provider = StubProvider(_stage_payloads(plan, integrator_patch=patch))
    result, _artifacts = _run_v3(monkeypatch, provider, patch_post=True)
    out = result["plan"]
    assert out["story_web"]["central_question"] == new_question
    assert out["story_web"]["complexity"] == "intricate"  # 其余织网原样、未降复杂度
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 1
    gate = evaluate_gate(outline_for(out), out["timeline"], qa_characters(out), plan=out)
    assert gate.status == "pass", gate.blocking + gate.warnings


def test_v3_integrator_story_web_patch_breaking_gate_is_retried_then_rejected(monkeypatch):
    plan = non_time_plan()
    patch = {"story_web.clues.0.quote": "根本不存在的引文"}
    provider = StubProvider(_stage_payloads(plan, integrator_patch=patch))
    with pytest.raises(pipeline.PlanningError) as excinfo:
        _run_v3(monkeypatch, provider, patch_post=False)
    assert "story_web_clue_quote_missing" in str(excinfo.value)
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 3

    # 降复杂度 / 改 version 等会破坏协议的对齐，同样被终态门禁拒绝，不返回候选。
    bad_tier = {"story_web.complexity": "standard"}
    provider2 = StubProvider(_stage_payloads(plan, integrator_patch=bad_tier))
    with pytest.raises(pipeline.PlanningError):
        _run_v3(monkeypatch, provider2, patch_post=False)
    assert len(provider2.calls_starting(_INTEGRATOR_PREFIX)) == 3


# ── v3 续跑/恢复 ─────────────────────────────────────────────────────────────


def test_v3_resume_reuses_story_web_artifact_without_model_call(monkeypatch):
    plan = non_time_plan()
    artifacts = _full_artifacts(plan)
    provider = Mock()
    provider.chat.side_effect = AssertionError("resume 不应调用模型")
    _stub_post(monkeypatch)
    result, saved = pipeline.run(
        provider, {"project": object(), "protocol_version": 3, "planning_complexity": "intricate"},
        artifacts, lambda *_: None)
    assert result["plan"]["story_web"] == plan["story_web"]
    assert saved["story_web"]["story_web"] == plan["story_web"]
    assert provider.chat.call_count == 0
    assert provider.chat.call_args_list == []


def test_v3_resume_discards_bad_story_web_artifact_and_reruns_stage(monkeypatch):
    plan = non_time_plan()
    artifacts = _full_artifacts(plan, with_integrated=False)
    for role in pipeline._REVIEWERS:
        artifacts.pop(role, None)
    artifacts["story_web"] = {"story_web": {"version": 2}}  # 坏形状：校验失败 → 丢弃重跑
    provider = StubProvider(_stage_payloads(plan, web=plan["story_web"]))
    result, saved = _run_v3(monkeypatch, provider, artifacts=artifacts)
    assert result["plan"]["story_web"] == plan["story_web"]
    assert saved["story_web"]["story_web"] == plan["story_web"]
    assert len(provider.calls_starting(pipeline._STORY_WEB)) == 1
    assert provider.calls_starting(pipeline._STRUCTURE) == []
    assert len(provider.calls_starting(pipeline._ARCHITECT)) == 0
    for role in pipeline._REVIEWERS:
        assert len(provider.calls_starting(pipeline._REVIEWERS[role])) == 1
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 1


def test_v3_reused_bad_integrated_artifact_is_rejected_at_final_gate(monkeypatch):
    plan = non_time_plan()
    bad_plan = deepcopy(plan)
    bad_plan["timeline"][0]["event"] = "林桥在旧楼收到一只裂口灯罩，却再也没有别的线索了"
    artifacts = _full_artifacts(plan, with_integrated=False)
    artifacts["integrated"] = {"answer": "保留织网", "memo": "保留未决项", "plan": bad_plan}
    provider = Mock()
    provider.chat.side_effect = AssertionError("复用坏 integrated 不应重新调用模型")
    _stub_post(monkeypatch)
    with pytest.raises(pipeline.PlanningError) as excinfo:
        pipeline.run(
            provider,
            {"project": object(), "protocol_version": 3, "planning_complexity": "intricate"},
            artifacts, lambda *_: None)
    assert "story_web_clue_quote_missing" in str(excinfo.value)
    assert provider.chat.call_count == 0


# ── legacy / v2 回归 ────────────────────────────────────────────────────────

LEGACY_PLAN = {
    "overview": {"premise": "夜渡", "synopsis": "寻找失踪的摆渡人", "ending": "主角留下守渡口"},
    "volumes": [{"title": "渡口", "start": 1, "end": 6, "goal": "找到摆渡人", "turn": "发现渡船载着旧事"}],
    "timeline": [
        {"chapter": 1, "time": "雨夜", "cause": "收到旧船票", "event": "来到渡口", "tension": 2},
        {"chapter": 6, "time": "黎明", "cause": "船票指向旧约", "event": "决定留下", "tension": 4},
    ],
    "characters": [{"name": "阿澄", "debut": 1, "desire": "找人", "motive": "不愿失约",
                     "flaw": "回避告别", "change": "主动承担离别"}],
    "relationships": [],
    "threads": [{"question": "谁留下船票", "plant": 1, "clue": "褪色印章", "echo": 3,
                 "escalation": "印章对应旧渡口", "resolve": 6, "answer": "姐姐留下船票",
                 "evidence": ["褪色印章"]}],
}


def _legacy_stage_payloads(plan: dict) -> list[tuple[str, dict]]:
    return [
        (pipeline._ARCHITECT, _arch(plan)),
        (pipeline._CHARACTER, {"characters": deepcopy(plan["characters"])}),
        (pipeline._RELATIONSHIPS, {"relationships": deepcopy(plan["relationships"])}),
        (pipeline._THREADS, _threads_draft(plan)),
        (pipeline._STRUCTURE, {"time_model": None}),
        (_INTEGRATOR_PREFIX, {"answer": "保留骨架", "memo": "保留未决项", "patch": {}}),
    ]


def test_legacy_empty_artifacts_still_eleven_calls_and_no_story_web(monkeypatch):
    provider = StubProvider(_legacy_stage_payloads(LEGACY_PLAN))
    monkeypatch.setattr(pipeline, "_expand_chapters",
                        lambda *_: [f"第{i}章《待审蓝图{i}》：第{i}段摘要" for i in range(1, 7)])
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))
    result, artifacts = pipeline.run(provider, {"project": object()}, {}, lambda *_: None)
    assert len(provider.calls) == 11
    assert provider.calls_starting(pipeline._STORY_WEB) == []
    assert provider.calls_starting(pipeline._REVIEWERS["time_review"])
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 1
    assert result["plan"].get("story_web") is None
    assert "story_web" not in artifacts
    assert result["plan"]["threads"][0]["echo"] == 3
    assert len(result["chapter_outline"]) == 6
    # 不因新增 v3 字段改变旧 Plan 的默认字段形状
    assert result["plan"]["time_model"] is None
    assert result["plan"].get("closure") is None


def test_v2_protocol_still_runs_closure_without_story_web(monkeypatch):
    plan = time_fixture()  # 既有 closure v2 time fixture，无 story_web
    provider = StubProvider(_stage_payloads(plan, include_story_web=False))
    _stub_post(monkeypatch)
    result, artifacts = pipeline.run(
        provider, {"project": object(), "protocol_version": 2}, {}, lambda *_: None)
    out = result["plan"]
    assert out["closure"]["version"] == 2 and out["closure"]["profile"] == "time"
    assert out.get("story_web") is None
    assert "story_web" not in artifacts
    assert len(provider.calls_starting(pipeline._STORY_WEB)) == 0
    assert len(provider.calls_starting(pipeline._STRUCTURE)) == 1
    assert len(provider.calls_starting(_INTEGRATOR_PREFIX)) == 1
    assert swc.story_web_gate(out).status == "skipped"
    gate = evaluate_gate(outline_for(out), out["timeline"], qa_characters(out), plan=out)
    assert gate.status == "pass", gate.blocking + gate.warnings
    assert gate.checks["closure"]["status"] == "pass"
    assert gate.checks["time"]["status"] == "pass"
    assert "story_web" not in gate.checks


def test_v2_missing_closure_still_retried_three_times_without_story_web(monkeypatch):
    plan = time_fixture()
    bad_time = _time_payload(plan)
    bad_time["closure"] = None
    payloads = _stage_payloads(plan, include_story_web=False)
    payloads = [(prefix, (bad_time if prefix == pipeline._STRUCTURE else payload))
                for prefix, payload in payloads]
    provider = StubProvider(payloads)
    with pytest.raises(pipeline.PlanningError):
        pipeline.run(provider, {"project": object(), "protocol_version": 2}, {},
                     lambda *_: None)
    assert len(provider.calls_starting(pipeline._STRUCTURE)) == 3
    assert provider.calls_starting(pipeline._STORY_WEB) == []


def test_call_retries_transient_network_errors_without_burning_validation_attempts(monkeypatch):
    """真实 opencode-go 调用偶发 10054；瞬断应在同一次校验尝试内重试，
    只有真正的结构错误才消耗 3 次纠错机会；401 等非瞬断不重试。"""
    import time as time_mod

    monkeypatch.setattr(time_mod, "sleep", lambda *_: None)

    class FlakyNetwork:
        def __init__(self):
            self.calls = 0

        def chat(self, *args, **kwargs):
            self.calls += 1
            if self.calls <= 2:
                raise RuntimeError("OpenCodeGo chat 调用失败: <urlopen error [Errno 10054] 远程主机强迫关闭了一个现有的连接。>")
            return "OK"

    flaky = FlakyNetwork()
    assert pipeline._call(flaky, "sys", {}, lambda raw: raw, attempts=1) == "OK"
    assert flaky.calls == 3

    class Unauthorized:
        def __init__(self):
            self.calls = 0

        def chat(self, *args, **kwargs):
            self.calls += 1
            raise RuntimeError("HTTP 401 invalid api key")

    auth = Unauthorized()
    with pytest.raises(pipeline.PlanningError):
        pipeline._call(auth, "sys", {}, lambda raw: raw, attempts=1)
    assert auth.calls == 1
