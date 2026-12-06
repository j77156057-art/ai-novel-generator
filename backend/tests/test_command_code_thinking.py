# -*- coding: utf-8 -*-
"""command-code 思考档位：表、工厂、variant 三处必须一致（回归用例）。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.llm.provider import (  # noqa: E402
    CommandCodeChatProvider,
    _thinking_kwargs,
    build_provider,
)
from app.llm.thinking_models import (  # noqa: E402
    FLOOR_FULL,
    FLOOR_THINKS_LESS,
    THINK_TUNABLE,
    budget_floor,
    lookup,
    thinking_levels,
    thinking_mode,
)
from app.routers.settings import thinking_control_for  # noqa: E402

MODEL = "deepseek/deepseek-v4.1-flash"


def _provider(**kwargs) -> CommandCodeChatProvider:
    return CommandCodeChatProvider("k", None, MODEL, **kwargs)


def test_table_says_tunable_with_off_level():
    """2026-12-06 实测：认 reasoning_effort，off 能真正关掉思考。"""
    row = lookup("command-code", MODEL)
    assert row.thinking == THINK_TUNABLE
    assert row.budget_shared_with_thinking is True
    assert "off" in row.levels
    assert thinking_mode("command-code", MODEL) == "effort"
    assert thinking_levels("command-code", MODEL) == ("off", "low", "medium", "high")


def test_ui_offers_effort_control_not_unverified():
    c = thinking_control_for("command-code", MODEL)
    assert c["mode"] == "effort"
    assert c["field"] == "reasoning_effort"
    assert c["verification"] == "verified"
    assert "off" in c["levels"]


def test_default_effort_is_sent_even_when_caller_forgets():
    """不传档位时**必须**兜底 high：否则渠道默认档会把预算全花在思考上。"""
    p = _provider()
    assert p.extra_body.get("reasoning_effort") == "high"


def test_explicit_effort_is_passed_through():
    for level in ("off", "low", "medium", "high"):
        p = _provider(reasoning_effort=level)
        assert p.extra_body.get("reasoning_effort") == level


def test_thinking_off_maps_to_effort_off():
    p = _provider(thinking_off=True)
    assert p.extra_body.get("reasoning_effort") == "off"


def test_unknown_effort_falls_back_to_high():
    p = _provider(reasoning_effort="none")
    assert p.extra_body.get("reasoning_effort") == "high"


def test_variant_thinking_off_uses_reasoning_effort():
    """variant 不能沿用父类的 thinking 字段（本渠道不认）。"""
    p = _provider(reasoning_effort="high")
    off = p.variant(thinking_off=True)
    assert off.extra_body.get("reasoning_effort") == "off"
    assert "thinking" not in off.extra_body
    # 原实例不受影响
    assert p.extra_body.get("reasoning_effort") == "high"


def test_variant_keeps_effort_when_not_turning_off():
    p = _provider(reasoning_effort="medium")
    same = p.variant()
    assert same.extra_body.get("reasoning_effort") == "medium"


def test_thinking_kwargs_translates_levels():
    assert _thinking_kwargs("command-code", MODEL, "off") == {"reasoning_effort": "off"}
    assert _thinking_kwargs("command-code", MODEL, "high") == {"reasoning_effort": "high"}
    assert _thinking_kwargs("command-code", MODEL, "") == {}


def test_budget_floor_off_needs_no_floor():
    """off 真的关掉了思考 ⇒ 不需要预算地板。"""
    assert budget_floor("command-code", MODEL, effort="off") is None
    assert budget_floor("command-code", MODEL, thinking_off=True) is None


def test_budget_floor_for_thinking_levels():
    for level in ("low", "medium", "high"):
        assert budget_floor("command-code", MODEL, effort=level) == FLOOR_THINKS_LESS
    # 不传档位 = 最坏情况
    assert budget_floor("command-code", MODEL) == FLOOR_FULL


def test_build_provider_passes_effort():
    p = build_provider("command-code", "k", MODEL, reasoning_effort="off")
    assert isinstance(p, CommandCodeChatProvider)
    assert p.extra_body.get("reasoning_effort") == "off"
