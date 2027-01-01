# -*- coding: utf-8 -*-
"""书级规则卡：按参考书过滤 + 归纳只替换同一本书的卡。

跑法（backend 目录）：`python -m pytest tests/test_rule_cards.py -q`
只用内存 SQLite；LLM 用假 provider，不调模型。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import NovelChunk, NovelStoryMap, Project, StyleRuleCard
from app.style.rule_cards import (
    BOOK_CARD_PROJECT_ID,
    build_cards_for_project,
    retrieve_cards,
)
from app.style.rule_induction import run_induction


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


class _FakeProvider:
    """按 system 提示分辨三种调用：打分 / 归纳 / 验证。"""

    def __init__(self):
        self.rules = 0

    def chat(self, system: str, user: str) -> str:  # noqa: ARG002
        if "普通读者" in system:
            return '{"score": 7, "reason": "还行"}'
        if "逐条判断" in system:
            return '{"verdicts": [{"index": 1, "a": true, "b": false, "reason": "A 有依据"}]}'
        self.rules += 1
        return json.dumps({
            "rules": [{
                "rule": f"高共鸣段用短句推进，平淡段不要连续解释人物心情（{self.rules}）",
                "dim": "节奏控制",
                "scope": {"scenes": ["吃饭"], "beat": "情绪峰"},
                "evidence": {"high": "她把碗放下。", "low": "她心里很难过。"},
            }]
        }, ensure_ascii=False)


def _seed_story(db, novel_id: int = 10, chapters: int = 8) -> None:
    for chapter in range(1, chapters + 1):
        db.add(NovelChunk(
            novel_id=novel_id,
            chapter_no=chapter,
            idx=0,
            text=f"第{chapter}章 " + "她把碗放下，屋里很安静。" * 40,
        ))
    payload = {
        "chapters": [
            {"chapter_no": chapter, "emotion": chapters - chapter}
            for chapter in range(1, chapters + 1)
        ],
        "beats": [
            {"chapter_no": chapter, "beat": "情绪峰" if chapter % 2 else "推进"}
            for chapter in range(1, chapters + 1)
        ],
    }
    db.add(NovelStoryMap(novel_id=novel_id, version=1, payload=payload))
    db.commit()


def test_build_cards_for_project_is_noop_after_archive_removal(db):
    """R90：项目级文风档案列已删除 → 没有 shortlist 规则可抽，函数恒返回 0。

    新引擎的卡由 `corpus_pipeline` 以 `project_id=0` 直接写库；本函数不再建卡，
    也**不删**既有卡（避免把新引擎产物误清掉）。
    """
    project = _project(db, [7])
    db.add(StyleRuleCard(
        project_id=project.id, card_id="legacy_keep", dim="情绪表达",
        text="情绪多由生理反应和身体动作承载，少直接命名", status="active",
    ))
    db.commit()

    written = build_cards_for_project(db, project)

    assert written == 0
    # 既有项目卡原样保留（no-op，不做破坏性清理）
    assert db.query(StyleRuleCard).filter(
        StyleRuleCard.project_id == project.id
    ).count() == 1


def _project(db, novel_ids: list[int]) -> Project:
    project = Project(title="规则卡测试", reference_novel_ids=novel_ids)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_retrieve_cards_filters_by_reference_book(db):
    p10 = _project(db, [10])
    p11 = _project(db, [11])
    p_none = _project(db, [])
    db.add_all([
        StyleRuleCard(
            project_id=BOOK_CARD_PROJECT_ID, card_id="ind_10_a",
            dim="节奏控制", text="短句推进，别连续解释。",
            source={"kind": "induced", "novel_id": 10}, status="active",
        ),
        StyleRuleCard(
            project_id=BOOK_CARD_PROJECT_ID, card_id="ind_11_b",
            dim="节奏控制", text="长句铺陈，留出呼吸。",
            source={"kind": "induced", "novel_id": 11}, status="active",
        ),
        StyleRuleCard(
            project_id=p10.id, card_id="legacy_10",
            dim="对白风格", text="对白要带归属。",
            source={"novel_id": 10}, status="active",
        ),
        StyleRuleCard(
            project_id=p10.id, card_id="manual_attr",
            dim="对白风格", text="每段至少一句带归属的台词。",
            source={}, status="active",
        ),
    ])
    db.commit()

    ids10 = {card.card_id for card in retrieve_cards(db, p10.id, "短句")}
    assert "ind_10_a" in ids10
    assert "legacy_10" in ids10
    assert "manual_attr" in ids10
    assert "ind_11_b" not in ids10

    ids11 = {card.card_id for card in retrieve_cards(db, p11.id, "长句")}
    assert "ind_11_b" in ids11
    assert "ind_10_a" not in ids11

    assert retrieve_cards(db, p_none.id, "短句") == []


def test_induction_replaces_only_same_book_cards(db):
    _seed_story(db, 10)
    project = _project(db, [10])
    old10 = StyleRuleCard(
        project_id=BOOK_CARD_PROJECT_ID, card_id="ind_old10",
        dim="对白风格", text="旧的书级卡",
        source={"kind": "induced", "novel_id": 10}, status="active",
    )
    keep11 = StyleRuleCard(
        project_id=BOOK_CARD_PROJECT_ID, card_id="ind_keep11",
        dim="对白风格", text="青梅的卡",
        source={"kind": "induced", "novel_id": 11}, status="active",
    )
    legacy10 = StyleRuleCard(
        project_id=project.id, card_id="ind_legacy10",
        dim="对白风格", text="旧的 project 卡",
        source={"kind": "induced", "novel_id": 10}, status="active",
    )
    db.add_all([old10, keep11, legacy10])
    db.commit()
    old10_id, keep11_id, legacy10_id = old10.id, keep11.id, legacy10.id

    result = run_induction(
        db, project, 10, _FakeProvider(), max_pairs=1,
    )
    assert result["scope"] == "book"
    assert result["written"] >= 1
    assert db.get(StyleRuleCard, old10_id) is None
    assert db.get(StyleRuleCard, legacy10_id) is None
    assert db.get(StyleRuleCard, keep11_id) is not None

    rows = [
        card for card in db.query(StyleRuleCard).all()
        if card.project_id == BOOK_CARD_PROJECT_ID
        and (card.source or {}).get("novel_id") == 10
    ]
    assert rows
    assert all(card.source.get("kind") == "induced" for card in rows)


def test_clean_rule_removes_reference_names_and_dangling_words():
    from app.style.rule_induction import _clean_rule

    text = _clean_rule(
        "人物描写抓一个标志性动作或物件反复出现，如外婆、程霜，让角色立住",
        {"外婆", "程霜"},
    )
    assert "外婆" not in text
    assert "程霜" not in text
    assert not text.endswith("如")
    assert "让角色立住" in text

    trailing = _clean_rule("关键情绪处独立成句，如", set())
    assert not trailing.endswith("如")

    # 引号例子删掉后会留下「，如；」「，像；」「避免等」。
    assert _clean_rule("情绪外化，如；避免直接写", set()) == "情绪外化；避免直接写"
    assert _clean_rule("对白短促，像；避免等标签", set()) == "对白短促；避免标签"

    # 仅标点的引号是写法本身，不能删成病句（Round 30 卡片实测）。
    assert _clean_rule(
        "场景切换用“……”或独立成行，硬切不解释", set()
    ) == "场景切换用“……”或独立成行，硬切不解释"
    assert _clean_rule(
        "情绪高潮后接反转，不要停在“……”式总结句上", set()
    ) == "情绪高潮后接反转，不要停在“……”式总结句上"
    # 含专名的引号例子换成占位，不能只剩「用式比喻」这种残句。
    cleaned = _clean_rule("用“外婆的擀面杖”式比喻", {"外婆"})
    assert "外婆" not in cleaned
    assert cleaned == "用“……”式比喻"


def test_retrieve_cards_enforces_min_dimension_quota(db):
    """纯 BM25 把对白卡挤出去时，top-k 仍至少保留 2 张对白风格卡。"""
    project = _project(db, [10])
    cards = []
    for i in range(6):
        cards.append(StyleRuleCard(
            project_id=BOOK_CARD_PROJECT_ID, card_id=f"ind_person_{i}",
            dim="人物描写手法",
            text=f"人物出场先给一个具体动作，再补身份细节（{i}）",
            source={"kind": "induced", "novel_id": 10}, status="active",
        ))
    for i in range(2):
        cards.append(StyleRuleCard(
            project_id=BOOK_CARD_PROJECT_ID, card_id=f"ind_dialogue_{i}",
            dim="对白风格",
            text=f"对白用短句打断，说话前先写一个动作（{i}）",
            source={"kind": "induced", "novel_id": 10}, status="active",
        ))
    db.add_all(cards)
    db.commit()

    got = retrieve_cards(db, project.id, "人物出场动作描写", k=5, max_per_dim=3)
    dims = [card.dim for card in got]
    assert len(got) <= 5
    assert dims.count("对白风格") >= 2, dims
    assert dims.count("人物描写手法") >= 1, dims
