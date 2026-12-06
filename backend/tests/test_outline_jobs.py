# -*- coding: utf-8 -*-
"""全量大纲后台任务：登记、成功、失败、异常都必须落库。"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents import outline_jobs  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import OutlineRun, Project  # noqa: E402

Base.metadata.create_all(bind=engine)


def _new_project(db) -> Project:
    project = Project(title="大纲任务测试")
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


def test_create_run_is_pending():
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = outline_jobs.create_outline_run(db, project.id, 12, False)
        assert run.status == "pending"
        assert run.chapters == 12
        assert run.finished_at is None
    finally:
        db.close()


def test_run_success_writes_result(monkeypatch):
    _patch_provider(monkeypatch)
    monkeypatch.setattr(
        "app.agents.author.run_outline_agent",
        lambda *a, **k: {"status": "generated", "chapters": 12, "characters": 8},
    )
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = outline_jobs.create_outline_run(db, project.id, 12, False)
        outline_jobs.run_outline_job(run.id, project.id, 12, False)
        db.expire_all()
        saved = db.get(OutlineRun, run.id)
        assert saved.status == "success"
        assert saved.finished_at is not None
        assert "chapters" in (saved.result_json or "")
    finally:
        db.close()


def test_run_reports_failure(monkeypatch):
    _patch_provider(monkeypatch)
    monkeypatch.setattr(
        "app.agents.author.run_outline_agent",
        lambda *a, **k: {"status": "failed", "reason": "模型输出无法解析"},
    )
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = outline_jobs.create_outline_run(db, project.id, None, False)
        outline_jobs.run_outline_job(run.id, project.id, None, False)
        db.expire_all()
        saved = db.get(OutlineRun, run.id)
        assert saved.status == "failed"
        assert "模型输出无法解析" in (saved.error or "")
    finally:
        db.close()


def test_run_catches_exception(monkeypatch):
    _patch_provider(monkeypatch)

    def boom(*args, **kwargs):
        raise RuntimeError("渠道超时")

    monkeypatch.setattr("app.agents.author.run_outline_agent", boom)
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = outline_jobs.create_outline_run(db, project.id, None, False)
        outline_jobs.run_outline_job(run.id, project.id, None, False)
        db.expire_all()
        saved = db.get(OutlineRun, run.id)
        assert saved.status == "failed"
        assert "渠道超时" in (saved.error or "")
        assert saved.finished_at is not None
    finally:
        db.close()
