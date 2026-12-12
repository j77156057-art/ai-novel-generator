# -*- coding: utf-8 -*-
"""删章测试：提示词边界、回执校验、汇总结果。"""
from __future__ import annotations

import json
import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa.deletion_test import (  # noqa: E402
    build_compression_prompt,
    build_deletion_prompt,
    build_score_prompt,
    compression_test,
    deletion_test,
    parse_compression_reply,
    parse_deletion_reply,
    parse_score_reply,
    score_block,
)

OUTLINE = [
    f"第{i}章《标题{i}》：陈默去站点查第{i}单，周大勇报路线，两人决定先盯人。"
    for i in range(1, 21)
]


class _Provider:
    def __init__(self, reply: str):
        self.reply = reply
        self.last_usage = {"total_tokens": 123}
        self.model = "test-model"

    def chat(self, system: str, user: str, **kwargs) -> str:
        return self.reply


def test_prompt_marks_only_target_range():
    prompt = build_deletion_prompt("测试书", OUTLINE, 11, 15, before=2, after=1)
    assert "只判第 11–15 章" in prompt
    assert "第11章【待判】" in prompt
    assert "第15章【待判】" in prompt
    assert "第10章（参照）" in prompt
    assert "第16章（参照）" in prompt
    assert "第17章" not in prompt


def test_parse_drops_invalid_rows():
    raw = json.dumps({"chapters": [
        {"chapter": 11, "verdict": "KEEP", "value": "主线推进",
         "evidence": "陈默去站点"},
        {"chapter": 9, "verdict": "DELETE", "value": "越界",
         "evidence": "越界"},
        {"chapter": 12, "verdict": "MAYBE", "value": "未知判定",
         "evidence": "原文"},
        {"chapter": 13, "verdict": "DELETE", "value": "没证据",
         "evidence": ""},
        {"chapter": 14, "verdict": "MERGE", "value": "可合并",
         "evidence": "原文", "merge_into": 15},
        {"chapter": 15, "verdict": "MERGE", "value": "合并目标越界",
         "evidence": "原文", "merge_into": 99},
    ]}, ensure_ascii=False)
    rows = parse_deletion_reply(raw, 11, 15)
    assert [row["chapter"] for row in rows] == [11, 14]
    assert rows[1]["merge_into"] == 15


def test_deletion_test_aggregates_verdicts():
    reply = json.dumps({"chapters": [
        {"chapter": 11, "verdict": "KEEP", "value": "新单",
         "evidence": "第11章原文"},
        {"chapter": 12, "verdict": "DELETE", "value": "重复第11章",
         "evidence": "第12章原文"},
        {"chapter": 13, "verdict": "MERGE", "value": "可并入14",
         "evidence": "第13章原文", "merge_into": 14},
    ]}, ensure_ascii=False)
    result = deletion_test(_Provider(reply), "测试书", OUTLINE, 11, 13)
    assert result["delete"] == [12]
    assert result["merge"] == [{"chapter": 13, "merge_into": 14}]
    assert result["keep"] == [11]
    assert result["missing"] == []
    assert result["total_tokens"] == 123


def test_deletion_test_reports_missing_chapters():
    reply = json.dumps({"chapters": [
        {"chapter": 11, "verdict": "KEEP", "value": "新单",
         "evidence": "第11章原文"},
    ]}, ensure_ascii=False)
    result = deletion_test(_Provider(reply), "测试书", OUTLINE, 11, 13)
    assert result["missing"] == [12, 13]


def test_compression_prompt_forces_target():
    prompt = build_compression_prompt("测试书", OUTLINE, 11, 20, 5)
    assert "必须保留 5 章" in prompt
    assert "第11章" in prompt
    assert "第20章" in prompt


def test_parse_compression_computes_drop():
    raw = json.dumps({
        "keep": [
            {"chapter": 11, "absorbs": [12], "reason": "关键决定"},
            {"chapter": 13, "absorbs": [99], "reason": "新线索"},
            {"chapter": 13, "absorbs": [], "reason": "重复条目"},
        ],
        "summary_before": "查单",
        "summary_after": "查单并定人",
    }, ensure_ascii=False)
    parsed = parse_compression_reply(raw, 11, 15)
    assert [row["chapter"] for row in parsed["keep"]] == [11, 13]
    assert parsed["keep"][0]["absorbs"] == [12]
    assert parsed["drop"] == [14, 15]
    assert parsed["summary_after"] == "查单并定人"


def test_compression_test_flags_short_target():
    reply = json.dumps({
        "keep": [{"chapter": 11, "absorbs": [12, 13], "reason": "保留"}],
        "summary_before": "十查",
        "summary_after": "一查",
    }, ensure_ascii=False)
    result = compression_test(
        _Provider(reply), "测试书", OUTLINE, 11, 20, target=5)
    assert result["keep"] == [11]
    assert result["absorbs"] == {11: [12, 13]}
    assert result["keeps_target"] is False
    assert result["drop"] == [14, 15, 16, 17, 18, 19, 20]


def test_score_prompt_forbids_mechanical_pairing():
    prompt = build_score_prompt("测试书", OUTLINE, 11, 20)
    assert "不要按奇偶或顺序机械配对" in prompt
    assert "至少 2 章不高于 2 分" in prompt


def test_parse_score_drops_invalid_rows():
    raw = json.dumps({"chapters": [
        {"chapter": 11, "score": 4, "loss": "新线索", "merge_into": None},
        {"chapter": 12, "score": 6, "loss": "分数越界", "merge_into": 13},
        {"chapter": 13, "score": 2, "loss": "", "merge_into": 14},
        {"chapter": 14, "score": 2, "loss": "只写反应", "merge_into": 15},
        {"chapter": 99, "score": 1, "loss": "越界", "merge_into": 98},
    ]}, ensure_ascii=False)
    rows = parse_score_reply(raw, 11, 15)
    assert [row["chapter"] for row in rows] == [11, 14]
    assert rows[1]["merge_into"] == 15


def test_score_block_collects_weak_chapters():
    reply = json.dumps({"chapters": [
        {"chapter": 11, "score": 5, "loss": "关键转折"},
        {"chapter": 12, "score": 2, "loss": "只写群内反应", "merge_into": 11},
        {"chapter": 13, "score": 3, "loss": "确认前文"},
    ], "summary": "查单"}, ensure_ascii=False)
    result = score_block(_Provider(reply), "测试书", OUTLINE, 11, 13)
    assert result["weak"] == [12]
    assert result["missing"] == []
    assert result["scores"][0]["score"] == 5
