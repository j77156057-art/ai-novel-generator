# -*- coding: utf-8 -*-
"""P1 物品持有账本与设定卡去重（R94 跨段连续性修复）。"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.kg import item_ledger
from app.kg.item_ledger import build_item_ledger, format_item_ledger
from app.models import KgEntity, Project, StoryCard


def _session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed_project_with_envelope(session):
    project = Project(title="连续性测试", reference_novel_ids=[10])
    session.add(project)
    session.commit()
    session.refresh(project)
    session.add(KgEntity(
        project_id=project.id, kind="item", canonical_name="信封", aliases=[],
        attrs={"held_by": "程野", "description": "藏在箱子侧袋里"},
        mention_count=3,
    ))
    session.add(KgEntity(
        project_id=project.id, kind="item", canonical_name="牛皮纸信封",
        aliases=["信"], attrs={"held_by": "许南", "description": "三年前写给许南的信"},
        mention_count=1,
    ))
    session.add(KgEntity(
        project_id=project.id, kind="item", canonical_name="行李箱", aliases=[],
        attrs={"held_by": "程野", "description": "程野的箱子"}, mention_count=1,
    ))
    session.add(KgEntity(
        project_id=project.id, kind="item", canonical_name="二十四寸行李箱", aliases=[],
        attrs={"held_by": "许南", "description": "许南去上海带的行李箱"},
        mention_count=0,
    ))
    session.commit()
    return project


def test_ledger_emits_one_row_per_identity_group(monkeypatch):
    db = _session()
    try:
        project = _seed_project_with_envelope(db)
        facts = [
            {"item_name": "信封", "status": "held", "lines": [
                {"owner_name": "程野", "chapter": 1, "valid_from": 1, "order_key": 100}]},
            {"item_name": "牛皮纸信封", "status": "held", "lines": [
                {"owner_name": "许南", "chapter": 2, "valid_from": 2, "order_key": 200}]},
        ]
        monkeypatch.setattr(
            item_ledger.holding_read, "current_item_holdings",
            lambda items, **kwargs: facts,
        )
        rows = build_item_ledger(db, project, [], generated_db="unused")
        names = [row["name"] for row in rows]
        # 信封/牛皮纸信封 合成一行；行李箱与二十四寸行李箱不合并。
        assert names.count("牛皮纸信封") == 1
        assert "信封" not in names
        assert "行李箱" in names and "二十四寸行李箱" in names
        envelope = next(r for r in rows if r["name"] == "牛皮纸信封")
        # owner 与设定卡同源（KG 属性，最新实体=程野）；旧记录单列而不是并列 owner。
        assert envelope["owner"] == "程野"
        assert "许南" in envelope["conflicts"]
        text = format_item_ledger(rows)
        assert "归 程野 持有" in text
        assert "另有旧记录：许南" in text
        assert text.count("归 许南 持有") == 1  # 只属于二十四寸行李箱
    finally:
        db.close()


def test_ledger_falls_back_to_all_groups_when_no_mentions(monkeypatch):
    db = _session()
    try:
        project = _seed_project_with_envelope(db)
        monkeypatch.setattr(
            item_ledger.holding_read, "current_item_holdings",
            lambda items, **kwargs: [],
        )
        rows = build_item_ledger(db, project, [], generated_db="unused")
        # 4 条实体归成 3 组：信封/牛皮纸信封 合并，两只行李箱各自成组。
        assert len(rows) == 3
        assert all(row["owner"] for row in rows)
    finally:
        db.close()


def test_fluid_holding_owner_used_when_kg_attr_missing(monkeypatch):
    db = _session()
    try:
        project = _seed_project_with_envelope(db)
        entity = db.query(KgEntity).filter_by(
            project_id=project.id, canonical_name="行李箱").one()
        entity.attrs = {"description": "程野的箱子"}
        db.commit()
        facts = [{"item_name": "行李箱", "status": "held", "lines": [
            {"owner_name": "许南", "chapter": 4, "valid_from": 4, "order_key": 400,
             "hold_type": "custody"}]}]
        monkeypatch.setattr(
            item_ledger.holding_read, "current_item_holdings",
            lambda items, **kwargs: facts,
        )
        rows = build_item_ledger(db, project, [{"name": "行李箱"}], generated_db="unused")
        row = next(r for r in rows if r["name"] == "行李箱")
        assert row["owner"] == "许南"
        assert row["owner_source"] == "item_holding"
        assert "第 4 段" in format_item_ledger([row])
    finally:
        db.close()


def test_render_suppresses_kg_alias_card_but_keeps_author_card(monkeypatch):
    from app.generation import story_cards

    db = _session()
    try:
        project = _seed_project_with_envelope(db)
        db.add(StoryCard(
            project_id=project.id, kind="item", title="牛皮纸信封",
            fields={"owner": "程野", "notes": "来自知识图谱（提及 1 次）；已合并别名：信封"},
            enabled=True, sort_order=0,
        ))
        db.add(StoryCard(
            project_id=project.id, kind="item", title="信封",
            fields={"owner": "程野", "notes": "来自知识图谱（提及 3 次）"},
            enabled=True, sort_order=1,
        ))
        db.commit()
        block = story_cards.render_for_project(db, project.id)
        assert "牛皮纸信封" in block
        # KG 导入的别名卡被去重：道具卡里没有单独的「信封」条目
        item_section = block.split("◆ 道具卡", 1)[1]
        assert "\n1. " in item_section or "\n2. " in item_section
        assert ". 信封\n" not in item_section

        # 作者手写的卡（notes 不是 KG 导入）即使同名也要保留
        db.add(StoryCard(
            project_id=project.id, kind="item", title="信封",
            fields={"owner": "程野", "notes": "我自己写的设定"}, enabled=True))
        db.commit()
        block2 = story_cards.render_for_project(db, project.id)
        assert ". 信封\n" in block2.split("◆ 道具卡", 1)[1]
    finally:
        db.close()
