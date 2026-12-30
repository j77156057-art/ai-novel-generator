"""书级反向禁忌（`StyleForbidden`）：抽取 / 脱敏 / 项目合并 / 旧档优先。"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import NovelChunk, Project, RawNovel, StyleForbidden, StyleVoiceCard
from app.style.forbidden_library import (
    build_forbidden_for_novel,
    forbidden_for_project,
)


class FakeProvider:
    def __init__(self, payload: dict | None = None, *, fail: bool = False) -> None:
        self.payload = payload if payload is not None else {
            "禁用转折词": ["就在这时", "突然之间", "阿明说"],
            "禁用情绪直陈": ["心中充满了", "眼中闪过一丝"],
            "禁用段尾拔高": ["他知道，"],
            "禁用解释性对白": ["你知道吗？"],
        }
        self.fail = fail
        self.calls = 0

    def chat(self, system: str, user: str) -> str:
        self.calls += 1
        if self.fail:
            raise RuntimeError("model boom")
        return "```json\n" + json.dumps(self.payload, ensure_ascii=False) + "\n```"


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
    novel = RawNovel(title="参考书甲", status="ready", content_hash="hash-fb")
    db.add(novel)
    db.flush()
    for i in range(3):
        db.add(NovelChunk(
            novel_id=novel.id, chapter_no=i + 1, idx=0,
            text=f"第{i + 1}章：阿明说他也不知道。风从巷口穿过来，门板晃了一下。",
        ))
    db.add(StyleVoiceCard(
        novel_id=novel.id, card_id="vc_fb", name="阿明", status="active",
        lines=[{"text": "得嘞。"}], habits="",
    ))
    db.commit()
    db.refresh(novel)
    return novel


def test_build_stores_dims_and_drops_character_names(db):
    novel = _seed(db)
    provider = FakeProvider()
    out = build_forbidden_for_novel(db, novel.id, provider=provider)
    assert out["built"] is True
    assert out["calls"] == 1
    row = db.query(StyleForbidden).filter_by(novel_id=novel.id).one()
    dims = dict(row.payload)["dims"]
    assert dims["禁用转折词"] == ["就在这时", "突然之间"]  # 含角色名的被丢弃
    assert dims["禁用情绪直陈"] == ["心中充满了", "眼中闪过一丝"]
    assert "阿明" not in json.dumps(row.payload, ensure_ascii=False)


def test_build_is_idempotent(db):
    novel = _seed(db)
    provider = FakeProvider()
    build_forbidden_for_novel(db, novel.id, provider=provider)
    again = build_forbidden_for_novel(db, novel.id, provider=provider)
    assert again["built"] is False
    assert provider.calls == 1


def test_build_without_rules_returns_reason(db):
    novel = _seed(db)
    out = build_forbidden_for_novel(
        db, novel.id, provider=FakeProvider({"禁用转折词": []}))
    assert out["built"] is False
    assert out["reason"] == "no_rules"


def test_build_model_failure_is_recorded(db):
    novel = _seed(db)
    out = build_forbidden_for_novel(db, novel.id, provider=FakeProvider(fail=True))
    assert out["built"] is False
    assert "model boom" in out["error"]


def test_forbidden_for_project_merges_dimensions(db):
    first = _seed(db)
    second = RawNovel(title="参考书乙", status="ready", content_hash="hash-fb2")
    db.add(second)
    db.flush()
    for i in range(3):
        db.add(NovelChunk(novel_id=second.id, chapter_no=i + 1, idx=0,
                          text="巷口的门板又响了一下，他说了几句。"))
    db.add(StyleVoiceCard(novel_id=second.id, card_id="vc_fb2", name="陆某",
                          status="active", lines=[], habits=""))
    db.commit()
    build_forbidden_for_novel(db, first.id, provider=FakeProvider())
    build_forbidden_for_novel(db, second.id, provider=FakeProvider({
        "禁用转折词": ["就在这时", "与此同时"],
        "禁用情绪直陈": ["眼中闪过一丝"],
    }))
    project = Project(title="项目", reference_novel_ids=[first.id, second.id])
    db.add(project)
    db.commit()
    merged = forbidden_for_project(db, project)
    assert merged["禁用转折词"] == ["就在这时", "突然之间", "与此同时"]
    assert merged["禁用情绪直陈"] == ["心中充满了", "眼中闪过一丝"]


def test_engine_style_forbidden_prefers_legacy_then_book(db):
    from app.generation import engine as engine_mod

    novel = _seed(db)
    build_forbidden_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(title="项目", reference_novel_ids=[novel.id])
    db.add(project)
    db.commit()
    data = engine_mod._style_forbidden(db, project)
    assert data["禁用转折词"] == ["就在这时", "突然之间"]
    project.style_narrative = {"forbidden": {"禁用转折词": ["旧档词"]}}
    db.commit()
    assert engine_mod._style_forbidden(db, project) == {"禁用转折词": ["旧档词"]}
    # 调用方解析出的叙事档案（可能来自旧 style_distills 库命中）优先于项目字段。
    assert engine_mod._style_forbidden(
        db, project, {"forbidden": {"禁用转折词": ["库命中词"]}}
    ) == {"禁用转折词": ["库命中词"]}
