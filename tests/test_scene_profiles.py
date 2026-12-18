"""场景条件化文风档案的纯函数回归。"""

from app.ai_detection.engine import detect
from app.style.scene_profiles import build_scene_profiles, calibrate_scene, classify_scene


def _scene_text(marker: str, tail: str = "他没有回答，只把杯子推过去。她看了他一眼，转身收拾桌面。") -> str:
    return (f"{marker}。{tail}\n" * 18).strip()


def test_classify_scene_keeps_evidence_and_uses_general_for_weak_signal():
    reunion = classify_scene("多年不见的人站在车站，他终于认出了她。")
    general = classify_scene("风从窗缝里进来，桌上的纸动了一下。")

    assert reunion["scene"] == "重逢"
    assert reunion["evidence"]
    assert general["scene"] == "general"


def test_scene_profiles_build_specialized_and_general_baselines():
    artifact = build_scene_profiles(
        [_scene_text("多年不见，他回来了"), _scene_text("他们在厨房吃饭")],
        unit_chars=100,
        min_units=3,
    )

    assert artifact["version"] == "scene-style-v1"
    assert "general" in artifact["profiles"]
    assert "重逢" in artifact["profiles"]
    assert artifact["unit_count"] >= 3


def test_calibrate_scene_falls_back_when_specialized_profile_is_too_small():
    artifact = build_scene_profiles(
        [
            _scene_text("多年不见，他回来了"),
            _scene_text("风从窗外进来"),
            _scene_text("桌上的纸动了一下"),
        ],
        unit_chars=500,
        min_units=3,
    )
    result = calibrate_scene("多年不见，他终于认出了她。", artifact)

    assert result["scene"] == "general"
    assert result["fallback"] is True
    assert result["status"] == "calibrated"


def test_detector_exposes_scene_calibration_without_changing_global_report():
    refs = [_scene_text("多年不见，他回来了"), _scene_text("他们在车站告别")]
    result = detect(
        "多年不见，他回来了。她站在车站，没有先开口。",
        reference_texts=refs,
        scene_hint="多年不见的两个人在车站重逢",
    )

    assert "findings" in result
    assert result["scene_calibration"] is not None
    assert result["scene_calibration"]["scene"] in {"重逢", "general"}
