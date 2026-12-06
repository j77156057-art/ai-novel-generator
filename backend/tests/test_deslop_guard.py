# -*- coding: utf-8 -*-
"""去 AI 味守卫：检测标记句 + 定向改写验收。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation.deslop_guard import (  # noqa: E402
    build_report,
    deslop_rewrite_once,
)


class _FakeProvider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.replies.pop(0) if self.replies else ""


ORIGINAL = "陈默盯着屏幕，没说话。\n他掏出手机：三点整。"
CLEANER = "陈默看了一眼屏幕。\n手机亮着，上面显示三点整。"


def test_report_flags_gaze_and_colon():
    report = build_report(ORIGINAL)
    assert report["hits"] > 0
    labels = {item["label"] for item in report["flagged"]}
    assert "凝视动作" in labels
    assert "冒号揭示" in labels


def test_rewrite_accepts_cleaner_text():
    report = build_report(ORIGINAL)
    provider = _FakeProvider([CLEANER])
    got, info = deslop_rewrite_once(
        provider, ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is True
    assert info["after_score"] < info["before_score"]
    assert got == CLEANER


def test_report_includes_gaze_count_and_clue_dump():
    text = "小票上写着03:00，背面还有日期，时间也是03:00。\n陈默盯着屏幕。"
    report = build_report(text)
    assert report["gaze_count"] >= 1
    assert any(r["id"] == "p_clue_dump" for r in report["rules"])


def test_forced_gaze_rewrite_requires_drop():
    original = "陈默盯着屏幕，没说话。\n他看了一眼手机：三点整。\n顾长生看着他。"
    cleaner = "陈默把屏幕扣在桌上。\n手机亮着，三点整。\n顾长生没抬头，也没说话。"
    report = build_report(original)
    provider = _FakeProvider([cleaner])
    got, info = deslop_rewrite_once(
        provider, original, report["flagged"], max_chars=3000,
        force_gaze=True, gaze_max=1)
    assert info["applied"] is True
    assert info["after_gaze"] < info["before_gaze"]
    assert got == cleaner


def test_rewrite_rejects_shrunk_text():
    report = build_report(ORIGINAL)
    provider = _FakeProvider(["陈默看了一眼屏幕。", "陈默看了一眼屏幕。"])
    got, info = deslop_rewrite_once(
        provider, ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is False
    assert got == ORIGINAL
    assert "字数越界" in info["reason"]


def test_rewrite_rejects_no_improvement():
    report = build_report(ORIGINAL)
    provider = _FakeProvider([ORIGINAL, ORIGINAL])
    got, info = deslop_rewrite_once(
        provider, ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is False
    assert got == ORIGINAL
    assert "未下降" in info["reason"]


_STRICT_ORIGINAL = "\n".join([
    "他掏出手机：三点整。",
    "备注栏：黑伞。",
    "接单人：林甜甜。",
    "“因为我不想看见你。”",
    "“就是字面意思。”",
    "“也就是说，这单废了。”",
    "陈默盯着屏幕，没说话。他盯着，盯着，盯着。",
])

# 只把凝视句换掉、冒号与解释原样：总分降了，但核心两类没降。
_STRICT_ONLY_GAZE_FIXED = "\n".join([
    "他掏出手机：三点整。",
    "备注栏：黑伞。",
    "接单人：林甜甜。",
    "“因为我不想看见你。”",
    "“就是字面意思。”",
    "“也就是说，这单废了。”",
    "陈默把手机扣在桌上，屏幕朝下，没抬头。",
])

# 把冒号拆成句号、凝视句也换掉：冒号揭示真正下降。
_STRICT_COLON_FIXED = "\n".join([
    "他掏出手机，三点整。",
    "备注栏写着黑伞。",
    "接单人是林甜甜。",
    "“因为我不想看见你。”",
    "“就是字面意思。”",
    "“也就是说，这单废了。”",
    "陈默把手机扣在桌上，屏幕朝下，没抬头。",
])


def test_rewrite_rejects_when_colon_and_explain_unchanged():
    report = build_report(_STRICT_ORIGINAL)
    assert "p_colon_reveal" in {r["id"] for r in report["rules"]}
    provider = _FakeProvider([_STRICT_ONLY_GAZE_FIXED, _STRICT_ONLY_GAZE_FIXED])
    got, info = deslop_rewrite_once(
        provider, _STRICT_ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is False
    assert got == _STRICT_ORIGINAL
    assert "冒号揭示/对白解释未下降" in info["reason"]


def test_rewrite_accepts_when_colon_reveal_drops():
    report = build_report(_STRICT_ORIGINAL)
    assert "p_colon_reveal" in {r["id"] for r in report["rules"]}
    provider = _FakeProvider([_STRICT_COLON_FIXED])
    got, info = deslop_rewrite_once(
        provider, _STRICT_ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is True
    assert "p_colon_reveal" in info["dropped_rules"]
    assert got == _STRICT_COLON_FIXED
