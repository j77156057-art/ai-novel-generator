# -*- coding: utf-8 -*-
"""阶段 B · 成本看板 API（``/api/usage/*``）。

- ``GET  /api/usage/summary?days=30``  看板数据：预算状态 + 总览 + 按角色/模型/日 + 最近调用
- ``GET  /api/usage/config``           预算与单价配置
- ``PUT  /api/usage/config``           更新预算/单价（只写传入的键；0 = 不限；pricing 整张覆盖）

数据来自 ``llm_usage_events``（provider 出口统一写入，见 ``app.llm.provider._meter_usage``）；
预算/单价配置存 ``app_settings`` 的 ``usage.*`` 键。计算口径都在 ``app.llm.metering``，
本路由只做 HTTP 形态与校验。

鉴权：``/api/*`` 默认在登录门锁（阶段 A）后面，未设 ``APP_PASSWORD`` 时与其余路由
一样直通——不额外加白名单。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, StrictBool
from sqlalchemy.orm import Session

from app.db import get_db
from app.llm import metering
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/usage", tags=["usage"])


class UsageConfigIn(StrictRequest):
    """PUT 请求体。缺省 = 不改；``0`` = 不限；``pricing`` = 整张定价表覆盖（``{}`` 清空）。

    单价单位：元 / 百万 token，键形如 ``"dashscope:qwen-plus"``（渠道小写，
    ``"dashscope:*"`` 为该渠道通配价）。值的字段校验在 ``metering.validate_pricing``
    （pydantic 不擅长表达「键里必须带冒号」这类语义规则，统一在业务层报 400）。

    ``project_budgets``（阶段 B 扩展）：按项目的日/月上限，形态
    ``{"<项目ID>": {"daily_limit_cny": 数值, "monthly_limit_cny": 数值}}``，
    **整张覆盖**（传 ``{}`` 清空；上限都填 0 的项归一化时移除）。与全局上限
    同时生效——任一超限即拦。
    """

    daily_limit_cny: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    monthly_limit_cny: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    #: 严格布尔：只收 JSON true/false，不接受 "yes"/1 这类会被静默 coerce 的值。
    enforce: StrictBool | None = None
    pricing: dict[str, Any] | None = None
    project_budgets: dict[str, Any] | None = None


@router.get("/summary")
def usage_summary(
    days: int = Query(30, ge=1, le=metering.MAX_DAYS),
    db: Session = Depends(get_db),
) -> dict:
    """成本看板数据（含今天在内最近 ``days`` 天）。"""
    return metering.usage_summary(db, days=days)


@router.get("/config")
def usage_config(db: Session = Depends(get_db)) -> dict:
    """当前预算/单价配置（缺省 = 未设预算、无单价）。"""
    return metering.get_usage_config(db)


@router.put("/config")
def put_usage_config(body: UsageConfigIn, db: Session = Depends(get_db)) -> dict:
    """更新预算/单价；校验失败 400（带中文原因），成功返回最新配置。"""
    patch = body.model_dump(exclude_unset=True)
    try:
        return metering.save_usage_config(db, patch)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
