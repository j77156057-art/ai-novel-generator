# -*- coding: utf-8 -*-
"""反水文质检：重复检测、节奏审计、弧线覆盖。

「水文」在大纲层面有两个可测信号：

1. **事件重复**：相邻若干章的 summary 高度相似（换个说法又写一遍）；
2. **节奏停滞**：连续流程章、10 章块配额不达标、弧线单元空转。

本模块只做纯计算，不读数据库、不调模型；由状态先行生成器在块校验时调用。
"""
from __future__ import annotations

import re

from app.plot_state.audit import (
    audit_blocks,
    audit_chapters,
    find_procedural_runs,
)

#: 比较摘要时先去掉标点与空白，避免格式差异稀释相似度。
_STRIP_RE = re.compile(
    r"[\s，。！？、；：“”‘’（）《》〈〉…—,.!?;:\"'()\[\]【】]+"
)
#: 相邻章节重复判定阈值（字符二元组 Jaccard）。
DEFAULT_SIMILARITY = 0.62
#: 每章只与前 N 章比较：长篇里隔 20 章复用同一桥段未必是水文。
DEFAULT_WINDOW = 6


def _normalize(text: str) -> str:
    return _STRIP_RE.sub("", str(text or ""))


def char_bigrams(text: str) -> set[str]:
    """字符二元组集合；中文无需分词，对「换名字不改句式」也敏感。"""
    norm = _normalize(text)
    if len(norm) < 2:
        return {norm} if norm else set()
    return {norm[index:index + 2] for index in range(len(norm) - 1)}


def jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def find_repetitions(
    events: list[dict],
    *,
    threshold: float = DEFAULT_SIMILARITY,
    window: int = DEFAULT_WINDOW,
) -> list[dict]:
    """找出与前 ``window`` 章高度相似的章节。

    ``events`` 每项至少含 ``chapter`` 与 ``summary``（或 ``text``）。
    返回 ``[{chapter, similar_to, score, reason}]``，按章号升序。
    """
    rows: list[tuple[int, str]] = []
    for item in events or []:
        if not isinstance(item, dict):
            continue
        try:
            chapter = int(item.get("chapter"))
        except (TypeError, ValueError):
            continue
        text = str(item.get("summary") or item.get("text") or "")
        if text.strip():
            rows.append((chapter, text))
    rows.sort(key=lambda item: item[0])

    grams = [(chapter, char_bigrams(text), _normalize(text)) for chapter, text in rows]
    hits: list[dict] = []
    for index, (chapter, gram, norm) in enumerate(grams):
        for back in range(max(0, index - window), index):
            previous_chapter, previous_gram, previous_norm = grams[back]
            score = jaccard(gram, previous_gram)
            same_opening = (
                len(norm) >= 16 and len(previous_norm) >= 16
                and norm[:16] == previous_norm[:16]
            )
            # 只看开头会把「陈默决定先回奶茶店……」这类模板句误判成重复；
            # 开头相同还必须整体相似度过线，才按重复处理。
            if score >= threshold or (same_opening and score >= 0.45):
                hits.append({
                    "chapter": chapter,
                    "similar_to": previous_chapter,
                    "score": round(score, 2),
                    "reason": "开头重复" if same_opening else "事件重复",
                })
                break
    return hits


def audit_pacing(
    texts: list[str],
    *,
    start_chapter: int = 1,
    block_size: int = 10,
) -> dict:
    """节奏审计：10 章块配额 + 连续流程章。"""
    report = audit_chapters(texts, start_chapter=start_chapter)
    blocks = audit_blocks(report, block_size=block_size)
    runs = find_procedural_runs(report, max_run=2)
    failed = [block for block in blocks if not block["ok"]]
    return {
        "ok": not failed and not runs,
        "blocks": blocks,
        "failed_blocks": failed,
        "procedural_runs": runs,
        "summary": report.summary(),
    }


def audit_arc_coverage(plan: dict | None, events: list[dict]) -> dict:
    """检查每条弧/单元是否真的有章纲落地，峰位是否落在已写章节里。"""
    if not isinstance(plan, dict) or not plan.get("arcs"):
        return {"ok": True, "issues": [], "arcs": 0, "chapters": 0}
    by_chapter: set[int] = set()
    for item in events or []:
        if not isinstance(item, dict):
            continue
        try:
            by_chapter.add(int(item.get("chapter")))
        except (TypeError, ValueError):
            continue

    issues: list[dict] = []
    for index, arc in enumerate(plan["arcs"], start=1):
        missing = [
            chapter for chapter in range(arc["start"], arc["end"] + 1)
            if chapter not in by_chapter
        ]
        if missing:
            issues.append({
                "type": "missing_chapters",
                "arc": index,
                "range": [arc["start"], arc["end"]],
                "chapters": missing[:12],
            })
        peaks = [
            value for value in arc.get("peaks") or []
            if value not in by_chapter
        ]
        if peaks:
            issues.append({
                "type": "missing_peaks",
                "arc": index,
                "range": [arc["start"], arc["end"]],
                "chapters": peaks[:8],
            })
        units = arc.get("units") or []
        if not units:
            issues.append({
                "type": "no_units",
                "arc": index,
                "range": [arc["start"], arc["end"]],
            })
            continue
        for unit_index, unit in enumerate(units, start=1):
            if not any(
                chapter in by_chapter
                for chapter in range(unit["start"], unit["end"] + 1)
            ):
                issues.append({
                    "type": "empty_unit",
                    "arc": index,
                    "unit": unit_index,
                    "range": [unit["start"], unit["end"]],
                })
    return {
        "ok": not issues,
        "issues": issues[:20],
        "arcs": len(plan["arcs"]),
        "chapters": len(by_chapter),
    }
