"""全书共创契约，零章开书、修订范围、计划投影与原文证据。"""
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.assistant_store import list_messages
from app.db import Base, get_db
from app.generation.planning import source_fingerprint
from app.generation.story_plan import chapter_brief, screen_chapter, writer_brief
from app.models import AssistantMessage, Generation, OutlineRun, Project
from app.routers import story_plan as room, generation, outline_room, projects, chapter_outline

URL = "/api/projects/1/story-room"
CHAPTERS = "/api/projects/1/outline-room"
PLAN = dict(
    overview=dict(premise="等一封信", synopsis="寻找父亲，解开发件人之谜", ending="父亲赴约"),
    characters=[dict(name="林秋", debut=1, desire="等信", motive="思念", flaw="胆怯", change="主动赴约")],
    timeline=[dict(chapter=1, time="冬至", cause="失约", event="等信", tension=2),
              dict(chapter=6, time="除夕", cause="收信", event="拆信", tension=5)],
    volumes=[dict(title="等", start=1, end=3, goal="寻信", turn="失窃"),
             dict(title="读", start=4, end=6, goal="追查", turn="见父")],
    relationships=[],
    threads=[dict(question="谁寄的信", plant=1, clue="旧邮戳", echo=3, escalation="新墨水", resolve=6,
                  answer="老周替父寄信", evidence=["老周", "邮戳"])],
)


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([Project(id=1, title="邮局"), Project(id=2, title="另一部书"),
                    Project(id=3, title="短篇", work_type="short")])
    app = FastAPI()
    app.include_router(room.router)
    app.include_router(outline_room.router)
    app.include_router(projects.router)
    app.include_router(generation.router)
    app.include_router(chapter_outline.router)

    def dep():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = dep
    provider = Mock()
    for module in (room, outline_room):
        monkeypatch.setattr(module, "get_assistant_provider", lambda: provider)
    with TestClient(app) as http:
        yield http, factory, provider
    engine.dispose()


def body(http, mode="manual", **kwargs):
    return dict(request_id=uuid4().hex, base=http.get(URL).json()["base"], message="完善结尾",
                mode=mode, plan=deepcopy(PLAN) if mode == "manual" else None, **kwargs)


def post(http, *args, **kwargs):
    r = http.post(URL, json=body(http, *args, **kwargs))
    assert r.is_success, r.text
    return r.json()["id"]


def apply(http, tid, confirm=True):
    return http.post(f"{URL}/{tid}/apply", json={"confirm": confirm})


def reply(patch):
    return json.dumps(dict(answer="保留两个方向", memo="未定", patch=patch))


def normalized_plan(value):
    return room.story.Plan.model_validate(value).model_dump()


def test_stale_running_deep_plan_is_reclaimed_but_recent_job_is_left_alone(env, monkeypatch):
    http, factory, _provider = env
    calls = []
    monkeypatch.setattr(room, "run_deep_story_plan_job", lambda job_id, pid: calls.append((job_id, pid)))
    with factory() as db:
        project = db.get(Project, 1)
        base = room.story.fingerprint(project, None)

    for minutes_old, expected_status, expected_scheduled in (
        (30, "pending", True), (1, "running", False),
    ):
        scheduled_before = len(calls)
        with factory.begin() as db:
            job = OutlineRun(
                project_id=1, status="running", stage="story_plan:人物弧",
                started_at=datetime.now(timezone.utc) - timedelta(minutes=minutes_old),
                result_json=json.dumps({
                    "request": {"request_id": uuid4().hex, "base": base, "message": "继续完善人物弧",
                                 "mode": "draft", "restart": False},
                    "signature": "test-signature", "artifacts": {},
                }, ensure_ascii=False),
            )
            db.add(job)
            db.flush()
            job_id = job.id

        response = http.post(f"{URL}/deep/{job_id}/resume")
        assert response.is_success, response.text
        assert response.json()["status"] == expected_status
        assert response.json()["can_resume"] is False
        assert (len(calls) > scheduled_before) is expected_scheduled


@pytest.mark.parametrize("status", ["failed", "running"])
def test_resume_with_changed_story_fingerprint_becomes_terminal(env, status):
    http, factory, _provider = env
    with factory.begin() as db:
        project = db.get(Project, 1)
        base = room.story.fingerprint(project, None)
        project.title = "底稿已变化"
        job = OutlineRun(
            project_id=1, status=status, stage="story_plan:待处理审校",
            started_at=datetime.now(timezone.utc) - timedelta(minutes=30),
            result_json=json.dumps({
                "request": {"request_id": uuid4().hex, "base": base, "message": "继续完善伏笔",
                             "mode": "draft", "restart": False},
                "turn_id": 456, "artifacts": {},
            }, ensure_ascii=False),
        )
        db.add(job)
        db.flush()
        job_id = job.id

    response = http.post(f"{URL}/deep/{job_id}/resume")
    assert response.is_success, response.text
    assert response.json()["status"] == "failed"
    assert response.json()["can_resume"] is False
    assert response.json()["turn_id"] == 456
    assert "已变化" in response.json()["error"]


def test_malformed_deep_job_payload_fails_cleanly_and_releases_claim(env, monkeypatch):
    _http, factory, _provider = env
    monkeypatch.setattr(room, "SessionLocal", factory)
    room._ACTIVE_DEEP_JOBS.clear()
    with factory.begin() as db:
        job = OutlineRun(project_id=1, status="pending", stage="story_plan:queued", result_json="{}")
        db.add(job)
        db.flush()
        job_id = job.id

    room.run_deep_story_plan_job(job_id, 1)

    with factory() as db:
        job = db.get(OutlineRun, job_id)
        assert job.status == "failed"
        assert "阶段输出" in job.error
    assert job_id not in room._ACTIVE_DEEP_JOBS


def test_deep_start_requires_consent_and_deduplicates_submission(env, monkeypatch):
    http, _factory, _provider = env
    calls = []
    monkeypatch.setattr(room, "run_deep_story_plan_job", lambda jid, pid: calls.append((jid, pid)))
    request = body(http, "draft")
    assert http.post(URL + "/deep", json=request).status_code == 422
    request["confirm_deep_planning"] = True
    first = http.post(URL + "/deep", json=request)
    assert first.is_success, first.text
    same = http.post(URL + "/deep", json=request)
    assert same.json()["job_id"] == first.json()["job_id"]
    assert calls == [(first.json()["job_id"], 1)]
    assert http.post(URL + "/deep", json=dict(request, message="修改了请求")).status_code == 409


def test_deep_plan_resumes_then_applies_only_with_explicit_blueprint_confirmation(env, monkeypatch):
    from types import SimpleNamespace

    from app.agents import story_plan_pipeline
    from app.llm import registry
    from app.routers import settings as settings_router

    http, factory, provider = env
    monkeypatch.setattr(room, "SessionLocal", factory)
    monkeypatch.setattr(settings_router, "load_persisted_llm_config", lambda db: None)
    monkeypatch.setattr(registry, "get_provider_registry", lambda: SimpleNamespace(get=lambda _: provider))
    outline = [f"第{chapter}章《试读》：作者待审的章纲" for chapter in range(1, 7)]
    requests = []

    def pipeline(model, context, artifacts, checkpoint):
        requests.append(deepcopy(artifacts))
        if not artifacts:
            checkpoint("全书骨架已保存", {"architecture": {"test": "已保存"}})
            raise RuntimeError("模拟模型服务暂时不可用")
        assert artifacts["architecture"] == {"test": "已保存"}
        return {"plan": PLAN, "answer": "已整合", "memo": "未定", "chapter_outline": outline}, artifacts

    monkeypatch.setattr(story_plan_pipeline, "run", pipeline)
    response = http.post(URL + "/deep", json=dict(body(http, "draft"), confirm_deep_planning=True))
    assert response.is_success, response.text
    job = f"{URL}/deep/{response.json()['job_id']}"
    assert http.get(job).json()["status"] == "failed"
    assert http.get(job).json()["can_resume"] is True
    assert http.post(job + "/resume").is_success
    complete = http.get(job).json()
    assert complete["status"] == "success" and len(requests) == 2, complete
    assert http.get(f"/api/projects/1/outline/jobs/{complete['job_id']}").status_code == 404
    assert http.get(URL).json()["chapter_outline_count"] == 0
    candidate = f"{URL}/{complete['turn_id']}"
    assert http.get(candidate).json()["planning_pipeline"]["chapter_outline"] == outline
    adopted = http.post(candidate + "/apply", json={"confirm": True})
    assert adopted.is_success and adopted.json()["chapter_outline_count"] == 0
    initial_plan_id = adopted.json()["canonical_plan"]["plan_id"]
    applied = http.post(candidate + "/apply", json={"confirm": True, "apply_chapter_outline": True})
    assert applied.is_success, applied.text
    assert applied.json()["chapter_outline_count"] == len(outline)
    details = http.get(candidate).json()["canonical_change"]
    assert details["parent_plan_id"] == initial_plan_id
    assert details["plan_id"] != initial_plan_id
    assert details["counts"]["chapter"]["added"] + details["counts"]["chapter"]["changed"] == len(outline)
    assert http.get(URL).json()["history"][0]["canonical_change"]["plan_id"] == details["plan_id"]
    repeated = http.post(candidate + "/apply", json={"confirm": True, "apply_chapter_outline": True})
    assert repeated.is_success and repeated.json()["canonical_plan"]["plan_id"] == details["plan_id"]


def test_same_plan_blueprint_application_promotes_the_new_turn_version(env, monkeypatch):
    from types import SimpleNamespace

    from app.agents import story_plan_pipeline
    from app.llm import registry
    from app.routers import settings as settings_router

    http, factory, provider = env
    previous_turn = post(http)
    assert apply(http, previous_turn).is_success
    previous_plan_id = http.get(URL).json()["canonical_plan"]["plan_id"]
    monkeypatch.setattr(room, "SessionLocal", factory)
    monkeypatch.setattr(settings_router, "load_persisted_llm_config", lambda db: None)
    monkeypatch.setattr(registry, "get_provider_registry", lambda: SimpleNamespace(get=lambda _: provider))
    outline = [f"第{chapter}章新版蓝图" for chapter in range(1, 7)]

    def pipeline(_model, _context, artifacts, _checkpoint):
        return {"plan": PLAN, "answer": "保留总纲，补齐章纲", "memo": "已讨论",
                "chapter_outline": outline, "blueprint_findings": [],
                "blueprint_author_review": [], "blueprint_review_unchecked": 0,
                "fact_registry": [], "blueprint_repairs": [], "fact_registry_issue": None}, artifacts

    monkeypatch.setattr(story_plan_pipeline, "run", pipeline)
    created = http.post(URL + "/deep", json=dict(
        body(http, "draft", parent_id=previous_turn), confirm_deep_planning=True))
    assert created.is_success, created.text
    completed = http.get(f"{URL}/deep/{created.json()['job_id']}").json()
    assert completed["status"] == "success", completed
    candidate_id = completed["turn_id"]
    response = http.post(f"{URL}/{candidate_id}/apply",
                         json={"confirm": True, "apply_chapter_outline": True})
    assert response.is_success, response.text
    assert response.json()["active"] == candidate_id
    detail = http.get(f"{URL}/{candidate_id}").json()
    assert detail["applied_at"]
    assert detail["canonical_change"]["parent_plan_id"] == previous_plan_id
    chapter_change = detail["canonical_change"]["counts"]["chapter"]
    assert chapter_change["added"] + chapter_change["changed"] == 6


def test_deep_plan_keeps_review_pending_candidate_resumable_without_duplicate_turn(env, monkeypatch):
    from types import SimpleNamespace

    from app.agents import story_plan_pipeline
    from app.llm import registry
    from app.routers import settings as settings_router

    http, factory, provider = env
    monkeypatch.setattr(room, "SessionLocal", factory)
    monkeypatch.setattr(settings_router, "load_persisted_llm_config", lambda db: None)
    monkeypatch.setattr(registry, "get_provider_registry", lambda: SimpleNamespace(get=lambda _: provider))
    outline = [f"第{chapter}章《试读》：作者待审的章纲" for chapter in range(1, 7)]
    calls = []

    def pipeline(_model, _context, artifacts, _checkpoint):
        calls.append(deepcopy(artifacts))
        pending = not calls or len(calls) == 1
        return {
            "plan": PLAN,
            "answer": "已整合",
            "memo": "仍有一项待审",
            "chapter_outline": outline,
            "blueprint_findings": ([{
                "chapter": 2, "thread": 1, "issue": "early_reveal",
                "question": "谁寄的信", "due": 6, "quote": "作者待审的章纲",
                "reason": "需确认", "suggestion": "保留悬念",
            }] if pending else []),
            "blueprint_review_unchecked": 0,
            "blueprint_repairs": [],
            "fact_registry": [],
            "fact_registry_issue": None,
        }, artifacts

    monkeypatch.setattr(story_plan_pipeline, "run", pipeline)
    response = http.post(URL + "/deep", json=dict(body(http, "draft"), confirm_deep_planning=True))
    assert response.is_success, response.text
    job_url = f"{URL}/deep/{response.json()['job_id']}"
    first = http.get(job_url).json()
    assert first["status"] == "failed" and first["can_resume"] is True
    turn_id = first["turn_id"]
    assert turn_id

    resumed = http.post(job_url + "/resume")
    assert resumed.is_success, resumed.text
    second = http.get(job_url).json()
    assert second["status"] == "success" and second["can_resume"] is False
    assert second["turn_id"] == turn_id
    assert len(calls) == 2
    with factory() as db:
        rows = db.query(AssistantMessage).filter(AssistantMessage.project_id == 1,
                                                  AssistantMessage.kind == room.story.TURN).all()
        assert [row.id for row in rows] == [turn_id]


def test_author_only_blueprint_advice_does_not_create_infinite_resume_job(env, monkeypatch):
    from types import SimpleNamespace

    from app.agents import story_plan_pipeline
    from app.llm import registry
    from app.routers import settings as settings_router

    http, factory, provider = env
    monkeypatch.setattr(room, "SessionLocal", factory)
    monkeypatch.setattr(settings_router, "load_persisted_llm_config", lambda db: None)
    monkeypatch.setattr(registry, "get_provider_registry", lambda: SimpleNamespace(get=lambda _: provider))

    def pipeline(_model, _context, artifacts, _checkpoint):
        return {
            "plan": PLAN, "answer": "已完成，留两条建议给作者判断", "memo": "待确认",
            "chapter_outline": [f"第{chapter}章蓝图" for chapter in range(1, 7)],
            "blueprint_findings": [],
            "blueprint_author_review": [{
                "chapter": 3, "thread": 1, "issue": "early_reveal", "question": "谁寄的信",
                "due": 6, "quote": "角色猜到了身份", "reason": "回响章属于作者确认的场景",
                "suggestion": "由作者决定是否保留",
            }],
            "blueprint_review_unchecked": 0, "blueprint_repairs": [],
            "fact_registry": [], "fact_registry_issue": None,
        }, artifacts

    monkeypatch.setattr(story_plan_pipeline, "run", pipeline)
    response = http.post(URL + "/deep", json=dict(body(http, "draft"), confirm_deep_planning=True))
    assert response.is_success, response.text
    job = http.get(f"{URL}/deep/{response.json()['job_id']}").json()
    assert job["status"] == "success" and job["can_resume"] is False
    candidate = http.get(f"{URL}/{job['turn_id']}").json()
    assert candidate["planning_pipeline"]["blueprint_author_review"][0]["chapter"] == 3


def test_unchecked_boundary_review_reports_window_detail_and_clears_after_resume(env, monkeypatch):
    from types import SimpleNamespace

    from app.agents import story_plan_pipeline
    from app.llm import registry
    from app.routers import settings as settings_router

    http, factory, provider = env
    monkeypatch.setattr(room, "SessionLocal", factory)
    monkeypatch.setattr(settings_router, "load_persisted_llm_config", lambda db: None)
    monkeypatch.setattr(registry, "get_provider_registry", lambda: SimpleNamespace(get=lambda _: provider))
    windows = [{
        "key": "5/1", "kind": "逐线核查", "thread": 5, "window_start": 1,
        "label": "逐线核查伏笔 5 的第 1–9 章", "code": "invalid_model_structure",
        "error": "章纲引文与计划依据须分别逐字引用当前窗口的正文摘要和本线知识或到期节点",
        "attempts": 3,
    }]
    calls = []

    def pipeline(_model, _context, artifacts, _checkpoint):
        calls.append(deepcopy(artifacts))
        pending = len(calls) == 1
        return {
            "plan": PLAN, "answer": "候选已整理", "memo": "审校有未完成窗口",
            "chapter_outline": [f"第{chapter}章蓝图" for chapter in range(1, 7)],
            "blueprint_findings": [],
            "blueprint_author_review": [{
                "chapter": 3, "thread": 1, "issue": "early_reveal", "question": "谁寄的信",
                "due": 6, "quote": "角色猜到了身份", "reason": "可由作者判断", "suggestion": "保留",
            }],
            "blueprint_review_unchecked": 1 if pending else 0,
            "blueprint_unchecked_windows": windows if pending else [],
            "blueprint_repairs": [], "fact_registry": [], "fact_registry_issue": None,
        }, artifacts

    monkeypatch.setattr(story_plan_pipeline, "run", pipeline)
    created = http.post(URL + "/deep", json=dict(body(http, "draft"), confirm_deep_planning=True))
    assert created.is_success, created.text
    job_url = f"{URL}/deep/{created.json()['job_id']}"
    pending = http.get(job_url).json()
    assert pending["status"] == "failed" and pending["can_resume"] is True
    assert pending["stage"] == "待处理审校"
    assert "伏笔 5 的第 1–9 章" in pending["error"]
    assert "逐字引用" in pending["error"]
    assert "只会重试未完成项" in pending["error"]
    review = pending["pending_review"]
    assert review["blueprint_findings"] == 0 and review["unchecked_count"] == 1
    assert review["advisory_count"] == 1
    assert review["unchecked_windows"] == windows
    assert pending["can_resume"] is True
    turn = http.get(f"{URL}/{pending['turn_id']}").json()
    assert turn["planning_pipeline"]["blueprint_unchecked_windows"] == windows
    assert turn["planning_pipeline"]["blueprint_review_unchecked"] == 1

    resumed = http.post(job_url + "/resume")
    assert resumed.is_success, resumed.text
    done = http.get(job_url).json()
    assert done["status"] == "success" and done["can_resume"] is False
    assert done["pending_review"] is None
    assert done["turn_id"] == pending["turn_id"]
    turn = http.get(f"{URL}/{done['turn_id']}").json()
    assert turn["planning_pipeline"]["blueprint_unchecked_windows"] == []
    assert turn["planning_pipeline"]["blueprint_review_unchecked"] == 0


def test_author_adoption_terminally_acknowledges_pending_deep_job(env, monkeypatch):
    from types import SimpleNamespace

    from app.agents import story_plan_pipeline
    from app.llm import registry
    from app.routers import settings as settings_router

    http, factory, provider = env
    monkeypatch.setattr(room, "SessionLocal", factory)
    monkeypatch.setattr(settings_router, "load_persisted_llm_config", lambda db: None)
    monkeypatch.setattr(registry, "get_provider_registry", lambda: SimpleNamespace(get=lambda _: provider))

    def pipeline(_model, _context, artifacts, _checkpoint):
        return {
            "plan": PLAN, "answer": "计划完成，但有一项可重试复核", "memo": "待处理",
            "chapter_outline": [f"第{chapter}章蓝图" for chapter in range(1, 7)],
            "blueprint_findings": [{
                "chapter": 2, "thread": 1, "issue": "early_reveal", "question": "谁寄的信",
                "due": 6, "quote": "提前透露了身份", "reason": "早于计划回收",
                "suggestion": "保留身份悬念",
            }],
            "blueprint_review_unchecked": 0, "blueprint_repairs": [],
            "fact_registry": [], "fact_registry_issue": None,
        }, artifacts

    monkeypatch.setattr(story_plan_pipeline, "run", pipeline)
    created = http.post(URL + "/deep", json=dict(body(http, "draft"), confirm_deep_planning=True))
    assert created.is_success, created.text
    job_url = f"{URL}/deep/{created.json()['job_id']}"
    pending = http.get(job_url).json()
    assert pending["status"] == "failed" and pending["can_resume"] is True
    adopted = http.post(f"{URL}/{pending['turn_id']}/apply", json={"confirm": True})
    assert adopted.is_success, adopted.text
    terminal = http.get(job_url).json()
    assert terminal["status"] == "success" and terminal["can_resume"] is False


def test_consistency_finding_requires_author_confirmation_and_persists_reviewed_repair(env, monkeypatch):
    http, factory, _provider = env
    tid = post(http)
    finding = {
        "chapter": 2, "related_chapter": 1, "category": "event_continuity",
        "finding_type": "duplicate_event", "quote": "她又决定去找父亲。",
        "related_quote": "她已经决定明早出发。", "plan_reference": "人物行动顺序",
        "reason": "同一个决定被重复呈现", "suggestion": "改成承担决定的后果",
    }
    with factory.begin() as db:
        project = db.get(Project, 1)
        project.outline = [
            "第1章《离站》：林秋收到旧信，决定明早离开小镇去找父亲。",
            "第2章《回信》：林秋又决定离开小镇去找父亲。",
            "第3章《渡口》：林秋在渡口遇见多年未见的父亲。",
            "第4章《旧屋》：林秋整理父亲留下的旧屋。",
            "第5章《除夕》：林秋终于拆开一直保存的回信。",
            "第6章《告别》：林秋在除夕夜与父亲完成迟来的告别。",
        ]
        row = db.get(AssistantMessage, tid)
        row.payload = {**row.payload, "planning_pipeline":{
            "chapter_consistency_findings":[finding],
            "chapter_outline":list(project.outline),
        }}

    detail = http.get(f"{URL}/{tid}").json()
    finding_id = detail["planning_pipeline"]["chapter_consistency_findings"][0]["finding_id"]
    fingerprint = detail["planning_pipeline"]["consistency_source_fingerprint"]
    candidate = "第2章《回信》：林秋收到父亲寄来的回信后，意识到自己已经答应赴约，便收拾行李承担离镇的代价。"
    blocked = http.post(f"{URL}/{tid}/consistency-findings/{finding_id}/repair-review", json={
        "source_fingerprint": fingerprint, "candidate_entry": candidate,
    })
    assert blocked.status_code == 409
    decided = http.put(f"{URL}/{tid}/consistency-findings/{finding_id}", json={
        "decision":"confirmed", "note":"重复决定会让人物显得停滞",
    })
    assert decided.is_success, decided.text
    monkeypatch.setattr(room, "ask", lambda _system, _context, parse: parse(json.dumps({
        "verdict":"resolves", "evidence":"承担离镇的代价", "reason":"行动从重复决定变成承担后果",
    }, ensure_ascii=False)))
    reviewed = http.post(f"{URL}/{tid}/consistency-findings/{finding_id}/repair-review", json={
        "source_fingerprint": fingerprint, "candidate_entry": candidate,
    })
    assert reviewed.is_success, reviewed.text
    stored = reviewed.json()["planning_pipeline"]["consistency_repair_candidates"][finding_id]
    assert stored["review"]["verdict"] == "resolves"
    assert stored["stale"] is False
    withdrawn = http.put(f"{URL}/{tid}/consistency-findings/{finding_id}",json={
        "decision":"false_positive", "note":"重新核对后改判",
    })
    assert withdrawn.json()["planning_pipeline"]["consistency_repair_candidates"][finding_id]["status"] == "withdrawn"
    blocked_apply = http.put(f"{URL}/{tid}/consistency-findings/{finding_id}",json={
        "decision":"repair_applied", "note":"不应允许撤回后的候选应用",
    })
    assert blocked_apply.status_code == 409
    http.put(f"{URL}/{tid}/consistency-findings/{finding_id}",json={"decision":"confirmed","note":"重新确认"})
    # 重新确认后依然要求生成新的复核候选，不复用刚刚撤回的草案。
    reviewed_again = http.post(f"{URL}/{tid}/consistency-findings/{finding_id}/repair-review",json={
        "source_fingerprint":fingerprint,"candidate_entry":candidate,
    })
    assert reviewed_again.is_success
    acknowledged = http.put(f"{URL}/{tid}/consistency-findings/{finding_id}", json={
        "decision":"repair_applied", "note":"作者复核后应用",
    })
    assert acknowledged.is_success, acknowledged.text
    assert acknowledged.json()["planning_pipeline"]["consistency_repair_candidates"][finding_id]["status"] == "applied"
    with factory() as db:
        stored_turn = db.get(AssistantMessage, tid)
        assert stored_turn.payload["planning_pipeline"]["chapter_outline"][1] == candidate
        assert db.get(Project, 1).outline[1] != candidate
    assert http.put(f"{URL}/{tid}/consistency-findings/{finding_id}",json={
        "decision":"false_positive","note":"后续不能改写已应用记录",
    }).status_code == 409
    assert http.put(f"{URL}/{tid}/consistency-findings/{finding_id}",json={
        "decision":"repair_applied","note":"重复确认保持幂等",
    }).is_success


def test_consistency_repair_review_requires_matching_current_fingerprint(env):
    http, factory, _provider = env
    tid = post(http)
    finding = {"chapter":1,"related_chapter":None,"category":"timeline","finding_type":"hard_conflict",
               "quote":"冬天","related_quote":"夏天","plan_reference":"季节","reason":"矛盾","suggestion":"复核"}
    with factory.begin() as db:
        row = db.get(AssistantMessage, tid)
        row.payload = {**row.payload,"planning_pipeline":{
            "chapter_consistency_findings":[finding],
            "chapter_outline":["第1章《开篇》：林秋在冬天收到一封信。"],
        }, "consistency_decisions":{}}
        project = db.get(Project,1)
        project.outline = ["第1章《开篇》：林秋在冬天收到一封信。"]
    detail = http.get(f"{URL}/{tid}").json()
    finding_id = detail["planning_pipeline"]["chapter_consistency_findings"][0]["finding_id"]
    http.put(f"{URL}/{tid}/consistency-findings/{finding_id}",json={"decision":"confirmed","note":""})
    stale = http.post(f"{URL}/{tid}/consistency-findings/{finding_id}/repair-review",json={
        "source_fingerprint":"0"*64,"candidate_entry":"第1章《开篇》：林秋在冬天收到信后发现信封已经被拆开。",
    })
    assert stale.status_code == 409


def test_consistency_repair_updates_active_outline_and_canonical_snapshot_together(env, monkeypatch):
    http, factory, _provider = env
    base_outline = [
        "第1章《离站》：林秋收到旧信，决定明早离开小镇去找父亲。",
        "第2章《回信》：林秋又决定离开小镇去找父亲。",
        "第3章《渡口》：林秋在渡口遇见多年未见的父亲。",
        "第4章《旧屋》：林秋整理父亲留下的旧屋。",
        "第5章《除夕》：林秋终于拆开一直保存的回信。",
        "第6章《告别》：林秋在除夕夜与父亲完成迟来的告别。",
    ]
    with factory.begin() as db:
        db.get(Project, 1).outline = base_outline
    tid = post(http)
    adopted = apply(http, tid)
    assert adopted.is_success, adopted.text
    finding = {"chapter":2,"related_chapter":1,"category":"event_continuity","finding_type":"duplicate_event",
               "quote":"林秋又决定离开小镇去找父亲。","related_quote":"决定明早离开小镇去找父亲。",
               "plan_reference":"人物行动顺序","reason":"同一决定被重复呈现","suggestion":"改写为实际行动"}
    with factory.begin() as db:
        row = db.get(AssistantMessage, tid)
        row.payload = {**row.payload,"planning_pipeline":{
            "chapter_consistency_findings":[finding],"chapter_outline":list(base_outline),
        }}
    detail = http.get(f"{URL}/{tid}").json()
    finding_id = detail["planning_pipeline"]["chapter_consistency_findings"][0]["finding_id"]
    source = detail["planning_pipeline"]["consistency_source_fingerprint"]
    candidate = "第2章《回信》：林秋读完父亲的回信，收拾行李并给邮局留下一张告别便条。"
    http.put(f"{URL}/{tid}/consistency-findings/{finding_id}",json={"decision":"confirmed","note":""})
    monkeypatch.setattr(room,"ask",lambda _system,_context,parse:parse(json.dumps({
        "verdict":"resolves","evidence":"收拾行李并给邮局留下一张告别便条","reason":"行动从重复决定推进为实际离开",
    },ensure_ascii=False)))
    reviewed = http.post(f"{URL}/{tid}/consistency-findings/{finding_id}/repair-review",json={
        "source_fingerprint":source,"candidate_entry":candidate,
    })
    assert reviewed.is_success, reviewed.text
    applied = http.put(f"{URL}/{tid}/consistency-findings/{finding_id}",json={
        "decision":"repair_applied","note":"作者应用",
    })
    assert applied.is_success, applied.text
    with factory() as db:
        project = db.get(Project,1)
        active = db.scalars(select(AssistantMessage).where(
            AssistantMessage.project_id==1,AssistantMessage.kind==room.story.ACTIVE,
        )).one()
        assert project.outline[1] == candidate
        canonical = active.payload["canonical_plan"]
        assert canonical["plan_id"] != "story:1"
        node = next(item for item in canonical["nodes"] if item.get("type")=="chapter" and item.get("chapter")==2)
        assert node["chapter_outline"] == candidate


def test_old_deep_job_owner_cannot_overwrite_recovered_run(env):
    _http, factory, _provider = env
    with factory.begin() as db:
        row = OutlineRun(project_id=1, status="running", stage="story_plan:新进程",
                         result_json=json.dumps({"claim_id": "new"}))
        db.add(row)
        db.flush()
        result = db.execute(room._owned_deep_job(row.id, 1, "old").values(status="failed"))
        assert result.rowcount == 0
        assert db.get(OutlineRun, row.id, populate_existing=True).status == "running"


def test_zero_to_book(env):
    http, factory, provider = env
    cast = [dict(PLAN["characters"][0], motive="愧疚")]
    provider.chat.side_effect = [reply({}), reply(PLAN), reply({"characters": cast}), reply({})]
    first = post(http, "discuss")
    assert apply(http, first).status_code == 409
    second = post(http, "draft", parent_id=first)
    third = post(http, "draft", parent_id=second, section="characters")
    turn = http.get(f"{URL}/{third}").json()
    assert turn["plan"] == normalized_plan({**PLAN, "characters": cast})
    assert turn["changed"] == ["characters"] and len(turn["conversation"]) == 3
    branch = post(http, "discuss", parent_id=second)
    assert http.get(f"{URL}/{branch}").json()["plan"] == normalized_plan(PLAN)
    assert not http.get(URL).json()["active"]
    assert apply(http, third, False).status_code == 409
    assert apply(http, third).json()["active"] == third
    assert apply(http, third).is_success and apply(http, second).status_code == 409
    assert http.get(f"/api/projects/2/story-room/{third}").status_code == 404
    assert http.get("/api/projects/3/story-room").status_code == 409
    with factory() as db:
        assert not list_messages(db, 1)
        assert not db.get(Project, 1).outline
        early = chapter_brief(db, 1, 1)
        assert "第1章埋设，经1次计划回响，第6章回收" in early
        assert "新墨水" not in early and "拆信" not in early
        assert "旧邮戳" in early and "愧疚" in early and "老周" not in early and "赴约" not in early
        assert "新墨水" in chapter_brief(db, 1, 3)
        assert "老周替父寄信" in chapter_brief(db, 1, 6)


@pytest.mark.parametrize(
    ("field", "value"),
    [("title", "新书名"), ("genre", "悬疑"), ("style", "冷峻"), ("target_length", 180000)],
)
def test_story_candidate_is_stale_when_creative_brief_changes(env, field, value):
    http, factory, provider = env
    provider.chat.return_value = reply(PLAN)
    turn_id = post(http, "draft")

    with factory.begin() as db:
        setattr(db.get(Project, 1), field, value)

    response = apply(http, turn_id)

    assert response.status_code == 409
    assert "当前底稿" in response.text
    with factory() as db:
        assert db.get(Project, 1).outline is None


def test_source_fingerprint_tracks_metadata_used_by_story_room(env):
    _, factory, _ = env
    with factory() as db:
        project = db.get(Project, 1)
        baseline = source_fingerprint(project)
        for field, value in (("title", "新书名"), ("genre", "悬疑"),
                             ("style", "冷峻"), ("target_length", 180000)):
            original = getattr(project, field)
            setattr(project, field, value)
            assert source_fingerprint(project) != baseline
            setattr(project, field, original)


def _chapter_disclosure_story(factory):
    plan = deepcopy(PLAN)
    plan["threads"][0].update(
        echo=2, escalation="印泥有一层新色", answer="老周替父寄信后当场交还原封",
        echo_points=[
            dict(chapter=2, escalation="印泥有一层新色", reader_knows="印泥盖过两次",
                 character_knows="陈绣知道信封来自蓝柜"),
            dict(chapter=3, escalation="收到不完整的回执",
                 character_knows="林秋只怀疑回执被调换"),
            dict(chapter=5, escalation="窗下改印", reader_knows="第五章新增的读者线索",
                 character_knows="第五章才可得到的人物线索", cost="交掉押钥"),
        ],
    )
    plan["threads"].append(dict(question="谁保管柜边便签", plant=1, clue="编号写反", echo=3,
                                escalation="纸头有褶", resolve=6, answer="便签由水手保管",
                                evidence=["便签"]))
    plan["characters"].append(dict(name="陈绣", debut=1, desire="守邮局", motive="责任",
                                    flaw="怕麻烦", change="主动解释"))
    facts = [{
        "id": "cabinet", "statement": "信封来自蓝柜",
        "anchors": [
            dict(thread=1, stage="echo", chapter=2, quote="陈绣知道信封来自蓝柜"),
            dict(thread=2, stage="echo", chapter=3, quote="回执与藏在蓝柜里的信封有关"),
            dict(thread=2, stage="resolve", chapter=6, quote="信封来自蓝柜"),
        ],
        "milestones": [
            dict(kind="character", character="陈绣", chapter=2),
            dict(kind="reader", character="", chapter=6),
        ],
    }]
    with factory.begin() as db:
        project = db.get(Project, 1)
        project.outline = ["到邮局", "查印泥", "看见回执", "【视角：林秋】林秋当面试探陈绣",
                           "未来章纲暗号", "老周替父寄信后当场交还原封"]
        project.plot_bible = dict(direction="旧走向暗号", synopsis="旧梗概暗号",
                                  foreshadowing=["旧伏笔暗号"])
        db.add(AssistantMessage(project_id=1, role="assistant", kind="story_active", text="启用的总纲",
                                payload=dict(turn=902, plan=plan, canonical_plan={"fact_registry": facts})))


def test_writer_carries_independent_audience_limits_and_never_preloads_future_beats(env):
    _, factory, _ = env
    _chapter_disclosure_story(factory)
    with factory.begin() as db:
        at_echo = writer_brief(db, 1, 2)
        assert "本章读者推进上限（须在场景中取得）：印泥盖过两次" in at_echo
        assert "信封来自蓝柜" not in at_echo
        carry = writer_brief(db, 1, 4)
        assert "读者入场上限（第2章计划，须有前文依据）：印泥盖过两次" in carry
        assert "人物入场上限（第3章计划，须有前文依据）：林秋只怀疑回执被调换" in carry
        assert "本章延续上回边界" in carry and "第6章才回收" in carry
        assert "本章回响行动" not in carry
        assert all(marker not in carry for marker in (
            "信封来自蓝柜", "窗下改印", "第五章新增的读者线索", "第五章才可得到的人物线索",
            "老周替父寄信后当场交还原封",
        ))
        project = db.get(Project, 1)
        for label, private in (("【视角：陈绣】", True), ("", False)):
            outline = json.loads(project.outline) if isinstance(project.outline, str) else project.outline
            project.outline = json.dumps([*outline[:3], label + "林秋和陈绣看回执", *outline[4:]],
                                         ensure_ascii=False)
            db.flush()
            scoped = writer_brief(db, 1, 4)
            assert ("信封来自蓝柜" in scoped) is private
            if private:
                assert "仅 陈绣 私下可知" in scoped
                assert scoped.count("信封来自蓝柜") == 1
        echo = writer_brief(db, 1, 5)
        assert "第五章新增的读者线索" in echo and "本章可见代价（须在场景中取得）：交掉押钥" in echo
        assert "到本章结束时，让这项代价仍实际成立" in echo
        resolve = writer_brief(db, 1, 6)
        assert "本章兑现：老周替父寄信后当场交还原封" in resolve
        assert "由此发生的行动与后果" in resolve
        assert "本章须经正文呈现后才向读者确认：信封来自蓝柜" in resolve


@pytest.mark.parametrize("flow", ["continue", "regenerate"])
@pytest.mark.parametrize("broad_node", [False, True])
def test_chapter_disclosures_reach_the_writer_provider_without_future_plan(env, monkeypatch, flow, broad_node):
    from app.generation import engine
    from app.generation.timeline import PlotNode, TimelineState
    from app.llm.provider import _apply_constraints

    _, factory, _ = env
    _chapter_disclosure_story(factory)
    monkeypatch.setattr("app.web_search.service.writer_research", lambda *a, **k: {})
    monkeypatch.setattr("app.materials.hook.collect", lambda *a, **k: [])

    def timeline(*args, **kwargs):
        if broad_node:
            node = PlotNode("main", "main", "查找原封", "悬疑", "收到回执", "跨章结束暗号",
                            chapter_start=1, chapter_end=6, segment_budget=10)
            return TimelineState({"main": node}, ["main"], total_main=1, current_node="main")
        return None

    monkeypatch.setattr(engine, "_timeline_state_for", timeline)

    class ReachedWriter(Exception):
        pass

    class Capture:
        def stream_chat_events(self, system, user, *, constraints, **kwargs):
            prompt = system + _apply_constraints(user, constraints)
            assert "本章伏笔与知情边界" in prompt and "印泥盖过两次" in prompt
            assert "林秋当面试探陈绣" in prompt
            assert ("跨章剧情节点的终点和后续节拍留待所属章节" in prompt) is broad_node
            assert all(marker not in prompt for marker in (
                "跨章结束暗号", "未来章纲暗号", "旧伏笔暗号", "旧走向暗号", "旧梗概暗号",
                "信封来自蓝柜", "第五章才可得到的人物线索", "老周替父寄信后当场交还原封",
            ))
            raise ReachedWriter

        def chat(self, *args, **kwargs):
            raise AssertionError("不应通过辅助调用掩盖正文 prompt")

    with factory() as db:
        project = db.get(Project, 1)
        if flow == "continue":
            events = engine.generate_next_segment_stream(
                db, project, chapter_range="第4章", provider=Capture(), fast_mode=True,
            )
        else:
            db.add(Generation(project_id=1, segment_no=1, chapter_range="第4章", text="林秋掀起桌布。"))
            db.flush()
            events = engine.regenerate_segment_stream(db, project, 1, provider=Capture(), fast_mode=True)
        with pytest.raises(ReachedWriter):
            list(events)


def test_generate_plan_preview_exposes_the_same_current_chapter_boundary(env):
    http, factory, _ = env
    _chapter_disclosure_story(factory)
    with factory.begin() as db:
        db.add(Generation(project_id=1, segment_no=1, chapter_range="第3章", text="邮局熄灯。"))
    response = http.post("/api/generate-plan", json={"project_id": 1})
    assert response.is_success, response.text
    data = response.json()
    with factory() as db:
        assert writer_brief(db, 1, 4).strip() in data["user_prompt"]
    assert not data["constraints"]["plotholes"]
    assert "未来章纲暗号" not in data["user_prompt"]
    assert "旧伏笔暗号" not in data["system_prompt"]


def test_chapter_brief_keeps_primary_and_current_chapter_characters(env):
    _, factory, _ = env
    plan = deepcopy(PLAN)
    plan["characters"] = [
        dict(name="核心人物", debut=1, desire="守住邮局", motive="兑现承诺", flaw="不肯求助", change="学会信任"),
        *[
            dict(name=f"早期配角{i}", debut=2, desire="等待", motive="有牵挂", flaw="犹豫", change="作出选择")
            for i in range(12)
        ],
        dict(name="本章新角色", debut=6, desire="取信", motive="保护家人", flaw="冲动", change="学会克制"),
    ]
    plan["timeline"][1]["event"] = "林秋与本章新角色拆信"
    with factory.begin() as db:
        project = db.get(Project, 1)
        active = AssistantMessage(
            project_id=1, role="assistant", kind="story_active", text="启用的总纲",
            payload={"turn": 901, "plan": plan},
        )
        db.add(active)
        db.flush()

        brief = chapter_brief(db, 1, 6)

    assert "核心人物（" in brief
    assert "本章新角色（" in brief


def test_main_keeps_readonly_plan_and_cowriting_separate(env):
    from app.main import app
    _, factory, _ = env

    def dep():
        with factory() as db:
            yield db

    original = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = dep
    try:
        # 无需启动后台任务或执行真实库迁移。
        client = TestClient(app)
        assert client.get("/api/projects/1/story-plan").json()["outline_chapters"] == 0
        assert client.get(URL).json()["history"] == []
        client.close()
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def test_outline_drift_and_revision_scope(env):
    http, _, provider = env
    payload = dict(request_id=uuid4().hex, base=http.get(CHAPTERS).json()["base"], start=1,
                   count=1, message="写开篇", mode="manual", entries=[dict(chapter=1, entry="等信")])
    old = http.post(CHAPTERS, json=payload).json()["turn"]
    tid = post(http)
    assert apply(http, tid).is_success
    assert http.post(f"{CHAPTERS}/{old['id']}/apply", json={"confirm": True}).status_code == 409
    provider.chat.return_value = reply(PLAN)
    assert http.post(URL, json=body(http, "draft", section="timeline")).status_code == 502
    assert len(http.get(URL).json()["history"]) == 1
    provider.chat.return_value = json.dumps(dict(arc="只写来信", answer="保留", entries=[]))
    payload.update(request_id=uuid4().hex, base=http.get(CHAPTERS).json()["base"], mode="discuss", entries=None)
    assert http.post(CHAPTERS, json=payload).is_success
    ctx = json.loads(provider.chat.call_args.args[1])
    assert "旧邮戳" in str(ctx) and "老周替父寄信" not in str(ctx)


def test_dedupe_and_boundaries(env):
    http, _, _ = env
    payload = body(http)
    assert http.post(URL, json=payload).json() == http.post(URL, json=payload).json()
    assert http.post(URL, json={**payload, "message": "新要求"}).status_code == 409
    for key, change in [("volumes", {"end": 4}), ("timeline", {"chapter": 2}),
                        ("threads", {"echo": 7}), ("characters", {"debut": 7})]:
        invalid = body(http)
        invalid["plan"][key][0].update(change)
        assert http.post(URL, json=invalid).status_code == 422


def test_chapter_proof(env):
    http, factory, provider = env
    tid = post(http)
    assert apply(http, tid).json()["checks"][0]["state"] == "missing"
    path = f"{URL}/{tid}/review/0"
    with factory.begin() as db:
        db.add(Generation(id=1, project_id=1, segment_no=6, chapter_range="段6", text="旧邮戳"))
    assert http.post(path).status_code == 422
    with factory.begin() as db:
        db.get(Generation, 1).chapter_range = "第5–6章"
    assert http.get(URL).json()["checks"][0]["state"] == "ambiguous"
    with factory.begin() as db:
        db.get(Generation, 1).chapter_range = "第6章"
        db.get(Generation, 1).text = "老周终于承认了，"
        db.add(Generation(id=2, project_id=1, segment_no=7, chapter_range="第6章",
                          text="他替父亲寄信。"))
        assert screen_chapter(db, 1, "第6章", "老周") == [
            dict(question="谁寄的信", chapter=6, hits=["老周"], state="matched")]
        from app.generation.story_plan import manuscripts
        assert manuscripts(db, 1, [6])[6] == "老周终于承认了，\n\n他替父亲寄信。"
    report = dict(result="resolved", reason="他承认代寄",
                  quote="老周终于承认了，\n\n他替父亲寄信")
    provider.chat.return_value = json.dumps(dict(report, quote="根本不存在的原文"))
    assert http.post(path).status_code == 502
    provider.chat.return_value = json.dumps(report)
    assert http.post(path).json() == report
    assert http.get(URL).json()["checks"][0]["review"] == report
    with factory.begin() as db:
        db.get(Generation, 1).text = "他依然沉默。"
    check = http.get(URL).json()["checks"][0]
    assert check["state"] == "check" and check["review"] is None


def test_causal_edges_and_version_history(env):
    http, factory, _ = env
    tid = post(http)
    apply(http, tid)
    path = f"{URL}/{tid}/links"
    edge = dict(source=1, target=6, reason="挂号回执上的签名")
    for invalid in [[edge,edge], [dict(edge, target=2)], [dict(edge, source=6)]]:
        assert http.put(path, json=dict(links=invalid,revision=0)).status_code == 422
    assert http.put(path, json=dict(links=[edge],revision=0)).json()["links"] == [edge]
    assert http.put(path, json=dict(links=[],revision=0)).status_code == 409
    with factory() as db:
        assert "回执" not in chapter_brief(db,1,1)
        assert "回执" in chapter_brief(db,1,6)
    next_body = body(http)
    next_body["plan"]["overview"]["ending"] = "当面道歉"
    other = http.post(URL,json=next_body).json()["id"]
    info = apply(http,other).json()
    assert info["history"][0]["parent_id"] == tid
    assert info["history"][0]["changed"] == ["overview"] and info["links"] == [edge]
    assert http.put(path, json=dict(links=[],revision=1)).status_code == 409


def test_readers_count_only_verified_edition(env):
    http, factory, _ = env
    tid = post(http)
    apply(http, tid)
    with factory.begin() as db:
        db.add(Generation(id=1, project_id=1, segment_no=7, chapter_range="第6章", text="正文"))
    assert http.get(f"{URL}/{tid}/reading/7").status_code == 422
    version = http.get(f"{URL}/{tid}/reading/6").json()["version"]
    data = dict(chapter=6,version=version,reader="A",anticipation=2,pace="slow",note="等太久")
    path = f"{URL}/{tid}/readers"
    assert http.post(path,json=data).is_success
    assert http.post(path,json=dict(data,reader=" a ",pace="right")).json()["readers"][0]["count"] == 1
    stats = http.post(path,json=dict(data,reader="B",anticipation=5)).json()["readers"][0]
    assert (stats["anticipation"],stats["slow"],stats["right"]) == (3.5,1,1)
    with factory.begin() as db:
        assert not list_messages(db,1)
        db.get(Generation,1).text="第二版"
    assert http.get(URL).json()["readers"] == []
    assert http.post(path,json=data).status_code == 409


def test_recovery_and_review_without_keywords(env,monkeypatch):
    from app.generation import story_work as work
    http, factory, provider = env
    tid = post(http)
    apply(http, tid)
    path = f"{URL}/{tid}/automation"
    with factory.begin() as db:
        db.add(Generation(id=1, project_id=1, segment_no=8, chapter_range="第6章", text="是我替他寄出去的。"))
    assert not work.process(factory,1)
    assert http.put(path,json=dict(enabled=True,revision=0)).json()["checks"][0]["task"]=="pending"
    assert http.put(path,json=dict(enabled=False,revision=0)).status_code == 409
    with factory() as db:
        assert work.claim(db,1)
    assert not work.process(factory,1)
    now = work.time.time()
    monkeypatch.setattr(work, "time", Mock(time=lambda:now+work.LEASE+10))
    provider.chat.return_value = json.dumps(dict(result="partial",quote="替他寄出去的",reason="缺少后果"))
    assert work.process(factory,1)
    check = http.get(URL).json()["checks"][0]
    assert not check["hits"] and check["task"]=="done" and check["review"]["result"]=="partial"
    assert not work.process(factory,1)
    assert provider.chat.call_count == 1
    with factory.begin() as db:
        db.get(Generation,1).text = "老周走远了。"
    provider.chat.side_effect = TimeoutError()
    assert work.process(factory,1)
    assert http.get(URL).json()["checks"][0]["task"]=="waiting"
    assert not work.process(factory,1)
    assert http.put(path,json=dict(enabled=False,revision=1)).is_success
    assert not work.process(factory,1)
    assert http.get(URL).json()["automation"] == dict(enabled=False,revision=2)


def critique(quote="思念"):
    return json.dumps(dict(strength="以信串联父女", findings=[dict(
        category="动机", title="为何等信", why="读者难以理解她对这封信的执着",
        evidence=[dict(ref="characters.0.motive", quote=quote)], target="characters.0.motive",
        options=[dict(title="保留思念",cost="更内敛",replacement="思念父亲，怕自己忘记他的字迹"),
                 dict(title="改为内疚",cost="更沉重",replacement="为去年没去送别而内疚")])]))


def test_editor_citations_trial_and_recheck(env):
    http, factory, model = env
    tid = post(http)
    apply(http, tid)
    path = f"{URL}/{tid}"
    rev = http.get(path).json()["audit"]["revision"]
    model.chat.return_value = critique("不存在的动机")
    assert http.post(path+"/audit", json=dict(revision=rev)).status_code == 502
    assert not http.get(path).json()["audit"]["strength"]
    model.chat.return_value = critique()
    audit = http.post(path+"/audit", json=dict(revision=rev)).json()["audit"]
    assert audit["findings"][0]["original"]["text"] == "思念"
    assert http.post(path+"/audit", json=dict(revision=rev)).status_code == 409
    body = dict(revision=audit["revision"],finding=0,option=1)
    child = http.post(path+"/trial", json=body).json()
    assert http.post(path+"/trial", json=body).json()["id"] == child["id"]
    expected = dict(PLAN, characters=[dict(PLAN["characters"][0],motive="为去年没去送别而内疚")])
    assert child["plan"] == normalized_plan(expected)
    assert not child["audit"]["strength"] and child["trial"]["before"] == "思念"
    assert http.get(URL).json()["active"] == tid and http.get(path).json()["plan"] == normalized_plan(PLAN)
    model.chat.return_value = json.dumps(dict(strength="具体的内疚", findings=[]))
    result = http.post(f"{URL}/{child['id']}/audit",json=dict(revision=child["audit"]["revision"]))
    assert result.json()["audit"]["strength"] == "具体的内疚"
    assert "上轮试改" in model.chat.call_args.args[1]
    with factory() as db:
        assert not list_messages(db,1)
        assert not db.get(Project,1).outline
    assert apply(http,child["id"]).is_success
    assert http.post(path+"/trial",json=body).status_code == 409


def test_editor_structural_preserve_and_model_boundary(env):
    http, _, model = env
    payload = body(http)
    payload["plan"]["characters"][0]["motive"] = "等信"
    t = http.post(URL,json=payload).json()
    assert t["audit"]["structural"][0]["category"] == "动机"
    assert not model.chat.called
    path = f"{URL}/{t['id']}"
    lock = dict(target="characters.0.motive",keep=True,revision=t["audit"]["revision"])
    assert http.put(path+"/preserve",json=dict(lock,target="timeline.0.chapter")).status_code == 422
    kept = http.put(path+"/preserve",json=lock).json()["audit"]
    assert kept["preserve"][lock["target"]]["text"] == "等信"
    assert http.put(path+"/preserve",json=lock).status_code == 409
    model.chat.return_value = critique("等信")
    assert http.post(path+"/audit",json=dict(revision=kept["revision"])).status_code == 502
    model.chat.return_value = reply({"characters":PLAN["characters"]})
    assert http.post(URL,json=body(http,"draft",parent_id=t["id"],section="characters")).status_code == 502
    model.chat.return_value = reply({"overview":dict(PLAN["overview"],ending="两人告别")})
    child = post(http,"draft",parent_id=t["id"],section="overview")
    assert http.get(f"{URL}/{child}").json()["audit"]["preserve"] == kept["preserve"]
    assert http.post(path.replace("/1/story","/2/story")+"/audit",
                     json=dict(revision=kept["revision"])).status_code == 404
