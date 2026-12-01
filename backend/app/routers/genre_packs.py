"""自定义流派方法包：研究 / 保存 / 启停 / 删除。

## 流程

1. `POST /api/genre-packs/research`：给一个流派名，联网检索 + 模型归纳，
   返回**草稿**（不落库）。
2. 用户确认后 `POST /api/genre-packs`：校验并落库（默认 active）。
3. `PATCH /api/genre-packs/{id}`：启用 / 停用。
4. `DELETE /api/genre-packs/{id}`：删除。

## 边界

- 研究只读：不写库、不改项目；草稿由用户决定是否保存。
- 保存前再校验一次（不信任前端回传的草稿）。
- 内置包只读，这里只管理 DB 里的自定义包。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.methods import custom, research
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/genre-packs", tags=["genre-packs"])


class ResearchBody(StrictRequest):
    genre: str


class SaveBody(StrictRequest):
    pack: dict[str, Any]
    status: str = "active"


class StatusBody(StrictRequest):
    status: str


@router.get("")
def list_packs(db: Session = Depends(get_db)) -> dict:
    """全部自定义包（含 draft / disabled）。"""
    return {"packs": custom.list_all(db)}


@router.get("/available")
def list_available(db: Session = Depends(get_db)) -> dict:
    """内置 + 自定义包（诊断 / 前端展示）。"""
    return {"packs": custom.available(db)}


@router.get("/explain")
def explain_merge(
    genre: str, moment: str = "draft", db: Session = Depends(get_db)
) -> dict:
    """解释「这个流派在这一刻到底用了哪些包、哪些小节被谁盖掉」。

    合并规则是「同名小节只取得分更高那个包的版本」。规则本身没错，但被丢弃
    的那份此前完全不可见——作者会以为自己的包没生效。这里只读复述一遍判定。
    """
    from app.methods import loader

    if moment not in loader.MOMENTS:
        raise HTTPException(
            status_code=400,
            detail=f"未知时刻 {moment!r}，可选：{'、'.join(loader.MOMENTS)}",
        )
    from app.wizard_story import family_of_genre

    return custom.explain(db, genre, moment, family=family_of_genre(genre))


@router.post("/research")
def research_pack(body: ResearchBody, db: Session = Depends(get_db)) -> dict:
    """联网研究一个流派，返回方法包草稿（不落库）。"""
    result = research.research_genre_pack(db, body.genre)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "研究失败")
    return result


@router.post("")
def save_pack(body: SaveBody, db: Session = Depends(get_db)) -> dict:
    """保存（或覆盖）一个自定义方法包。"""
    if body.status not in custom.STATUSES:
        raise HTTPException(status_code=400, detail=f"未知状态 {body.status!r}")
    try:
        normalized = research.validate_pack(
            body.pack, genre=str(body.pack.get("title") or "")
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 来源 URL 由研究阶段写入，校验器不采信模型自报，这里原样保留。
    urls = [u for u in (body.pack.get("source_urls") or []) if isinstance(u, str)]
    normalized["source_urls"] = urls[:10]
    row = custom.save(db, normalized, status=body.status)
    return {"pack": custom.row_to_dict(row)}


@router.patch("/{pack_id}")
def update_status(pack_id: str, body: StatusBody,
                  db: Session = Depends(get_db)) -> dict:
    try:
        row = custom.set_status(db, pack_id, body.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail="方法包不存在")
    return {"pack": custom.row_to_dict(row)}


@router.delete("/{pack_id}")
def delete_pack(pack_id: str, db: Session = Depends(get_db)) -> dict:
    if not custom.delete(db, pack_id):
        raise HTTPException(status_code=404, detail="方法包不存在")
    return {"deleted": pack_id}
