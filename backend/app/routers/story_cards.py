"""设定卡 CRUD：/api/projects/{project_id}/story-cards

卡片是作者意图，写入即生效。更新支持乐观版本校验，避免并发覆盖。三条硬规则：

1. **未知字段键直接拒绝**（422），不静默丢弃：静默无效比报错更难排查；
2. **删除是真删**（不软删）；想临时停用请把 `enabled` 置 false；
3. **GET 同时下发字段 schema**，前端据此渲染表单，避免两边各写一份字段表。
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.generation.story_cards import (
    KINDS,
    field_schema_payload,
    normalize_card_input,
    sync_from_project,
)
from app.models import Project, StoryCard
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/projects", tags=["story-cards"])


class StoryCardCreate(StrictRequest):
    kind: str
    title: str
    fields: dict[str, str] | None = None
    enabled: bool = True
    sort_order: int | None = None


class StoryCardPatch(StrictRequest):
    """fields 保留原来的整卡替换语义。助手只改人物卡的一部分时走带版本的 field_patch。"""

    kind: str | None = None
    title: str | None = None
    fields: dict[str, str] | None = None
    field_patch: dict[str, str] | None = None
    enabled: bool | None = None
    sort_order: int | None = None
    expected_version: str | None = None


def _project_or_404(db: Session, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return project


def _card_or_404(db: Session, project_id: int, card_id: int) -> StoryCard:
    card = db.get(StoryCard, card_id)
    if card is None or card.project_id != project_id:
        raise HTTPException(status_code=404, detail="设定卡不存在")
    return card


def _card_version(card: StoryCard) -> str:
    """内容指纹与 DB 更新时间组成的乐观锁版本，不增加表列或迁移。"""
    state = {
        "id": card.id,
        "project_id": card.project_id,
        "kind": card.kind,
        "title": card.title,
        "fields": card.fields or {},
        "enabled": bool(card.enabled),
        "sort_order": card.sort_order,
        "updated_at": card.updated_at.isoformat() if card.updated_at else None,
    }
    canonical = json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _serialize(card: StoryCard) -> dict:
    return {
        "id": card.id,
        "project_id": card.project_id,
        "kind": card.kind,
        "title": card.title,
        "fields": card.fields or {},
        "enabled": bool(card.enabled),
        "sort_order": card.sort_order,
        "created_at": card.created_at.isoformat() if card.created_at else None,
        "updated_at": card.updated_at.isoformat() if card.updated_at else None,
        "version": _card_version(card),
    }


@router.get("/{project_id}/story-cards")
def list_story_cards(
    project_id: int, db: Session = Depends(get_db)
) -> dict:
    """返回字段 schema 与本项目全部卡片（含停用卡，前端需要展示开关）。"""
    project = _project_or_404(db, project_id)
    cards = (
        db.query(StoryCard)
        .filter(StoryCard.project_id == project_id)
        .all()
    )
    cards.sort(
        key=lambda c: (
            KINDS.index(c.kind) if c.kind in KINDS else len(KINDS),
            c.sort_order or 0,
            c.id,
        )
    )
    return {
        "project_id": project_id,
        "kinds": field_schema_payload(),
        "cards": [_serialize(card) for card in cards],
        # 前端据此决定要不要自动同步一次已有设定；已同步过就不自动导入，
        # 否则用户删空卡片后每次加载都会被填回来。
        "seeded": project.story_cards_seeded_at is not None,
    }


@router.post("/{project_id}/story-cards/sync")
def sync_story_cards(
    project_id: int, db: Session = Depends(get_db)
) -> dict:
    """把剧情圣经与知识图谱里已有的实体补成卡片；只新增、不覆盖。"""
    project = _project_or_404(db, project_id)
    result = sync_from_project(db, project)
    db.commit()
    db.refresh(project)

    cards = (
        db.query(StoryCard)
        .filter(StoryCard.project_id == project_id)
        .all()
    )
    cards.sort(
        key=lambda c: (
            KINDS.index(c.kind) if c.kind in KINDS else len(KINDS),
            c.sort_order or 0,
            c.id,
        )
    )
    return {
        "project_id": project_id,
        "created": result["created"],
        "skipped": result["skipped"],
        "filled": result.get("filled", 0),
        "seeded": True,
        "cards": [_serialize(card) for card in cards],
    }


@router.post("/{project_id}/story-cards")
def create_story_card(
    project_id: int, body: StoryCardCreate, db: Session = Depends(get_db)
) -> dict:
    project = _project_or_404(db, project_id)
    try:
        kind, title, fields = normalize_card_input(body.kind, body.title, body.fields)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    sort_order = body.sort_order
    if sort_order is None:
        last = (
            db.query(StoryCard)
            .filter(
                StoryCard.project_id == project_id,
                StoryCard.kind == kind,
            )
            .order_by(StoryCard.sort_order.desc())
            .first()
        )
        sort_order = (last.sort_order + 1) if last else 0

    card = StoryCard(
        project_id=project_id,
        kind=kind,
        title=title,
        fields=fields,
        enabled=bool(body.enabled),
        sort_order=sort_order,
    )
    # 用户已经手动建过卡：视为「不需要自动导入」。否则他删空卡片再刷新，
    # 前端会把它当成「从未同步」又灌回来。
    if project.story_cards_seeded_at is None:
        project.story_cards_seeded_at = datetime.now(timezone.utc)
    db.add(card)
    db.commit()
    db.refresh(card)
    return _serialize(card)


@router.patch("/{project_id}/story-cards/{card_id}")
def update_story_card(
    project_id: int,
    card_id: int,
    body: StoryCardPatch,
    db: Session = Depends(get_db),
) -> dict:
    _project_or_404(db, project_id)
    card = _card_or_404(db, project_id, card_id)
    if body.expected_version is not None and body.expected_version != _card_version(card):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "stale",
                "message": "这张创作约定已在别处更新，当前修改没有保存。",
                "hint": "刷新并检查最新内容后再合并修改。",
                "expected_version": body.expected_version,
                "current_version": _card_version(card),
            },
        )

    target_kind = body.kind if body.kind is not None else card.kind
    target_title = body.title if body.title is not None else card.title
    target_fields = body.fields if body.fields is not None else (card.fields or {})
    if body.field_patch is not None:
        if (not body.expected_version or card.kind != "character" or target_kind != card.kind
                or body.fields is not None or not body.field_patch):
            raise HTTPException(422, "局部修改需要当前人物卡版本和变动字段，不能同时替换整张卡。")
        target_fields = {**(card.fields or {}), **body.field_patch}
    try:
        kind, title, fields = normalize_card_input(
            target_kind, target_title, target_fields
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    values = {
        "kind": kind,
        "title": title,
        "fields": fields,
        "updated_at": datetime.now(timezone.utc),
    }
    if body.enabled is not None:
        values["enabled"] = bool(body.enabled)
    if body.sort_order is not None:
        values["sort_order"] = body.sort_order

    query = db.query(StoryCard).filter(
        StoryCard.id == card_id,
        StoryCard.project_id == project_id,
    )
    if body.expected_version is not None:
        # 时间戳用于快速版本比较，旧字段快照同时进入 CAS 条件，避免
        # 两个并发写入恰好生成相同时间戳时仍覆盖较新的创作约定。
        query = query.filter(
            StoryCard.updated_at == card.updated_at,
            StoryCard.kind == card.kind,
            StoryCard.title == card.title,
            StoryCard.fields == card.fields,
            StoryCard.enabled == bool(card.enabled),
            StoryCard.sort_order == card.sort_order,
        )
    affected = query.update(values, synchronize_session=False)
    if affected != 1:
        db.rollback()
        latest = db.get(StoryCard, card_id)
        raise HTTPException(
            status_code=409,
            detail={
                "error": "stale",
                "message": "这张创作约定刚刚被并发更新，当前修改没有保存。",
                "hint": "刷新并检查最新内容后再合并修改。",
                "expected_version": body.expected_version,
                "current_version": _card_version(latest) if latest else None,
            },
        )
    db.commit()
    db.refresh(card)
    return _serialize(card)


@router.delete("/{project_id}/story-cards/{card_id}")
def delete_story_card(
    project_id: int, card_id: int, db: Session = Depends(get_db)
) -> dict:
    _project_or_404(db, project_id)
    card = _card_or_404(db, project_id, card_id)
    deleted_id = card.id
    db.delete(card)
    db.commit()
    return {"ok": True, "deleted_id": deleted_id}
