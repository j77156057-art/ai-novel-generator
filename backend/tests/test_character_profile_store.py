"""新引擎人物写作档案（L2）：书级存储 + 按项目人物同名注入。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import (
    NovelChunk,
    Project,
    RawNovel,
    StyleCharacterProfile,
    StyleVoiceCard,
)
from app.style.character_profile_store import (
    build_character_profiles_for_novel,
    render_character_profiles_block,
)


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


def _seed(db, *, name="阿明", chunks=2) -> RawNovel:
    novel = RawNovel(title="参考书", status="ready", content_hash="hash-cp")
    db.add(novel)
    db.flush()
    for i in range(chunks):
        db.add(NovelChunk(
            novel_id=novel.id, chapter_no=i + 1, idx=0,
            text=f"第{i + 1}章：{name}把碗往桌上一搁，说了句得嘞。",
        ))
    db.add(StyleVoiceCard(
        novel_id=novel.id, card_id="vc_cp", name=name, status="active",
        lines=[{"text": "得嘞。"}], habits="",
    ))
    db.commit()
    db.refresh(novel)
    return novel


def _profile(name="阿明") -> dict:
    return {
        "name": name,
        "evidence_status": "located_extracts_not_semantic_proof",
        "身份": "店里的伙计",
        "说话方式": "短句，爱用「得嘞」",
        "行为倾向": ["先动手再解释"],
        "性格底线": ["不坑熟人"],
        "关系网": {},
        "关键经历": ["被东家救过"],
        "evidence_quotes": [],
        "evidence_summary": {},
    }


def test_build_profiles_stores_and_is_idempotent(db, monkeypatch):
    novel = _seed(db)
    calls: list = []

    def fake_extract(provider, chapters, names, *, novel_id, novel_title="",
                     max_characters=6, audit=None):
        calls.append({"novel_id": novel_id, "names": names})
        return [_profile(names[0])]

    monkeypatch.setattr(
        "app.style.narrative._extract_character_profiles", fake_extract,
    )
    first = build_character_profiles_for_novel(db, novel.id, provider=object())
    assert first["profiles"] == 1
    assert calls and calls[0]["names"] == ["阿明"]
    row = db.query(StyleCharacterProfile).one()
    assert row.name == "阿明"
    assert row.profile["行为倾向"] == ["先动手再解释"]

    again = build_character_profiles_for_novel(db, novel.id, provider=object())
    assert again["profiles"] == 1 and again["built"] is False
    assert len(calls) == 1


def test_build_profiles_without_voice_cards_returns_reason(db):
    novel = RawNovel(title="无声纹", status="ready")
    db.add(novel)
    db.commit()
    out = build_character_profiles_for_novel(db, novel.id, provider=object())
    assert out["profiles"] == 0
    assert out["reason"] == "no_voice_cards"


def test_render_injects_only_same_name_project_characters(db):
    novel = _seed(db)
    db.add(StyleCharacterProfile(
        novel_id=novel.id, card_id="cp_1", name="阿明",
        profile=_profile(), status="active",
    ))
    db.commit()
    project = Project(
        title="同名人项目", reference_novel_ids=[novel.id],
        plot_bible={"characters": [{"name": "阿明", "role": "伙计"}]},
    )
    db.add(project)
    db.commit()
    block = render_character_profiles_block(db, project)
    assert "参考书人物写作档案" in block
    assert "阿明" in block
    assert "先动手再解释" in block


def test_render_empty_when_no_name_match(db):
    novel = _seed(db)
    db.add(StyleCharacterProfile(
        novel_id=novel.id, card_id="cp_1", name="阿明",
        profile=_profile(), status="active",
    ))
    db.commit()
    project = Project(
        title="不同名项目", reference_novel_ids=[novel.id],
        plot_bible={"characters": [{"name": "张三"}]},
    )
    db.add(project)
    db.commit()
    assert render_character_profiles_block(db, project) == ""
