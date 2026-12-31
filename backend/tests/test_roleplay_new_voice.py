"""Phase 2：角色对话接入新引擎声纹卡。"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Project, RawNovel, StyleVoiceCard
from app.roleplay.chat import _new_voice_block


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


def _seed(db):
    novel = RawNovel(title="参考书", status="ready", content_hash="hash-voice")
    db.add(novel)
    db.flush()
    db.add(StyleVoiceCard(
        novel_id=novel.id, card_id="vc_new", name="刘十三", status="active",
        habits="说话直白，爱反问，句子偏短",
        lines=[{"text": "我太忙了！"}, {"text": "你管我？"},
               {"text": "别问了。"}],
        scope={"aliases": ["小刘"]},
    ))
    project = Project(
        title="项目", reference_novel_ids=[novel.id],
        character_map={"程野": "刘十三"},
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_new_voice_block_by_reference_name(db):
    project = _seed(db)
    block = _new_voice_block(db, project, "刘十三")
    assert "参考书角色声纹" in block
    assert "说话直白" in block
    assert "我太忙了！" in block


def test_new_voice_block_resolves_character_map(db):
    project = _seed(db)
    block = _new_voice_block(db, project, "程野")
    assert "参考书角色声纹" in block
    assert "说话直白" in block


def test_new_voice_block_empty_for_unknown(db):
    project = _seed(db)
    assert _new_voice_block(db, project, "查无此人") == ""
    assert _new_voice_block(db, project, "") == ""


def test_new_voice_block_uses_alias(db):
    project = _seed(db)
    block = _new_voice_block(db, project, "小刘")
    assert "参考书角色声纹" in block
