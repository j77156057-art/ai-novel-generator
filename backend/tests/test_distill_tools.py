"""蒸馏能力工具化：续跑 / 镜头蒸馏必须走「助手提卡 + 用户确认」。

锁住五件事：
1. 两条动作在目录里是 `propose_write`，不混进模型可直调的只读工具集；
2. 「提炼镜头」这类写意图在匹配时排在只读的镜头档案前面；
3. `propose_operation` 能把服务端已知信息（增量片数、已有镜头数）填进卡；
4. 档位 / force 原样透传，两类任务各自的未终态行互不阻塞；
5. 前置条件不成立时明确说「不做什么」，而不是提一张点了必然失败的卡。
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


def test_distill_write_actions_are_proposable_not_model_tools():
    resume = _spec("distill_resume")
    assert resume.policy == "propose_write"
    assert resume.category == "write"
    assert resume.endpoint == "/api/projects/{project_id}/distill/resume"
    assert resume.method == "POST"
    assert resume.requires_confirmation is True

    lens = _spec("lens_distill_start")
    assert lens.policy == "propose_write"
    assert lens.category == "write"
    assert lens.endpoint == "/api/projects/{project_id}/distill"
    assert lens.method == "POST"
    assert lens.params_schema["tier"]["enum"] == ["full", "balanced", "fast"]

    names = model_tool_names()
    assert "distill_resume" not in names
    assert "lens_distill_start" not in names


def test_match_actions_prefers_lens_distill_for_write_intent():
    keys = [spec.key for spec in match_actions("提炼镜头", limit=3)]
    assert keys[0] == "lens_distill_start"


def test_list_actions_exposes_new_actions_as_propose_write():
    items = {
        item["key"]: item
        for item in list_actions(query="继续提炼", policy="propose_write")
    }
    assert "distill_resume" in items
    resume = items["distill_resume"]
    assert resume["policy_hint"] == "只能提出，用户点确认卡片后才执行"
    assert resume["endpoint"].endswith("/distill/resume")
    assert resume["requires_confirmation"] is True
    # 续跑无参数：模型不该被要求填一个服务端自己知道的值。
    assert resume["params_schema"] == {}


def test_actions_prompt_block_states_confirmation_boundary():
    block = actions_prompt_block("重新做一次镜头蒸馏")
    assert "启动镜头蒸馏" in block
    assert "用户点确认卡片后才执行" in block
    # 不能把写操作说成「可直接执行」。
    assert "可直接执行" not in block.split("启动镜头蒸馏", 1)[1].split("\n", 1)[0]


def test_pending_action_contract_registers_new_kinds():
    assert "distill_resume" in PENDING_ACTION_KINDS
    assert "lens_distill_start" in PENDING_ACTION_KINDS

    resume = build_operation_card(
        kind="distill_resume",
        title="继续提炼",
        detail={},
        body={},
        path_params={"project_id": 7},
    )
    assert resume["endpoint"] == "/api/projects/7/distill/resume"
    assert resume["method"] == "POST"

    lens = build_operation_card(
        kind="lens_distill_start",
        title="启动镜头蒸馏",
        detail={},
        body={"kind": "narrative_lens"},
        path_params={"project_id": 7},
    )
    assert lens["endpoint"] == "/api/projects/7/distill"
    assert lens["method"] == "POST"


# ── 续跑卡 ──────────────────────────────────────────────────────────


def test_propose_operation_builds_resume_card():
    db = SessionLocal()
    try:
        project = _new_project(db)
        result = _propose(db, project.id, "distill_resume")
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["kind"] == "distill_resume"
        assert card["method"] == "POST"
        assert card["endpoint"] == (
            f"/api/projects/{project.id}/distill/resume")
        assert card["body"] == {}
        assert "断点" in card["title"]
    finally:
        db.close()


def test_resume_card_ignores_model_supplied_params():
    """续跑端点没有请求体；模型多传的参数不能漏进 body。"""
    db = SessionLocal()
    try:
        project = _new_project(db)
        result = _propose(db, project.id, "distill_resume",
                          {"force": True, "tier": "full", "novel_id": 99})
        assert result["ok"] is True, result
        assert result["pending_action"]["body"] == {}
    finally:
        db.close()


def test_propose_operation_reports_incremental_counts_in_resume_card(monkeypatch):
    monkeypatch.setattr(
        "app.style.incremental.plan_incremental",
        lambda db, project: {"pending_chunks": [{}, {}, {}], "reusable_chunks": 12},
    )
    monkeypatch.setattr(
        "app.style.incremental.incremental_summary",
        lambda plan: {
            "reusable_chunks": 12,
            "pending_chunks": 3,
            "estimated_calls": 7,
            "refresh_aux": True,
            "deep_dims_missing": 2,
        },
    )
    db = SessionLocal()
    try:
        project = _new_project(db)
        result = _propose(db, project.id, "distill_resume")
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["title"] == "从断点继续提炼（复用 12 片 / 待跑 3 片）"
        assert card["detail"]["estimated_calls"] == 7
        assert card["detail"]["refresh_aux"] is True
        assert card["detail"]["deep_dims_missing"] == 2
    finally:
        db.close()


def test_resume_card_survives_plan_failure(monkeypatch):
    """预演失败不能让续跑卡消失：卡片仍可提，只是标题退回「沿用上次进度」。"""
    def boom(db, project):
        raise RuntimeError("scope 读取失败")

    monkeypatch.setattr("app.style.incremental.plan_incremental", boom)
    db = SessionLocal()
    try:
        project = _new_project(db)
        result = _propose(db, project.id, "distill_resume")
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["title"] == "从断点继续提炼（沿用上次进度）"
        assert "scope 读取失败" in card["detail"]["plan_error"]
    finally:
        db.close()


def test_propose_operation_rejects_resume_without_corpus():
    db = SessionLocal()
    try:
        project = _new_project(db, refs=False)
        result = _propose(db, project.id, "distill_resume")
        assert result["ok"] is False
        assert "参考语料" in result["note"]
    finally:
        db.close()


def test_lens_task_does_not_block_resume():
    """续跑与镜头蒸馏是两种产物，各自的未终态任务互不阻塞。"""
    db = SessionLocal()
    try:
        project = _new_project(db)
        db.add(DistillRun(
            project_id=project.id, tier="fast", kind="narrative_lens",
            status="running",
        ))
        db.commit()
        result = _propose(db, project.id, "distill_resume")
        assert result["ok"] is True, result
        assert result["pending_action"]["kind"] == "distill_resume"
    finally:
        db.close()


def test_propose_operation_blocks_resume_while_task_active():
    db = SessionLocal()
    try:
        project = _new_project(db)
        db.add(DistillRun(
            project_id=project.id, tier="fast", kind="narrative",
            status="running",
        ))
        db.commit()
        result = _propose(db, project.id, "distill_resume")
        assert result["ok"] is False
        assert "已有提炼任务在跑" in result["note"]
    finally:
        db.close()


# ── 镜头蒸馏卡 ──────────────────────────────────────────────────────


def test_propose_operation_builds_lens_card_with_kind():
    db = SessionLocal()
    try:
        project = _new_project(db)
        project.narrative_lenses = {
            "lenses": [
                {"id": "a", "status": "active"},
                {"id": "b", "status": "active"},
                {"id": "c", "status": "rejected"},
            ],
            "patterns": [{"id": "p1"}],
        }
        db.commit()

        result = _propose(db, project.id, "lens_distill_start",
                          {"tier": "balanced"})
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["kind"] == "lens_distill_start"
        assert card["endpoint"] == f"/api/projects/{project.id}/distill"
        assert card["body"]["kind"] == "narrative_lens"
        assert card["body"]["tier"] == "balanced"
        assert card["body"]["force"] is False
        assert card["detail"]["active_lenses"] == 2
        assert card["detail"]["existing_lenses"] == 3
    finally:
        db.close()


def test_propose_operation_lens_card_defaults_to_project_tier():
    db = SessionLocal()
    try:
        project = _new_project(db)
        result = _propose(db, project.id, "lens_distill_start")
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["body"] == {
            "kind": "narrative_lens", "tier": None, "force": False,
        }
        assert "项目当前档位" in card["title"]
    finally:
        db.close()


def test_propose_operation_passes_lens_force_through():
    db = SessionLocal()
    try:
        project = _new_project(db)
        result = _propose(db, project.id, "lens_distill_start",
                          {"tier": "full", "force": True})
        assert result["ok"] is True, result
        body = result["pending_action"]["body"]
        assert body == {"kind": "narrative_lens", "tier": "full", "force": True}
        assert result["pending_action"]["detail"]["force"] is True
    finally:
        db.close()


def test_propose_operation_rejects_invalid_lens_tier():
    db = SessionLocal()
    try:
        project = _new_project(db)
        result = _propose(db, project.id, "lens_distill_start",
                          {"tier": "ultra"})
        assert result["ok"] is False
        assert "档位" in result["note"]
    finally:
        db.close()


def test_propose_operation_blocks_lens_while_lens_task_active():
    db = SessionLocal()
    try:
        project = _new_project(db)
        db.add(DistillRun(
            project_id=project.id, tier="fast", kind="narrative_lens",
            status="pending",
        ))
        db.commit()
        result = _propose(db, project.id, "lens_distill_start")
        assert result["ok"] is False
        assert "已有镜头蒸馏任务在跑" in result["note"]
    finally:
        db.close()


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
