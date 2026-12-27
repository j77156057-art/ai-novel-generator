# -*- coding: utf-8 -*-
"""创作工坊（写作包）API：/api/writing-packs/* 与项目运行视图。

- 与 ModePack（文游）、引擎工坊、旧写作 API 完全独立；写作包只读声明，不写数据库。
- 写端点带同源保护；启用/停用按项目记录；运行视图只读当前项目数据。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, field_validator
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Project
from app.schemas import StrictRequest
from app.writing_packs import workshop
from app.writing_packs.demo import BUILTIN_PACK_IDS
from app.writing_packs.schema import SCHEMA_VERSION, SURFACES
from app.writing_packs.store import WritingPackStore, WritingPackStoreError

router = APIRouter(prefix="/api/writing-packs", tags=["writing-packs"])
project_router = APIRouter(prefix="/api/projects/{project_id}/writing-packs", tags=["writing-packs"])


def get_store() -> WritingPackStore:
    return WritingPackStore()


def _same_origin(request: Request | None) -> None:
    if request is None:
        return
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if ((site is not None and site != "same-origin")
            or (not site and origin
                and origin != f"{request.url.scheme}://{request.url.netloc}")):
        raise HTTPException(403, "请在当前写作台内确认本次操作。")


def _raise(exc: workshop.WritingPackError) -> None:
    detail = exc.detail
    if isinstance(detail, dict) and "message" not in detail:
        detail = {**detail, "message": exc.message}
    raise HTTPException(exc.status_code, detail=detail)


def _raise_store(exc: WritingPackStoreError) -> None:
    raise HTTPException(500, detail=f"写作包存储读取失败：{exc}")


def _project_or_404(db: Session, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "找不到这部作品")
    return project


class GenerateWritingPackBody(StrictRequest):
    prompt: str = Field(min_length=2, max_length=1200)
    pack_id: str | None = Field(default=None, max_length=64)
    base_revision: int | None = Field(default=None, ge=1)
    max_attempts: int = Field(default=3, ge=1, le=4)

    @field_validator("prompt")
    @classmethod
    def _trim(cls, value: str) -> str:
        text = str(value or "").strip()
        if len(text) < 2:
            raise ValueError("需求至少 2 个字符")
        return text

    @field_validator("pack_id")
    @classmethod
    def _trim_pack_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text or None


class ValidateWritingPackBody(StrictRequest):
    pass


class EnableWritingPackBody(StrictRequest):
    project_id: int = Field(ge=1)
    revision: int | None = Field(default=None, ge=1)


class DisableWritingPackBody(StrictRequest):
    project_id: int = Field(ge=1)


@router.get("")
def list_packs(store: WritingPackStore = Depends(get_store)) -> dict[str, Any]:
    try:
        records = store.list_records()
    except WritingPackStoreError as exc:
        _raise_store(exc)
    return {
        "packs": records,
        "builtin_pack_ids": list(BUILTIN_PACK_IDS),
        "schema_version": SCHEMA_VERSION,
        "surfaces": [{"id": key, "label": label} for key, label in SURFACES.items()],
    }


@router.post("/generate")
def generate(body: GenerateWritingPackBody, request: Request = None,
             store: WritingPackStore = Depends(get_store)) -> dict[str, Any]:
    _same_origin(request)
    try:
        return workshop.generate_pack(
            store, body.prompt, pack_id=body.pack_id,
            base_revision=body.base_revision, max_attempts=body.max_attempts,
        )
    except workshop.WritingPackError as exc:
        _raise(exc)
    except WritingPackStoreError as exc:
        _raise_store(exc)


@router.get("/{pack_id}")
def get_pack(pack_id: str, store: WritingPackStore = Depends(get_store)) -> dict[str, Any]:
    try:
        record = store.get_record(pack_id)
    except WritingPackStoreError as exc:
        _raise_store(exc)
    if record is None:
        raise HTTPException(404, f"找不到写作包 {pack_id}")
    return {"record": record}


@router.post("/{pack_id}/validate")
def validate(pack_id: str, body: ValidateWritingPackBody | None = None, request: Request = None,
             store: WritingPackStore = Depends(get_store)) -> dict[str, Any]:
    _same_origin(request)
    try:
        return workshop.validate_record(store, pack_id)
    except workshop.WritingPackError as exc:
        _raise(exc)
    except WritingPackStoreError as exc:
        _raise_store(exc)


@router.post("/{pack_id}/enable")
def enable(pack_id: str, body: EnableWritingPackBody, request: Request = None,
           store: WritingPackStore = Depends(get_store),
           db: Session = Depends(get_db)) -> dict[str, Any]:
    _same_origin(request)
    _project_or_404(db, body.project_id)
    try:
        return workshop.enable_record(store, pack_id, body.project_id, revision=body.revision)
    except workshop.WritingPackError as exc:
        _raise(exc)
    except WritingPackStoreError as exc:
        _raise_store(exc)


@router.post("/{pack_id}/disable")
def disable(pack_id: str, body: DisableWritingPackBody, request: Request = None,
            store: WritingPackStore = Depends(get_store),
            db: Session = Depends(get_db)) -> dict[str, Any]:
    _same_origin(request)
    _project_or_404(db, body.project_id)
    try:
        return workshop.disable_record(store, pack_id, body.project_id)
    except workshop.WritingPackError as exc:
        _raise(exc)
    except WritingPackStoreError as exc:
        _raise_store(exc)


@project_router.get("/runtime")
def runtime(project_id: int, store: WritingPackStore = Depends(get_store),
            db: Session = Depends(get_db)) -> dict[str, Any]:
    """当前项目已启用写作包的只读运行视图（工作流清单 / 章节视图 / 设定面板）。"""
    project = _project_or_404(db, project_id)
    try:
        return workshop.runtime_for_project(store, db, project)
    except WritingPackStoreError as exc:
        _raise_store(exc)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


__all__ = ["router", "project_router", "get_store"]
