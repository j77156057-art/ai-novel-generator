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


# ── B6-F1：组装点把真数据喂进去（不再结构性恒 0）─────────────────────────


class _PlanRow:
    def __init__(self, payload):
        self.payload = payload


def test_engine_feeds_threads_and_arc_checkpoints(monkeypatch):
    """`_narrative_signals` 读 `story_plan.active_row` 的 threads / arc_checkpoints。"""
    from types import SimpleNamespace

    from app.generation import engine, story_plan

    plan = {
        "threads": [{"question": "谁留下船票", "clue": "褪色印章", "evidence": ["旧船票"]}],
        "characters": [{
            "name": "阿澄",
            "arc_checkpoints": [
                {"chapter": 1, "choice": "留下守渡口", "cost": "失去回城车"},
                {"chapter": 3, "choice": "交出船票", "cost": ""},
            ],
        }],
    }
    monkeypatch.setattr(story_plan, "active_row",
                        lambda db, pid: _PlanRow({"plan": plan}))
    signals = engine._narrative_signals(
        object(), SimpleNamespace(id=1), " Daven 捡起褪色印章。")
    assert signals["subplot_count"] == 1
    assert signals["moral_ambiguity"] == round(1 / 2, 4)
    assert all(item["chapter"] in (1, 3) for item in signals["unreached_checkpoints"])


def test_engine_without_a_plan_reports_none_instead_of_zero(monkeypatch):
    """没有总纲 → 这几项是 `None`（没测），**不是 0**（零问题）。"""
    from types import SimpleNamespace

    from app.generation import engine

    signals = engine._narrative_signals(object(), SimpleNamespace(id=1), "他推开门。")
    assert signals["subplot_count"] is None
    assert signals["moral_ambiguity"] is None
    assert signals["unreached_checkpoints"] is None
    # 与大纲无关的信号照常是数字
    assert isinstance(signals["theme_statement"], int)
    assert isinstance(signals["nonlinearity"], float)
    # db 缺失（去 AI 味链里可能传 None）也不炸
    assert engine._narrative_signals(None, None, "他推开门。")["subplot_count"] is None


# ── B6-F2（L5）：play_world → 本场关键物件 → 抒情素材 ────────────────────


def _writer_world():
    return {
        "version": "play-world-v2",
        "objects": {
            "item": {
                "旧船票": {"after": {"qty": 1}, "reason": "捡到", "depleted": False},
                "灯油": {"after": {"qty": 0}, "reason": "", "depleted": True},
            },
            "resource": {
                "铜钱": {"after": "七枚", "reason": "换来", "depleted": False},
            },
            "character": {"阿澄": {"after": "在场", "reason": "", "depleted": False}},
        },
    }


def test_world_items_block_lists_public_items_only():
    from app.generation import prompts

    block = prompts.world_items_block(_writer_world())
    assert "本场关键物件" in block
    assert "旧船票" in block and "铜钱" in block
    assert "灯油" not in block          # deprecated / depleted 不列
    assert "阿澄" not in block          # character 不是物件


def test_world_items_block_is_empty_without_a_world():
    from app.generation import prompts

    for empty in (None, {}, {"objects": {}}, {"objects": {"item": {}}}):
        assert prompts.world_items_block(empty) == ""


def test_world_items_block_caps_at_five():
    from app.generation import prompts

    bucket = {f"物件{i}": {"after": "1", "reason": "", "depleted": False}
              for i in range(9)}
    block = prompts.world_items_block({"objects": {"item": bucket}}, limit=5)
    assert sum(1 for line in block.splitlines() if line.startswith("- ")) == 5


def test_l5_block_is_byte_identical_when_empty_and_injected_when_present():
    """L5：无 snapshot → prompt 逐字节不变；有 snapshot → 块进 system。"""
    from app.generation import prompts

    base = prompts.build_system_prompt(
        "夜渡", {"characters": [], "foreshadowing": []}, None, None, None, None)
    same = prompts.build_system_prompt(
        "夜渡", {"characters": [], "foreshadowing": []}, None, None, None, None,
        world_items_block=prompts.world_items_block(None))
    assert same == base
    assert "本场关键物件" not in base

    with_items = prompts.build_system_prompt(
        "夜渡", {"characters": [], "foreshadowing": []}, None, None, None, None,
        world_items_block=prompts.world_items_block(_writer_world()))
    assert "本场关键物件" in with_items
    assert "旧船票" in with_items
    assert with_items != base


def test_parse_quality_keeps_narrative_signals_when_verdict_is_missing():
    """B6-O2：`repetition` 三键缺失的早返回分支也不丢 narrative_signals。"""
    payload = {"narrative_signals": {"theme_statement": 2, "subplot_count": None}}
    quality = parse_quality(json.dumps(payload, ensure_ascii=False))
    assert quality["narrative_signals"] == payload["narrative_signals"]
    assert quality["repetition"]["verdict"] == "undetected"
    # 完全没有该键的行 → 键整体缺席（与既有口径一致）
    assert "narrative_signals" not in parse_quality(json.dumps({"repetition": {}}))
