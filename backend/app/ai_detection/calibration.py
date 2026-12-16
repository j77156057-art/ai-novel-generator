"""按参考语料建立稳健分布，避免把独特人类文风当作 AI 味。"""
from __future__ import annotations

import statistics


def _mad(values: list[float]) -> float:
    if not values:
        return 1.0
    median = statistics.median(values)
    mad = statistics.median([abs(v - median) for v in values])
    return max(0.0001, float(mad))


def build_baseline(rows: list[dict], *, labels: list[str] | None = None) -> dict:
    labels = labels or ["reference"] * len(rows)
    features = sorted({key for row in rows for key, value in row.items() if isinstance(value, (int, float))})
    out = {"sample_count": len(rows), "labels": labels[:len(rows)], "features": {}}
    for key in features:
        values = [float(row[key]) for row in rows if isinstance(row.get(key), (int, float))]
        if not values:
            continue
        out["features"][key] = {"median": round(statistics.median(values), 6), "mad": round(_mad(values), 6), "q1": round(statistics.quantiles(values, n=4, method="inclusive")[0], 6) if len(values) >= 2 else values[0], "q3": round(statistics.quantiles(values, n=4, method="inclusive")[2], 6) if len(values) >= 2 else values[0], "min": min(values), "max": max(values)}
    return out


def robust_z(value: float, profile: dict | None, key: str) -> float:
    item = ((profile or {}).get("features") or {}).get(key) or {}
    return round((float(value) - float(item.get("median", 0))) / (1.4826 * max(0.0001, float(item.get("mad", 1)))), 4)
