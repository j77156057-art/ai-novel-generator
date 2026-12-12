# -*- coding: utf-8 -*-
"""第二层补维：抽样下标、回执过滤、只补空维度。"""
from __future__ import annotations

import json
import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.style.deep_dims import (  # noqa: E402
    DEEP_DIMENSIONS,
    _stamp,
    build_deep_dims_prompt,
    merge_deep_dims,
    missing_dimensions,
    parse_deep_dims_reply,
    pick_even_indices,
)


def test_pick_even_indices_is_deterministic():
    indices = pick_even_indices(100, 8)
    assert len(indices) == 8
    assert indices[0] == 0 and indices[-1] == 99
    assert indices == sorted(set(indices))


def test_prompt_lists_all_dimensions():
    prompt = build_deep_dims_prompt(
        "测试书", [{"chapter": 1, "text": "陈默说：这杯我请。"}])
    for dim in DEEP_DIMENSIONS:
        assert dim in prompt
    assert "第1章片段" in prompt


def test_prompt_includes_adopted_dimension_definition():
    prompt = build_deep_dims_prompt(
        "测试书", [{"chapter": 2, "text": "原文片段"}],
        [{"name": "符号化反应", "definition": "用标点独立成段表达无语"}])
    assert "符号化反应：用标点独立成段表达无语" in prompt
    assert "提炼 6 个维度" in prompt
    assert '"符号化反应"' in prompt


def test_parse_filters_invalid_and_caps():
    items = [
        {"rule": f"规则{i}", "evidence": "原文"} for i in range(12)
    ]
    raw = json.dumps({"rules": {
        "幽默手法": items,
        "比喻与修辞": [{"rule": "", "evidence": "原文"}],
        "用词偏好": [{"rule": "偏爱短动词", "evidence": ""}],
        "未知维度": [{"rule": "x", "evidence": "y"}],
    }}, ensure_ascii=False)
    parsed = parse_deep_dims_reply(raw)
    assert len(parsed["幽默手法"]) == 8
    assert "比喻与修辞" not in parsed
    assert "用词偏好" not in parsed
    assert "未知维度" not in parsed


def test_parse_accepts_adopted_dimensions_only_when_allowed():
    raw = json.dumps({"rules": {
        "符号化反应": [{"rule": "用问号独立成段", "evidence": "？"}],
    }}, ensure_ascii=False)
    assert "符号化反应" not in parse_deep_dims_reply(raw)
    parsed = parse_deep_dims_reply(
        raw, list(DEEP_DIMENSIONS) + ["符号化反应"])
    assert parsed["符号化反应"][0]["rule"] == "用问号独立成段"


def test_merge_only_fills_empty_dimensions():
    profile = {
        "rules": {"幽默手法": [{"rule": "已有规则", "evidence": "旧"}]},
    }
    parsed = {
        "幽默手法": [{"rule": "新规则", "evidence": "新"}],
        "用词偏好": [{"rule": "偏爱短句", "evidence": "原文"}],
    }
    merged = merge_deep_dims(profile, parsed)
    assert merged["rules"]["幽默手法"][0]["rule"] == "已有规则"
    assert merged["rules"]["用词偏好"][0]["rule"] == "偏爱短句"
    assert merged["deep_dims"]["filled"] == ["用词偏好"]
    assert "比喻与修辞" in merged["deep_dims"]["missing"]


def test_missing_dimensions_reports_only_empty():
    profile = {"rules": {
        "幽默手法": [{"rule": "已有"}],
        "用词偏好": [],
    }}
    missing = missing_dimensions(profile)
    assert "幽默手法" not in missing
    assert "用词偏好" in missing
    assert len(missing) == len(DEEP_DIMENSIONS) - 1
    full = {"rules": {dim: [{"rule": "有"}] for dim in DEEP_DIMENSIONS}}
    assert missing_dimensions(full) == []
    # 已采纳的动态维度同样参与缺维判定。
    assert missing_dimensions(full, ["符号化反应"]) == ["符号化反应"]


def test_fill_deep_dimensions_makes_single_call(monkeypatch):
    from app.style import deep_dims as mod

    monkeypatch.setattr(
        mod, "sample_excerpts",
        lambda db, novel_id, limit=8: [
            {"chapter": 3, "text": "陈默说：走吧。然后笑了。"}])

    captured: dict[str, str] = {}

    class _Provider:
        last_usage = {"total_tokens": 120}

        def chat(self, system, prompt, temperature=0.0):
            captured["prompt"] = prompt
            return json.dumps({"rules": {
                "幽默手法": [
                    {"rule": "用错位反应造笑点", "evidence": "陈默说：走吧。"}],
                "用词偏好": [
                    {"rule": "偏爱短动词", "evidence": "然后笑了。"}],
                "符号化反应": [
                    {"rule": "用标点独立成段", "evidence": "然后笑了。"}],
            }}, ensure_ascii=False)

    class _DB:
        def get(self, model, pid):
            return SimpleNamespace(
                id=pid, title="测试书", reference_novel_ids=[7])

    merged, report = mod.fill_deep_dimensions(
        _DB(), 1, {"rules": {}}, _Provider(),
        extra_dims=[{"name": "符号化反应", "definition": "用标点表达无语"}])
    assert report["status"] == "filled"
    assert report["calls"] == 1
    assert report["total_tokens"] == 120
    assert report["dimensions"] == 6
    assert set(report["filled"]) == {"幽默手法", "用词偏好", "符号化反应"}
    assert "符号化反应：用标点表达无语" in captured["prompt"]
    assert "（证据：陈默说：走吧。）" in merged["rules"]["幽默手法"][0]["rule"]
    assert merged["rules"]["幽默手法"][0]["chapter_no"] == 3
    assert merged["rules"]["符号化反应"][0]["chapter_no"] == 3


def test_stamp_adds_inline_evidence_and_chapter():
    items = [{"rule": "偏爱短句", "evidence": "他说：原文短句。"}]
    samples = [{"chapter": 5, "text": "他说：原文短句。然后走了。"}]
    stamped = _stamp(items, samples, 7)
    assert stamped[0]["chapter_no"] == 5
    assert stamped[0]["novel_id"] == 7
    assert "（证据：他说：原文短句。）" in stamped[0]["rule"]
