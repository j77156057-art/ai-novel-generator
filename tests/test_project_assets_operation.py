"""力量体系 / 副本结构 / 人物模板提卡（2026-12-08 收敛项目资产第二段）。

守四件事：

1. 「整表保存」端点不会因为只改一部分而清空另一部分（服务端先用现状补齐）；
2. 空结构保存被拒绝，清空必须走独立的破坏性卡片（带确认词）；
3. 副本条目缺 title 时说明原因，不提必然 422 的卡；
4. 人物模板应用 / 取消都只动项目引用，模板 id 不存在时直接拒绝。
"""

from __future__ import annotations

import pytest

from app.agents.registry import invoke_tool
from app.db import Base, SessionLocal, engine
from app.models import CharacterTemplate, Project


@pytest.fixture(autouse=True)
def _clean_state():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


def _project(db, **extra) -> Project:
    proj = Project(
        title="资产收敛测试",
        target_length=5000,
        mode="quick",
        status="created",
        generation_length=3000,
        premise="一个雨夜的悬疑故事。",
        **extra,
    )
    db.add(proj)
    db.commit()
    db.refresh(proj)
    return proj


def _propose(db, project_id: int, key: str, params: dict | None = None) -> dict:
    return invoke_tool(
        "propose_operation", db=db, project_id=project_id,
        action_key=key, params=params or {},
    )


def _template(db) -> CharacterTemplate:
    row = CharacterTemplate(
        id="full:9a3f1166f4e6:1f2a3b4c",
        tier="full",
        tier_signature="sig",
        source_ids=[1],
        source_ids_hash="source-hash",
        content_hash="content-hash",
        rules=["先给角色一个具体的处境，再让他在处境里做选择。"],
        n_chunks=12,
    )
    db.add(row)
    db.commit()
    return row


def test_power_system_save_builds_card():
    db = SessionLocal()
    try:
        proj = _project(db)
        res = _propose(db, proj.id, "power_system_save", {
            "systems": [{
                "名称": "修仙",
                "境界": [
                    {"名称": "炼气", "档位": "入门"},
                    {"名称": "筑基", "档位": "小成"},
                ],
            }],
        })
    finally:
        db.close()

    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "power_system_save"
    assert card["method"] == "POST"
    assert card["endpoint"] == f"/api/projects/{proj.id}/power-system"
    structure = card["body"]["power_system"]["体系"]
    assert structure[0]["名称"] == "修仙"
    assert len(structure[0]["境界"]) == 2


def test_power_system_save_keeps_existing_systems_when_only_tiers_given():
    db = SessionLocal()
    try:
        proj = _project(db, plot_bible={
            "power_system": {"体系": [{
                "名称": "武道",
                "境界": [{"名称": "明劲", "档位": "入门"}],
            }]},
        })
        res = _propose(db, proj.id, "power_system_save", {
            "tiers": [{"名称": "外门弟子", "档位": "入门", "人数": "数百"}],
        })
    finally:
        db.close()

    assert res["ok"] is True, res
    body = res["pending_action"]["body"]
    # 保存端点对空 power_system 的语义是「删除该键」，所以服务端必须先补齐现状。
    assert body["power_system"]["体系"][0]["名称"] == "武道"
    assert body["tiers"][0]["名称"] == "外门弟子"


def test_power_system_save_rejects_empty():
    db = SessionLocal()
    try:
        proj = _project(db)
        res = _propose(db, proj.id, "power_system_save", {})
    finally:
        db.close()
    assert res["ok"] is False
    assert "要保存什么" in res["note"]


def test_power_system_clear_is_destructive_and_requires_existing():
    db = SessionLocal()
    try:
        empty = _project(db)
        rejected = _propose(db, empty.id, "power_system_clear")

        proj = _project(db, plot_bible={
            "power_system": {"体系": [{"名称": "修仙", "境界": []}]},
        })
        res = _propose(db, proj.id, "power_system_clear")
    finally:
        db.close()

    assert rejected["ok"] is False
    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "power_system_clear"
    assert card["detail"]["destructive"] is True
    assert card["detail"]["confirm_phrase"]
    assert card["body"] == {"power_system": {}, "tiers": []}


def test_dungeons_save_normalizes_and_requires_title():
    db = SessionLocal()
    try:
        proj = _project(db)
        ok = _propose(db, proj.id, "dungeons_save", {
            "dungeons": [{
                "title": "夜班车库",
                "rules": ["零点后只留在有光区域", "不对视无牌车"],
                "chapter_from": 1,
                "chapter_to": 6,
            }],
        })
        missing = _propose(db, proj.id, "dungeons_save", {
            "dungeons": [{"background": "没有标题"}],
        })
        empty = _propose(db, proj.id, "dungeons_save", {"dungeons": []})
    finally:
        db.close()

    assert ok["ok"] is True, ok
    card = ok["pending_action"]
    assert card["method"] == "POST"
    assert card["endpoint"] == f"/api/projects/{proj.id}/dungeons"
    saved = card["body"]["dungeons"][0]
    assert saved["title"] == "夜班车库"
    # 规则数组按渲染口径压成一句话，端点的 normalize 不接受嵌套结构。
    assert saved["rules"] == "零点后只留在有光区域；不对视无牌车"

    assert missing["ok"] is False
    assert "title" in missing["note"]
    assert empty["ok"] is False
    assert "清空" in empty["note"]


def test_dungeons_clear_is_destructive():
    db = SessionLocal()
    try:
        proj = _project(db, plot_bible={
            "dungeons": [{"seq": 1, "title": "夜班车库"}],
        })
        res = _propose(db, proj.id, "dungeons_clear")
    finally:
        db.close()

    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "dungeons_clear"
    assert card["detail"]["destructive"] is True
    assert card["body"] == {"dungeons": []}


def test_character_template_apply_and_clear():
    db = SessionLocal()
    try:
        proj = _project(db)
        row = _template(db)
        applied = _propose(db, proj.id, "character_template_apply", {
            "template_id": row.id,
        })
        unknown = _propose(db, proj.id, "character_template_apply", {
            "template_id": "full:nope:00000000",
        })
    finally:
        db.close()

    assert applied["ok"] is True, applied
    card = applied["pending_action"]
    assert card["method"] == "POST"
    assert card["endpoint"] == (
        f"/api/projects/{proj.id}/character-templates/apply"
    )
    assert card["body"] == {"template_id": row.id}
    assert card["detail"]["tier"] == "full"

    assert unknown["ok"] is False
    assert "不存在" in unknown["note"]


def test_character_template_clear_requires_applied_template():
    db = SessionLocal()
    try:
        plain = _project(db)
        rejected = _propose(db, plain.id, "character_template_clear")

        proj = _project(db, character_template_id="full:9a3f1166f4e6:1f2a3b4c")
        res = _propose(db, proj.id, "character_template_clear")
    finally:
        db.close()

    assert rejected["ok"] is False
    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "character_template_clear"
    assert card["method"] == "DELETE"
    assert card["endpoint"] == f"/api/projects/{proj.id}/character-template"
    assert card["detail"]["template_id"] == "full:9a3f1166f4e6:1f2a3b4c"
    # 取消应用只清引用，不是破坏性动作。
    assert "destructive" not in card["detail"]
