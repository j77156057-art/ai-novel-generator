# -*- coding: utf-8 -*-
"""C13：备份目录规范、保留份数与回滚。"""
from __future__ import annotations

import json
import os
import pathlib
import sys
from datetime import datetime, timezone

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import Project  # noqa: E402
from app.outline_qa import write_backup  # noqa: E402
from tools.outline_qa.restore_io import restore_from_backup  # noqa: E402

Base.metadata.create_all(bind=engine)


def test_write_backup_uses_date_dir_and_prunes(tmp_path):
    # 先写 4 份并手动拉开 mtime，避免同一秒内排序不稳定。
    paths = []
    for index in range(4):
        path = pathlib.Path(write_backup(
            tmp_path, 7, [f"第1章：旧稿{index}"], {"index": index}, keep=0))
        stamp = 1_700_000_000 + index
        os.utime(path, (stamp, stamp))
        paths.append(path)

    # 其他项目的快照与手工文件不参与清理。
    other = tmp_path / "project8_keep.json"
    other.write_text("{}", encoding="utf-8")
    manual = tmp_path / "manual.json"
    manual.write_text("{}", encoding="utf-8")

    latest = pathlib.Path(write_backup(
        tmp_path, 7, ["第1章：新稿"], {"index": 9}, keep=2))

    assert latest.exists()
    assert latest.parent.name == datetime.now(timezone.utc).strftime("%Y-%m-%d")
    remaining = sorted(tmp_path.rglob("project7_*.json"))
    assert len(remaining) == 2
    assert latest in remaining
    assert other.exists() and manual.exists()


def test_restore_requires_confirm_and_restores(tmp_path):
    db = SessionLocal()
    project = Project(title="回滚测试")
    project.outline = ["第1章《现在》：当前稿"]
    project.plot_bible = {"characters": [{"name": "现在"}]}
    db.add(project)
    db.commit()
    db.refresh(project)
    project_id = project.id

    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps({
        "outline": ["第1章《旧稿》：回滚后的内容"],
        "plot_bible": {"characters": [{"name": "旧稿"}]},
    }, ensure_ascii=False), encoding="utf-8")

    preview = restore_from_backup(
        db, project_id, snapshot, backup_dir=tmp_path / "backups")
    db.expire_all()
    current = db.get(Project, project_id)
    assert preview["restored"] is False
    assert current.outline == ["第1章《现在》：当前稿"]

    result = restore_from_backup(
        db, project_id, snapshot,
        backup_dir=tmp_path / "backups", confirm=True)
    db.expire_all()
    current = db.get(Project, project_id)
    assert result["restored"] is True
    assert result["chapters"] == 1
    assert current.outline == ["第1章《旧稿》：回滚后的内容"]
    assert current.plot_bible == {"characters": [{"name": "旧稿"}]}

    safety = pathlib.Path(result["safety_backup"])
    assert safety.exists()
    payload = json.loads(safety.read_text(encoding="utf-8"))
    assert payload["outline"] == ["第1章《现在》：当前稿"]
    db.close()


def test_restore_rejects_incomplete_snapshot(tmp_path):
    db = SessionLocal()
    project = Project(title="回滚坏快照测试")
    project.outline = ["第1章：现在"]
    project.plot_bible = {}
    db.add(project)
    db.commit()
    project_id = project.id

    snapshot = tmp_path / "bad.json"
    snapshot.write_text(json.dumps({"outline": ["第1章：旧"]}), encoding="utf-8")
    with pytest.raises(ValueError):
        restore_from_backup(
            db, project_id, snapshot,
            backup_dir=tmp_path / "backups", confirm=True)
    db.close()
