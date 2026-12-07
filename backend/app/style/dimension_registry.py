# -*- coding: utf-8 -*-
"""文风维度的**统一注册表**：内置常量 + 平台自动发现的已采纳维度。

## 为什么需要这一层

`style/narrative.py` 的 `NARRATIVE_DIMENSIONS` 是代码常量，权威但不可扩展；
`style/dimension_discovery.py` 产出的候选落在数据库里，可扩展但需要合并。

本模块是两者之间**唯一的合并点**：

- `builtin_dimensions()` —— 只读代码常量（不碰数据库，纯函数）；
- `active_dimensions(db)` —— 内置 + 已采纳候选（需要 db）；
- `is_known_dimension(name, db)` —— 某维度名是否合法（内置或已采纳）。

## 为什么不让 narrative.py 直接读数据库

`NARRATIVE_DIMENSIONS` 被 `wizard_facts`、`artifact_pack`、`layers` 等
**纯函数模块**导入，它们不该被迫持有 db session。所以常量保持纯代码，
需要动态维度的地方显式调 `active_dimensions(db)`。

## 兼容性

`active_dimensions(db)` 在数据库不可用 / 表不存在时**静默回退**到内置维度，
绝不因为「发现功能没跑过」就让蒸馏链路挂掉。
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def builtin_dimensions() -> list[str]:
    """内置维度（代码常量，纯函数，不碰数据库）。"""
    from app.style.narrative import NARRATIVE_DIMENSIONS

    return list(NARRATIVE_DIMENSIONS)


def active_dimensions(db: Session | None = None) -> list[str]:
    """当前生效的蒸馏维度 = 内置 + 已采纳候选。

    `db` 为 None 或查询失败时只返回内置维度——发现功能是增强，不是前提。
    """
    dims = builtin_dimensions()
    if db is None:
        return dims
    try:
        from app.models import StyleDimensionCandidate

        rows = db.scalars(
            select(StyleDimensionCandidate.name)
            .where(StyleDimensionCandidate.status == "adopted")
            .order_by(StyleDimensionCandidate.id)
        ).all()
        for name in rows:
            name = str(name or "").strip()
            if name and name not in dims:
                dims.append(name)
    except Exception as exc:  # noqa: BLE001 —— 发现功能不可用不该阻断蒸馏
        logger.debug("读取已采纳维度失败（回退内置维度）：%s", exc)
    return dims


def is_known_dimension(name: str, db: Session | None = None) -> bool:
    """某维度名是否合法（内置或已采纳）。"""
    return str(name or "").strip() in set(active_dimensions(db))


def adopted_dimension_definitions(db: Session | None = None) -> list[dict[str, str]]:
    """已采纳维度的「名称 + 定义」清单（按采纳顺序）。

    用途：这些维度还没从语料提炼出规则时，生成侧先按**定义**执行。
    用户口径（2026-12-08）：新维度不重蒸也要在后续单章生成里生效——
    「采纳了却看不见」比「没有这条维度」更糟。

    `db` 为 None 或查询失败时返回空列表（发现功能是增强，不是前提）。
    """
    if db is None:
        return []
    try:
        from app.models import StyleDimensionCandidate

        rows = db.scalars(
            select(StyleDimensionCandidate)
            .where(StyleDimensionCandidate.status == "adopted")
            .order_by(StyleDimensionCandidate.id)
        ).all()
    except Exception as exc:  # noqa: BLE001 —— 读不到就当没有动态维度
        logger.debug("读取已采纳维度定义失败：%s", exc)
        return []
    out: list[dict[str, str]] = []
    for row in rows:
        name = str(row.name or "").strip()
        if not name:
            continue
        out.append({
            "name": name,
            "definition": str(row.definition or "").strip(),
        })
    return out
