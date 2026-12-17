"""候选改稿的接口契约。每个 HTTP 请求使用独立会话，断言读取已提交的数据。"""
from __future__ import annotations

from hashlib import sha256
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.dialog import rollback
from app.agents.dialog.snapshot import bible_hash
from app.assistant_store import list_messages
from app.db import Base, get_db
from app.models import AssistantMessage, Generation, GenerationSnapshot, Project
from app.routers import assistant_feedback, assistant_snapshot, revision_studio
from app.routers import generation
from app.generation import edit_review
from app.models import ForeshadowLedger


ORIGINAL = "林秋拆开了信。"
REVISED = "她把信翻到背面，指尖悬在封蜡上。"
NOTE = "保留封蜡，用动作代替情绪。"
VERSION = sha256(ORIGINAL.encode()).hexdigest()
URL = "/api/projects/1/generations/11/revisions"


@pytest.fixture
def sessions():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="潮汐邮局", plot_bible={"characters": [{"name": "林秋"}]}),
            Project(id=2, title="另一部书"),
            AssistantMessage(project_id=1, role="user", kind="plain", text="聊一聊结尾。"),
        ])
        # 故意给不同段、不同书相同原文，确保不能只按正文哈希认领候选。
        for pid, gid, no in [(1, 11, 1), (1, 12, 2), (2, 21, 1)]:
            db.add(Generation(
                id=gid, project_id=pid, segment_no=no, text=ORIGINAL,
                summary={"text": "林秋拆信"}, materials_json='[{"id":7}]',
            ))
    try:
        yield factory
    finally:
        engine.dispose()


@pytest.fixture
def propose(monkeypatch):
    model = Mock(return_value=REVISED)
    monkeypatch.setattr(revision_studio, "_propose", model)
    return model


@pytest.fixture
def resync(monkeypatch):
    callback = Mock(return_value={"errors": []})
    monkeypatch.setattr(revision_studio, "_resync_after_manual_edit", callback)
    return callback


@pytest.fixture
def client(sessions, propose, resync):
    app = FastAPI()
    app.include_router(revision_studio.router)
    app.include_router(generation.router)
    app.include_router(assistant_snapshot.router)
    app.include_router(assistant_feedback.router)

    def open_session():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = open_session
    with TestClient(app) as http:
        yield http


def _request(**changes):
    return {"request_id": uuid4().hex, "instruction": NOTE, "base_version": VERSION, **changes}


def _item(response):
    assert response.is_success, response.text
    return response.json()["item"]


def _decide(client, item, decision, url=URL):
    return client.post(f"{url}/{item['id']}/decide", json={"decision": decision})


def _assert_no_publication(sessions, expected=ORIGINAL):
    with sessions() as db:
        assert db.get(Generation, 11).text == expected
        assert db.scalar(select(GenerationSnapshot.id)) is None


@pytest.fixture
def linked(client, sessions, monkeypatch):
    with sessions.begin() as db:
        db.get(Generation, 11).chapter_range = "第1章"
        db.get(Generation, 12).chapter_range = "第2章"
        db.add(Generation(project_id=1, id=13, segment_no=3, chapter_range="第3章", text=ORIGINAL))
        db.add(ForeshadowLedger(project_id=1, title="邮戳", planted_chapter=1, planned_chapter=3))
    monkeypatch.setattr(generation, "_resync_after_manual_edit", lambda *a: {"errors": []})
    monkeypatch.setattr(revision_studio, "get_llm_provider", lambda: object())
    changed = client.patch("/api/generations/1/11", json={"text": "林秋把唯一的信烧掉了。"})
    assert changed.is_success, changed.text
    target, = changed.json()["review_targets"]
    assert target["id"] == 13 and target["topics"] == ["伏笔 · 邮戳"]
    return dict(source_version=changed.json()["text_version"], target_id=13)


@pytest.mark.parametrize("outcome", ["apply", "discard", "stale", "clear", "timeout", "changed_during"])
def test_review_linked_edit(client, sessions, linked, monkeypatch, outcome):
    def inspect(*args):
        if outcome == "changed_during":
            with sessions.begin() as db:
                db.get(Generation, 11).text = "另一份前稿。"
        if outcome == "timeout":
            raise TimeoutError()
        if outcome == "clear":
            return "clear", None, None
        return "pending", REVISED, dict(basis="原信已经烧毁")
    model = Mock(side_effect=inspect)
    monkeypatch.setattr(edit_review, "inspect", model)
    url = URL + "/review-edit"
    assert client.post(url, json={**linked, "target_id": 21}).status_code == 404
    assert client.post(url, json={**linked, "source_version": VERSION}).status_code == 409
    response = client.post(url, json=linked)
    if outcome in ("timeout", "changed_during"):
        assert response.status_code == (502 if outcome == "timeout" else 409)
        if outcome == "timeout":
            model.side_effect = None
            model.return_value = ("clear", None, None)
            assert _item(client.post(url, json=linked))["status"] == "clear"
        return
    item = _item(response)
    assert _item(client.post(url, json=linked))["id"] == item["id"]
    assert model.call_count == 1
    target_url = URL.replace("/11/", "/13/")
    with sessions() as db:
        assert db.get(Generation, 13).text == ORIGINAL
        assert len(list_messages(db, 1)) == 1
    if outcome == "clear":
        assert not client.get(target_url).json()["items"]
        return
    assert item["status"] == "pending"
    if outcome == "stale":
        with sessions.begin() as db:
            db.get(Generation, 11).text = "前章又有变化。"
        assert client.get(target_url).json()["items"][0]["context_changed"]
        assert _decide(client, item, "apply", target_url).status_code == 409
        return
    _item(_decide(client, item, outcome, target_url))
    with sessions() as db:
        assert db.get(Generation, 13).text == (REVISED if outcome == "apply" else ORIGINAL)
        assert (db.scalar(select(GenerationSnapshot.id)) is not None) == (outcome == "apply")


def test_repeat_guard_counts_only_added_repetition():
    line = "叶岚看着窗外的天色，说早点来也别赶在开门前。"
    assert edit_review._new_repeat(line, line + line.replace("，", "。"))
    assert not edit_review._new_repeat(line * 2, line * 2 + "她走了。")


def test_indent_and_zone_survive_refresh_and_publication(client, sessions):
    text = "　　第一行。\r\n　　第二行。"
    draft = _item(client.post(URL, json=_request(text=text)))
    assert draft["text"] == text.replace("\r\n", "\n")
    assert client.get(URL).json()["items"][0]["created_at"].endswith("+00:00")
    assert client.post(URL, json=_request(text="　 \r\n ")).status_code == 422
    _item(_decide(client, draft, "apply"))
    with sessions() as db:
        assert db.get(Generation, 11).text == draft["text"]


def test_decisions_follow_only_prompted_rule_and_version(client, sessions, propose, monkeypatch):
    monkeypatch.setattr(rollback, "_rebuild_derived", lambda *_: {})
    with sessions.begin() as db:
        rule = AssistantMessage(project_id=1, kind="creative_feedback", role="user", text="动作",
                                payload={"preference": "多写动作", "feedback": "accepted"})
        db.add(rule)
        db.flush()
        rule_id = rule.id

    def stats():
        return client.get("/api/assistant/creative-feedback?project_id=1").json()["items"][0]["decisions"]

    _item(_decide(client, _item(client.post(URL, json=_request(text=REVISED))), "discard"))
    assert stats() == dict(applied=0, discarded=0, undone=0)
    _item(_decide(client, _item(client.post(URL, json=_request())), "discard"))
    assert "多写动作" in propose.call_args.args[0]["本书偏好"]
    applied = _item(_decide(client, _item(client.post(URL, json=_request())), "apply"))
    assert stats() == dict(applied=1, discarded=1, undone=0)
    assert client.post("/api/assistant/snapshots/rollback", json={
        "project_id": 1, "snapshot_id": applied["snapshot_id"],
    }).is_success
    assert stats() == dict(applied=0, discarded=1, undone=1)
    with sessions.begin() as db:
        row = db.get(AssistantMessage, rule_id)
        row.payload = {**row.payload, "preference": "少写动作"}
    assert stats() == dict(applied=0, discarded=0, undone=0)


def test_proposal_is_private_recoverable_and_idempotent(client, sessions, propose, resync):
    body = _request()
    pending = _item(client.post(URL, json=body))
    assert pending["status"] == "pending"
    assert pending["text"] == REVISED
    assert pending["base_version"] == VERSION
    assert pending["instruction"] == NOTE
    context = propose.call_args.args[0]
    assert "本章全书计划" in context
    assert "林秋" in context["人物与场景连续性参照"]
    assert _item(client.post(URL, json=body))["id"] == pending["id"]
    assert client.post(URL, json={**body, "instruction": "换成另一件事。"}).status_code == 409
    assert client.post(URL, json={**body, "text": "手写的另一篇。"}).status_code == 409
    propose.assert_called_once()
    resync.assert_not_called()
    _assert_no_publication(sessions)
    items = client.get(URL).json()["items"]
    assert [(row["id"], row["text"], row["status"]) for row in items] == [
        (pending["id"], REVISED, "pending"),
    ]
    with sessions() as db:
        assert [m.text for m in list_messages(db, 1, limit=1)] == ["聊一聊结尾。"]


def test_candidate_cannot_apply_after_authoritative_plan_changes(client, sessions, monkeypatch, resync):
    contexts = iter([
        {"chapter_plan": "第一章的作者计划", "runtime_prompt": "角色目标", "fingerprint": "plan-v1"},
        {"chapter_plan": "改过的第一章计划", "runtime_prompt": "角色目标", "fingerprint": "plan-v2"},
    ])
    monkeypatch.setattr(revision_studio, "_authoritative_context", lambda *a: next(contexts))
    draft = _item(client.post(URL, json=_request(text=REVISED)))

    response = _decide(client, draft, "apply")

    assert response.status_code == 409
    assert "计划或角色状态已经变化" in response.text
    _assert_no_publication(sessions)
    resync.assert_not_called()


def test_candidate_history_marks_authoritative_plan_changes(client, monkeypatch):
    contexts = iter([
        {"chapter_plan": "原计划", "runtime_prompt": "角色目标", "fingerprint": "plan-v1"},
        {"chapter_plan": "新计划", "runtime_prompt": "角色目标", "fingerprint": "plan-v2"},
    ])
    monkeypatch.setattr(revision_studio, "_authoritative_context", lambda *a: next(contexts))
    _item(client.post(URL, json=_request(text=REVISED)))

    row = client.get(URL).json()["items"][0]

    assert row["context_changed"] is True
    assert row["context_change_reason"] == "全书计划或角色状态已变化"


def test_model_candidate_invalidates_when_confirmed_preferences_change(client, sessions, resync):
    with sessions.begin() as db:
        rule = AssistantMessage(
            project_id=1, kind="creative_feedback", role="user", text="语气偏好",
            payload={"preference": "少用感叹号", "feedback": "accepted"},
        )
        db.add(rule)
        db.flush()
        rule_id = rule.id

    draft = _item(client.post(URL, json=_request()))
    with sessions.begin() as db:
        row = db.get(AssistantMessage, rule_id)
        row.payload = {**row.payload, "preference": "对白保持克制"}

    history = client.get(URL).json()["items"][0]
    assert history["context_changed"] is True
    assert history["context_change_reason"] == "作者确认的写作偏好已变化"
    response = _decide(client, draft, "apply")

    assert response.status_code == 409
    assert "写作偏好已经变化" in response.text
    _assert_no_publication(sessions)
    resync.assert_not_called()


def test_apply_records_reversible_snapshot_once(client, sessions, propose, resync):
    draft = _item(client.post(URL, json=_request(text=REVISED)))
    propose.assert_not_called()
    _assert_no_publication(sessions)
    assert _item(_decide(client, draft, "apply"))["status"] == "applied"
    assert _item(_decide(client, draft, "apply"))["status"] == "applied"
    assert _decide(client, draft, "discard").status_code == 409
    resync.assert_called_once()
    with sessions() as db:
        assert db.get(Generation, 11).text == REVISED
        assert db.get(Generation, 12).text == ORIGINAL
        snap = db.scalars(select(GenerationSnapshot)).one()
        assert (snap.project_id, snap.generation_id, snap.segment_no) == (1, 11, 1)
        assert (snap.status, snap.before_text, snap.after_text) == ("applied", ORIGINAL, REVISED)
        assert snap.before_hash == VERSION
        assert snap.after_hash == sha256(REVISED.encode()).hexdigest()
        assert snap.before_summary == {"text": "林秋拆信"}
        assert snap.before_materials_json == '[{"id":7}]'
        assert snap.bible_hash == bible_hash(db.get(Project, 1))


def test_discard_is_terminal_and_keeps_original(client, sessions, resync):
    draft = _item(client.post(URL, json=_request(text=REVISED)))
    assert _item(_decide(client, draft, "discard"))["status"] == "discarded"
    assert _decide(client, draft, "apply").status_code == 409
    resync.assert_not_called()
    _assert_no_publication(sessions)


def test_stale_version_cannot_generate_or_replace_newer_work(client, sessions, propose, resync):
    draft = _item(client.post(URL, json=_request(text=REVISED)))
    newer = "作者已在别处改动了本段。"
    with sessions.begin() as db:
        db.get(Generation, 11).text = newer
    assert client.post(URL, json=_request()).status_code == 409
    assert _decide(client, draft, "apply").status_code == 409
    propose.assert_not_called()
    resync.assert_not_called()
    _assert_no_publication(sessions, newer)


def test_candidate_belongs_to_one_project_and_generation(client, sessions, propose, resync):
    draft = _item(client.post(URL, json=_request(text=REVISED)))
    wrong_owner = "/api/projects/2/generations/11/revisions"
    assert client.get(wrong_owner).status_code == 404
    assert client.post(wrong_owner, json=_request()).status_code == 404
    for other in ("/api/projects/1/generations/12/revisions", "/api/projects/2/generations/21/revisions"):
        assert client.get(other).json()["items"] == []
        for decision in ("apply", "discard"):
            assert _decide(client, draft, decision, other).status_code == 404
    assert client.get(URL).json()["items"][0]["status"] == "pending"
    propose.assert_not_called()
    resync.assert_not_called()
    _assert_no_publication(sessions)


@pytest.mark.parametrize("change", ["previous", "following", "bible"])
def test_context_drift_invalidates_candidate(client, sessions, change, resync):
    url = "/api/projects/1/generations/12/revisions"
    with sessions.begin() as db:
        db.add(Generation(id=13, project_id=1, segment_no=3, text="老周接过信。"))
    draft = _item(client.post(url, json=_request(text=REVISED)))
    assert client.get(url).json()["items"][0]["context_changed"] is False
    with sessions.begin() as db:
        if change == "bible":
            db.get(Project, 1).plot_bible = {"characters": [{"name": "林冬"}]}
        else:
            db.get(Generation, 11 if change == "previous" else 13).text = "作者换了个铺垫。"
    assert client.get(url).json()["items"][0]["context_changed"] is True
    assert _decide(client, draft, "apply", url).status_code == 409
    with sessions() as db:
        assert db.get(Generation, 12).text == ORIGINAL
        assert db.scalar(select(GenerationSnapshot.id)) is None
    resync.assert_not_called()


def test_candidate_history_cursor_survives_new_edits(client, sessions):
    ids = [_item(client.post(URL, json=_request(text=f"候选 {n}。")))["id"] for n in range(14)]
    first = client.get(URL).json()
    assert first["before_id"] == first["items"][-1]["id"]
    _item(client.post(URL, json=_request(text="翻页时又加一版。")))
    second = client.get(URL, params={"before_id": first["before_id"]}).json()
    assert second["before_id"] is None
    assert [r["id"] for r in first["items"] + second["items"]] == ids[::-1]
    _assert_no_publication(sessions)


def test_model_failure_never_publishes_partial_work(client, sessions, propose, resync):
    propose.side_effect = RuntimeError("unexpected-provider-details")
    failure = client.post(URL, json=_request())
    assert failure.status_code == 502
    assert "unexpected-provider-details" not in failure.text
    row, = client.get(URL).json()["items"]
    assert row["status"] == "failed"
    assert _decide(client, row, "apply").status_code == 409
    _assert_no_publication(sessions)
    resync.assert_not_called()
    assert _item(client.post(URL, json=_request(text=REVISED)))["status"] == "pending"
    propose.assert_called_once()


def test_existing_rollback_endpoint_restores_original_and_footnotes(client, sessions, monkeypatch):
    monkeypatch.setattr(rollback, "_rebuild_derived", lambda *_: {})
    with sessions.begin() as db:
        gen = db.get(Generation, 11)
        gen.quality_json = '{"truncated": true}'
        gen.review_json = '{"old": true}'
        gen.prompt_json = '{"version": 1}'
        gen.authority_json = '{"title": "旧稿"}'
    draft = _item(client.post(URL, json=_request(text=REVISED)))
    applied = _item(_decide(client, draft, "apply"))
    with sessions() as db:
        assert db.get(Generation, 11).materials_json is None
    response = client.post("/api/assistant/snapshots/rollback", json={
        "project_id": 1, "snapshot_id": applied["snapshot_id"],
    })
    assert response.status_code == 200, response.text
    assert response.json()["text_hash"] == VERSION
    with sessions() as db:
        gen = db.get(Generation, 11)
        assert gen.text == ORIGINAL
        assert gen.summary == {"text": "林秋拆信"}
        assert gen.materials_json == '[{"id":7}]'
        assert gen.source == "ai"
        assert gen.quality_json == '{"truncated": true}'
        assert gen.review_json == '{"old": true}'
        assert gen.prompt_json == '{"version": 1}'
        assert gen.authority_json == '{"title": "旧稿"}'
        assert [m.kind for m in list_messages(db, 1)] == ["plain"]


def test_rollback_derived_rechecks_restored_segments(sessions, monkeypatch):
    import app.generation.engine as engine_mod
    import app.kg.build as kg_build

    report = {"version": "narrative-runtime-v1", "status": "warn", "checks": {}}
    monkeypatch.setattr(engine_mod, "rebuild_summary_tree", lambda *_: {"rebuilt": True})
    monkeypatch.setattr(engine_mod, "attach_narrative_runtime_review", lambda *_: report)
    monkeypatch.setattr(kg_build, "rebuild_generated_kg", lambda *_: {"complete": True})
    with sessions() as db:
        project = db.get(Project, 1)
        generation = db.get(Generation, 11)

        derived = rollback._rebuild_derived(db, project, object(), [generation])

    assert derived["narrative_runtime"] == [{"segment_no": 1, "report": report}]
    assert derived["narrative_runtime_errors"] == []
