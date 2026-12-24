# -*- coding: utf-8 -*-
"""阶段 C · 评测/回归看板 API（``/api/eval/*``）。

- ``POST /api/eval/runs``          跑一次离线评测并落库（project_id 省略 = 全部项目）
- ``GET  /api/eval/runs?limit=20`` 历史评测列表（摘要 + 指标定义）
- ``GET  /api/eval/runs/{id}``     单次评测详情（逐章明细 + 基线对比）

评测指标全是确定性计算（不调模型、不读网络）；数据来自已落库正文
（``generations``）。计算与基线/回归口径都在 ``app.eval_board``，本路由只做 HTTP 形态。

鉴权：``/api/*`` 默认在登录门锁（阶段 A）后面，未设 ``APP_PASSWORD`` 时与其余路由一样直通。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy.orm import Session

from app import eval_board
from app.db import get_db
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/eval", tags=["eval"])


class EvalRunIn(StrictRequest):
    """POST 请求体：``project_id`` 省略/空 = 全部项目；``label`` 可选（≤128 字符）。"""

    project_id: int | None = Field(default=None, gt=0)
    label: str | None = Field(default=None, max_length=128)


@router.post("/runs")
def create_eval_run(body: EvalRunIn, db: Session = Depends(get_db)) -> dict:
    """跑一次评测并落库；项目不存在 404，没有可评测正文 400（不创建空评测）。"""
    try:
        return eval_board.run_eval(db, project_id=body.project_id, label=body.label)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/runs")
def list_eval_runs(
    limit: int = Query(
        eval_board.DEFAULT_LIST_LIMIT, ge=1, le=eval_board.MAX_LIST_LIMIT
    ),
    db: Session = Depends(get_db),
) -> dict:
    """最近评测列表（按 id 倒序）+ 指标定义。"""
    return eval_board.list_runs(db, limit=limit)


@router.get("/runs/{run_id}")
def get_eval_run(run_id: int, db: Session = Depends(get_db)) -> dict:
    """单次评测详情（含逐章明细与已落库的基线对比快照）。"""
    detail = eval_board.get_run(db, run_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="评测记录不存在")
    return detail
