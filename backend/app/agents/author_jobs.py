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
        # 作者编排的统一交接信息已在 run_author_agent 生成。这里再落一个
        # 稳定的顶层 agent 标记，方便助理/前端按任务类型消费，而不必理解
        # 作者内部的 outline/writer/assistant 字典结构。
        result.setdefault("agent", "author")
        result.setdefault("next_action", "acceptance" if result.get("status") == "pass" else "review_or_rework")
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
    """轮询回执：只给前端用户可理解的作者结果。

    ``result_json`` 内部可以保留任务图和交接审计，但这些字段属于 Agent
    控制面，不能随着作者任务接口暴露给浏览器。这里使用显式白名单，避免
    后续在作者 Agent 里新增内部字段时意外变成公共 API。
    """
    result = None
    if run.result_json:
        try:
            raw = json.loads(run.result_json)
            if isinstance(raw, dict):
                result = _public_author_result(raw)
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


def _public_author_result(raw: dict) -> dict:
    """从作者内部回执提取稳定的用户结果。

    任务图、契约文本、Agent 交接对象和模型编排细节只留在后台审计数据中。
    正文本身也不应出现在作者任务回执里，正文由章节阅读接口提供。
    """

    allowed = {
        "role", "status", "chapter_range", "rework_rounds",
        "manual_required", "body_repair", "outline", "writer", "assistant",
        "review_history",
    }
    result = {key: raw[key] for key in allowed if key in raw}
    if isinstance(result.get("outline"), dict):
        outline = result["outline"]
        result["outline"] = {
            key: outline[key]
            for key in ("role", "status", "chapters", "chapter", "reason")
            if key in outline
        }
    if isinstance(result.get("writer"), dict):
        writer = result["writer"]
        result["writer"] = {
            key: writer[key]
            for key in ("role", "status", "segment_no", "chapter_range", "chars", "quality")
            if key in writer
        }
    return result
