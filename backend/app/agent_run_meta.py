"""AgentRun 元数据和安全状态转换的单一实现。"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AgentRun

STALE_SECONDS = 30 * 60


def attach_task(run: AgentRun, *, task_type: str, payload: dict[str, Any] | None = None,
                idempotency_key: str | None = None, max_attempts: int = 1) -> AgentRun:
    run.task_type = task_type[:64]
    run.payload_json = json.dumps(payload or {}, ensure_ascii=False, sort_keys=True)
    run.idempotency_key = (idempotency_key or "")[:128] or None
    run.attempt = max(1, int(run.attempt or 1))
    run.max_attempts = max(run.attempt, int(max_attempts or 1))
    return run


def finish(run: AgentRun, status: str, *, error_code: str | None = None,
           error_message: str | None = None, input_tokens: int | None = None,
           output_tokens: int | None = None, cost_usd: float | None = None) -> None:
    now = datetime.now(timezone.utc)
    run.status = status
    run.finished_at = now
    run.error_code = error_code
    run.error_message = (error_message or "")[:2000] or None
    run.input_tokens = input_tokens
    run.output_tokens = output_tokens
    run.cost_usd = cost_usd
    if run.started_at:
        started = run.started_at.replace(tzinfo=timezone.utc) if run.started_at.tzinfo is None else run.started_at
        run.duration_ms = max(0, int((now - started).total_seconds() * 1000))


def request_cancel(db: Session, run: AgentRun) -> AgentRun:
    if run.status not in {"running", "pending", "queued"}:
        return run
    run.cancel_requested = True
    db.commit()
    return run


def take_over(db: Session, run: AgentRun, owner: str) -> AgentRun:
    if run.status != "running":
        raise ValueError("只有运行中的任务可以接管")
    started = run.started_at.timestamp() if run.started_at else 0
    if started > time.time() - STALE_SECONDS:
        raise ValueError("任务仍在租约期内")
    run.lease_owner = owner[:128]
    run.lease_at = datetime.now(timezone.utc)
    run.note = ((run.note or "") + f" · 已接管:{owner[:32]}")[:4000]
    db.commit()
    return run


def payload(run: AgentRun) -> dict[str, Any]:
    try:
        value = json.loads(run.payload_json or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def record_provider_usage(run: AgentRun, provider: Any) -> None:
    """把 provider 已确认收到的 usage/耗时写进任务审计行。

    不猜 token。供应商没有返回 usage 时保持 NULL，避免把字符数冒充 token。
    """
    usage = getattr(provider, "last_usage", None)
    if isinstance(usage, dict):
        run.input_tokens = _int_or_none(usage.get("prompt_tokens") or usage.get("input_tokens"))
        run.output_tokens = _int_or_none(usage.get("completion_tokens") or usage.get("output_tokens"))
    stats = getattr(provider, "last_call_stats", None)
    if isinstance(stats, dict):
        total_ms = _int_or_none(stats.get("total_ms"))
        if total_ms is not None:
            run.duration_ms = total_ms


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
