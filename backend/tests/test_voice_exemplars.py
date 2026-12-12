# -*- coding: utf-8 -*-
"""脱敏声纹样例：只对云边项目返回，且不包含参考书专名。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.style.voice_exemplars import voice_exemplars_for_project  # noqa: E402


class _Project:
    def __init__(self, ids):
        self.reference_novel_ids = ids


def test_returns_anonymized_exemplars():
    exs = voice_exemplars_for_project(_Project([10]))
    assert len(exs) == 7
    kinds = {e["para_kind"] for e in exs}
    assert {"dialogue", "mixed", "narrative"} <= kinds
    joined = "\n".join(e["text"] for e in exs)
    for name in ("刘十三", "程霜", "王莺莺", "云边镇", "老李头"):
        assert name not in joined
    assert all(e["source"] == "curated_voice" for e in exs)


def test_other_novel_gets_nothing():
    assert voice_exemplars_for_project(_Project([99])) == []


def test_env_switch_disables(monkeypatch):
    monkeypatch.setenv("DISABLE_VOICE_EXEMPLARS", "1")
    assert voice_exemplars_for_project(_Project([10])) == []
