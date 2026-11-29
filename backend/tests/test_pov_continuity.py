"""视角越界检查（2026-11-30）。

## 背景

多视角小说最容易写崩的地方：本章标了「周宁视角」，正文却写「林深心里想」——
视角人物不可能知道别人的心理活动。这条检查只认**形式证据**：
明确人名 + 明确心理动词紧邻出现。

## 被钉住的行为

  P1  非视角人物的心理被写出来 → 报 `pov_omniscient`（advisory，只提示不拦）。
  P2  视角人物自己的心理 → 不报。
  P3  用「他/她」指代 → 不报（归属不确定，宁可漏报）。
  P4  非视角人物的外部动作 → 不报（观察得到，不算越界）。
  P5  章纲没标视角 → 整条检查跳过。
  P6  角色卡没有视角人物（单视角项目）→ 整条检查跳过，即使章纲残留标注。
  P7  严重度是 advisory：证据是形式信号，但「是否真的不可能知道」需要人判断。
"""

from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.coherence import run_coherence, severity_of  # noqa: E402

MULTI = {
    "characters": [
        {"name": "周宁", "role": "记者", "pov": True},
        {"name": "林深", "role": "法医", "pov": True},
    ]
}
SINGLE = {
    "characters": [
        {"name": "周宁", "role": "记者"},
        {"name": "林深", "role": "法医"},
    ]
}
OUTLINE = [
    "第1章《旧宅》【视角：周宁】：周宁来到旧宅。",
    "第2章《卷宗》【视角：林深】：林深翻开卷宗。",
    "第3章《夜谈》：没有标注视角。",
]


def _pov_hits(text: str, *, bible: dict = MULTI, chapter: int = 1) -> list[dict]:
    r = run_coherence(
        text, plot_bible=bible, outline=OUTLINE, chapter=chapter, prior_chapters=[],
    )
    return [f for f in r["findings"] if f["category"] == "pov"]


# ---------------------------------------------------------------------------
# P1 / P2：越界与正常
# ---------------------------------------------------------------------------


def test_other_character_inner_thought_is_reported():
    hits = _pov_hits("林深心里想，这地方不对劲。")
    assert len(hits) == 1
    assert hits[0]["check"] == "pov_omniscient"
    assert "周宁" in hits[0]["message"]
    assert "林深" in hits[0]["message"]


def test_pov_character_own_thought_is_not_reported():
    assert _pov_hits("周宁心里想，这地方不对劲。") == []


def test_other_character_ignorance_is_reported():
    """「并不知道」也是视角人物不可能知道的信息。"""
    assert len(_pov_hits("林深并不知道，门外有人。")) == 1


# ---------------------------------------------------------------------------
# P3 / P4：不误报
# ---------------------------------------------------------------------------


def test_pronoun_is_not_reported():
    """「他心里想」归属不确定，不报。"""
    assert _pov_hits("他心里想，这地方不对劲。") == []


def test_other_character_external_action_is_not_reported():
    """外部动作观察得到，不算越界。"""
    assert _pov_hits("林深推开门，走进屋里。") == []


# ---------------------------------------------------------------------------
# P5 / P6：跳过条件
# ---------------------------------------------------------------------------


def test_no_chapter_pov_skips_check():
    """章纲没标视角 → 整条跳过。"""
    assert _pov_hits("林深心里想，这地方不对劲。", chapter=3) == []


def test_single_pov_project_skips_check():
    """角色卡没有视角人物 → 单视角项目，即使章纲残留标注也不判。"""
    assert _pov_hits("林深心里想，这地方不对劲。", bible=SINGLE) == []


# ---------------------------------------------------------------------------
# P7：严重度
# ---------------------------------------------------------------------------


def test_severity_is_advisory():
    """只提示不拦：证据是形式信号，是否真的不可能知道需要人判断。"""
    assert severity_of("pov_omniscient") == "advisory"
    hits = _pov_hits("林深心里想，这地方不对劲。")
    assert hits[0]["severity"] == "advisory"
