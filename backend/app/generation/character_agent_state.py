"""角色代理的跨章轻量状态。

合演中的 Actor 只在一章内持有完整听觉现场。这里保存可安全回读的公开
决策摘要和稳定身份，下一章重新创建同名 Actor 时可以继续自己的行动史。
绝不保存 private、未公开知识或模型原始输入输出。
"""
from __future__ import annotations

import json
from collections import defaultdict

from sqlalchemy import select

from app.ai_detection.plot_progress import digest
from app.models import Generation

MAX_HISTORY = 8


def _chapter(row):
    try:
        label = str(row.chapter_range or "")
        if label.startswith("第") and "章" in label:
            return int(label[1:label.index("章")])
    except (TypeError, ValueError):
        pass
    return int(row.segment_no or 0)


def recall(db, project_id: int, before_segment: int, names) -> dict[str, dict]:
    """读取当前作品中每个角色代理最近的安全快照。"""
    wanted = {str(name).strip() for name in names if str(name).strip()}
    if not wanted or not db or not before_segment:
        return {}
    rows = db.scalars(select(Generation).where(
        Generation.project_id == project_id,
        Generation.segment_no < before_segment,
        Generation.quality_json.contains('"ensemble"'),
    ).order_by(Generation.segment_no.desc()).limit(64)).all()
    found: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        try:
            quality = json.loads(row.quality_json or "{}")
            report = quality.get("ensemble") or {}
            agents = report.get("agents") or []
            if not isinstance(agents, list) or report.get("version") != digest(row.text or ""):
                continue
            for agent in agents:
                if not isinstance(agent, dict) or agent.get("name") not in wanted:
                    continue
                name = agent["name"]
                snapshot = {
                    "id": str(agent.get("id") or f"character:{name}"),
                    "name": name,
                    "chapter": _chapter(row),
                    "segment": int(row.segment_no or 0),
                    "status": str(report.get("status") or "completed"),
                    "turns": int(agent.get("turns") or 0),
                    "decisions": int(agent.get("decisions") or 0),
                    "last_intent": agent.get("last_intent"),
                    "last_mode": agent.get("last_mode") or "speak",
                    "last_public": {},
                }
                public = agent.get("last_public")
                if isinstance(public, dict):
                    snapshot["last_public"] = {
                        key: str(public.get(key) or "")[:100]
                        for key in ("to", "line", "action", "intent", "mode")
                        if public.get(key)
                    }
                key = (snapshot["segment"], snapshot["chapter"])
                if all(old.get("segment") != key[0] for old in found[name]):
                    found[name].append(snapshot)
        except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            continue
    return {
        name: {"id": rows[0]["id"], "history": rows[:MAX_HISTORY]}
        for name, rows in found.items() if rows
    }


def render(states: dict[str, dict]) -> str:
    """只渲染角色自己的公开代理史，供写手和角色卡使用。"""
    if not states:
        return ""
    lines = [
        "【角色代理连续性】每个角色代理只继承自己的公开决策摘要。它不是角色内心，也不能替代正文事实。",
        "同名角色沿用同一个 agent id。上一章的沉默、拒绝或让步只表示当时的选择，下一章必须结合新现场重新决定。",
    ]
    for name in sorted(states):
        state = states[name]
        history = state.get("history") or []
        if not history:
            continue
        lines.append(f"- {name}（{state.get('id', f'character:{name}')}）")
        for item in reversed(history[:MAX_HISTORY]):
            lines.append(
                f"  · 第{item.get('chapter', item.get('segment', '?'))}章："
                f"{item.get('last_intent') or '未标注'}，{item.get('last_mode') or 'speak'}，"
                f"本场回应{item.get('turns', 0)}次"
            )
            # history 按最新章节优先保存，渲染时却按旧到新展示。
            # 必须使用当前 item 的公开选择，否则每一行都会重复最新一句，
            # 让写手误以为角色在多个章节反复做同一个动作。
            public = item.get("last_public") or {}
            if public.get("line") or public.get("action"):
                lines.append(f"    上次公开选择：{public.get('line') or public.get('action')}")
    return "\n".join(lines) if len(lines) > 2 else ""
