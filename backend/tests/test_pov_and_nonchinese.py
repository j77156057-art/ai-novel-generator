"""人称约束与非中文正文留痕（2026-11-29）。

## 被钉住的行为

  P1  第一/第三人称约束与旧版逐字节相同（不能因为加多视角而改坏）。
  P2  多视角 / 群像 / 双视角 / POV 都有硬约束（此前完全没有）。
  P3  第二人称有硬约束（此前完全没有）。
  P4  多视角优先于单人称：同时写「多视角」和「第三人称」时按多视角处理。
  P5  非中文正文（汉字为 0）显式留痕 `skip_reason=no_hanzi`，不假装通过。
  P6  非中文正文仍受字数硬闸约束。
"""

from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.generation.prompts import pov_directive  # noqa: E402
from app.style.consistency import (  # noqa: E402
    CHAPTER_GATE_LIMITS,
    generation_gate,
)


# ---------------------------------------------------------------------------
# P1–P4：人称
# ---------------------------------------------------------------------------


def test_first_person_unchanged():
    out = pov_directive("写法：第一人称 / 沉浸 / 心理流")
    assert "第一人称（硬约束）" in out
    assert "只能用「我」的视角叙述" in out


def test_third_person_unchanged():
    out = pov_directive("写法：第三人称 / 快节奏 / 强钩子")
    assert "第三人称（硬约束）" in out
    assert "不要用「我」来讲主角的经历" in out


def test_multi_pov_has_directive():
    """多视角此前没有任何约束，模型会退回默认第三人称，群像塌成单主角。"""
    for label in ("写法：多视角 / 群像 / 慢热", "双视角", "多线叙事", "POV"):
        out = pov_directive(label)
        assert "多视角（硬约束）" in out, f"{label} 应有多视角约束"
        assert "另起一段" in out


def test_second_person_has_directive():
    out = pov_directive("写法：第二人称")
    assert "第二人称（硬约束）" in out
    assert "「你」" in out


def test_multi_pov_wins_over_single():
    """同时写「多视角」和「第三人称」时按多视角处理，不退回单主角。"""
    out = pov_directive("多视角 + 第三人称")
    assert "多视角（硬约束）" in out


def test_no_pov_returns_empty():
    assert pov_directive("") == ""
    assert pov_directive("没有写人称") == ""


# ---------------------------------------------------------------------------
# P5 / P6：非中文正文
# ---------------------------------------------------------------------------

EN_TEXT = (
    "He pushed the door open. The room was empty.\n"
    "\"Who's there?\" he called.\n"
    "No answer. The rain outside grew heavier, streaking the glass.\n"
) * 60


def test_non_chinese_text_is_flagged_not_silently_passed():
    """汉字为 0 时文风指标全部失效，必须显式留痕，不能假装通过。"""
    gate = generation_gate(EN_TEXT, max_chars=4000, gate_limits=CHAPTER_GATE_LIMITS)
    assert gate["hanzi"] == 0
    assert gate["skipped"] is True
    assert gate.get("skip_reason") == "no_hanzi"
    assert "不含汉字" in (gate.get("note") or "")


def test_non_chinese_text_still_obeys_length_cap():
    """非中文正文跳过文风判罚，但字数硬闸照旧生效。"""
    long_text = "He walked into the room. " * 400  # 远超 4800 字符上限
    gate = generation_gate(long_text, max_chars=4000, gate_limits=CHAPTER_GATE_LIMITS)
    assert gate["hanzi"] == 0
    assert gate["passed"] is False
    assert "正文字数" in [v["metric"] for v in gate["violations"]]


def test_chinese_text_not_affected():
    """中文正文不受这条留痕影响。"""
    cn = "他推开门，屋里没人。\n“谁？”他喊了一声。\n没有人回答。\n" * 60
    gate = generation_gate(cn, max_chars=4000, gate_limits=CHAPTER_GATE_LIMITS)
    assert gate["hanzi"] > 0
    assert gate.get("skip_reason") != "no_hanzi"
