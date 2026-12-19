"""Offline contract for the paired real-model experiment."""
import json

import pytest

from app.config import settings
from scripts import plot_progress_benchmark as bench


def score(points=4, **changes):
    return dict({"progress": points, "character": 4, "repetition": 4, "reason": "行动有代价",
                 "evidence": 1, "violation": 0}, **changes)


@pytest.mark.parametrize("change", [
    {"evidence": 2}, {"violation": -1}, {"evidence": True}, {"progress": 6},
    {"character": 2.5}, {"repetition": False}, {"reason": " "},
])
def test_invalid_score_or_reference_rejected(change):
    candidates = {"A": {1: "甲文"}, "B": {1: "乙文", 2: "乙文第二句"}}
    with pytest.raises(ValueError):
        bench.parse(json.dumps({"A": score(**change), "B": score()}), candidates)


def test_uses_real_fixed_hints_without_project_database(monkeypatch):
    monkeypatch.setattr(settings, "plot_progress_enabled", True)
    monkeypatch.setattr(settings, "progress_ledger_enabled", True)
    for case in bench.CASES:
        hints = bench.fixed_hints(case)
        assert not hints["baseline"]
        assert "前三章" in hints["ordinary"]
        assert "连续2次" in hints["escalated"]
        for mode in ("ordinary", "escalated"):
            assert "分线承接" in hints[mode]
            assert case["history"][-1] in hints[mode]


def test_blind_orders_are_really_swapped_and_disagreement_is_not_a_win(tmp_path, monkeypatch):
    outputs = {"plain": {"text": "甲文。"}, "strong": {"text": "乙文。"}}
    data = {"cases": [{"id": "one"}], "pairs": [{"case": "one", "repeat": 1, "outputs": outputs}]}
    seen = []

    def always_picks_first(model, system, prompt, temperature):
        assert "strong" not in prompt and "plain" not in prompt
        candidates = json.loads(prompt)["candidates"]
        seen.append(tuple(parts["1"] for parts in candidates.values()))
        return json.dumps({"A": score(5), "B": score(2)}), {}

    monkeypatch.setattr(bench, "chat", always_picks_first)
    bench.review(data, tmp_path, 1)
    bench.review(data, tmp_path, 1)
    assert sorted(seen) == sorted([("甲文。", "乙文。"), ("乙文。", "甲文。")])
    summary = bench.summarize(data, tmp_path)["plain vs strong"]
    assert summary["outcomes"] == {"uncertain": 1}
    assert summary["metrics"]["plain"]["stalled"]["disagree"] == 1
    assert summary["metrics"]["plain"]["stalled"]["both"] == 0
    outputs["plain"]["text"] = "改稿。"
    with pytest.raises(ValueError):
        bench.summarize(data, tmp_path)


def test_hard_violation_loses_and_missing_review_does_not_count_as_tie():
    modes = ("plain", "strong")
    scores = {"plain": score(2), "strong": score(5, violation="明说了欠债")}
    assert bench.compare(modes, [scores, scores]) == "plain"
    assert bench.compare(modes, [scores, None]) == "invalid"
