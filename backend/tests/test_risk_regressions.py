# -*- coding: utf-8 -*-
"""风险修复的回归用例：租约 TTL、返修后闸门口径、连续性重算。"""
from __future__ import annotations

import json
import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation import inflight  # noqa: E402
from app.style.repair_accept import evaluate_repair, text_snapshot  # noqa: E402


def test_author_lease_outlives_default_ttl():
    """作者编排 20+ 分钟：默认 15 分钟租约会在跑的过程中过期。"""
    inflight.reset()
    try:
        assert inflight.try_begin(7, now=0.0, ttl=inflight.AUTHOR_LEASE_SECONDS)
        # 20 分钟后：默认租约已过期，作者租约仍有效 → 不能被接管。
        assert inflight.is_in_flight(7, now=20 * 60) is True
        assert inflight.try_begin(7, now=20 * 60) is False
        # 超过作者租约 TTL 后才允许接管。
        assert inflight.try_begin(
            7, now=inflight.AUTHOR_LEASE_SECONDS + 1) is True
    finally:
        inflight.reset()


def test_default_lease_still_expires_at_15_minutes():
    inflight.reset()
    try:
        assert inflight.try_begin(8, now=0.0)
        assert inflight.is_in_flight(8, now=14 * 60) is True
        assert inflight.is_in_flight(8, now=16 * 60) is False
    finally:
        inflight.reset()


def test_snapshot_ignores_length_when_cap_disabled():
    """整章不卡字数时，超字数不能进违规项（否则返修后会被判闸门不通过）。"""
    text = "字" * 4000  # 预算 3000 的 133%
    strict = text_snapshot(text, 3000, None, enforce_length=True)
    relaxed = text_snapshot(text, 3000, None, enforce_length=False)
    assert "正文字数" in strict["gate_violations"]
    assert "正文字数" not in relaxed["gate_violations"]


def test_evaluate_repair_does_not_fail_on_length_when_cap_disabled():
    before = "字" * 3600
    after = "字" * 3800
    strict = evaluate_repair(before, after, 3000, None, enforce_length=True)
    relaxed = evaluate_repair(before, after, 3000, None, enforce_length=False)
    strict_gate = next(c for c in strict["checks"] if c["name"] == "闸门")
    relaxed_gate = next(c for c in relaxed["checks"] if c["name"] == "闸门")
    assert strict_gate["ok"] is False
    assert relaxed_gate["ok"] is True


def test_stamp_quality_recomputes_continuity(monkeypatch):
    """返修改了正文：连续性结论必须重算，不能留空被读成 0 冲突。"""
    import app.routers.auto_repair as auto_repair

    monkeypatch.setattr(
        "app.generation.engine._run_continuity_check",
        lambda *a, **k: {"high": 2, "mid": 0, "low": 0},
    )
    target = SimpleNamespace(
        chapter_range="第3章", segment_no=3, quality_json=None)
    auto_repair._stamp_quality(
        target, "字" * 3000, 3000, {"x": 1}, None,
        db=object(), project=SimpleNamespace(id=1),
    )
    quality = json.loads(target.quality_json)
    assert quality["continuity_check"]["high"] == 2


def test_stamp_quality_survives_continuity_failure(monkeypatch):
    import app.routers.auto_repair as auto_repair

    def boom(*a, **k):
        raise RuntimeError("ledger down")

    monkeypatch.setattr("app.generation.engine._run_continuity_check", boom)
    target = SimpleNamespace(
        chapter_range="第3章", segment_no=3, quality_json=None)
    auto_repair._stamp_quality(
        target, "字" * 3000, 3000, {"x": 1}, None,
        db=object(), project=SimpleNamespace(id=1),
    )
    quality = json.loads(target.quality_json)
    assert "style_gate" in quality
    assert "continuity_check" not in quality
