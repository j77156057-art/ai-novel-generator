"""书级章纲结构参考：确定性 Stats + 结构化编排卡 + 规划层接线。"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.generation import plot_structure as ps
from app.models import (
    NovelChunk,
    NovelStoryMap,
    Project,
    RawNovel,
    StylePlotStructure,
    StyleVoiceCard,
)
from app.style.structure_library import (
    build_plot_structure_for_novel,
    structure_rules_for_project,
    structure_stats,
)

STORY_MAP = {
    "chapters": [],
    "scenes": [
        {"chapter_no": 1, "chars": 1200},
        {"chapter_no": 1, "chars": 900},
        {"chapter_no": 2, "chars": 1000},
        {"chapter_no": 3, "chars": 1500},
        {"chapter_no": 3, "chars": 800},
    ],
    "beats": [
        {"chapter_no": 1, "beat": "铺垫", "chars": 2600, "emotion": 1, "dialogue": 0.2},
        {"chapter_no": 2, "beat": "情绪峰", "chars": 3400, "emotion": 5, "dialogue": 0.1},
        {"chapter_no": 3, "beat": "对白密集", "chars": 3000, "emotion": 2, "dialogue": 0.5},
        {"chapter_no": 4, "beat": "情绪峰", "chars": 3600, "emotion": 6, "dialogue": 0.2},
        {"chapter_no": 5, "beat": "推进", "chars": 2400, "emotion": 2, "dialogue": 0.3},
    ],
}


class FakeProvider:
    def __init__(self, *, fail: bool = False, payload: dict | None = None) -> None:
        self.calls = 0
        self.fail = fail
        self.payload = payload if payload is not None else {"编排卡": [
            {
                "场景类型": "冲突",
                "节拍": ["铺垫", "升温", "爆发"],
                "钩子": {"位置": "章末", "类型": "悬念"},
                "伏笔": {"埋伏": "用阿明的信埋线", "回收跨度": 3},
            },
            {"场景类型": "", "节拍": ["只有一步"]},
        ]}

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
    novel = RawNovel(title="参考书甲", status="ready", content_hash="hash-ps")
    db.add(novel)
    db.flush()
    text = "他把碗往桌上一搁，说了句得嘞。阿明揉了揉眼睛，窗外风很冷。"
    for i in range(3):
        db.add(NovelChunk(novel_id=novel.id, chapter_no=i + 1, idx=0, text=text))
    db.add(StyleVoiceCard(
        novel_id=novel.id, card_id="vc_ps", name="阿明", status="active",
        lines=[{"text": "得嘞。"}], habits="",
    ))
    db.add(NovelStoryMap(novel_id=novel.id, version=1, payload=STORY_MAP))
    db.commit()
    db.refresh(novel)
    return novel


def _project(db, novel: RawNovel, *, style_narrative=None) -> Project:
    project = Project(
        title="项目", reference_novel_ids=[novel.id],
        style_narrative=style_narrative,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_structure_stats_summarise_beats_and_scenes():
    lines = structure_stats(STORY_MAP)
    assert lines
    assert any("情绪峰" in line for line in lines)
    assert any("节拍构成" in line for line in lines)
    assert any("每章场景片段" in line for line in lines)


def test_build_stores_stats_and_sanitised_cards(db):
    novel = _seed(db)
    out = build_plot_structure_for_novel(db, novel.id, provider=FakeProvider())
    assert out["built"] is True
    assert out["stats"] >= 3
    assert out["cards"] == 1  # 非法卡（场景类型为空 / 节拍不足两步）被丢弃
    row = db.query(StylePlotStructure).filter_by(novel_id=novel.id).one()
    payload = dict(row.payload)
    text = json.dumps(payload, ensure_ascii=False)
    assert "阿明" not in text and "某角色" in text
    card = payload["cards"][0]
    assert card["场景类型"] == "冲突"
    assert card["钩子"]["位置"] == "章末"


def test_build_is_idempotent(db):
    novel = _seed(db)
    provider = FakeProvider()
    build_plot_structure_for_novel(db, novel.id, provider=provider)
    again = build_plot_structure_for_novel(db, novel.id, provider=provider)
    assert again["built"] is False
    assert provider.calls == 1


def test_build_keeps_stats_when_model_fails(db):
    novel = _seed(db)
    out = build_plot_structure_for_novel(db, novel.id, provider=FakeProvider(fail=True))
    assert out["built"] is True
    assert out["stats"] >= 3
    assert out["cards"] == 0


def test_structure_rules_and_plot_structure_new_engine_path(db):
    novel = _seed(db)
    build_plot_structure_for_novel(db, novel.id, provider=FakeProvider())
    project = _project(db, novel)
    rules = structure_rules_for_project(db, project)
    assert "结构统计" in rules and "编排卡" in rules
    picked, note = ps.for_project(db, project, "这一章是冲突高潮")
    assert picked
    assert "新引擎结构参考" in note


def test_plot_structure_falls_back_when_no_products(db):
    novel = _seed(db)
    project = _project(db, novel)
    picked, note = ps.for_project(db, project, "冲突")
    assert picked == {}
    assert "新引擎结构产物也为空" in note


def test_plot_structure_legacy_path_unchanged(db):
    novel = _seed(db)
    narrative = {"rules": {"剧情编排模式": [
        {"rule": "开头用议论为巧合埋伏笔", "novel_id": novel.id},
    ]}}
    project = _project(db, novel, style_narrative=narrative)
    # 没有专名表 → 旧路径 fail closed（与迁移前一致）。
    picked, note = ps.for_project(db, project, "巧合")
    assert picked == {}
    assert "没有可用的专名表" in note or "专名" in note
