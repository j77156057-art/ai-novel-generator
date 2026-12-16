"""创作约定并发修改保护。"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Project
from app.routers import story_cards
from app.routers.story_cards import StoryCardCreate, StoryCardPatch


@pytest.fixture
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
        engine.dispose()


def _create(db):
    project = Project(title="创作约定版本测试", target_length=5000, mode="quick")
    db.add(project)
    db.commit()
    db.refresh(project)
    card = story_cards.create_story_card(
        project.id,
        StoryCardCreate(
            kind="custom", title="创作约定",
            fields={"约定内容": "铜镜来历先不揭晓。"},
        ),
        db,
    )
    return project.id, card


def test_story_card_version_roundtrips_and_changes_after_update(db):
    project_id, created = _create(db)
    listed = story_cards.list_story_cards(project_id, db)["cards"][0]
    assert listed["version"] == created["version"]

    updated = story_cards.update_story_card(
        project_id, created["id"],
        StoryCardPatch(
            expected_version=created["version"],
            fields={"约定内容": "铜镜来历暂缓到第三章再揭晓。"},
        ),
        db,
    )
    assert updated["version"] != created["version"]
    assert updated["fields"]["约定内容"] == "铜镜来历暂缓到第三章再揭晓。"


def test_stale_story_card_edit_is_rejected_without_losing_latest_content(db):
    project_id, created = _create(db)
    newer = story_cards.update_story_card(
        project_id, created["id"],
        StoryCardPatch(
            expected_version=created["version"],
            fields={"约定内容": "主角不能提前得知铜镜来历。"},
        ),
        db,
    )

    with pytest.raises(HTTPException) as caught:
        story_cards.update_story_card(
            project_id, created["id"],
            StoryCardPatch(
                expected_version=created["version"],
                fields={"约定内容": "旧草稿覆盖新约定。"},
            ),
            db,
        )
    assert caught.value.status_code == 409
    assert caught.value.detail["error"] == "stale"
    assert caught.value.detail["current_version"] == newer["version"]
    latest = story_cards.list_story_cards(project_id, db)["cards"][0]
    assert latest["fields"]["约定内容"] == "主角不能提前得知铜镜来历。"


def test_story_card_patch_without_version_remains_backward_compatible(db):
    project_id, created = _create(db)
    updated = story_cards.update_story_card(
        project_id, created["id"], StoryCardPatch(title="兼容旧客户端"), db,
    )
    assert updated["title"] == "兼容旧客户端"


def test_atomic_compare_and_swap_race_returns_conflict(db, monkeypatch):
    project_id, created = _create(db)
    original_query = db.query

    class RaceQuery:
        def filter(self, *_args):
            return self

        def update(self, *_args, **_kwargs):
            return 0

    monkeypatch.setattr(db, "query", lambda *_args, **_kwargs: RaceQuery())
    with pytest.raises(HTTPException) as caught:
        story_cards.update_story_card(
            project_id, created["id"],
            StoryCardPatch(expected_version=created["version"], title="竞态草稿"),
            db,
        )
    assert caught.value.status_code == 409
    assert caught.value.detail["error"] == "stale"
    monkeypatch.setattr(db, "query", original_query)
    assert story_cards.list_story_cards(project_id, db)["cards"][0]["title"] == "创作约定"


def test_same_timestamp_race_cannot_overwrite_new_content(db, monkeypatch):
    project_id, created = _create(db)
    original_query = db.query
    card_id = created["id"]
    original_updated_at = db.get(story_cards.StoryCard, card_id).updated_at

    class SameTimestampRaceQuery:
        def __init__(self, model):
            self.model = model
            self.criteria = []

        def filter(self, *criteria):
            self.criteria.extend(criteria)
            return self

        def update(self, values, **kwargs):
            latest = original_query(self.model).filter(
                self.model.id == card_id,
                self.model.project_id == project_id,
            ).one()
            latest.fields = {"约定内容": "并发写入的新约定。"}
            latest.updated_at = original_updated_at
            db.commit()
            return original_query(self.model).filter(*self.criteria).update(
                values, **kwargs,
            )

    monkeypatch.setattr(db, "query", lambda model: SameTimestampRaceQuery(model))
    with pytest.raises(HTTPException) as caught:
        story_cards.update_story_card(
            project_id, card_id,
            StoryCardPatch(
                expected_version=created["version"],
                fields={"约定内容": "旧草稿不应覆盖。"},
            ),
            db,
        )
    assert caught.value.status_code == 409
    monkeypatch.setattr(db, "query", original_query)
    latest = story_cards.list_story_cards(project_id, db)["cards"][0]
    assert latest["fields"]["约定内容"] == "并发写入的新约定。"
