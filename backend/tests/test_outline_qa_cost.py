# -*- coding: utf-8 -*-
"""C11：审计缓存、模型用量与停止规则。"""
from __future__ import annotations

import json
import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents import qa_jobs  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import Project  # noqa: E402
from app.outline_qa import (  # noqa: E402
    AuditCache,
    audit_outline,
    build_report,
    evaluate_rounds,
    select_targets,
)
from app.outline_qa.schemas import QAIssue  # noqa: E402

Base.metadata.create_all(bind=engine)

OUTLINE = [f"第{i}章《章{i}》：事件{i}推进" for i in range(1, 11)]
REPLY = json.dumps({"issues": [{
    "chapter": 1, "type": "filler", "severity": "high",
    "reason": "没有推进", "evidence": "第1章：事件1推进",
    "fix": "换支线",
}]}, ensure_ascii=False)


class _UsageProvider:
    def __init__(self, reply: str, usage: dict | None = None, model: str = "fake-model"):
        self.reply = reply
        self.usage = usage or {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
        }
        self.model = model
        self.calls = 0
        self.last_usage: dict | None = None

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls += 1
        self.last_usage = dict(self.usage)
        return self.reply


def _report(chapters: list[int], *, issue_type: str = "filler"):
    issues = [
        QAIssue(
            chapter=chapter, type=issue_type, severity="high",
            reason=f"问题{chapter}",
        )
        for chapter in chapters
    ]
    return build_report(7, issues, total_chapters=100)


def test_audit_records_usage_and_reuses_cache(tmp_path):
    cache_path = tmp_path / "audit_cache.json"
    provider = _UsageProvider(REPLY)
    first_cache = AuditCache(str(cache_path))
    first = audit_outline(
        provider, "缓存测试", OUTLINE,
        start=1, end=10, chunk_size=10, overlap=0,
        cache=first_cache,
    )
    assert first["chunks"] == 1
    assert first["cached_chunks"] == 0
    assert first["calls"] == 1
    assert first["prompt_tokens"] == 100
    assert first["completion_tokens"] == 20
    assert first["total_tokens"] == 120
    assert first["model"] == "fake-model"
    assert first["cache_hit_rate"] == 0.0
    assert len(first["issues"]) == 1
    first_cache.save()

    second_provider = _UsageProvider(REPLY)
    second = audit_outline(
        second_provider, "缓存测试", OUTLINE,
        start=1, end=10, chunk_size=10, overlap=0,
        cache=AuditCache(str(cache_path)),
    )
    assert second["cached_chunks"] == 1
    assert second["calls"] == 0
    assert second_provider.calls == 0
    assert second["cache_hit_rate"] == 1.0
    assert [issue.to_dict() for issue in second["issues"]] == [
        issue.to_dict() for issue in first["issues"]
    ]


def test_select_targets_hard_caps_at_60():
    issues = [
        {"chapter": chapter, "type": "filler", "severity": "high", "reason": "x"}
        for chapter in range(1, 101)
    ]
    targets = select_targets(issues, max_chapters=999)
    assert len(targets) == 60
    assert [target["chapter"] for target in targets] == list(range(1, 61))


def test_evaluate_rounds_stops_after_two_low_rounds():
    result = evaluate_rounds([
        _report(list(range(1, 11))),
        _report(list(range(2, 11))),
        _report(list(range(3, 11))),
    ])
    assert result["stop"] is True
    assert "连续 2 轮" in result["reason"]
    assert [row["improvement"] for row in result["rounds"]] == [0.1, 0.1111]


def test_evaluate_rounds_continues_on_high_improvement():
    result = evaluate_rounds([
        _report(list(range(1, 11))),
        _report(list(range(1, 4))),
        _report([1]),
    ])
    assert result["stop"] is False
    assert all(not row["below_threshold"] for row in result["rounds"])


def test_evaluate_rounds_stops_when_no_issues():
    result = evaluate_rounds([_report([])])
    assert result["stop"] is True
    assert "已无问题" in result["reason"]


def test_qa_job_audit_cache_metrics(monkeypatch, tmp_path):
    db = SessionLocal()
    project = Project(title="C11 审计缓存样例")
    project.outline = OUTLINE[:5]
    project.plot_bible = {
        "characters": [{
            "name": "甲一", "role": "骑手", "motivation": "活",
            "first_chapter": 1, "arc": "成长",
        }],
        "outline_agent": {
            "timeline": [
                {"chapter": i, "in_story_time": f"第{i}天"} for i in range(1, 6)
            ],
        },
    }
    db.add(project)
    db.commit()
    db.refresh(project)
    project_id = project.id
    db.close()

    payload = {
        "from_chapter": 1,
        "to_chapter": 5,
        "chunk_size": 100,
        "overlap": 0,
        "severity": ["high", "medium"],
        "cache_path": str(tmp_path / "job_cache.json"),
    }
    first_provider = _UsageProvider(REPLY)
    monkeypatch.setattr(qa_jobs, "_load_provider", lambda _db: first_provider)
    db = SessionLocal()
    first_run = qa_jobs.create_qa_run(db, project_id, "audit", chapters=5)
    first_id = first_run.id
    db.close()
    qa_jobs.run_qa_audit_job(first_id, project_id, payload)

    db = SessionLocal()
    project = db.get(Project, project_id)
    metrics = project.plot_bible["outline_qa"]["last_audit"]["metrics"]
    assert metrics["calls"] == 1
    assert metrics["cached_chunks"] == 0
    assert metrics["cache_hit_rate"] == 0.0
    assert metrics["prompt_tokens"] == 100
    assert (tmp_path / "job_cache.json").exists()
    db.close()

    second_provider = _UsageProvider(REPLY)
    monkeypatch.setattr(qa_jobs, "_load_provider", lambda _db: second_provider)
    db = SessionLocal()
    second_run = qa_jobs.create_qa_run(db, project_id, "audit", chapters=5)
    second_id = second_run.id
    db.close()
    qa_jobs.run_qa_audit_job(second_id, project_id, payload)

    db = SessionLocal()
    project = db.get(Project, project_id)
    metrics = project.plot_bible["outline_qa"]["last_audit"]["metrics"]
    assert second_provider.calls == 0
    assert metrics["calls"] == 0
    assert metrics["cached_chunks"] == 1
    assert metrics["cache_hit_rate"] == 1.0
    db.close()
