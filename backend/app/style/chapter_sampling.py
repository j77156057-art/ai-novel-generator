"""章节加载/采样共享层（从旧 `style.narrative` 拆出，新引擎维度发现复用）。"""
from __future__ import annotations

import hashlib

from sqlalchemy import func, select
from sqlalchemy.orm import Session


def _merge_rows_into_chapters(rows) -> list[tuple[int, str]]:
    """把同一 chapter_no 的片按 idx 顺序拼回整章。"""
    chapters: list[list] = []
    for row in rows:
        ch_no = row.chapter_no if row.chapter_no is not None else row.idx
        ch_no = int(ch_no)
        text = row.text or ""
        if chapters and chapters[-1][0] == ch_no:
            if text:
                prev = chapters[-1][1]
                chapters[-1][1] = f"{prev}\n\n{text}" if prev else text
        else:
            chapters.append([ch_no, text])
    return [(int(ch_no), str(text)) for ch_no, text in chapters]


def _load_novel_chapters(db: Session, novel_id: int) -> list[tuple[int, str]]:
    """加载一本语料的全部章节，返回 [(chapter_no, text), ...]。"""
    from app.models import NovelChunk

    rows = db.scalars(
        select(NovelChunk)
        .where(NovelChunk.novel_id == novel_id)
        .order_by(
            func.coalesce(NovelChunk.chapter_no, NovelChunk.idx),
            NovelChunk.idx,
            NovelChunk.id,
        )
    ).all()
    return _merge_rows_into_chapters(rows)


def _sample_chapters(
    chapters: list[tuple[int, str]],
    max_chapters: int = 180,
) -> list[tuple[int, str]]:
    """从全部章节中均匀采样代表性章节（优先后半部分）。"""
    if len(chapters) <= max_chapters:
        return chapters
    start = len(chapters) // 3
    pool = chapters[start:]
    if len(pool) <= max_chapters:
        return pool
    step = len(pool) / max_chapters
    picks = sorted({int(i * step) for i in range(max_chapters)})
    return [pool[i] for i in picks]


def _source_ids_hash(source_ids: list[int]) -> str:
    """参考语料集合的稳定哈希（顺序归一）。"""
    return hashlib.sha256(
        ",".join(str(i) for i in sorted(int(x) for x in source_ids)).encode("utf-8")
    ).hexdigest()
