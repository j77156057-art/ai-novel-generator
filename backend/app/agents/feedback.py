"""作者链路给蒸馏 Agent 的长期反馈。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.assistant_store import record_message
from app.models import AssistantMessage

KIND = "agent_feedback"
MAX_ISSUES = 12


def _issue_summary(items: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        result.append({
            key: item[key]
            for key in ("code", "severity", "target", "rule", "title")
            if item.get(key) is not None
        })
        if len(result) >= MAX_ISSUES:
            break
    return result


def record_author_feedback(
    db: Any,
    project_id: int,
    *,
    segment_no: int | None,
    review: dict | None,
    quality: dict | None,
    post_audit: dict | None,
    experience_used: bool = False,
) -> AssistantMessage | None:
    """保存一次作者验收的结构化摘要，不保存正文。"""
    review = review if isinstance(review, dict) else {}
    quality = quality if isinstance(quality, dict) else {}
    post_audit = post_audit if isinstance(post_audit, dict) else {}
    payload = {
        "source": "author_pipeline",
        "segment_no": segment_no,
        "verdict": review.get("status"),
        "score": review.get("score"),
        "review_issues": _issue_summary(review.get("issues")),
        "quality": {
            key: quality.get(key)
            for key in (
                "passed", "continuity_high", "narrative_runtime_status",
                "narrative_runtime_repairs", "narrative_runtime_reasons",
            )
            if quality.get(key) is not None
        },
        "post_audit": {
            key: post_audit.get(key)
            for key in ("count", "errors", "warnings", "issues")
            if post_audit.get(key) is not None
        },
        "experience_used": bool(experience_used),
    }
    fingerprint = f"agent-feedback:{project_id}:{segment_no or 'none'}:{review.get('score')}:{review.get('status')}"
    return record_message(
        db,
        int(project_id),
        role="assistant",
        kind=KIND,
        text="作者验收反馈已记录，供后续蒸馏使用。",
        payload=payload,
        dedupe_key=fingerprint,
    )


def distiller_feedback_context(db: Any, project_id: int, *, limit: int = 20) -> dict[str, Any]:
    """读取给蒸馏 Agent 的短反馈摘要，不返回正文。"""
    rows = list(db.scalars(
        select(AssistantMessage)
        .where(
            AssistantMessage.project_id == int(project_id),
            AssistantMessage.kind == KIND,
        )
        .order_by(AssistantMessage.id.desc())
        .limit(max(1, min(int(limit or 20), 50)))
    ).all())
    return {
        "count": len(rows),
        "items": [row.payload for row in reversed(rows) if isinstance(row.payload, dict)],
        "source": "author_pipeline",
        "note": "仅包含验收统计和问题类型，不包含正文原文。",
    }
