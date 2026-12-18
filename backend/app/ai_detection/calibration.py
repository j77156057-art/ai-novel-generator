"""按参考语料建立稳健分布，避免把独特人类文风当作 AI 味。"""
from __future__ import annotations

import statistics


# These are deliberately conservative.  A value outside a reference band is a
# calibration signal, not a verdict that the prose is bad.  The direction is
# only used to phrase a useful next-draft suggestion.
CALIBRATION_RULES: dict[str, dict[str, str]] = {
    "sentence_mean": {"label": "句子长度", "low": "把同一动作、神态和结果合并成完整句", "high": "在长句之间插入短动作或反应句"},
    "sentence_cv": {"label": "句长变化", "low": "增加长短句的切换，避免句子等长", "high": "收紧过度跳跃的句长，保留清晰的节奏层次"},
    "short_sentence_ratio": {"label": "短句比例", "low": "保留关键停顿和反应短句", "high": "合并连续碎句，让动作和后果落在同一句里"},
    "long_sentence_ratio": {"label": "长句比例", "low": "把重要铺陈和因果展开成完整句", "high": "长句后补短反应，避免整段句式拥挤"},
    "dialogue_ratio": {"label": "对白比例", "low": "让人物用一轮来回的对白推进信息", "high": "把重复解释改成动作、神态或环境反应"},
    "simile_per_k": {"label": "比喻密度", "low": "只保留能被现场物件验证的比喻", "high": "删掉无法由场景验证的比喻，避免连续比喻"},
    "abstract_per_k": {"label": "抽象词密度", "low": "保留必要的概念词并让它落到具体后果", "high": "把抽象判断改成可见的物件、动作或声音"},
    "modifier_per_k": {"label": "修饰词密度", "low": "给关键质感保留一个准确修饰词", "high": "删掉相邻的同义修饰词，只留最准确的一个"},
    "emotion_per_k": {"label": "情绪直陈密度", "low": "用一个身体反应或选择承载情绪", "high": "减少情绪标签，改用动作和代价表达"},
    "template_per_k": {"label": "模板化措辞密度", "low": "不为凑规则额外添加套话", "high": "删掉总结腔和转场套话，让因果由场景发生"},
    "stagnation_score": {"label": "场景停滞分数", "low": "保持当前推进方式", "high": "本段结尾必须留下状态、关系、代价或新信息变化"},
}


def _numeric(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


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


def calibrate_features(
    current: dict,
    profile: dict | None,
    *,
    keys: tuple[str, ...] | None = None,
    min_samples: int = 3,
) -> dict:
    """Compare generated features with a reference distribution.

    This is intentionally separate from the AI-flavor detector.  It answers
    ``how did this draft move relative to the chosen corpus?`` and never claims
    authorship or makes a pass/fail decision.  With too few reference samples
    it returns ``baseline_unknown`` so a tiny corpus cannot manufacture a
    confident style correction.
    """
    sample_count = int((profile or {}).get("sample_count") or 0)
    if not isinstance(profile, dict) or sample_count < min_samples:
        return {
            "status": "baseline_unknown",
            "sample_count": sample_count,
            "metrics": {},
            "suggestions": [],
            "drift_score": None,
        }

    available = (profile.get("features") or {})
    wanted = keys or tuple(CALIBRATION_RULES)
    metrics: dict[str, dict] = {}
    suggestions: list[str] = []
    severities: list[float] = []
    for key in wanted:
        rule = CALIBRATION_RULES.get(key)
        item = available.get(key) or {}
        value = current.get(key)
        if (
            not rule
            or not _numeric(value)
            or not _numeric(item.get("median"))
            or int(item.get("count") or 0) < min_samples
        ):
            continue
        median = float(item["median"])
        q1 = float(item.get("q1", median))
        q3 = float(item.get("q3", median))
        p05 = float(item.get("p05", q1))
        p95 = float(item.get("p95", q3))
        value = float(value)
        if value < q1:
            direction = "low"
            distance = (q1 - value) / max(abs(q1 - p05), 1e-6)
        elif value > q3:
            direction = "high"
            distance = (value - q3) / max(abs(p95 - q3), 1e-6)
        else:
            direction = "within"
            distance = 0.0
        distance = max(0.0, round(float(distance), 4))
        severity = "high" if direction != "within" and (
            value < p05 or value > p95 or distance >= 1.5
        ) else ("review" if direction != "within" else "within")
        metrics[key] = {
            "label": rule["label"],
            "current": round(value, 6),
            "median": round(median, 6),
            "q1": round(q1, 6),
            "q3": round(q3, 6),
            "p05": round(p05, 6),
            "p95": round(p95, 6),
            "direction": direction,
            "severity": severity,
            "distance": distance,
        }
        if direction != "within":
            severities.append(min(1.0, 0.35 if severity == "review" else 0.8 + min(distance, 1.0) * 0.2))
            suggestion = rule[direction]
            if suggestion not in suggestions:
                suggestions.append(suggestion)

    if not metrics:
        return {
            "status": "baseline_unknown",
            "sample_count": sample_count,
            "metrics": {},
            "suggestions": [],
            "drift_score": None,
        }
    drift = round(statistics.fmean(severities), 4) if severities else 0.0
    return {
        "status": "calibrated",
        "sample_count": sample_count,
        "metrics": metrics,
        "suggestions": suggestions[:6],
        "drift_score": drift,
        "disclaimer": "偏差表示相对参考分布的写法变化，不等同于文本质量或来源鉴定。",
    }


def aggregate_calibration(
    reports: list[dict],
    *,
    min_reports: int = 3,
    persistence: float = 0.67,
) -> dict:
    """Turn per-segment calibration reports into a sustained drift signal.

    One chapter can intentionally use an unusual rhythm.  A trend is emitted
    only when the same direction appears in a clear majority of recent,
    calibrated reports.  This keeps the feedback loop from flattening scene
    variety while still catching a model that keeps repeating the same habit.
    """
    usable = [
        item for item in reports
        if isinstance(item, dict) and item.get("status") == "calibrated"
    ]
    if len(usable) < min_reports:
        return {
            "status": "trend_unknown",
            "sample_count": len(usable),
            "metrics": {},
            "suggestions": [],
        }

    by_key: dict[str, list[dict]] = {}
    for report in usable:
        for key, metric in (report.get("metrics") or {}).items():
            if isinstance(metric, dict) and metric.get("direction") in {"low", "high", "within"}:
                by_key.setdefault(str(key), []).append(metric)

    trend_metrics: dict[str, dict] = {}
    suggestions: list[str] = []
    for key, values in by_key.items():
        if len(values) < min_reports:
            continue
        counts = {
            direction: sum(1 for item in values if item.get("direction") == direction)
            for direction in ("low", "high", "within")
        }
        direction = max(counts, key=counts.get)
        ratio = counts[direction] / len(values)
        current_values = [float(item["current"]) for item in values if _numeric(item.get("current"))]
        medians = [float(item["median"]) for item in values if _numeric(item.get("median"))]
        rule = CALIBRATION_RULES.get(key) or {}
        drifting = direction != "within" and ratio >= persistence
        severity = "high" if drifting and ratio >= 0.8 else ("review" if drifting else "within")
        suggestion = rule.get(direction, "") if drifting else ""
        trend_metrics[key] = {
            "label": rule.get("label") or values[0].get("label") or key,
            "direction": direction,
            "severity": severity,
            "samples": len(values),
            "persistence": round(ratio, 4),
            "current_mean": round(statistics.fmean(current_values), 6) if current_values else None,
            "reference_median": round(statistics.fmean(medians), 6) if medians else None,
            "suggestion": suggestion,
        }
        if suggestion and suggestion not in suggestions:
            suggestions.append(suggestion)

    drifting = [item for item in trend_metrics.values() if item["severity"] in {"review", "high"}]
    return {
        "status": "drifting" if drifting else "stable",
        "sample_count": len(usable),
        "metrics": trend_metrics,
        "suggestions": suggestions[:6],
        "drift_dimensions": [item["label"] for item in drifting[:6]],
        "disclaimer": "连续偏差才会进入趋势提示，单段异常不会被自动放大。",
    }
