# -*- coding: utf-8 -*-
"""C9（/story-room 先出提案）+ C10-a（提案态分卷级门禁）。

跑法：pytest tests/test_outline_proposal_storyroom.py -q
"""
from __future__ import annotations

import copy
import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.generation import outline_proposal as lib
from app.models import AssistantMessage, Project
from app.routers import outline_proposal as proposal_router
from app.routers import story_plan as room
from app.routers import theatre as _unused  # noqa: F401 —— 保持导入顺序稳定

URL = "/api/projects/1/story-room"
PROPOSALS = "/api/projects/1/outline-proposals"

GOOD = {
    "answer": "先给一版方向：主角要找回失约的人。",
    "overview": {
        "premise": "等一封信",
        "synopsis": "父亲离家十年，女儿在旧邮局等一封永远不会寄到的信。",
        "ending": "女儿拆开旧信，决定自己寄出下一封。",
    },
    "volumes": [
        {"title": "等", "start": 1, "end": 3, "goal": "守住邮局", "turn": "旧邮戳出现"},
        {"title": "读", "start": 4, "end": 6, "goal": "追查寄信人", "turn": "发现父亲未死"},
    ],
}


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="邮局", premise="等一封信", plot_bible={}, outline=[]),
            Project(id=2, title="另一部书", plot_bible={}, outline=[]),
        ])
    app = FastAPI()
    app.include_router(room.router)
    app.include_router(proposal_router.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep
    provider = Mock()
    provider.chat.return_value = json.dumps(GOOD, ensure_ascii=False)
    monkeypatch.setattr(room, "get_assistant_provider", lambda: provider)
    jobs: list[tuple[int, int]] = []
    monkeypatch.setattr(room, "run_deep_story_plan_job",
                        lambda job_id, pid: jobs.append((job_id, pid)))
    with TestClient(app) as http:
        yield http, factory, provider, jobs
    engine.dispose()


def base_of(http):
    return http.get(URL).json()["base"]


def post_propose(http, **over):
    payload = {"request_id": uuid4().hex, "base": base_of(http),
               "message": "先出一版方向", "mode": "propose", "plan": None}
    payload.update(over)
    return http.post(URL, json=payload)


# ── C9：Turn.mode 加 propose ──────────────────────────────────────────────


def test_turn_accepts_propose_mode():
    body = room.Turn.model_validate({
        "base": "a" * 64, "request_id": "abcd1234", "message": "先出提案",
        "mode": "propose",
    })
    assert body.mode == "propose"
    assert body.section is None and body.plan is None


@pytest.mark.parametrize("over", [
    {"section": "overview"},
    {"plan": {
        "overview": {"premise": "p", "synopsis": "s", "ending": "e"},
        "volumes": [{"title": "v", "start": 1, "end": 2, "goal": "g", "turn": "t"}],
        "timeline": [{"chapter": 1, "time": "t", "cause": "c", "event": "e", "tension": 2},
                     {"chapter": 2, "time": "t", "cause": "c", "event": "e", "tension": 3}],
        "characters": [{"name": "林秋", "debut": 1, "desire": "d", "motive": "m",
                        "flaw": "f", "change": "c"}],
        "relationships": [], "threads": [],
    }},
])
def test_propose_rejects_section_or_plan(env, over):
    http, _, _, _ = env
    assert post_propose(http, **over).status_code == 422


def test_propose_end_to_end_does_not_touch_outline(env):
    http, factory, _, _ = env
    response = post_propose(http)
    assert response.status_code == 200, response.text
    body = response.json()
    proposal = body["proposal"]
    assert proposal["status"] == "pending"
    assert proposal["source"] == "story_room"
    assert body["proposal_id"] == proposal["id"]
    # 会话链没断：room 能看到这条 story_turn
    listing = http.get(URL).json()
    assert [item["id"] for item in listing["history"]] == [body["id"]]
    with factory() as db:
        assert db.get(Project, 1).outline == []
        assert db.scalar(select(AssistantMessage).where(
            AssistantMessage.kind == "outline_proposal")) is not None
        assert db.scalar(select(AssistantMessage).where(
            AssistantMessage.kind == "story_active")) is None


def test_propose_is_idempotent_by_request_id(env):
    http, _, _, _ = env
    payload = {"request_id": uuid4().hex, "base": base_of(http),
               "message": "先出一版方向", "mode": "propose", "plan": None}
    first = http.post(URL, json=payload)
    again = http.post(URL, json=payload)
    assert first.json() == again.json()


def test_propose_detail_exposes_the_proposal_object(env):
    http, _, _, _ = env
    body = post_propose(http).json()
    detail = http.get(f"{URL}/{body['id']}").json()
    assert detail["proposal"]["id"] == body["proposal"]["id"]
    assert detail["proposal"]["status"] == "pending"


def test_discuss_turn_detail_has_null_proposal(env):
    """没有提案的轮次（讨论）→ `detail.proposal` 为 None（只增不改）。"""
    http, _, provider, _ = env
    provider.chat.return_value = json.dumps(
        {"answer": "先把方向定下来。", "memo": "未定", "patch": {}}, ensure_ascii=False)
    response = http.post(URL, json={"request_id": uuid4().hex, "base": base_of(http),
                                    "message": "聊聊方向", "mode": "discuss", "plan": None})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["proposal"] is None
    assert "proposal_id" not in body


# ── C9 后续：既有 accept 端点能接受提案 ───────────────────────────────────


def test_proposal_from_story_room_can_be_accepted(env):
    http, factory, _, jobs = env
    proposal = post_propose(http).json()["proposal"]
    accepted = http.post(f"{PROPOSALS}/{proposal['id']}/accept", json={
        "base_fingerprint": proposal["base_fingerprint"], "deep": True})
    assert accepted.status_code == 200, accepted.text
    assert jobs, "应当排一个深入构造 job"
    with factory() as db:
        assert db.get(Project, 1).outline == []


# ── C10-a：分卷级确定性门禁 ───────────────────────────────────────────────


def _proposal(**over):
    data = copy.deepcopy(GOOD)
    data.update(over)
    return lib.parse_proposal(json.dumps(data, ensure_ascii=False))


def test_gate_clean_proposal_passes():
    gate = lib.proposal_gate(_proposal())
    assert gate["status"] == "pass"
    assert gate["blocking"] == [] and gate["warnings"] == []
    assert gate["source"] == "proposal_gate_v1"
    assert gate["checks"]["volumes"] == 2


def test_gate_blocks_adjacent_template_duplicates():
    same = "主角在旧邮局里翻找同一批旧信件并回忆同一段往事"
    data = copy.deepcopy(GOOD)
    data["volumes"] = [
        {"title": "卷甲", "start": 1, "end": 2, "goal": same, "turn": same},
        {"title": "卷乙", "start": 3, "end": 4, "goal": same, "turn": same},
    ]
    gate = lib.proposal_gate(lib.parse_proposal(json.dumps(data, ensure_ascii=False)))
    assert gate["status"] == "block"
    assert gate["blocking"]
    assert "相似度" in gate["blocking"][0]


def test_gate_warns_on_repeated_volume_titles():
    data = copy.deepcopy(GOOD)
    data["volumes"] = [
        {"title": "旧信", "start": 1, "end": 2, "goal": "守住邮局", "turn": "旧邮戳出现"},
        {"title": "旧信", "start": 3, "end": 4, "goal": "追查寄信人", "turn": "发现父亲未死"},
    ]
    gate = lib.proposal_gate(lib.parse_proposal(json.dumps(data, ensure_ascii=False)))
    assert gate["warnings"]
    assert any("旧信" in item for item in gate["warnings"])
    assert gate["status"] in ("warn", "block")


def test_gate_warns_when_the_ending_only_restates_the_synopsis():
    same = "父亲离家十年，女儿在旧邮局等一封永远不会寄到的信"
    data = copy.deepcopy(GOOD)
    data["overview"] = {**data["overview"], "synopsis": same, "ending": same}
    gate = lib.proposal_gate(lib.parse_proposal(json.dumps(data, ensure_ascii=False)))
    assert any("终局" in item for item in gate["warnings"])


# ── C10-a 联动：block → 409 且提案仍 pending ──────────────────────────────


def test_accept_deep_is_blocked_by_the_gate_and_leaves_the_proposal_pending(env):
    http, factory, provider, jobs = env
    same = "主角在旧邮局里翻找同一批旧信件并回忆同一段往事"
    blocked = copy.deepcopy(GOOD)
    blocked["volumes"] = [
        {"title": "卷甲", "start": 1, "end": 2, "goal": same, "turn": same},
        {"title": "卷乙", "start": 3, "end": 4, "goal": same, "turn": same},
    ]
    provider.chat.return_value = json.dumps(blocked, ensure_ascii=False)
    proposal = post_propose(http).json()["proposal"]
    response = http.post(f"{PROPOSALS}/{proposal['id']}/accept", json={
        "base_fingerprint": proposal["base_fingerprint"], "deep": True})
    assert response.status_code == 409
    assert "提案未通过门禁" in response.json()["detail"]
    assert jobs == []
    with factory() as db:
        row = db.get(AssistantMessage, proposal["id"])
        assert row.payload["status"] == "pending"


def test_accept_deep_writes_the_gate_receipt_when_it_passes(env):
    http, factory, _, jobs = env
    proposal = post_propose(http).json()["proposal"]
    response = http.post(f"{PROPOSALS}/{proposal['id']}/accept", json={
        "base_fingerprint": proposal["base_fingerprint"], "deep": True})
    assert response.status_code == 200, response.text
    with factory() as db:
        row = db.get(AssistantMessage, proposal["id"])
        gate = row.payload["gate"]
        assert gate["status"] in ("pass", "warn")
        assert gate["source"] == "proposal_gate_v1"
        assert gate["generated_at"]
        assert row.payload["status"] == "pending"  # 成功后才置 accepted


def test_quick_accept_is_not_blocked_by_the_gate(env):
    """U3：`deep=false`（快速粗纲）不拦 —— 门禁的意义在「深入」。"""
    http, factory, provider, _ = env
    same = "主角在旧邮局里翻找同一批旧信件并回忆同一段往事"
    blocked = copy.deepcopy(GOOD)
    blocked["volumes"] = [
        {"title": "卷甲", "start": 1, "end": 2, "goal": same, "turn": same},
        {"title": "卷乙", "start": 3, "end": 4, "goal": same, "turn": same},
    ]
    provider.chat.return_value = json.dumps(blocked, ensure_ascii=False)
    proposal = post_propose(http).json()["proposal"]
    response = http.post(f"{PROPOSALS}/{proposal['id']}/accept", json={
        "base_fingerprint": proposal["base_fingerprint"], "deep": False})
    assert response.status_code == 200, response.text
    assert response.json()["proposal"]["status"] == "accepted"
    with factory() as db:
        assert db.get(Project, 1).outline  # 快速粗纲确实写了
