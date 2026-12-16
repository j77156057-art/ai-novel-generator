"""作者反馈和确认偏好。复用消息表，普通对话历史不回放这些记录。"""
from __future__ import annotations

import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.creative_feedback import (
    KIND, LABELS, MAX_RULES, active_rules, attach_decisions, feedback_query, text_version,
)
from app.db import get_db
from app.models import AgentRun, AssistantMessage, Generation, Project
from app.routers.assistant_shared import _now_utc, _require_project
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


class CreativeFeedbackRequest(StrictRequest):
    project_id: int
    target_key: str = Field(max_length=160)
    target_kind: Literal["generation", "plan", "action_card"] = "generation"
    feedback: Literal["accepted", "revise", "rejected"]
    instruction: str = Field(default="", max_length=4000)
    target_excerpt: str = Field(default="", max_length=1200)
    segment_no: int | None = Field(default=None, ge=1)
    agent_run_id: int | None = Field(default=None, ge=1)
    chat_session_id: str | None = Field(default=None, max_length=128)
    expected_revision: int | None = Field(default=None, ge=0)


class PreferenceRequest(StrictRequest):
    project_id: int
    expected_revision: int = Field(ge=1)
    preference: str = Field(max_length=120)


def _target(db: Session, body: CreativeFeedbackRequest) -> dict:
    """用服务端的原文做摘录。禁止跨作品、错段、过期版本和虚构卡片。"""
    pid, key, run_id = body.project_id, body.target_key, body.agent_run_id
    if run_id is not None:
        run = db.get(AgentRun, run_id)
        if run is None or run.project_id != pid or run.role != "assistant":
            raise HTTPException(404, "找不到属于该作品的助手轮次")
        if run.status != "success":
            raise HTTPException(409, "这轮助手回复尚未成功完成，暂不能评价")
    if body.target_kind == "generation":
        match = re.fullmatch(r"(generation|segment):([1-9]\d{0,17})(?::([a-f0-9]{64}))?", key)
        if not match:
            raise HTTPException(422, "生成结果标识无效")
        col = Generation.id if match[1] == "generation" else Generation.segment_no
        rows = db.scalars(select(Generation).where(
            Generation.project_id == pid, col == int(match[2])
        ).limit(2)).all()
        if not rows:
            raise HTTPException(404, "找不到属于该作品的生成结果")
        if len(rows) != 1:
            raise HTTPException(409, "段号不唯一，请刷新后按正文版本评价")
        gen = rows[0]
        version = text_version(gen.text or "")
        if (match[3] and match[3] != version) or body.segment_no not in (None, gen.segment_no):
            raise HTTPException(409, "正文已经变化，请在最新版本上评价")
        return {"target_excerpt": (gen.text or "")[:500], "segment_no": gen.segment_no,
                "generation_id": gen.id, "text_version": version}

    if not run_id or body.segment_no is not None:
        raise HTTPException(422, "方案或动作卡反馈必须关联助手轮次")
    reply = db.scalar(select(AssistantMessage).where(
        AssistantMessage.project_id == pid, AssistantMessage.kind == "plain",
        AssistantMessage.role == "assistant",
        AssistantMessage.payload["agent_run_id"].as_integer() == run_id,
    ).order_by(AssistantMessage.id))
    if not reply:
        raise HTTPException(404, "找不到该轮助手回复")
    session_id = reply.payload.get("chat_session_id")
    if body.chat_session_id and session_id and body.chat_session_id != session_id:
        raise HTTPException(409, "回复不属于当前会话")
    if body.target_kind == "plan":
        if key != f"run:{run_id}":
            raise HTTPException(422, "回复编号不一致")
        excerpt = reply.text
    else:
        match = re.fullmatch(rf"card:{run_id}:(0|[1-9]\d{{0,5}})", key)
        titles = reply.payload.get("card_titles") or []
        if not match or int(match[1]) >= len(titles):
            raise HTTPException(422, "找不到该轮的方案卡")
        excerpt = titles[int(match[1])]
    return {"target_excerpt": excerpt[:500], "segment_no": None, "chat_session_id": session_id}


def _out(row: AssistantMessage) -> dict:
    data = row.payload or {}
    return {"instruction": "", "target_excerpt": "", "preference": "", "updated_at": None,
            "agent_run_id": None, "chat_session_id": None, "segment_no": None,
            **data, "id": row.id, "project_id": row.project_id,
            "created_at": row.created_at.isoformat(), "revision": data.get("revision") or 1}


def _save(db, row, payload, expected_revision):
    # 兼容反馈账本上线前已经写入的旧行。旧行没有 revision / preference
    # 时按初始版本读取，第一次编辑会补齐这些字段。
    revision = int((row.payload or {}).get("revision") or 1)
    if expected_revision is not None and expected_revision != revision:
        raise HTTPException(409, "反馈已在别处更新，请刷新后重试")
    payload = {**payload, "revision": revision + 1, "updated_at": _now_utc().isoformat()}
    text = payload.get("instruction") or LABELS[payload["feedback"]]
    result = db.execute(update(AssistantMessage).where(
        AssistantMessage.id == row.id,
        func.coalesce(AssistantMessage.payload["revision"].as_integer(), 1) == revision,
    ).values(text=text, payload=payload).execution_options(synchronize_session=False))
    if not result.rowcount:
        db.rollback()
        raise HTTPException(409, "反馈已在别处更新，请刷新后重试")
    if payload.get("preference") and len(db.scalars(active_rules(row.project_id).limit(MAX_RULES + 1)).all()) > MAX_RULES:
        db.rollback()
        raise HTTPException(409, f"每本书最多启用 {MAX_RULES} 条写作偏好，请先撤销一条")
    db.commit()
    db.refresh(row)
    return {"ok": True, "feedback": _out(row)}


@router.post("/creative-feedback")
def record_creative_feedback(body: CreativeFeedbackRequest, db: Session = Depends(get_db)) -> dict:
    _require_project(db, body.project_id)
    target = _target(db, body)
    identity = body.target_key
    if body.target_kind == "generation":
        identity = f"generation:{target['generation_id']}:{target['text_version']}"
    key = "creative-feedback:" + text_version(identity)
    row = db.scalar(feedback_query(body.project_id).where(AssistantMessage.dedupe_key == key))
    if not row and body.target_kind == "generation":
        # 旧键可能为 segment:N，只在稿本和作品均可核实时复用。
        row = db.scalar(feedback_query(body.project_id).where(
            AssistantMessage.payload["generation_id"].as_integer() == target["generation_id"],
            AssistantMessage.payload["text_version"].as_string() == target["text_version"],
            AssistantMessage.payload["target_kind"].as_string() == "generation",
        ).order_by(AssistantMessage.id.desc()).limit(1))
    payload = {**body.model_dump(exclude={"project_id", "expected_revision"}), **target,
               "instruction": body.instruction.strip(),
               "preference": row.payload.get("preference", "") if row else ""}
    if row:
        if all(row.payload.get(k) == v for k, v in payload.items()):
            return {"ok": True, "feedback": _out(row)}
        return _save(db, row, payload, body.expected_revision)
    if body.expected_revision:
        raise HTTPException(409, "原反馈不存在，请刷新后重试")
    row = AssistantMessage(project_id=body.project_id, role="user", kind=KIND,
                           dedupe_key=key, text=payload["instruction"] or LABELS[body.feedback],
                           payload={**payload, "revision": 1, "updated_at": _now_utc().isoformat()})
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "已有反馈，请刷新后重试") from exc
    db.refresh(row)
    return {"ok": True, "feedback": _out(row)}


@router.patch("/creative-feedback/{feedback_id}/preference")
def set_preference(feedback_id: int, body: PreferenceRequest, db: Session = Depends(get_db)) -> dict:
    """独立确认、修改或清空规则。更改案例本身不会偷偷改写已确认偏好。"""
    row = db.scalar(feedback_query(body.project_id).where(AssistantMessage.id == feedback_id))
    if not row:
        raise HTTPException(404, "本书没有这条反馈")
    value = body.preference.strip()
    if value and not row.payload.get("preference"):
        # 项目行锁串行化不同反馈的并发启用。SQLite 在更新后、提交前复核。
        db.scalar(select(Project.id).where(Project.id == body.project_id).with_for_update())
    return _save(db, row, {**row.payload, "preference": value}, body.expected_revision)


@router.get("/creative-feedback")
def list_creative_feedback(project_id: int, target_key: str | None = None, limit: int = 100,
                           db: Session = Depends(get_db), before_id: int | None = None) -> dict:
    _require_project(db, project_id)
    stmt = feedback_query(project_id)
    if target_key:
        stmt = stmt.where(AssistantMessage.payload["target_key"].as_string() == target_key)
    if before_id:
        stmt = stmt.where(AssistantMessage.id < before_id)
    size = max(1, min(limit, 200))
    rows = db.scalars(stmt.order_by(AssistantMessage.id.desc()).limit(size + 1)).all()
    items = [_out(row) for row in reversed(rows[:size])]
    attach_decisions(db, project_id, items)
    return {"project_id": project_id, "items": items, "count": len(items),
            "before_id": items[0]["id"] if len(rows) > size else None}
