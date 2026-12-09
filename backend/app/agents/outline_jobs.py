# -*- coding: utf-8 -*-
"""全量大纲生成的后台任务执行层。

与 `app.style.jobs` 同一套模式：

- `POST .../outline/full` 只登记一条 `OutlineRun` 并立刻返回 job_id；
- 真正的生成跑在 FastAPI `BackgroundTasks` 线程池里（`run_outline_job`）；
- 前端按 `GET .../outline/jobs/{job_id}` 轮询。

三条硬约束与蒸馏任务一致：**绝不复用请求 session**、**异常必须落库**、
**不伪造状态**（`incomplete` / `skipped` 都算 success，原因写进 result）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from app.db import SessionLocal
from app.models import OutlineRun, Project

logger = logging.getLogger(__name__)

STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"

#: 大纲 Agent 的正常终态（都算任务成功，结论看 result_json）。
_SUCCESS_RESULTS = ("generated", "incomplete", "skipped", "ok", "extended")


def _now() -> datetime:
    """与 `models._utcnow` 一致的 naive UTC。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def create_outline_run(db, project_id: int, chapters: int | None, force: bool) -> OutlineRun:
    """只登记任务，不调用模型。"""
    run = OutlineRun(
        project_id=project_id,
        chapters=chapters,
        force=bool(force),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def run_outline_job(
    job_id: int,
    project_id: int,
    chapters: int | None,
    force: bool,
    keep_existing: bool = False,
) -> None:
    """后台执行全量大纲生成。使用独立 session，异常一律落库。"""
    db = SessionLocal()
    run = None
    try:
        run = db.get(OutlineRun, job_id)
        if run is None:
            return
        run.status = STATUS_RUNNING
        run.stage = "正在生成全书大纲"
        run.started_at = _now()
        db.commit()

        project = db.get(Project, project_id)
        if project is None:
            raise RuntimeError("项目不存在（可能已被删除）")

        # 后台线程独立 session：模型配置必须重新加载。
        from app.routers.settings import load_persisted_llm_config

        load_persisted_llm_config(db)
        from app.llm.registry import get_provider_registry

        provider = get_provider_registry().get("assistant")
        from app.agents.author import run_outline_agent

        result = run_outline_agent(
            db, project, provider,
            mode="full", force=bool(force), chapters=chapters,
            keep_existing=bool(keep_existing),
        )
        outcome = str(result.get("status") or "")
        run.result_json = json.dumps(result, ensure_ascii=False)
        if outcome in _SUCCESS_RESULTS:
            run.status = STATUS_SUCCESS
            run.stage = "已完成"
        else:
            run.status = STATUS_FAILED
            run.error = str(result.get("reason") or "全书大纲生成失败")
            run.stage = "失败"
    except Exception as exc:  # noqa: BLE001 —— 任何异常都必须落库
        logger.exception("全量大纲任务失败 job=%s", job_id)
        if run is not None:
            run.status = STATUS_FAILED
            run.stage = "失败"
            run.error = f"{type(exc).__name__}: {exc}"
    finally:
        if run is not None:
            run.finished_at = _now()
            try:
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
        db.close()


def outline_run_to_dict(run: OutlineRun) -> dict:
    """轮询回执：给前端最少但够用的字段。"""
    result = None
    if run.result_json:
        try:
            result = json.loads(run.result_json)
        except (TypeError, ValueError):
            result = None
    return {
        "job_id": run.id,
        "project_id": run.project_id,
        "status": run.status,
        "stage": run.stage,
        "chapters": run.chapters,
        "result": result,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }
