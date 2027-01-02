# -*- coding: utf-8 -*-
"""物品身份归一 + 道具卡回填。

覆盖三件事（全部用内存 SQLite，不写生产库、不调模型）：

1. ``group_items`` 的保守归并：``信封`` + ``牛皮纸信封`` 合并；``行李箱`` 与
   ``二十四寸行李箱`` 必须保持两组；owner 先看 ``last_chapter`` 再看提及数；
2. ``sync_from_project`` 对一组物品实体只建一张卡（不再一个实体一张）；
3. ``resolve_item_cards`` 的 dry-run 不写库，apply 只更新主卡 owner、重复卡保留。

跑法（仓库根）：``python -m pytest backend/tests/test_item_identity.py -q``
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.generation.story_cards import resolve_item_cards, sync_from_project
from app.kg.item_identity import (
    group_item_names,
    group_items,
    normalize_item_name,
    owner_for_group,
)
from app.models import KgEntity, Project, StoryCard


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


def _project(db, title: str = "物品身份测试") -> Project:
    project = Project(title=title, premise="测试")
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _item(db, project: Project, name: str, *, aliases: list[str] | None = None,
          attrs: dict | None = None, mentions: int = 1,
          last_chapter: int | None = None,
          novel_id: int | None = None) -> KgEntity:
    entity = KgEntity(
        project_id=project.id,
        novel_id=novel_id,
        kind="item",
        canonical_name=name,
        aliases=list(aliases or []),
        attrs=dict(attrs or {}),
        mention_count=mentions,
        last_chapter=last_chapter,
    )
    db.add(entity)
    db.commit()
    db.refresh(entity)
    return entity


def _card(project: Project, title: str, fields: dict, *, enabled: bool = True,
          sort_order: int = 0) -> StoryCard:
    card = StoryCard(
        project_id=project.id, kind="item", title=title, fields=fields,
        enabled=enabled, sort_order=sort_order,
    )
    return card


# ── 归并规则 ──────────────────────────────────────────────────────────


def test_group_merges_envelope_pair_and_keeps_suitcases_apart(db):
    project = _project(db)
    _item(db, project, "信封", attrs={
        "held_by": "程野",
        "description": "边角起毛，一个字没写，藏在箱子侧袋里",
    }, mentions=3)
    _item(db, project, "牛皮纸信封", aliases=["信"], attrs={
        "held_by": "许南",
        "description": "程野三年前写给许南的信，封口用透明胶粘过又撕开过",
    }, mentions=1)
    _item(db, project, "行李箱",
          attrs={"held_by": "程野", "description": "程野的箱子"}, mentions=1)
    _item(db, project, "二十四寸行李箱",
          attrs={"held_by": "许南", "description": "许南去上海带的行李箱"},
          mentions=0)
    _item(db, project, "未知", attrs={"held_by": "某人"}, mentions=999)

    groups = group_items(db, project)
    assert len(groups) == 3  # 信封对合并 + 两只不同箱子各自一组；占位名被过滤
    by_canon = {group.canonical_name: group for group in groups}

    envelope = by_canon["牛皮纸信封"]
    assert len(envelope.entity_ids) == 2
    assert envelope.names == ["牛皮纸信封", "信封"]  # 最长名做规范名
    assert envelope.aliases == ["信"]
    assert "containment_alias" in envelope.merge_reason
    # 组内“最新实体”按 last_chapter → mentions：信封提及 3 次，压过牛皮纸信封 1 次
    assert envelope.owner == "程野"
    assert envelope.owner_conflicts == ["许南"]
    assert envelope.description == "边角起毛，一个字没写，藏在箱子侧袋里"
    assert envelope.last_chapter is None
    assert envelope.mention_count == 4

    # 两只不同箱子：二十四寸行李箱没有 aliases，“别名头部”条件不成立，禁止合并
    suitcase = by_canon["行李箱"]
    large_suitcase = by_canon["二十四寸行李箱"]
    assert suitcase.entity_ids and large_suitcase.entity_ids
    assert set(suitcase.entity_ids).isdisjoint(large_suitcase.entity_ids)
    assert suitcase.merge_reason == ""
    assert large_suitcase.merge_reason == ""
    assert suitcase.owner == "程野"
    assert large_suitcase.owner == "许南"

    names_map = group_item_names(groups)
    assert names_map["牛皮纸信封"] == ("牛皮纸信封", "信封")
    assert owner_for_group(envelope) == "程野"

    # 规范化只影响比较，不改库值
    assert normalize_item_name(" 牛皮纸 信封 ") == "牛皮纸信封"
    assert normalize_item_name("「信封」") == "信封"


def test_group_owner_uses_last_chapter_then_mentions(db):
    project = _project(db, "owner 选择")
    _item(db, project, "铜钥匙", attrs={"held_by": "甲"}, mentions=9, last_chapter=2)
    _item(db, project, "钥匙", attrs={"held_by": "乙"}, mentions=2, last_chapter=8)
    _item(db, project, "老铜钥匙", aliases=["钥"], attrs={"held_by": "丙"},
          mentions=7, last_chapter=8)

    groups = group_items(db, project)
    assert len(groups) == 1
    group = groups[0]
    assert len(group.entity_ids) == 3
    assert group.canonical_name == "老铜钥匙"  # 最长名
    # 同 last_chapter=8 时按 mentions：丙 7 > 乙 2；甲的章号 2 直接出局
    assert group.owner == "丙"
    assert group.owner_conflicts == ["乙", "甲"]
    assert group.last_chapter == 8
    assert group.mention_count == 18


def test_group_items_honours_prompt_book_scope(db):
    """书白名单外的 item 实体不参与归并（与 sync / _active_item_entries 同口径）。"""
    project = _project(db, "书白名单")
    project.active_novel_id = 10
    db.commit()
    _item(db, project, "钥匙", attrs={"held_by": "本书"}, mentions=2)
    _item(db, project, "本书的钥匙", aliases=["钥匙"], attrs={"held_by": "本书"},
          mentions=1, novel_id=10)
    _item(db, project, "别的书的钥匙", aliases=["钥匙"], attrs={"held_by": "别的书"},
          mentions=9, novel_id=999)

    groups = group_items(db, project)
    assert len(groups) == 1  # 999 那本不在白名单，不并、不成组
    group = groups[0]
    assert len(group.entity_ids) == 2
    assert group.mention_count == 3
    assert group.owner == "本书"
    assert "别的书" not in group.owner_conflicts


# ── 同步：一组物品实体只建一张卡 ─────────────────────────────────────


def test_sync_from_project_creates_one_item_card_for_envelope_pair(db):
    project = _project(db, "同步归组")
    _item(db, project, "信封", attrs={
        "held_by": "程野",
        "description": "边角起毛，一个字没写，藏在箱子侧袋里",
    }, mentions=3)
    _item(db, project, "牛皮纸信封", aliases=["信"], attrs={
        "held_by": "许南",
        "description": "程野三年前写给许南的信",
    }, mentions=1)

    result = sync_from_project(db, project)
    db.commit()
    assert result["created"] == 1

    cards = (
        db.query(StoryCard)
        .filter(StoryCard.project_id == project.id, StoryCard.kind == "item")
        .all()
    )
    assert len(cards) == 1  # 两个 KG 实体 → 只一张卡
    card = cards[0]
    assert card.title == "牛皮纸信封"
    assert card.fields["owner"] == "程野"  # 组口径 owner，不是两个
    assert "来自知识图谱" in card.fields["notes"]
    assert "已合并别名：信封、信" in card.fields["notes"]
    assert "KG 另记持有者：许南" in card.fields["notes"]

    # 再同步一次不重复建卡
    assert sync_from_project(db, project)["created"] == 0


# ── 回填：dry-run 不写库、apply 只动主卡 ─────────────────────────────


def test_resolve_item_cards_dry_run_then_apply_keeps_duplicate(db):
    project = _project(db, "回填")
    _item(db, project, "信封", attrs={
        "held_by": "程野",
        "description": "边角起毛，一个字没写，藏在箱子侧袋里",
    }, mentions=3)
    _item(db, project, "牛皮纸信封", aliases=["信"], attrs={
        "held_by": "许南",
        "description": "程野三年前写给许南的信",
    }, mentions=1)

    duplicate = _card(project, "信封", {
        "category": "杂物",
        "owner": "程野",
        "function": "边角起毛，一个字没写，藏在箱子侧袋里",
        "notes": "来自知识图谱（提及 3 次）",
    }, sort_order=0)
    main = _card(project, "牛皮纸信封", {
        "category": "杂物",
        "owner": "许南",
        "function": "程野三年前写给许南的信",
        "notes": "来自知识图谱（提及 1 次）",
    }, sort_order=1)
    db.add_all([duplicate, main])
    db.commit()

    dry = resolve_item_cards(db, project)
    assert dry["dry_run"] is True
    assert dry["groups"] == 1
    assert dry["updated"] == 0          # 预演不写库
    assert dry["would_update"] == 1
    assert dry["skipped"] == 0
    assert [item["card_id"] for item in dry["would_disable"]] == [duplicate.id]
    assert not db.dirty and not db.new  # 会话里没有待写对象

    candidate = dry["candidates"][0]
    assert candidate["main_card_id"] == main.id
    assert candidate["duplicate_card_ids"] == [duplicate.id]
    assert candidate["owner_before"] == "许南"
    assert candidate["owner"] == "程野"
    assert candidate["notes_added"] == [
        "已合并别名：信封、信",
        "KG 另记持有者：许南",
    ]

    db.refresh(main)
    db.refresh(duplicate)
    assert main.fields["owner"] == "许南"                     # 预演未改
    assert "已合并别名" not in (main.fields.get("notes") or "")

    applied = resolve_item_cards(db, project, dry_run=False)
    db.commit()
    assert applied["updated"] == 1

    db.refresh(main)
    assert main.fields["owner"] == "程野"
    assert main.fields["function"] == "程野三年前写给许南的信"  # 其它字段不动
    assert "已合并别名：信封、信" in main.fields["notes"]
    assert "KG 另记持有者：许南" in main.fields["notes"]
    # 重复卡既不删也不禁用
    db.refresh(duplicate)
    assert db.get(StoryCard, duplicate.id) is not None
    assert duplicate.enabled is True
    assert duplicate.fields["owner"] == "程野"

    # 幂等：再跑一次不重复写、不重复追加备注
    again = resolve_item_cards(db, project, dry_run=False)
    db.commit()
    assert again["updated"] == 0
    assert again["would_update"] == 0
    db.refresh(main)
    assert main.fields["notes"].count("已合并别名：信封、信") == 1
