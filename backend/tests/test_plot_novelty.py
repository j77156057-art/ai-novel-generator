# -*- coding: utf-8 -*-
"""反水文质检：重复检测、节奏审计、弧线覆盖。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.plot_state.novelty import (  # noqa: E402
    audit_arc_coverage,
    audit_pacing,
    char_bigrams,
    find_repetitions,
    jaccard,
)


def test_char_bigram_jaccard_is_high_for_reworded_event():
    left = "陈默在旧仓库找到录音笔，林甜甜认出这是她父亲的遗物，两人因为真相争吵。"
    right = "陈默在旧仓库找到录音笔，林甜甜认出这是她父亲的遗物，两人又一次因为真相争吵。"
    assert jaccard(char_bigrams(left), char_bigrams(right)) > 0.8


def test_find_repetitions_flags_similar_chapters():
    events = [
        {"chapter": 1, "summary": "陈默去旧仓库找录音笔，林甜甜跟来，两人因为真相吵翻。"},
        {"chapter": 2, "summary": "苏晚把合同拍在桌上，要求周启明当场签字，周启明拒绝。"},
        {"chapter": 3, "summary": "陈默去旧仓库找录音笔，林甜甜跟来，两人又一次因为真相吵翻。"},
    ]
    hits = find_repetitions(events)
    assert [hit["chapter"] for hit in hits] == [3]
    assert hits[0]["similar_to"] == 1
    assert hits[0]["reason"] in ("事件重复", "开头重复")


def test_find_repetitions_allows_distinct_events():
    events = [
        {"chapter": 1, "summary": "陈默去旧仓库找录音笔，林甜甜跟来，两人因为真相吵翻。"},
        {"chapter": 2, "summary": "苏晚把合同拍在桌上，要求周启明当场签字，周启明拒绝。"},
        {"chapter": 3, "summary": "周启明连夜转移账本，陈默在码头拦下他，却放走了真正的收货人。"},
    ]
    assert find_repetitions(events) == []


def test_same_opening_with_different_events_is_not_repetition():
    """模板句开头相同、但事件完全不同，不能按重复阻断。"""
    events = [
        {
            "chapter": 1,
            "summary": "陈默决定先回奶茶店把账本收好再出门，路上遇见卖花的老太太，顺手帮她推车，耽误了半小时。",
        },
        {
            "chapter": 2,
            "summary": "陈默决定先回奶茶店把账本收好再报警，警车到之前他把杯墙最底层三只杯换成了空杯。",
        },
    ]
    assert find_repetitions(events) == []


def test_audit_pacing_flags_procedural_run():
    texts = [
        "他数了数剩下的钱，又看了看期限，明天赶路去下一个地方。"
        for _ in range(4)
    ]
    result = audit_pacing(texts)
    assert result["ok"] is False
    assert result["procedural_runs"][0]["length"] == 4


def test_audit_arc_coverage_flags_missing_chapters_and_empty_unit():
    plan = {
        "arcs": [
            {
                "start": 1,
                "end": 10,
                "peaks": [5, 9],
                "units": [
                    {"start": 1, "end": 5},
                    {"start": 6, "end": 10},
                ],
            }
        ]
    }
    events = [{"chapter": chapter, "summary": "事件"} for chapter in range(1, 6)]
    result = audit_arc_coverage(plan, events)
    assert result["ok"] is False
    types = {issue["type"] for issue in result["issues"]}
    assert "missing_chapters" in types
    assert "missing_peaks" in types
    assert "empty_unit" in types
