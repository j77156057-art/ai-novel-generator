# -*- coding: utf-8 -*-
"""回放合成原型：块级聚合、去重、aux 跳过与覆盖率对比。"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.style.replay import (  # noqa: E402
    aggregate_voice,
    build_archive_payload,
    coverage,
    replay_from_rows,
)


def _row(payload, start=None, end=None):
    return SimpleNamespace(
        payload=payload, chapter_start=start, chapter_end=end)


def test_replay_dedupes_and_skips_aux():
    rule = {"rule": "用短句推进冲突", "novel_id": 7, "chapter_no": 1}
    rows = [
        _row({"rules": {"节奏控制": [rule]}, "forbidden": {}, "rejected": 1}, 1, 5),
        _row({"rules": {"节奏控制": [rule], "对白风格": [
            {"rule": "对白短促", "novel_id": 7, "chapter_no": 6}]},
            "forbidden": {"禁用转折词": ["然而"]}, "rejected": 0}, 6, 10),
        _row({"voice": {"角色": "陈默"}}),
    ]
    result = replay_from_rows(rows)
    assert result["chunks"] == 2
    assert result["aux_chunks"] == 1
    assert result["rule_count"] == 2
    assert result["forbidden_count"] == 1
    assert result["rejected"] == 1
    assert result["chapters"] == 10


def test_replay_merges_voice_and_drift_aux():
    rows = [
        _row({"voices": [
            {"rule": "陈默：短句、少解释", "novel_id": 7, "chapter_no": 3165},
            {"rule": "陈默：短句、少解释", "novel_id": 7, "chapter_no": 3165},
        ]}),
        _row({"rules": [
            {"rule": "整体趋势：对白变少、段落更碎", "novel_id": 7, "chapter_no": 0},
        ]}),
    ]
    result = replay_from_rows(rows)
    assert result["aux_chunks"] == 2
    assert result["chunks"] == 0
    assert result["rules"]["角色声音词典"] == [
        {"rule": "陈默：短句、少解释", "novel_id": 7, "chapter_no": 3165},
    ]
    assert result["rules"]["文风漂移分析"][0]["rule"].startswith("整体趋势")


def test_coverage_reports_overlap_and_recall():
    replay = {"rules": {"对白风格": [{"rule": "甲"}, {"rule": "乙"}]}}
    reference = {"rules": {"对白风格": [{"rule": "乙"}, {"rule": "丙"}]}}
    rows = coverage(replay, reference)
    assert rows == [{
        "dimension": "对白风格",
        "replay": 2,
        "reference": 2,
        "overlap": 1,
        "replay_only": 1,
        "reference_only": 1,
        "recall": 0.5,
    }]


def test_coverage_handles_missing_dimension():
    rows = coverage({"rules": {}}, {"rules": {"场景构建": [{"rule": "甲"}]}})
    assert rows[0]["replay"] == 0
    assert rows[0]["recall"] == 0.0


def test_aggregate_voice_keeps_longest_per_character():
    replay = {"rules": {"角色声音词典": [
        {"rule": "陈默：短句"},
        {"rule": "陈默：短句为主，解释计划时会铺陈"},
        {"rule": "林甜甜：语气轻快"},
    ]}}
    result = aggregate_voice(replay)
    voices = result["rules"]["角色声音词典"]
    assert len(voices) == 2
    assert any("解释计划时会铺陈" in voice["rule"] for voice in voices)


def test_build_archive_payload_marks_source():
    replay = {
        "rules": {"对白风格": [{"rule": "甲"}]},
        "forbidden": {},
        "chapters": 10,
        "rule_count": 1,
        "forbidden_count": 0,
        "chunks": 2,
        "aux_chunks": 0,
        "rejected": 0,
    }
    profile = build_archive_payload(
        replay, project_id=6, source_ids=[7], scope="abc")
    assert profile["source"] == "replay"
    assert profile["tier"] == "replay"
    assert profile["fingerprint"]["scope"] == "abc"
    assert profile["rules"]["对白风格"]
