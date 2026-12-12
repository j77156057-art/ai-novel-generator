"""子 Agent 执行记录：落库、查询与工具暴露。

锁住四件事：
1. 每次工具调用落一行，参数 / 结果有截断，失败原因单独存；
2. 查询按项目隔离、最新在前，可按轮次 / 工具过滤，读取再截断；
3. 注册为只读工具后，模型可见且动作目录能命中；
4. 查询结果足够回答「刚才调用了哪些子 Agent、输出如何」。
"""
from __future__ import annotations

from app.agents.action_catalog import ACTIONS, match_actions, model_tool_names
from app.agents.registry import get_tool_registry
from app.agents.subagent_history import list_invocations, record_invocation
from app.db import Base, SessionLocal, engine
from app.models import AgentRun, Project, ToolInvocation

Base.metadata.create_all(bind=engine)


def _project(db) -> Project:
    project = Project(title="子 Agent 记录测试")
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _run(db, project_id: int) -> AgentRun:
    run = AgentRun(
        project_id=project_id, role="assistant", status="success",
        request_hash="test-hash",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _record(db, project_id: int, run_id: int, **overrides) -> dict:
    payload = {
        "project_id": project_id,
        "run_id": run_id,
        "session_id": "assistant-run-1",
        "step": 1,
        "seq": 1,
        "tool_name": "get_distill_progress",
        "arguments": {"job_id": 34},
        "status": "ok",
        "latency_ms": 12,
        "payload": {"count": 1, "jobs": [{"id": 34, "percent": 100}]},
    }
    payload.update(overrides)
    record_invocation(db, **payload)
    return payload


# ── 落库 ────────────────────────────────────────────────────────────


def test_record_truncates_result_and_keeps_error():
    from sqlalchemy import select

    db = SessionLocal()
    try:
        project = _project(db)
        run = _run(db, project.id)
        _record(
            db, project.id, run.id,
            tool_name="read_generation_segments",
            arguments={"big": "A" * 5000},
            status="error",
            payload={"error": "boom", "text": "E" * 9000},
        )
        db.commit()

        row = db.scalars(
            select(ToolInvocation)
            .where(ToolInvocation.project_id == project.id)
            .order_by(ToolInvocation.id.desc())
        ).first()
        assert row is not None
        assert row.error == "boom"
        assert "…（截断，原 " in row.result_json
        assert len(row.result_json) < 9000
        assert len(row.arguments_json) < 5000
    finally:
        db.close()


# ── 查询 ────────────────────────────────────────────────────────────


def test_list_is_project_scoped_newest_first_and_filterable():
    db = SessionLocal()
    try:
        mine = _project(db)
        other = _project(db)
        run = _run(db, mine.id)
        other_run = _run(db, other.id)

        _record(db, mine.id, run.id, seq=1, tool_name="read_generation_segments")
        _record(db, mine.id, run.id, seq=2, tool_name="get_distill_progress")
        _record(db, mine.id, run.id, seq=3, tool_name="get_distill_progress")
        _record(db, other.id, other_run.id, tool_name="get_distill_progress")
        db.commit()

        all_rows = list_invocations(db, mine.id)
        assert all_rows["count"] == 3
        assert all_rows["items"][0]["seq"] == 3
        assert all_rows["items"][2]["seq"] == 1

        by_tool = list_invocations(db, mine.id, tool_name="get_distill_progress")
        assert by_tool["count"] == 2
        assert all(
            item["tool_name"] == "get_distill_progress"
            for item in by_tool["items"]
        )

        by_run = list_invocations(db, mine.id, run_id=run.id, limit=100)
        assert by_run["count"] == 3
        assert all(item["run_id"] == run.id for item in by_run["items"])
    finally:
        db.close()


def test_list_reads_are_truncated_for_model_context():
    db = SessionLocal()
    try:
        project = _project(db)
        run = _run(db, project.id)
        _record(db, project.id, run.id, payload={"text": "R" * 3000})
        db.commit()

        result = list_invocations(db, project.id)
        item = result["items"][0]
        assert item["result_truncated"] is True
        assert len(item["result"]) <= 1500
        assert "result_truncated=true" in result["note"]
    finally:
        db.close()


# ── 工具暴露 ────────────────────────────────────────────────────────


def test_subagent_history_is_read_only_model_tool():
    spec = next(s for s in ACTIONS if s.key == "subagent_history")
    assert spec.policy == "auto_read"
    assert spec.read_tool == "list_subagent_runs"
    assert "list_subagent_runs" in model_tool_names()
    keys = [item.key for item in match_actions("刚才调用了什么工具", limit=3)]
    assert keys[0] == "subagent_history"


def test_registry_tool_returns_recorded_invocations():
    db = SessionLocal()
    try:
        project = _project(db)
        run = _run(db, project.id)
        _record(db, project.id, run.id, tool_name="list_proposals")
        db.commit()

        result = get_tool_registry().invoke(
            "list_subagent_runs", db=db, project_id=project.id, limit=5,
        )
        assert result["status"] == "ok"
        assert result["count"] == 1
        assert result["items"][0]["tool_name"] == "list_proposals"
        assert "get_distill_progress" not in result["items"][0]["result"]
    finally:
        db.close()


def test_project_endpoint_lists_invocations_and_404s_unknown_project():
    import pytest
    from fastapi import HTTPException

    from app.routers.projects import list_project_tool_invocations

    db = SessionLocal()
    try:
        project = _project(db)
        run = _run(db, project.id)
        _record(db, project.id, run.id, tool_name="get_lens_archive")
        db.commit()

        result = list_project_tool_invocations(project.id, limit=20, db=db)
        assert result["status"] == "ok"
        assert result["count"] == 1
        assert result["items"][0]["tool_name"] == "get_lens_archive"

        with pytest.raises(HTTPException) as ctx:
            list_project_tool_invocations(999999, db=db)
        assert ctx.value.status_code == 404
    finally:
        db.close()
