# -*- coding: utf-8 -*-
"""人物别名合并：只并「X+称谓」，亲属与相似字不并。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.style.artifact_pack import _merge_characters  # noqa: E402


def test_merge_alias_suffix_keeps_info():
    chars = [
        {"name": "墨雅", "role": "族长", "arc": ""},
        {"name": "墨雅长老", "role": "", "arc": "折寿"},
        {"name": "宁清", "role": "剑修", "arc": ""},
        {"name": "宁清师兄", "role": "", "arc": "引路"},
    ]
    merged, canon = _merge_characters(chars)
    names = [c["name"] for c in merged]
    assert "墨雅长老" not in names and "墨雅" in names
    assert "宁清师兄" not in names and "宁清" in names
    mo = next(c for c in merged if c["name"] == "墨雅")
    assert mo["arc"] == "折寿"
    assert canon["墨雅长老"] == "墨雅"


def test_merge_does_not_touch_kin_or_similar_names():
    chars = [
        {"name": "路远", "role": "主角", "arc": "成长"},
        {"name": "路远的姐姐", "role": "姐姐", "arc": ""},
        {"name": "伊娜莎娃", "role": "", "arc": ""},
        {"name": "伊莎那娃", "role": "", "arc": ""},
    ]
    merged, _ = _merge_characters(chars)
    names = {c["name"] for c in merged}
    assert "路远" in names and "路远的姐姐" in names
    assert "伊娜莎娃" in names and "伊莎那娃" in names
    assert len(names) == 4
