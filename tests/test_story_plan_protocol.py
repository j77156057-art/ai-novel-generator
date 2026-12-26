# -*- coding: utf-8 -*-
"""Story-room deep 规划的 v2/v3 协议入口测试（router → job payload → pipeline context）。

不跑真实模型：用 fake pipeline 记录 context；验证 DeepTurn 新字段、job payload 顶层
协议字段、request 不被协议字段污染（仍可 Turn.model_validate）、v2/v3/legacy 分流、
invalid 422、同 request_id 幂等/冲突与 resume 保留协议。
"""
from __future__ import annotations

from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import story_plan_pipeline as pipeline
from app.db import Base, get_db
from app.llm import registry
from app.models import AssistantMessage, OutlineRun, Project
from app.routers import settings as settings_router
from app.routers import story_plan as room

from test_story_web_consistency import non_time_plan
from test_closure_consistency import time_fixture

URL = "/api/projects/1/story-room"


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([Project(id=1, title="旧楼"), Project(id=2, title="另一部书")])
    app = FastAPI()
    app.include_router(room.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep
    provider = Mock()
    monkeypatch.setattr(room, "get_assistant_provider", lambda: provider)
    with TestClient(app) as http:
        yield http, factory, provider
    engine.dispose()


def _body(http, **overrides) -> dict:
    return {
        "request_id": uuid4().hex,
        "base": http.get(URL).json()["base"],
        "message": "按当前方向展开全书总纲",
        "mode": "draft",
        **overrides,
    }


def _fake_pipeline(plan: dict, captured: list[dict], *, fail_first: bool = False):
    calls = {"n": 0}

    def run(provider, context, artifacts, checkpoint):
        calls["n"] += 1
        captured.append(deepcopy(context))
        if fail_first and calls["n"] == 1:
            checkpoint("全书骨架已保存", {"architecture": {"test": "已保存"}})
            raise RuntimeError("模拟模型服务暂时不可用")
        return {
            "plan": deepcopy(plan),
            "answer": "已整合",
            "memo": "保留未决项",
            "chapter_outline": [f"第{i}章《试读{i}》：第{i}段摘要" for i in range(1, 13)],
            "blueprint_findings": [],
            "blueprint_author_review": [],
            "blueprint_review_unchecked": 0,
            "blueprint_repairs": [],
            "fact_registry": [],
            "fact_registry_issue": None,
        }, artifacts

    return run


def _wire(monkeypatch, env, plan, captured, *, fail_first=False):
    http, factory, provider = env
    monkeypatch.setattr(room, "SessionLocal", factory)
    monkeypatch.setattr(settings_router, "load_persisted_llm_config", lambda db: None)
    monkeypatch.setattr(registry, "get_provider_registry",
                        lambda: SimpleNamespace(get=lambda _: provider))
    monkeypatch.setattr(pipeline, "run", _fake_pipeline(plan, captured, fail_first=fail_first))
    return http, factory


def _post_deep(http, body: dict, **extra):
    return http.post(URL + "/deep", json={**body, "confirm_deep_planning": True, **extra})


def _job_payload(factory, job_id: int) -> dict:
    with factory() as db:
        run = db.get(OutlineRun, job_id)
        assert run is not None
        return json.loads(run.result_json or "{}")


def _turn_payload(factory, turn_id: int) -> dict:
    with factory() as db:
        row = db.get(AssistantMessage, turn_id)
        assert row is not None and row.kind == room.story.TURN
        return dict(row.payload or {})


def test_universal_maximal_deep_job_carries_protocol_to_pipeline_context_and_payload(env, monkeypatch):
    plan = non_time_plan()
    captured: list[dict] = []
    http, factory = _wire(monkeypatch, env, plan, captured)
    body = _body(http)
    response = _post_deep(http, body, planning_profile="universal",
                          planning_complexity="maximal")
    assert response.is_success, response.text
    job_id = response.json()["job_id"]
    job = http.get(f"{URL}/deep/{job_id}").json()
    assert job["status"] == "success", job
    assert job["turn_id"]

    # 1) pipeline.run 收到的 context 走 v3（路由只注入 protocol_version=3 等字段；
    #    narrative_v3 由 pipeline 内部 base 派生，不要求 context 原样含该键）
    assert len(captured) == 1
    ctx = captured[0]
    assert ctx["protocol_version"] == 3
    assert ctx["planning_profile"] == "universal"
    assert ctx["planning_complexity"] == "maximal"
    assert pipeline._narrative_v3_enabled(ctx) is True
    assert pipeline._closure_v2_enabled(ctx) is False
    assert "closure_v2" not in ctx
    assert ctx.get("project") is not None

    # 2) job payload 顶层存协议；request 仍能被 Turn 严格校验（不含协议键，避免 extra 422）
    payload = _job_payload(factory, job_id)
    assert payload["protocol_version"] == 3
    assert payload["planning_profile"] == "universal"
    assert payload["planning_complexity"] == "maximal"
    request = payload["request"]
    assert request["request_id"] == body["request_id"]
    assert not ({"planning_profile", "planning_complexity", "protocol_version"} & set(request))
    parsed_turn = room.Turn.model_validate(request)
    assert parsed_turn.request_id == body["request_id"]
    assert parsed_turn.mode == "draft"
    # request_id 可从 job dict 读回
    assert job["request_id"] == body["request_id"]

    # 3) 落盘 turn 带 v3 story_web 摘要与角色列表
    turn = _turn_payload(factory, job["turn_id"])
    assert turn["plan"]["story_web"]["version"] == 3
    assert turn["planning_pipeline"]["version"] == "outline-agents.v3"
    roles = turn["planning_pipeline"]["roles"]
    assert "story_web" in roles and "time" not in roles
    assert turn["planning_pipeline"]["planning_profile"] == "universal"
    assert turn["planning_pipeline"]["story_web"]["complexity"] == "intricate"
    assert isinstance(turn["planning_pipeline"]["story_web"]["web_hash"], str)


def test_protocol_v2_classic_routes_to_closure_v2_context(env, monkeypatch):
    plan = time_fixture()
    captured: list[dict] = []
    http, factory = _wire(monkeypatch, env, plan, captured)
    response = _post_deep(http, _body(http), planning_profile="classic",
                          planning_complexity="intricate", protocol_version=2)
    assert response.is_success, response.text
    job_id = response.json()["job_id"]
    job = http.get(f"{URL}/deep/{job_id}").json()
    assert job["status"] == "success", job

    ctx = captured[0]
    assert ctx["protocol_version"] == 2
    assert ctx["closure_v2"] is True
    assert pipeline._closure_v2_enabled(ctx) is True
    assert pipeline._narrative_v3_enabled(ctx) is False
    assert "planning_profile" not in ctx
    assert "planning_complexity" not in ctx

    payload = _job_payload(factory, job_id)
    assert payload["protocol_version"] == 2
    assert payload["planning_profile"] == "classic"
    assert payload["planning_complexity"] == "intricate"
    assert "planning_profile" not in payload["request"]
    room.Turn.model_validate(payload["request"])

    turn = _turn_payload(factory, job["turn_id"])
    roles = turn["planning_pipeline"]["roles"]
    assert "time" in roles and "story_web" not in roles
    assert turn["planning_pipeline"]["version"] == "outline-agents.v2"
    assert turn["plan"]["closure"]["version"] == 2
    assert turn["plan"].get("story_web") is None


def test_protocol_version_3_with_classic_profile_effective_universal(env, monkeypatch):
    plan = non_time_plan()
    captured: list[dict] = []
    http, factory = _wire(monkeypatch, env, plan, captured)
    response = _post_deep(http, _body(http), planning_profile="classic",
                          protocol_version=3)
    assert response.is_success, response.text
    job_id = response.json()["job_id"]
    job = http.get(f"{URL}/deep/{job_id}").json()
    assert job["status"] == "success", job
    ctx = captured[0]
    assert ctx["protocol_version"] == 3 and ctx["planning_profile"] == "universal"
    payload = _job_payload(factory, job_id)
    assert payload["protocol_version"] == 3
    assert payload["planning_profile"] == "universal"


def test_legacy_no_protocol_fields_keeps_signature_and_does_not_inject_context(env, monkeypatch):
    from test_story_web_pipeline import LEGACY_PLAN

    captured: list[dict] = []
    http, factory = _wire(monkeypatch, env, LEGACY_PLAN, captured)
    body = _body(http)
    first = _post_deep(http, body)
    assert first.is_success, first.text
    job_id = first.json()["job_id"]
    job = http.get(f"{URL}/deep/{job_id}").json()
    assert job["status"] == "success", job

    ctx = captured[0]
    for key in ("protocol_version", "closure_v2", "narrative_v3",
                "planning_profile", "planning_complexity"):
        assert key not in ctx, key
    assert pipeline._narrative_v3_enabled(ctx) is False
    assert pipeline._closure_v2_enabled(ctx) is False

    payload = _job_payload(factory, job_id)
    assert payload["protocol_version"] is None
    assert payload["planning_profile"] == "classic"
    assert payload["planning_complexity"] == "intricate"
    assert set(payload["request"]) == {
        "base", "request_id", "parent_id", "message", "mode", "section", "plan", "restart",
    }
    room.Turn.model_validate(payload["request"])
    turn = _turn_payload(factory, job["turn_id"])
    assert turn["planning_pipeline"]["version"] == "outline-agents.v2"
    assert "story_web" not in turn["planning_pipeline"]["roles"]

    # 旧签名口径重放：完全相同的 legacy body（同 request_id）返回同一 job，不 409
    replay = _post_deep(http, body)
    assert replay.is_success, replay.text
    assert replay.json()["job_id"] == job_id
    # 显式带上 classic 默认值仍按旧签名口径：不 409，同一 job
    defaulted = _post_deep(http, body, planning_profile="classic",
                           planning_complexity="intricate", protocol_version=None)
    assert defaulted.is_success, defaulted.text
    assert defaulted.json()["job_id"] == job_id


def test_same_request_id_with_different_profile_conflicts_409(env, monkeypatch):
    plan = non_time_plan()
    captured: list[dict] = []
    http, factory = _wire(monkeypatch, env, plan, captured)
    body = _body(http)
    first = _post_deep(http, body, planning_profile="universal",
                       planning_complexity="intricate")
    assert first.is_success, first.text
    second = _post_deep(http, body)  # same request_id，换 classic/legacy
    assert second.status_code == 409, second.text
    # 同 request_id 同 universal 重放仍幂等返回同一 job
    replay = _post_deep(http, body, planning_profile="universal",
                        planning_complexity="intricate")
    assert replay.is_success, replay.text
    assert replay.json()["job_id"] == first.json()["job_id"]


def test_invalid_protocol_combinations_and_values_are_422(env, monkeypatch):
    plan = non_time_plan()
    captured: list[dict] = []
    http, _factory = _wire(monkeypatch, env, plan, captured)
    base = _body(http)
    cases = [
        {"planning_profile": "universal", "protocol_version": 2},
        {"planning_profile": "cosmic"},
        {"planning_complexity": "legendary"},
        {"protocol_version": 4},
        {"protocol_version": 1},
    ]
    for extra in cases:
        response = _post_deep(http, deepcopy(base), **extra)
        assert response.status_code == 422, (extra, response.text)
    # 缺 confirm_deep_planning 仍是 422（旧约束不变）
    no_consent = http.post(URL + "/deep", json=_body(http, planning_profile="universal"))
    assert no_consent.status_code == 422
    assert captured == []


def test_resume_keeps_protocol_fields_and_v3_context(env, monkeypatch):
    plan = non_time_plan()
    captured: list[dict] = []
    http, factory = _wire(monkeypatch, env, plan, captured, fail_first=True)
    body = _body(http)
    response = _post_deep(http, body, planning_profile="universal",
                          planning_complexity="intricate")
    assert response.is_success, response.text
    job_id = response.json()["job_id"]
    first = http.get(f"{URL}/deep/{job_id}").json()
    assert first["status"] == "failed" and first["can_resume"] is True, first
    # 失败时 payload 顶层协议字段仍在，request 仍可 Turn 校验
    failed_payload = _job_payload(factory, job_id)
    assert failed_payload["protocol_version"] == 3
    assert failed_payload["planning_profile"] == "universal"
    assert failed_payload["planning_complexity"] == "intricate"
    room.Turn.model_validate(failed_payload["request"])

    resumed = http.post(f"{URL}/deep/{job_id}/resume")
    assert resumed.is_success, resumed.text
    second = http.get(f"{URL}/deep/{job_id}").json()
    assert second["status"] == "success" and second["can_resume"] is False, second
    assert len(captured) == 2
    for ctx in captured:
        assert ctx["protocol_version"] == 3
        assert ctx["planning_profile"] == "universal"
        assert ctx["planning_complexity"] == "intricate"
    turn = _turn_payload(factory, second["turn_id"])
    assert turn["plan"]["story_web"]["version"] == 3
    assert "story_web" in turn["planning_pipeline"]["roles"]


def test_resume_v2_keeps_closure_v2_context(env, monkeypatch):
    plan = time_fixture()
    captured: list[dict] = []
    http, factory = _wire(monkeypatch, env, plan, captured, fail_first=True)
    body = _body(http)
    response = _post_deep(http, body, planning_profile="classic", protocol_version=2)
    assert response.is_success, response.text
    job_id = response.json()["job_id"]
    first = http.get(f"{URL}/deep/{job_id}").json()
    assert first["status"] == "failed" and first["can_resume"] is True, first
    resumed = http.post(f"{URL}/deep/{job_id}/resume")
    assert resumed.is_success, resumed.text
    second = http.get(f"{URL}/deep/{job_id}").json()
    assert second["status"] == "success", second
    assert len(captured) == 2
    for ctx in captured:
        assert ctx["protocol_version"] == 2 and ctx["closure_v2"] is True
        assert pipeline._closure_v2_enabled(ctx) is True
        assert pipeline._narrative_v3_enabled(ctx) is False
