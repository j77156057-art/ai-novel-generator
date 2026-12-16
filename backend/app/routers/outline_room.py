"""大纲共创。每次讨论/改稿新增一轮，只有作者确认后才替换正式章纲。"""
from __future__ import annotations

import json
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.dialog.snapshot import aware, text_hash
from app.agents.creative_intent import discussion_only
from app.creative_feedback import confirmed_preferences
from app.db import get_db
from app.generation.chapter_outline import normalize_outline, outline_after_entries, validate_chapter_range
from app.generation.outline_notice import validation_kwargs, written_chapters
from app.generation.outline_room import Beat, HOOK, SYSTEM, parse_reply
from app.generation.planning import model_json
from app.generation.story_plan import chapter_brief, outline_base
from app.generation.pov import pov_characters
from app.llm.provider import get_assistant_provider, LocalFallbackLLMProvider
from app.models import AssistantMessage, Project
from app.routers.assistant_shared import _now_utc
from app.routers.chapter_outline import (
    _bible_text, _check_confirm, _dungeon_outline_block, _project_or_404, _reject_short_work,
)
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/projects/{pid}/outline-room", tags=["outline-room"])
KIND = "outline_turn"


class Turn(StrictRequest):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    base: str = Field(pattern=r"^[a-f0-9]{64}$")
    parent_id: int | None = Field(default=None, gt=0)
    start: int = Field(ge=1, le=10000)
    count: int = Field(ge=1, le=8)
    mode: Literal["discuss", "refine", "hooks", "manual"]
    message: str = Field(min_length=1, max_length=3000)
    focus: int | None = None
    entries: list[Beat] | None = Field(default=None, max_length=8)
    arc: str | None = Field(default=None, max_length=2500)
    restart: bool = False


class Confirm(StrictRequest):
    confirm: bool = Field(default=False, strict=True)


def _book(db, pid):
    project = _project_or_404(db, pid)
    _reject_short_work(project)
    return project


def _rows(pid):
    return select(AssistantMessage).where(AssistantMessage.project_id == pid, AssistantMessage.kind == KIND)


def _get(db, pid, tid):
    row = db.scalar(_rows(pid).where(AssistantMessage.id == tid))
    if not row:
        raise HTTPException(404, "本书没有这轮讨论")
    return row


def _public(row):
    return {"id": row.id, "answer": row.text, "created_at": aware(row.created_at).isoformat(),
            **{k: v for k, v in row.payload.items() if k != "signature"}}


def _lineage(db, pid, row):
    history = []
    while row and len(history) < 12:
        data = row.payload
        history.append({"id": row.id, "message": data["message"], "answer": row.text,
                        "mode": data["mode"]})
        row = _get(db, pid, data["parent_id"]) if data["parent_id"] else None
    return history[::-1]


def _window(outline, start, count):
    if start + count - 1 > 10000 or start > len(outline) + 1:
        raise HTTPException(422, "请从已有章节或下一章开始，避免在章纲中间留下空白")
    try:
        return [Beat.read(n, outline[n-1] if n <= len(outline) else "")
                for n in range(start, start + count)]
    except ValidationError as exc:
        raise HTTPException(422, "原章纲的章号、长度或回收标记异常，请先在章纲明细修正") from exc


def _check_links(outline, start, end):
    """既检查区间内的兑现，也阻止删除区间外回收所依赖的钩子。"""
    errors, warnings, hooks, paid = [], [], {}, {}
    for n, line in enumerate(outline, 1):
        if HOOK in line:
            hooks[n] = line.partition(HOOK)[2].strip()
        for match in re.finditer(r"【回收第(\d+)章】", line):
            source = int(match[1])
            if not (start <= source <= end or start <= n <= end):
                continue
            if source >= n or not hooks.get(source):
                errors.append(f"第 {n} 章要回收的第 {source} 章缺少有效钩子")
            if source in paid:
                warnings.append(f"第 {source} 章的钩子已在第 {paid[source]} 章安排回收，请核对是否重复")
            paid[source] = n
    seen = {}
    for n, hook in hooks.items():
        if start <= n <= end:
            if n not in paid:
                warnings.append(f"第 {n} 章的悬念尚未安排回收")
            if hook in seen:
                warnings.append(f"第 {n} 章与第 {seen[hook]} 章的钩子相同，建议改变悬念或代价")
        seen[hook] = n
    return errors, warnings


def _open_hooks(outline, start):
    paid = {int(n) for s in outline for n in re.findall(r"【回收第(\d+)章】", s)}
    return [f"第{i}章 "+s.partition(HOOK)[2][:300]
            for i, s in enumerate(outline[:start-1], 1) if HOOK in s and i not in paid][-12:]


def _preview(db, project, beats):
    start, end = beats[0].chapter, beats[-1].chapter
    entries = [{"chapter": b.chapter, "entry": b.render()} for b in beats]
    current = normalize_outline(project.outline)
    result = outline_after_entries(current, entries)
    report = validate_chapter_range(entries, from_chapter=start, to_chapter=end,
                                    **validation_kwargs(db, project))
    errors, warnings = _check_links(result["outline"], start, end)
    for n, line in enumerate(result["outline"], 1):
        for match in re.finditer(r"【回收第(\d+)章】", line):
            source = int(match[1])
            if (start <= source <= end and source <= len(current) and n <= len(current)
                    and current[source-1].partition(HOOK)[2] != result["outline"][source-1].partition(HOOK)[2]
                    and line == current[n-1]):
                warnings.append(f"第 {source} 章的钩子已变，建议核对第 {n} 章原定的回收方式")
    for b in beats:
        if not b.entry:
            errors.append(f"第 {b.chapter} 章还没有剧情事件")
    errors.extend(e["message"] for e in report["errors"] if e["code"] != "empty_entry")
    warnings.extend(w["message"] for w in report["warnings"])
    if project.plot_timeline and result["changed"]:
        warnings.append("已有剧情时间线会保留，节点内容仍需单独核对。")
    return result["outline"], dict(changed=result["changed"], errors=errors, warnings=warnings,
                                   skipped=report["skipped_checks"])


@router.get("")
def room(pid: int, start: int = Query(1, ge=1), count: int = Query(3, ge=1, le=8),
         before: int | None = None, db: Session = Depends(get_db)):
    project = _book(db, pid)
    q = _rows(pid)
    if before:
        q = q.where(AssistantMessage.id < before)
    rows = db.scalars(q.order_by(AssistantMessage.id.desc()).limit(21)).all()
    outline = normalize_outline(project.outline)
    return {
        "title": project.title, "base": outline_base(db, project), "length": len(outline),
        "written": written_chapters(db, pid), "entries": _window(outline, start, count),
        "before": rows[19].id if len(rows) > 20 else None,
        "history": [{"id": r.id, **{k: r.payload.get(k) for k in (
            "parent_id", "message", "mode", "start", "count", "applied_at")}} for r in rows[:20]],
    }


@router.get("/{tid}")
def detail(pid: int, tid: int, db: Session = Depends(get_db)):
    row = _get(db, pid, tid)
    return {"turn": _public(row), "conversation": _lineage(db, pid, row)}


def _ask(context, mode, scope, original):
    provider = get_assistant_provider()
    if not provider or isinstance(provider, LocalFallbackLLMProvider):
        raise HTTPException(503, "请先在模型设置中配置助手模型。也可手动编辑并保存一轮。")
    reply, failures = model_json(provider, SYSTEM, json.dumps(context, ensure_ascii=False),
                                 lambda raw: parse_reply(raw, mode, scope, original), attempts=2)
    if reply is None:
        if failures[-1]["code"] == "model_request_failed":
            raise HTTPException(502, "助手模型暂时不可用，原方案已保留。")
        raise HTTPException(502, "助手返回的章节范围或结构不完整，请缩小范围后重试。")
    return reply


@router.post("")
def create(pid: int, body: Turn, db: Session = Depends(get_db)):
    project = _book(db, pid)
    key = "outline-room:" + body.request_id
    signature = text_hash(body.model_dump_json())
    match = _rows(pid).where(AssistantMessage.dedupe_key == key)
    existing = db.scalar(match)
    if existing:
        if existing.payload["signature"] != signature:
            raise HTTPException(409, "该请求编号已用于另一轮讨论")
        return detail(pid, existing.id, db)
    if not body.message.strip():
        raise HTTPException(422, "请写下本轮想法")
    if body.mode in ("refine", "hooks") and discussion_only(body.message):
        raise HTTPException(422, "这条消息要求先讨论，请切到「只讨论」后发送。")
    if body.base != outline_base(db, project):
        raise HTTPException(409, "正式大纲、设定或时间线已变化，请刷新后重新选择。")
    outline = normalize_outline(project.outline)
    original = _window(outline, body.start, body.count)
    parent = _get(db, pid, body.parent_id) if body.parent_id else None
    history = _lineage(db, pid, parent)
    arc = parent.payload["arc"] if parent else ""
    if parent and not body.restart:
        p = parent.payload
        if (p["start"], p["count"], p["base"]) != (body.start, body.count, body.base):
            raise HTTPException(409, "该讨论对应另一版章纲或区间。请先切到当前正式稿再继续。")
        original = [Beat.model_validate(b) for b in p["entries"]]
    beats = {b.chapter: b for b in original}
    if body.focus is not None and body.focus not in beats:
        raise HTTPException(422, "指定章节超出本次范围")
    scope = [body.focus] if body.focus else list(beats)
    if body.mode == "manual":
        if not body.entries or [b.chapter for b in body.entries] != list(beats) or body.focus:
            raise HTTPException(422, "手改版本须完整保留当前区间的章号")
        beats = {b.chapter: b for b in body.entries}
        arc = body.arc.strip() if body.arc is not None else arc
        answer = "已保存你的手改版本，可以基于它继续推敲。"
    else:
        if body.entries is not None or body.arc is not None:
            raise HTTPException(422, "手改内容请先另存一轮")
        if body.mode == "hooks" and any(not beats[n].entry for n in scope):
            raise HTTPException(422, "先补齐所选章节的事件，再打磨钩子")
        if body.mode == "discuss":
            scope = []
        end = body.start + body.count - 1
        context = {
            "作品": [project.title, project.genre, project.style, project.premise, project.target_length],
            "设定": _bible_text(project), "视角名单": pov_characters(project.plot_bible),
            "区间规则": _dungeon_outline_block(project, body.start, end),
            "已确认偏好": confirmed_preferences(db, pid)[0],
            "前文章纲": [s[:1200] for s in outline[max(0, body.start-6):body.start-1]],
            "后续衔接边界（不可提前揭示）": [s[:1000] for s in outline[end:end+2]],
            "前文尚未回收的钩子": _open_hooks(outline, body.start),
            "全书构思": arc, "最近讨论": history[-6:],
            "当前总纲（优先于旧备忘）": chapter_brief(db, pid, body.focus or body.start, body.focus or end),
            "当前草稿": [b.model_dump() for b in original],
            "任务": {"discuss":"只讨论", "refine":"细化章纲", "hooks":"打磨钩子"}[body.mode],
            "指定章节": scope, "讨论焦点": body.focus, "本轮作者要求": body.message.strip(),
        }
        db.rollback()
        answer, arc, changes = _ask(context, body.mode, scope, beats)
        if not arc and parent:
            arc = str(parent.payload.get("arc") or "")
        beats.update(changes)
        project = _book(db, pid)
        if outline_base(db, project) != body.base:
            raise HTTPException(409, "讨论期间正式大纲已变化，请刷新后重试。")
    entries = list(beats.values())
    _, preview = _preview(db, project, entries)
    data = dict(signature=signature, parent_id=body.parent_id, base=body.base,
                start=body.start, count=body.count, mode=body.mode, message=body.message.strip(),
                arc=arc, entries=[b.model_dump() for b in entries], applied_at=None,
                preview=preview, focus=body.focus, restart=body.restart)
    row = AssistantMessage(project_id=pid, role="assistant", kind=KIND, dedupe_key=key,
                           text=answer, payload=data)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.scalar(match)
        if not row or row.payload["signature"] != signature:
            raise HTTPException(409, "该请求编号已被使用，请重新提交")
    return detail(pid, row.id, db)


@router.post("/{tid}/apply")
def apply(pid: int, tid: int, body: Confirm, db: Session = Depends(get_db)):
    _check_confirm(body.confirm)
    # SQLite 先拿写锁再读取底稿；其他数据库使用项目行锁。
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(Project).where(Project.id == pid).values(title=Project.title))
    db.scalar(select(Project).where(Project.id == pid).with_for_update()
              .execution_options(populate_existing=True))
    project = _book(db, pid)
    row = _get(db, pid, tid)
    data = row.payload
    if data["applied_at"]:
        return _public(row)
    if data["mode"] == "discuss":
        raise HTTPException(409, "只讨论的记录不能写入章纲")
    if outline_base(db, project) != data["base"]:
        raise HTTPException(409, "正式大纲、设定或时间线已变化，未覆盖。")
    beats = [Beat.model_validate(b) for b in data["entries"]]
    updated, preview = _preview(db, project, beats)
    if preview["errors"] or not preview["changed"]:
        raise HTTPException(422, "；".join(preview["errors"]) or "没有需要写入的变化")
    project.outline = updated
    row.payload = {**data, "applied_at": _now_utc().isoformat(), "preview": preview}
    db.commit()
    db.refresh(row)
    return _public(row)
