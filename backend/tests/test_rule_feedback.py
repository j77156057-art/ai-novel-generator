# -*- coding: utf-8 -*-
"""规则卡生成后反馈：判定解析、权重回写、检索排序。"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Project, StyleRuleCard, StyleRuleUsage
from app.style.rule_cards import retrieve_cards
from app.style.rule_feedback import judge_rule_usage, record_rule_usage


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
    def __init__(self, payload: dict):
        self.payload = payload

    def chat(self, system: str, user: str) -> str:  # noqa: ARG002
        return json.dumps(self.payload, ensure_ascii=False)


def _card(card_id: str, *, project_id: int = 0, novel_id: int = 10) -> StyleRuleCard:
    return StyleRuleCard(
        project_id=project_id,
        card_id=card_id,
        dim="节奏控制",
        text="短句推进，别解释。",
        scope={"scenes": []},
        source={"kind": "induced", "novel_id": novel_id},
        status="active",
    )


def test_judge_rule_usage_maps_indices(db):
    cards = [_card("c1"), _card("c2")]
    provider = _FakeProvider({"verdicts": [
        {"index": 1, "followed": True, "reason": "有短句"},
        {"index": 2, "followed": False, "reason": "没做到"},
    ]})
    got = judge_rule_usage(provider, "正文", cards)
    assert got == {"c1": True, "c2": False}


def test_record_rule_usage_bumps_weight(db):
    cards = [_card("c1"), _card("c2")]
    db.add_all(cards)
    db.commit()
    stats = record_rule_usage(db, cards, {"c1": True, "c2": False}, reason="t")
    db.commit()
    assert stats == {"hits": 1, "misses": 1}
    rows = {row.card_id: row for row in db.query(StyleRuleUsage).all()}
    assert rows["c1"].hits == 1 and rows["c1"].weight > 1.0
    assert rows["c2"].misses == 1 and rows["c2"].weight < 1.0


def test_retrieve_cards_applies_usage_weight(db):
    project = Project(title="反馈排序")
    db.add(project)
    db.commit()
    db.refresh(project)
    low = _card("low", project_id=project.id)
    high = _card("high", project_id=project.id)
    db.add_all([low, high])
    db.add(StyleRuleUsage(card_id="low", weight=0.6))
    db.commit()
    cards = retrieve_cards(db, project.id, "短句推进", k=8)
    assert [card.card_id for card in cards][:2] == ["high", "low"]
