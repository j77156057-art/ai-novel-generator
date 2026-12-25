# -*- coding: utf-8 -*-
"""去 AI 味引擎的作者侧干预：还原这一段（A6）+ 三态开关（A5）。

## 为什么单独一个路由文件

`routers/assistant.py` 被 `tests/test_assistant_readonly.py` 做了源码级断言，
碰它会连带一串回归；这里另起文件，与既有路由零耦合。

## 零 DDL

原稿载体是 `generations.quality_json` 的 `deslop.original_text` /
`original_summary`（`quality_json` 是 `Text` 列）。本文件不改 `models.py` /
`db.py` 一行。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.creative_feedback import text_version
from app.db import get_db
from app.models import Generation, Project
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/projects/{pid}", tags=["deslop"])

_logger = logging.getLogger(__name__)

#: `plot_bible` 里存三态开关的键（JSON 列，零迁移）。
MODE_KEY = "deslop_mode"
MODE_VALUES = ("off", "report", "rewrite")


def _same_origin(request: Request | None) -> None:
    """跨站网页不能用本地开放的 CORS 发起写操作。"""
    if request is None:
        return
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if ((site is not None and site != "same-origin")
            or (not site and origin
                and origin != f"{request.url.scheme}://{request.url.netloc}")):
        raise HTTPException(403, "请在当前写作台内确认本次操作。")


def _project(db: Session, pid: int) -> Project:
    book = db.get(Project, pid)
    if book is None:
        raise HTTPException(404, "找不到这部作品")
    return book


def _load_quality(raw: str | None) -> dict:
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class RestoreBody(StrictRequest):
    expected_text_version: str = Field(pattern=r"^[a-f0-9]{64}$")


class ModeBody(StrictRequest):
    mode: str = Field(min_length=1, max_length=16)


def _effective_mode(project: Project) -> str:
    """项目级三态开关优先；没设过则回落全局 `settings.deslop_mode`。"""
    from app.config import settings

    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    stored = str(bible.get(MODE_KEY) or "").strip().lower()
    if stored in MODE_VALUES:
        return stored
    if not bool(getattr(settings, "deslop_enabled", True)):
        return "off"
    mode = str(getattr(settings, "deslop_mode", "report") or "report").lower()
    return mode if mode in ("report", "rewrite") else "report"


@router.get("/deslop-mode")
def get_deslop_mode(pid: int, db: Session = Depends(get_db)):
    """L2 三态开关的当前值（关 / 只报告 / 自动改写）。"""
    return {"mode": _effective_mode(_project(db, pid)),
            "options": list(MODE_VALUES)}


@router.put("/deslop-mode")
def put_deslop_mode(pid: int, body: ModeBody, db: Session = Depends(get_db),
                    request: Request = None):
    """写 `project.plot_bible["deslop_mode"]`（JSON 列，零 DDL）。"""
    _same_origin(request)
    mode = body.mode.strip().lower()
    if mode not in MODE_VALUES:
        raise HTTPException(422, "文风引擎只接受「关 / 只报告 / 自动改写」三种状态")
    project = _project(db, pid)
    bible = dict(project.plot_bible) if isinstance(project.plot_bible, dict) else {}
    bible[MODE_KEY] = mode
    project.plot_bible = bible
    db.commit()
    return {"mode": mode, "options": list(MODE_VALUES)}


@router.post("/generations/{gid}/deslop-restore")
def restore(pid: int, gid: int, body: RestoreBody, db: Session = Depends(get_db),
            request: Request = None):
    """把正文与摘要一起退回引擎动手之前的状态。

    五条实现要点缺一不可：① 连摘要一起退；② `text_version` CAS（读侧 + 写侧
    双重）；③ `restored=true` 留痕；④ 不可重复还原；⑤ 触发摘要树重建。
    """
    _same_origin(request)
    project = _project(db, pid)
    gen = db.get(Generation, gid)
    if gen is None or gen.project_id != pid:
        raise HTTPException(404, "找不到这段正文")

    current_text = gen.text or ""
    if text_version(current_text) != body.expected_text_version:
        raise HTTPException(409, "正文已更新，请刷新后重试")

    raw = gen.quality_json
    quality = _load_quality(raw)
    deslop = quality.get("deslop")
    if not isinstance(deslop, dict) or not isinstance(deslop.get("original_text"), str):
        raise HTTPException(409, "这一段没有可还原的文风改写")
    if deslop.get("restored") is True:
        raise HTTPException(409, "这一段已经还原过，不能重复还原")

    original_text = deslop["original_text"]
    original_summary = deslop.get("original_summary")
    new_quality = dict(quality)
    new_deslop = dict(deslop)
    new_deslop["restored"] = True
    new_deslop["restored_at"] = datetime.now(timezone.utc).isoformat()
    new_quality["deslop"] = new_deslop
    new_raw = json.dumps(new_quality, ensure_ascii=False)

    values = {"text": original_text, "quality_json": new_raw}
    if original_summary is not None:
        # `original_summary` 为 NULL 表示引擎动手前还没算过摘要 → 不动 summary。
        values["summary"] = original_summary
    result = db.execute(
        update(Generation)
        .where(Generation.id == gid,
               Generation.project_id == pid,
               Generation.text == current_text,
               Generation.quality_json == raw)
        .values(**values)
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "正文已更新，请刷新后重试")
    db.commit()
    db.refresh(gen)

    summary_tree = None
    try:
        from app.generation.engine import rebuild_summary_tree
        from app.llm.provider import get_llm_provider

        summary_tree = rebuild_summary_tree(db, project, get_llm_provider())
    except Exception:  # noqa: BLE001 —— 摘要树重建失败不回滚正文
        _logger.warning("还原后重建摘要树失败（project %s）", pid, exc_info=True)

    return {
        "generation_id": gid,
        "text_version": text_version(gen.text or ""),
        "restored": True,
        "summary_tree": summary_tree,
    }
