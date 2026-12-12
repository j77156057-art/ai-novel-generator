# -*- coding: utf-8 -*-
"""删章测试：用“删掉这章读者会错过什么”判断注水。

与相似度查重的区别：不问措辞是否相像，只问本章有没有不可替代的功能
（新信息、决定、关系/状态变化）。答不出具体损失就判 DELETE，只能和
相邻章合并的判 MERGE。
"""
from __future__ import annotations

import json
from typing import Any

SYSTEM = (
    "你是网文责编，只做“删章测试”。宁缺毋滥：找不到本章原文证据就判 KEEP。"
    "只输出 JSON，不要解释、不要 Markdown。"
)

_VERDICTS = ("KEEP", "MERGE", "DELETE")


def _summary(outline: list[str], chapter: int) -> str:
    if 1 <= chapter <= len(outline):
        line = str(outline[chapter - 1])
        return line.split("：", 1)[1] if "：" in line else line
    return ""


def _parse_json_object(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON 对象")
    return json.loads(text[start:end + 1])


def build_deletion_prompt(
    title: str,
    outline: list[str],
    start: int,
    end: int,
    *,
    before: int = 3,
    after: int = 2,
    max_chars: int = 220,
) -> str:
    """拼删章测试提示词；只让模型判断 start–end 内的章。"""
    lo = max(1, start - before)
    hi = min(len(outline), end + after)
    lines = []
    for chapter in range(lo, hi + 1):
        text = _summary(outline, chapter)[:max_chars]
        mark = "【待判】" if start <= chapter <= end else "（参照）"
        lines.append(f"第{chapter}章{mark}：{text}")
    return "\n".join([
        f"《{title}》删章测试，只判第 {start}–{end} 章。",
        "",
        "对每一章回答：如果删掉这一章，读者会错过什么？",
        "1. 只认具体的新信息、新决定、关系变化、状态变化；"
        "“氛围、铺垫、情绪、反应”不算，除非它直接改变了后面的事件。",
        "2. 只是重复前文已知信息、重复同一动作、或只写群内反应/解释的，判 DELETE。",
        "3. 有一半新信息、但可以和相邻章合并的，判 MERGE，并写 merge_into。",
        "4. 其余判 KEEP。",
        "5. evidence 必须引用本章原文（照抄一句），没有证据就判 KEEP。",
        "6. 每章只输出一条；不要漏章，不要多章。",
        "",
        "输出 JSON：",
        '{"chapters":[{"chapter":123,"verdict":"KEEP|MERGE|DELETE",'
        '"value":"删掉会失去什么，20 字内","evidence":"本章原文引用",'
        '"merge_into":null}]}',
        "",
        "章纲：",
        *lines,
    ])


def parse_deletion_reply(
    raw: str,
    start: int,
    end: int,
) -> list[dict[str, Any]]:
    """解析回执；越界、未知 verdict、缺证据的条目一律丢弃。"""
    payload = _parse_json_object(raw)
    rows = payload.get("chapters")
    if not isinstance(rows, list):
        raise ValueError("回执缺少 chapters 数组")
    verdicts: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        try:
            chapter = int(item.get("chapter"))
        except (TypeError, ValueError):
            continue
        if chapter < start or chapter > end or chapter in seen:
            continue
        verdict = str(item.get("verdict") or "").strip().upper()
        evidence = str(item.get("evidence") or "").strip()
        if verdict not in _VERDICTS or not evidence:
            continue
        merge_into = item.get("merge_into")
        try:
            merge_into = int(merge_into) if merge_into is not None else None
        except (TypeError, ValueError):
            merge_into = None
        if merge_into is not None and (
            # 允许并到块边界外一章（块尾并到下一章开头是常见情况）。
            merge_into < start - 1 or merge_into > end + 1
            or merge_into == chapter
        ):
            merge_into = None
        if verdict == "MERGE" and merge_into is None:
            continue
        seen.add(chapter)
        verdicts.append({
            "chapter": chapter,
            "verdict": verdict,
            "value": str(item.get("value") or "").strip(),
            "evidence": evidence,
            "merge_into": merge_into,
        })
    verdicts.sort(key=lambda row: row["chapter"])
    return verdicts


def deletion_test(
    provider,
    title: str,
    outline: list[str],
    start: int = 1,
    end: int | None = None,
    *,
    temperature: float | None = 0.0,
) -> dict[str, Any]:
    """对一段章纲做删章测试；返回逐章判定与汇总。"""
    total = len(outline)
    start = max(1, int(start))
    end = min(total, int(end or total))
    if start > end:
        raise ValueError(f"章节范围无效：{start}-{end}")
    prompt = build_deletion_prompt(title, outline, start, end)
    raw = provider.chat(SYSTEM, prompt, temperature=temperature)
    verdicts = parse_deletion_reply(raw, start, end)
    usage = getattr(provider, "last_usage", None)
    usage = usage if isinstance(usage, dict) else {}
    return {
        "range": [start, end],
        "verdicts": verdicts,
        "delete": [
            row["chapter"] for row in verdicts if row["verdict"] == "DELETE"
        ],
        "merge": [
            {"chapter": row["chapter"], "merge_into": row["merge_into"]}
            for row in verdicts if row["verdict"] == "MERGE"
        ],
        "keep": [
            row["chapter"] for row in verdicts if row["verdict"] == "KEEP"
        ],
        "missing": [
            chapter for chapter in range(start, end + 1)
            if chapter not in {row["chapter"] for row in verdicts}
        ],
        "calls": 1,
        "total_tokens": int(usage.get("total_tokens") or 0),
        "model": str(getattr(provider, "model", "") or ""),
    }


COMPRESSION_SYSTEM = (
    "你是网文主编，只做“块压缩测试”。必须真的删章，不许全保留。"
    "只输出 JSON，不要解释、不要 Markdown。"
)


def build_compression_prompt(
    title: str,
    outline: list[str],
    start: int,
    end: int,
    target: int,
    *,
    max_chars: int = 220,
) -> str:
    """拼块压缩提示词：10 章必须压成 target 章，逼模型交出可删章。"""
    lines = [
        f"第{chapter}章：{_summary(outline, chapter)[:max_chars]}"
        for chapter in range(start, end + 1)
    ]
    return "\n".join([
        f"《{title}》第 {start}–{end} 章共 {end - start + 1} 章。",
        f"如果必须压成 {target} 章，保留哪些章、其余章并进哪一章？",
        "",
        "判定要求：",
        "1. 保留章必须承担本块的关键转折、新信息或关系变化；"
        "只做解释、确认、复述的章优先删。",
        "2. 被删章只有在提供新信息或改变决定时才允许并入；"
        "只重复已知信息的直接丢弃，不要为了保完整硬并。",
        "3. 每章最多吸收 2 章；吸收关系必须写清“并入哪一章”。",
        f"4. 必须保留 {target} 章，不多不少；drop 由你列，但必须等于其余章。",
        "",
        "输出 JSON：",
        '{"keep":[{"chapter":812,"absorbs":[813],"reason":"为什么留它"}],'
        '"drop":[811],"summary_before":"压缩前这一块讲什么",'
        '"summary_after":"压缩后这一块讲什么"}',
        "",
        "章纲：",
        *lines,
    ])


def parse_compression_reply(
    raw: str,
    start: int,
    end: int,
) -> dict[str, Any]:
    """解析压缩回执；越界/重复的保留章丢弃，drop 由章号差集算出。"""
    payload = _parse_json_object(raw)
    rows = payload.get("keep")
    if not isinstance(rows, list):
        raise ValueError("回执缺少 keep 数组")
    keep: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        try:
            chapter = int(item.get("chapter"))
        except (TypeError, ValueError):
            continue
        if chapter < start or chapter > end or chapter in seen:
            continue
        absorbs: list[int] = []
        for value in item.get("absorbs") or []:
            try:
                other = int(value)
            except (TypeError, ValueError):
                continue
            if start <= other <= end and other != chapter and other not in absorbs:
                absorbs.append(other)
        seen.add(chapter)
        keep.append({
            "chapter": chapter,
            "absorbs": absorbs[:2],
            "reason": str(item.get("reason") or "").strip(),
        })
    keep.sort(key=lambda row: row["chapter"])
    absorbed = {other for row in keep for other in row["absorbs"]}
    kept = {row["chapter"] for row in keep}
    drop = [
        chapter for chapter in range(start, end + 1)
        if chapter not in kept and chapter not in absorbed
    ]
    return {
        "keep": keep,
        "drop": drop,
        "summary_before": str(payload.get("summary_before") or "").strip(),
        "summary_after": str(payload.get("summary_after") or "").strip(),
    }


def compression_test(
    provider,
    title: str,
    outline: list[str],
    start: int,
    end: int,
    *,
    target: int | None = None,
    temperature: float | None = 0.0,
) -> dict[str, Any]:
    """块压缩测试：强制把 N 章压成约一半，暴露可删章与冗余 beat。"""
    total = len(outline)
    start = max(1, int(start))
    end = min(total, int(end))
    if start >= end:
        raise ValueError(f"章节范围无效：{start}-{end}")
    size = end - start + 1
    target = int(target or max(1, (size + 1) // 2))
    prompt = build_compression_prompt(title, outline, start, end, target)
    raw = provider.chat(COMPRESSION_SYSTEM, prompt, temperature=temperature)
    parsed = parse_compression_reply(raw, start, end)
    usage = getattr(provider, "last_usage", None)
    usage = usage if isinstance(usage, dict) else {}
    kept = [row["chapter"] for row in parsed["keep"]]
    keeps_target = len(kept) == target
    return {
        "range": [start, end],
        "target": target,
        "keep": kept,
        "drop": parsed["drop"],
        "absorbs": {
            row["chapter"]: row["absorbs"] for row in parsed["keep"]
            if row["absorbs"]
        },
        "keeps_target": keeps_target,
        "summary_before": parsed["summary_before"],
        "summary_after": parsed["summary_after"],
        "calls": 1,
        "total_tokens": int(usage.get("total_tokens") or 0),
        "model": str(getattr(provider, "model", "") or ""),
    }


SCORE_SYSTEM = (
    "你是网文主编，只做“章节不可替代性评分”。分数必须有区分度，"
    "不许全部同分。只输出 JSON，不要解释、不要 Markdown。"
)


def build_score_prompt(
    title: str,
    outline: list[str],
    start: int,
    end: int,
    *,
    max_chars: int = 220,
    profile: dict | None = None,
) -> str:
    """拼逐章评分提示词；用分数代替“必须压成 N 章”，避免机械配对。"""
    lines = [
        f"第{chapter}章：{_summary(outline, chapter)[:max_chars]}"
        for chapter in range(start, end + 1)
    ]
    focus = (profile or {}).get("score_focus") or "新信息、决定与关系/状态变化"
    return "\n".join([
        f"《{title}》第 {start}–{end} 章，逐章判断“删掉这一章会损失什么”。",
        "",
        "评分标准：",
        "5 = 删掉会丢关键转折、新信息或关系变化，后文无法承接；",
        "4 = 有明确新信息，但可以并入相邻一章；",
        "3 = 有新信息，但主要是确认/复述前文已知内容；",
        "2 = 主要写反应、解释、群内讨论，可并入相邻章；",
        "1 = 删掉基本不影响理解。",
        "",
        f"本类型重点：{focus}",
        "",
        "要求：",
        "1. 必须真的拉开分差：至少 2 章不高于 2 分，至少 1 章不低于 4 分。",
        "2. 每章 loss 必须写“删掉会丢的具体信息/决定/关系变化”，"
        "写不出具体东西就给 1–2 分。",
        "3. 2 分及以下的章，必须给出 merge_into（并入哪一章）。",
        "4. 不要按奇偶或顺序机械配对；只在内容确实重复时合并。",
        "",
        "输出 JSON：",
        '{"chapters":[{"chapter":812,"score":3,'
        '"loss":"删掉会丢掉孩子名字被改写三次这条线索",'
        '"merge_into":null}],"summary":"本块一句话"}',
        "",
        "章纲：",
        *lines,
    ])


def parse_score_reply(raw: str, start: int, end: int) -> list[dict[str, Any]]:
    """解析评分回执；越界、分数非法、缺 loss 的条目丢弃。"""
    payload = _parse_json_object(raw)
    rows = payload.get("chapters")
    if not isinstance(rows, list):
        raise ValueError("回执缺少 chapters 数组")
    scored: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        try:
            chapter = int(item.get("chapter"))
            score = int(item.get("score"))
        except (TypeError, ValueError):
            continue
        if chapter < start or chapter > end or chapter in seen:
            continue
        if score < 1 or score > 5:
            continue
        loss = str(item.get("loss") or "").strip()
        if not loss:
            continue
        merge_into = item.get("merge_into")
        try:
            merge_into = int(merge_into) if merge_into is not None else None
        except (TypeError, ValueError):
            merge_into = None
        if merge_into is not None and (
            merge_into < start - 1 or merge_into > end + 1
            or merge_into == chapter
        ):
            merge_into = None
        seen.add(chapter)
        scored.append({
            "chapter": chapter,
            "score": score,
            "loss": loss,
            "merge_into": merge_into,
        })
    scored.sort(key=lambda row: row["chapter"])
    return scored


def score_block(
    provider,
    title: str,
    outline: list[str],
    start: int,
    end: int,
    *,
    temperature: float | None = 0.0,
    profile: dict | None = None,
) -> dict[str, Any]:
    """逐章不可替代性评分；低分章即结构型冗余的候选。"""
    total = len(outline)
    start = max(1, int(start))
    end = min(total, int(end))
    if start > end:
        raise ValueError(f"章节范围无效：{start}-{end}")
    prompt = build_score_prompt(title, outline, start, end, profile=profile)
    raw = provider.chat(SCORE_SYSTEM, prompt, temperature=temperature)
    scored = parse_score_reply(raw, start, end)
    usage = getattr(provider, "last_usage", None)
    usage = usage if isinstance(usage, dict) else {}
    return {
        "range": [start, end],
        "scores": scored,
        "weak": [
            row["chapter"] for row in scored if row["score"] <= 2
        ],
        "missing": [
            chapter for chapter in range(start, end + 1)
            if chapter not in {row["chapter"] for row in scored}
        ],
        "calls": 1,
        "total_tokens": int(usage.get("total_tokens") or 0),
        "model": str(getattr(provider, "model", "") or ""),
    }
