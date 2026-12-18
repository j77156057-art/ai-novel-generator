"""生成稿相对参考语料的文风校准。"""

from app.ai_detection.calibration import aggregate_calibration, build_baseline, calibrate_features
from app.ai_detection.engine import detect


def _profile():
    rows = [
        {"sentence_mean": 20.0, "dialogue_ratio": 0.22, "simile_per_k": 1.0},
        {"sentence_mean": 22.0, "dialogue_ratio": 0.25, "simile_per_k": 1.2},
        {"sentence_mean": 24.0, "dialogue_ratio": 0.28, "simile_per_k": 1.4},
        {"sentence_mean": 23.0, "dialogue_ratio": 0.26, "simile_per_k": 1.1},
    ]
    return build_baseline(rows)


def test_calibration_reports_direction_and_actionable_suggestion():
    result = calibrate_features(
        {"sentence_mean": 10.0, "dialogue_ratio": 0.45, "simile_per_k": 1.2},
        _profile(),
    )

    assert result["status"] == "calibrated"
    assert result["metrics"]["sentence_mean"]["direction"] == "low"
    assert result["metrics"]["dialogue_ratio"]["direction"] == "high"
    assert result["suggestions"]
    assert result["drift_score"] > 0


def test_calibration_does_not_judge_tiny_reference_corpus():
    profile = build_baseline([{"sentence_mean": 20.0}, {"sentence_mean": 22.0}])
    result = calibrate_features({"sentence_mean": 8.0}, profile)

    assert result["status"] == "baseline_unknown"
    assert result["metrics"] == {}
    assert result["drift_score"] is None


def test_detector_exposes_calibration_without_changing_findings_contract():
    references = [
        "他走到窗边，停了一会儿。她问他要不要喝水。\n" * 10,
        "雨落在屋檐上。他把信收进抽屉，转身看她。\n" * 10,
        "她没有回答，只把杯子推过去。门外有人敲了三下。\n" * 10,
    ]
    result = detect("他走到门边。她问：‘你还好吗？’", reference_texts=references)

    assert "findings" in result
    assert result["calibration"]["status"] in {"calibrated", "baseline_unknown"}
    assert "suggestions" in result["calibration"]


def test_aggregate_calibration_requires_a_persistent_direction():
    reports = [
        {"status": "calibrated", "metrics": {"dialogue_ratio": {
            "label": "对白比例", "current": 0.1, "median": 0.25,
            "direction": "low", "severity": "high",
        }}},
        {"status": "calibrated", "metrics": {"dialogue_ratio": {
            "label": "对白比例", "current": 0.12, "median": 0.25,
            "direction": "low", "severity": "review",
        }}},
        {"status": "calibrated", "metrics": {"dialogue_ratio": {
            "label": "对白比例", "current": 0.11, "median": 0.25,
            "direction": "low", "severity": "high",
        }}},
    ]

    result = aggregate_calibration(reports)

    assert result["status"] == "drifting"
    metric = result["metrics"]["dialogue_ratio"]
    assert metric["direction"] == "low"
    assert metric["persistence"] == 1.0
    assert result["suggestions"]


def test_aggregate_calibration_keeps_scene_variation_stable():
    reports = [
        {"status": "calibrated", "metrics": {"sentence_mean": {
            "label": "句子长度", "current": 20, "median": 20, "direction": "within",
        }}},
        {"status": "calibrated", "metrics": {"sentence_mean": {
            "label": "句子长度", "current": 18, "median": 20, "direction": "low",
        }}},
        {"status": "calibrated", "metrics": {"sentence_mean": {
            "label": "句子长度", "current": 23, "median": 20, "direction": "high",
        }}},
    ]

    result = aggregate_calibration(reports)

    assert result["status"] == "stable"
    assert result["suggestions"] == []
