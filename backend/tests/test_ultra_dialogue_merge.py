"""极短纯对白并段：硬超限时必须有确定性兜底（R37 回归）。

R37 实测：`_merge_generated_dialogue` 只要判罚带带 `policy` 就跳过并段，
新引擎因此永远无法确定性压掉极短纯对白；重写轮又因「候选不得比原文短」
把「删接话」的整轮丢弃（`discarded_chars=-1` 即丢）。
"""
from __future__ import annotations

from app.generation import engine
from app.style import scene_prose


def _limits(max_ratio: float, *, policy: bool = True, dialogue_limit: int = 2) -> dict:
    row: dict = {"max": max_ratio}
    if policy:
        row["policy"] = {"limits": {"dialogue": dialogue_limit, "ratio": max_ratio}}
    return {scene_prose.DIALOGUE: row}


NARRATION = "陈默把保温箱往柜台上一搁，叹了口气。"
NARRATION2 = "收银员抬头看了他一眼，没说话。"


def test_hard_over_limit_merges_short_dialogue_into_narration(monkeypatch):
    monkeypatch.setattr(
        engine, "active_gate_limits", lambda: _limits(0.05),
    )
    text = "\n".join([NARRATION, "“好。”", NARRATION2, "“嗯。”"])
    got, info = engine._merge_generated_dialogue(
        text, names=[], spc_cap=None, allow_dialogue_merge=True,
        require_zero=False, force_ratio=0.05,
    )
    assert info["merged"] >= 1, info
    assert info["rule"] != "preserve_speaker_turns"
    assert len([p for p in got.split("\n") if p.strip()]) < 4


def test_no_hard_overrun_keeps_speaker_turn_preservation(monkeypatch):
    """没有硬超限（无 force_ratio/require_zero）时保持原防御：不并段。"""
    monkeypatch.setattr(
        engine, "active_gate_limits", lambda: _limits(0.05),
    )
    text = "\n".join([NARRATION, "“好。”", NARRATION2])
    got, info = engine._merge_generated_dialogue(
        text, names=[], spc_cap=None, allow_dialogue_merge=True,
        require_zero=False, force_ratio=None,
    )
    assert info["merged"] == 0
    assert info["rule"] == "preserve_speaker_turns"
    assert got == text


def test_hard_over_limit_never_merges_two_dialogue_paragraphs(monkeypatch):
    """硬超限时允许并入叙述段，但不把两个不同说话人的纯对白拼成一段。"""
    monkeypatch.setattr(
        engine, "active_gate_limits", lambda: _limits(0.05),
    )
    text = "\n".join(["“好。”", "“嗯。”", NARRATION])
    got, info = engine._merge_generated_dialogue(
        text, names=[], spc_cap=None, allow_dialogue_merge=True,
        require_zero=False, force_ratio=0.05,
    )
    assert "“好。”“嗯。”" not in got
    assert info["merged_into"]["prev_dlg"] == 0
    assert info["merged_into"]["next_dlg"] == 0


def test_policy_without_max_still_skips_when_not_forced(monkeypatch):
    monkeypatch.setattr(
        engine, "active_gate_limits",
        lambda: {
            scene_prose.DIALOGUE: {
                "max": 0.05,
                "policy": {"limits": {"dialogue": 2, "ratio": 0.05}},
            },
        },
    )
    text = "\n".join([NARRATION, "“好。”"])
    got, info = engine._merge_generated_dialogue(
        text, names=[], spc_cap=None, allow_dialogue_merge=True,
        require_zero=False, force_ratio=None,
    )
    assert info["merged"] == 0
    assert info["rule"] == "preserve_speaker_turns"
    assert got == text
