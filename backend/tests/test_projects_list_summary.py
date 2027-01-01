"""`GET /api/projects` 的列表契约：只返回轻量字段。

背景（2026-12-09 实测）：列表带 `plot_bible` / `outline` / `style_narrative`
等重字段时，50 个项目的响应到 **89MB**，书架首屏要几十秒。这个测试锁住
「重字段不进列表」——完整资料只能走 `GET /api/projects/{id}`。

跑法：pytest backend/tests/test_projects_list_summary.py -q
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Generation, Project
from app.routers.projects import list_projects, router
from app.schemas import ProjectSummaryOut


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


def _seed(db) -> Project:
    project = Project(
        title="大书",
        plot_bible={"synopsis": "很长的梗概" * 5000},
        outline=["第%d章：这一章很长" % i for i in range(200)],
        # R90：旧项目级文风档案列已删除；列表重字段用仍在用的 narrative_lenses 代表。
        narrative_lenses={"lenses": [{"name": "镜头" * 5000}]},
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    for chapter in (1, 2):
        db.add(Generation(
            project_id=project.id,
            segment_no=chapter,
            chapter_range=f"第{chapter}章",
            text="正文",
        ))
    db.commit()
    return project


def test_list_projects_returns_summary_only(db):
    _seed(db)
    rows = list_projects(db)
    assert len(rows) == 1

    dumped = ProjectSummaryOut.model_validate(rows[0]).model_dump()
    assert dumped["title"] == "大书"
    assert dumped["segment_count"] == 2
    # 书卡/导航需要的字段必须在。
    for key in ("id", "genre", "style", "premise", "reference_novel_ids", "mode"):
        assert key in dumped
    # 重字段一个都不许进列表。
    for heavy in ("plot_bible", "outline", "style_dims", "narrative_lenses"):
        assert heavy not in dumped


def test_list_route_is_wired_to_summary_schema():
    route = next(
        r for r in router.routes
        if getattr(r, "path", "") == "/api/projects" and "GET" in r.methods
    )
    assert "ProjectSummaryOut" in str(route.response_model)
