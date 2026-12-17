"""等长片段对照。按作品留出，结果仅保留数值和规则名。"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from statistics import median

from .calibration import build_baseline
from .engine import detect
from .features import extract

WIDTH = 1000
WINDOWS = 12


def _clean(text):
    return re.sub(r"\s*\n\s*", "\n", text.strip())


def _windows(text):
    # 在全书等分区间的中点取样，避开文件头尾的简介和广告。
    text = _clean(text)
    count = min(WINDOWS, len(text) // WIDTH)
    for i in range(count):
        start = (2 * i + 1) * len(text) // (2 * count) - WIDTH // 2
        yield text[start:start + WIDTH]


def _profile(pool):
    rows = [row for work in pool for row in work["features"]]
    profile = build_baseline(rows)
    profile["book_count"] = len(pool)
    profile.pop("labels")
    return profile


def _measure(windows, profile):
    counts = Counter()
    signals = []
    for text in windows:
        result = detect(text, baseline=profile)
        ids = [item["id"] for item in result["findings"]]
        signals.append(ids)
        counts.update(ids)
    return {
        "reference_books": profile["book_count"], "windows": len(windows),
        "flagged": sum(map(bool, signals)), "by_rule": dict(counts), "signals": signals,
    }


def _summary(items):
    counts = Counter()
    windows = flagged = 0
    for row in items:
        counts.update(row["by_rule"])
        windows += row["windows"]
        flagged += row["flagged"]
    return {"windows": windows, "flagged": flagged, "by_rule": dict(counts)}


def replay(books: list[dict], generated: list[tuple]) -> dict:
    works = []
    for book in books:
        windows = list(_windows(book["text"]))
        works.append({
            "title": book["title"], "genre": book.get("genre") or "未分组",
            "holdout": book.get("series_holdout", False), "control": book.get("control", False),
            "windows": windows, "features": [extract(text) for text in windows],
        })
    # 《龙族》多卷仅作整组留出，避免同系列泄漏。
    pool = [w for w in works if len(w["windows"]) == WINDOWS
            and not w["control"] and not w["holdout"]]
    if len(pool) < 4:
        raise ValueError("回放需要至少四份可用的非系列参考文本，保证留出后仍有三份")
    global_profile = _profile(pool)
    scores = []
    for work in works:
        others = [w for w in pool if w is not work]
        peers = [w for w in others if w["genre"] == work["genre"]]
        general = _profile(others) if len(others) < len(pool) else global_profile
        scores.append({
            "title": work["title"], "genre": work["genre"], "control": work["control"],
            "pooled": _measure(work["windows"], general),
            "same_genre": _measure(work["windows"], _profile(peers))
            if len(peers) >= 3 and work["genre"] != "未分组" and not work["control"] else None,
        })
    genre_results = {}
    for genre in sorted({w["genre"] for w in works}):
        rows = [row for row in scores if row["genre"] == genre]
        genre_results[genre] = {
            "books": len(rows), "pooled": _summary(r["pooled"] for r in rows),
            "same_genre": _summary(r["same_genre"] for r in rows if r["same_genre"]),
        }

    by_genre = defaultdict(list)
    for genre, text in generated:
        body = _clean(text or "")
        if len(body) >= WIDTH:
            start = (len(body) - WIDTH) // 2
            by_genre[genre or "未分组"].append(body[start:start + WIDTH])
    ai_windows = [text for batch in by_genre.values() for text in batch]
    features = [extract(text) for text in ai_windows]
    comparison = {}
    if features:
        for key in ("sentence_mean", "sentence_cv", "paragraph_cv", "dialogue_ratio",
                    "narration_mean", "narration_short", "narration_long",
                    "simile_per_k", "modifier_per_k", "template_per_k",
                    "abstract_per_k", "stagnation_score", "speaker_similarity"):
            values = [row[key] for row in features if row[key] is not None]
            metric = global_profile["features"].get(key, {})
            comparison[key] = {
                "books": metric.get("median"), "book_windows": metric.get("count", 0),
                "generated": round(median(values), 6) if values else None,
                "generated_windows": len(values),
            }
    return {
        "width": WIDTH, "max_windows_per_title": WINDOWS, "books": scores,
        "by_genre": genre_results, "pool_size": len(pool), "medians": comparison,
        "fiction": _summary(r["pooled"] for r in scores if not r["control"]),
        "generated": {
            "rows": len(generated), "too_short": len(generated) - len(ai_windows),
            "pooled": _measure(ai_windows, global_profile),
            "by_genre": {k: _measure(v, global_profile) for k, v in by_genre.items()},
        },
        "limitations": [
            "命中表示片段有待复核信号，不能据此判定作者或准确率。",
            "逐书留出，龙族全系列和对照文本均不进入混合基线。同题材不足三份时不评。",
            "历史生成按库内来源筛选，项目与题材分布不平衡。没有使用大纲和说话人标注。",
        ],
    }
