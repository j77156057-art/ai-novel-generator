# -*- coding: utf-8 -*-
"""跨远距离重复：先检索全书最相似章，再让模型裁决是否真重复。

与相邻章审计的区别：固定窗口只能看到前后几章；这里对每章召回全书
最相似的 2 章（排除邻近窗口），由模型判断“动作/对象/结果”是否同一件事。
"""
from __future__ import annotations

import json

from app.outline_qa.repair import _parts
from app.plot_state.novelty import char_bigrams, jaccard

SIM_THRESHOLD = 0.30
CANDIDATES = 2
NEAR_WINDOW = 10

SYSTEM = (
    "你是网文责编，只判断两章是否真的在讲同一件事。共享名词、同一地点、"
    "同一人物不算重复；只有动作/决定/结果相同才算。只输出 JSON。"
)


def _summary(outline: list[str], chapter: int) -> str:
    if 1 <= chapter <= len(outline):
        return _parts(outline[chapter - 1])[2]
    return ""


def similar_chapters(
    outline: list[str],
    chapter: int,
    *,
    limit: int = CANDIDATES,
    near_window: int = NEAR_WINDOW,
    threshold: float | None = None,
) -> list[dict]:
    """全书召回最相似章；排除邻近窗口，避免把正常承接当成重复。"""
    limit_score = SIM_THRESHOLD if threshold is None else float(threshold)
    grams = char_bigrams(_summary(outline, chapter))
    if not grams:
        return []
    rows = []
    for other in range(1, len(outline) + 1):
        if abs(other - chapter) <= near_window:
            continue
        score = jaccard(grams, char_bigrams(_summary(outline, other)))
        if score >= limit_score:
            rows.append({"chapter": other, "score": round(score, 2)})
    rows.sort(key=lambda item: item["score"], reverse=True)
    return rows[:limit]


def build_pairs(
    outline: list[str],
    start: int,
    end: int,
    *,
    threshold: float | None = None,
) -> list[dict]:
    """为每章组装候选对；没有候选的章不出现。"""
    pairs = []
    for chapter in range(start, end + 1):
        rows = similar_chapters(outline, chapter, threshold=threshold)
        if rows:
            pairs.append({"chapter": chapter, "similar": rows})
    return pairs


def build_judge_prompt(
    title: str,
    outline: list[str],
    pairs: list[dict],
    *,
    max_chars: int = 200,
) -> str:
    lines = []
    for pair in pairs:
        chapter = pair["chapter"]
        lines.append(
            f"第{chapter}章：{_summary(outline, chapter)[:max_chars]}")
        for row in pair["similar"]:
            other = row["chapter"]
            lines.append(
                f"  候选 第{other}章（相似度 {row['score']}）："
                f"{_summary(outline, other)[:max_chars]}")
    return "\n".join([
        f"《{title}》跨章重复裁决，只判第 {pairs[0]['chapter'] if pairs else '?'}–"
        f"{pairs[-1]['chapter'] if pairs else '?'} 章里的候选对。",
        "",
        "判定标准：",
        "- 只有“同一动作/同一决定/同一结果”才算重复；",
        "- 同一地点、同一人物、同一物件、共享名词都不算；",
        "- 后章把前章结论再确认一遍、但没有新动作，算重复；",
        "- 后章换了对象或结果，不算重复。",
        "",
        '输出 JSON：{"duplicates":[{"chapter":812,"duplicate_of":805,'
        '"reason":"两章都在写同一场摊牌，结论相同"}]}',
        "",
        "章纲：",
        *lines,
    ])


def parse_judge_reply(raw: str, start: int, end: int) -> list[dict]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    left, right = text.find("{"), text.rfind("}")
    if left < 0 or right <= left:
        raise ValueError("模型没有返回 JSON 对象")
    payload = json.loads(text[left:right + 1])
    rows = payload.get("duplicates")
    if not isinstance(rows, list):
        raise ValueError("回执缺少 duplicates 数组")
    parsed: list[dict] = []
    seen: set[tuple[int, int]] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        try:
            chapter = int(item.get("chapter"))
            other = int(item.get("duplicate_of"))
        except (TypeError, ValueError):
            continue
        if chapter < start or chapter > end or other < 1 or other == chapter:
            continue
        reason = str(item.get("reason") or "").strip()
        if not reason or (chapter, other) in seen:
            continue
        seen.add((chapter, other))
        parsed.append({
            "chapter": chapter,
            "duplicate_of": other,
            "reason": reason,
        })
    parsed.sort(key=lambda row: row["chapter"])
    return parsed


def judge_duplicates(
    provider,
    title: str,
    outline: list[str],
    start: int,
    end: int,
    *,
    temperature: float | None = 0.0,
    threshold: float | None = None,
) -> dict:
    """检索 + 裁决；没有候选时零调用返回。"""
    pairs = build_pairs(outline, start, end, threshold=threshold)
    if not pairs:
        return {
            "range": [start, end],
            "pairs": 0,
            "duplicates": [],
            "calls": 0,
            "total_tokens": 0,
        }
    prompt = build_judge_prompt(title, outline, pairs)
    raw = provider.chat(SYSTEM, prompt, temperature=temperature)
    duplicates = parse_judge_reply(raw, start, end)
    usage = getattr(provider, "last_usage", None)
    usage = usage if isinstance(usage, dict) else {}
    return {
        "range": [start, end],
        "pairs": sum(len(pair["similar"]) for pair in pairs),
        "duplicates": duplicates,
        "calls": 1,
        "total_tokens": int(usage.get("total_tokens") or 0),
    }
