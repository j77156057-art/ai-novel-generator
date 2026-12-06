# -*- coding: utf-8 -*-
"""作者 Agent 编排的后台任务执行层（大纲 → 写手 → 助理终审）。

与 `app.agents.outline_jobs` 同一套模式：

- `POST .../author/run` 只登记一条 `AuthorRun` 并立刻返回 job_id；
- 真正的编排跑在 FastAPI `BackgroundTasks` 线程池里（`run_author_job`）；
- 前端按 `GET .../author/jobs/{job_id}` 轮询。

三条硬约束与大纲/蒸馏任务一致：**绝不复用请求 session**、**异常必须落库**、
**不伪造状态**（终审 fail 也是任务成功，结论写进 result）。

额外一条：编排会写正文，必须占用项目级生成租约（`generation.inflight`），
否则用户同时点「生成」会并发写两段。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from app.db import SessionLocal
from app.models import AuthorRun, Project

logger = logging.getLogger(__name__)

STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"


def _now() -> datetime:
    """与 `models._utcnow` 一致的 naive UTC。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def create_author_run(
    db,
    project_id: int,
    chapter_range: str | None,
    max_chars: int | None,
) -> AuthorRun:
    """只登记任务，不调用模型。"""
    run = AuthorRun(
        project_id=project_id,
        chapter_range=chapter_range,
        max_chars=max_chars,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _resolve_chapter_label(db, project: Project, raw: str | None) -> str | None:
    """短篇没有章号；连载按入参或「下一章」推导。"""
    from app.generation.chapter_labels import resolve
    from app.generation.engine import is_short_project

    if is_short_project(project):
        return None
    return resolve(db, project, raw)["label"]


def run_author_job(
    job_id: int,
    project_id: int,
    chapter_range: str | None,
    max_chars: int | None,
    auto_rework: bool,
    max_rework_rounds: int,
) -> None:
    """后台执行作者编排。使用独立 session，异常一律落库。"""
    from app.generation.inflight import AUTHOR_LEASE_SECONDS, end, try_begin

    db = SessionLocal()
    run = None
    leased = False
    try:
        run = db.get(AuthorRun, job_id)
        if run is None:
            return
        if not try_begin(project_id, ttl=AUTHOR_LEASE_SECONDS):
            run.status = STATUS_FAILED
            run.stage = "失败"
            run.error = "该项目已有生成在进行中；请等当前生成结束后再试"
            return
        leased = True

        run.status = STATUS_RUNNING
        run.stage = "正在准备大纲"
        run.started_at = _now()
        db.commit()

        project = db.get(Project, project_id)
        if project is None:
            raise RuntimeError("项目不存在（可能已被删除）")

        # 后台线程独立 session：模型配置必须重新加载。
        from app.routers.settings import load_persisted_llm_config

        load_persisted_llm_config(db)
        from app.llm.registry import get_provider_registry

        registry = get_provider_registry()
        writer_provider = registry.get("writer")
        outline_provider = registry.get("assistant")

        label = _resolve_chapter_label(db, project, chapter_range)
        run.chapter_range = label
        run.stage = f"写手正在写{label or '正文'}"
        db.commit()

        from app.agents.author import run_author_agent

        result = run_author_agent(
            db, project, writer_provider,
            chapter_range=label,
            max_chars=max_chars,
            auto_rework=bool(auto_rework),
            max_rework_rounds=int(max_rework_rounds),
            outline_provider=outline_provider,
        )
        run.result_json = json.dumps(result, ensure_ascii=False)
        run.status = STATUS_SUCCESS
        run.stage = "已完成"
    except Exception as exc:  # noqa: BLE001 —— 任何异常都必须落库
        logger.exception("作者编排任务失败 job=%s", job_id)
        if run is not None:
            run.status = STATUS_FAILED
            run.stage = "失败"
            run.error = f"{type(exc).__name__}: {exc}"
    finally:
        if leased:
            end(project_id)
        if run is not None:
            run.finished_at = _now()
            try:
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
        db.close()


def author_run_to_dict(run: AuthorRun) -> dict:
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
        "chapter_range": run.chapter_range,
        "max_chars": run.max_chars,
        "result": result,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }
