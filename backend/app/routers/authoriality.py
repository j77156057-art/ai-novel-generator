"""作者性合约与 shadow 报告 API（Round 9 P0）。

路由前缀：``/api/projects/{project_id}``

- GET  /authorial-contract?chapter=1            读合约快照 + effective 投影（不写库）
- POST /authorial-contract/entries              作者新增条目（source=author）
- POST /authorial-contract/proposals            Agent 提议（强制 source=agent,status=proposed）
- POST /authorial-contract/entries/{id}/decision 作者确认/置顶/停用/恢复（CAS）
- PUT  /authorial-contract/chapters/{chapter}   作者设置逐章策略（CAS）
- GET  /authorial-shadow?generation_id=...      只读五项 shadow 报告（不写库/不阻断）

越权边界由服务层强制（不信任请求体/模型）：source/status 等字段若出现会被
``StrictRequest`` 422 拒掉；Agent 只能写 proposed，作者写操作才生效。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.authoriality import contract as contract_service
from app.authoriality import shadow as shadow_service
from app.authoriality.contract import (
    AuthorEntryCreate,
    AuthorialContractError,
    AuthorialDecisionRequest,
    AuthorialProposalRequest,
    ChapterPolicyRequest,
)
from app.db import get_db
from app.models import Generation, Project

router = APIRouter(prefix="/api/projects", tags=["authoriality"])


def _http_from_error(exc: AuthorialContractError) -> HTTPException:
    detail = {"error": exc.code, "message": exc.message, **exc.extra}
    return HTTPException(status_code=exc.status_code, detail=detail)


@router.get("/{project_id}/authorial-contract")
def get_authorial_contract(
    project_id: int,
    chapter: int = Query(default=1, ge=1, le=contract_service.MAX_CHAPTER),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return contract_service.get_contract_snapshot(db, project_id, chapter=chapter)
    except AuthorialContractError as exc:
        raise _http_from_error(exc) from exc


@router.post("/{project_id}/authorial-contract/entries")
def create_authorial_entry(
    project_id: int,
    body: AuthorEntryCreate,
    db: Session = Depends(get_db),
) -> dict:
    try:
        return contract_service.add_author_entry(db, project_id, body)
    except AuthorialContractError as exc:
        db.rollback()
        raise _http_from_error(exc) from exc


@router.post("/{project_id}/authorial-contract/proposals")
def propose_authorial_entries(
    project_id: int,
    body: AuthorialProposalRequest,
    db: Session = Depends(get_db),
) -> dict:
    try:
        return contract_service.propose_entries(db, project_id, body)
    except AuthorialContractError as exc:
        db.rollback()
        raise _http_from_error(exc) from exc


@router.post("/{project_id}/authorial-contract/entries/{entry_id}/decision")
def decide_authorial_entry(
    project_id: int,
    entry_id: str,
    body: AuthorialDecisionRequest,
    db: Session = Depends(get_db),
) -> dict:
    try:
        return contract_service.decide_entry(db, project_id, entry_id, body)
    except AuthorialContractError as exc:
        db.rollback()
        raise _http_from_error(exc) from exc


@router.put("/{project_id}/authorial-contract/chapters/{chapter}")
def save_authorial_chapter_policy(
    project_id: int,
    chapter: int = Path(ge=1, le=contract_service.MAX_CHAPTER),
    body: ChapterPolicyRequest = ...,
    db: Session = Depends(get_db),
) -> dict:
    try:
        return contract_service.set_chapter_policy(db, project_id, chapter, body)
    except AuthorialContractError as exc:
        db.rollback()
        raise _http_from_error(exc) from exc


@router.get("/{project_id}/authorial-shadow")
def get_authorial_shadow(
    project_id: int,
    generation_id: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
) -> dict:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    if generation_id is not None:
        generation = db.scalar(
            select(Generation).where(
                Generation.project_id == project_id,
                Generation.id == generation_id,
            )
        )
        if generation is None:
            raise HTTPException(status_code=404, detail="正文不存在，或不属于这个项目")
        return shadow_service.build_shadow_report(db, project, generation)
    generation = db.scalar(
        select(Generation)
        .where(
            Generation.project_id == project_id,
            Generation.text.isnot(None),
            func.length(func.trim(Generation.text)) > 0,
        )
        .order_by(Generation.segment_no.desc(), Generation.id.desc())
        .limit(1)
    )
    if generation is None:
        raise HTTPException(status_code=404, detail="还没有正文，无法生成 shadow 报告")
    return shadow_service.build_shadow_report(db, project, generation)


__all__ = ["router"]
