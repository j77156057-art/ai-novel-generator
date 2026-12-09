# -*- coding: utf-8 -*-
"""角色别名生效章：别名窗口内可出场，但提示词只用别名。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation.prompts import (  # noqa: E402
    _character_available,
    _char_line,
    build_system_prompt,
    character_display_name,
    filter_available_characters,
)

LI_XIANG = {
    "name": "李想",
    "aliases": ["常客"],
    "alias_first_chapter": 339,
    "first_chapter": 819,
    "role": "常客，后正式看墙",
    "motivation": "想弄明白空杯墙和数字的真相",
    "arc": "从常客到正式看墙",
}


def test_display_name_uses_alias_before_reveal():
    assert character_display_name(LI_XIANG, 338) == "李想"
    assert character_display_name(LI_XIANG, 339) == "常客"
    assert character_display_name(LI_XIANG, 818) == "常客"
    assert character_display_name(LI_XIANG, 819) == "李想"
    assert character_display_name(LI_XIANG, None) == "李想"


def test_alias_window_requires_context_mention():
    assert not _character_available(
        LI_XIANG, chapter=338, chapter_context="常客来了", appeared_names=None)
    assert not _character_available(
        LI_XIANG, chapter=500, chapter_context="陈默出门", appeared_names=None)
    assert _character_available(
        LI_XIANG, chapter=500, chapter_context="常客推门进来", appeared_names=None)
    assert _character_available(
        LI_XIANG, chapter=500, chapter_context="", appeared_names={"常客"})
    assert _character_available(
        LI_XIANG, chapter=819, chapter_context="", appeared_names=None)


def test_filter_available_characters_in_alias_window():
    eligible, withheld = filter_available_characters(
        [LI_XIANG], chapter=500, chapter_context="常客推门进来",
        appeared_names=None)
    assert eligible == [LI_XIANG]
    assert withheld == 0


def test_char_line_uses_alias_and_hides_name():
    line = _char_line(LI_XIANG, chapter=500)
    assert "常客" in line
    assert "李想" not in line
    assert "不要另起名字" in line

    line = _char_line(LI_XIANG, chapter=819)
    assert "李想" in line


def test_system_prompt_does_not_reveal_name_before_reveal_chapter():
    prompt = build_system_prompt(
        "测试书", {},
        plot_bible={"characters": [LI_XIANG]},
        chapter=500,
        chapter_context="常客推门进来",
        appeared_names=None,
    )
    assert "常客" in prompt
    assert "李想" not in prompt

    prompt_late = build_system_prompt(
        "测试书", {},
        plot_bible={"characters": [LI_XIANG]},
        chapter=819,
        chapter_context="常客说叫李想",
        appeared_names=None,
    )
    assert "李想" in prompt_late
