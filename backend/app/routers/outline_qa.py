# -*- coding: utf-8 -*-
"""章纲质检 API：审计任务、去重计划/应用、门禁与报告。

任务复用 `OutlineRun` 的「登记 → 后台跑 → 轮询」模式；审计与去重计划走
BackgroundTasks，门禁同步执行（纯确定性，不调模型）。
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import Field
from sqlalchemy.orm import Session

from app.agents.qa_jobs import (
    create_qa_run,
    default_audit_cache_path,
    outline_run_to_dict,
    run_qa_audit_job,
    run_qa_dedup_plan_job,
    run_qa_repair_job,
)
from app.db import get_db
from app.models import OutlineRun, Project
from app.outline_qa import evaluate_gate
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/projects", tags=["outline-qa"])

BACKEND = Path(__file__).resolve().parents[2]


class QAAuditIn(StrictRequest):
    from_chapter: int = 1
    to_chapter: int | None = None
    chunk_size: int = 40
    overlap: int = 5
    passes: int = 2
    severity: list[str] = Field(default_factory=lambda: ["high", "medium"])


class QARepairIn(StrictRequest):
    from_chapter: int = 1
    to_chapter: int | None = None
    severity: list[str] = Field(default_factory=lambda: ["high", "medium"])
    max_chapters: int = 10


class QADedupIn(StrictRequest):
    max_chapters: int = 60
    batch_size: int = 15
    context: int = 3
    prefix_chapters: int = 0


class QADedupApplyIn(StrictRequest):
    confirm: bool = False


class QAGateIn(StrictRequest):
    threshold: float = 0.4
    scan_names: bool = False
    candidates: list[str] = Field(default_factory=list)
    max_repeat: int = 3
    max_duplicate_types: int = 5


def _project_or_404(db: Session, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return project


def _bible(project: Project) -> dict:
    return project.plot_bible if isinstance(project.plot_bible, dict) else {}


def _characters(bible: dict) -> list[dict]:
    agent = bible.get("outline_agent") if isinstance(bible.get("outline_agent"), dict) else {}
    top = [item for item in (bible.get("characters") or []) if isinstance(item, dict)]
    agent_cards = [
        item for item in (agent.get("characters") or []) if isinstance(item, dict)
    ]
    return top if len(top) >= len(agent_cards) else agent_cards


def _timeline(bible: dict) -> list[dict]:
    agent = bible.get("outline_agent") if isinstance(bible.get("outline_agent"), dict) else {}
    return [item for item in (agent.get("timeline") or []) if isinstance(item, dict)]


def _names(characters: list[dict]) -> list[str]:
    names: list[str] = []
    for card in characters:
        names.append(str(card.get("name") or ""))
        aliases = card.get("aliases") or card.get("alias") or []
        if isinstance(aliases, str):
            names.append(aliases)
        elif isinstance(aliases, (list, tuple, set)):
            names.extend(str(item) for item in aliases)
    return [name.strip() for name in names if name and name.strip()]


def _qa_state(bible: dict) -> dict:
    qa = bible.get("outline_qa")
    return qa if isinstance(qa, dict) else {}


@router.post("/{project_id}/outline/qa/audit")
def start_qa_audit(
    project_id: int,
    body: QAAuditIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    project = _project_or_404(db, project_id)
    outline = project.outline if isinstance(project.outline, list) else []
    if not outline:
        raise HTTPException(status_code=400, detail="项目还没有章纲")
    start = max(1, int(body.from_chapter))
    end = min(len(outline), int(body.to_chapter or len(outline)))
    if start > end:
        raise HTTPException(status_code=400, detail=f"章节范围无效：{start}-{end}")
    severities = tuple(item for item in body.severity if item)
    if not severities or not set(severities) <= {"high", "medium", "low"}:
        raise HTTPException(status_code=400, detail="severity 只接受 high/medium/low")

    run = create_qa_run(db, project_id, "audit", chapters=end)
    payload = body.model_dump()
    payload["from_chapter"] = start
    payload["to_chapter"] = end
    payload["cache_path"] = str(default_audit_cache_path(project_id))
    background_tasks.add_task(run_qa_audit_job, run.id, project_id, payload)
    return {"status": "pending", "job_id": run.id}


@router.post("/{project_id}/outline/qa/repair")
def start_qa_repair(
    project_id: int,
    body: QARepairIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """只修不重生成：对已有章纲跑 v2 语义修复 + 连续性修复。"""
    project = _project_or_404(db, project_id)
    outline = project.outline if isinstance(project.outline, list) else []
    if not outline:
        raise HTTPException(status_code=400, detail="项目还没有章纲")
    start = max(1, int(body.from_chapter))
    end = min(len(outline), int(body.to_chapter or len(outline)))
    if start > end:
        raise HTTPException(status_code=400, detail=f"章节范围无效：{start}-{end}")
    severities = tuple(item for item in body.severity if item)
    if not severities or not set(severities) <= {"high", "medium", "low"}:
        raise HTTPException(status_code=400, detail="severity 只接受 high/medium/low")

    run = create_qa_run(db, project_id, "repair", chapters=end)
    payload = body.model_dump()
    payload["from_chapter"] = start
    payload["to_chapter"] = end
    background_tasks.add_task(run_qa_repair_job, run.id, project_id, payload)
    return {"status": "pending", "job_id": run.id}


@router.get("/{project_id}/outline/qa/jobs/{job_id}")
def get_qa_job(
    project_id: int,
    job_id: int,
    db: Session = Depends(get_db),
) -> dict:
    run = db.get(OutlineRun, job_id)
    if (
        run is None
        or run.project_id != project_id
        or not str(run.stage or "").startswith("qa:")
    ):
        raise HTTPException(status_code=404, detail="质检任务不存在")
    return outline_run_to_dict(run)


@router.get("/{project_id}/outline/qa/report")
def get_qa_report(project_id: int, db: Session = Depends(get_db)) -> dict:
    project = _project_or_404(db, project_id)
    qa = _qa_state(_bible(project))
    return {
        "project_id": project_id,
        "audit": qa.get("last_audit"),
        "dedup_plan": qa.get("last_dedup_plan"),
        "dedup_apply": qa.get("last_dedup_apply"),
        "gate": qa.get("last_gate"),
    }


@router.post("/{project_id}/outline/qa/gate")
def run_qa_gate(
    project_id: int,
    body: QAGateIn,
    db: Session = Depends(get_db),
) -> dict:
    project = _project_or_404(db, project_id)
    bible = copy.deepcopy(_bible(project))
    characters = _characters(bible)
    outline = [str(item) for item in (project.outline or [])]
    # U-E：把启用的总纲传给门禁，跑时间题材的 C1–C14（无 time_model → skipped）。
    from app.generation import story_plan as _story_plan

    active = _story_plan.active_row(db, project_id)
    plan = (active.payload or {}).get("plan") if active is not None else None
    result = evaluate_gate(
        outline,
        _timeline(bible),
        characters,
        threshold=body.threshold,
        stopwords=_names(characters),
        candidates=body.candidates or None,
        scan_names=body.scan_names,
        max_repeat=body.max_repeat,
        max_duplicate_types=body.max_duplicate_types,
        plan=plan if isinstance(plan, dict) else None,
    )
    payload = result.to_dict()
    payload["generated_at"] = datetime.now(timezone.utc).isoformat()
    qa = _qa_state(bible)
    qa["last_gate"] = payload
    bible["outline_qa"] = qa
    project.plot_bible = bible
    db.commit()
    return payload


@router.post("/{project_id}/outline/qa/dedup")
def start_qa_dedup(
    project_id: int,
    body: QADedupIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    project = _project_or_404(db, project_id)
    qa = _qa_state(_bible(project))
    audit = qa.get("last_audit") if isinstance(qa.get("last_audit"), dict) else {}
    issues = audit.get("issues") if isinstance(audit.get("issues"), list) else []
    if not issues:
        raise HTTPException(status_code=400, detail="还没有审计报告，请先执行审计")

    run = create_qa_run(db, project_id, "dedup", chapters=body.max_chapters)
    background_tasks.add_task(
        run_qa_dedup_plan_job, run.id, project_id, body.model_dump())
    return {"status": "pending", "job_id": run.id}


@router.post("/{project_id}/outline/qa/dedup/apply")
def apply_qa_dedup(
    project_id: int,
    body: QADedupApplyIn,
    db: Session = Depends(get_db),
) -> dict:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="写库需要 confirm=true")
    project = _project_or_404(db, project_id)
    qa = _qa_state(_bible(project))
    plan = qa.get("last_dedup_plan") if isinstance(qa.get("last_dedup_plan"), dict) else {}
    rows = plan.get("proposals") if isinstance(plan.get("proposals"), list) else []
    if not rows:
        raise HTTPException(status_code=400, detail="没有可应用的改写计划，请先生成计划")

    proposals = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            chapter = int(row.get("chapter"))
        except (TypeError, ValueError):
            continue
        summary = str(row.get("summary") or "").strip()
        if chapter < 1 or not summary:
            continue
        proposals[chapter] = {
            "title": str(row.get("title") or "").strip(),
            "summary": summary,
        }

    from tools.outline_qa.dedup_io import apply_dedup_to_db

    result = apply_dedup_to_db(
        db,
        project_id,
        proposals,
        backup_dir=BACKEND / "backups" / "outline-qa",
        prefix_chapters=int(plan.get("prefix_chapters") or 0),
    )
    # apply_dedup_to_db 会提交新的 plot_bible；必须重新读取后再合并 apply 回执，
    # 否则会用旧 bible 覆盖刚写入的章纲/事件/时间线。deepcopy 保证 JSON 字段
    # 被重新赋值，而不是原地修改同一个对象导致 SQLAlchemy 不标脏。
    bible = copy.deepcopy(_bible(project))
    qa = _qa_state(bible)
    qa["last_dedup_apply"] = {
        **result,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    bible["outline_qa"] = qa
    project.plot_bible = bible
    db.commit()
    return qa["last_dedup_apply"]
