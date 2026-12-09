# -*- coding: utf-8 -*-
"""C9 API：审计/去重任务登记、门禁、报告、去重应用。"""
from __future__ import annotations

import pathlib
import sys

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.db import Base  # noqa: E402
from app.models import OutlineRun, Project  # noqa: E402
from app.routers import outline_qa as qa_router  # noqa: E402
from app.routers.outline_qa import (  # noqa: E402
    QAAuditIn,
    QADedupApplyIn,
    QADedupIn,
    QAGateIn,
    apply_qa_dedup,
    get_qa_job,
    get_qa_report,
    run_qa_gate,
    start_qa_audit,
    start_qa_dedup,
)


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _seed(db) -> Project:
    project = Project(title="QA API 测试")
    project.outline = [f"第{i}章《章{i}》：事件{i}推进" for i in range(1, 11)]
    project.plot_bible = {
        "characters": [{
            "name": "陈默", "role": "骑手", "motivation": "活下去",
            "first_chapter": 1, "arc": "从自保到担责",
        }],
        "outline_agent": {
            "timeline": [
                {"chapter": i, "in_story_time": f"第{i}天", "event": f"事件{i}"}
                for i in range(1, 11)
            ],
            "events": [
                {"chapter": i, "title": f"章{i}", "summary": f"事件{i}推进"}
                for i in range(1, 11)
            ],
        },
    }
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_gate_and_report(db):
    project = _seed(db)
    result = run_qa_gate(project.id, QAGateIn(), db=db)
    assert result["status"] == "pass"

    report = get_qa_report(project.id, db=db)
    assert report["gate"]["status"] == "pass"
    assert report["audit"] is None


def test_start_audit_creates_qa_run(db):
    project = _seed(db)
    tasks = BackgroundTasks()
    response = start_qa_audit(
        project.id,
        QAAuditIn(from_chapter=1, to_chapter=5),
        tasks,
        db=db,
    )
    assert response["status"] == "pending"
    run = db.get(OutlineRun, response["job_id"])
    assert run is not None
    assert run.project_id == project.id
    assert run.stage == "qa:audit"
    assert run.chapters == 5
    assert len(tasks.tasks) == 1

    job = get_qa_job(project.id, run.id, db=db)
    assert job["status"] == "pending"


def test_start_dedup_requires_audit(db):
    project = _seed(db)
    with pytest.raises(HTTPException) as exc:
        start_qa_dedup(project.id, QADedupIn(), BackgroundTasks(), db=db)
    assert exc.value.status_code == 400

    project.plot_bible = {
        **project.plot_bible,
        "outline_qa": {
            "last_audit": {"issues": [
                {"chapter": 2, "type": "filler", "severity": "high", "reason": "x"}
            ]}
        },
    }
    db.commit()

    response = start_qa_dedup(project.id, QADedupIn(), BackgroundTasks(), db=db)
    run = db.get(OutlineRun, response["job_id"])
    assert run.stage == "qa:dedup"


def test_apply_dedup_requires_confirm_and_writes(db, tmp_path, monkeypatch):
    project = _seed(db)
    project.plot_bible = {
        **project.plot_bible,
        "outline_qa": {
            "last_audit": {"issues": []},
            "last_dedup_plan": {
                "proposals": [{
                    "chapter": 2, "title": "新题", "summary": "第二章新推进",
                }],
                "prefix_chapters": 1,
            },
        },
    }
    db.commit()

    with pytest.raises(HTTPException):
        apply_qa_dedup(project.id, QADedupApplyIn(confirm=False), db=db)

    monkeypatch.setattr(qa_router, "BACKEND", tmp_path)
    result = apply_qa_dedup(project.id, QADedupApplyIn(confirm=True), db=db)
    db.expire_all()
    current = db.get(Project, project.id)
    assert current.outline[1] == "第2章《新题》：第二章新推进"
    assert result["applied"] == [2]
    assert pathlib.Path(result["backup"]).exists()
    # 应用回执必须写在新的 plot_bible 上，不能覆盖章纲/事件
    assert current.plot_bible["outline_qa"]["last_dedup_apply"]["applied"] == [2]
    assert current.plot_bible["outline_qa"]["last_audit"] == {"issues": []}
    assert current.plot_bible["outline_agent"]["events"][1]["title"] == "新题"


def test_get_qa_job_rejects_non_qa_run(db):
    project = _seed(db)
    run = OutlineRun(project_id=project.id, stage="generating", force=False)
    db.add(run)
    db.commit()
    with pytest.raises(HTTPException):
        get_qa_job(project.id, run.id, db=db)
