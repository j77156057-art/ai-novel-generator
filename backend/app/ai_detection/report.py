"""书库校准与报告导出。"""
from __future__ import annotations

import json
from pathlib import Path

from .calibration import build_baseline
from .features import extract


def build_corpus_report(books: list[dict]) -> dict:
    rows = []
    for book in books:
        features = extract(str(book.get("text") or ""))
        rows.append({
            "id": book.get("id"),
            "title": book.get("title") or "",
            "genre": book.get("genre"),
            "reference": bool(book.get("reference")),
            "reference_group": book.get("reference_group") or "unassigned",
            "features": features,
        })
    baseline = build_baseline(
        [row["features"] for row in rows],
        labels=[row["title"] for row in rows],
    )
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        if row["reference"]:
            grouped.setdefault(row["reference_group"], []).append(row)
    group_baselines = {
        group: build_baseline(
            [row["features"] for row in group_rows],
            labels=[row["title"] for row in group_rows],
        )
        for group, group_rows in grouped.items()
    }
    return {
        "engine": "implicit-ai-flavor-v1",
        "book_count": len(rows),
        "books": [
            {
                "id": row["id"],
                "title": row["title"],
                "genre": row["genre"],
                "reference": row["reference"],
                "reference_group": row["reference_group"],
                "stats": {
                    key: value for key, value in row["features"].items()
                    if key not in ("template_hits", "simile_examples", "outline")
                },
            }
            for row in rows
        ],
        "baseline": baseline,
        "reference_group_baselines": group_baselines,
        "reference_selection": [row["title"] for row in rows if row["reference"]],
        "limitations": [
            "书名映射缺失的参考书不会被假定为已读取",
            "规则信号需要按题材分组后再作为阻断条件",
            "分布偏离只触发复核，不等于 AI 来源鉴定",
        ],
    }


def write_report(report: dict, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return target
