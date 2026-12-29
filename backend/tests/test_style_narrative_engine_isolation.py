"""`engine._style_narrative` 的新引擎隔离：不命中旧 `style_distills` 库。

背景（Round45 E2E 实测，项目 54）：新引擎项目自身没有 `style_narrative` 字段，
但 `_degraded_narrative` 会按「参考书来源覆盖」从旧库捞一份历史档，prompt 里
混进旧路径块（【文风档案：从参考语料实测】【文体基线】【文笔量化审计】等），
新流程实际变成混合路径。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Project, RawNovel, StyleRuleCard
from app.style.corpus_pipeline import corpus_engine_ready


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


def _ready_book(db, *, status="done") -> RawNovel:
    novel = RawNovel(title="参考书", status="ready", pipeline_json={"status": status})
    db.add(novel)
    db.flush()
    return novel


def _ready_project(db, novel: RawNovel, *, style_narrative=None) -> Project:
    project = Project(
        title="项目", reference_novel_ids=[novel.id],
        style_narrative=style_narrative,
    )
    db.add(project)
    db.flush()
    db.add(StyleRuleCard(
        project_id=0, card_id=f"ind_{novel.id}", dim="narrative", text="规则",
        source={"novel_id": novel.id}, status="active",
    ))
    db.commit()
    db.refresh(project)
    return project


def test_new_engine_project_skips_legacy_library(db, monkeypatch):
    """新引擎就绪 + 无旧档 ⇒ 直接 None，且完全不进旧取档链路。"""
    from app.generation import engine as engine_mod

    novel = _ready_book(db)
    project = _ready_project(db, novel)
    assert corpus_engine_ready(db, project) is True

    calls: list[str] = []

    def boom(*args, **kwargs):
        calls.append("called")
        raise AssertionError("新引擎项目不应进入旧叙事档案取档")

    monkeypatch.setattr("app.style.narrative.project_narrative_safe", boom)
    assert engine_mod._style_narrative(db, project) is None
    assert calls == []


def test_legacy_project_still_uses_old_path(db, monkeypatch):
    """项目已有旧 `style_narrative` ⇒ 即便 pipeline 就绪也走旧路径（旧项目不受影响）。"""
    from app.generation import engine as engine_mod

    novel = _ready_book(db)
    project = _ready_project(
        db, novel, style_narrative={"fingerprint": {"tier": "full"}})
    seen: list[object] = []

    def fake_safe(db_session, proj, **kwargs):
        seen.append("safe")
        return {"rules": []}

    monkeypatch.setattr("app.style.narrative.project_narrative_safe", fake_safe)
    monkeypatch.setattr(
        "app.style.narrative.attach_adopted_dimension_guidance",
        lambda db_session, profile: profile)
    monkeypatch.setattr(
        "app.style.narrative.attach_rule_weights",
        lambda db_session, profile, pid: profile)
    out = engine_mod._style_narrative(db, project)
    assert seen == ["safe"]
    assert out == {"rules": []}


def test_not_ready_project_falls_back_to_old_path(db, monkeypatch):
    """pipeline 未就绪（没有 done 状态）⇒ 不隔离，仍走旧路径。"""
    from app.generation import engine as engine_mod

    novel = _ready_book(db, status="running")
    project = _ready_project(db, novel)
    assert corpus_engine_ready(db, project) is False
    seen: list[str] = []

    def fake_safe(db_session, proj, **kwargs):
        seen.append("safe")
        return {"rules": []}

    monkeypatch.setattr("app.style.narrative.project_narrative_safe", fake_safe)
    monkeypatch.setattr(
        "app.style.narrative.attach_adopted_dimension_guidance",
        lambda db_session, profile: profile)
    monkeypatch.setattr(
        "app.style.narrative.attach_rule_weights",
        lambda db_session, profile, pid: profile)
    assert engine_mod._style_narrative(db, project) == {"rules": []}
    assert seen == ["safe"]
