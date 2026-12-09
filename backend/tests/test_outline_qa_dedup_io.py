# -*- coding: utf-8 -*-
"""C3 写库：备份、前缀保护、单事务落库。"""
from __future__ import annotations

import copy
import json
import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import Project  # noqa: E402
from tools.outline_qa.dedup_io import apply_dedup_to_db  # noqa: E402

Base.metadata.create_all(bind=engine)


def _outline(n: int = 5) -> list[str]:
    return [f"第{i}章《章{i}》：事件{i}推进" for i in range(1, n + 1)]


def _bible() -> dict:
    return {
        "outline_agent": {
            "events": [
                {"chapter": i, "title": f"章{i}", "summary": f"事件{i}推进"}
                for i in range(1, 6)
            ],
            "timeline": [
                {"chapter": i, "in_story_time": f"第{i}天", "event": f"事件{i}"}
                for i in range(1, 6)
            ],
        }
    }


def _new_project(db) -> Project:
    project = Project(title="去重写库测试")
    project.outline = _outline()
    project.plot_bible = _bible()
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_apply_dedup_writes_and_backs_up(tmp_path):
    db = SessionLocal()
    project = _new_project(db)
    project_id = project.id
    before_outline = copy.deepcopy(project.outline)

    result = apply_dedup_to_db(
        db, project_id,
        {2: {"title": "新题", "summary": "第二章新推进"}},
        backup_dir=tmp_path,
        prefix_outline=[before_outline[0]],
    )
    db.expire_all()
    current = db.get(Project, project_id)
    assert len(current.outline) == 5
    assert current.outline[0] == before_outline[0]
    assert current.outline[1] == "第2章《新题》：第二章新推进"
    assert current.plot_bible["outline_agent"]["events"][1]["title"] == "新题"
    assert result["applied"] == [2]
    assert result["backup"] and pathlib.Path(result["backup"]).exists()
    payload = json.loads(pathlib.Path(result["backup"]).read_text(encoding="utf-8"))
    assert payload["outline"][1] == before_outline[1]
    db.close()


def test_apply_rejects_prefix_mismatch(tmp_path):
    db = SessionLocal()
    project = _new_project(db)
    project_id = project.id
    with pytest.raises(ValueError):
        apply_dedup_to_db(
            db, project_id,
            {2: {"title": "新", "summary": "新推进"}},
            backup_dir=tmp_path,
            prefix_outline=["第1章《旧》：旧稿"],
        )
    db.expire_all()
    assert db.get(Project, project_id).outline[1] == "第2章《章2》：事件2推进"
    db.close()


def test_apply_rejects_protected_prefix_chapter(tmp_path):
    db = SessionLocal()
    project = _new_project(db)
    project_id = project.id
    with pytest.raises(ValueError):
        apply_dedup_to_db(
            db, project_id,
            {1: {"title": "新", "summary": "新推进"}},
            backup_dir=tmp_path,
            prefix_outline=_outline()[:2],
        )
    db.close()
