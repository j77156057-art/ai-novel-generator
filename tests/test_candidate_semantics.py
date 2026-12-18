"""候选剧情评分的可解释契约。"""

from app.generation.candidate_semantics import evaluate_candidate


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
