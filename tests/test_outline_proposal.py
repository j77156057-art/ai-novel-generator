# -*- coding: utf-8 -*-
"""大纲两段式提案态（C1–C6）：四道闸 / 落库 / 三动作 / 深入态衔接。

跑法：pytest tests/test_outline_proposal.py -q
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

from app.agents import story_plan_pipeline as pipeline
from app.db import Base, get_db
from app.generation import outline_proposal as lib
from app.generation import story_plan as story
from app.models import AssistantMessage, OutlineRun, Project
from app.routers import outline_proposal as router_module

URL = "/api/projects/1/outline-proposals"

GOOD = {
    "answer": "先给一版方向：主角要找回失约的人，代价是留下守渡口。",
    "overview": {
        "premise": "夜渡",
        "synopsis": "摆渡人失踪后，主角接下渡口，逐渐发现每一张旧船票都指向一桩未了的约定。",
        "ending": "主角留下守渡口",
    },
    "volumes": [
        {"title": "渡口", "start": 1, "end": 3, "goal": "接下渡口", "turn": "发现旧船票"},
        {"title": "旧约", "start": 4, "end": 6, "goal": "查清旧约", "turn": "决定留下"},
    ],
}


def payload(**over):
    data = copy.deepcopy(GOOD)
    data.update(over)
    return data


# ── 闸 1 / 闸 2：schema 与字数 ────────────────────────────────────────────


def test_gate1_rejects_unknown_fields():
    """闸 1：`extra="forbid"` —— 多一个键就 422，不静默丢弃。"""
    with pytest.raises(ValueError):
        lib.parse_proposal(json.dumps(payload(chapters=[{"chapter": 1}]), ensure_ascii=False))


def test_gate2_per_field_limits():
    """闸 2：synopsis ≤ 400、goal/turn ≤ 60、卷数 ≤ 8。"""
    too_long_synopsis = payload()
    too_long_synopsis["overview"]["synopsis"] = "长" * (lib.MAX_SYNOPSIS + 1)
    with pytest.raises(ValueError):
        lib.parse_proposal(json.dumps(too_long_synopsis, ensure_ascii=False))

    too_long_goal = payload()
    too_long_goal["volumes"][0]["goal"] = "长" * (lib.MAX_VOLUME_TEXT + 1)
    with pytest.raises(ValueError):
        lib.parse_proposal(json.dumps(too_long_goal, ensure_ascii=False))

    too_many = payload()
    too_many["volumes"] = [
        {"title": f"卷{i}", "start": i * 2 - 1, "end": i * 2, "goal": "推进", "turn": "变化"}
        for i in range(1, lib.MAX_VOLUMES + 2)
    ]
    with pytest.raises(ValueError):
        lib.parse_proposal(json.dumps(too_many, ensure_ascii=False))


def test_gate2_total_chars_excludes_titles():
    """V2 / U7：整份 ≤ 800 字，**不含**卷名 title。"""
    data = payload()
    data["volumes"][0]["title"] = "卷" * 200  # title 不计入
    assert lib.parse_proposal(json.dumps(data, ensure_ascii=False))

    bloated = payload()
    bloated["answer"] = "说" * 780
    with pytest.raises(ValueError) as caught:
        lib.parse_proposal(json.dumps(bloated, ensure_ascii=False))
    assert "800" in str(caught.value)


def test_volumes_must_be_contiguous_from_one():
    """分卷从 1 连续、不重叠、不留空；全书至少 2 章。"""
    gap = payload()
    gap["volumes"][1]["start"] = 5
    with pytest.raises(ValueError):
        lib.parse_proposal(json.dumps(gap, ensure_ascii=False))

    one_chapter = payload()
    one_chapter["volumes"] = [
        {"title": "独章", "start": 1, "end": 1, "goal": "开场", "turn": "收束"}]
    with pytest.raises(ValueError) as caught:
        lib.parse_proposal(json.dumps(one_chapter, ensure_ascii=False))
    assert "至少 2 章" in str(caught.value)


def test_gate3_system_prompt_forbids_chapter_detail():
    """闸 3：提示词明确「只出全书简介与分卷走向」。"""
    assert "只出全书简介与分卷走向" in lib.SYSTEM
    for word in ("不写章号级事件", "不写伏笔埋设与回收", "不写时间线"):
        assert word in lib.SYSTEM


# ── 闸 4：越界细节 ────────────────────────────────────────────────────────


def test_gate4_scan_finds_chapter_level_marks():
    leaky = payload(answer="第3章里主角会发现真相，伏笔在这里埋设。")
    proposal = lib.parse_proposal(json.dumps(leaky, ensure_ascii=False))
    violations = lib.scan_detail_leak(proposal)
    assert violations
    assert any("第3章" in item for item in violations)
    assert any("伏笔" in item for item in violations)


def test_gate4_does_not_scan_volume_titles():
    """卷名允许含「章」——闸 4 只扫 answer / overview / goal / turn。"""
    data = payload()
    data["volumes"][0]["title"] = "第三章的雨"
    proposal = lib.parse_proposal(json.dumps(data, ensure_ascii=False))
    assert lib.scan_detail_leak(proposal) == []


def test_gate4_retries_once_then_truncates_with_a_notice():
    """V4：偷跑响应 → 重试一次仍违规 → **截断 + 提示**，不静默放行。"""
    leaky = payload(answer="第3章里主角会发现真相，伏笔在这里埋设。")
    provider = Mock()
    provider.chat.side_effect = [json.dumps(leaky, ensure_ascii=False)] * 2
    proposal, info = lib.generate(provider, {"作品": "夜渡"})
    assert provider.chat.call_count == 2
    assert info["attempts"] == 2
    assert info["truncated"] is True
    assert info["violations"]
    assert lib.TRUNCATED_NOTE in proposal.answer
    assert "第3章" not in proposal.answer
    assert "伏笔" not in proposal.answer
    assert lib.scan_detail_leak(proposal) == []
    # 重试时把原因带回去了
    second_prompt = provider.chat.call_args_list[1].args[1]
    assert "重试" in second_prompt and "越界" in second_prompt


def test_gate4_accepts_a_clean_retry():
    """双向：第一次违规、第二次干净 → 采纳第二次，不截断。"""
    leaky = payload(answer="第3章里主角会发现真相。")
    provider = Mock()
    provider.chat.side_effect = [json.dumps(leaky, ensure_ascii=False),
                                 json.dumps(GOOD, ensure_ascii=False)]
    proposal, info = lib.generate(provider, {"作品": "夜渡"})
    assert info["attempts"] == 2
    assert info["truncated"] is False
    assert proposal.answer == GOOD["answer"]
    assert lib.TRUNCATED_NOTE not in proposal.answer


def test_generate_raises_when_the_model_never_returns_a_proposal():
    provider = Mock()
    provider.chat.side_effect = ["不是 JSON", "还不是 JSON"]
    with pytest.raises(ValueError):
        lib.generate(provider, {"作品": "夜渡"})


# ── to_architecture（V5 的机制） ──────────────────────────────────────────


def test_to_architecture_is_valid_and_deterministic():
    proposal = lib.parse_proposal(json.dumps(GOOD, ensure_ascii=False))
    first = lib.to_architecture(proposal)
    second = lib.to_architecture(proposal)
    assert first == second
    assert story.Architecture.model_validate(first)
    chapters = [event["chapter"] for event in first["timeline"]]
    assert chapters[0] == 1 and chapters[-1] == 6
    assert chapters == sorted(set(chapters))
    assert len(chapters) >= 2


def test_to_architecture_appends_the_closing_event_only_when_needed():
    proposal = lib.parse_proposal(json.dumps(GOOD, ensure_ascii=False))
    # 末卷 start=4、end=6 → 需要补一个第 6 章的收束事件
    assert [e["chapter"] for e in lib.to_architecture(proposal)["timeline"]] == [1, 4, 6]

    single = payload()
    single["volumes"] = [
        {"title": "全一", "start": 1, "end": 2, "goal": "开场", "turn": "收束"}]
    narrow = lib.parse_proposal(json.dumps(single, ensure_ascii=False))
    assert [e["chapter"] for e in lib.to_architecture(narrow)["timeline"]] == [1, 2]


# ── 端点 ──────────────────────────────────────────────────────────────────


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="夜渡", premise="摆渡人失踪", plot_bible={},
                    outline=[], target_length=20000),
            Project(id=2, title="别的书", plot_bible={}, outline=[]),
        ])
    app = FastAPI()
    app.include_router(router_module.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep

    provider = Mock()
    provider.chat.side_effect = [json.dumps(GOOD, ensure_ascii=False)] * 8
    import app.llm.provider as provider_module

    monkeypatch.setattr(provider_module, "get_assistant_provider", lambda: provider)

    jobs: list[tuple[int, int]] = []
    import app.routers.story_plan as story_router

    monkeypatch.setattr(story_router, "run_deep_story_plan_job",
                        lambda job_id, pid: jobs.append((job_id, pid)))
    with TestClient(app) as http:
        yield http, factory, provider, jobs
    engine.dispose()


def _create(http, **over):
    body = {"request_id": uuid4().hex, "message": "先出一版方向"}
    body.update(over)
    return http.post(URL, json=body)


def test_create_proposal_does_not_touch_outline_or_story_active(env):
    """V3：确认前 `project.outline` 与 `story_active` 均无变化。"""
    http, factory, _, _ = env
    response = _create(http)
    assert response.status_code == 200, response.text
    proposal = response.json()["proposal"]
    assert proposal["status"] == "pending"
    assert proposal["synthesized_timeline"] is True
    assert proposal["source"] == "http"
    with factory() as db:
        assert db.get(Project, 1).outline == []
        assert db.scalar(select(AssistantMessage).where(
            AssistantMessage.kind == story.ACTIVE)) is None
        row = db.get(AssistantMessage, proposal["id"])
        assert row.kind == lib.KIND
        assert row.dedupe_key.startswith("outline-proposal:")


def test_create_proposal_is_idempotent_and_signature_checked(env):
    http, factory, _, _ = env
    body = {"request_id": uuid4().hex, "message": "先出一版方向"}
    first = http.post(URL, json=body)
    again = http.post(URL, json=body)
    assert first.json() == again.json()
    conflict = http.post(URL, json={**body, "message": "换个方向"})
    assert conflict.status_code == 409
    with factory() as db:
        assert len(db.scalars(select(AssistantMessage).where(
            AssistantMessage.kind == lib.KIND)).all()) == 1


def test_agent_side_create_rejects_detail_leak(env):
    """闸 4 降级：agent 已产出提案时，服务端校验并**拒绝建卡**（不静默放行）。"""
    http, factory, _, _ = env
    leaky = payload(answer="第3章里主角会发现真相，伏笔在这里埋设。")
    response = _create(http, **leaky)
    assert response.status_code == 422
    assert "越界写了章级细节" in response.json()["detail"]
    with factory() as db:
        assert db.scalars(select(AssistantMessage).where(
            AssistantMessage.kind == lib.KIND)).all() == []


def test_agent_side_create_persists_a_clean_proposal(env):
    http, factory, _, _ = env
    response = _create(http, **GOOD)
    assert response.status_code == 200, response.text
    assert response.json()["proposal"]["source"] == "agent"
    assert response.json()["proposal"]["status"] == "pending"


def test_list_and_reject_leave_the_outline_alone(env):
    http, factory, _, _ = env
    created = _create(http).json()["proposal"]
    listed = http.get(URL).json()["proposals"]
    assert [item["id"] for item in listed] == [created["id"]]
    rejected = http.post(f"{URL}/{created['id']}/reject").json()["proposal"]
    assert rejected["status"] == "rejected"
    with factory() as db:
        assert db.get(Project, 1).outline == []


def test_edit_keeps_the_proposal_pending(env):
    """Q6：作者手改简介/走向，改完仍 `pending`。"""
    http, factory, _, _ = env
    created = _create(http).json()["proposal"]
    edited = copy.deepcopy(GOOD)
    edited["overview"]["synopsis"] = "作者自己改过的简介。"
    response = http.put(f"{URL}/{created['id']}",
                        json={"overview": edited["overview"],
                              "volumes": edited["volumes"]})
    assert response.status_code == 200, response.text
    assert response.json()["proposal"]["status"] == "pending"
    assert response.json()["proposal"]["overview"]["synopsis"] == "作者自己改过的简介。"
    with factory() as db:
        assert db.get(Project, 1).outline == []


def test_edit_rejects_detail_leak(env):
    http, _, _, _ = env
    created = _create(http).json()["proposal"]
    edited = copy.deepcopy(GOOD)
    edited["volumes"][0]["goal"] = "第3章埋设伏笔"
    response = http.put(f"{URL}/{created['id']}",
                        json={"overview": edited["overview"],
                              "volumes": edited["volumes"]})
    assert response.status_code == 422


def test_revise_creates_a_new_pending_proposal_and_supersedes_the_old(env):
    """V6：「改一改」多轮后仍为提案态，且不构造细节。"""
    http, factory, provider, _ = env
    first = _create(http).json()["proposal"]
    revised = http.post(f"{URL}/{first['id']}/revise",
                        json={"request_id": uuid4().hex, "message": "再收一点"})
    assert revised.status_code == 200, revised.text
    fresh = revised.json()["proposal"]
    assert fresh["id"] != first["id"]
    assert fresh["status"] == "pending"
    assert fresh["parent_proposal_id"] == first["id"]
    assert revised.json()["previous"]["status"] == "superseded"

    second = http.post(f"{URL}/{fresh['id']}/revise",
                       json={"request_id": uuid4().hex, "message": "再改一版"})
    assert second.json()["proposal"]["status"] == "pending"
    assert second.json()["proposal"]["parent_proposal_id"] == fresh["id"]
    with factory() as db:
        assert db.get(Project, 1).outline == []
        assert db.scalar(select(AssistantMessage).where(
            AssistantMessage.kind == story.ACTIVE)) is None


def test_accept_rejects_a_stale_fingerprint(env):
    http, _, _, _ = env
    created = _create(http).json()["proposal"]
    response = http.post(f"{URL}/{created['id']}/accept",
                         json={"base_fingerprint": "0" * 64, "deep": False})
    assert response.status_code == 409
    assert "过期" in response.json()["detail"]


def test_accept_quick_writes_the_outline(env):
    """Q5：`deep=false` 走快速粗纲 —— 这时才写 `project.outline`。"""
    http, factory, _, _ = env
    created = _create(http).json()["proposal"]
    response = http.post(f"{URL}/{created['id']}/accept",
                         json={"base_fingerprint": created["base_fingerprint"],
                               "deep": False})
    assert response.status_code == 200, response.text
    assert response.json()["proposal"]["status"] == "accepted"
    assert response.json()["job"] is None
    with factory() as db:
        outline = db.get(Project, 1).outline
        assert len(outline) == 2
        assert "渡口" in outline[0] and "旧约" in outline[1]


def test_accept_deep_enqueues_a_job_carrying_the_proposal_id(env):
    """Q5：`deep=true` 走 `/story-room/deep`，job 里带着 proposal_id。"""
    http, factory, _, jobs = env
    created = _create(http).json()["proposal"]
    response = http.post(f"{URL}/{created['id']}/accept",
                         json={"base_fingerprint": created["base_fingerprint"],
                               "deep": True})
    assert response.status_code == 200, response.text
    assert response.json()["job"]["status"] == "pending"
    assert jobs and jobs[0][1] == 1
    with factory() as db:
        run = db.get(OutlineRun, jobs[0][0])
        payload_data = json.loads(run.result_json)
        assert payload_data["proposal_id"] == created["id"]
        # `proposal_id` 不进 request（Turn 是 extra=forbid）
        assert "proposal_id" not in payload_data["request"]
        # 确认前不写大纲
        assert db.get(Project, 1).outline == []


def test_accept_twice_is_rejected(env):
    http, _, _, _ = env
    created = _create(http).json()["proposal"]
    body = {"base_fingerprint": created["base_fingerprint"], "deep": False}
    assert http.post(f"{URL}/{created['id']}/accept", json=body).status_code == 200
    assert http.post(f"{URL}/{created['id']}/accept", json=body).status_code == 409


def test_proposal_endpoints_are_project_scoped(env):
    http, _, _, _ = env
    created = _create(http).json()["proposal"]
    assert http.get("/api/projects/2/outline-proposals").json()["proposals"] == []
    assert http.post(f"/api/projects/2/outline-proposals/{created['id']}/reject"
                     ).status_code == 404


# ── V5：确认后 pipeline 不重复调 architecture ─────────────────────────────


PLAN = {
    "overview": {"premise": "夜渡", "synopsis": "寻找失踪的摆渡人", "ending": "主角留下守渡口"},
    "volumes": [{"title": "渡口", "start": 1, "end": 6, "goal": "找到摆渡人",
                 "turn": "发现渡船载着旧事"}],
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


def _artifacts(plan=None, *, with_architecture=True):
    plan = copy.deepcopy(plan or PLAN)
    out = {
        "characters": {"characters": plan["characters"]},
        "relationships": {"relationships": plan["relationships"]},
        "threads": {"threads": plan["threads"]},
    }
    if with_architecture:
        out["architecture"] = {key: plan[key]
                               for key in ("overview", "volumes", "timeline")}
    return out


def _run_pipeline(monkeypatch, artifacts):
    roles: list[str] = []

    def phase(_provider, context, role):
        roles.append(role)
        if role == "architecture":
            return {key: copy.deepcopy(PLAN[key])
                    for key in ("overview", "volumes", "timeline")}
        if role == "characters":
            return {"characters": copy.deepcopy(PLAN["characters"])}
        if role == "relationships":
            return {"relationships": copy.deepcopy(PLAN["relationships"])}
        if role == "threads":
            return {"threads": copy.deepcopy(PLAN["threads"])}
        return {"findings": []}

    monkeypatch.setattr(pipeline, "_phase", phase)

    def model_json(_provider, _system, _user, parser, **_kwargs):
        if _system.startswith(pipeline._BLUEPRINT_REVIEW):
            return parser('{"findings": []}'), []
        raw = json.dumps({"answer": "理清动机", "memo": "保留未定问题",
                          "patch": {"overview.synopsis": PLAN["overview"]["synopsis"]}},
                         ensure_ascii=False)
        return parser(raw), []

    monkeypatch.setattr(pipeline, "model_json", model_json)
    monkeypatch.setattr(pipeline, "_expand_chapters",
                        lambda *a, **k: ["第1章《旧船票》：阿澄来到渡口"])
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))
    pipeline.run(object(), {"作品": "夜渡", "project": object(), "existing_outline": []},
                 artifacts, lambda stage, saved: None)
    return roles


def test_v5_preset_architecture_skips_the_architecture_phase(monkeypatch):
    """V5：`to_architecture()` 预置进 artifacts → pipeline 不再调 architecture。"""
    proposal = lib.parse_proposal(json.dumps(GOOD, ensure_ascii=False))
    artifacts = _artifacts(with_architecture=False)
    artifacts["architecture"] = lib.to_architecture(proposal)
    roles = _run_pipeline(monkeypatch, artifacts)
    assert "architecture" not in roles


def test_v5_control_without_preset_does_call_architecture(monkeypatch):
    """双向：不预置时 architecture 阶段照常被调用（证明上一条不是假绿）。"""
    roles = _run_pipeline(monkeypatch, _artifacts(with_architecture=False))
    assert "architecture" in roles


# ── agent 工具侧（C2） ────────────────────────────────────────────────────


def test_action_proposals_tables_stay_in_sync():
    """⑦ 三条模块级 assert 之外，再显式核一遍五张表都认识 propose_outline。"""
    from app.agents import action_proposals as ap

    assert "propose_outline" in ap.ACTION_KINDS
    assert "propose_outline" in ap.PRECONDITIONS
    assert "propose_outline" in ap.EXECUTORS
    assert "propose_outline" in ap.ACTION_ENDPOINTS
    assert ap.ACTION_ENDPOINTS["propose_outline"] == \
        "/api/projects/{project_id}/outline-proposals"


def test_build_action_body_for_propose_outline():
    from app.agents import action_proposals as ap

    body = ap.build_action_body("propose_outline", 1, answer=GOOD["answer"],
                                overview=GOOD["overview"], volumes=GOOD["volumes"],
                                request_id="req-12345678")
    assert body["answer"] == GOOD["answer"]
    assert body["overview"] == GOOD["overview"]
    assert body["volumes"] == GOOD["volumes"]
    assert body["request_id"] == "req-12345678"
    with pytest.raises(ap.ActionProposalError):
        ap.build_action_body("propose_outline", 1, answer="", overview=None, volumes=[])


def test_precondition_propose_outline_tracks_pending_proposals(env):
    """前提里带「待确认提案」——挂着一份时前提就变了。"""
    from app.agents import action_proposals as ap

    http, factory, _, _ = env
    with factory() as db:
        project = db.get(Project, 1)
        before, _ = ap.precondition_now(db, project, "propose_outline")
    created = _create(http).json()["proposal"]
    with factory() as db:
        project = db.get(Project, 1)
        after, note = ap.precondition_now(db, project, "propose_outline")
    assert before != after
    assert "待确认的提案" in note
    assert created["id"]


def test_propose_outline_tool_is_visible_to_the_model():
    from app.agents.registry import _MODEL_TOOL_PARAMETERS

    spec = _MODEL_TOOL_PARAMETERS["propose_action"]
    assert "propose_outline" in spec["properties"]["kind"]["enum"]
    for key in ("answer", "overview", "volumes"):
        assert key in spec["properties"]


# ── B4-O1：在飞时重复 accept 不再排第二个 job ───────────────────────────


def _in_flight_runs(factory, status=None):
    with factory() as db:
        rows = db.scalars(select(OutlineRun)).all()
        if status is not None:
            for row in rows:
                row.status = status
            db.commit()
        return list(rows)


def test_second_accept_while_in_flight_is_409_and_keeps_one_run(env):
    """B4-O1：深构造在飞时连点 accept → 409，库里仍只有 1 个 OutlineRun。"""
    http, factory, _, jobs = env
    created = _create(http).json()["proposal"]
    body = {"base_fingerprint": created["base_fingerprint"], "deep": True}
    assert http.post(f"{URL}/{created['id']}/accept", json=body).status_code == 200
    second = http.post(f"{URL}/{created['id']}/accept", json=body)
    assert second.status_code == 409
    assert "正在进行中" in second.json()["detail"]
    assert len(_in_flight_runs(factory)) == 1
    assert len(jobs) == 1
    # 提案仍是 pending（成功后才会置 accepted），作者没有失去重试能力
    assert http.get(URL).json()["proposals"][0]["status"] == "pending"


def test_accept_is_also_blocked_while_the_run_is_running(env):
    http, factory, _, _ = env
    created = _create(http).json()["proposal"]
    body = {"base_fingerprint": created["base_fingerprint"], "deep": True}
    assert http.post(f"{URL}/{created['id']}/accept", json=body).status_code == 200
    _in_flight_runs(factory, status="running")
    assert http.post(f"{URL}/{created['id']}/accept", json=body).status_code == 409


def test_failed_run_does_not_block_a_retry(env):
    """双向：失败的 run 不在飞 → 允许再排一个（否则失败一次就永久卡死）。"""
    http, factory, _, jobs = env
    created = _create(http).json()["proposal"]
    body = {"base_fingerprint": created["base_fingerprint"], "deep": True}
    assert http.post(f"{URL}/{created['id']}/accept", json=body).status_code == 200
    _in_flight_runs(factory, status="failed")
    retry = http.post(f"{URL}/{created['id']}/accept", json=body)
    assert retry.status_code == 200, retry.text
    assert len(_in_flight_runs(factory)) == 2
    assert len(jobs) == 2


def test_success_run_does_not_block_another_accept_either(env):
    """`success` 也不在飞（正常流程里提案此时已是 accepted）。"""
    http, factory, _, _ = env
    created = _create(http).json()["proposal"]
    body = {"base_fingerprint": created["base_fingerprint"], "deep": True}
    http.post(f"{URL}/{created['id']}/accept", json=body)
    _in_flight_runs(factory, status="success")
    assert http.post(f"{URL}/{created['id']}/accept", json=body).status_code == 200


def test_another_proposals_in_flight_run_does_not_block_this_one(env):
    http, factory, _, _ = env
    first = _create(http).json()["proposal"]
    second = _create(http).json()["proposal"]
    assert http.post(f"{URL}/{first['id']}/accept", json={
        "base_fingerprint": first["base_fingerprint"], "deep": True}).status_code == 200
    response = http.post(f"{URL}/{second['id']}/accept", json={
        "base_fingerprint": second["base_fingerprint"], "deep": True})
    assert response.status_code == 200, response.text
    assert len(_in_flight_runs(factory)) == 2


def test_quick_path_is_also_blocked_while_a_deep_run_is_in_flight(env):
    """口径统一：有在飞深入构造时，这份提案暂时不可再操作——快速路径也挡。

    否则同一份提案被「接受」两次、两种模式并存（`project.outline` 与
    `story_turn` + `story_active`），作者看到两份不一致的大纲来源。
    """
    http, factory, _, _ = env
    created = _create(http).json()["proposal"]
    http.post(f"{URL}/{created['id']}/accept", json={
        "base_fingerprint": created["base_fingerprint"], "deep": True})
    quick = http.post(f"{URL}/{created['id']}/accept", json={
        "base_fingerprint": created["base_fingerprint"], "deep": False})
    assert quick.status_code == 409
    assert "正在进行中" in quick.json()["detail"]
    # 提案仍是 pending、大纲仍未写、没有多排第二个 run
    assert len(_in_flight_runs(factory)) == 1
    assert http.get(URL).json()["proposals"][0]["status"] == "pending"
    with factory() as db:
        assert db.get(Project, 1).outline == []


def test_quick_path_with_no_in_flight_run_still_goes_through(env):
    """双向：没有在飞 run 时 `deep=false` 照常 200（这道闸只挡在飞期间）。"""
    http, factory, _, _ = env
    created = _create(http).json()["proposal"]
    quick = http.post(f"{URL}/{created['id']}/accept", json={
        "base_fingerprint": created["base_fingerprint"], "deep": False})
    assert quick.status_code == 200, quick.text
    assert quick.json()["job"] is None
    assert quick.json()["proposal"]["status"] == "accepted"
    assert len(_in_flight_runs(factory)) == 0
    with factory() as db:
        assert len(db.get(Project, 1).outline) == 2


def test_quick_accept_still_works_on_a_fresh_proposal(env):
    http, factory, _, jobs = env
    created = _create(http).json()["proposal"]
    response = http.post(f"{URL}/{created['id']}/accept", json={
        "base_fingerprint": created["base_fingerprint"], "deep": False})
    assert response.status_code == 200
    assert len(_in_flight_runs(factory)) == 0
    assert jobs == []


def test_b4_o2_clean_retry_clears_previous_violations():
    """B4-O2：干净返回时 `info["violations"]` 必须是空的，不是上一轮残留。"""
    leaky = payload(answer="第3章里主角会发现真相，伏笔在这里埋设。")
    provider = Mock()
    provider.chat.side_effect = [json.dumps(leaky, ensure_ascii=False),
                                 json.dumps(GOOD, ensure_ascii=False)]
    _, info = lib.generate(provider, {"作品": "夜渡"})
    assert info["truncated"] is False
    assert info["violations"] == []
    assert info["attempts"] == 2
