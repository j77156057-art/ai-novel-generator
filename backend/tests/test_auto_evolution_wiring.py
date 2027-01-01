# -*- coding: utf-8 -*-
"""自进化接线：AI 腔归因到新维度。"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation import engine  # noqa: E402


def test_blame_dims_cover_new_dimensions_from_ai_flavor():
    used = [
        {"dim": "用词偏好", "hash": "h1"},
        {"dim": "语气正式度", "hash": "h2"},
        {"dim": "比喻与修辞", "hash": "h3"},
        {"dim": "段落过渡", "hash": "h4"},
        {"dim": "节奏控制", "hash": "h5"},
        {"dim": "幽默手法", "hash": "h6"},
        {"dim": "人物描写手法", "hash": "h7"},
    ]
    quality = {
        "style_gate": {"passed": True, "reasons": []},
        "ai_flavor_catalog": {"hits": [
            {"id": "t_jargon", "label": "抽象大词", "category": "tone",
             "count": 3},
            {"id": "p_uplift", "label": "段尾升华", "category": "prose",
             "count": 2},
        ]},
    }
    dims, reasons = engine._narrative_blame_dims(None, quality, used)
    assert {"用词偏好", "语气正式度", "比喻与修辞", "段落过渡",
            "节奏控制"} <= dims
    # 没有可信判据的维度不背锅。
    assert "幽默手法" not in dims
    assert "人物描写手法" not in dims
    assert any("ai_flavor" in reason for reason in reasons)


def test_blame_dims_include_gate_responsibility():
    used = [{"dim": "节奏控制", "hash": "h1"}, {"dim": "用词偏好", "hash": "h2"}]
    quality = {"style_gate": {"passed": False, "reasons": ["句长均值偏离"]}}
    dims, reasons = engine._narrative_blame_dims(None, quality, used)
    assert dims == {"节奏控制"}
    assert any(reason.startswith("gate:") for reason in reasons)


def test_rule_feedback_demotes_only_responsible_dims(monkeypatch):
    bumps = []

    def _bump(db, project_id, rule_hash, *, hit, reason, config):
        bumps.append((rule_hash, hit, reason))

    monkeypatch.setattr("app.style.rule_scoring._bump_rule_weight", _bump)

    class _DB:
        def commit(self):
            pass

    used = [
        {"dim": "用词偏好", "hash": "h1"},
        {"dim": "幽默手法", "hash": "h2"},
    ]
    quality = {
        "style_gate": {"passed": True},
        "ai_flavor_catalog": {"hits": [
            {"id": "t_jargon", "label": "抽象大词", "category": "tone",
             "count": 2},
        ]},
    }
    updated = engine._apply_narrative_rule_feedback(
        _DB(), SimpleNamespace(id=1), quality, used)
    assert updated == 1
    assert [item[0] for item in bumps] == ["h1"]
    assert bumps[0][1] is False
    assert "ai_flavor" in bumps[0][2]
