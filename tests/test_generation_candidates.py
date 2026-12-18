"""多候选正文排序的纯函数契约。"""

from app.generation.candidate import rank_candidates, score_candidate
from app.style.scene_profiles import build_scene_profiles


def _text(marker: str, tail: str = "他没有回答，只把杯子推过去。她看了他一眼，转身收拾桌面。") -> str:
    return (f"{marker}。{tail}\n" * 18).strip()


def test_rank_candidates_prefers_candidate_inside_length_and_style_budget():
    references = [
        _text("他们在厨房吃饭"),
        _text("风从窗外进来"),
        _text("桌上的纸动了一下"),
    ]
    artifact = build_scene_profiles(references, unit_chars=500, min_units=3)
    profile = artifact["profiles"]["general"]
    good = _text("他们在厨房吃饭")
    too_short = "他看着她。"

    selected, ranked = rank_candidates(
        [too_short, good], profile=profile, baseline_chars=500,
    )

    assert selected is not None
    assert selected.text == good
    assert len(ranked) == 2
    assert ranked[-1].reject.startswith("字数不足")


def test_rank_candidates_keeps_least_bad_draft_when_all_fail_length_gate():
    selected, ranked = rank_candidates(
        ["他看着她。", "他转身离开。"], profile=None, baseline_chars=1000,
    )

    assert selected is not None
    assert selected is ranked[0]
    assert not selected.ok
    assert all(item.reject for item in ranked)


def test_score_candidate_exposes_calibration_without_rejecting_scene_variation():
    references = [
        _text("他们在厨房吃饭"),
        _text("风从窗外进来"),
        _text("桌上的纸动了一下"),
    ]
    profile = build_scene_profiles(references, unit_chars=500, min_units=3)["profiles"]["general"]

    result = score_candidate(
        _text("他们在厨房吃饭"), profile=profile, baseline_chars=500,
    )

    assert result.ok
    assert result.form.get("calibration", {}).get("status") == "calibrated"
    assert result.score >= 0
