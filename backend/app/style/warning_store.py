"""文风告警的**读接口桩**：旧存储列已随旧引擎删除（R90）。

## 历史（为什么要留这个模块）

v2.1 时 `_style_warning` 的字典是**追加写**进 `projects.style_narrative.
style_warnings[]`：append 而非 replace（段级历史）、>500 条截断、走 raw SQL 绕开
ORM JSON 列缓存（同 session 多次 append 不丢）。

R90 删除 `projects.style_narrative` 列（旧蒸馏引擎 R88/R89 删完后该列零写入方、
真实库全表 NULL），落库目标从此不存在。本模块按「不新增 DDL」口径先改为桩：

- `append_style_warning` → no-op（调用点在生成主流程里，绝不能因此抛错）；
- `get_style_warnings` → 恒 `[]`；`is_truncated` → 恒 `False`（接口形状不变，
  `/kg-v3/style-warnings` 端点不会 500）。

## 需要产品级决定的下一步

若还要这份**段级告警历史**，应另建一张 `style_warnings`
（`project_id / segment_no / payload / created_at`，按需保留最近 N 条），
而不是恢复项目级 JSON 列。当前实现只做桩，不做新表。
"""
from __future__ import annotations

from typing import Any

#: 旧实现的历史条数上限。保留常量只为调用点与历史测试不改签名。
_MAX_HISTORY = 500
#: 旧实现写进档案 JSON 的截断标记键。保留同理。
_TRUNCATE_NOTICE_KEY = "_truncated_at"


def append_style_warning(
    db: Any, project: Any, segment_no: int, warn: dict
) -> None:
    """no-op：旧存储列 `projects.style_narrative` 已删除（R90）。

    签名保持不变，调用点（`engine._after_commit` 之后的落库块）无需改动；
    未来若换新存储表，只需在这里实现写入。
    """
    return None


def get_style_warnings(project: Any) -> list[dict]:
    """读告警历史：旧存储列已删除 → 恒空列表（端点形状不变）。"""
    return []


def is_truncated(project: Any) -> bool:
    """是否截断过：旧存储列已删除 → 恒 False。"""
    return False
