# -*- coding: utf-8 -*-
"""P3：物件账本只读投影（接口 / 助手工具 / 动作目录）。"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.kg.item_ledger import project_object_ledger
from app.models import KgEntity, Project, StoryCard


def _session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed(session):
    project = Project(
        title="物件账本测试", reference_novel_ids=[10],
        plot_bible={"characters": [{"name": "程野"}, {"name": "许南"}]},
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    session.add(KgEntity(
        project_id=project.id, kind="item", canonical_name="信封", aliases=[],
        attrs={"held_by": "程野", "description": "藏在箱子侧袋里"}, mention_count=3))
    session.add(KgEntity(
        project_id=project.id, kind="item", canonical_name="牛皮纸信封", aliases=["信"],
        attrs={"held_by": "许南", "description": "三年前写给许南的信"}, mention_count=1))
    session.add(KgEntity(
        project_id=project.id, kind="item", canonical_name="行李箱", aliases=[],
        attrs={"held_by": "程野", "description": "程野的箱子"}, mention_count=1))
    session.add(StoryCard(
        project_id=project.id, kind="item", title="牛皮纸信封",
        fields={"owner": "程野", "notes": "来自知识图谱；已合并别名：信封、信"},
        enabled=True, sort_order=0))
    session.commit()
    return project


def test_project_object_ledger_merges_aliases_and_reports_conflicts():
    db = _session()
    try:
        project = _seed(db)
        ledger = project_object_ledger(db, project)
        assert ledger["project_id"] == project.id
        assert ledger["version"] == "object-ledger-v1"
        names = [item["name"] for item in ledger["items"]]
        assert "牛皮纸信封" in names
        assert "信封" not in names
        assert "行李箱" in names
        envelope = next(i for i in ledger["items"] if i["name"] == "牛皮纸信封")
        assert envelope["owner"] == "程野"
        assert "信封" in envelope["aliases"] and "信" in envelope["aliases"]
        assert envelope["card_owner"] == "程野"
        assert envelope["card_title"] == "牛皮纸信封"
        assert "许南" in envelope["conflicts"]
        assert any(c["item"] == "牛皮纸信封" for c in ledger["ledger_conflicts"])
    finally:
        db.close()


def test_object_ledger_route_and_404():
    from app.routers.projects import get_object_ledger

    db = _session()
    try:
        project = _seed(db)
        out = get_object_ledger(project.id, db)
        assert out["items"]
        assert any(i["name"] == "牛皮纸信封" for i in out["items"])
        with pytest.raises(HTTPException) as exc:
            get_object_ledger(999999, db)
        assert exc.value.status_code == 404
    finally:
        db.close()


def test_ledger_is_read_only_in_assistant_tools_and_action_catalog():
    from app.agents.action_catalog import match_actions, model_tool_names
    from app.agents.registry import ALLOWED_READ_ONLY_TOOLS, invoke_tool

    assert "get_object_ledger" in ALLOWED_READ_ONLY_TOOLS
    assert "get_object_ledger" in model_tool_names()
    keys = [item.key for item in match_actions("查一下物件账本，信封在谁手里", limit=5)]
    assert "object_ledger" in keys

    db = _session()
    try:
        project = _seed(db)
        result = invoke_tool("get_object_ledger", db=db, project_id=project.id)
        assert result["status"] == "ok"
        assert result["items"]
        assert result["project_id"] == project.id
    finally:
        db.close()
