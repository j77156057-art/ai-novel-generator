# -*- coding: utf-8 -*-
"""C9 后台任务：审计与去重计划落库。"""
from __future__ import annotations

import json
import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents import qa_jobs  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import OutlineRun, Project  # noqa: E402

Base.metadata.create_all(bind=engine)


class _Provider:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = 0

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls += 1
        return self.reply


def _project(db, issues: list[dict] | None = None) -> Project:
    project = Project(title="QA worker 测试")
    project.outline = [f"第{i}章《章{i}》：事件{i}推进" for i in range(1, 6)]
    project.plot_bible = {
        "characters": [{
            "name": "陈默", "role": "骑手", "motivation": "活",
            "first_chapter": 1, "arc": "成长",
        }],
        "outline_agent": {
            "timeline": [
                {"chapter": i, "in_story_time": f"第{i}天"} for i in range(1, 6)
            ],
        },
    }
    if issues is not None:
        project.plot_bible = {
            **project.plot_bible,
            "outline_qa": {"last_audit": {"issues": issues}},
        }
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_audit_job_persists_report(monkeypatch):
    db = SessionLocal()
    project = _project(db)
    run = qa_jobs.create_qa_run(db, project.id, "audit", chapters=5)
    run_id = run.id
    project_id = project.id

    reply = json.dumps({"issues": [{
        "chapter": 1, "type": "filler", "severity": "high",
        "reason": "无推进", "evidence": "第1章：事件1推进",
    }]}, ensure_ascii=False)
    provider = _Provider(reply)
    monkeypatch.setattr(qa_jobs, "_load_provider", lambda _db: provider)
    qa_jobs.run_qa_audit_job(run_id, project_id, {
        "from_chapter": 1, "to_chapter": 5, "chunk_size": 100,
        "overlap": 0, "severity": ["high", "medium"],
    })
    db.expire_all()
    current_run = db.get(OutlineRun, run_id)
    current_project = db.get(Project, project_id)
    assert current_run.status == "success"
    assert current_run.stage == "qa:audit:done"
    report = current_project.plot_bible["outline_qa"]["last_audit"]
    assert report["issues"][0]["chapter"] == 1
    assert current_run.result_json is not None
    db.close()


def test_dedup_plan_job_persists_plan(monkeypatch):
    db = SessionLocal()
    project = _project(db, issues=[{
        "chapter": 2, "type": "filler", "severity": "high",
        "reason": "无推进", "suggestion": "换支线",
    }])
    run = qa_jobs.create_qa_run(db, project.id, "dedup", chapters=10)
    run_id = run.id
    project_id = project.id

    reply = json.dumps({"events": [{
        "chapter": 2, "title": "新题", "summary": "第二章新推进",
    }]}, ensure_ascii=False)
    provider = _Provider(reply)
    monkeypatch.setattr(qa_jobs, "_load_provider", lambda _db: provider)
    qa_jobs.run_qa_dedup_plan_job(run_id, project_id, {
        "max_chapters": 10, "batch_size": 5, "context": 1,
        "prefix_chapters": 1,
    })
    db.expire_all()
    current_run = db.get(OutlineRun, run_id)
    current_project = db.get(Project, project_id)
    assert current_run.status == "success"
    plan = current_project.plot_bible["outline_qa"]["last_dedup_plan"]
    assert plan["proposals"][0]["chapter"] == 2
    assert plan["prefix_chapters"] == 1
    db.close()
