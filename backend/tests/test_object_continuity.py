# -*- coding: utf-8 -*-
"""P2 物件连续性检查（只报告、不阻断、零模型）。"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.generation.object_continuity import check_object_continuity
from app.models import Generation, KgEntity, Project


def _session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed(session, *, with_items=True):
    project = Project(
        title="物件连续性测试", reference_novel_ids=[10],
        plot_bible={"characters": [{"name": "程野"}, {"name": "许南"}, {"name": "外婆"}]},
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    if with_items:
        session.add(KgEntity(
            project_id=project.id, kind="item", canonical_name="信封", aliases=[],
            attrs={"held_by": "程野", "description": "藏在箱子侧袋里"}, mention_count=3))
        session.add(KgEntity(
            project_id=project.id, kind="item", canonical_name="牛皮纸信封", aliases=["信"],
            attrs={"held_by": "程野", "description": "三年前写给许南的信"}, mention_count=1))
        session.commit()
    return project


def test_holder_conflict_detected_when_other_handles_item():
    db = _session()
    try:
        project = _seed(db)
        text = "许南把牛皮纸信封塞进自己的行李箱，拉链拉得紧紧的。"
        report = check_object_continuity(db, project, text, current_seg=2)
        assert report["checked_items"] >= 1
        codes = [i["code"] for i in report["issues"]]
        assert "possible_holder_conflict" in codes
        issue = next(i for i in report["issues"] if i["code"] == "possible_holder_conflict")
        assert issue["ledger_owner"] == "程野"
        assert issue["other"] == "许南"
        assert issue["item"] == "牛皮纸信封"
        assert report["passed"] is False
    finally:
        db.close()


def test_transfer_mentioning_owner_is_not_flagged():
    db = _session()
    try:
        project = _seed(db)
        text = "程野把牛皮纸信封递给许南，许南接过来放进了包里。"
        report = check_object_continuity(db, project, text, current_seg=2)
        assert not [i for i in report["issues"] if i["code"] == "possible_holder_conflict"]
    finally:
        db.close()


def test_restart_detected_against_prior_segment():
    db = _session()
    try:
        project = _seed(db)
        prior = "程野把牛皮纸信封塞进侧袋，又把拉链仔细拉好。"
        db.add(Generation(project_id=project.id, segment_no=1, text=prior))
        db.commit()
        text = "程野把牛皮纸信封塞进侧袋，拉链拉好，转身就走了。"
        report = check_object_continuity(db, project, text, current_seg=2)
        codes = [i["code"] for i in report["issues"]]
        assert "object_action_restart" in codes
        issue = next(i for i in report["issues"] if i["code"] == "object_action_restart")
        assert issue["item"] == "牛皮纸信封"
        assert issue["similarity"]["lcs"] >= 12 or issue["similarity"]["jaccard"] >= 0.45
    finally:
        db.close()


def test_report_only_helper_does_not_touch_passed():
    from app.generation import engine

    db = _session()
    try:
        project = _seed(db)
        quality = {"passed": True}
        warnings: list[str] = []
        engine._attach_object_continuity_report(
            db, project, "许南把牛皮纸信封塞进自己的行李箱。", quality, warnings, 2)
        assert quality["passed"] is True
        assert quality["object_continuity"]["mode"] == "report"
        assert quality["object_continuity"]["passed"] is False
        assert any("物件连续性提示（仅报告，不阻断）" in w for w in warnings)
    finally:
        db.close()


def test_no_items_no_quality_key():
    from app.generation import engine

    db = _session()
    try:
        project = _seed(db, with_items=False)
        quality: dict = {"passed": True}
        warnings: list[str] = []
        engine._attach_object_continuity_report(db, project, "许南走了。", quality, warnings, 1)
        assert "object_continuity" not in quality
        assert warnings == []
        report = check_object_continuity(db, project, "许南走了。", current_seg=1)
        assert report["checked_items"] == 0
    finally:
        db.close()
