# -*- coding: utf-8 -*-
"""剧情状态引擎：分类、审计、校验与契约。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.plot_state import (  # noqa: E402
    CORE_CATEGORIES,
    audit_blocks,
    audit_chapters,
    audit_events,
    classify_categories,
    find_procedural_runs,
    state_contract,
    validate_text,
)


def test_classify_detects_core_categories():
    categories = classify_categories("陈默发现林甜甜背叛了他，决定把伞接过来。")
    assert "knowledge" in categories
    assert "relationship" in categories
    assert "goal" in categories
    assert "resource" in categories


def test_classify_detects_explicit_long_form_reversal_words():
    categories = classify_categories("计划落空，幕后安排暴露，局势发生逆转。")
    assert "reversal" in categories


def test_audit_reports_zero_core_and_procedural():
    report = audit_chapters([
        "杯底日期只剩三天。",
        "陈默发现师父的秘密，决定去查。",
        "顾长生把伞递给他。",
    ])
    assert report.total == 3
    assert report.avg_categories == 2.0
    assert report.avg_core_categories == 1.0
    assert report.zero == 0
    assert report.ge3 == 1
    assert report.core == 1
    assert report.procedural_only == 2
    assert report.rates["resource"] == 66.7
    assert report.rates["goal"] == 33.3
    assert report.rates["relationship"] == 33.3
    assert report.rates["knowledge"] == 33.3


def test_validate_rejects_procedural_only():
    result = validate_text("杯底日期只剩三天，陈默把杯锁进柜子。")
    assert result["ok"] is False
    assert "缺少核心状态（目标/关系/知识/力量）" in result["reasons"]
    assert all(item not in CORE_CATEGORIES for item in result["categories"])


def test_validate_accepts_core_change():
    result = validate_text("陈默发现林甜甜背叛了他，决定把伞接过来。")
    assert result["ok"] is True
    assert any(item in CORE_CATEGORIES for item in result["categories"])


def test_find_procedural_runs():
    report = audit_chapters([
        "杯底日期只剩三天。",
        "杯底日期只剩两天。",
        "杯底日期只剩一天。",
        "陈默发现真相，决定去查。",
    ])
    runs = find_procedural_runs(report, max_run=2)
    assert runs == [{"start": 1, "end": 3, "length": 3}]


def test_audit_blocks_requires_relationship_and_knowledge():
    report = audit_chapters([
        "陈默决定去查，突然发现线索，杯底日期只剩三天。"
        for _ in range(10)
    ])
    blocks = audit_blocks(report)
    assert len(blocks) == 1
    assert blocks[0]["ok"] is False
    assert any("关系变化" in item for item in blocks[0]["failures"])


def test_audit_blocks_passes_with_core_changes():
    report = audit_chapters([
        "陈默发现真相，决定去查，林甜甜信任他，伞突然发烫。"
        for _ in range(10)
    ])
    blocks = audit_blocks(report)
    assert blocks[0]["ok"] is True


def test_audit_blocks_detects_procedural_run():
    texts = [
        "杯底日期只剩三天。",
        "杯底日期只剩两天。",
        "杯底日期只剩一天。",
    ] + [
        "陈默发现真相，决定去查，林甜甜信任他，伞突然发烫。"
        for _ in range(7)
    ]
    blocks = audit_blocks(audit_chapters(texts))
    assert blocks[0]["ok"] is False
    assert any("连续流程章" in item for item in blocks[0]["failures"])


def test_audit_events_keeps_chapter_numbers():
    report = audit_events([
        {"chapter": 35, "summary": "陈默发现真相，决定去查。"},
        {"chapter": 36, "summary": "林甜甜信任他，伞突然发烫。"},
    ])
    assert [item.chapter for item in report.chapters] == [35, 36]
    blocks = audit_blocks(report)
    assert blocks[0]["start"] == 35
    assert blocks[0]["end"] == 36


def test_state_contract_contains_targets():
    text = state_contract()
    assert "每章至少改变 2 类状态" in text
    assert "关系" in text
    assert "流程章" in text
    assert "参考长篇" in text
