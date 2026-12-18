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


def test_structure_blocking_is_visible_in_score_and_final_audit():
    outline = [
        "沈序在停电后的旧档案室找到失踪案关键记录，顾遥赶来阻止他继续调查；"
        "他保存录音证据并决定把记录交给记者，同时让顾遥离开现场。",
    ]
    text = "沈序在档案室找到了失踪案记录，决定把证据交给记者。"
    runtime = {"characters": [], "scene": {}, "story_cards": []}
    initial = evaluate_candidate(
        text, outline=outline, chapter=1, runtime_context=runtime,
    )

    assert initial["structure_blocking"] is True
    assert "beat_fallback_low" in initial["structure_blocking_reasons"]
    assert initial["score"] > (1.0 - initial["outline_coverage"]) * 0.45

    selection = {
        "enabled": True,
        "selected_rank": 1,
        "candidates": [{"semantic": {
            "score": initial["score"],
            "outline_coverage": initial["outline_coverage"],
        }}],
    }
    final = audit_selected_candidate(
        text, selection, outline=outline, chapter=1,
        runtime_context=runtime,
    )
    assert final["status"] == "needs_review"
    assert final["drift_reasons"] == []
    assert "终稿章纲结构检查仍未通过" in final["reasons"]


def test_runtime_issue_only_counts_as_drift_when_introduced_by_revision():
    context = {"characters": [], "scene": {}, "story_cards": []}
    repeated = "“别忘了带钥匙。”"
    args = dict(runtime_context=context, runtime_prior=[repeated], prior_texts=["她还没走。"])
    original = evaluate_candidate("她打开门。", **args)
    selection = {"enabled": True, "candidates": [{"semantic": original}]}
    changed = audit_selected_candidate(repeated, selection, **args)
    assert changed["status"] == "drifted"
    assert changed["review_reasons"] == ["发现重复对白"]
    selection["candidates"][0]["semantic"] = changed["final_semantic"]
    unchanged = audit_selected_candidate(repeated, selection, **args)
    assert unchanged["status"] == "needs_review"
    assert not unchanged["drift_reasons"]


def test_failed_check_and_missing_baseline_cannot_report_stability():
    text = "他打开门。"
    selection = {"enabled": True, "candidates": []}
    assert audit_selected_candidate(text, selection)["status"] == "unavailable"
    selection["candidates"].append({"semantic": evaluate_candidate(text)})
    result = audit_selected_candidate(
        text, selection, outline=["他打开门"], chapter=1,
        structure_checker=lambda _: {"status": "error"},
    )
    assert result["status"] == "unavailable"
    assert not result["drift_reasons"]


def test_new_structure_issue_counts_even_without_a_large_score_change():
    text = "他打开门。"
    args = dict(outline=["他打开门"], chapter=1)
    initial = evaluate_candidate(text, **args)
    assert initial["structure_blocking"] is False
    result = audit_selected_candidate(
        text, {"enabled": True, "candidates": [{"semantic": initial}]}, **args,
        structure_checker=lambda _: {
            "blocking": True, "blocking_reasons": ["gender_mismatch"],
            "beat": {"status": "checked", "coverage": initial["outline_coverage"]},
        },
    )
    assert result["status"] == "drifted"
    assert result["final_score"] - initial["score"] < 0.20
    assert result["final_semantic"]["structure_blocking_reasons"] == ["gender_mismatch"]
