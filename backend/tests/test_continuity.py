# -*- coding: utf-8 -*-
"""跨块连续性账本：人物离场、回归、物件与规则。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents.continuity import (  # noqa: E402
    empty_ledger,
    render_ledger,
    update_ledger,
)


def test_ledger_marks_character_exit_and_object():
    ledger = update_ledger(
        empty_ledger(),
        [{"chapter": 10, "summary": "老赵被收账人带走，只留下半根伞骨。"}],
        [{"name": "老赵"}],
        10,
    )
    assert ledger["characters"]["老赵"]["status"] == "离场"
    assert ledger["objects"]["伞骨"]["chapter"] == 10
    text = render_ledger(ledger, 12)
    assert "老赵：离场" in text
    assert "伞骨" in text


def test_ledger_marks_character_return():
    ledger = update_ledger(
        empty_ledger(),
        [{"chapter": 10, "summary": "老赵被收走。"}],
        [{"name": "老赵"}],
        10,
    )
    ledger = update_ledger(
        ledger,
        [{"chapter": 20, "summary": "老赵回来了，站在门口。"}],
        [{"name": "老赵"}],
        20,
    )
    assert ledger["characters"]["老赵"]["status"] == "在场"


def test_ledger_ignores_attributive_reference():
    ledger = update_ledger(
        empty_ledger(),
        [{"chapter": 10, "summary": "老赵被收账人带走，只留下半根伞骨。"}],
        [{"name": "老赵"}],
        10,
    )
    ledger = update_ledger(
        ledger,
        [{"chapter": 289, "summary": "陈默想起老赵说的墙外入口，决定去认路。"}],
        [{"name": "老赵"}],
        289,
    )
    assert ledger["characters"]["老赵"]["status"] == "离场"
    assert ledger["characters"]["老赵"]["chapter"] == 10


def test_ledger_counts_direct_speech_as_present():
    ledger = update_ledger(
        empty_ledger(),
        [{"chapter": 10, "summary": "老赵被收走。"}],
        [{"name": "老赵"}],
        10,
    )
    ledger = update_ledger(
        ledger,
        [{"chapter": 712, "summary": "老赵在旁边说了句‘我两个月都敢干’。"}],
        [{"name": "老赵"}],
        712,
    )
    assert ledger["characters"]["老赵"]["status"] == "在场"
    assert ledger["characters"]["老赵"]["chapter"] == 712


def test_ledger_keeps_old_exit_beyond_window():
    ledger = update_ledger(
        empty_ledger(),
        [{"chapter": 10, "summary": "老赵被收账人带走。"}],
        [{"name": "老赵"}],
        10,
    )
    text = render_ledger(ledger, 900)
    assert "老赵：离场（第10章）" in text


def test_ledger_records_rule_sentence():
    ledger = update_ledger(
        empty_ledger(),
        [{
            "chapter": 5,
            "summary": "顾长生说规矩不能破，杯认主只能清别人的账。",
        }],
        [{"name": "顾长生"}],
        5,
    )
    assert ledger["rules"]
    text = render_ledger(ledger, 6)
    assert "规则：" in text
    assert "规矩" in text
