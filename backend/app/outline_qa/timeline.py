# -*- coding: utf-8 -*-
"""时间线校验与归一化。

解决两类常见问题：
1. 跨批生成时天数重新计数（如「第三十一天」之后又出现「第9天」）；
2. 相对锚点难以核对（如「第234章次日」「同日」「次日」）。

只做确定性计算，不读库、不调模型；默认只报告，显式调用才归一化。
"""
from __future__ import annotations

import re
from typing import Any

from app.outline_qa.schemas import QAIssue
from app.text_numbers import cn_number

#: 「第N天」，兼容阿拉伯数字与中文数字。
_DAY_RE = re.compile(r"第\s*([0-9]+|[零〇○一二两三四五六七八九十百千]+)\s*天")
#: 「第234章次日」这种以章号为锚点的相对时间。
_ANCHOR_RE = re.compile(r"第\s*(\d+)\s*章次日")


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_day(label: str | None) -> int | None:
    """从时间标签里解析出第几天；解析不了返回 None。"""
    matched = _DAY_RE.search(str(label or ""))
    if not matched:
        return None
    return cn_number(matched.group(1))


def check_timeline(timeline: list[dict]) -> list[QAIssue]:
    """检查数字天数是否回退。只报告，不修改输入。"""
    issues: list[QAIssue] = []
    rows: list[tuple[int, int, str]] = []
    for item in timeline:
        if not isinstance(item, dict):
            continue
        chapter = _as_int(item.get("chapter"))
        if chapter is None:
            continue
        day = parse_day(item.get("in_story_time"))
        if day is not None:
            rows.append((chapter, day, str(item.get("in_story_time") or "")))
    rows.sort(key=lambda row: row[0])
    previous: tuple[int, int, str] | None = None
    for chapter, day, label in rows:
        if previous and day < previous[1]:
            issues.append(
                QAIssue(
                    chapter=chapter,
                    type="timeline",
                    severity="high",
                    reason=(
                        f"时间线回退：第{chapter}章「{label}」"
                        f"早于第{previous[0]}章「{previous[2]}」"
                    ),
                    evidence=f"第{previous[0]}章第{previous[1]}天 → "
                             f"第{chapter}章第{day}天",
                    suggestion="校正为单调递增；若是倒叙，请显式标注",
                )
            )
        previous = (chapter, day, label)
    return issues


def normalize_timeline(timeline: list[dict]) -> tuple[list[dict], int]:
    """把天数拉成单调递增，并把可解析的相对锚点绝对化。

    返回 `(新列表, 改动条数)`，不修改传入的列表与字典。
    顺序保持输入顺序；内部按章号排序计算。
    """
    indexed: list[tuple[int, dict]] = [
        (index, dict(item))
        for index, item in enumerate(timeline)
        if isinstance(item, dict)
    ]
    day_by_chapter: dict[int, int] = {}
    offset = 0
    last_day = 0
    changed = 0

    for _, item in sorted(indexed, key=lambda pair: _as_int(pair[1].get("chapter")) or 0):
        chapter = _as_int(item.get("chapter"))
        label = str(item.get("in_story_time") or "")
        day: int | None = None

        matched = _DAY_RE.search(label)
        if matched:
            raw = cn_number(matched.group(1))
            if raw is not None:
                day = raw + offset
                if day < last_day:
                    offset += last_day + 1 - day
                    day = last_day + 1
                new_label = _DAY_RE.sub(f"第{day}天", label, count=1)
                if new_label != label:
                    item["in_story_time"] = new_label
                    changed += 1
        else:
            anchor = _ANCHOR_RE.search(label)
            if anchor:
                anchor_day = day_by_chapter.get(_as_int(anchor.group(1)) or 0)
                if anchor_day is not None:
                    day = anchor_day + 1
                    if day < last_day:
                        day = last_day + 1
                    new_label = _ANCHOR_RE.sub(f"第{day}天", label, count=1)
                    if new_label != label:
                        item["in_story_time"] = new_label
                        changed += 1
            elif "次日" in label and last_day:
                day = last_day + 1
                item["in_story_time"] = label.replace("次日", f"第{day}天", 1)
                changed += 1
            elif "同日" in label and last_day:
                day = last_day
                item["in_story_time"] = label.replace("同日", f"第{day}天", 1)
                changed += 1

        if day is not None:
            day = max(day, last_day)
            last_day = day
            if chapter is not None:
                day_by_chapter[chapter] = day

    return [item for _, item in indexed], changed
