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


def test_rank_candidates_can_use_plot_signal_after_style_score():
    from app.generation.candidate import rank_candidates

    stalled = "他站在门口，看着窗外的雨。" * 30
    advancing = "她打开旧门，拿到钥匙，决定去找父亲。" * 30
    selected, ranked = rank_candidates(
        [stalled, advancing],
        profile=None,
        baseline_chars=len(advancing),
        semantic_context={
            "outline": ["她打开旧门，拿到钥匙，决定去找父亲"],
            "chapter": 1,
            "prior_texts": [stalled],
            "runtime_context": {"characters": [], "scene": {}, "story_cards": []},
        },
    )

    assert selected is not None
    assert selected.text == advancing
    assert ranked[0].form["semantic"]["progress_hits"]


def test_equal_score_is_independent_of_generation_order_and_records_why():
    from itertools import permutations

    texts = ["她把猫抱了起来。", "她把猫送了回去。", "橘猫还在她怀里。"]
    seen = set()
    for pool in permutations(texts):
        best, _ = rank_candidates(pool, profile=None)
        seen.add(best.text)
        assert best.form["first_pass_tie"] == {
            "picked": pool.index(best.text) + 1, "sources": [1, 2, 3], "basis": "stable",
        }
    assert len(seen) == 1
    for pool in (texts, texts[::-1]):
        best, _ = rank_candidates(pool, profile=None,
                                  finish_reasons=["stop" if t == texts[1] else "length" for t in pool])
        assert best.text == texts[1]
        assert best.form["first_pass_tie"]["basis"] == "complete"


def test_questions_movement_and_intent_are_not_completed_beats():
    from app.generation.candidate_semantics import evaluate_candidate

    result = evaluate_candidate("她转身：“你拿到押金了吗？”他还没拿到，准备交给别人。")
    assert result["progress_hits"] == []
    assert evaluate_candidate("她转身把钥匙交给店主。")["progress_hits"] == ["交给"]
    assert evaluate_candidate("她说：“要是拿到钥匙，我就交给店主。”")["progress_hits"] == []
    assert evaluate_candidate("这回主要是发现了钥匙上的划痕。")["progress_hits"] == ["发现"]


def test_public_selection_preview_omits_draft_excerpts_and_rejects_stale_or_invalid_rows():
    import json

    from app.ai_detection.plot_progress import digest
    from app.models import Generation
    from app.routers.generation import _to_generation_out

    gen = Generation(project_id=1, segment_no=1, text="终稿改成了清晨。")
    quote = "旧稿里的晚霞。"
    report = dict(enabled=True, version=digest(gen.text), pool_size=2, selected_rank=1,
                  selected_source_index=2, candidates=[dict(source_index=2), dict(source_index=1)],
                  literary_adjudication=dict(status="checked", blind=True, scores=[
                      dict(source_index=1, score=2, axes={"留白": 2}, quotes=[quote], reason="仅初稿可见"),
                  ]))
    gen.quality_json = json.dumps(dict(candidate_selection=report))
    full = _to_generation_out(gen)["quality"]["candidate_selection"]
    assert full["literary_adjudication"]["scores"][0]["quotes"] == [quote]
    preview = _to_generation_out(gen, preview=4)
    assert preview["quality"]["candidate_selection"]["literary_adjudication"]["blind"]
    assert quote not in str(preview) and "仅初稿可见" not in str(preview)
    report["candidates"][1]["source_index"] = 2
    gen.quality_json = json.dumps(dict(candidate_selection=report))
    assert "candidate_selection" not in _to_generation_out(gen)["quality"]
