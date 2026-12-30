"""P1 规则卡证据门禁：有逐字证据才保留 active，否则降级 weak。"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import NovelChunk, RawNovel, StyleRuleCard
from app.style.card_quality import enforce_card_evidence

TEXT = "第1章：刘十三把碗往桌上一搁，说了句得嘞。东家看了他一眼，他没吭声。"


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


def _seed(db) -> RawNovel:
    novel = RawNovel(title="参考书", status="ready", content_hash="hash-cq")
    db.add(novel)
    db.flush()
    db.add(NovelChunk(novel_id=novel.id, chapter_no=1, idx=0, text=TEXT))
    db.commit()
    db.refresh(novel)
    return novel


def _card(db, novel, *, cid, status="active", source=None, text="规则"):
    db.add(StyleRuleCard(
        project_id=0, card_id=cid, dim="对白风格", text=text,
        scope={}, source=source or {}, status=status,
    ))
    db.commit()


def test_gate_keeps_card_with_located_evidence(db):
    novel = _seed(db)
    _card(db, novel, cid="ind_ok", source={
        "kind": "induced", "novel_id": novel.id,
        "evidence": {"high": "说了句得嘞。", "low": "东家看了他一眼"},
    })
    summary = enforce_card_evidence(db, novel.id)
    assert summary["checked"] == 1
    assert summary["located"] == 1
    assert summary["active"] == 1
    card = db.query(StyleRuleCard).filter_by(card_id="ind_ok").one()
    assert card.status == "active"
    assert card.source["evidence_gate"]["status"] == "located"


def test_gate_demotes_card_without_quote(db):
    novel = _seed(db)
    _card(db, novel, cid="ind_nodata", source={"kind": "induced", "novel_id": novel.id})
    summary = enforce_card_evidence(db, novel.id)
    assert summary["demoted_no_quote"] == 1
    card = db.query(StyleRuleCard).filter_by(card_id="ind_nodata").one()
    assert card.status == "weak"
    assert card.source["evidence_gate"]["status"] == "no_quote"


def test_gate_demotes_card_when_quote_not_located(db):
    novel = _seed(db)
    _card(db, novel, cid="ind_bad", source={
        "kind": "induced", "novel_id": novel.id,
        "evidence": {"high": "这句话不在原文里"},
    })
    summary = enforce_card_evidence(db, novel.id)
    assert summary["demoted_not_located"] == 1
    card = db.query(StyleRuleCard).filter_by(card_id="ind_bad").one()
    assert card.status == "weak"
    assert card.source["evidence_gate"]["status"] == "not_located"


def test_gate_tolerates_joined_and_ellipsis_quotes(db):
    novel = _seed(db)
    _card(db, novel, cid="ind_join", source={
        "kind": "induced", "novel_id": novel.id,
        "evidence": {"high": "把碗往桌上一搁 / 说了句得嘞", "low": "东家……没吭声"},
    })
    summary = enforce_card_evidence(db, novel.id)
    assert summary["located"] == 1
    card = db.query(StyleRuleCard).filter_by(card_id="ind_join").one()
    assert card.status == "active"


def test_gate_skips_manual_and_other_novel_cards(db):
    novel = _seed(db)
    other = RawNovel(title="别的书", status="ready", content_hash="hash-cq2")
    db.add(other)
    db.commit()
    _card(db, novel, cid="manual_keep", source={"novel_id": novel.id})
    _card(db, novel, cid="ind_other", source={"novel_id": other.id})
    summary = enforce_card_evidence(db, novel.id)
    assert summary["checked"] == 0  # manual 跳过；另一本书的卡不属于本书
    assert summary["skipped_manual"] == 1
    manual = db.query(StyleRuleCard).filter_by(card_id="manual_keep").one()
    assert manual.status == "active"
    other_card = db.query(StyleRuleCard).filter_by(card_id="ind_other").one()
    assert other_card.status == "active"  # 不属于本书，不处理
