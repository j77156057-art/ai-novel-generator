# -*- coding: utf-8 -*-
"""全量大纲后台任务：登记、成功、失败、异常都必须落库。"""
from __future__ import annotations

import json
import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents import outline_jobs  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import OutlineRun, Project  # noqa: E402

Base.metadata.create_all(bind=engine)


def _new_project(db) -> Project:
    project = Project(title="大纲任务测试")
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _patch_provider(monkeypatch):
    monkeypatch.setattr(
        "app.routers.settings.load_persisted_llm_config", lambda db: None
    )
    monkeypatch.setattr(
        "app.llm.registry.get_provider_registry",
        lambda: SimpleNamespace(get=lambda role: object()),
    )


def test_create_run_is_pending():
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = outline_jobs.create_outline_run(db, project.id, 12, False)
        assert run.status == "pending"
        assert run.chapters == 12
        assert run.finished_at is None
    finally:
        db.close()


def test_run_success_writes_result(monkeypatch):
    _patch_provider(monkeypatch)
    monkeypatch.setattr(
        "app.agents.author.run_outline_agent",
        lambda *a, **k: {"status": "generated", "chapters": 12, "characters": 8},
    )
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = outline_jobs.create_outline_run(db, project.id, 12, False)
        outline_jobs.run_outline_job(run.id, project.id, 12, False)
        db.expire_all()
        saved = db.get(OutlineRun, run.id)
        assert saved.status == "success"
        assert saved.finished_at is not None
        assert "chapters" in (saved.result_json or "")
    finally:
        db.close()


def test_run_reports_failure(monkeypatch):
    _patch_provider(monkeypatch)
    monkeypatch.setattr(
        "app.agents.author.run_outline_agent",
        lambda *a, **k: {"status": "failed", "reason": "模型输出无法解析"},
    )
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = outline_jobs.create_outline_run(db, project.id, None, False)
        outline_jobs.run_outline_job(run.id, project.id, None, False)
        db.expire_all()
        saved = db.get(OutlineRun, run.id)
        assert saved.status == "failed"
        assert "模型输出无法解析" in (saved.error or "")
    finally:
        db.close()


def test_run_catches_exception(monkeypatch):
    _patch_provider(monkeypatch)

    def boom(*args, **kwargs):
        raise RuntimeError("渠道超时")

    monkeypatch.setattr("app.agents.author.run_outline_agent", boom)
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = outline_jobs.create_outline_run(db, project.id, None, False)
        outline_jobs.run_outline_job(run.id, project.id, None, False)
        db.expire_all()
        saved = db.get(OutlineRun, run.id)
        assert saved.status == "failed"
        assert "渠道超时" in (saved.error or "")
        assert saved.finished_at is not None
    finally:
        db.close()


def test_run_passes_state_first_options(monkeypatch):
    _patch_provider(monkeypatch)
    captured: dict = {}

    def fake(*args, **kwargs):
        captured.update(kwargs)
        return {"status": "generated", "chapters": 10}

    monkeypatch.setattr("app.agents.author.run_outline_agent", fake)
    db = SessionLocal()
    try:
        project = _new_project(db)
        run = outline_jobs.create_outline_run(db, project.id, 10, False)
        outline_jobs.run_outline_job(
            run.id, project.id, 10, False,
            False, True, 10, 2, "本卷接伞", ["打印机"])
        assert captured["state_first"] is True
        assert captured["block_size"] == 10
        assert captured["max_retries"] == 2
        assert captured["guidance"] == "本卷接伞"
        assert captured["forbidden_terms"] == ["打印机"]
    finally:
        db.close()


def test_run_calls_semantic_repair(monkeypatch):
    """生成成功后自动挂 v2 语义修复，范围与结果都要落库。"""
    _patch_provider(monkeypatch)
    monkeypatch.setattr(
        "app.agents.author.run_outline_agent",
        lambda *a, **k: {"status": "generated", "chapters": 10},
    )
    captured: dict = {}

    def fake_semantic(db, project, provider, start, end, **kwargs):
        captured["range"] = (start, end)
        return {"status": "no_change", "repaired": [], "final_issues": 0}

    monkeypatch.setattr(
        "app.outline_qa.semantic_repair.repair_semantic_issues",
        fake_semantic,
    )
    db = SessionLocal()
    try:
        project = _new_project(db)
        project.outline = [
            f"第{index}章《标题{index}》：陈默去奶茶店，林甜甜把备用钥匙交给他，"
            "两人决定先查清灰伞人的路线。"
            for index in range(1, 11)
        ]
        db.commit()
        run = outline_jobs.create_outline_run(db, project.id, 10, False)
        outline_jobs.run_outline_job(run.id, project.id, 10, False)
        db.expire_all()
        saved = db.get(OutlineRun, run.id)
        assert saved.status == "success"
        assert captured["range"] == (1, 10)
        result = json.loads(saved.result_json or "{}")
        assert result["semantic_audit_repair"]["status"] == "no_change"
    finally:
        db.close()


def test_run_calls_deep_qa(monkeypatch):
    """10 章范围默认走深度检查：结构、读者、跨章裁决、定向修复。"""
    _patch_provider(monkeypatch)
    monkeypatch.setattr(
        "app.agents.author.run_outline_agent",
        lambda *a, **k: {"status": "generated", "chapters": 10},
    )
    monkeypatch.setattr(
        "app.outline_qa.semantic_repair.repair_semantic_issues",
        lambda *a, **k: {"status": "no_change"},
    )
    monkeypatch.setattr(
        "app.outline_qa.structure_gate.structure_gate",
        lambda *a, **k: {"repair": {"fixed": []}, "remaining": 0},
    )
    monkeypatch.setattr(
        "app.outline_qa.reader_critic.reader_review",
        lambda *a, **k: {"bored": [3], "rows": [{"chapter": 3, "risk": 4}]},
    )
    monkeypatch.setattr(
        "app.outline_qa.retrieval.judge_duplicates",
        lambda *a, **k: {"duplicates": [
            {"chapter": 4, "duplicate_of": 1, "reason": "同一场摊牌"},
        ]},
    )
    captured: dict = {}

    def fake_repair(db, project, provider, start, end, flags, **kwargs):
        captured["flags"] = flags
        return {"fixed": [], "rejected": {}}

    monkeypatch.setattr(
        "app.outline_qa.structure_gate.repair_flagged", fake_repair)
    db = SessionLocal()
    try:
        project = _new_project(db)
        project.outline = [
            f"第{index}章《标题{index}》：陈默去站点查第{index}单，周大勇报路线。"
            for index in range(1, 11)
        ]
        db.commit()
        run = outline_jobs.create_outline_run(db, project.id, 10, False)
        outline_jobs.run_outline_job(run.id, project.id, 10, False)
        db.expire_all()
        saved = db.get(OutlineRun, run.id)
        assert saved.status == "success"
        payload = json.loads(saved.result_json or "{}")
        assert payload["deep_qa"]["blocks"]
        assert 3 in captured["flags"] and 4 in captured["flags"]
    finally:
        db.close()
