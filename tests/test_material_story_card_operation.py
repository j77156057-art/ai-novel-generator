"""素材包 / 设定卡提卡（2026-12-08 收敛项目资产）的契约回归。

守三件事：

1. 新增素材/设定卡：必填项缺失时说明原因，不提必然 422 的卡；
2. 修改：只把用户点名的字段放进 body（PATCH 语义），并带旧值供确认；
3. 删除：走 DELETE 且进破坏性集合（前端要确认词），跨项目 id 直接拒绝。
"""

from __future__ import annotations

import pytest

from app.agents.registry import invoke_tool
from app.db import Base, SessionLocal, engine
from app.models import Project, ProjectMaterial, StoryCard


@pytest.fixture(autouse=True)
def _clean_state():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


def _project(db) -> Project:
    proj = Project(
        title="资产收敛测试",
        target_length=5000,
        mode="quick",
        status="created",
        generation_length=3000,
        premise="一个雨夜的悬疑故事。",
    )
    db.add(proj)
    db.commit()
    db.refresh(proj)
    return proj


def _material(db, project_id: int) -> ProjectMaterial:
    row = ProjectMaterial(
        project_id=project_id,
        title="九十年代县城录像厅",
        summary="票价两块，通宵场放港片。",
        use_case="年代场景",
        category="民俗",
        origin="manual",
        status="usable",
        fingerprint="test-fingerprint",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _card(db, project_id: int) -> StoryCard:
    card = StoryCard(
        project_id=project_id,
        kind="character",
        title="陈默",
        fields={"identity": "外卖员"},
        enabled=True,
        sort_order=0,
    )
    db.add(card)
    db.commit()
    db.refresh(card)
    return card


def _propose(db, project_id: int, key: str, params: dict) -> dict:
    return invoke_tool(
        "propose_operation", db=db, project_id=project_id,
        action_key=key, params=params,
    )


def test_material_add_builds_post_card():
    db = SessionLocal()
    try:
        proj = _project(db)
        res = _propose(db, proj.id, "material_add", {
            "title": "雨夜霓虹灯招牌",
            "summary": "八十年代香港街头招牌样式。",
            "category": "视觉",
            "tags": ["霓虹", "街景"],
        })
    finally:
        db.close()

    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "material_add"
    assert card["method"] == "POST"
    assert card["body"]["title"] == "雨夜霓虹灯招牌"
    assert card["body"]["tags"] == ["霓虹", "街景"]


def test_material_add_requires_title():
    db = SessionLocal()
    try:
        proj = _project(db)
        res = _propose(db, proj.id, "material_add", {"summary": "只有摘要"})
    finally:
        db.close()
    assert res["ok"] is False
    assert "标题" in res["note"]


def test_material_update_sends_only_named_fields():
    db = SessionLocal()
    try:
        proj = _project(db)
        row = _material(db, proj.id)
        res = _propose(db, proj.id, "material_update", {
            "material_id": row.id,
            "summary": "改成：通宵场连放三部港片。",
        })
    finally:
        db.close()

    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "material_update"
    assert card["method"] == "PATCH"
    # PATCH 语义：只带用户点名的字段，不能把整行覆盖回去。
    assert card["body"] == {"summary": "改成：通宵场连放三部港片。"}
    assert card["detail"]["old_title"] == "九十年代县城录像厅"


def test_material_update_rejects_foreign_id():
    db = SessionLocal()
    try:
        proj = _project(db)
        other = _project(db)
        row = _material(db, other.id)
        res = _propose(db, proj.id, "material_update", {
            "material_id": row.id, "summary": "越权改",
        })
    finally:
        db.close()
    assert res["ok"] is False
    assert "不属于本项目" in res["note"]


def test_material_delete_is_destructive():
    db = SessionLocal()
    try:
        proj = _project(db)
        row = _material(db, proj.id)
        res = _propose(db, proj.id, "material_delete", {"material_id": row.id})
    finally:
        db.close()

    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "material_delete"
    assert card["method"] == "DELETE"
    assert card["detail"]["destructive"] is True
    assert card["detail"]["confirm_phrase"]


def test_story_card_add_and_invalid_kind():
    db = SessionLocal()
    try:
        proj = _project(db)
        ok = _propose(db, proj.id, "story_card_add", {
            "kind": "scene", "title": "福安巷", "fields": {"location": "福安巷口"},
        })
        bad = _propose(db, proj.id, "story_card_add", {
            "kind": "not-a-kind", "title": "x",
        })
    finally:
        db.close()

    assert ok["ok"] is True, ok
    assert ok["pending_action"]["body"]["title"] == "福安巷"
    assert bad["ok"] is False
    assert "卡片类型" in bad["note"]


def test_story_card_update_and_delete():
    db = SessionLocal()
    try:
        proj = _project(db)
        card = _card(db, proj.id)
        updated = _propose(db, proj.id, "story_card_update", {
            "card_id": card.id, "title": "陈默（主角）",
        })
        deleted = _propose(db, proj.id, "story_card_delete", {"card_id": card.id})
    finally:
        db.close()

    assert updated["ok"] is True, updated
    up = updated["pending_action"]
    assert up["method"] == "PATCH"
    assert up["body"] == {"title": "陈默（主角）"}
    assert up["detail"]["old_title"] == "陈默"

    assert deleted["ok"] is True, deleted
    assert deleted["pending_action"]["method"] == "DELETE"
    assert deleted["pending_action"]["detail"]["destructive"] is True
