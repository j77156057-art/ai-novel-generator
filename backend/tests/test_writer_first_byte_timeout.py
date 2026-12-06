# -*- coding: utf-8 -*-
"""Writer 路径的首字节上限：零字节挂起不能拖满 960s 总预算。

背景（2026-12-06 第 31 章实测）：一次归属校正的分块调用「接了连接但一个字节
都不给」，因为 Writer 路径的 `first_byte_timeout` 是 None，只能等满
`writer_total_timeout`（960s）才报错——单次调用吃掉整章 35 分钟里的 16 分钟。

本文件钉住三件事：

1. Writer 路径的 provider 实例上 `first_byte_timeout` 是 300（不是 None）；
2. KG 抽取路径仍用自己的 120s，不被 Writer 的值污染；
3. `variant()` 是浅拷贝，关思考/改预算的变体继承同一个首字节上限。
"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.config import settings  # noqa: E402
from app.llm.provider import (  # noqa: E402
    CommandCodeChatProvider,
    _build_channel_provider,
)


def test_writer_first_byte_timeout_default_is_300():
    assert settings.writer_first_byte_timeout == 300


def test_writer_provider_gets_first_byte_timeout(monkeypatch):
    """Writer 路径必须带上首字节上限，否则零字节挂起会拖满 960s。"""
    monkeypatch.setattr(settings, "llm_provider", "command-code")
    monkeypatch.setattr(settings, "command_code_api_key", "k")
    provider = _build_channel_provider()
    assert isinstance(provider, CommandCodeChatProvider)
    assert provider.first_byte_timeout == 300
    # 总预算仍是 960s：首字节上限只约束「一个字节都不来」的阶段。
    assert provider.total_timeout == settings.writer_total_timeout


def test_kg_extract_keeps_its_own_first_byte_timeout(monkeypatch):
    """KG 抽取显式传 120s：不能被 Writer 的 300s 覆盖。"""
    monkeypatch.setattr(settings, "llm_provider", "command-code")
    monkeypatch.setattr(settings, "command_code_api_key", "k")
    provider = _build_channel_provider(
        provider="command-code", total_timeout=300, first_byte_timeout=120,
    )
    assert provider.first_byte_timeout == 120


def test_variant_inherits_first_byte_timeout(monkeypatch):
    """关思考变体（归属校正/文风改写走这条）必须继承首字节上限。"""
    monkeypatch.setattr(settings, "llm_provider", "command-code")
    monkeypatch.setattr(settings, "command_code_api_key", "k")
    provider = _build_channel_provider()
    variant = provider.variant(thinking_off=True, max_tokens=16000)
    assert variant.first_byte_timeout == 300
    assert variant.extra_body.get("reasoning_effort") == "off"
