# -*- coding: utf-8 -*-
"""章首变化：连续时间开头要被标记，并能改写成动作/物件切入。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation.opening_variety import (  # noqa: E402
    opening_rewrite_once,
    opening_variety_check,
)


class _Provider:
    def __init__(self, payload: str):
        self.payload = payload
        self.calls: list[str] = []

    def variant(self, **kwargs):
        return self

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls.append(user)
        return self.payload


def test_time_opening_is_detected():
    assert opening_variety_check("第二天上午，程野蹲在门口拆汽水。", [])["is_time"] is True
    assert opening_variety_check("程野蹲在门口拆汽水。", [])["is_time"] is False


def test_flagged_only_after_two_time_openings():
    text = "第二天上午，程野蹲在门口拆汽水，塑料绳勒进手心，勒出两道白印。"
    assert opening_variety_check(text, ["第二天，许南来还书。"])["flagged"] is False
    assert opening_variety_check(
        text, ["第二天，许南来还书。", "第二天下午，程野理货。"]
    )["flagged"] is True


def test_rewrite_moves_time_to_second_sentence():
    text = (
        "第二天上午，程野蹲在门口拆一箱汽水，塑料绳勒进手心，勒出两道白印。"
        "外婆在柜台后头数零钱，硬币磕在铁皮盒里，一下一下。"
    )
    got_text = (
        "程野蹲在门口拆一箱汽水，塑料绳勒进手心，勒出两道白印。"
        "第二天上午的日头把台阶晒得发白，外婆在柜台后头数零钱，硬币磕在铁皮盒里。"
    )
    provider = _Provider(got_text)
    check = opening_variety_check(
        text, ["第二天，许南来还书。", "第二天下午，程野理货。"])
    got, info = opening_rewrite_once(provider, text, check, None)
    assert info["applied"] is True
    assert got.startswith("程野蹲在门口")


def test_rewrite_rejects_still_time_opening():
    text = "第二天上午，程野蹲在门口拆一箱汽水，塑料绳勒进手心。"
    provider = _Provider(text)
    check = opening_variety_check(
        text, ["第二天，许南来还书。", "第二天下午，程野理货。"])
    got, info = opening_rewrite_once(provider, text, check, None)
    assert info["applied"] is False
    assert got == text
