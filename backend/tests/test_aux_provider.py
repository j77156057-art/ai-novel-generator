"""辅助调用走的快渠道：只在「写手单例」上替换，测试替身一律不动。

背景（2026-12-02，第 11 章 41.5 分钟）：素材工具轮与节点判定都跑在慢写手
渠道上，素材轮还撞了两次读超时。辅助调用改走 assistant 渠道。
"""
from __future__ import annotations

from app.generation import engine


class _Registry:
    def __init__(self, provider):
        self._provider = provider

    def get(self, role):
        assert role == "assistant"
        return self._provider


def _patch(monkeypatch, writer, aux):
    monkeypatch.setattr("app.llm.provider.get_llm_provider", lambda: writer)
    monkeypatch.setattr(
        "app.llm.registry.get_provider_registry", lambda: _Registry(aux)
    )


def test_swaps_for_writer_singleton_but_not_test_stub(monkeypatch):
    writer = object()
    aux = object()
    _patch(monkeypatch, writer, aux)
    assert engine._aux_provider(writer) is aux
    # 测试替身 / 调用方自带 provider：原样返回
    stub = object()
    assert engine._aux_provider(stub) is stub


def test_swaps_for_runtime_override_provider(monkeypatch):
    """运行时热覆盖构建的 provider 不是单例，但仍是真实渠道 → 必须替换。"""
    class RuntimeProvider:
        pass

    RuntimeProvider.__module__ = "app.llm.provider"
    writer_singleton = object()
    aux = object()
    _patch(monkeypatch, writer_singleton, aux)
    assert engine._aux_provider(RuntimeProvider()) is aux


def test_offline_fallback_keeps_writer(monkeypatch):
    class LocalFallbackLLMProvider:
        pass

    writer = object()
    _patch(monkeypatch, writer, LocalFallbackLLMProvider())
    assert engine._aux_provider(writer) is writer


def test_registry_failure_keeps_writer(monkeypatch):
    writer = object()
    monkeypatch.setattr("app.llm.provider.get_llm_provider", lambda: writer)

    def boom():
        raise RuntimeError("registry unavailable")

    monkeypatch.setattr("app.llm.registry.get_provider_registry", boom)
    assert engine._aux_provider(writer) is writer
