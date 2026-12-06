# -*- coding: utf-8 -*-
"""超长初稿的重写调度：直接压缩，不再先跑整章重写。

锁的是调度契约，不是压缩质量：
- 初稿已超上限且开关默认开时，`_rewrite_rounds` 一次重写都不调，直接压缩；
- 开关关掉时回到旧行为（先重写，仍超再压缩）。
"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation import engine  # noqa: E402


def _prepare(monkeypatch, *, skip_oversize: bool) -> dict[str, int]:
    calls = {"rewrite": 0, "compress": 0}
    # 默认已改为「整章不卡字数」；本文件锁的是仍开启硬上限时的旧调度。
    monkeypatch.setattr(engine, "_chapter_length_cap_enabled", lambda: True)
    monkeypatch.setattr(
        engine, "settings",
        SimpleNamespace(
            rewrite_max_rounds=2,
            rewrite_stop_without_gain=True,
            rewrite_skip_oversize=skip_oversize,
        ),
    )
    monkeypatch.setattr(engine, "length_limits", lambda max_chars: {"max": 4800, "min": 3300})
    monkeypatch.setattr(engine, "_should_rewrite",
                        lambda text, forbidden, **kw: (True, ["too_long"]))
    monkeypatch.setattr(engine, "_coherence_reasons", lambda *a, **k: [])

    def fake_rewrite(*args, **kwargs):
        calls["rewrite"] += 1
        return "字" * 4700, {"round": 1}

    def fake_compression(provider, text, max_chars, dialogue_floor=None):
        calls["compress"] += 1
        return "字" * 4000, {
            "kind": "compression",
            "round": "compression",
            "accepted": True,
            "chars_before": 5000,
            "chars_after": 4000,
        }

    monkeypatch.setattr(engine, "_rewrite_with_evidence", fake_rewrite)
    monkeypatch.setattr(engine, "_compression_round", fake_compression)
    return calls


class _Provider:
    def summarize(self, text: str) -> str:
        return "summary"


def test_oversize_draft_skips_rewrite_and_compresses(monkeypatch):
    calls = _prepare(monkeypatch, skip_oversize=True)
    text, _summary, _info, rounds, path = engine._rewrite_rounds(
        None, None, {}, _Provider(), "字" * 5000, "old",
        {}, {"passed": False, "reasons": ["too_long"], "metrics": {}},
    )

    assert calls["rewrite"] == 0
    assert calls["compress"] == 1
    assert len(text) == 4000
    assert path["path"] == "compression"
    assert path["rewrite_skipped"] == "oversize"
    assert path["still_over_limit"] is False
    assert len(rounds) == 1


def test_toggle_off_keeps_old_rewrite_first_order(monkeypatch):
    calls = _prepare(monkeypatch, skip_oversize=False)
    text, _summary, _info, _rounds, path = engine._rewrite_rounds(
        None, None, {}, _Provider(), "字" * 5000, "old",
        {}, {"passed": False, "reasons": ["too_long"], "metrics": {}},
    )

    assert calls["rewrite"] >= 1
    assert path["rewrite_skipped"] is None
    assert len(text) <= 4800


def _stub_rewrite_call(monkeypatch, replies: list[str]) -> dict[str, int]:
    calls = {"n": 0}

    def fake_stream(_provider, _system, _user):
        calls["n"] += 1
        return [replies[min(calls["n"] - 1, len(replies) - 1)]]

    monkeypatch.setattr(engine, "_rewrite_prompt", lambda *a, **k: ("sys", "user"))
    monkeypatch.setattr(engine, "_selfcheck_enabled", lambda _project: False)
    monkeypatch.setattr(engine, "_stream_with_retry", fake_stream)
    return calls


def test_rewrite_retries_once_on_empty_reply(monkeypatch):
    """重写轮空返回不能一次就放弃：同请求重试一次，第二次可用就采用。"""
    calls = _stub_rewrite_call(monkeypatch, ["", "改写后的正文。" * 60])
    text = "原文。" * 200

    out, info = engine._rewrite_with_evidence(
        None, None, _Provider(), text, ["极短纯对白段占比过高"], None,
    )

    assert calls["n"] == 2
    assert out and out.startswith("改写后的正文")
    assert info["rewritten_chars"] == len(out)
    assert "failed" not in info


def test_rewrite_reports_reason_when_both_replies_unusable(monkeypatch):
    """两次都空：如实返回失败原因与回复规模，别只留一句 empty_rewrite。"""
    calls = _stub_rewrite_call(monkeypatch, ["", ""])
    text = "原文。" * 200

    out, info = engine._rewrite_with_evidence(
        None, None, _Provider(), text, ["极短纯对白段占比过高"], None,
    )

    assert calls["n"] == 2
    assert out is None
    assert info["failed"] is True
    assert info["error"] == "empty_rewrite"
    assert info["reply_chars"] == 0
    assert info["original_chars"] == len(text)

