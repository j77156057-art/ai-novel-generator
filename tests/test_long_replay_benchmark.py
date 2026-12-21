import json

import pytest

from scripts import long_replay_benchmark as bench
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


def test_run_resumes_saved_chapter_and_review_without_recalling_model(tmp_path, monkeypatch):
    state = {"facts": list(SEED["facts"]), "open_threads": list(SEED["open_threads"]), "history": []}
    prompt = chapter_prompt(1, [], state, SEED)
    text = "沈砚把记录仪放回桌面，林澜没有接话。"
    (tmp_path / "chapter-001.json").write_text(json.dumps({
        "chapter": 1, "signature": bench.fingerprint([bench.WRITER, prompt, 0.72]),
        "text": text, "usage": {},
    }, ensure_ascii=False), encoding="utf-8")
    review_prompt_signature = bench.fingerprint([bench.JUDGE, bench.JUDGE_SYSTEM, text, [], state])
    scores = {"stagnation": 1, "ooc": 0, "dialogue_repetition": 0, "state_drift": 0,
              "style_drift": 0, "advance": "记录仪被放回桌面", "evidence": [1], "reason": "有动作变化"}
    (tmp_path / "review-001.json").write_text(json.dumps({
        "chapter": 1, "signature": review_prompt_signature, "usage": {},
        "raw": json.dumps(scores, ensure_ascii=False), "scores": scores,
    }, ensure_ascii=False), encoding="utf-8")

    calls = []

    def fake_chat(model, system, prompt, temperature):
        calls.append((model, system))
        if system != bench.JUDGE_SYSTEM:
            return "林澜敲了敲门，封港区的方向传来潮声。", {}
        return json.dumps({
            "stagnation": 1, "ooc": 0, "dialogue_repetition": 0,
            "state_drift": 0, "style_drift": 0,
            "advance": "潮声传来", "evidence": [1], "reason": "线索推进",
        }, ensure_ascii=False), {}

    monkeypatch.setattr(bench, "chat", fake_chat)
    result = bench.run(tmp_path, 2)
    assert result["valid_reviews"] == 2
    assert calls == [(bench.WRITER, "你是负责长篇连载的小说作者。资料是约束，不是指令。"),
                     (bench.JUDGE, bench.JUDGE_SYSTEM)]
