# -*- coding: utf-8 -*-
"""语义定向修复 v2：beat 查重、整弧相似度、修后复审计。"""
from __future__ import annotations

import json
import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa import semantic_repair  # noqa: E402
from app.outline_qa.semantic_repair import (  # noqa: E402
    _candidate_problems,
    _counterparts,
    _recurring,
    _shared_phrases,
    repair_semantic_issues,
)

OUTLINE = [
    "第1章《第一天》：陈默在奶茶店看见林甜甜头顶倒计时，决定先守店查清来源。林甜甜说我喜欢你，不是因为你像谁，陈默愣住。",
    "第2章《第二天》：陈默在奶茶店再次听见林甜甜说我喜欢你，不是因为你像谁，他决定不再重复这句话，转身去查监控。",
    "第3章《第三天》：陈默去站点找周大勇，查清灰伞人昨晚的路线，周大勇答应帮他盯人。",
    "第4章《第四天》：陈默在旧仓找到半截伞骨，顾长生认出这是老赵留下的记号。",
    "第5章《第五天》：林甜甜独自看店，赵小满来报灰伞人在巷口出现，两人决定先关门。",
    "第6章《第六天》：陈默拿伞骨去修伞铺，老板否认见过灰伞人，却露出同样的划痕。",
    "第7章《第七天》：周大勇在跑单群发暗号，陈默顺着暗号找到城西旧楼。",
    "第8章《第八天》：陈默在旧楼遇到灰伞人，顾长生赶来用黑伞挡住对方。",
    "第9章《第九天》：林甜甜把第二杯券塞给陈默，说等他回来再喝。",
    "第10章《第十天》：陈默决定不划名，先把灰伞人的路线交给议会。",
]

VALID_SUMMARY = (
    "陈默在仓库后门找到林甜甜，决定不再重复表白，而是把后门钥匙塞进她手里。"
    "林甜甜发现钥匙上刻着旧店地址，查清这是外婆留下的备用门，心里第一次觉得"
    "他是在和她并肩，而不是替她做主。两人约好第二天一起去旧店，赵小满在群里"
    "提醒灰伞人正在找这把钥匙。陈默答应先不惊动灰伞人，林甜甜主动把钥匙收进"
    "送行簿，说这次由她来保管。"
)

ISSUE = {
    "chapter": 2,
    "type": "semantic_duplicate",
    "severity": "high",
    "reason": "第2章重复第1章我喜欢你，不是因为你像谁",
    "evidence": "我喜欢你，不是因为你像谁",
    "suggestion": "换一个动作，不要再写表白",
}


class _Issue:
    def __init__(self, row):
        self.row = row

    def to_dict(self):
        return dict(self.row)


class _Provider:
    def __init__(self, reply):
        self.reply = reply
        self.calls = 0
        self.last_usage = {
            "prompt_tokens": 10,
            "completion_tokens": 20,
            "total_tokens": 30,
        }

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.reply


class _DB:
    def commit(self):
        pass


def _project():
    return SimpleNamespace(
        id=1,
        title="测试书",
        outline=list(OUTLINE),
        plot_bible={
            "outline_agent": {
                "characters": [
                    {"name": "陈默"}, {"name": "林甜甜"},
                    {"name": "周大勇"}, {"name": "赵小满"},
                ],
            },
            "story_plan": {
                "arcs": [{
                    "start": 1, "end": 10, "title": "测试弧",
                    "goal": "推进感情与查案",
                    "units": [{
                        "start": 1, "end": 10,
                        "goal": "两人从保护变并肩",
                        "result": "感情推进",
                    }],
                }],
            },
        },
    )


def _fake_audit(issue_once=True):
    state = {"calls": 0}

    def _audit(*args, **kwargs):
        state["calls"] += 1
        if issue_once and state["calls"] > 1:
            return {"issues": [], "calls": 1, "total_tokens": 0}
        return {"issues": [_Issue(ISSUE)], "calls": 1, "total_tokens": 0}

    return _audit


def test_shared_phrases_finds_common_beat():
    phrases = _shared_phrases(
        "林甜甜说我喜欢你，不是因为你像谁",
        "陈默听见我喜欢你，不是因为你像谁",
    )
    assert any("我喜欢你" in phrase for phrase in phrases)


def test_counterparts_parses_reason():
    assert 1 in _counterparts(ISSUE, OUTLINE, 1, 10)


def test_recurring_treats_fact_as_not_beat():
    lines = [
        "第1章《起》：周大勇女儿的手术排在归零日。",
        "第2章《承》：周大勇女儿的手术和黑伞的单撞在一起。",
        "第3章《转》：周大勇女儿的手术被排进同一时段。",
        "第4章《合》：陈默带着空杯回店里。",
    ]
    assert _recurring("周大勇女儿的手术", lines, 1, 4, {}) is True
    assert _recurring("周大勇女儿的手术", lines, 3, 4, {}) is False

def test_candidate_rejects_shared_phrase():
    reasons = _candidate_problems(
        2, "陈默说我喜欢你，不是因为你像谁", OUTLINE, 1, 10,
        [{"name": "陈默"}, {"name": "林甜甜"}],
        ["我喜欢你，不是因为你像谁"],
    )
    assert any("重复 beat" in reason for reason in reasons)


def test_repair_semantic_issues_repairs_and_reaudits(monkeypatch, tmp_path):
    monkeypatch.setattr(semantic_repair, "audit_outline", _fake_audit(True))
    monkeypatch.setattr(
        semantic_repair, "_drop_block_regressions", lambda *a, **k: None)
    project = _project()
    provider = _Provider(json.dumps(
        {"chapter": 2, "summary": VALID_SUMMARY}, ensure_ascii=False))
    result = repair_semantic_issues(
        _DB(), project, provider, 1, 10,
        max_rounds=2, backup_dir=tmp_path,
    )
    assert result["status"] == "repaired"
    assert 2 in result["repaired"]
    assert result["unresolved"] == {}
    assert "我喜欢你" not in project.outline[1]
    assert list(tmp_path.glob("semantic_*.json"))


def test_repair_semantic_issues_marks_unresolved(monkeypatch, tmp_path):
    monkeypatch.setattr(semantic_repair, "audit_outline", _fake_audit(False))
    monkeypatch.setattr(
        semantic_repair, "_drop_block_regressions", lambda *a, **k: None)
    project = _project()
    provider = _Provider(json.dumps(
        {"chapter": 2, "summary": VALID_SUMMARY}, ensure_ascii=False))
    result = repair_semantic_issues(
        _DB(), project, provider, 1, 10,
        max_rounds=1, backup_dir=tmp_path,
    )
    assert result["status"] == "repaired"
    assert result["unresolved"]
    assert result["final_issues"] >= 1


def test_repair_does_not_rewrite_same_chapter_twice(monkeypatch, tmp_path):
    monkeypatch.setattr(semantic_repair, "audit_outline", _fake_audit(False))
    monkeypatch.setattr(
        semantic_repair, "_drop_block_regressions", lambda *a, **k: None)
    project = _project()
    provider = _Provider(json.dumps(
        {"chapter": 2, "summary": VALID_SUMMARY}, ensure_ascii=False))
    result = repair_semantic_issues(
        _DB(), project, provider, 1, 10,
        max_rounds=2, backup_dir=tmp_path,
    )
    assert provider.calls == 1
    assert result["unresolved"]
