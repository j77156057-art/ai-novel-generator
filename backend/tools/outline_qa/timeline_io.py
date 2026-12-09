# -*- coding: utf-8 -*-
"""时间线归一化写库层：备份、单事务、只改 timeline。

与去重写库同理，放在 `tools/outline_qa`，保持 `app/outline_qa` 无 DB 依赖。
"""
from __future__ import annotations

import copy
from pathlib import Path

from app.models import Project
from app.outline_qa.dedup import DEFAULT_BACKUP_KEEP, write_backup
from app.outline_qa.timeline import normalize_timeline


def apply_timeline_to_db(
    db,
    project_id: int,
    *,
    backup_dir: str | Path,
    keep_backups: int = DEFAULT_BACKUP_KEEP,
) -> dict:
    """把 `outline_agent.timeline` 归一化后写回；无改动则不写。"""
    project = db.get(Project, project_id)
    if project is None:
        raise ValueError(f"项目不存在：{project_id}")

    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    agent = bible.get("outline_agent") if isinstance(bible.get("outline_agent"), dict) else {}
    timeline = [item for item in (agent.get("timeline") or []) if isinstance(item, dict)]

    normalized, changed = normalize_timeline(timeline)
    if changed == 0:
        return {
            "applied": False,
            "changed": 0,
            "backup": None,
            "timeline": len(timeline),
        }
    if len(normalized) != len(timeline):
        raise RuntimeError("时间线归一化改变了条目数量，拒绝写入")

    backup = write_backup(
        backup_dir, project_id, project.outline or [], bible,
        prefix="before_timeline", keep=keep_backups)
    new_bible = copy.deepcopy(bible)
    new_agent = (
        new_bible.get("outline_agent")
        if isinstance(new_bible.get("outline_agent"), dict)
        else {}
    )
    new_agent["timeline"] = normalized
    new_bible["outline_agent"] = new_agent
    project.plot_bible = new_bible
    db.commit()
    return {
        "applied": True,
        "changed": changed,
        "backup": backup,
        "timeline": len(normalized),
    }
