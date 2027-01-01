"""Phase 1：`prefer_corpus_engine` 灰度开关 —— 新引擎就绪时压过旧项目级档案。

R90：旧项目级文风档案列已删除，夹具不再挂 `style_narrative`；本文件保留的断言
覆盖「新引擎就绪判定 / 人物档案 / 结构参考 / 禁忌 / 生成预检」的新引擎路径。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import (
    Project,
    RawNovel,
    StyleCharacterProfile,
    StylePlotStructure,
    StyleRuleCard,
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


@pytest.fixture()
def ready_project(db):
    """参考书新 pipeline 已 done 且有 active 新卡（R90：项目上已无旧档案列）。"""
    novel = RawNovel(
        title="参考书", status="ready", content_hash="hash-prefer",
        pipeline_json={"status": "done", "fingerprint": "fp", "story_map": {}},
    )
    db.add(novel)
    db.flush()
    db.add(StyleRuleCard(
        project_id=0, card_id="prefer_card", dim="对白风格",
        text="对白短句打断，说话前先给动作。",
        source={"kind": "induced", "novel_id": novel.id}, status="active",
    ))
    project = Project(
        title="新引擎项目", reference_novel_ids=[novel.id],
        plot_bible={"characters": [{"name": "阿明"}]},
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project, novel


def _set_prefer(monkeypatch, value: bool) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "prefer_corpus_engine", value, raising=False)


def test_preferred_requires_flag_and_corpus_ready(db, ready_project, monkeypatch):
    from app.style.corpus_pipeline import (
        corpus_engine_preferred, corpus_engine_ready,
    )

    project, _novel = ready_project
    assert corpus_engine_ready(db, project) is True
    _set_prefer(monkeypatch, False)
    assert corpus_engine_preferred(db, project) is False
    _set_prefer(monkeypatch, True)
    assert corpus_engine_preferred(db, project) is True
    # 没有参考语料 → 不生效
    empty = Project(title="空", reference_novel_ids=[])
    db.add(empty)
    db.commit()
    assert corpus_engine_preferred(db, empty) is False


def test_ready_rejects_low_rule_precision(db, ready_project, monkeypatch):
    """Phase 2：precision < 0.3 的书即使 pipeline done 也不算就绪（novel 12）。"""
    from app.style.corpus_pipeline import corpus_engine_preferred, corpus_engine_ready

    project, novel = ready_project
    novel.pipeline_json = {"status": "done", "fingerprint": "fp",
                           "rules": {"precision": 0.044, "passed": 2,
                                     "written": 45}}
    db.commit()
    assert corpus_engine_ready(db, project) is False
    _set_prefer(monkeypatch, True)
    assert corpus_engine_preferred(db, project) is False

    novel.pipeline_json = {"status": "done", "fingerprint": "fp",
                           "rules": {"precision": 0.64, "passed": 16,
                                     "written": 25}}
    db.commit()
    assert corpus_engine_ready(db, project) is True


def test_style_narrative_is_always_none_after_archive_removal(db, ready_project, monkeypatch):
    """R90：旧档案层删除后，`_style_narrative` 恒 None（与灰度开关无关）。"""
    from app.generation import engine

    project, _novel = ready_project
    _set_prefer(monkeypatch, True)
    assert engine._style_narrative(db, project) is None
    _set_prefer(monkeypatch, False)
    assert engine._style_narrative(db, project) is None


def test_character_profile_block_uses_new_engine(db, ready_project, monkeypatch):
    """R90：旧档闸门删除后，人物写作档案块对所有项目统一渲染（开关不再决定空串）。"""
    from app.generation import engine

    project, novel = ready_project
    db.add(StyleCharacterProfile(
        novel_id=novel.id, card_id="cp_prefer", name="阿明",
        profile={"name": "阿明", "身份": "店里的伙计",
                 "行为倾向": ["被东家催时→先应一声再去干"]},
        status="active",
    ))
    db.commit()
    block = engine._character_profile_block(db, project, None)
    assert "阿明" in block and "被东家催时" in block


def test_plot_structure_prefers_new_engine_when_preferred(db, ready_project, monkeypatch):
    from app.generation.plot_structure import for_project

    project, novel = ready_project
    db.add(StylePlotStructure(
        novel_id=novel.id, status="active",
        payload={"stats": ["节拍构成：推进 40%"],
                 "cards": [{"场景类型": "冲突",
                            "节拍": ["铺垫", "升温", "爆发", "余波"]}]},
    ))
    db.commit()
    _set_prefer(monkeypatch, True)
    rules, note = for_project(db, project, "冲突 铺垫 爆发")
    assert rules and "新引擎结构参考" in note
    assert any("铺垫" in text for values in rules.values() for text in values)


def test_style_forbidden_uses_caller_narrative_then_book_table(db, ready_project, monkeypatch):
    """R90：旧档 `forbidden` 只能由调用方显式传入（项目列已删除），否则读书级表。"""
    from app.generation.engine import _style_forbidden

    project, _novel = ready_project
    # 传进来的档案（旧库里可能由调用方解析得到）优先
    assert _style_forbidden(
        db, project, {"forbidden": {"禁用转折词": ["然而"]}}
    ).get("禁用转折词") == ["然而"]
    # 没传 → 读新引擎书级禁忌表（本夹具没建该行 → 空）
    assert _style_forbidden(db, project, None) == {}


def test_preflight_passes_when_corpus_engine_is_ready(db, ready_project, monkeypatch):
    from app.generation.engine import _require_distill_ready

    project, _novel = ready_project
    _set_prefer(monkeypatch, True)
    _require_distill_ready(db, project)  # 不抛 ValueError
