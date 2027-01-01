"""蒸馏能力工具化：续跑必须走「助手提卡 + 用户确认」。

锁住三件事：
1. 续跑动作在目录里是 `propose_write`，不混进模型可直调的只读工具集；
2. `propose_operation` 能把服务端已知信息（已有任务、缺语料）填进卡或明确拒绝；
3. 前置条件不成立时明确说「不做什么」，而不是提一张点了必然失败的卡。
"""
from __future__ import annotations

from app.agents.action_catalog import (
    ACTIONS,
    actions_prompt_block,
    list_actions,
    match_actions,
    model_tool_names,
)
from app.agents.pending_actions import PENDING_ACTION_KINDS, build_operation_card
from app.agents.registry import get_tool_registry
from app.db import Base, SessionLocal, engine
from app.models import DistillRun, Project

Base.metadata.create_all(bind=engine)


def _spec(key: str):
    return next(spec for spec in ACTIONS if spec.key == key)


def _new_project(db, *, refs: bool = True) -> Project:
    project = Project(
        title="蒸馏工具测试",
        reference_novel_ids=[1] if refs else [],
        narrative_tier="fast",
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _propose(db, project_id: int, key: str, params: dict | None = None) -> dict:
    return get_tool_registry().invoke(
        "propose_operation",
        db=db,
        project_id=project_id,
        action_key=key,
        params=params or {},
    )


# ── 目录 ────────────────────────────────────────────────────────────


def test_actions_prompt_block_states_confirmation_boundary():
    block = actions_prompt_block("重建图谱")
    assert "重建图谱" in block
    assert "用户点确认卡片后才执行" in block
    # 不能把写操作说成「可直接执行」。
    assert "可直接执行" not in block.split("重建图谱", 1)[1].split("\n", 1)[0]


# ── 进度查询工具 ────────────────────────────────────────────────────


def _progress(db, project_id: int, **kwargs) -> dict:
    return get_tool_registry().invoke(
        "get_distill_progress", db=db, project_id=project_id, **kwargs,
    )


def test_distill_progress_is_model_visible_read_tool():
    spec = _spec("distill_progress")
    assert spec.policy == "auto_read"
    assert spec.read_tool == "get_distill_progress"
    assert "get_distill_progress" in model_tool_names()
    keys = [item.key for item in match_actions("提炼进度", limit=3)]
    assert keys[0] == "distill_progress"


def test_distill_progress_is_discoverable_as_auto_read():
    items = {
        item["key"]: item
        for item in list_actions(query="提炼进度", policy="auto_read")
    }
    assert "distill_progress" in items
    item = items["distill_progress"]
    assert item["read_tool"] == "get_distill_progress"
    assert item["policy_hint"] == "可直接执行"


def test_distill_progress_returns_latest_jobs_and_active():
    db = SessionLocal()
    try:
        project = _new_project(db)
        db.add_all([
            DistillRun(
                project_id=project.id, tier="fast", kind="narrative",
                status="success", progress_current=10, progress_total=10,
                stage="文风档案完成",
            ),
            DistillRun(
                project_id=project.id, tier="fast", kind="narrative_lens",
                status="running", progress_current=3, progress_total=10,
                stage="镜头 3/10",
            ),
        ])
        db.commit()

        result = _progress(db, project.id)
        assert result["status"] == "ok"
        assert result["count"] == 2
        assert result["active_count"] == 1
        # 最新一条排最前（id 降序）。
        assert result["jobs"][0]["kind"] == "narrative_lens"
        assert result["jobs"][0]["kind_label"] == "镜头蒸馏"
        assert result["jobs"][0]["percent"] == 30
        assert result["active"][0]["id"] == result["jobs"][0]["id"]
        assert result["jobs"][1]["kind_label"] == "文风提炼"
        assert result["jobs"][1]["percent"] == 100
        # 调查结论可能几 KB，进度问答不返回它。
        assert "investigation" not in result["jobs"][0]
    finally:
        db.close()


def test_distill_progress_marks_stalled_running_job():
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        project = _new_project(db)
        db.add(DistillRun(
            project_id=project.id, tier="fast", kind="narrative",
            status="running", progress_current=2, progress_total=10,
            stage="语料 2/10",
            started_at=(now - timedelta(minutes=40)).replace(tzinfo=None),
            progress_at=(now - timedelta(minutes=30)).replace(tzinfo=None),
        ))
        db.commit()
        result = _progress(db, project.id)
        job = result["jobs"][0]
        assert job["health"] == "stalled"
        assert "分钟没有进度更新" in job["health_note"]
    finally:
        db.close()


def test_distill_progress_truncates_failed_error():
    db = SessionLocal()
    try:
        project = _new_project(db)
        db.add(DistillRun(
            project_id=project.id, tier="fast", kind="narrative",
            status="failed", error="E" * 500,
        ))
        db.commit()
        job = _progress(db, project.id)["jobs"][0]
        assert job["status"] == "failed"
        assert len(job["error"]) == 300
    finally:
        db.close()


def test_distill_progress_limit_is_clamped_and_job_id_is_exact():
    db = SessionLocal()
    try:
        project = _new_project(db)
        first = DistillRun(
            project_id=project.id, tier="fast", kind="narrative",
            status="success", progress_current=4, progress_total=4,
        )
        db.add(first)
        db.flush()
        db.add_all([
            DistillRun(
                project_id=project.id, tier="fast", kind="narrative",
                status="success", progress_current=1, progress_total=1,
            )
            for _ in range(24)
        ])
        db.commit()

        clamped = _progress(db, project.id, limit=100)
        assert clamped["count"] == 20

        targeted = _progress(db, project.id, job_id=first.id)
        assert targeted["count"] == 1
        assert targeted["jobs"][0]["id"] == first.id
        assert targeted["jobs"][0]["percent"] == 100
    finally:
        db.close()


def test_distill_progress_unknown_total_is_not_zero_percent():
    db = SessionLocal()
    try:
        project = _new_project(db)
        db.add(DistillRun(
            project_id=project.id, tier="fast", kind="narrative",
            status="running", progress_current=0, progress_total=0,
        ))
        db.commit()
        result = _progress(db, project.id)
        assert result["jobs"][0]["percent"] is None
        assert "不等于 0%" in result["note"]
    finally:
        db.close()


def test_distill_progress_by_job_id_rejects_cross_project():
    db = SessionLocal()
    try:
        mine = _new_project(db)
        other = _new_project(db)
        job = DistillRun(
            project_id=other.id, tier="fast", kind="narrative",
            status="running",
        )
        db.add(job)
        db.commit()

        denied = _progress(db, mine.id, job_id=job.id)
        assert denied["status"] == "error"
        assert "不属于本项目" in denied["error"]

        allowed = _progress(db, other.id, job_id=job.id)
        assert allowed["status"] == "ok"
        assert allowed["count"] == 1
        assert allowed["jobs"][0]["id"] == job.id
    finally:
        db.close()


def test_progress_numbers_can_support_answer_claims():
    """工具输出里的数字必须能支撑回答，否则进度答案会被误标「未经核对」。"""
    import json

    from app.agents.claim_guard import detect_unsupported_claims

    payload = {
        "count": 1,
        "active_count": 0,
        "jobs": [{
            "id": 34, "progress_current": 635,
            "progress_total": 635, "rule_count": 29079,
        }],
    }
    guard = detect_unsupported_claims(
        answer="最新任务是 #34，进度 635/635，规则 29079 条。",
        query="现在提炼跑到哪了？",
        executed_tools={"get_distill_progress"},
        observations=[{"excerpt": json.dumps(payload, ensure_ascii=False)}],
    )
    assert [
        item for item in guard["unsupported"] if item["kind"] == "numeric"
    ] == []


def test_distill_progress_empty_project():
    db = SessionLocal()
    try:
        project = _new_project(db)
        result = _progress(db, project.id)
        assert result["status"] == "ok"
        assert result["jobs"] == []
        assert result["active_count"] == 0
    finally:
        db.close()
