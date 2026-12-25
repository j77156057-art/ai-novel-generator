"""隐性 AI 味检测引擎的纯函数回归测试。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.ai_detection.calibration import build_baseline, robust_z  # noqa: E402
from app.ai_detection.engine import detect  # noqa: E402
from app.ai_detection.features import analyze_outline, extract  # noqa: E402
from app.ai_detection.report import build_corpus_report  # noqa: E402


def test_features_capture_hidden_ai_signals_with_evidence():
    text = "\n".join([
        "他显然非常紧张，情绪复杂，内心充满了孤独和希望。",
        "这一刻，命运仿佛被重新书写，意义也变得更加深刻。",
        "她说：“我们必须面对这个问题，因为这就是我们的选择。”",
        "他回答：“我们必须面对这个问题，因为这就是我们的选择。”",
    ])
    features = extract(text)
    assert features["template_per_k"] > 0
    assert features["abstract_per_k"] > 0
    assert features["simile_per_k"] > 0
    assert features["speaker_similarity"] > 0
    assert features["simile_examples"]


def test_baseline_uses_robust_median_and_mad():
    profile = build_baseline([{"simile_per_k": 1.0}, {"simile_per_k": 1.2}, {"simile_per_k": 1.1}])
    assert profile["sample_count"] == 3
    assert profile["features"]["simile_per_k"]["median"] == 1.1
    assert robust_z(1.1, profile, "simile_per_k") == 0.0


def test_outline_detects_location_only_stagnation_and_missing_payoff():
    rows = [
        {"location": "咖啡馆", "goal": "查证", "conflict": "被阻拦", "decision": "留下", "consequence": "拿到名单", "hook": "名单缺一页"},
        {"location": "咖啡馆", "goal": "", "conflict": "", "decision": "", "consequence": "", "hook": "继续等待"},
        {"location": "咖啡馆", "goal": "", "conflict": "", "decision": "", "consequence": "", "hook": "再问一次"},
    ]
    report = analyze_outline(rows)
    assert report["location_only_units"] >= 1
    assert report["payoff_count"] == 0
    assert report["evidence"]


def test_engine_is_shadow_by_default_and_separates_suggestions_from_verdict():
    refs = ["他走到窗边，拉开窗帘。她没有说话，只把杯子推过去。" * 4]
    result = detect(
        "显然，命运仿佛被重新书写。这一刻意义更加深刻。" * 4,
        reference_texts=refs,
        outline=[{"location": "房间", "hook": "门外有声音"}],
    )
    assert result["mode"] == "shadow"
    assert result["status"] == "shadow"
    assert result["engine"] == "implicit-ai-flavor-v1"
    assert isinstance(result["findings"], list)
    assert result["disclaimer"]
    assert all(item["suggestion"] for item in result["findings"])
    json.dumps(result, ensure_ascii=False)


def test_engine_does_not_treat_two_reference_books_as_stable_z_score_baseline():
    result = detect(
        "他走到窗边，拉开窗帘。" * 10,
        reference_texts=["她把杯子放下。" * 10, "他把门关上。" * 10],
    )
    assert result["baseline"]["sample_count"] == 2
    assert all(item["score"] < 0.35 for item in result["findings"] if item["feature"])


def test_corpus_report_preserves_book_mapping_and_reference_selection():
    report = build_corpus_report([
        {"id": 1, "title": "参考言情", "genre": "言情", "reference": True, "reference_group": "romance", "text": "他递给她一杯水。" * 20},
        {"id": 2, "title": "参考龙族", "genre": "奇幻", "reference": True, "reference_group": "dragon", "text": "显然，命运仿佛被重新书写。" * 20},
        {"id": 3, "title": "生成样本", "genre": "实验", "reference": False, "text": "显然，命运仿佛被重新书写。" * 20},
    ])
    assert report["book_count"] == 3
    assert report["reference_selection"] == ["参考言情", "参考龙族"]
    assert set(report["reference_group_baselines"]) == {"romance", "dragon"}
    assert {book["title"] for book in report["books"]} == {"参考言情", "参考龙族", "生成样本"}
    json.dumps(report, ensure_ascii=False)


def test_status_follows_mode_and_shadow_is_the_default():
    """A10：`detect()` 的 `status` 跟随 `mode`；缺省 `shadow` 逐字节不变。"""
    text = "他显然非常紧张，情绪复杂，内心充满了孤独和希望。\n这一刻，命运仿佛被重新书写。"
    default = detect(text)
    shadow = detect(text, mode="shadow")
    assert default["status"] == "shadow"
    assert default["mode"] == "shadow"
    # 缺省路径与显式 shadow 完全相同（零回归基线）
    assert json.dumps(default, ensure_ascii=False, sort_keys=True) == \
        json.dumps(shadow, ensure_ascii=False, sort_keys=True)
    for mode in ("report", "rewrite"):
        got = detect(text, mode=mode)
        assert got["status"] == mode
        assert got["mode"] == mode
        # 除 mode/status 外其余字段与 shadow 相同
        rest_got = {k: v for k, v in got.items() if k not in ("mode", "status")}
        rest_shadow = {k: v for k, v in shadow.items() if k not in ("mode", "status")}
        assert rest_got == rest_shadow
