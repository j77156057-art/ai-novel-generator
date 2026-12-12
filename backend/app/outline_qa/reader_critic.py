# -*- coding: utf-8 -*-
"""读者/编辑双角色里的“读者”一侧：追更视角的跳章风险。

编辑视角（审计）看的是“和前面像不像”；读者视角看的是“我会不会跳过”。
只对风险 ≥4 的章给编辑去改，避免每章都重写。
"""
from __future__ import annotations

import json

from app.outline_qa.repair import _parts

SYSTEM = (
    "你是追更到最新章节的网文读者，只回答“这章会不会让我想跳章”。"
    "不要评价文笔，不要替作者改稿。只输出 JSON。"
)

RISK_FLAG = 4


def _summary(outline: list[str], chapter: int) -> str:
    if 1 <= chapter <= len(outline):
        return _parts(outline[chapter - 1])[2]
    return ""


def build_reader_prompt(
    title: str,
    outline: list[str],
    start: int,
    end: int,
    *,
    max_chars: int = 220,
    persona: str | None = None,
) -> str:
    lines = [
        f"第{chapter}章：{_summary(outline, chapter)[:max_chars]}"
        for chapter in range(start, end + 1)
    ]
    return "\n".join([
        f"《{title}》第 {start}–{end} 章。你是追更读者，逐章打分：",
        f"读者人设：{persona or '追更网文读者，最烦原地解释和重复桥段'}",
        "",
        "跳章风险 1–5：",
        "1 = 完全不想跳；",
        "2 = 有点拖，但会看完；",
        "3 = 一般，快速扫过；",
        "4 = 想快进到下一章；",
        "5 = 直接跳，或者弃书。",
        "",
        "判定要求：",
        "1. 只有“重复已知信息、原地解释、没有新事件/新决定、只写群内反应”"
        "才给 4–5 分；",
        "2. 有情绪但推进了关系、或埋了后文要用的线索，最多 3 分；",
        "3. 每章必须引用本章原文，指出“哪一段让我想跳”；",
        "4. 不要全给 3 分，也不要全给 1 分；至少 2 章 ≥3 分。",
        "",
        '输出 JSON：{"chapters":[{"chapter":812,"risk":4,'
        '"complaint":"哪一段想跳","evidence":"本章原文引用"}]}',
        "",
        "章纲：",
        *lines,
    ])


def parse_reader_reply(raw: str, start: int, end: int) -> list[dict]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    left, right = text.find("{"), text.rfind("}")
    if left < 0 or right <= left:
        raise ValueError("模型没有返回 JSON 对象")
    payload = json.loads(text[left:right + 1])
    rows = payload.get("chapters")
    if not isinstance(rows, list):
        raise ValueError("回执缺少 chapters 数组")
    parsed: list[dict] = []
    seen: set[int] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        try:
            chapter = int(item.get("chapter"))
            risk = int(item.get("risk"))
        except (TypeError, ValueError):
            continue
        if chapter < start or chapter > end or chapter in seen:
            continue
        if risk < 1 or risk > 5:
            continue
        evidence = str(item.get("evidence") or "").strip()
        if not evidence:
            continue
        seen.add(chapter)
        parsed.append({
            "chapter": chapter,
            "risk": risk,
            "complaint": str(item.get("complaint") or "").strip(),
            "evidence": evidence,
        })
    parsed.sort(key=lambda row: row["chapter"])
    return parsed


def reader_review(
    provider,
    title: str,
    outline: list[str],
    start: int,
    end: int,
    *,
    temperature: float | None = 0.0,
    persona: str | None = None,
) -> dict:
    """一段章纲的读者评审；返回逐章风险与高风险管理章。"""
    prompt = build_reader_prompt(
        title, outline, start, end, persona=persona)
    raw = provider.chat(SYSTEM, prompt, temperature=temperature)
    rows = parse_reader_reply(raw, start, end)
    usage = getattr(provider, "last_usage", None)
    usage = usage if isinstance(usage, dict) else {}
    return {
        "range": [start, end],
        "rows": rows,
        "bored": [row["chapter"] for row in rows if row["risk"] >= RISK_FLAG],
        "missing": [
            chapter for chapter in range(start, end + 1)
            if chapter not in {row["chapter"] for row in rows}
        ],
        "calls": 1,
        "total_tokens": int(usage.get("total_tokens") or 0),
    }
