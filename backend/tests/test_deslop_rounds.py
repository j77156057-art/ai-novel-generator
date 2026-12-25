# -*- coding: utf-8 -*-
"""去 AI 味多轮收敛（A4）+ 透传（A3）+ 双向护栏（A7）。

跑法：pytest backend/tests/test_deslop_rounds.py -q
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.config import settings
from app.generation import engine
from app.generation.repetition import parse_quality


class _FakeProvider:
    """按顺序吐回复；用完返回空串（等同模型没输出）。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.replies.pop(0) if self.replies else ""


def _project(plot_bible=None):
    return SimpleNamespace(id=1, plot_bible=plot_bible or {},
                           reference_novel_ids=None)


# 四段各含一处凝视动作；每轮只把其中一处换掉，段数与字数都留在护栏内。
_LINES = ["陈默盯着屏幕，没说话。", "他看了一眼手机。", "顾长生看着他。", "林甜甜盯着门口。"]
_ROUND_1 = ["陈默盯着屏幕，没说话。", "他把手机翻过来。", "顾长生看着他。", "林甜甜盯着门口。"]
_ROUND_2 = ["陈默盯着屏幕，没说话。", "他把手机翻过来。", "顾长生没抬头。", "林甜甜盯着门口。"]
_ROUND_3 = ["陈默盯着屏幕，没说话。", "他把手机翻过来。", "顾长生没抬头。", "林甜甜靠在门框上。"]

ORIGINAL = "\n".join(_LINES)


@pytest.fixture
def rewrite_mode(monkeypatch):
    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "rewrite")
    monkeypatch.setattr(settings, "deslop_min_hits", 1)
    monkeypatch.setattr(settings, "deslop_gaze_max", 6)
    monkeypatch.setattr(settings, "deslop_max_rounds", 3)
    monkeypatch.setattr(settings, "deslop_max_tokens_per_segment", 131072)
    monkeypatch.setattr(settings, "deslop_min_gain_ratio", 0.10)
    return settings


def test_three_rounds_then_stop_with_readable_reason(rewrite_mode):
    """V3：单轮改不动的文本恰好跑满 3 轮，`rounds == 3` 且 `stop_reason` 可读。"""
    provider = _FakeProvider(["\n".join(_ROUND_1), "\n".join(_ROUND_2),
                              "\n".join(_ROUND_3)])
    text, info = engine._deslop_guard(
        None, _project(), provider, ORIGINAL,
        max_chars=3000, chapter=1, summary="旧摘要")
    assert info["rounds"] == 3
    assert info["stop_reason"] == "max_rounds"
    assert [item["round"] for item in info["rounds_detail"]] == [1, 2, 3]
    assert all(item["applied"] for item in info["rounds_detail"])
    assert info["before_score"] > info["after_score"]
    assert text == "\n".join(_ROUND_3)
    # 引擎动手前的原稿与摘要都留了底（A6 还原用）。
    assert info["original_text"] == ORIGINAL
    assert info["original_summary"] == "旧摘要"
    assert info["restored"] is False
    # 既有契约：`rewrite` 键与 `applied` 键必须保留。
    assert info["rewrite"]["applied"] is True


def test_guard_rejection_stops_without_a_second_round(rewrite_mode):
    """V4：护栏必然拒绝的文本不改正文，且不进入第 2 轮。"""
    provider = _FakeProvider(["太短了", "还是太短"])
    text, info = engine._deslop_guard(
        None, _project(), provider, ORIGINAL, max_chars=3000, chapter=1)
    assert text == ORIGINAL
    assert info["rounds"] == 0
    assert info["stop_reason"].startswith("guard_rejected:")
    assert len(info["rounds_detail"]) == 1
    assert info["rounds_detail"][0]["applied"] is False
    assert "original_text" not in info
    assert provider.calls == 2  # deslop_rewrite_once 内部最多 2 次尝试


def test_below_threshold_never_calls_the_model(rewrite_mode, monkeypatch):
    monkeypatch.setattr(settings, "deslop_min_hits", 99)
    provider = _FakeProvider([])
    text, info = engine._deslop_guard(
        None, _project(), provider, ORIGINAL, max_chars=3000, chapter=1)
    assert text == ORIGINAL
    assert info["rounds"] == 0
    assert info["stop_reason"] == "below_threshold"
    assert provider.calls == 0


def test_marginal_gain_stops_early(rewrite_mode, monkeypatch):
    """边际收益 < 10% 即停手，不烧下一轮。"""
    monkeypatch.setattr(settings, "deslop_min_gain_ratio", 0.99)
    provider = _FakeProvider(["\n".join(_ROUND_1)])
    text, info = engine._deslop_guard(
        None, _project(), provider, ORIGINAL, max_chars=3000, chapter=1)
    assert info["rounds"] == 1
    assert info["stop_reason"] == "marginal_gain"
    assert text == "\n".join(_ROUND_1)


def test_token_cap_stops_before_calling_the_model(rewrite_mode, monkeypatch):
    """单段 token 超上限即停手，不烧模型调用。"""
    monkeypatch.setattr(settings, "deslop_max_tokens_per_segment", 4096)
    long_text = "\n".join(_LINES * 60)
    provider = _FakeProvider([])
    text, info = engine._deslop_guard(
        None, _project(), provider, long_text, max_chars=200000, chapter=1)
    assert text == long_text
    assert info["stop_reason"] == "token_cap"
    assert provider.calls == 0


def test_report_mode_never_rewrites(rewrite_mode, monkeypatch):
    monkeypatch.setattr(settings, "deslop_mode", "report")
    provider = _FakeProvider([])
    text, info = engine._deslop_guard(
        None, _project(), provider, ORIGINAL, max_chars=3000, chapter=1)
    assert text == ORIGINAL
    assert info["stop_reason"] == "report_only"
    assert info["rewrite"] is None
    assert provider.calls == 0


def test_project_switch_off_disables_the_engine(rewrite_mode):
    provider = _FakeProvider([])
    text, info = engine._deslop_guard(
        None, _project(plot_bible={"deslop_mode": "off"}), provider, ORIGINAL,
        max_chars=3000, chapter=1)
    assert (text, info) == (ORIGINAL, None)
    assert provider.calls == 0


def test_project_switch_report_overrides_global_rewrite(rewrite_mode):
    provider = _FakeProvider([])
    text, info = engine._deslop_guard(
        None, _project(plot_bible={"deslop_mode": "report"}), provider, ORIGINAL,
        max_chars=3000, chapter=1)
    assert text == ORIGINAL
    assert info["mode"] == "report"
    assert provider.calls == 0


def test_disabled_engine_returns_none(rewrite_mode, monkeypatch):
    monkeypatch.setattr(settings, "deslop_enabled", False)
    assert engine._deslop_guard(
        None, _project(), _FakeProvider([]), ORIGINAL,
        max_chars=3000, chapter=1) == (ORIGINAL, None)


def test_info_is_json_serializable(rewrite_mode):
    provider = _FakeProvider(["\n".join(_ROUND_1)])
    _, info = engine._deslop_guard(
        None, _project(), provider, ORIGINAL, max_chars=3000, chapter=1,
        summary=None)
    assert json.loads(json.dumps(info, ensure_ascii=False))["rounds"] == 1


# ── A3：parse_quality 透传 ────────────────────────────────────────────────


def test_parse_quality_passes_the_three_deslop_keys():
    raw = json.dumps({
        "repetition": {"verdict": "ok"},
        "deslop": {"rounds": 2, "stop_reason": "marginal_gain"},
        "ai_flavor_catalog": {"hits": [], "enforced": []},
        "implicit_ai_detection": {"risk_level": "low", "calibration": {}},
    }, ensure_ascii=False)
    quality = parse_quality(raw)
    assert quality["deslop"] == {"rounds": 2, "stop_reason": "marginal_gain"}
    assert quality["ai_flavor_catalog"] == {"hits": [], "enforced": []}
    assert quality["implicit_ai_detection"]["risk_level"] == "low"


def test_parse_quality_omits_the_keys_for_old_rows():
    """老行没有这三个键 → **键整体缺席**（不是 None、不是 {}）。"""
    quality = parse_quality(json.dumps({"repetition": {"verdict": "ok"}}))
    for key in ("deslop", "ai_flavor_catalog", "implicit_ai_detection"):
        assert key not in quality
