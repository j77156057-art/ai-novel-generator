# -*- coding: utf-8 -*-
"""章纲质检后台任务：审计与去重计划。

复用 `OutlineRun` 的「登记任务 → 后台跑 → 前端轮询」模式，用
`stage="qa:audit" / "qa:dedup"` 区分质检任务。
"""
from __future__ import annotations

import copy
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.db import SessionLocal
from app.agents.outline_jobs import outline_run_to_dict
from app.models import OutlineRun, Project
from app.outline_qa import (
    AuditCache,
    audit_outline,
    build_report,
    plan_dedup,
)

logger = logging.getLogger(__name__)

BACKEND = Path(__file__).resolve().parents[2]

STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"


def default_audit_cache_path(project_id: int) -> Path:
    """API 审计的默认缓存位置；按项目隔离，避免提示词哈希串项目。"""
    return (
        BACKEND / "backups" / "outline-qa" / "cache"
        / f"project{project_id}_audit.json"
    )


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _characters(bible: dict) -> list[dict]:
    agent = bible.get("outline_agent") if isinstance(bible.get("outline_agent"), dict) else {}
    top = [item for item in (bible.get("characters") or []) if isinstance(item, dict)]
    agent_cards = [
        item for item in (agent.get("characters") or []) if isinstance(item, dict)
    ]
    return top if len(top) >= len(agent_cards) else agent_cards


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


def create_qa_run(
    db,
    project_id: int,
    kind: str,
    *,
    chapters: int | None = None,
) -> OutlineRun:
    run = OutlineRun(
        project_id=project_id,
        chapters=chapters,
        force=False,
        stage=f"qa:{kind}",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _load_provider(db):
    from app.llm.registry import get_provider_registry
    from app.routers.settings import load_persisted_llm_config

    load_persisted_llm_config(db)
    return get_provider_registry().get("assistant")


def run_qa_audit_job(job_id: int, project_id: int, payload: dict[str, Any]) -> None:
    db = SessionLocal()
    run = None
    try:
        run = db.get(OutlineRun, job_id)
        if run is None:
            return
        run.status = STATUS_RUNNING
        run.stage = "qa:audit:running"
        run.started_at = _now()
        db.commit()

        project = db.get(Project, project_id)
        if project is None:
            raise RuntimeError("项目不存在（可能已被删除）")
        outline = [str(item) for item in (project.outline or [])]
        bible = copy.deepcopy(
            project.plot_bible if isinstance(project.plot_bible, dict) else {})
        characters = _characters(bible)
        provider = _load_provider(db)

        start = max(1, int(payload.get("from_chapter") or 1))
        end = payload.get("to_chapter")
        end = min(len(outline), int(end)) if end else len(outline)
        if start > end:
            raise ValueError(f"章节范围无效：{start}-{end}")

        cache_path = payload.get("cache_path")
        cache = AuditCache(str(cache_path)) if cache_path else None
        result = audit_outline(
            provider,
            str(project.title or ""),
            outline,
            start=start,
            end=end,
            characters=characters,
            chunk_size=int(payload.get("chunk_size") or 40),
            overlap=int(payload.get("overlap") or 5),
            severities=tuple(payload.get("severity") or ("high", "medium")),
            cache=cache,
            passes=int(payload.get("passes") or 1),
        )
        if cache is not None:
            try:
                cache.save()
            except OSError:
                logger.warning("审计缓存写入失败：%s", cache_path, exc_info=True)
        if result["failed_chunks"] and not result["issues"]:
            raise RuntimeError("审计全部失败，没有拿到任何结果")
        report = build_report(
            project_id,
            result["issues"],
            total_chapters=len(outline),
            metrics={
                "range": [start, end],
                "chunks": result["chunks"],
                "cached_chunks": result["cached_chunks"],
                "failed_chunks": result["failed_chunks"],
                "calls": result["calls"],
                "prompt_tokens": result["prompt_tokens"],
                "completion_tokens": result["completion_tokens"],
                "total_tokens": result["total_tokens"],
                "model": result["model"],
                "elapsed_seconds": result["elapsed_seconds"],
                "cache_hit_rate": result["cache_hit_rate"],
                "cache_path": str(cache_path) if cache_path else None,
            },
        )
        report_dict = report.to_dict()
        report_dict["range"] = [start, end]
        qa = bible.get("outline_qa") if isinstance(bible.get("outline_qa"), dict) else {}
        qa["last_audit"] = report_dict
        bible["outline_qa"] = qa
        project.plot_bible = bible

        run.result_json = json.dumps(report_dict, ensure_ascii=False)
        run.status = STATUS_SUCCESS
        run.stage = "qa:audit:done"
    except Exception as exc:  # noqa: BLE001
        logger.exception("章纲审计任务失败 job=%s", job_id)
        if run is not None:
            run.status = STATUS_FAILED
            run.stage = "qa:audit:failed"
            run.error = f"{type(exc).__name__}: {exc}"
    finally:
        if run is not None:
            run.finished_at = _now()
            try:
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
        db.close()


def run_qa_dedup_plan_job(job_id: int, project_id: int, payload: dict[str, Any]) -> None:
    db = SessionLocal()
    run = None
    try:
        run = db.get(OutlineRun, job_id)
        if run is None:
            return
        run.status = STATUS_RUNNING
        run.stage = "qa:dedup:running"
        run.started_at = _now()
        db.commit()

        project = db.get(Project, project_id)
        if project is None:
            raise RuntimeError("项目不存在（可能已被删除）")
        bible = copy.deepcopy(
            project.plot_bible if isinstance(project.plot_bible, dict) else {})
        qa = bible.get("outline_qa") if isinstance(bible.get("outline_qa"), dict) else {}
        audit = qa.get("last_audit") if isinstance(qa.get("last_audit"), dict) else {}
        issues = audit.get("issues") if isinstance(audit.get("issues"), list) else []
        if not issues:
            raise RuntimeError("还没有审计报告，请先执行审计")

        outline = [str(item) for item in (project.outline or [])]
        characters = _characters(bible)
        provider = _load_provider(db)
        plan = plan_dedup(
            provider,
            str(project.title or ""),
            outline,
            characters,
            issues,
            batch_size=int(payload.get("batch_size") or 15),
            max_chapters=int(payload.get("max_chapters") or 60),
            context=int(payload.get("context") or 3),
        )
        result = {
            "targets": [target["chapter"] for target in plan["targets"]],
            "proposals": [
                {"chapter": chapter, **proposal}
                for chapter, proposal in sorted(plan["proposals"].items())
            ],
            "chunks": plan["chunks"],
            "failed_batches": plan["failed_batches"],
            "calls": plan["calls"],
            "prompt_tokens": plan["prompt_tokens"],
            "completion_tokens": plan["completion_tokens"],
            "total_tokens": plan["total_tokens"],
            "model": plan["model"],
            "elapsed_seconds": plan["elapsed_seconds"],
            "prefix_chapters": int(payload.get("prefix_chapters") or 0),
            "generated_at": _now().isoformat(),
        }
        qa["last_dedup_plan"] = result
        bible["outline_qa"] = qa
        project.plot_bible = bible
        run.result_json = json.dumps(result, ensure_ascii=False)
        run.status = STATUS_SUCCESS
        run.stage = "qa:dedup:done"
    except Exception as exc:  # noqa: BLE001
        logger.exception("章纲去重计划失败 job=%s", job_id)
        if run is not None:
            run.status = STATUS_FAILED
            run.stage = "qa:dedup:failed"
            run.error = f"{type(exc).__name__}: {exc}"
    finally:
        if run is not None:
            run.finished_at = _now()
            try:
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
        db.close()


def run_qa_repair_job(job_id: int, project_id: int, payload: dict[str, Any]) -> None:
    """只修不重生成：对已有章纲跑 v2 语义修复 + 连续性修复。"""
    db = SessionLocal()
    run = None
    try:
        run = db.get(OutlineRun, job_id)
        if run is None:
            return
        run.status = STATUS_RUNNING
        run.stage = "qa:repair:running"
        run.started_at = _now()
        db.commit()

        project = db.get(Project, project_id)
        if project is None:
            raise RuntimeError("项目不存在（可能已被删除）")
        outline = [str(item) for item in (project.outline or [])]
        if not outline:
            raise RuntimeError("项目还没有章纲")
        start = max(1, int(payload.get("from_chapter") or 1))
        end = min(len(outline), int(payload.get("to_chapter") or len(outline)))
        if start > end:
            raise ValueError(f"章节范围无效：{start}-{end}")
        severities = tuple(payload.get("severity") or ("high", "medium"))

        provider = _load_provider(db)
        from app.agents.outline_jobs import run_semantic_pipeline

        result = run_semantic_pipeline(
            db, project, provider, start, end,
            run=run,
            severities=severities,
            max_chapters=int(payload.get("max_chapters") or 10),
            deep=bool(payload.get("deep", True)),
        )
        result["range"] = [start, end]
        run.result_json = json.dumps(result, ensure_ascii=False)
        run.status = STATUS_SUCCESS
        run.stage = "qa:repair:done"
    except Exception as exc:  # noqa: BLE001
        logger.exception("章纲修复任务失败 job=%s", job_id)
        if run is not None:
            run.status = STATUS_FAILED
            run.stage = "qa:repair:failed"
            run.error = f"{type(exc).__name__}: {exc}"
    finally:
        if run is not None:
            run.finished_at = _now()
            try:
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
        db.close()


__all__ = [
    "create_qa_run",
    "outline_run_to_dict",
    "run_qa_audit_job",
    "run_qa_dedup_plan_job",
    "run_qa_repair_job",
]
