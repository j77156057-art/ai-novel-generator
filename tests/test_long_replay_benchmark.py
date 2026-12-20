import json

import pytest

from scripts.long_replay_benchmark import judge_score, chapter_prompt, SEED


def test_judge_score_accepts_bounded_json_and_rejects_out_of_range():
    raw = json.dumps({
        "stagnation": 1, "ooc": 0, "dialogue_repetition": 2,
        "state_drift": 0, "style_drift": 1,
        "advance": "钥匙转移到林澜手中", "evidence": [1], "reason": "有可核实变化",
    }, ensure_ascii=False)
    assert judge_score(raw)["advance"].startswith("钥匙")
    bad = json.loads(raw)
    bad["ooc"] = 6
    with pytest.raises(ValueError):
        judge_score(json.dumps(bad, ensure_ascii=False))


def test_chapter_prompt_keeps_recent_context_bounded():
    rows = [{"chapter": n, "text": "上一章正文" * 1000} for n in range(1, 6)]
    prompt = json.loads(chapter_prompt(6, rows, {"facts": [], "open_threads": []}, SEED))
    assert [row["chapter"] for row in prompt["recent_chapters"]] == [3, 4, 5]
    assert all(len(row["text"]) <= 2200 for row in prompt["recent_chapters"])
