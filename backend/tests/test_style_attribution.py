# -*- coding: utf-8 -*-
"""对白归属：动作带出对白也要计入归属率。"""
from __future__ import annotations

from app.style.attribution import attribution_profile
from app.style.attribution_fix import attribution_rate


def test_action_front_counts():
    profile = attribution_profile("他放下碗：“不吃了。”")
    assert profile["action_front"] == 1
    assert profile["front"] == 0


def test_action_back_counts():
    profile = attribution_profile("“不吃了。”他放下碗。")
    assert profile["action_back"] == 1
    assert profile["back"] == 0


def test_action_mid_counts():
    profile = attribution_profile("“不吃了，”他放下碗，“留着吧。”")
    assert profile["action_mid"] == 1
    assert profile["mid"] == 0


def test_speech_verb_not_double_counted():
    profile = attribution_profile("他放下碗，说：“不吃了。”")
    assert profile["front"] == 1
    assert profile["action_front"] == 0


def test_attribution_rate_includes_action():
    text = "“不吃了。”他放下碗。\n“留着吧。”她笑了笑。"
    measured = attribution_rate(text)
    assert measured["quotes"] == 2
    assert measured["hits"] == 2
    assert measured["rate"] == 1.0
    assert measured["action_back"] == 2
