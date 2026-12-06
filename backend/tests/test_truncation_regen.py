# -*- coding: utf-8 -*-
"""截断重生成：必须读重生成 provider 的 finish_reason，并正确接受/降级。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation.engine import _regenerate_if_truncated  # noqa: E402


class _Provider:
    def __init__(self, finish_reason):
        self.last_finish_reason = finish_reason


def test_accepts_regen_when_not_truncated():
    primary = _Provider("length")
    regen = _Provider("stop")
    text, info = _regenerate_if_truncated(
        primary, "半截正文", "length",
        lambda: "完整正文",
        regen_provider=regen,
    )
    assert text == "完整正文"
    assert info["accepted_regenerated"] is True
    assert info["regen_finish_reason"] == "stop"


def test_degrades_when_regen_also_truncated():
    primary = _Provider("length")
    regen = _Provider("length")
    text, info = _regenerate_if_truncated(
        primary, "半截正文", "length",
        lambda: "还是半截",
        regen_provider=regen,
    )
    assert text == "半截正文"
    assert info["accepted_regenerated"] is False
    assert info["degrade_reason"] == "regenerated_but_still_truncated"


def test_noop_when_not_truncated():
    primary = _Provider("stop")
    text, info = _regenerate_if_truncated(
        primary, "完整正文", "stop", lambda: "不该被调用")
    assert text == "完整正文"
    assert info["regenerated"] is False
