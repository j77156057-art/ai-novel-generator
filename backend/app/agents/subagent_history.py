"""子 Agent 执行记录：工具调用的落库与只读查询。

## 为什么需要

右侧栏的「子 Agent」气泡来自前端内存：刷新即丢，助手自己也没有能力回答
「刚才启动了哪些子 Agent、输出如何」。`AgentRun` 只记一轮问答，
`Evidence` 只留证据片段，都不含「调了哪个工具、参数、原始输出」。

本模块把每次工具调用落成一行 `tool_invocations`，并提供按项目 / 轮次 /
工具名查询的只读入口。写入发生在问答工具循环里，读取由注册表白名单工具
`list_subagent_runs` 调用。

## 边界

- 只记调用事实（名称 / 参数 / 状态 / 耗时 / 输出摘要），不写正文、不改业务表。
- 参数截 2000 字、结果截 8000 字；查询再截到 1500 字，避免挤占模型上下文。
- 写入失败只 warn：审计面不能拖垮问答。
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

#: 落库时单次调用参数 / 结果的字符上限（0 = 不限制）。
MAX_ARGUMENT_CHARS = 2000
MAX_RESULT_CHARS = 8000
#: 查询返回给模型的单条参数 / 结果上限。
MAX_READ_CHARS = 1500


def _json_text(value: Any, limit: int) -> str:
    """值 → JSON 文本并截断；不可序列化时退回 str，不抛错。"""
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    if limit and len(text) > limit:
        return f"{text[:limit]}…（截断，原 {len(text)} 字）"
    return text


def record_invocation(
    db: Any,
    *,
    project_id: int,
    run_id: int | None,
    session_id: str | None,
    step: int | None,
    seq: int | None,
    tool_name: str,
    arguments: Any,
    status: str,
    latency_ms: int,
    payload: Any,
) -> None:
    """记一次工具调用（不 commit；随调用方的事务一起提交）。

    `payload` 是工具原始返回；失败时从 `payload.error` 抄一句原因。
    """
    try:
        from app.models import ToolInvocation

        error = None
        if (
            status != "ok"
            and isinstance(payload, dict)
            and payload.get("error")
        ):
            error = str(payload["error"])[:1000]
        row = ToolInvocation(
            project_id=int(project_id),
            run_id=run_id,
            session_id=(str(session_id)[:64] if session_id else None),
            step=step,
            seq=seq,
            tool_name=str(tool_name)[:64],
            arguments_json=_json_text(arguments, MAX_ARGUMENT_CHARS),
            status=str(status or "ok")[:16],
            latency_ms=max(0, int(latency_ms or 0)),
            result_json=_json_text(payload, MAX_RESULT_CHARS),
            error=error,
        )
        db.add(row)
    except Exception as exc:  # noqa: BLE001 —— 审计写入失败不影响问答
        logger.warning("子 Agent 执行记录写入失败：%s", exc)


def list_invocations(
    db: Any,
    project_id: int,
    *,
    run_id: int | None = None,
    tool_name: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """按项目查询最近的工具调用（最新在前）。

    `run_id` / `tool_name` 可选过滤；`limit` 夹在 1~50。
    """
    from sqlalchemy import select

    from app.models import ToolInvocation

    capped = max(1, min(int(limit or 10), 50))
    query = select(ToolInvocation).where(
        ToolInvocation.project_id == int(project_id))
    if run_id is not None:
        query = query.where(ToolInvocation.run_id == int(run_id))
    if tool_name:
        query = query.where(ToolInvocation.tool_name == str(tool_name))
    rows = list(db.scalars(
        query.order_by(ToolInvocation.id.desc()).limit(capped)
    ).all())

    items: list[dict[str, Any]] = []
    for row in rows:
        arguments = row.arguments_json or ""
        result = row.result_json or ""
        items.append({
            "id": row.id,
            "run_id": row.run_id,
            "session_id": row.session_id,
            "step": row.step,
            "seq": row.seq,
            "tool_name": row.tool_name,
            "status": row.status,
            "latency_ms": row.latency_ms,
            "arguments": arguments[:MAX_READ_CHARS],
            "arguments_truncated": len(arguments) > MAX_READ_CHARS,
            "result": result[:MAX_READ_CHARS],
            "result_truncated": len(result) > MAX_READ_CHARS,
            "error": row.error,
            "created_at": (
                row.created_at.isoformat() if row.created_at else None
            ),
        })
    return {
        "status": "ok",
        "count": len(items),
        "run_id": run_id,
        "tool_name": tool_name,
        "items": items,
        "note": (
            "按 id 倒序（最新在前）；arguments/result 是落库摘要，"
            "result_truncated=true 表示只返回了前 "
            f"{MAX_READ_CHARS} 字。"
        ),
    }
