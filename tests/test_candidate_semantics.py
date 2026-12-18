"""候选剧情评分的可解释契约。"""

from app.generation.candidate_semantics import audit_selected_candidate, evaluate_candidate


def test_outline_coverage_and_progress_lower_plot_penalty():
    result = evaluate_candidate(
        "她终于打开旧门，拿到钥匙，决定去找父亲。",
        outline=["她打开旧门，拿到钥匙，决定去找父亲"],
        chapter=1,
    )

    assert result["outline_coverage"] is not None
    assert result["outline_coverage"] > 0.35
    assert result["progress_hits"]
    assert result["score"] < 0.5


def test_repeated_prior_without_new_action_is_penalized():
    result = evaluate_candidate(
        "他站在门口，看着窗外的雨。",
        outline=["他离开房间，去追上她"],
        chapter=1,
        prior_texts=["他站在门口，看着窗外的雨。"],
    )

    assert result["repetition_ratio"] > 0
    assert result["progress_density"] == 0
    assert result["score"] > 0.2


def test_runtime_context_is_reported_without_model_call():
    result = evaluate_candidate(
        "她拿起钥匙，走出房间。",
        outline=["她拿起钥匙，走出房间"],
        chapter=1,
        runtime_context={
            "characters": [],
            "scene": {},
            "story_cards": [],
        },
    )

    assert result["runtime_status"] == "pass"
    assert result["runtime_reasons"] == []


def test_final_audit_detects_outline_drift_after_repair():
    selected = {
        "enabled": True,
        "selected_rank": 1,
        "candidates": [{
            "rank": 1,
            "semantic": {"score": 0.02, "outline_coverage": 0.9},
        }],
    }
    result = audit_selected_candidate(
        "她回到屋里，继续等雨停。",
        selected,
        outline=["她打开旧门，拿到钥匙，决定去找父亲"],
        chapter=1,
        prior_texts=[],
        runtime_context={"characters": [], "scene": {}, "story_cards": []},
    )

    assert result["status"] == "drifted"
    assert any("覆盖率" in reason for reason in result["reasons"])


def test_final_audit_marks_stable_when_repair_preserves_progress():
    selected = {
        "enabled": True,
        "selected_rank": 1,
        "candidates": [{
            "rank": 1,
            "semantic": {"score": 0.2, "outline_coverage": 0.7},
        }],
    }
    result = audit_selected_candidate(
        "她打开旧门，拿到钥匙，决定去找父亲。",
        selected,
        outline=["她打开旧门，拿到钥匙，决定去找父亲"],
        chapter=1,
        runtime_context={"characters": [], "scene": {}, "story_cards": []},
    )

    assert result["status"] == "improved"


def test_semantic_score_reuses_structure_beat_coverage_when_available():
    result = evaluate_candidate(
        "她打开旧门；拿到钥匙；决定去找父亲。",
        outline=["她打开旧门；拿到钥匙；决定去找父亲"],
        chapter=1,
        runtime_context={"characters": [], "scene": {}, "story_cards": []},
    )

    assert result["structure_status"] == "checked"
    assert result["structure_basis"] in {"beat_units", "fallback_term_coverage"}
    assert result["outline_coverage"] >= 0.34
