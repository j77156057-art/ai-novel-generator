# -*- coding: utf-8 -*-
"""回滚写库层：从质检快照恢复章纲与 plot_bible。

与 `dedup_io` / `timeline_io` 一样放在 `tools/outline_qa`，保持
`app/outline_qa` 的纯净；恢复前先给当前状态再拍一份快照，回滚也可再回滚。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from app.models import Project
from app.outline_qa.dedup import DEFAULT_BACKUP_KEEP, write_backup


def restore_from_backup(
    db,
    project_id: int,
    backup_path: str | Path,
    *,
    backup_dir: str | Path,
    confirm: bool = False,
    keep_backups: int = DEFAULT_BACKUP_KEEP,
) -> dict:
    """把快照里的 outline / plot_bible 恢复到项目；默认只预演不写库。"""
    project = db.get(Project, project_id)
    if project is None:
        raise ValueError(f"项目不存在：{project_id}")

    path = Path(backup_path)
    if not path.exists():
        raise ValueError(f"快照不存在：{path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"快照不是合法 JSON：{path}") from exc
    if not isinstance(payload, dict):
        raise ValueError("快照顶层必须是对象")

    outline = payload.get("outline")
    bible = payload.get("plot_bible")
    if not isinstance(outline, list) or not isinstance(bible, dict):
        raise ValueError("快照需要同时包含 outline 数组与 plot_bible 对象")
    if not outline:
        raise ValueError("快照章纲为空，拒绝恢复")

    current_outline = [str(item) for item in (project.outline or [])]
    current_bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    result = {
        "restored": False,
        "backup": str(path),
        "current_chapters": len(current_outline),
        "target_chapters": len(outline),
    }
    if not confirm:
        result["reason"] = "未写库；加 --confirm 才会恢复"
        return result

    safety = write_backup(
        backup_dir, project_id, current_outline, current_bible,
        prefix="before_restore", keep=keep_backups)
    project.outline = [str(item) for item in outline]
    project.plot_bible = copy.deepcopy(bible)
    db.commit()
    result.update({
        "restored": True,
        "safety_backup": safety,
        "chapters": len(project.outline),
    })
    return result
