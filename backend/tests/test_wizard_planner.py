"""向导规划器与校验器的单元测试（不接数据库、不接真实 provider）。"""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402

from app import wizard_flow as flow  # noqa: E402
from app import wizard_guard as guard  # noqa: E402
from app import wizard_planner as planner  # noqa: E402
from app.config import settings  # noqa: E402
from app.routers import assistant_wizard as router  # noqa: E402


class _StubProvider:
    """按队列回字符串的最小 provider（`model_json` 只用到 `chat`）。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, system, user, constraints=None, **kwargs):
        self.calls += 1
        item = self.replies[min(self.calls - 1, len(self.replies) - 1)]
        if isinstance(item, Exception):
            raise item
        return item


_CTX = {"overrides": {}, "project_corpus_ids": [], "project_has_corpus": False}


# ---------------------------------------------------------------------------
# parse_decision
# ---------------------------------------------------------------------------


def test_parse_ask_custom_done():
    ask = guard.parse_decision(
        {"op": "ask", "route": ["world", "premise"], "skip": ["power"], "reason": "先定世界"}
    )
    assert ask.op == guard.OP_ASK
    assert ask.route == ("world", "premise")
    assert ask.skip == ("power",)

    custom = guard.parse_decision(
        {"op": "custom", "field": "premise", "question": "悬念核心是什么？",
         "after": "genre"}
    )
    assert custom.op == guard.OP_CUSTOM
    assert custom.field == "premise"

    done = guard.parse_decision({"op": "done", "reason": "够了"})
    assert done.op == guard.OP_DONE


def test_parse_rejects_unknown_op_and_missing_route():
    with pytest.raises(guard.PlanError):
        guard.parse_decision({"op": "explode"})
    with pytest.raises(guard.PlanError):
        guard.parse_decision({"op": "ask"})
    with pytest.raises(guard.PlanError):
        guard.parse_decision("不是对象")


# ---------------------------------------------------------------------------
# validate_route / validate_skip
# ---------------------------------------------------------------------------


def test_validate_route_rejects_bad_steps():
    answers = {"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL}
    phase = guard.phase_of(flow.KIND_ORIGINAL, answers)

    guard.validate_route(("world", "premise"), phase=phase, answers=answers)

    with pytest.raises(guard.PlanError, match="未登记"):
        guard.validate_route(("nope",), phase=phase, answers=answers)
    with pytest.raises(guard.PlanError, match="受保护"):
        guard.validate_route(("corpus",), phase=phase, answers=answers)
    with pytest.raises(guard.PlanError, match="已经答过"):
        guard.validate_route(("world",), phase=phase, answers={**answers, "world": "现代"})
    with pytest.raises(guard.PlanError, match="重复"):
        guard.validate_route(("world", "world"), phase=phase, answers=answers)
    with pytest.raises(guard.PlanError, match="不属于当前流程"):
        # scene 只属于角色对话分支
        guard.validate_route(("scene",), phase=phase, answers=answers)


def test_validate_skip_rejects_protected_and_answered():
    answers = {"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL}
    phase = guard.phase_of(flow.KIND_ORIGINAL, answers)

    guard.validate_skip(("power",), phase=phase, answers=answers)
    with pytest.raises(guard.PlanError, match="不可跳过"):
        guard.validate_skip(("cards",), phase=phase, answers=answers)
    with pytest.raises(guard.PlanError, match="已经答过"):
        guard.validate_skip(("world",), phase=phase, answers={**answers, "world": "现代"})


# ---------------------------------------------------------------------------
# compile_decision
# ---------------------------------------------------------------------------


def test_compile_ask_into_overrides():
    answers = {"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL}
    decision = guard.PlanDecision(
        op=guard.OP_ASK, route=("world", "premise"), skip=("power",), reason="先定世界"
    )
    out = guard.compile_decision(
        decision, kind=flow.KIND_ORIGINAL, answers=answers, ctx=_CTX
    )
    assert out["order"] == ["world", "premise"]
    assert out["skip"] == ["power"]


def test_compile_filters_skip_of_core_generation_params():
    """模型不能擅自跳过字/段/大纲/风格——过滤而非整条拒绝。"""
    answers = {"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL}
    decision = guard.PlanDecision(
        op=guard.OP_ASK, route=("world",), skip=("length", "chapters", "book_scope"),
    )
    out = guard.compile_decision(
        decision, kind=flow.KIND_ORIGINAL, answers=answers, ctx=_CTX
    )
    assert out["skip"] == ["book_scope"]
    assert out["order"] == ["world"]


def test_compile_custom_requires_whitelisted_field():
    answers = {"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL,
               "genre": "悬疑"}
    ok = guard.PlanDecision(
        op=guard.OP_CUSTOM, field="premise", question="这个故事的悬念核心是什么？",
        after="genre",
    )
    out = guard.compile_decision(ok, kind=flow.KIND_ORIGINAL, answers=answers, ctx=_CTX)
    assert out["custom"][0]["field"] == "premise"
    assert out["custom"][0]["key"].startswith(flow.CUSTOM_PREFIX)

    bad = guard.PlanDecision(
        op=guard.OP_CUSTOM, field="not_a_field", question="问点什么？", after="genre"
    )
    with pytest.raises(guard.PlanError, match="只能落到这些字段"):
        guard.compile_decision(bad, kind=flow.KIND_ORIGINAL, answers=answers, ctx=_CTX)


def test_compile_done_requires_sufficient_answers():
    thin = {"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL}
    with pytest.raises(guard.PlanError, match="还不够"):
        guard.compile_decision(
            guard.PlanDecision(op=guard.OP_DONE), kind=flow.KIND_ORIGINAL,
            answers=thin, ctx=_CTX,
        )

    full = {
        "branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL,
        "genre": "悬疑", "premise": "一具尸体", "pov": "第一人称",
        "protagonist": "林夜", "world": "现代", "tone": "克制", "scale": "日更",
    }
    out = guard.compile_decision(
        guard.PlanDecision(op=guard.OP_DONE), kind=flow.KIND_ORIGINAL,
        answers=full, ctx=_CTX,
    )
    assert "order" not in out


def test_fallback_clears_route_but_keeps_custom():
    out = guard.fallback_overrides(
        {"order": ["world"], "skip": ["power"], "custom": [{"key": "custom:1"}]}
    )
    assert "order" not in out and "skip" not in out
    assert out["custom"] == [{"key": "custom:1"}]


# ---------------------------------------------------------------------------
# plan_route（含开关、非法输出、provider 异常/超时）
# ---------------------------------------------------------------------------


def test_plan_route_off_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "wizard_planner_mode", "off")
    out, trace = planner.plan_route(
        kind=flow.KIND_ORIGINAL, answers={}, ctx=_CTX,
        provider=_StubProvider(["{}"]),
    )
    assert out is None
    assert trace["skipped"] == "mode_off"


def test_plan_route_ask_compiles(monkeypatch):
    monkeypatch.setattr(settings, "wizard_planner_mode", "on")
    monkeypatch.setattr(settings, "wizard_planner_attempts", 1)
    provider = _StubProvider([
        '{"op":"ask","route":["world","premise"],"skip":[],"reason":"先定世界"}'
    ])
    out, trace = planner.plan_route(
        kind=flow.KIND_ORIGINAL,
        answers={"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL},
        ctx=_CTX, provider=provider,
    )
    assert out == {"order": ["world", "premise"]}
    assert trace["op"] == "ask"


def test_plan_route_rejects_unregistered_step(monkeypatch):
    monkeypatch.setattr(settings, "wizard_planner_mode", "on")
    monkeypatch.setattr(settings, "wizard_planner_attempts", 1)
    provider = _StubProvider(['{"op":"ask","route":["nope"],"reason":"x"}'])
    out, trace = planner.plan_route(
        kind=flow.KIND_ORIGINAL,
        answers={"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL},
        ctx=_CTX, provider=provider,
    )
    assert out is None
    assert trace["error"] == "invalid_model_output"


def test_plan_route_provider_exception_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "wizard_planner_mode", "on")
    monkeypatch.setattr(settings, "wizard_planner_attempts", 1)
    provider = _StubProvider([TimeoutError("规划超时")])
    out, trace = planner.plan_route(
        kind=flow.KIND_ORIGINAL,
        answers={"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL},
        ctx=_CTX, provider=provider,
    )
    assert out is None
    assert trace["error"] == "invalid_model_output"


def test_plan_route_done_not_sufficient_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "wizard_planner_mode", "on")
    monkeypatch.setattr(settings, "wizard_planner_attempts", 1)
    provider = _StubProvider(['{"op":"done","reason":"够了"}'])
    out, trace = planner.plan_route(
        kind=flow.KIND_ORIGINAL,
        answers={"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL},
        ctx=_CTX, provider=provider,
    )
    assert out is None
    assert trace["error"] == "invalid_model_output"


# ---------------------------------------------------------------------------
# 接入点：规划器真的会改 session.overrides / 熔断
# ---------------------------------------------------------------------------


class _FakeDB:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


def test_maybe_plan_writes_overrides_and_plan(monkeypatch):
    """接入点不是死代码：规划成功会把 route 写进 overrides 并记 plan。"""
    monkeypatch.setattr(settings, "wizard_planner_mode", "on")
    monkeypatch.setattr(
        router.planner, "plan_route",
        lambda **kw: ({"order": ["outline", "genre"]},
                      {"op": "ask", "route": ["outline", "genre"], "reason": "先排大纲"}),
    )
    session = SimpleNamespace(plan={}, overrides={}, step_key="genre", id=1, kind="original")
    project = SimpleNamespace(id=1)

    changed = router._maybe_plan(
        _FakeDB(), project, session, "genre", {"branch": flow.KIND_ORIGINAL}, {}
    )
    assert changed is True
    assert session.overrides["order"] == ["outline", "genre"]
    assert session.plan["mode"] == "agent"
    assert session.plan["last"]["reason"] == "先排大纲"


def test_maybe_plan_circuit_breaker_falls_back(monkeypatch):
    """连续失败两次 → 熔断为确定性，并清掉模型给的路由。"""
    monkeypatch.setattr(settings, "wizard_planner_mode", "on")
    monkeypatch.setattr(settings, "wizard_planner_max_calls", 3)
    monkeypatch.setattr(router.planner, "plan_route", lambda **kw: (None, {"error": "boom"}))
    session = SimpleNamespace(
        plan={}, overrides={"order": ["outline"]}, step_key="corpus", id=1, kind="original"
    )
    project = SimpleNamespace(id=1)
    db = _FakeDB()

    router._maybe_plan(db, project, session, "work_type", {}, {})
    router._maybe_plan(db, project, session, "corpus", {}, {})
    assert session.plan["mode"] == "deterministic"
    assert "order" not in session.overrides

    # 熔断后不再调模型：即使触发步骤也不改 plan.calls。
    calls_before = session.plan["calls"]
    router._maybe_plan(db, project, session, "genre", {}, {})
    assert session.plan["calls"] == calls_before


def test_maybe_plan_once_waits_for_genre(monkeypatch):
    """max_calls=1 时不在 work_type/corpus 规划（那时还没题材，只能瞎猜）。"""
    monkeypatch.setattr(settings, "wizard_planner_mode", "on")
    monkeypatch.setattr(settings, "wizard_planner_max_calls", 1)
    calls = []

    def _fake(**kw):
        calls.append(kw)
        return {"order": ["world"]}, {"op": "ask", "route": ["world"], "reason": "x"}

    monkeypatch.setattr(router.planner, "plan_route", _fake)
    session = SimpleNamespace(plan={}, overrides={}, step_key="work_type", id=1,
                              kind="original")
    project = SimpleNamespace(id=1)
    db = _FakeDB()

    assert router._maybe_plan(db, project, session, "work_type", {}, {}) is False
    assert router._maybe_plan(db, project, session, "corpus", {}, {}) is False
    assert calls == [], "题材未定时不该调用模型"

    assert router._maybe_plan(db, project, session, "genre", {}, {}) is True
    assert len(calls) == 1
    # 额度已用完，后续触发点不再调用。
    assert router._maybe_plan(db, project, session, "outline", {}, {}) is False
    assert len(calls) == 1
