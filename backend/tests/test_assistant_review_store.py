# -*- coding: utf-8 -*-
"""助理终审回执落库：pass/fail 都留痕，写库失败不影响编排。"""
from __future__ import annotations

import json
import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents.author import save_assistant_review  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import AssistantReview, Generation, Project  # noqa: E402

Base.metadata.create_all(bind=engine)


def _project(db) -> Project:
    project = Project(title="终审留痕测试")
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _generation(db, project, segment_no=1) -> Generation:
    gen = Generation(
        project_id=project.id, segment_no=segment_no,
        chapter_range=f"第{segment_no}章", text="正文",
    )
    db.add(gen)
    db.commit()
    db.refresh(gen)
    return gen


def test_saves_fail_review_with_issues_and_rework():
    db = SessionLocal()
    try:
        project = _project(db)
        gen = _generation(db, project)
        review = {
            "role": "assistant", "status": "fail", "score": 70,
            "issues": [{"code": "STYLE_GATE", "severity": "error",
                        "target": "body", "message": "文风硬指标未达标"}],
            "rework": {"scope": "targeted", "targets": ["body"]},
        }
        save_assistant_review(
            db, project, review,
            writer={"segment_no": gen.segment_no}, chapter_range="第1章",
        )
        row = db.query(AssistantReview).filter_by(project_id=project.id).one()
        assert row.verdict == "fail"
        assert row.score == 70
        assert row.generation_id == gen.id
        assert row.segment_no == 1
        assert row.chapter_range == "第1章"
        assert row.round_no == 1
        assert json.loads(row.issues_json)[0]["code"] == "STYLE_GATE"
        assert json.loads(row.rework_json)["scope"] == "targeted"
    finally:
        db.close()


def test_saves_pass_review_without_rework():
    db = SessionLocal()
    try:
        project = _project(db)
        gen = _generation(db, project, segment_no=2)
        review = {"role": "assistant", "status": "pass", "score": 100,
                  "issues": [], "rework": None}
        save_assistant_review(
            db, project, review,
            writer={"segment_no": gen.segment_no}, chapter_range="第2章",
            round_no=2,
        )
        row = db.query(AssistantReview).filter_by(project_id=project.id).one()
        assert row.verdict == "pass"
        assert row.rework_json is None
        assert row.round_no == 2
    finally:
        db.close()


def test_missing_segment_still_saves_review():
    """写手没产出正文时没有段号：回执仍要留痕，只是不关联正文行。"""
    db = SessionLocal()
    try:
        project = _project(db)
        review = {"role": "assistant", "status": "fail", "score": 70,
                  "issues": [{"code": "EMPTY_BODY", "severity": "error",
                              "target": "body", "message": "写手没有产出正文"}],
                  "rework": {"scope": "targeted", "targets": ["body"]}}
        save_assistant_review(db, project, review, writer={"segment_no": None})
        row = db.query(AssistantReview).filter_by(project_id=project.id).one()
        assert row.generation_id is None
        assert row.segment_no is None
    finally:
        db.close()


def test_save_failure_does_not_raise():
    """写库失败只记日志：编排不能因为留痕失败而丢正文。"""
    class _BrokenDB:
        def add(self, obj):
            raise RuntimeError("db down")

        def commit(self):
            raise RuntimeError("db down")

        def rollback(self):
            pass

    save_assistant_review(
        _BrokenDB(), SimpleNamespace(id=1),
        {"status": "pass", "score": 100, "issues": [], "rework": None},
    )
