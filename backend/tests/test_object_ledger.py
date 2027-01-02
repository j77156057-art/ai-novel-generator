# -*- coding: utf-8 -*-
"""P3：物件账本只读投影（接口 / 助手工具 / 动作目录）。"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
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



# ---------------------------------------------------------------------------
# P3 纠正面（写操作）：改持有者 / 禁用重复导入卡 / 手动合并，带审计
# ---------------------------------------------------------------------------

def _add_card(db, project, title, *, owner="", notes="", enabled=True):
    card = StoryCard(
        project_id=project.id, kind="item", title=title,
        fields={"owner": owner, "notes": notes}, enabled=enabled, sort_order=1)
    db.add(card)
    db.commit()
    db.refresh(card)
    return card


def _audits(db, project):
    from app.models import ObjectLedgerCorrection

    return list(db.scalars(
        select(ObjectLedgerCorrection)
        .where(ObjectLedgerCorrection.project_id == project.id)
        .order_by(ObjectLedgerCorrection.id)
    ).all())


def test_correct_owner_updates_kg_card_and_audit():
    from app.kg.item_ledger import correct_owner
    from app.models import KgEntity

    db = _session()
    try:
        project = _seed(db)
        alias_card = _add_card(db, project, "信封", owner="程野", notes="来自知识图谱：信封")
        main_card = db.scalar(select(StoryCard).where(StoryCard.title == "牛皮纸信封"))
        assert main_card is not None
        ledger0 = project_object_ledger(db, project)
        assert [d["title"] for d in ledger0["duplicate_cards"]] == ["信封"]

        ledger = correct_owner(db, project, "信封", "许南")
        envelope = next(i for i in ledger["items"] if i["name"] == "牛皮纸信封")
        assert envelope["owner"] == "许南"
        assert envelope["card_owner"] == "许南"
        assert "许南" not in envelope["conflicts"]
        # KG 两个成员实体都改了；两张关联卡 owner 也都改了
        entities = list(db.scalars(select(KgEntity).where(KgEntity.kind == "item")).all())
        envelope_entities = [e for e in entities
                             if e.canonical_name in ("信封", "牛皮纸信封")]
        assert len(envelope_entities) == 2
        for row in envelope_entities:
            assert row.attrs["held_by"] == "许南"
        db.refresh(alias_card)
        db.refresh(main_card)
        assert alias_card.fields["owner"] == "许南"
        assert main_card.fields["owner"] == "许南"

        rows = _audits(db, project)
        assert len(rows) == 1
        assert rows[0].action == "correct_owner"
        assert rows[0].item_name == "牛皮纸信封"
        assert rows[0].payload["before_owner"] == "程野"
        assert rows[0].payload["after_owner"] == "许南"
        assert sorted(rows[0].payload["entity_ids"]) == sorted(
            e.id for e in envelope_entities)

        with pytest.raises(ValueError):
            correct_owner(db, project, "不存在的物件", "程野")
        with pytest.raises(ValueError):
            correct_owner(db, project, "信封", "   ")
    finally:
        db.close()


def test_disable_duplicate_card_only_for_kg_alias_card():
    from app.kg.item_ledger import disable_duplicate_card

    db = _session()
    try:
        project = _seed(db)
        alias_card = _add_card(db, project, "信封", owner="程野", notes="来自知识图谱：信封")
        hand_card = _add_card(db, project, "手写道具", owner="程野", notes="作者手写")
        main_card = db.scalar(select(StoryCard).where(StoryCard.title == "牛皮纸信封"))
        assert main_card is not None

        ledger = disable_duplicate_card(db, project, alias_card.id)
        assert ledger["duplicate_cards"] == []
        db.refresh(alias_card)
        db.refresh(hand_card)
        db.refresh(main_card)
        assert alias_card.enabled is False
        assert hand_card.enabled is True
        assert main_card.enabled is True
        envelope = next(i for i in ledger["items"] if i["name"] == "牛皮纸信封")
        assert envelope["card_title"] == "牛皮纸信封"

        rows = _audits(db, project)
        assert [(r.action, r.item_name) for r in rows] == [
            ("disable_duplicate", "信封")]
        assert rows[0].payload["card_id"] == alias_card.id
        assert rows[0].payload["main_card_id"] == main_card.id

        for bad in (main_card.id, hand_card.id, 999999):
            with pytest.raises(ValueError):
                disable_duplicate_card(db, project, bad)
    finally:
        db.close()


def test_merge_items_merges_two_groups_and_audits():
    from app.kg.item_ledger import merge_items
    from app.models import KgEntity

    db = _session()
    try:
        project = _seed(db)
        db.add(KgEntity(
            project_id=project.id, kind="item", canonical_name="箱子", aliases=[],
            attrs={"held_by": "程野", "description": "床底下的旧箱子"}, mention_count=2))
        db.commit()
        before = project_object_ledger(db, project)
        names_before = [i["name"] for i in before["items"]]
        assert "箱子" in names_before and "行李箱" in names_before

        after = merge_items(db, project, "箱子", "行李箱")
        names_after = [i["name"] for i in after["items"]]
        assert "行李箱" in names_after
        assert "箱子" not in names_after
        assert len(names_after) == len(names_before) - 1
        suitcase = next(i for i in after["items"] if i["name"] == "行李箱")
        assert "箱子" in suitcase["aliases"]

        rows = _audits(db, project)
        assert len(rows) == 1
        assert rows[0].action == "merge"
        assert rows[0].item_name == "行李箱"
        assert rows[0].payload["source"] == "箱子"
        assert rows[0].payload["target"] == "行李箱"

        with pytest.raises(ValueError):
            merge_items(db, project, "行李箱", "箱子")  # 已同组
        with pytest.raises(ValueError):
            merge_items(db, project, "不存在", "行李箱")
        with pytest.raises(ValueError):
            merge_items(db, project, "行李箱", "行李箱")  # 同名
    finally:
        db.close()


def test_correction_routes_validate_and_return_ledger():
    from app.routers.projects import (
        ObjectLedgerCorrectOwnerRequest,
        ObjectLedgerDisableDuplicateRequest,
        ObjectLedgerMergeRequest,
        correct_object_owner,
        disable_object_duplicate,
        merge_object_items,
    )

    db = _session()
    try:
        project = _seed(db)
        alias_card = _add_card(db, project, "信封", owner="程野", notes="来自知识图谱：信封")
        out = correct_object_owner(
            project.id, ObjectLedgerCorrectOwnerRequest(item="信封", owner="许南"), db)
        assert next(i for i in out["items"] if i["name"] == "牛皮纸信封")["owner"] == "许南"
        out = disable_object_duplicate(
            project.id, ObjectLedgerDisableDuplicateRequest(card_id=alias_card.id), db)
        assert out["duplicate_cards"] == []
        out = merge_object_items(
            project.id, ObjectLedgerMergeRequest(source="行李箱", target="牛皮纸信封"), db)
        merged = next(i for i in out["items"] if "行李箱" in i["aliases"]
                      or i["name"] == "牛皮纸信封")
        assert merged["name"] == "牛皮纸信封"
        assert "行李箱" in merged["aliases"]

        with pytest.raises(HTTPException) as exc:
            correct_object_owner(
                project.id, ObjectLedgerCorrectOwnerRequest(item="没有", owner="程野"), db)
        assert exc.value.status_code == 400
        with pytest.raises(HTTPException) as exc:
            disable_object_duplicate(
                project.id, ObjectLedgerDisableDuplicateRequest(card_id=999999), db)
        assert exc.value.status_code == 400
        with pytest.raises(HTTPException) as exc:
            merge_object_items(
                project.id, ObjectLedgerMergeRequest(source="没有", target="行李箱"), db)
        assert exc.value.status_code == 400
        with pytest.raises(HTTPException) as exc:
            correct_object_owner(
                999999, ObjectLedgerCorrectOwnerRequest(item="信封", owner="程野"), db)
        assert exc.value.status_code == 404
    finally:
        db.close()
