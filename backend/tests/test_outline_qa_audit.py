# -*- coding: utf-8 -*-
"""语义审计器：分块、解析过滤、缓存与失败处理。"""
from __future__ import annotations

import json
import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa.audit import (  # noqa: E402
    AuditCache,
    audit_outline,
    build_audit_prompt,
    parse_audit_issues,
)


def _outline(n: int) -> list[str]:
    return [f"第{i}章《章{i}》：事件{i}推进" for i in range(1, n + 1)]


class _Provider:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls: list[str] = []
        self.kwargs: list[dict] = []

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls.append(user)
        self.kwargs.append(kwargs)
        return self.reply


class _SequenceProvider:
    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls += 1
        return self.replies.pop(0)


class _FailingProvider:
    def chat(self, system: str, user: str, **kwargs) -> str:
        raise RuntimeError("模型不可用")


def test_build_audit_prompt_contains_range_and_context():
    prompt = build_audit_prompt("测试书", _outline(5), 2, 3, overlap=1)
    assert "第 2–3 章" in prompt
    assert "第1章" in prompt
    assert "第4章" in prompt
    assert "第5章" not in prompt
    assert "证据规则" in prompt
    assert '"evidence"' in prompt


def test_parse_filters_out_of_range_unknown_and_low():
    raw = json.dumps({
        "issues": [
            {"chapter": 1, "type": "filler", "severity": "high",
             "reason": "越界", "evidence": "第1章：…"},
            {"chapter": 3, "type": "filler", "severity": "high",
             "reason": "原地解释", "evidence": "第3章：原地解释"},
            {"chapter": 4, "type": "weird", "severity": "high",
             "reason": "未知类型", "evidence": "第4章：…"},
            {"chapter": 4, "type": "repetitive", "severity": "low",
             "reason": "低严重度", "evidence": "第3章：…；第4章：…"},
            {"chapter": 3, "type": "filler", "severity": "high",
             "reason": "原地解释", "evidence": "第3章：原地解释"},
            {"chapter": 3, "type": "repetitive", "severity": "medium",
             "reason": "", "evidence": "第3章：…"},
        ]
    }, ensure_ascii=False)
    issues = parse_audit_issues(raw, 2, 4)
    assert len(issues) == 1
    assert issues[0].chapter == 3
    assert issues[0].evidence == "第3章：原地解释"
    assert issues[0].source == "llm"


def test_parse_accepts_semantic_duplicate():
    raw = json.dumps({
        "issues": [
            {"chapter": 2, "type": "semantic_duplicate", "severity": "high",
             "reason": "同一事件换说法",
             "evidence": "第1章：他去开门；第2章：他又去开门"},
        ]
    }, ensure_ascii=False)
    issues = parse_audit_issues(raw, 1, 3)
    assert len(issues) == 1
    assert issues[0].type == "semantic_duplicate"


def test_parse_drops_issue_without_evidence():
    raw = json.dumps({
        "issues": [
            {"chapter": 2, "type": "timeline", "severity": "high",
             "reason": "时间倒退"},
            {"chapter": 3, "type": "filler", "severity": "medium",
             "reason": "没有推进", "evidence": ""},
        ]
    }, ensure_ascii=False)
    assert parse_audit_issues(raw, 1, 3) == []


def test_audit_outline_chunks_and_collects_issues():
    outline = _outline(250)
    payload = json.dumps({
        "issues": [
            {"chapter": i, "type": "filler", "severity": "high",
             "reason": f"第{i}章无推进", "evidence": f"第{i}章：事件{i}推进"}
            for i in range(1, 251)
        ]
    }, ensure_ascii=False)
    provider = _Provider(payload)
    result = audit_outline(provider, "测试书", outline, chunk_size=100)
    assert result["chunks"] == 3
    assert len(result["failed_chunks"]) == 0
    assert len(result["issues"]) == 250


def test_audit_outline_cache_hits_without_second_provider_call():
    outline = _outline(150)
    payload = json.dumps({
        "issues": [
            {"chapter": i, "type": "filler", "severity": "high",
             "reason": f"第{i}章无推进", "evidence": f"第{i}章：事件{i}推进"}
            for i in range(1, 151)
        ]
    }, ensure_ascii=False)
    provider = _Provider(payload)
    cache = AuditCache()
    first = audit_outline(provider, "测试书", outline, chunk_size=100, cache=cache)
    calls = len(provider.calls)
    assert calls == 2
    assert first["cached_chunks"] == 0

    second = audit_outline(provider, "测试书", outline, chunk_size=100, cache=cache)
    assert len(provider.calls) == calls
    assert second["cached_chunks"] == 2
    assert len(second["issues"]) == 150


def test_audit_outline_records_failed_chunk():
    result = audit_outline(
        _FailingProvider(), "测试书", _outline(30), chunk_size=20, retries=0)
    assert result["chunks"] == 2
    assert len(result["failed_chunks"]) == 2
    assert result["issues"] == []


def test_audit_outline_uses_zero_temperature():
    provider = _Provider(json.dumps({"issues": []}))
    audit_outline(provider, "测试书", _outline(10), chunk_size=10)
    assert provider.kwargs[0]["temperature"] == 0.0


def test_audit_outline_passes_union_dedups_by_chapter_type():
    payload_a = json.dumps({"issues": [
        {"chapter": 3, "type": "filler", "severity": "high",
         "reason": "A", "evidence": "第3章：原地打转"},
        {"chapter": 4, "type": "filler", "severity": "high",
         "reason": "A4", "evidence": "第4章：原地打转"},
    ]}, ensure_ascii=False)
    payload_b = json.dumps({"issues": [
        {"chapter": 3, "type": "filler", "severity": "high",
         "reason": "B", "evidence": "第3章：还是原地打转"},
        {"chapter": 5, "type": "repetitive", "severity": "high",
         "reason": "B5", "evidence": "第4章：…；第5章：…"},
    ]}, ensure_ascii=False)
    provider = _SequenceProvider([payload_a, payload_b])
    result = audit_outline(
        provider, "测试书", _outline(10), chunk_size=10, passes=2)
    assert provider.calls == 2
    assert sorted(
        (issue.chapter, issue.type) for issue in result["issues"]
    ) == [(3, "filler"), (4, "filler"), (5, "repetitive")]


def test_audit_cache_roundtrip(tmp_path):
    path = tmp_path / "cache.json"
    cache = AuditCache(str(path))
    cache.set("key", [])
    cache.save()
    loaded = AuditCache(str(path))
    assert loaded.get("key") == []


def test_parse_malformed_json_raises():
    with pytest.raises(ValueError):
        parse_audit_issues("没有 JSON", 1, 2)
