"""副本编辑端点：GET / POST /projects/{id}/dungeons。

## 被钉住的行为

  E1  GET 返回归一后的副本表（脏数据跳过、seq 排序）。
  E2  POST 保存后落进 `plot_bible["dungeons"]`，GET 能读回。
  E3  POST 空数组 = 清空（`dungeons` 与 `副本` 两个键都删）。
  E4  保存走与生成侧同一套归一（`dungeons.normalize`），不另立口径。
  E5  项目不存在 → 404。
  E6  保存不改 plot_bible 的其他键。
"""

from __future__ import annotations

import os
import sys

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.db import Base  # noqa: E402
from app.models import Project  # noqa: E402
from app.routers.projects import (  # noqa: E402
    DungeonsRequest,
    get_dungeons,
    save_dungeons,
)

BIBLE = {
    "synopsis": "记者进入回魂旅馆。",
    "characters": [{"name": "陈砚", "role": "记者"}],
    "dungeons": [
        {"seq": 2, "title": "二楼·缺席的新郎", "chapter_from": 8, "chapter_to": 14},
        {"seq": 1, "title": "一楼·红伞案", "chapter_from": 1, "chapter_to": 6},
    ],
}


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


def _seed(db, bible: dict | None = None) -> Project:
    project = Project(title="副本测试", outline=["第1章：a"], plot_bible=bible)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


# ---------------------------------------------------------------------------
# E1：读取
# ---------------------------------------------------------------------------


def test_get_returns_normalized(db):
    project = _seed(db, BIBLE)
    out = get_dungeons(project.id, db=db)
    assert [d["title"] for d in out["dungeons"]] == ["一楼·红伞案", "二楼·缺席的新郎"]


def test_get_empty_when_no_dungeons(db):
    project = _seed(db, {"synopsis": "x"})
    assert get_dungeons(project.id, db=db)["dungeons"] == []


def test_get_404_for_missing_project(db):
    with pytest.raises(HTTPException) as exc:
        get_dungeons(99999, db=db)
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# E2 / E4：保存
# ---------------------------------------------------------------------------


def test_save_then_read_back(db):
    project = _seed(db, {"synopsis": "x"})
    payload = [
        {"seq": 1, "title": "夜班车库", "rules": "零点后只留在有光区域",
         "chapter_from": 1, "chapter_to": 6},
    ]
    out = save_dungeons(project.id, DungeonsRequest(dungeons=payload), db=db)
    assert out["ok"] is True
    assert out["dungeons"][0]["title"] == "夜班车库"

    db.refresh(project)
    assert project.plot_bible["dungeons"][0]["title"] == "夜班车库"
    assert get_dungeons(project.id, db=db)["dungeons"][0]["title"] == "夜班车库"


def test_save_uses_same_normalize_as_generation(db):
    """脏条目（非 dict / 空字段）跳过，与生成侧同一套口径。"""
    project = _seed(db, {"synopsis": "x"})
    payload = [
        "不是字典",
        {},
        {"title": ""},
        {"seq": 3, "title": "有效", "chapter_from": 5, "chapter_to": 9},
    ]
    out = save_dungeons(project.id, DungeonsRequest(dungeons=payload), db=db)
    assert len(out["dungeons"]) == 1
    assert out["dungeons"][0]["title"] == "有效"


def test_save_sorts_by_seq(db):
    project = _seed(db, {"synopsis": "x"})
    payload = [
        {"seq": 3, "title": "C"},
        {"seq": 1, "title": "A"},
        {"seq": 2, "title": "B"},
    ]
    out = save_dungeons(project.id, DungeonsRequest(dungeons=payload), db=db)
    assert [d["title"] for d in out["dungeons"]] == ["A", "B", "C"]


# ---------------------------------------------------------------------------
# E3：清空
# ---------------------------------------------------------------------------


def test_save_empty_clears_both_keys(db):
    project = _seed(db, {"synopsis": "x", "dungeons": [{"title": "旧"}], "副本": [{"title": "旧"}]})
    out = save_dungeons(project.id, DungeonsRequest(dungeons=[]), db=db)
    assert out["dungeons"] == []
    db.refresh(project)
    assert "dungeons" not in project.plot_bible
    assert "副本" not in project.plot_bible


# ---------------------------------------------------------------------------
# E5 / E6：边界
# ---------------------------------------------------------------------------


def test_save_404_for_missing_project(db):
    with pytest.raises(HTTPException) as exc:
        save_dungeons(99999, DungeonsRequest(dungeons=[]), db=db)
    assert exc.value.status_code == 404


def test_save_keeps_other_bible_keys(db):
    project = _seed(db, BIBLE)
    save_dungeons(
        project.id,
        DungeonsRequest(dungeons=[{"seq": 1, "title": "新副本"}]),
        db=db,
    )
    db.refresh(project)
    assert project.plot_bible["synopsis"] == "记者进入回魂旅馆。"
    assert project.plot_bible["characters"][0]["name"] == "陈砚"
