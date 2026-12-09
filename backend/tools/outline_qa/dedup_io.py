# -*- coding: utf-8 -*-
"""去重写库层：备份、前缀保护、单事务落库。

放在 `tools/outline_qa` 而不是 `app/outline_qa`，保证质检内核仍然没有
数据库依赖（C1 的纯度约束）。
"""
from __future__ import annotations

from pathlib import Path

from app.models import Project
from app.outline_qa.dedup import DEFAULT_BACKUP_KEEP, merge_dedup, write_backup


def apply_dedup_to_db(
    db,
    project_id: int,
    proposals: dict[int, dict],
    *,
    backup_dir: str | Path,
    prefix_outline: list[str] | None = None,
    prefix_chapters: int = 0,
    keep_backups: int = DEFAULT_BACKUP_KEEP,
) -> dict:
    """把改写提案写入项目；返回应用结果。"""
    project = db.get(Project, project_id)
    if project is None:
        raise ValueError(f"项目不存在：{project_id}")

    outline = [str(item) for item in (project.outline or [])]
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}

    prefix = [str(item) for item in prefix_outline] if prefix_outline is not None else []
    if prefix and outline[:len(prefix)] != prefix:
        raise ValueError("前缀章纲与备份不一致，拒绝写入")
    protected_limit = len(prefix) if prefix else max(0, int(prefix_chapters or 0))
    if protected_limit:
        protected = [chapter for chapter in proposals if chapter <= protected_limit]
        if protected:
            raise ValueError(
                f"禁止改写前 {protected_limit} 章：{protected[:5]}")

    new_outline, new_bible, applied, skipped = merge_dedup(outline, bible, proposals)
    if not applied:
        return {
            "applied": [],
            "skipped": skipped,
            "backup": None,
            "chapters": len(outline),
        }
    if len(new_outline) != len(outline):
        raise RuntimeError("去重改写了章节数量，拒绝写入")

    backup = write_backup(
        backup_dir, project_id, outline, bible, keep=keep_backups)
    project.outline = new_outline
    project.plot_bible = new_bible
    db.commit()
    return {
        "applied": applied,
        "skipped": skipped,
        "backup": backup,
        "chapters": len(new_outline),
    }
