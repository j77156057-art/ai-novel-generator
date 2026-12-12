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
from pathlib import Path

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


def run_semantic_pipeline(
    db,
    project,
    provider,
    start: int,
    end: int,
    *,
    run: OutlineRun | None = None,
    backup_dir: Path | None = None,
    severities: tuple[str, ...] = ("high", "medium"),
    max_chapters: int = 10,
    deep: bool = False,
) -> dict:
    """v2 语义修复 + 连续性扫描/修复，返回可并入 result_json 的片段。

    生成任务和「只修不重生成」的质检任务共用同一条流水线；``run``
    只用于推进 stage，方便前端轮询。
    """
    result: dict = {}
    backup_root = backup_dir or (
        Path(__file__).resolve().parents[2] / "backups" / "outline-qa")

    def _stage(name: str) -> None:
        if run is not None:
            run.stage = name
            db.commit()

    if end - start + 1 >= 10:
        # v2 语义修复：按审计问题定向换 beat（带整弧查重），修完复审计。
        try:
            from app.outline_qa.semantic_repair import repair_semantic_issues

            _stage("qa:semantic:running")
            result["semantic_audit_repair"] = repair_semantic_issues(
                db, project, provider, start, end,
                max_chapters=max_chapters,
                severities=severities,
                backup_dir=backup_root,
            )
        except Exception as exc:  # noqa: BLE001 - 修复失败不推翻已有章纲
            logger.exception("章纲语义审计修复失败")
            result["semantic_audit_repair"] = {
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
            }
    if deep and end - start + 1 >= 10:
        # 结构字段 + 读者视角 + 跨远距离重复；每 10 章一组，只改被标记章。
        try:
            from app.outline_qa.genre_profile import resolve_profile
            from app.outline_qa.reader_critic import reader_review
            from app.outline_qa.retrieval import judge_duplicates
            from app.outline_qa.structure_gate import (
                repair_flagged,
                structure_gate,
            )

            profile = resolve_profile(project, db)
            title = str(getattr(project, "title", "") or "")
            blocks: list[dict] = []
            fixed_all: list[int] = []
            for block_start in range(start, end + 1, 10):
                block_end = min(block_start + 9, end)
                _stage("qa:structure:running")
                structure = structure_gate(
                    db, project, provider, block_start, block_end,
                    max_chapters=max_chapters,
                    backup_dir=backup_root,
                    profile=profile,
                )
                _stage("qa:reader:running")
                reader = reader_review(
                    provider, title, list(project.outline or []),
                    block_start, block_end,
                    persona=profile.get("reader_persona"),
                )
                _stage("qa:retrieval:running")
                duplicates = judge_duplicates(
                    provider, title, list(project.outline or []),
                    block_start, block_end,
                    threshold=profile.get("similarity_threshold"),
                )
                flags: dict[int, list[str]] = {}
                for chapter in reader.get("bored") or []:
                    flags.setdefault(chapter, []).append("读者跳章风险 ≥4")
                for row in duplicates.get("duplicates") or []:
                    flags.setdefault(int(row["chapter"]), []).append(
                        f"与第{row['duplicate_of']}章重复：{row['reason']}")
                repair = repair_flagged(
                    db, project, provider, block_start, block_end, flags,
                    max_chapters=max_chapters, backup_dir=backup_root,
                )
                fixed_all.extend(repair.get("fixed") or [])
                blocks.append({
                    "block": [block_start, block_end],
                    "structure": {
                        "fixed": structure.get("repair", {}).get("fixed"),
                        "remaining": structure.get("remaining"),
                    },
                    "reader": {
                        "bored": reader.get("bored"),
                        "risk": {
                            row["chapter"]: row["risk"]
                            for row in reader.get("rows") or []
                        },
                    },
                    "duplicates": duplicates.get("duplicates"),
                    "repair": {
                        "fixed": repair.get("fixed"),
                        "rejected": repair.get("rejected"),
                    },
                })
            result["deep_qa"] = {
                "blocks": blocks,
                "fixed": sorted(set(fixed_all)),
            }
        except Exception as exc:  # noqa: BLE001 - 深度检查失败不推翻已有章纲
            logger.exception("章纲深度检查失败")
            result["deep_qa"] = {
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
            }
    if end >= start:
        # 连续性扫描是确定性规则、不调模型，只修扫描确认为真的问题。
        try:
            from app.outline_qa.continuity_repair import (
                repair_continuity_issues,
            )
            from app.outline_qa.continuity_scan import scan_continuity

            _stage("qa:continuity:scan")
            scan_before = scan_continuity(project, start, end)
            result["continuity_scan"] = {
                "summary": scan_before.get("summary"),
                "issues": scan_before.get("deterministic_issues"),
            }
            if scan_before.get("deterministic_issues"):
                _stage("qa:continuity:repair")
                result["continuity_repair"] = repair_continuity_issues(
                    db, project, provider, start, end,
                    max_chapters=max_chapters,
                    backup_dir=backup_root,
                )
                scan_after = scan_continuity(project, start, end)
                result["continuity_recheck"] = scan_after.get("summary")
            _stage("qa:repair:done")
        except Exception as exc:  # noqa: BLE001 - 修复失败不推翻已有章纲
            logger.exception("章纲连续性修复失败")
            result["continuity_repair"] = {
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
            }
    return result


def run_outline_job(
    job_id: int,
    project_id: int,
    chapters: int | None,
    force: bool,
    keep_existing: bool = False,
    state_first: bool | None = None,
    block_size: int = 10,
    max_retries: int = 1,
    guidance: str | None = None,
    forbidden_terms: list[str] | None = None,
    replace_start: int | None = None,
    replace_end: int | None = None,
    quality_targets: dict[str, int] | None = None,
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
            state_first=state_first,
            block_size=int(block_size),
            max_retries=int(max_retries),
            guidance=guidance,
            forbidden_terms=forbidden_terms,
            replace_start=replace_start,
            replace_end=replace_end,
            quality_targets=quality_targets,
        )
        outcome = str(result.get("status") or "")
        if outcome in ("generated", "incomplete"):
            range_ = result.get("replace_range")
            if range_:
                repair_start, repair_end = int(range_[0]), int(range_[1])
            else:
                repair_start = int(result.get("kept") or 0) + 1
                repair_end = int(
                    result.get("expected") or result.get("chapters") or 0
                )
            backup_root = (
                Path(__file__).resolve().parents[2] / "backups" / "outline-qa"
            )
            if repair_end >= repair_start and repair_end - repair_start + 1 >= 100:
                try:
                    from app.outline_qa.repair import (
                        repair_block_quotas,
                        repair_range,
                    )

                    run.stage = "qa:repair:running"
                    db.commit()
                    result["semantic_repair"] = repair_range(
                        db, project, provider,
                        repair_start, repair_end,
                        backup_dir=backup_root,
                    )
                    # 语义修复可能把块里最后一处反转/关系改没；块审计兜底。
                    run.stage = "qa:quota:running"
                    db.commit()
                    result["quota_repair"] = repair_block_quotas(
                        db, project, provider,
                        repair_start, repair_end,
                        backup_dir=backup_root,
                    )
                except Exception as exc:  # noqa: BLE001 - 修复失败不推翻已生成章纲
                    logger.exception("章纲语义修复失败 job=%s", job_id)
                    result["semantic_repair"] = {
                        "status": "failed",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
            if repair_end >= repair_start:
                result.update(run_semantic_pipeline(
                    db, project, provider, repair_start, repair_end,
                    run=run, backup_dir=backup_root,
                    deep=repair_end - repair_start + 1 <= 200,
                ))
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
