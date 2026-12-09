# -*- coding: utf-8 -*-
"""C4 时间线写库：备份、只改 timeline、无改动不写。"""
from __future__ import annotations

import copy
import json
import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import Project  # noqa: E402
from tools.outline_qa.timeline_io import apply_timeline_to_db  # noqa: E402

Base.metadata.create_all(bind=engine)


def _new_project(db, timeline) -> Project:
    project = Project(title="时间线写库测试")
    project.outline = ["第1章《一》：a", "第2章《二》：b"]
    project.plot_bible = {
        "synopsis": "保留我",
        "outline_agent": {
            "events": [{"chapter": 1, "title": "一"}],
            "timeline": timeline,
        },
    }
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_apply_timeline_writes_and_backs_up(tmp_path):
    db = SessionLocal()
    project = _new_project(db, [
        {"chapter": 1, "in_story_time": "第31天", "event": "a"},
        {"chapter": 2, "in_story_time": "第9天", "event": "b"},
    ])
    project_id = project.id
    outline_before = copy.deepcopy(project.outline)

    result = apply_timeline_to_db(db, project_id, backup_dir=tmp_path)
    db.expire_all()
    current = db.get(Project, project_id)
    agent = current.plot_bible["outline_agent"]
    assert result["applied"] is True
    assert result["changed"] == 1
    assert agent["timeline"][1]["in_story_time"] == "第32天"
    assert agent["events"] == [{"chapter": 1, "title": "一"}]
    assert current.plot_bible["synopsis"] == "保留我"
    assert current.outline == outline_before
    assert result["backup"] and pathlib.Path(result["backup"]).exists()
    payload = json.loads(pathlib.Path(result["backup"]).read_text(encoding="utf-8"))
    assert payload["plot_bible"]["outline_agent"]["timeline"][1]["in_story_time"] == "第9天"
    db.close()


def test_apply_timeline_noop_does_not_backup(tmp_path):
    db = SessionLocal()
    project = _new_project(db, [
        {"chapter": 1, "in_story_time": "第1天", "event": "a"},
        {"chapter": 2, "in_story_time": "第2天", "event": "b"},
    ])
    result = apply_timeline_to_db(db, project.id, backup_dir=tmp_path)
    assert result["applied"] is False
    assert result["changed"] == 0
    assert result["backup"] is None
    db.close()
