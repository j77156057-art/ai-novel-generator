# -*- coding: utf-8 -*-
"""章纲标题检查：相邻同名、单标题超限、重复种数。

只处理标题，不改概要；输出问题供门禁或人工处理。
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence

from app.outline_qa.schemas import QAIssue

_TITLE_RE = re.compile(r"第\s*(\d+)\s*章\s*《([^》]*)》")
_CHAPTER_RE = re.compile(r"第\s*(\d+)\s*章")

DEFAULT_MAX_REPEAT = 3
DEFAULT_MAX_DUPLICATE_TYPES = 5


def parse_title(text: str) -> tuple[int | None, str]:
    """从章纲条目里取 `(章号, 标题)`；没有标题时返回空字符串。"""
    matched = _TITLE_RE.search(str(text or ""))
    if matched:
        return int(matched.group(1)), matched.group(2).strip()
    chapter = _CHAPTER_RE.search(str(text or ""))
    return (int(chapter.group(1)) if chapter else None), ""


def title_stats(
    outline: Sequence[str],
    *,
    max_repeat: int = DEFAULT_MAX_REPEAT,
) -> dict:
    """汇总标题指标，供报告与门禁使用。"""
    entries = [parse_title(item) for item in outline]
    titles = [title for _, title in entries if title]
    counts = Counter(titles)
    adjacent = 0
    for (_, previous), (_, current) in zip(entries, entries[1:]):
        if previous and previous == current:
            adjacent += 1
    return {
        "total": len(outline),
        "unique_titles": len(set(titles)),
        "duplicate_types": sum(1 for count in counts.values() if count > 1),
        "max_repeat": max(counts.values(), default=0),
        "adjacent_same_title_pairs": adjacent,
        "over_limit_titles": sorted(
            title for title, count in counts.items() if count > max_repeat
        ),
    }


def check_titles(
    outline: Sequence[str],
    *,
    max_repeat: int = DEFAULT_MAX_REPEAT,
    max_duplicate_types: int = DEFAULT_MAX_DUPLICATE_TYPES,
) -> list[QAIssue]:
    """检查相邻同名、单标题超限与重复种数。"""
    issues: list[QAIssue] = []
    entries = [parse_title(item) for item in outline]

    for (_, previous), (chapter, current) in zip(entries, entries[1:]):
        if previous and previous == current:
            issues.append(
                QAIssue(
                    chapter=chapter or 0,
                    type="title",
                    severity="high",
                    reason=f"第{chapter}章与上一章标题同为《{current}》",
                    evidence=current,
                    suggestion="改后一章标题，避免目录相邻重复",
                )
            )

    counts = Counter(title for _, title in entries if title)
    for title, count in sorted(counts.items()):
        if count <= max_repeat:
            continue
        first_chapter = next(
            (chapter for chapter, name in entries if name == title), 0)
        issues.append(
            QAIssue(
                chapter=first_chapter or 0,
                type="title",
                severity="medium",
                reason=f"标题《{title}》共出现 {count} 次，超过 {max_repeat} 次上限",
                evidence=title,
                suggestion="保留最有分量的一次，其余改成更具体的标题",
                meta={"title": title, "count": count},
            )
        )

    duplicate_types = sum(1 for count in counts.values() if count > 1)
    if duplicate_types > max_duplicate_types:
        issues.append(
            QAIssue(
                chapter=0,
                type="title",
                severity="low",
                reason=(
                    f"重复标题种数 {duplicate_types}，超过 "
                    f"{max_duplicate_types} 种上限"
                ),
                evidence="、".join(sorted(
                    title for title, count in counts.items() if count > 1
                ))[:200],
                suggestion="优先改同卷重复；跨卷呼应可保留",
            )
        )

    return issues
