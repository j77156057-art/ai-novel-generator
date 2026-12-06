# -*- coding: utf-8 -*-
"""作者编排后台任务：登记、成功、失败、异常、并发租约都必须落库。"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents import author_jobs  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.generation import inflight  # noqa: E402
from app.models import AuthorRun, Project  # noqa: E402

Base.metadata.create_all(bind=engine)


def _new_project(db) -> Project:
    project = Project(title="作者编排测试")
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _patch_provider(monkeypatch):
    monkeypatch.setattr(
        "app.routers.settings.load_persisted_llm_config", lambda db: None
    )
    monkeypatch.setattr(
        "app.llm.registry.get_provider_registry",
        lambda: SimpleNamespace(get=lambda role: object()),
    )
    monkeypatch.setattr(
        author_jobs, "_resolve_chapter_label", lambda db, project, raw: "第1章"
    )


def _run(db, project, **kwargs):
    run = author_jobs.create_author_run(
        db, project.id, kwargs.get("chapter_range"), kwargs.get("max_chars"))
    author_jobs.run_author_job(
        run.id, project.id,
        kwargs.get("chapter_range"), kwargs.get("max_chars"),
        kwargs.get("auto_rework", True), kwargs.get("max_rework_rounds", 1),
    )
    db.expire_all()
    return db.get(AuthorRun, run.id)


def test_create_run_is_pending():
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = author_jobs.create_author_run(db, project.id, "第2章", 3000)
        assert run.status == "pending"
        assert run.chapter_range == "第2章"
        assert run.max_chars == 3000
        assert run.finished_at is None
    finally:
        db.close()


def test_run_success_writes_result(monkeypatch):
    _patch_provider(monkeypatch)
    monkeypatch.setattr(
        "app.agents.author.run_author_agent",
        lambda *a, **k: {
            "role": "author", "status": "pass",
            "outline": {"status": "ok"},
            "writer": {"chars": 3200},
            "assistant": {"status": "pass", "score": 100},
            "manual_required": False,
        },
    )
    db = SessionLocal()
    try:
        project = _new_project(db)
        saved = _run(db, project)
        assert saved.status == "success"
        assert saved.finished_at is not None
        assert saved.chapter_range == "第1章"
        assert '"manual_required": false' in (saved.result_json or "")
    finally:
        db.close()


def test_run_keeps_review_fail_as_success(monkeypatch):
    """终审 fail 是任务正常结束：状态 success，结论在 result 里。"""
    _patch_provider(monkeypatch)
    monkeypatch.setattr(
        "app.agents.author.run_author_agent",
        lambda *a, **k: {
            "role": "author", "status": "fail",
            "assistant": {"status": "fail", "score": 70},
            "manual_required": True,
        },
    )
    db = SessionLocal()
    try:
        project = _new_project(db)
        saved = _run(db, project)
        assert saved.status == "success"
        assert '"manual_required": true' in (saved.result_json or "")
    finally:
        db.close()


def test_run_catches_exception(monkeypatch):
    _patch_provider(monkeypatch)

    def boom(*args, **kwargs):
        raise RuntimeError("渠道超时")

    monkeypatch.setattr("app.agents.author.run_author_agent", boom)
    db = SessionLocal()
    try:
        project = _new_project(db)
        saved = _run(db, project)
        assert saved.status == "failed"
        assert "渠道超时" in (saved.error or "")
        assert saved.finished_at is not None
    finally:
        db.close()


def test_run_refuses_when_project_busy(monkeypatch):
    """已有生成在跑时直接失败，不并发写两段正文。"""
    _patch_provider(monkeypatch)
    called = {"agent": False}

    def _agent(*args, **kwargs):
        called["agent"] = True
        return {"status": "pass"}

    monkeypatch.setattr("app.agents.author.run_author_agent", _agent)
    db = SessionLocal()
    try:
        project = _new_project(db)
        assert inflight.try_begin(project.id)
        try:
            saved = _run(db, project)
        finally:
            inflight.end(project.id)
        assert saved.status == "failed"
        assert "已有生成在进行中" in (saved.error or "")
        assert called["agent"] is False
    finally:
        db.close()


def test_run_releases_lease_after_finish(monkeypatch):
    _patch_provider(monkeypatch)
    monkeypatch.setattr(
        "app.agents.author.run_author_agent",
        lambda *a, **k: {"status": "pass", "manual_required": False},
    )
    db = SessionLocal()
    try:
        project = _new_project(db)
        _run(db, project)
        assert inflight.is_in_flight(project.id) is False
    finally:
        db.close()
