# -*- coding: utf-8 -*-
"""终审 fail 后的正文自动返修：只对正文类问题触发，返修后重审。"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import app.agents.author as author  # noqa: E402


def _project():
    return SimpleNamespace(id=7, outline=["第1章《开端》：事件"])


def _patch_common(monkeypatch, review_seq):
    """大纲 ok、写手 ok、终审按序列返回。"""
    monkeypatch.setattr(
        author, "run_outline_agent",
        lambda *a, **k: {"role": "outline", "status": "ok", "chapter": 1},
    )
    monkeypatch.setattr(
        author, "run_writer_agent",
        lambda *a, **k: {
            "role": "writer", "status": "ok", "segment_no": 1,
            "chars": 3000, "text": "正文",
            "quality": {"passed": False, "continuity_high": 0},
        },
    )
    seq = list(review_seq)

    def _review(*a, **k):
        return seq.pop(0) if seq else {"status": "pass", "score": 100, "issues": []}

    monkeypatch.setattr(author, "run_assistant_agent", _review)
    monkeypatch.setattr(author, "save_assistant_review", lambda *a, **k: None)
    monkeypatch.setattr(author, "_committed_text", lambda *a, **k: "返修后正文")
    monkeypatch.setattr(
        author, "_committed_quality",
        lambda *a, **k: {"passed": True, "continuity_check": {"high": 0}},
    )


def test_body_fail_triggers_repair_and_re_review(monkeypatch):
    _patch_common(monkeypatch, [
        {"status": "fail", "score": 70,
         "issues": [{"code": "STYLE_GATE", "severity": "error",
                     "target": "body", "message": "文风硬指标未达标"}],
         "rework": {"scope": "targeted", "targets": ["body"]}},
        {"status": "pass", "score": 100, "issues": [], "rework": None},
    ])
    called = {}

    def _repair(db, project, segment_no, max_chars):
        called["segment_no"] = segment_no
        return {"ok": True, "changed": True}

    monkeypatch.setattr(author, "_auto_repair_body", _repair)

    result = author.run_author_agent(None, _project(), None, chapter_range="第1章")
    assert called["segment_no"] == 1
    assert result["body_repair"]["changed"] is True
    assert result["status"] == "pass"
    assert result["manual_required"] is False
    assert len(result["review_history"]) == 2


def test_outline_fail_does_not_trigger_body_repair(monkeypatch):
    _patch_common(monkeypatch, [
        {"status": "fail", "score": 70,
         "issues": [{"code": "OUTLINE_BLOCKED", "severity": "error",
                     "target": "outline", "message": "大纲未通过"}],
         "rework": {"scope": "targeted", "targets": ["outline"]}},
    ])
    called = {"repair": False}

    def _repair(*a, **k):
        called["repair"] = True
        return {"ok": True, "changed": True}

    monkeypatch.setattr(author, "_auto_repair_body", _repair)
    monkeypatch.setattr(
        author, "generate_full_outline",
        lambda *a, **k: {"status": "failed", "reason": "模型失败"},
    )

    result = author.run_author_agent(None, _project(), None, chapter_range="第1章")
    assert called["repair"] is False
    assert result["body_repair"] is None
    assert result["status"] == "fail"


def test_empty_body_does_not_trigger_repair(monkeypatch):
    _patch_common(monkeypatch, [
        {"status": "fail", "score": 70,
         "issues": [{"code": "EMPTY_BODY", "severity": "error",
                     "target": "body", "message": "写手没有产出正文"}],
         "rework": {"scope": "targeted", "targets": ["body"]}},
    ])
    called = {"repair": False}
    monkeypatch.setattr(
        author, "_auto_repair_body",
        lambda *a, **k: called.__setitem__("repair", True) or {"ok": True},
    )
    result = author.run_author_agent(None, _project(), None, chapter_range="第1章")
    assert called["repair"] is False
    assert result["body_repair"] is None


def test_repair_failure_keeps_original_review(monkeypatch):
    _patch_common(monkeypatch, [
        {"status": "fail", "score": 70,
         "issues": [{"code": "STYLE_GATE", "severity": "error",
                     "target": "body", "message": "文风硬指标未达标"}],
         "rework": {"scope": "targeted", "targets": ["body"]}},
    ])
    monkeypatch.setattr(
        author, "_auto_repair_body",
        lambda *a, **k: {"ok": False, "error": "渠道超时"},
    )
    result = author.run_author_agent(None, _project(), None, chapter_range="第1章")
    assert result["body_repair"]["ok"] is False
    assert result["status"] == "fail"
    assert result["manual_required"] is True
    assert len(result["review_history"]) == 1


def test_auto_rework_off_skips_body_repair(monkeypatch):
    _patch_common(monkeypatch, [
        {"status": "fail", "score": 70,
         "issues": [{"code": "STYLE_GATE", "severity": "error",
                     "target": "body", "message": "文风硬指标未达标"}],
         "rework": {"scope": "targeted", "targets": ["body"]}},
    ])
    called = {"repair": False}
    monkeypatch.setattr(
        author, "_auto_repair_body",
        lambda *a, **k: called.__setitem__("repair", True) or {"ok": True},
    )
    result = author.run_author_agent(
        None, _project(), None, chapter_range="第1章", auto_rework=False)
    assert called["repair"] is False
    assert result["body_repair"] is None
