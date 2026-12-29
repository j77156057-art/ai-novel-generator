"""Phase 2 切默认第一步：向导提交后说明新引擎（参考书分析）状态。

2026-12-30 起向导默认不跑旧叙事蒸馏，改依赖入库时自动跑的 `corpus_pipeline`；
作者点生成若分析未完成会 409，所以提交消息必须把状态说清楚。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Project, RawNovel, StyleRuleCard
from app.routers.assistant_wizard import _engine_ready_note


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _project(db, *, status: str = "done", card: bool = True) -> Project:
    novel = RawNovel(
        title="参考书", status="ready", content_hash="hash-1",
        pipeline_json={"status": status},
    )
    db.add(novel)
    db.flush()
    project = Project(
        title="测试项目", reference_novel_ids=[novel.id], active_novel_id=novel.id,
    )
    db.add(project)
    if card:
        db.add(StyleRuleCard(
            project_id=0, card_id="ind_engine_note", dim="对白风格",
            text="对白短句打断，说话前先给动作。",
            source={"kind": "induced", "novel_id": novel.id},
            status="active",
        ))
    db.commit()
    db.refresh(project)
    return project


def test_no_reference_novels_returns_empty(db):
    project = Project(title="无参考书", reference_novel_ids=[])
    db.add(project)
    db.commit()
    assert _engine_ready_note(db, project) == ""


def test_engine_ready_says_can_write(db):
    project = _project(db, status="done", card=True)
    note = _engine_ready_note(db, project)
    assert "参考书分析已就绪" in note
    assert "可以直接写" in note


def test_running_pipeline_says_wait(db):
    project = _project(db, status="running", card=True)
    note = _engine_ready_note(db, project)
    assert "还没跑完" in note
    assert "running" in note


def test_failed_pipeline_asks_retry(db):
    project = _project(db, status="failed", card=False)
    note = _engine_ready_note(db, project)
    assert "未完成" in note
    assert "重试" in note
