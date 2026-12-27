# -*- coding: utf-8 -*-
"""引擎工坊 API（阶段三）：受限任务提案 → 隔离 worktree → 门禁 → 待审批 → 批准/拒绝。

与模式工坊 `/api/mode-packs/*`、文游 `/api/projects/{pid}/play/*` 完全独立；
批准只把补丁应用到基地仓库工作树，不自动 commit/push。写端点均带同源保护。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from app.engine_workshop.schemas_api import (
    AbandonBody, ApproveBody, CreateProposalBody, RejectBody, RevisionBody,
)
from app.engine_workshop.service import EngineWorkshopError, EngineWorkshopService

router = APIRouter(prefix="/api/engine-workshop", tags=["engine-workshop"])


def get_service() -> EngineWorkshopService:
    return EngineWorkshopService()


def _same_origin(request: Request | None) -> None:
    if request is None:
        return
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if ((site is not None and site != "same-origin")
            or (not site and origin
                and origin != f"{request.url.scheme}://{request.url.netloc}")):
        raise HTTPException(403, "请在当前写作台内确认本次操作。")


def _raise(exc: EngineWorkshopError) -> None:
    detail = exc.detail
    if isinstance(detail, dict) and "message" not in detail:
        detail = {**detail, "message": exc.message}
    raise HTTPException(exc.status_code, detail=detail)


@router.get("/overview")
def overview(service: EngineWorkshopService = Depends(get_service)) -> dict:
    try:
        return service.overview()
    except EngineWorkshopError as exc:
        _raise(exc)


@router.post("/proposals", status_code=201)
def create_proposal(body: CreateProposalBody, request: Request = None,
                    service: EngineWorkshopService = Depends(get_service)) -> dict:
    _same_origin(request)
    try:
        return service.create_proposal(
            task_type=body.task_type, title=body.title, request=body.request,
            target_file=body.target_file, runner_mode=body.runner_mode,
        )
    except EngineWorkshopError as exc:
        _raise(exc)


@router.get("/proposals/{proposal_id}")
def get_proposal(proposal_id: str, service: EngineWorkshopService = Depends(get_service)) -> dict:
    try:
        return service.get_proposal(proposal_id)
    except EngineWorkshopError as exc:
        _raise(exc)


@router.post("/proposals/{proposal_id}/run")
def run_proposal(proposal_id: str, body: RevisionBody, request: Request = None,
                 service: EngineWorkshopService = Depends(get_service)) -> dict:
    _same_origin(request)
    try:
        return service.run_proposal(proposal_id, revision=body.revision)
    except EngineWorkshopError as exc:
        _raise(exc)


@router.post("/proposals/{proposal_id}/approve")
def approve_proposal(proposal_id: str, body: ApproveBody, request: Request = None,
                     service: EngineWorkshopService = Depends(get_service)) -> dict:
    _same_origin(request)
    try:
        return service.approve_proposal(proposal_id, revision=body.revision, note=body.note)
    except EngineWorkshopError as exc:
        _raise(exc)


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal(proposal_id: str, body: RejectBody, request: Request = None,
                    service: EngineWorkshopService = Depends(get_service)) -> dict:
    _same_origin(request)
    try:
        return service.reject_proposal(proposal_id, revision=body.revision, reason=body.reason)
    except EngineWorkshopError as exc:
        _raise(exc)


@router.post("/proposals/{proposal_id}/abandon")
def abandon_proposal(proposal_id: str, body: AbandonBody, request: Request = None,
                     service: EngineWorkshopService = Depends(get_service)) -> dict:
    _same_origin(request)
    try:
        return service.abandon_proposal(proposal_id, revision=body.revision)
    except EngineWorkshopError as exc:
        _raise(exc)


__all__ = ["router", "get_service"]
