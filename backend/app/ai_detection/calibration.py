"""按参考语料建立稳健分布，避免把独特人类文风当作 AI 味。"""
from __future__ import annotations

import statistics


def _mad(values: list[float]) -> float:
    if not values:
        return 1.0
    median = statistics.median(values)
    mad = statistics.median([abs(v - median) for v in values])
    return float(mad)


def build_baseline(rows: list[dict], *, labels: list[str] | None = None) -> dict:
    labels = labels or ["reference"] * len(rows)
    features = sorted({key for row in rows for key, value in row.items() if isinstance(value, (int, float))})
    out = {"sample_count": len(rows), "labels": labels[:len(rows)], "features": {}}
    for key in features:
        values = [float(row[key]) for row in rows if isinstance(row.get(key), (int, float))]
        if not values:
            continue
        quartiles = (statistics.quantiles(values, n=4, method="inclusive")
                     if len(values) >= 2 else values * 3)
        tails = (statistics.quantiles(values, n=20, method="inclusive")
                 if len(values) >= 2 else values)
        out["features"][key] = {
            "count": len(values), "median": round(statistics.median(values), 6),
            "mad": round(_mad(values), 6),
            "q1": round(quartiles[0], 6), "q3": round(quartiles[2], 6),
            "min": min(values), "max": max(values),
            "p05": round(tails[0], 6), "p95": round(tails[-1], 6),
        }
    return out


def robust_z(value: float, profile: dict | None, key: str) -> float:
    item = ((profile or {}).get("features") or {}).get(key) or {}
    if not item or item.get("count", (profile or {}).get("sample_count", 0)) < 3:
        return 0.0
    # 稀疏计数常有一半以上为零。不能用一个极小的除数把一次命中放大。
    scale = max(1.4826 * item.get("mad", 0), (item.get("q3", 0) - item.get("q1", 0)) / 1.349)
    if scale <= 0.00015:
        return 0.0
    return round((float(value) - item["median"]) / scale, 4)
