"""文风告警落库：段级历史存新表 `style_warnings`（R90 后旧 JSON 列的替代）。

## 为什么换表

v2.1 时 `_style_warning` 的字典是**追加写**进 `projects.style_narrative.
style_warnings[]`：append 而非 replace（段级历史）、>500 条截断、走 raw SQL 绕开
ORM JSON 列缓存（同 session 多次 append 不丢）。

R90 删除 `projects.style_narrative` 列（旧蒸馏引擎 R88/R89 删完后该列零写入方、
真实库全表 NULL），落库目标从此不存在 → 本模块曾退化为桩（append no-op、
`GET /kg-v3/style-warnings` 恒空）。现在按 R90 报告的方案**新建 `style_warnings`
表**（只新表、不恢复旧列）：一行一条、只追加、每项目上限 `_MAX_HISTORY` 条，
payload 字段与旧数组条目逐字一致。

表由 `Base.metadata.create_all` 建（服务启动 `init_db()` → `ensure_schema()`），
不在 `app/db.py` 加手工迁移项。

## 口径

- `append_style_warning`：写一行 → 按 id 删最旧，保证每项目 <= `_MAX_HISTORY`；
  **生成主流程不能因告警落库失败而崩** → 任何异常只记 `logger.warning` +
  `rollback` 后返回，不向外抛。
- `get_style_warnings`：按 `segment_no` 倒序（同段号再按 id 倒序）读 payload。
- `is_truncated`：当前历史条数 >= `_MAX_HISTORY` 即视为「已到上限/可能截断」。
  与旧语义的差别见函数 docstring。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import StyleWarning

logger = logging.getLogger(__name__)

#: 每项目保留的最近历史条数上限（超出按 id 删最旧，与原 JSON 数组口径一致）。
_MAX_HISTORY = 500
#: 旧实现写进档案 JSON 的截断标记键 `_truncated_at` 已随旧列删除退役：
#: 新实现没有标记位，改由 `is_truncated` 按当前条数判定。


def _payload(segment_no: int, warn: dict) -> dict:
    """构造与旧 `style_narrative.style_warnings[]` 条目逐字一致的 payload。"""
    return {
        "segment_no": int(segment_no),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "percentile": warn.get("percentile"),
        "mean_abs_z": warn.get("mean_abs_z"),
        # 旧口径只落 top-5 的**特征名**（不是 (名, 值) 对）：前端只展示最偏的几项。
        "worst_features": [k for k, _ in (warn.get("worst") or [])[:5]],
        "warn_message": warn.get("message"),
        # 方案 B「对数粒度 profile」：落 bucket + scale_ratio + chars 给前端展示
        # 段 1 short 段 2 long 是粒度对齐改善的关键信号，前端可在 Style 审计 subtab
        # 显式标出「本段走 long bucket」——用户能直观看到 bucket 切分在跑。
        "bucket": warn.get("bucket"),
        "scale_ratio": warn.get("scale_ratio"),
        "chars": warn.get("chars"),
    }


def append_style_warning(
    db: Session,
    project: Any,
    segment_no: int,
    warn: dict,
    *,
    generation_id: int | None = None,
) -> None:
    """把一次 `_style_warning` 落库（段级历史，每项目最多 `_MAX_HISTORY` 条）。

    生成主流程不能因告警落库失败而崩：任何异常都只记 warning + rollback 后
    返回，**不向外抛**（调用点 `engine.generate` 另有兜底，这里再收一层，
    避免失败的 flush/commit 把脏 session 带进后续步骤）。

    Args:
        db: 当前会话。
        project: 项目对象（只取 `id`）。
        segment_no: 段号（旧口径 int 化后落库）。
        warn: `app.generation.engine._style_warning` 的返回字典。
        generation_id: 触发本次告警的 `Generation.id`（可空：手工/离线调用没有记录）。
    """
    project_id = int(project.id)
    try:
        db.add(StyleWarning(
            project_id=project_id,
            segment_no=int(segment_no),
            generation_id=None if generation_id is None else int(generation_id),
            payload=_payload(segment_no, warn),
        ))
        # flush 让新行拿到 id 并进入本次事务；随后按 id 倒序只留最近 _MAX_HISTORY 条。
        db.flush()
        stale_ids = db.execute(
            select(StyleWarning.id)
            .where(StyleWarning.project_id == project_id)
            .order_by(StyleWarning.id.desc())
            .offset(_MAX_HISTORY)
        ).scalars().all()
        if stale_ids:
            db.execute(delete(StyleWarning).where(StyleWarning.id.in_(stale_ids)))
        db.commit()
    except Exception:  # noqa: BLE001 —— 告警落库失败绝不能阻断生成主流程
        logger.warning(
            "style_warning 落库失败 (project=%s seg=%s): %s",
            getattr(project, "id", None), segment_no, warn, exc_info=True,
        )
        try:
            db.rollback()
        except Exception:  # noqa: BLE001 —— rollback 再失败也只能记日志
            logger.warning("style_warning 落库失败后 rollback 也失败", exc_info=True)


def get_style_warnings(
    db: Session, project: Any, *, limit: int | None = None
) -> list[dict]:
    """读该项目的告警历史（按 `segment_no` 倒序，同段号再按 id 倒序）。

    Args:
        db: 当前会话。
        project: 项目对象（只取 `id`）。
        limit: 可选，只返回最近的 N 条；None = 全量（最多 `_MAX_HISTORY` 条）。

    Returns:
        payload 列表（每项是与旧数组条目同构的 dict）；无历史 → `[]`。
    """
    stmt = (
        select(StyleWarning.payload)
        .where(StyleWarning.project_id == int(project.id))
        # 段号倒序为主序；同段号（重生成/补跑）按 id 倒序 → 最新那条在前。
        .order_by(StyleWarning.segment_no.desc(), StyleWarning.id.desc())
    )
    if limit is not None:
        stmt = stmt.limit(int(limit))
    rows = db.execute(stmt).scalars().all()
    return [dict(row) for row in rows if isinstance(row, dict)]


def is_truncated(db: Session, project: Any) -> bool:
    """历史是否已到上限（True = 可能被截断，读侧应提示历史不全）。

    与旧实现的细微差别：旧实现只在**真的超过 `_MAX_HISTORY` 并发生裁剪**时往
    `style_narrative` 写 `_truncated_at` 标记，所以「恰好 500 条、从未超过」是
    False；新实现没有单独标记位，按**当前条数 >= `_MAX_HISTORY`** 判定 ——
    恰好 500 条也返回 True。

    理由：满 500 条后下一次 append 必然裁掉最旧一条，此时提示「历史可能不全」
    比「确实裁过」更安全；而且旧标记所在的那一列已经删除，无处可存。
    """
    count = db.execute(
        select(func.count())
        .select_from(StyleWarning)
        .where(StyleWarning.project_id == int(project.id))
    ).scalar_one()
    return int(count) >= _MAX_HISTORY
