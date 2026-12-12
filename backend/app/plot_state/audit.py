# -*- coding: utf-8 -*-
"""剧情状态审计与单章校验。"""
from __future__ import annotations

from collections import Counter

from app.plot_state.lexicon import classify_categories
from app.plot_state.schemas import (
    CORE_CATEGORIES,
    ChapterState,
    PlotStateReport,
    STATE_CATEGORIES,
)


def _report_from_chapters(chapters: list[ChapterState]) -> PlotStateReport:
    total = len(chapters)
    counts = Counter(category for item in chapters for category in item.categories)
    return PlotStateReport(
        total=total,
        avg_categories=(
            round(sum(len(item.categories) for item in chapters) / total, 2)
            if total else 0.0
        ),
        avg_core_categories=(
            round(
                sum(len(item.core_categories) for item in chapters) / total, 2)
            if total else 0.0
        ),
        zero=sum(1 for item in chapters if not item.categories),
        ge3=sum(1 for item in chapters if len(item.categories) >= 3),
        core=sum(1 for item in chapters if item.core_categories),
        procedural_only=sum(1 for item in chapters if item.procedural_only),
        rates={
            category: round(counts[category] / total * 100, 1) if total else 0.0
            for category in STATE_CATEGORIES
        },
        chapters=chapters,
    )


def audit_chapters(
    texts: list[str],
    *,
    start_chapter: int = 1,
) -> PlotStateReport:
    """逐章分类并汇总；`start_chapter` 只影响回执里的章号。"""
    chapters = [
        ChapterState(
            chapter=start_chapter + index,
            text=str(text or ""),
            categories=classify_categories(str(text or "")),
        )
        for index, text in enumerate(texts)
    ]
    return _report_from_chapters(chapters)


def audit_events(events: list[dict]) -> PlotStateReport:
    """审计带真实章号的 events（提案/生成结果），保留 35、36… 的章号。"""
    chapters: list[ChapterState] = []
    for row in events:
        if not isinstance(row, dict):
            continue
        try:
            chapter = int(row.get("chapter"))
        except (TypeError, ValueError):
            continue
        text = str(row.get("summary") or row.get("text") or "")
        chapters.append(ChapterState(
            chapter=chapter,
            text=text,
            categories=classify_categories(text),
        ))
    chapters.sort(key=lambda item: item.chapter)
    return _report_from_chapters(chapters)


def audit_outline(outline: list[str]) -> PlotStateReport:
    """审计章纲；章号按 1..N。"""
    return audit_chapters([str(item) for item in outline])


def validate_text(
    text: str,
    *,
    min_categories: int = 2,
    require_core: bool = True,
) -> dict:
    """校验单章是否达到状态变化契约。"""
    categories = classify_categories(text)
    reasons: list[str] = []
    if not str(text or "").strip():
        reasons.append("空章")
    if len(categories) < min_categories:
        reasons.append(f"状态类别 {len(categories)} < {min_categories}")
    if require_core and not any(item in CORE_CATEGORIES for item in categories):
        reasons.append("缺少核心状态（目标/关系/知识/力量）")
    return {
        "ok": not reasons,
        "categories": categories,
        "reasons": reasons,
    }


def validate_chapters(
    texts: list[str],
    *,
    start_chapter: int = 1,
    min_categories: int = 2,
    require_core: bool = True,
) -> list[dict]:
    """返回所有不达标的章节。"""
    failures: list[dict] = []
    for index, text in enumerate(texts):
        result = validate_text(
            str(text or ""),
            min_categories=min_categories,
            require_core=require_core,
        )
        if not result["ok"]:
            failures.append({
                "chapter": start_chapter + index,
                **result,
            })
    return failures


def find_procedural_runs(
    report: PlotStateReport,
    *,
    max_run: int = 2,
) -> list[dict]:
    """找出连续超过 `max_run` 章的流程章区间。"""
    runs: list[dict] = []
    current: list[int] = []
    for item in report.chapters:
        if item.procedural_only:
            current.append(item.chapter)
            continue
        if len(current) > max_run:
            runs.append({"start": current[0], "end": current[-1], "length": len(current)})
        current = []
    if len(current) > max_run:
        runs.append({"start": current[0], "end": current[-1], "length": len(current)})
    return runs


def audit_blocks(
    report: PlotStateReport,
    *,
    block_size: int = 10,
    max_procedural_run: int = 2,
) -> list[dict]:
    """按 10 章块检查硬配额：关系/知识 ≥30%，目标/反转 ≥20%，流程章 ≤20%。

    最后一块不足 10 章时按比例折算；返回每块的计数与失败原因。
    """
    blocks: list[dict] = []
    chapters = report.chapters
    for start in range(0, len(chapters), block_size):
        items = chapters[start:start + block_size]
        if not items:
            continue
        length = len(items)
        counts = {
            category: sum(1 for item in items if category in item.categories)
            for category in STATE_CATEGORIES
        }
        procedural = sum(1 for item in items if item.procedural_only)
        run = 0
        max_run = 0
        for item in items:
            if item.procedural_only:
                run += 1
                max_run = max(max_run, run)
            else:
                run = 0
        quotas = {
            "relationship": max(1, round(length * 0.3)),
            "knowledge": max(1, round(length * 0.3)),
            "goal": max(1, round(length * 0.2)),
            "reversal": max(1, round(length * 0.2)),
        }
        max_procedural = max(1, round(length * 0.2))
        failures = []
        if counts["relationship"] < quotas["relationship"]:
            failures.append(
                f"关系变化 {counts['relationship']} < {quotas['relationship']}")
        if counts["knowledge"] < quotas["knowledge"]:
            failures.append(
                f"知识揭示 {counts['knowledge']} < {quotas['knowledge']}")
        if counts["goal"] < quotas["goal"]:
            failures.append(f"目标变化 {counts['goal']} < {quotas['goal']}")
        if counts["reversal"] < quotas["reversal"]:
            failures.append(f"反转 {counts['reversal']} < {quotas['reversal']}")
        if procedural > max_procedural:
            failures.append(f"流程章 {procedural} > {max_procedural}")
        if max_run > max_procedural_run:
            failures.append(f"连续流程章 {max_run} > {max_procedural_run}")
        blocks.append({
            "start": items[0].chapter,
            "end": items[-1].chapter,
            "length": length,
            "counts": counts,
            "procedural": procedural,
            "max_procedural_run": max_run,
            "ok": not failures,
            "failures": failures,
        })
    return blocks
