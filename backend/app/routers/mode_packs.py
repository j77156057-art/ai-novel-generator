# -*- coding: utf-8 -*-
"""模式工坊 + 模式包局 API。

- 工坊：`/api/mode-packs/*` —— 列表 / 生成或修改（Agent 自修复）/ 校验 / 模拟 / 启用 / 停用
- 局：`/api/projects/{pid}/pack-play/*` —— 概览 / 开局 / 读档 / 行动
- 与旧 `/api/projects/{pid}/play/*`、`/api/projects/{pid}/theatre` 零共享状态、零行为改动。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.mode_packs import exchange, pack_play, workshop
from app.mode_packs.schemas_api import (
    ActionBody, CreateSessionBody, DisableBody, EnableBody, GenerateBody,
    ImportBody, SimulateBody, ValidateBody,
)
from app.mode_packs.schema import SCHEMA_VERSION
from app.mode_packs.store import ModePackStore, PackStoreError
from app.models import Project

router = APIRouter(prefix="/api/mode-packs", tags=["mode-packs"])
play_router = APIRouter(prefix="/api/projects/{pid}/pack-play", tags=["pack-play"])


def get_store() -> ModePackStore:
    return ModePackStore()


def _same_origin(request: Request | None) -> None:
    """跨站网页不能用本地开放的 CORS 发起写操作（与 play.py 同纪律）。"""
    if request is None:
        return
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if ((site is not None and site != "same-origin")
            or (not site and origin
                and origin != f"{request.url.scheme}://{request.url.netloc}")):
        raise HTTPException(403, "请在当前写作台内确认本次操作。")


def _raise_workshop(exc: workshop.WorkshopError) -> None:
    detail = exc.detail
    if isinstance(detail, dict) and "message" not in detail:
        detail = {**detail, "message": exc.message}
    raise HTTPException(exc.status_code, detail=detail)


def _raise_play(exc: pack_play.PlayError) -> None:
    raise HTTPException(exc.status_code, detail=exc.message)


def _raise_store(exc: PackStoreError) -> None:
    raise HTTPException(500, detail=f"模式包存储读取失败：{exc}")


def _project_or_404(db: Session, pid: int) -> Project:
    project = db.get(Project, pid)
    if project is None:
        raise HTTPException(404, "找不到这部作品")
    return project


# ── 工坊 ────────────────────────────────────────────────────────────────────

@router.get("")
def list_packs(store: ModePackStore = Depends(get_store)) -> dict:
    try:
        records = store.list_records()
    except PackStoreError as exc:
        _raise_store(exc)
    return {
        "packs": records,
        "demo_pack_id": workshop.DEMO_PACK_ID,
        "schema_version": SCHEMA_VERSION,
    }


@router.post("/import")
def import_pack(body: ImportBody, request: Request = None,
                store: ModePackStore = Depends(get_store)) -> dict:
    """导入导出信封或裸包：迁移旧版 → 校验 → 自动模拟 → 存为草稿（不覆盖已有包）。"""
    _same_origin(request)
    try:
        return exchange.import_pack(store, body.payload, simulate_runs=body.simulate_runs)
    except workshop.WorkshopError as exc:
        _raise_workshop(exc)
    except PackStoreError as exc:
        _raise_store(exc)


@router.get("/{pack_id}/export")
def export_pack(pack_id: str, store: ModePackStore = Depends(get_store)) -> JSONResponse:
    """导出规则包 JSON（附件下载；只含规则与最小来源信息，不含存档/路径/内部记录）。"""
    try:
        envelope = exchange.build_export(store, pack_id)
    except workshop.WorkshopError as exc:
        _raise_workshop(exc)
    except PackStoreError as exc:
        _raise_store(exc)
    filename = exchange.export_filename(pack_id, int(envelope["source"]["revision"]))
    return JSONResponse(
        content=envelope,
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Mode-Pack-Export": exchange.EXPORT_FORMAT,
        },
    )


@router.get("/{pack_id}")
def get_pack(pack_id: str, store: ModePackStore = Depends(get_store)) -> dict:
    try:
        record = store.get_record(pack_id)
    except PackStoreError as exc:
        _raise_store(exc)
    if record is None:
        raise HTTPException(404, f"找不到模式包 {pack_id}")
    return {"record": record}


@router.post("/generate")
def generate(body: GenerateBody, request: Request = None,
             store: ModePackStore = Depends(get_store)) -> dict:
    _same_origin(request)
    try:
        return workshop.generate_pack(
            store, body.prompt, pack_id=body.pack_id,
            base_revision=body.base_revision, simulate_runs=body.simulate_runs,
            max_attempts=body.max_attempts,
        )
    except workshop.WorkshopError as exc:
        _raise_workshop(exc)
    except PackStoreError as exc:
        _raise_store(exc)


@router.post("/{pack_id}/validate")
def validate(pack_id: str, body: ValidateBody | None = None, request: Request = None,
             store: ModePackStore = Depends(get_store)) -> dict:
    _same_origin(request)
    try:
        return workshop.validate_record(
            store, pack_id,
            simulate_runs=(body.simulate_runs if body is not None else 6),
        )
    except workshop.WorkshopError as exc:
        _raise_workshop(exc)
    except PackStoreError as exc:
        _raise_store(exc)


@router.post("/{pack_id}/simulate")
def simulate(pack_id: str, body: SimulateBody | None = None, request: Request = None,
            store: ModePackStore = Depends(get_store)) -> dict:
    _same_origin(request)
    b = body or SimulateBody()
    try:
        return workshop.simulate_record(store, pack_id, runs=b.runs, strategy=b.strategy)
    except workshop.WorkshopError as exc:
        _raise_workshop(exc)
    except PackStoreError as exc:
        _raise_store(exc)


@router.post("/{pack_id}/enable")
def enable(pack_id: str, body: EnableBody, request: Request = None,
           store: ModePackStore = Depends(get_store)) -> dict:
    _same_origin(request)
    try:
        return workshop.enable_record(
            store, pack_id, revision=body.revision, simulate_runs=body.simulate_runs,
        )
    except workshop.WorkshopError as exc:
        _raise_workshop(exc)
    except PackStoreError as exc:
        _raise_store(exc)


@router.post("/{pack_id}/disable")
def disable(pack_id: str, body: DisableBody | None = None, request: Request = None,
            store: ModePackStore = Depends(get_store)) -> dict:
    _same_origin(request)
    try:
        return workshop.disable_record(store, pack_id)
    except workshop.WorkshopError as exc:
        _raise_workshop(exc)
    except PackStoreError as exc:
        _raise_store(exc)


# ── 模式包局 ────────────────────────────────────────────────────────────────

@play_router.get("/overview")
def play_overview(pid: int, db: Session = Depends(get_db),
                  store: ModePackStore = Depends(get_store)) -> dict:
    _project_or_404(db, pid)
    try:
        return pack_play.overview(store, pid)
    except PackStoreError as exc:
        _raise_store(exc)


@play_router.post("/sessions")
def create_pack_session(pid: int, body: CreateSessionBody, response: Response = None,
                        request: Request = None, db: Session = Depends(get_db),
                        store: ModePackStore = Depends(get_store)) -> dict:
    _same_origin(request)
    _project_or_404(db, pid)
    try:
        view, code = pack_play.create_session(
            store, pid, pack_id=body.pack_id, request_id=body.request_id,
            title=body.title,
        )
    except pack_play.PlayError as exc:
        _raise_play(exc)
    except PackStoreError as exc:
        _raise_store(exc)
    if response is not None:
        response.status_code = code
    return view


@play_router.get("/sessions/{sid}")
def get_pack_session(pid: int, sid: int, db: Session = Depends(get_db),
                     store: ModePackStore = Depends(get_store)) -> dict:
    _project_or_404(db, pid)
    try:
        return pack_play.get_session(store, pid, sid)
    except pack_play.PlayError as exc:
        _raise_play(exc)
    except PackStoreError as exc:
        _raise_store(exc)


@play_router.post("/sessions/{sid}/actions")
def act_pack_session(pid: int, sid: int, body: ActionBody, request: Request = None,
                     db: Session = Depends(get_db),
                     store: ModePackStore = Depends(get_store)) -> dict:
    _same_origin(request)
    _project_or_404(db, pid)
    try:
        return pack_play.apply_action(
            store, pid, sid, action_id=body.action_id, request_id=body.request_id,
        )
    except pack_play.PlayError as exc:
        _raise_play(exc)
    except PackStoreError as exc:
        _raise_store(exc)


__all__ = ["router", "play_router", "get_store"]
