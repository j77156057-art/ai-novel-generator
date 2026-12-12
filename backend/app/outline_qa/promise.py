# -*- coding: utf-8 -*-
"""承诺账本接线：把未兑现伏笔注入章纲生成，并在块后按证据回收。

复用已有的 `ForeshadowLedger` 与 `foreshadow_ledger` 渲染函数，不新增表：

- 生成前：把 open 条目渲染成“欠读者的承诺”，注入 summary 提示词；
- 生成后：本章摘要里出现伏笔标题（且到达计划窗口）就标记 resolved。
"""
from __future__ import annotations

from app.foreshadow_ledger import _attr, entries_of, render_open_block

#: 标题至少 4 字才做包含匹配，避免“伞”“杯”这类单字误伤。
MIN_TITLE = 4
#: 允许提前回收的窗口（章）。
EARLY_WINDOW = 3
#: 注入文本上限，避免挤压章纲本体。
MAX_BLOCK_CHARS = 900


def promise_block(
    db,
    project_id: int,
    chapter: int,
    *,
    promise_types: list[str] | None = None,
) -> str:
    """渲染“未兑现承诺”提示块；没有台账时返回空串。"""
    entries = entries_of(db, project_id, statuses=("open",))
    if not entries:
        return ""
    text = render_open_block(entries, chapter) or ""
    if promise_types:
        text = "本类型承诺：" + "、".join(promise_types) + "\n" + text
    text = text.strip()
    if len(text) > MAX_BLOCK_CHARS:
        text = text[:MAX_BLOCK_CHARS].rstrip("；，、") + "（后续条目略）"
    return text


def apply_resolved(
    db,
    project_id: int,
    chapter: int,
    summary: str,
    *,
    titles: list[str] | None = None,
) -> list[str]:
    """本章摘要里出现伏笔标题（或抽取器明确给出）就标记回收。"""
    text = str(summary or "")
    explicit = {str(title).strip() for title in (titles or []) if title}
    resolved: list[str] = []
    for entry in entries_of(db, project_id, statuses=("open",)):
        title = str(_attr(entry, "title") or "").strip()
        if not title:
            continue
        hit = title in explicit
        if not hit and len(title) >= MIN_TITLE and title in text:
            planned = _attr(entry, "planned_chapter")
            hit = planned is None or chapter >= int(planned) - EARLY_WINDOW
        if not hit:
            continue
        entry.status = "resolved"
        entry.resolved_chapter = int(chapter)
        resolved.append(title)
    if resolved:
        db.commit()
    return resolved
