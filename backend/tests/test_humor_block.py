"""重写块的幽默手法：旧档优先，新引擎读 `dim=幽默手法` 书卡（Round47）。"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.generation import engine as engine_mod
from app.models import Project, RawNovel, StyleRuleCard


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


def _project(db, *, novel_id: int | None = 1, style_narrative=None) -> Project:
    project = Project(
        title="项目",
        reference_novel_ids=[novel_id] if novel_id else [],
        style_narrative=style_narrative,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _book(db, novel_id: int = 1, title: str = "参考书") -> RawNovel:
    novel = RawNovel(id=novel_id, title=title, status="ready", content_hash=f"h{novel_id}")
    db.add(novel)
    db.commit()
    return novel


def test_humor_block_reads_book_card_for_new_engine(db):
    _book(db)
    db.add(StyleRuleCard(
        project_id=0, card_id="dim_humor_1", dim="幽默手法",
        text="内心吐槽用夸张动物比喻，落点在叙述而不是对白",
        source={"kind": "induced_dimension", "novel_id": 1}, status="active",
    ))
    # 其它维度的卡不应混入
    db.add(StyleRuleCard(
        project_id=0, card_id="dim_other_1", dim="对白风格",
        text="短句打断", source={"kind": "induced", "novel_id": 1}, status="active",
    ))
    db.commit()
    project = _project(db)
    block = engine_mod._humor_rewrite_block(db, project)
    assert "参考语料的笑点手法" in block
    assert "夸张动物比喻" in block
    assert "短句打断" not in block


def test_humor_block_ignores_cards_from_other_books(db):
    _book(db, novel_id=1)
    _book(db, novel_id=2, title="别的书")
    db.add(StyleRuleCard(
        project_id=0, card_id="dim_humor_2", dim="幽默手法",
        text="错位反应的写法", source={"kind": "induced_dimension", "novel_id": 2},
        status="active",
    ))
    db.commit()
    project = _project(db)  # 只引用 novel 1
    assert engine_mod._humor_rewrite_block(db, project) == ""


def test_humor_block_prefers_legacy_rules(db):
    _book(db)
    db.add(StyleRuleCard(
        project_id=0, card_id="dim_humor_3", dim="幽默手法",
        text="书卡手法", source={"novel_id": 1}, status="active",
    ))
    db.commit()
    project = _project(db, style_narrative={
        "rules": {"幽默手法": [{"rule": "旧档手法：一本正经胡说（证据：xxxx）"}]},
    })
    block = engine_mod._humor_rewrite_block(db, project)
    assert "旧档手法" in block
    assert "书卡手法" not in block


def test_humor_block_empty_without_any_source(db):
    project = _project(db, novel_id=None)
    assert engine_mod._humor_rewrite_block(db, project) == ""
