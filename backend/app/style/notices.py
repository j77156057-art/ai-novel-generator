"""提炼任务通知投递（从旧 `style.jobs` 拆出，供深度画像/摘要等新任务复用）。"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DistillRun, WizardNotice

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def emit_notice(
    db: Session, run: DistillRun, kind: str, payload: dict[str, Any]
) -> WizardNotice | None:
    """写一条通知（同一任务同一 type 只写一次）。失败不往外抛。"""
    try:
        existing = db.scalar(
            select(WizardNotice).where(
                WizardNotice.job_id == run.id, WizardNotice.kind == kind
            )
        )
        if existing is not None:
            return existing
        row = WizardNotice(
            project_id=run.project_id,
            job_id=run.id,
            kind=kind,
            payload=payload,
            created_at=_utcnow(),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        try:
            from app.assistant_store import record_message

            record_message(
                db,
                row.project_id,
                role="assistant",
                kind="notice",
                text=str(payload.get("message") or ""),
                payload=dict(payload or {}, notice_id=row.id, notice_kind=kind),
                dedupe_key=f"notice:{row.id}",
            )
        except Exception:  # noqa: BLE001 —— 历史是增强，不影响通知投递
            logger.warning("通知同步进对话历史失败 notice_id=%s", row.id)
        return row
    except Exception:  # noqa: BLE001 —— 通知写失败不该让任务本身失败
        logger.exception("提炼通知写入失败 job_id=%s kind=%s", run.id, kind)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return None
