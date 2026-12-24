# -*- coding: utf-8 -*-
"""开源单用户运行诊断。

这个路由只读汇总服务当前状态，密钥永远只返回是否存在和脱敏值。SQLite
备份使用原生 backup API，备份文件落在 ``experiments``，不会覆盖正在运行的库。
"""
from __future__ import annotations

import logging
import os
import hashlib
import sqlite3
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import case, func, select, text
from sqlalchemy.orm import Session

from app import health as health_mod
from app.config import settings as app_settings
from app.db import engine
from app.db import get_db
from app.llm.registry import ASSISTANT_ROLE, DISTILLER_ROLE, WRITER_ROLE
from app.models import AgentRun, Evidence
from app.generation.ensemble_consent import (
    TASK as ENSEMBLE_TASK,
    request_stop,
    resume_capability,
    usage_summary,
)
from app.agent_run_meta import STALE_SECONDS, payload as run_payload, request_cancel, take_over
from app.routers.settings import _role_block
from app.web_search import service as web_search_service

router = APIRouter(prefix="/api/diagnostics", tags=["diagnostics"])

_log = logging.getLogger(__name__)

#: 备份落盘目录。容器/私有化部署用 `BACKUP_DIR` 指到数据卷内
#: （默认位置在仓库 `experiments/` 下，镜像里那不是持久卷）。
#: 用模块级常量（而不是函数）是为了让测试照旧 `monkeypatch.setattr(diagnostics, "_BACKUP_DIR", ...)`。
_BACKUP_DIR = Path(
    os.environ.get("BACKUP_DIR")
    or getattr(app_settings, "backup_dir", "")
    or (Path(__file__).resolve().parents[3] / "experiments" / "diagnostics" / "backups")
)
_STALE_SECONDS = STALE_SECONDS


def _stale(run: AgentRun) -> bool:
    started = run.lease_at or run.started_at
    return bool(run.status == "running" and started and (
        datetime.now(timezone.utc) - started.replace(tzinfo=timezone.utc)).total_seconds() > STALE_SECONDS)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _database_path() -> Path | None:
    if not str(engine.url).startswith("sqlite") or not engine.url.database:
        return None
    path = Path(engine.url.database)
    return path if path.is_absolute() else (Path.cwd() / path).resolve()


def _safe_relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path(__file__).resolve().parents[3]).as_posix()
    except ValueError:
        return path.name


def _database_status() -> dict[str, Any]:
    path = _database_path()
    result: dict[str, Any] = {
        "ok": False,
        "dialect": engine.url.get_backend_name(),
        "path": _safe_relative(path) if path else None,
        "size_bytes": None,
        "journal_mode": None,
    }
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            if path and path.exists():
                result["size_bytes"] = path.stat().st_size
            if path:
                row = connection.execute(text("PRAGMA journal_mode")).first()
                result["journal_mode"] = str(row[0]) if row else None
        result["ok"] = True
    except Exception:  # noqa: BLE001 - 诊断接口不能把内部路径回显给浏览器
        result["error"] = "数据库连接失败，请查看服务日志"
    return result


def _run_status(db: Session) -> dict[str, Any]:
    try:
        counts = {
            row.status: int(row.total)
            for row in db.execute(
                select(AgentRun.status, func.count(AgentRun.id).label("total")).group_by(AgentRun.status)
            ).all()
        }
    except Exception:  # noqa: BLE001 - 新库尚未建表时诊断仍应可用
        return {
            "pending": 0,
            "running": 0,
            "success": 0,
            "failed": 0,
            "stale_running": 0,
            "recent_failures": [],
            "available": False,
            "error": "AgentRun 表尚未就绪",
        }
    # 授权建议信息不能记成一次助手调用。合演按单次授权汇总，明细列出真实请求数。
    role = case((AgentRun.task_type == ENSEMBLE_TASK, "ensemble"), else_=AgentRun.role)
    telemetry_rows = db.execute(
        select(
            role.label("role"),
            func.count(AgentRun.id).label("calls"),
            func.sum(func.coalesce(AgentRun.input_tokens, 0)).label("input_tokens"),
            func.sum(func.coalesce(AgentRun.output_tokens, 0)).label("output_tokens"),
            func.sum(func.coalesce(AgentRun.cost_usd, 0)).label("cost_usd"),
            func.avg(AgentRun.duration_ms).label("avg_duration_ms"),
            func.sum(case((AgentRun.status == "failed", 1), else_=0)).label("failures"),
        )
        .where(AgentRun.status.notin_(("offered", "declined", "approved")))
        .group_by(role)
    ).all()
    telemetry = {
        str(row.role or "unknown"): {
            "calls": int(row.calls or 0),
            "input_tokens": int(row.input_tokens or 0),
            "output_tokens": int(row.output_tokens or 0),
            "cost_usd": float(row.cost_usd or 0),
            "avg_duration_ms": int(row.avg_duration_ms or 0),
            "failures": int(row.failures or 0),
        }
        for row in telemetry_rows
    }
    running = db.scalars(select(AgentRun).where(AgentRun.status == "running")).all()
    stale = [run for run in running if _stale(run)]
    recent_failures = db.scalars(
        select(AgentRun).where(AgentRun.status == "failed").order_by(AgentRun.id.desc()).limit(8)
    ).all()
    recent_ensembles = db.scalars(select(AgentRun).where(
        AgentRun.task_type == ENSEMBLE_TASK, AgentRun.status.in_(("approved", "running", "success", "failed"))
    ).order_by(AgentRun.id.desc()).limit(5)).all()

    def brief(run: AgentRun) -> dict[str, Any]:
        return {
            "id": run.id,
            "project_id": run.project_id,
            "role": run.role,
            "model": run.model,
            "note": (run.note or "")[:180],
            "task_type": run.task_type,
            "attempt": run.attempt,
            "max_attempts": run.max_attempts,
            "duration_ms": run.duration_ms,
            "error_code": run.error_code,
            "input_tokens": run.input_tokens,
            "output_tokens": run.output_tokens,
            "cost_usd": run.cost_usd,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        }

    return {
        "pending": counts.get("pending", 0) + counts.get("queued", 0),
        "running": counts.get("running", 0),
        "success": counts.get("success", 0),
        "failed": counts.get("failed", 0),
        "stale_running": len(stale),
        "stale_runs": [brief(run) for run in stale[:8]],
        "recent_failures": [brief(run) for run in recent_failures],
        "recent_ensembles": [dict(id=run.id, status=run.status, project_id=run.project_id,
                                  **usage_summary(run)) for run in recent_ensembles],
        "telemetry": telemetry,
        "available": True,
    }


def _model_status() -> dict[str, Any]:
    result: dict[str, Any] = {}
    for role, label in ((WRITER_ROLE, "正文"), (ASSISTANT_ROLE, "助手"), (DISTILLER_ROLE, "蒸馏")):
        try:
            block = _role_block(role)
            result[role] = {
                "label": block.get("label") or label,
                "provider": block.get("provider"),
                "model": block.get("model"),
                "effective_provider": block.get("effective_provider", block.get("provider")),
                "is_fallback": bool(block.get("is_fallback")),
                "has_key": bool(block.get("has_key")),
                "thinking": block.get("thinking"),
            }
        except Exception as exc:  # noqa: BLE001
            result[role] = {"label": label, "ok": False, "error": str(exc)[:180]}
    return result


def build_report(db: Session) -> dict[str, Any]:
    health = health_mod.snapshot()
    search = web_search_service.load_config(db)
    runs = _run_status(db)
    report = {
        "generated_at": _now_iso(),
        "ok": True,
        "version": {
            "git_sha": health.get("git_sha"),
            "dirty": health.get("dirty"),
            "fresh": health.get("fresh"),
            "started_at": health.get("started_at"),
            "build_time": health.get("build_time"),
            "build_time_file": health.get("build_time_file"),
        },
        "database": _database_status(),
        "models": _model_status(),
        "web_search": {
            "enabled": search.enabled,
            "configured": search.configured,
            "provider": search.provider,
            "has_key": bool(search.api_key),
            "base_url": search.base_url,
            "max_results": search.max_results,
            "timeout": search.timeout,
            "writer_enabled": search.writer_enabled,
        },
        "agent_runs": runs,
        "recovery": {
            "stale_runs": runs["stale_running"],
            "recoverable": True,
            "stale_after_minutes": _STALE_SECONDS // 60,
        },
    }
    report["ok"] = bool(report["database"]["ok"] and report["version"]["fresh"] is not False)
    return report


@router.get("")
def diagnostics(db: Session = Depends(get_db)) -> dict[str, Any]:
    return build_report(db)


@router.get("/report")
def diagnostics_report(db: Session = Depends(get_db)) -> dict[str, Any]:
    return build_report(db)


def _make_backup() -> Path:
    source = _database_path()
    if source is None or not source.exists():
        raise HTTPException(status_code=400, detail="当前数据库不是可备份的 SQLite 文件")
    _BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    target = _BACKUP_DIR / f"novel-{stamp}-{os.getpid()}.db"
    source_conn = sqlite3.connect(str(source), timeout=15)
    target_conn = sqlite3.connect(str(target))
    try:
        source_conn.backup(target_conn)
        check = target_conn.execute("PRAGMA quick_check").fetchone()
        if not check or str(check[0]).lower() != "ok":
            raise RuntimeError("SQLite 备份完整性检查失败")
        target_conn.commit()
    finally:
        target_conn.close()
        source_conn.close()
    return target


def _inspect_backup(path: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    integrity = "unknown"
    try:
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=8)
        try:
            row = connection.execute("PRAGMA quick_check").fetchone()
            integrity = "ok" if row and str(row[0]).lower() == "ok" else "failed"
        finally:
            connection.close()
    except sqlite3.Error:
        integrity = "failed"
    stat = path.stat()
    return {
        "filename": path.name,
        "size_bytes": stat.st_size,
        "created_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
        "sha256": digest.hexdigest(),
        "integrity": integrity,
    }


def _backup_path(filename: str) -> Path:
    """解析备份文件名，只允许 diagnostics/backups 目录内的现有文件。"""
    name = Path(str(filename or "")).name
    if name != filename or not name.endswith(".db"):
        raise HTTPException(status_code=400, detail="备份文件名无效")
    path = (_BACKUP_DIR / name).resolve()
    if path.parent != _BACKUP_DIR.resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail="备份不存在")
    return path


def _backup_preview(path: Path) -> dict[str, Any]:
    """以只读方式读取备份摘要，不返回正文或绝对路径。"""
    try:
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=8)
        try:
            tables = [
                str(row[0]) for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall()
            ]
            counts: dict[str, int] = {}
            for table in tables:
                quoted = '"' + table.replace('"', '""') + '"'
                counts[table] = int(connection.execute(f"SELECT count(*) FROM {quoted}").fetchone()[0])
            quick = connection.execute("PRAGMA quick_check").fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise HTTPException(status_code=422, detail="备份无法读取或完整性检查失败") from exc
    return {"filename": path.name, "integrity": "ok" if quick and str(quick[0]).lower() == "ok" else "failed", "tables": counts}


@router.post("/backup")
def create_backup() -> dict[str, Any]:
    target = _make_backup()
    detail = _inspect_backup(target)
    return {
        "ok": True,
        **detail,
        "path": _safe_relative(target),
        # 下载必须指名文件：下载端点不再「每次 GET 现造一份整库备份」。
        "download_url": f"/api/diagnostics/backup/download?filename={quote(target.name)}",
    }


@router.get("/backup/download")
def download_backup(filename: str = "") -> FileResponse:
    """下载**已存在**的备份文件。

    以前这个端点是「GET 一次就现场拷一份整库」（`_make_backup()`）：一个 652MB 的
    库被点几次就是几百 MB 的额外磁盘与 IO，而前端实际只想要「我刚建的那份」。
    现在只发已存在的文件，文件名由 `POST /api/diagnostics/backup` 返回的
    `download_url` 带过来。

    Args:
        filename: 备份文件名（不含目录）。缺失 / 含 `..` / 绝对路径 / 非 `.db` → 422。

    Raises:
        HTTPException: 422 文件名非法；404 文件不存在（或不在备份目录内）。
    """
    name = str(filename or "").strip()
    if (
        not name
        or ".." in name
        or "/" in name
        or "\\" in name
        or Path(name).is_absolute()
        or Path(name).name != name
        or not name.endswith(".db")
    ):
        raise HTTPException(status_code=422, detail="备份文件名无效")
    # 目录白名单与存在性复用 `_backup_path`（preview / restore-to-copy 也在用，
    # 别在这条路径上另写一套判断）。
    target = _backup_path(name)
    _log.info("event=backup.download filename=%s", target.name)
    return FileResponse(target, filename=target.name, media_type="application/x-sqlite3")


@router.get("/backups")
def list_backups() -> dict[str, Any]:
    if not _BACKUP_DIR.exists():
        return {"backups": []}
    items = []
    for path in sorted(_BACKUP_DIR.glob("*.db"), key=lambda item: item.stat().st_mtime, reverse=True)[:20]:
        try:
            items.append(_inspect_backup(path))
        except OSError:
            continue
    return {"backups": items}


@router.get("/backups/{filename}/preview")
def preview_backup(filename: str) -> dict[str, Any]:
    return _backup_preview(_backup_path(filename))


@router.post("/backups/{filename}/restore-to-copy")
def restore_backup_to_copy(filename: str) -> dict[str, Any]:
    """恢复到新副本，不覆盖当前库。"""
    source = _backup_path(filename)
    if _backup_preview(source)["integrity"] != "ok":
        raise HTTPException(status_code=422, detail="备份完整性检查未通过，不能恢复")
    restore_dir = (_BACKUP_DIR / "restored").resolve()
    restore_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    target = restore_dir / f"{source.stem}-restore-{stamp}-{os.getpid()}.db"
    shutil.copy2(source, target)
    detail = _inspect_backup(target)
    return {"ok": True, "source": source.name, "restored": {**detail, "path": _safe_relative(target)}, "note": "已恢复到新副本，当前数据库未被覆盖。"}


@router.get("/runs/{run_id}")
def diagnostic_run_detail(run_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """诊断中心的只读任务详情。

    AgentRun 没有统一的可重放 payload，不能伪造“重试”按钮。这里返回事实、
    证据数量和恢复建议，调用方据此回到对应业务入口重新发起任务。
    """
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="任务不存在或已被清理")
    evidence_count = db.scalar(select(func.count(Evidence.id)).where(Evidence.run_id == run.id)) or 0
    stale = _stale(run)
    task_payload = run_payload(run)
    # 任务 payload 只返回可重放所需的非敏感摘要。query 可能包含作者未发表的
    # 内容，因此仅返回长度与字段名，不把正文/附件内容回显到诊断页。
    payload_summary = {
        "fields": sorted(task_payload.keys()),
        "query_chars": len(str(task_payload.get("query") or "")),
        "scope": str(task_payload.get("scope") or "")[:80] or None,
        "status": str(task_payload.get("status") or "")[:32] or None,
        "limit": task_payload.get("limit"),
    }
    replayable = run.task_type in {"assistant.qa", "assistant.analyze_logs"} and run.status == "failed"
    ensemble = usage_summary(run)
    resume = resume_capability(db, run) if run.task_type == ENSEMBLE_TASK else None
    return {
        "id": run.id,
        "project_id": run.project_id,
        "role": run.role,
        "status": run.status,
        "model": run.model,
        "note": (run.note or "")[:2000],
        "request_hash": run.request_hash,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "evidence_count": int(evidence_count),
        "stale": stale,
        "cancel_requested": bool(run.cancel_requested),
        "attempt": run.attempt,
        "max_attempts": run.max_attempts,
        "duration_ms": run.duration_ms,
        "error_code": run.error_code,
        "error_message": (run.error_message or "")[:2000] or None,
        "task_type": run.task_type,
        "idempotency_key": None if ensemble else run.idempotency_key,
        "payload_summary": payload_summary,
        "ensemble": ensemble,
        "recovery": {
            "available": bool(resume and resume["available"]) or (not ensemble and (replayable or stale)),
            "action": ("resume_ensemble" if resume and resume["available"] else
                       ("重试" if replayable else ("接管" if stale and not ensemble else "重新发起"))),
            "reason": (
                resume["reason"] if resume else
                "该任务会复用已保存的只读请求参数重新执行。"
                if replayable else
                "任务没有安全的统一重放执行器，请从原业务入口重新发起。"
            ),
            "resume": resume,
        },
    }


@router.post("/runs/{run_id}/resume")
def resume_run(run_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """核对合演快照并签发写作台交接结果。

    诊断中心不能绕过作者授权直接落正文。这里不重新调用模型，只返回经过
    校验的续跑摘要与写作台地址。写作台接手后会重新装配当前上下文，并由原
    有的正文保存链决定是否继续，因此重复点击不会重复计费或重复写入。
    """
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="任务不存在或已被清理")
    if run.task_type != ENSEMBLE_TASK:
        raise HTTPException(status_code=409, detail="只有分角色合演任务可以续跑")
    capability = resume_capability(db, run)
    if not capability["available"]:
        raise HTTPException(status_code=409, detail=capability["reason"])
    return {
        "ok": True,
        "id": run.id,
        "status": "handoff",
        "action": "resume_ensemble",
        "project_id": run.project_id,
        "resume": capability,
        "writing_url": f"/projects/{run.project_id}?resume_run={run.id}",
        "message": "快照已核对。请在写作台确认当前章节后继续，已完成阶段会复用，不会再次调用模型。",
    }


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="任务不存在或已被清理")
    if run.task_type == ENSEMBLE_TASK:
        if not request_stop(db, run):
            raise HTTPException(409, "本次合演已结束，无法撤回已发出的请求")
    else:
        request_cancel(db, run)
    return {"ok": True, "id": run.id, "status": run.status, "cancel_requested": bool(run.cancel_requested)}


@router.post("/runs/{run_id}/takeover")
def takeover_run(run_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="任务不存在或已被清理")
    if run.task_type == ENSEMBLE_TASK:
        raise HTTPException(409, "合演许可不可接管")
    try:
        take_over(db, run, f"diagnostics:{os.getpid()}")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "id": run.id, "lease_owner": run.lease_owner, "lease_at": run.lease_at.isoformat() if run.lease_at else None}


@router.post("/runs/{run_id}/retry")
def retry_run(run_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """安全重放少数已登记的只读 Assistant 任务。

    目前只允许 QA 与日志分析。正文写入、提案审批和流式会话没有统一的
    重放语义，继续要求回到原业务入口，避免诊断中心绕过确认与幂等保护。
    """
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="任务不存在或已被清理")
    if run.status != "failed":
        raise HTTPException(status_code=409, detail="只有失败任务可以重试")
    if run.task_type not in {"assistant.qa", "assistant.analyze_logs"}:
        raise HTTPException(status_code=409, detail="该任务没有安全的统一重放执行器，请回到原业务入口")
    data = run_payload(run)
    if not data or int(data.get("project_id") or 0) != int(run.project_id):
        raise HTTPException(status_code=409, detail="任务缺少可验证的重放参数，请回到原业务入口")
    try:
        if run.task_type == "assistant.qa":
            from app.routers.assistant import AssistantQARequest, assistant_qa

            result = assistant_qa(AssistantQARequest.model_validate(data), db)
        else:
            from app.routers.assistant import AssistantAnalyzeLogsRequest, assistant_analyze_logs

            result = assistant_analyze_logs(AssistantAnalyzeLogsRequest.model_validate(data), db)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 重放失败只返回安全错误，不泄露堆栈
        raise HTTPException(status_code=500, detail="任务重试失败，请回到原业务入口重试") from exc
    child_id = result.get("agent_run_id") if isinstance(result, dict) else None
    if child_id:
        child = db.get(AgentRun, int(child_id))
        if child is not None:
            child.note = ((child.note or "") + f" · 重试自任务#{run.id}")[:4000]
            child.attempt = int(run.attempt or 1) + 1
            child.max_attempts = max(int(run.max_attempts or 1), child.attempt)
            db.commit()
    return {"ok": True, "retried_from": run.id, "agent_run_id": child_id, "result": result}
