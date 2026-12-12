# -*- coding: utf-8 -*-
"""质检修复任务：只修不重生成，成功和失败都必须落库。"""
from __future__ import annotations

import json
import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents import outline_jobs, qa_jobs  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import OutlineRun, Project  # noqa: E402

Base.metadata.create_all(bind=engine)


def _new_project(db, chapters: int = 12) -> Project:
    project = Project(title="质检修复测试")
    project.outline = [
        f"第{index}章《标题{index}》：陈默在奶茶店查账，林甜甜递来备用钥匙。"
        for index in range(1, chapters + 1)
    ]
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_repair_job_runs_pipeline(monkeypatch):
    monkeypatch.setattr(qa_jobs, "_load_provider", lambda db: object())
    captured: dict = {}

    def fake_pipeline(db, project, provider, start, end, **kwargs):
        captured["range"] = (start, end)
        captured["severities"] = kwargs.get("severities")
        captured["max_chapters"] = kwargs.get("max_chapters")
        return {
            "semantic_audit_repair": {"status": "no_change"},
            "continuity_scan": {"summary": {"deterministic": 0}},
        }

    monkeypatch.setattr(outline_jobs, "run_semantic_pipeline", fake_pipeline)
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = qa_jobs.create_qa_run(db, project.id, "repair", chapters=12)
        qa_jobs.run_qa_repair_job(run.id, project.id, {
            "from_chapter": 1,
            "to_chapter": 99,
            "severity": ["high"],
            "max_chapters": 5,
        })
        db.expire_all()
        saved = db.get(OutlineRun, run.id)
        assert saved.status == "success"
        assert saved.stage == "qa:repair:done"
        assert captured["range"] == (1, 12)
        assert captured["severities"] == ("high",)
        assert captured["max_chapters"] == 5
        payload = json.loads(saved.result_json or "{}")
        assert payload["range"] == [1, 12]
        assert payload["semantic_audit_repair"]["status"] == "no_change"
    finally:
        db.close()


def test_repair_job_records_failure(monkeypatch):
    monkeypatch.setattr(qa_jobs, "_load_provider", lambda db: object())
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = qa_jobs.create_qa_run(db, project.id, "repair", chapters=12)
        qa_jobs.run_qa_repair_job(run.id, project.id + 9999, {"from_chapter": 1})
        db.expire_all()
        saved = db.get(OutlineRun, run.id)
        assert saved.status == "failed"
        assert "项目不存在" in (saved.error or "")
        assert saved.finished_at is not None
    finally:
        db.close()
