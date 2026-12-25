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


# ── A9：规则豁免（`plot_bible["ai_flavor_exemptions"]`，值是 rule_id）──────

#: `plot_bible` 里存豁免列表的键；**值是 rule_id 不是 label**（label 是文案）。
EXEMPT_KEY = "ai_flavor_exemptions"
MAX_EXEMPTIONS = 8


class ExemptionsBody(StrictRequest):
    exemptions: list[str] = Field(default_factory=list, max_length=MAX_EXEMPTIONS)


def _exemptions(project: Project) -> list[str]:
    """项目级豁免列表（只保留规则库里真实存在的 rule_id）。"""
    from app.generation import ai_flavor_catalog as catalog

    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    raw = bible.get(EXEMPT_KEY)
    if not isinstance(raw, (list, tuple)):
        return []
    valid = {rule.id for rule in catalog.RULES}
    return [str(item) for item in raw if str(item) in valid]


@router.get("/deslop-exemptions")
def get_exemptions(pid: int, db: Session = Depends(get_db)):
    """已有豁免 + 可选规则清单（前端只显示 label，提交时回 id）。"""
    from app.generation import ai_flavor_catalog as catalog

    book = _project(db, pid)
    return {
        "exemptions": _exemptions(book),
        "rules": [{"id": rule.id, "label": rule.label,
                   "category": rule.category, "severity": rule.severity}
                  for rule in catalog.RULES],
    }


@router.put("/deslop-exemptions")
def put_exemptions(pid: int, body: ExemptionsBody, db: Session = Depends(get_db),
                   request: Request = None):
    """写 `plot_bible["ai_flavor_exemptions"]`。

    独立端点（**不复用 `PUT /deslop-mode`**）：`ModeBody.mode` 是单值枚举，
    塞 `list[str]` 进去会破坏它的 `StrictRequest` 契约与既有 L2 开关调用方。
    """
    from app.generation import ai_flavor_catalog as catalog

    _same_origin(request)
    book = _project(db, pid)
    valid = {rule.id for rule in catalog.RULES}
    unknown = [item for item in body.exemptions if item not in valid]
    if unknown:
        raise HTTPException(422, f"未知的规则编号：{unknown[0]}")
    bible = dict(book.plot_bible) if isinstance(book.plot_bible, dict) else {}
    bible[EXEMPT_KEY] = list(dict.fromkeys(body.exemptions))  # 去重、保序
    book.plot_bible = bible
    db.commit()
    return {"exemptions": bible[EXEMPT_KEY]}


# ── A11：再跑一次（借 `engine._deslop_guard` 的多轮循环，不复制第二套）────

#: `quality["deslop"]["rerun"]` 的历史保留条数。
RERUN_PASSES_LIMIT = 3
#: 与 `engine._deslop_guard` 的 `info` 里要覆盖到 `quality["deslop"]` 的键。
_RERUN_CARRY = (
    "mode", "hits", "score", "gaze_count", "force_gaze", "rules", "flagged",
    "rewrite", "rounds", "stop_reason", "rounds_detail",
    "before_score", "after_score",
)


class RerunBody(StrictRequest):
    expected_text_version: str = Field(pattern=r"^[a-f0-9]{64}$")


@router.post("/generations/{gid}/deslop-rerun")
def rerun(pid: int, gid: int, body: RerunBody, db: Session = Depends(get_db),
          request: Request = None):
    """再跑一次（A11）：作者显式重跑去 AI 味，借 `_deslop_guard(force_mode="rewrite")`。

    ⚠️ **不在这里写多轮循环**——那会是第二套口径（护栏 / stop_reason /
    original_text 各一份）。本文件只做「校验 → 借循环 → CAS 落库」。
    ⚠️ **不改摘要**（U2）：rerun 改的是正文，`provider.summarize` 不在范围内
    → 置 `summary_stale=True` 并在响应里带出去，由前端提示「可重生成本段摘要」。
    """
    _same_origin(request)
    project = _project(db, pid)
    gen = db.get(Generation, gid)
    if gen is None or gen.project_id != pid:
        raise HTTPException(404, "找不到这段正文")

    before_text = gen.text or ""
    if text_version(before_text) != body.expected_text_version:
        raise HTTPException(409, "正文已更新，请刷新后重试")

    if _effective_mode(project) == "off":
        raise HTTPException(409, "文风引擎已关闭，请先在写作面板打开")

    from app.llm.provider import LocalFallbackLLMProvider, get_llm_provider

    provider = get_llm_provider()
    if not provider or isinstance(provider, LocalFallbackLLMProvider):
        raise HTTPException(503, "请先配置写作模型")

    before_raw = gen.quality_json
    before_summary = gen.summary
    chapter_range = gen.chapter_range

    # 不在模型调用期间占用数据库连接（学 `routers/theatre.py` 的做法）。
    db.rollback()

    from app.generation.engine import _deslop_guard
    from app.generation import plot_progress

    try:
        new_text, info = _deslop_guard(
            db, project, provider, before_text,
            max_chars=None,
            chapter=plot_progress.single_chapter(chapter_range),
            summary=before_summary,
            force_mode="rewrite",
        )
    except Exception as exc:  # noqa: BLE001 —— 引擎异常要说清原因，不静默
        _logger.warning("去 AI 味再跑失败（project %s）", pid, exc_info=True)
        raise HTTPException(409, f"再跑一次失败：{exc}") from exc
    if info is None:
        raise HTTPException(409, "这一段没有可再跑的文风引擎记录，请刷新后重试")

    quality = _load_quality(before_raw)
    previous = quality.get("deslop") if isinstance(quality.get("deslop"), dict) else {}
    rounds = int(info.get("rounds") or 0)

    if rounds <= 0:
        # 一轮都没采纳：**不写正文**，也不动原稿与 rerun 计数。
        return {"generation_id": gid, "text_version": text_version(before_text),
                "applied": False, "summary_stale": False, "deslop": previous}

    merged = dict(previous)
    # 原稿只在首次写入（= 引擎第一次动手之前的正文）；已有则保留不动。
    if not isinstance(previous.get("original_text"), str):
        merged["original_text"] = before_text
        merged["original_summary"] = before_summary
    merged["restored"] = False
    merged["restored_at"] = None
    for key in _RERUN_CARRY:
        if key in info:
            merged[key] = info[key]
    rerun_history = previous.get("rerun") if isinstance(previous.get("rerun"), dict) else {}
    passes = list(rerun_history.get("passes") or [])
    passes.append({
        "rounds": rounds,
        "stop_reason": info.get("stop_reason") or "",
        "before_score": info.get("before_score"),
        "after_score": info.get("after_score"),
        "rounds_detail": info.get("rounds_detail") or [],
    })
    merged["rerun"] = {
        "count": int(rerun_history.get("count") or 0) + 1,
        "at": datetime.now(timezone.utc).isoformat(),
        "before_text_version": body.expected_text_version,
        "applied": True,
        "passes": passes[-RERUN_PASSES_LIMIT:],
    }
    # U2：正文变了、摘要没动 → 明确标出来（不静默）。
    merged["summary_stale"] = True

    new_quality = dict(quality)
    new_quality["deslop"] = merged
    new_raw = json.dumps(new_quality, ensure_ascii=False)

    result = db.execute(
        update(Generation)
        .where(Generation.id == gid, Generation.project_id == pid,
               Generation.text == before_text,
               Generation.quality_json == before_raw)
        .values(text=new_text, quality_json=new_raw)
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "正文已更新，请刷新后重试")
    db.commit()
    db.refresh(gen)
    return {
        "generation_id": gid,
        "text_version": text_version(gen.text or ""),
        "applied": True,
        "summary_stale": True,
        "deslop": merged,
    }
