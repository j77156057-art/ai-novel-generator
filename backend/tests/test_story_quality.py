# -*- coding: utf-8 -*-
"""结构化章纲、承诺账本、跨章裁决、读者评审四个模块的单元测试。"""
from __future__ import annotations

import json
import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa import promise, structure_gate  # noqa: E402
from app.outline_qa.promise import apply_resolved, promise_block  # noqa: E402
from app.outline_qa.reader_critic import (  # noqa: E402
    parse_reader_reply,
    reader_review,
)
from app.outline_qa.retrieval import (  # noqa: E402
    build_pairs,
    judge_duplicates,
    parse_judge_reply,
    similar_chapters,
)
from app.outline_qa.structure_gate import (  # noqa: E402
    extract_structures,
    parse_structure_reply,
    structure_problems,
)

VALID_SUMMARY = (
    "陈默在仓库后门找到林甜甜，决定不再重复表白，而是把后门钥匙塞进她手里。"
    "林甜甜发现钥匙上刻着旧店地址，查清这是外婆留下的备用门，心里第一次觉得"
    "他是在和她并肩，而不是替她做主。两人约好第二天一起去旧店，赵小满在群里"
    "提醒灰伞人正在找这把钥匙。陈默答应先不惊动灰伞人，林甜甜主动把钥匙收进"
    "送行簿，说这次由她来保管。"
)

OUTLINE = [
    "第1章《起》：陈默在奶茶店看见林甜甜头顶倒计时，决定先守店查清来源。",
    "第2章《承》：周大勇在站点承认黑伞下单，陈默把路线记进本子。",
    "第3章《转》：陈默在旧仓找到半截伞骨，顾长生认出这是老赵留下的记号。",
    "第4章《合》：陈默把伞骨交给林甜甜，两人决定第二天去旧店。",
]


class _Provider:
    def __init__(self, reply: str):
        self.reply = reply
        self.last_usage = {"total_tokens": 66}

    def chat(self, system: str, user: str, **kwargs) -> str:
        return self.reply


def test_parse_structure_drops_invalid_rows():
    raw = json.dumps({"chapters": [
        {"chapter": 2, "event": "陈默查单", "new_info": "黑伞下单",
         "decision": "先盯人", "state_change": ["knowledge", "goal"]},
        {"chapter": 99, "event": "越界", "new_info": "x",
         "state_change": ["goal"]},
        {"chapter": 3, "event": "找伞骨", "new_info": "",
         "state_change": ["knowledge", "bad"]},
        {"chapter": 3, "event": "重复章号", "new_info": "y",
         "state_change": ["goal"]},
    ]}, ensure_ascii=False)
    rows = parse_structure_reply(raw, 2, 4)
    assert [row["chapter"] for row in rows] == [2, 3]
    assert rows[1]["state_change"] == ["knowledge"]


def test_structure_problems_flags_empty_and_repeat():
    reasons = structure_problems({
        "event": "", "new_info": "", "decision": "先盯人",
        "state_change": ["knowledge"],
    }, {"decision": "先盯人"})
    assert any("event" in reason for reason in reasons)
    assert any("new_info" in reason for reason in reasons)
    assert any("state_change" in reason for reason in reasons)
    assert any("decision" in reason for reason in reasons)


def test_extract_structures_reports_missing_chapters():
    reply = json.dumps({"chapters": [
        {"chapter": 2, "event": "查单", "new_info": "黑伞下单",
         "decision": "先盯人", "state_change": ["knowledge", "goal"]},
    ]}, ensure_ascii=False)
    result = extract_structures(_Provider(reply), "测试书", OUTLINE, 2, 4)
    assert result["missing"] == [3, 4]
    assert 3 in result["problems"] and 4 in result["problems"]
    assert 2 not in result["problems"]


def test_structure_gate_skips_short_range():
    project = SimpleNamespace(outline=OUTLINE, plot_bible={}, title="测试书")
    result = structure_gate.structure_gate(
        SimpleNamespace(commit=lambda: None), project, _Provider("{}"), 2, 2)
    assert result["status"] == "skipped"


def test_repair_flagged_rewrites_and_applies(monkeypatch, tmp_path):
    monkeypatch.setattr(
        structure_gate, "_drop_block_regressions", lambda *a, **k: None)
    applied: dict = {}

    def fake_apply(db, project, bible, outline, summaries, titles):
        applied.update(summaries)

    monkeypatch.setattr(structure_gate, "_apply_summaries", fake_apply)
    project = SimpleNamespace(
        id=1, title="测试书", outline=list(OUTLINE),
        plot_bible={"outline_agent": {"characters": [
            {"name": "陈默"}, {"name": "林甜甜"},
            {"name": "赵小满"}, {"name": "周大勇"},
        ]}},
    )
    provider = _Provider(json.dumps(
        {"chapter": 2, "summary": VALID_SUMMARY}, ensure_ascii=False))
    result = structure_gate.repair_flagged(
        SimpleNamespace(commit=lambda: None), project, provider, 1, 4,
        {2: ["new_info 为空"]}, backup_dir=tmp_path,
    )
    assert result["status"] == "repaired"
    assert result["fixed"] == [2]
    assert 2 in applied


def test_promise_block_renders_open_entries(monkeypatch):
    entries = [SimpleNamespace(
        title="伞骨的来历", status="open", tier="chapter",
        planned_chapter=900, truth="", hints="",
    )]
    monkeypatch.setattr(promise, "entries_of", lambda *a, **k: entries)
    text = promise_block(SimpleNamespace(), 1, 500)
    assert "伞骨的来历" in text


def test_apply_resolved_marks_matching_entry(monkeypatch):
    entry = SimpleNamespace(
        title="伞骨的来历", status="open", planned_chapter=3,
        resolved_chapter=None,
    )
    monkeypatch.setattr(promise, "entries_of", lambda *a, **k: [entry])
    db = SimpleNamespace(commits=0, commit=lambda: setattr(
        db, "commits", db.commits + 1))
    resolved = apply_resolved(
        db, 1, 5, "陈默把伞骨的来历查清了。", titles=["伞骨的来历"])
    assert resolved == ["伞骨的来历"]
    assert entry.status == "resolved"
    assert entry.resolved_chapter == 5
    assert db.commits == 1


def test_similar_chapters_finds_long_distance_duplicate():
    outline = [
        "第1章《起》：陈默把03:00小票摊在周大勇面前，周大勇承认黑伞下单并付了手术费。",
        "第2章《承》：陈默去店里取杯子，林甜甜把杯子推给他。",
        "第3章《转》：顾长生在旧仓说出黑伞规则，陈默记下。",
        "第4章《合》：陈默把03:00小票摊在周大勇面前，周大勇承认黑伞下单并付了手术费。",
    ]
    rows = similar_chapters(outline, 4, near_window=1)
    assert rows and rows[0]["chapter"] == 1


def test_parse_judge_reply_filters_invalid():
    raw = json.dumps({"duplicates": [
        {"chapter": 4, "duplicate_of": 1, "reason": "同一场摊牌"},
        {"chapter": 4, "duplicate_of": 4, "reason": "同章"},
        {"chapter": 99, "duplicate_of": 1, "reason": "越界"},
        {"chapter": 3, "duplicate_of": 2, "reason": ""},
    ]}, ensure_ascii=False)
    rows = parse_judge_reply(raw, 1, 4)
    assert rows == [{"chapter": 4, "duplicate_of": 1, "reason": "同一场摊牌"}]


def test_judge_duplicates_without_candidates_skips_call():
    outline = [f"第{i}章《章{i}》：完全不同的独立事件{i}" for i in range(1, 6)]
    result = judge_duplicates(_Provider("{}"), "测试书", outline, 1, 5)
    assert build_pairs(outline, 1, 5) == []
    assert result["calls"] == 0
    assert result["duplicates"] == []


def test_reader_review_flags_high_risk():
    reply = json.dumps({"chapters": [
        {"chapter": 2, "risk": 2, "complaint": "略拖",
         "evidence": "陈默把路线记进本子"},
        {"chapter": 3, "risk": 5, "complaint": "整章在解释规则",
         "evidence": "顾长生认出这是老赵留下的记号"},
    ]}, ensure_ascii=False)
    result = reader_review(_Provider(reply), "测试书", OUTLINE, 2, 3)
    assert result["bored"] == [3]
    assert result["missing"] == []


def test_parse_reader_drops_missing_evidence():
    raw = json.dumps({"chapters": [
        {"chapter": 2, "risk": 4, "complaint": "想跳", "evidence": ""},
        {"chapter": 3, "risk": 6, "complaint": "越界", "evidence": "x"},
    ]}, ensure_ascii=False)
    assert parse_reader_reply(raw, 2, 3) == []
