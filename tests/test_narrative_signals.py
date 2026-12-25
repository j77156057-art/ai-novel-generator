"""叙事层信号（upgrade2 / U-D / UD3）：6 个指标、parse_quality 透传、联动链。

跑法：pytest tests/test_narrative_signals.py -q
"""
import json

from app.generation import narrative_signals as ns
from app.generation.repetition import parse_quality

PREACHY = (
    "他终于明白，成长就是学会放手。\n"
    "三年前，他来过这里。\n"
    "这说明命运从来不会亏待认真的人。\n"
    "他很难过，攥紧了拳头，雨声像在替他哭。\n"
    "你应该知道答案。\n"
)


def test_analyze_returns_six_numeric_signals_on_preachy_text():
    """VD3：说教样本返回 6 个键（全部 int/float），且 theme_statement > 0。"""
    result = ns.analyze(PREACHY)
    for key in ns.SIGNAL_KEYS:
        assert key in result, key
        assert isinstance(result[key], (int, float)), key
        assert not isinstance(result[key], bool), key
    assert result["theme_statement"] >= 2
    assert result["nonlinearity"] > 0
    assert result["fourth_wall"] >= 1
    assert result["body_emotion_ratio"] > 0
    # evidence 是可定位的（quote + 偏移），每条信号 ≤3 条
    assert result["evidence"]
    per_signal: dict[str, int] = {}
    for item in result["evidence"]:
        assert item["signal"] in ns.SIGNAL_KEYS
        assert isinstance(item["quote"], str) and item["quote"]
        per_signal[item["signal"]] = per_signal.get(item["signal"], 0) + 1
    assert all(count <= 3 for count in per_signal.values())


def test_analyze_on_blank_text_returns_six_zeros():
    """VD3：空白文本返回 6 个 0（不抛）。"""
    for text in ("", "   ", "\n\n"):
        result = ns.analyze(text)
        assert [result[key] for key in ns.SIGNAL_KEYS] == [0, 0, 0.0, 0.0, 0.0, 0]
        assert result["evidence"] == []


def test_subplot_count_and_moral_ambiguity_need_definitions():
    text = " Daven 捡起褪色印章，把它放回口袋。"
    threads = [
        {"question": "谁留下船票", "clue": "褪色印章", "evidence": ["旧船票"]},
        {"question": "谁改了账本", "clue": "烧焦的账页", "evidence": []},
    ]
    result = ns.analyze(text, threads=threads)
    assert result["subplot_count"] == 1

    checkpoints = [
        {"chapter": 1, "choice": "留下守渡口", "cost": "失去回城的车"},
        {"chapter": 3, "choice": "交出船票", "cost": ""},
        {"chapter": 5, "choice": "烧掉旧账", "cost": "被村里记账"},
    ]
    result = ns.analyze(text, arc_checkpoints=checkpoints)
    assert result["moral_ambiguity"] == round(2 / 3, 4)
    unreached = result["unreached_checkpoints"]
    assert unreached and unreached[0]["chapter"] == 1
    assert all({"chapter", "checkpoint", "reason"} <= set(item) for item in unreached)


def test_analyze_without_outline_is_zero_for_outline_derived_signals():
    result = ns.analyze(" Daven 捡起印章。")
    assert result["subplot_count"] == 0
    assert result["moral_ambiguity"] == 0.0
    assert result["unreached_checkpoints"] == []


def test_parse_quality_passes_narrative_signals_through():
    """VD4：有键透传；无该键的老行 → 键**缺席**（不是 None）。"""
    payload = {
        "repetition": {"verdict": "ok", "triggers": [], "reason_text": ""},
        "narrative_signals": {"theme_statement": 2, "subplot_count": 0,
                              "nonlinearity": 0.2, "body_emotion_ratio": 0.5,
                              "moral_ambiguity": 0.0, "fourth_wall": 1},
    }
    quality = parse_quality(json.dumps(payload, ensure_ascii=False))
    assert quality["narrative_signals"] == payload["narrative_signals"]

    legacy = parse_quality(json.dumps(
        {"repetition": {"verdict": "ok", "triggers": [], "reason_text": ""}},
        ensure_ascii=False))
    assert "narrative_signals" not in legacy
    assert parse_quality(None) == parse_quality(None)
    assert "narrative_signals" not in parse_quality(None)


def test_theme_evidence_becomes_a_mid_flagged_candidate():
    """L1：theme_statement > 0 时，主题明示句进 `flagged_sentences`（mid）。"""
    from app.generation import deslop_guard

    signals = ns.analyze(PREACHY)
    assert signals["theme_statement"] > 0
    flagged = deslop_guard.flagged_sentences(PREACHY, signals=signals)
    theme = [item for item in flagged if item["rule_id"] == "n_theme_statement"]
    assert theme, flagged
    assert all(item["severity"] == "mid" for item in theme)
    # 不传 signals → 与改造前一致（无 n_theme_statement 候选）
    plain = deslop_guard.flagged_sentences(PREACHY)
    assert all(item["rule_id"] != "n_theme_statement" for item in plain)
