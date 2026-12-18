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
from app.style.rule_feedback import (
    judge_rule_usage,
    penalize_drifting_cards,
    record_rule_usage,
)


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


def test_drift_penalty_only_touches_followed_matching_dimension_cards(db):
    rhythm = _card("rhythm")
    rhythm.dim = "节奏控制"
    dialogue = _card("dialogue")
    dialogue.dim = "对白风格"
    db.add_all([rhythm, dialogue])
    db.commit()
    record_rule_usage(db, [rhythm, dialogue], {"rhythm": True, "dialogue": True}, reason="post_generation")
    db.commit()
    before = {row.card_id: row.weight for row in db.query(StyleRuleUsage).all()}

    changed = penalize_drifting_cards(
        db,
        [rhythm, dialogue],
        {"rhythm": True, "dialogue": False},
        {"status": "drifting", "drift_dimensions": ["句子长度"]},
        reason="post_generation",
        current_calibration={"metrics": {
            "sentence_mean": {"label": "句子长度", "direction": "low"},
        }},
    )

    assert changed == 1
    assert db.get(StyleRuleUsage, 1).weight < before["rhythm"]
    dialogue_row = db.query(StyleRuleUsage).filter_by(card_id="dialogue").one()
    assert dialogue_row.weight == before["dialogue"]
    assert "drift:句子长度" in (db.query(StyleRuleUsage).filter_by(card_id="rhythm").one().last_reason or "")


def test_drift_penalty_ignores_single_segment_or_unknown_dimension(db):
    card = _card("c1")
    db.add(card)
    db.commit()
    record_rule_usage(db, [card], {"c1": True}, reason="post_generation")
    db.commit()
    row = db.query(StyleRuleUsage).filter_by(card_id="c1").one()
    before = row.weight

    assert penalize_drifting_cards(db, [card], {"c1": True}, {"status": "stable"}) == 0
    assert penalize_drifting_cards(
        db, [card], {"c1": True},
        {"status": "drifting", "drift_dimensions": ["未注册指标"]},
    ) == 0
    assert row.weight == before


def test_drift_penalty_stops_when_current_segment_returns_to_band(db):
    card = _card("c1")
    db.add(card)
    db.commit()
    record_rule_usage(db, [card], {"c1": True}, reason="post_generation")
    db.commit()
    row = db.query(StyleRuleUsage).filter_by(card_id="c1").one()
    before = row.weight

    changed = penalize_drifting_cards(
        db, [card], {"c1": True},
        {"status": "drifting", "drift_dimensions": ["句子长度"]},
        current_calibration={"metrics": {
            "sentence_mean": {"label": "句子长度", "direction": "within"},
        }},
    )

    assert changed == 0
    assert row.weight == before


def test_drift_penalty_skips_when_current_calibration_is_unknown(db):
    card = _card("c1")
    db.add(card)
    db.commit()
    record_rule_usage(db, [card], {"c1": True}, reason="post_generation")
    db.commit()
    row = db.query(StyleRuleUsage).filter_by(card_id="c1").one()
    before = row.weight

    assert penalize_drifting_cards(
        db, [card], {"c1": True},
        {"status": "drifting", "drift_dimensions": ["句子长度"]},
        current_calibration={"status": "baseline_unknown"},
    ) == 0
    assert row.weight == before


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
