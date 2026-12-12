# -*- coding: utf-8 -*-
"""从高信号章节里挖“可复用写作模式”，并做原文证据校验。

模式不是维度：它回答“这篇用了什么写法解决了什么问题”，
必须带 setup / escalation / payoff 和原文证据。
"""
from __future__ import annotations

import json
import re
from typing import Callable

from app.eval.analyzer import Chapter
from app.eval.schemas import Evidence, NarrativePattern

MIN_QUOTE = 10
MAX_QUOTE = 80


def _parse_json(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON 对象")
    return json.loads(text[start:end + 1])


def _chat_json(provider, system: str, user: str, usage: dict) -> dict:
    raw = provider.chat(system, user)
    last = getattr(provider, "last_usage", None)
    if isinstance(last, dict):
        usage["prompt_tokens"] += int(last.get("prompt_tokens") or 0)
        usage["completion_tokens"] += int(last.get("completion_tokens") or 0)
    usage["calls"] += 1
    return _parse_json(str(raw or ""))


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def build_pattern_prompt(
    chapter_text: str,
    chapter_label: str,
    existing_names: list[str],
    *,
    max_patterns: int = 3,
) -> tuple[str, str]:
    existing = "、".join(existing_names[:40]) or "（暂无）"
    system = (
        "你是一位资深中文小说编辑，专精叙事手法分析。\n\n"
        "任务：从给定章节中找出**可复用的写作模式**，不是剧情内容。\n"
        "每条模式必须回答：它解决了什么写作问题？怎么设置？怎么升级？怎么回收？\n\n"
        "要求：\n"
        "1. 模式名 2–10 字，不能与已有模式重复。\n"
        "2. 必须给出 setup_signals（首次出现/埋线）、escalation_signals（中间推进/变奏）、"
        "payoff_signals（回收/引爆）各至少 1 条。\n"
        "3. 必须给 1–2 句原文证据，逐字连续 10–60 字，不能拼接、不能省略。\n"
        "4. 必须给至少 1 条反例（如果写法用错会怎样）。\n"
        "5. 宁缺毋滥：没有真正可复用的模式就返回空数组。\n"
        f"6. 最多 {max_patterns} 条。\n\n"
        "输出 JSON：\n"
        '{"patterns":[{"name":"","function":"","setup_signals":[""],'
        '"escalation_signals":[""],"payoff_signals":[""],"examples":[""],'
        '"counterexamples":[""],"evidence":[""]}]}'
    )
    user = (
        f"已有模式（不要重复）：{existing}\n\n"
        f"章节：{chapter_label}\n\n{chapter_text[:6000]}\n\n"
        "请按上述 JSON 输出；没有就返回 {\"patterns\": []}。"
    )
    return system, user


def parse_patterns(
    raw: dict,
    *,
    chapter: Chapter,
    source_book: str = "",
    max_patterns: int = 3,
) -> list[NarrativePattern]:
    rows = raw.get("patterns")
    if not isinstance(rows, list):
        return []
    body = _norm(chapter.text)
    out: list[NarrativePattern] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        function = str(row.get("function") or "").strip()
        if not name or not function or len(name) > 16:
            continue
        evidence_rows = row.get("evidence")
        if isinstance(evidence_rows, str):
            evidence_rows = [evidence_rows]
        quotes: list[str] = []
        for quote in evidence_rows or []:
            quote = str(quote or "").strip()
            if not (MIN_QUOTE <= len(quote) <= MAX_QUOTE):
                continue
            if _norm(quote) not in body:
                continue
            quotes.append(quote)
        if not quotes:
            continue
        out.append(NarrativePattern(
            name=name,
            function=function,
            setup_signals=[str(x) for x in (row.get("setup_signals") or [])],
            escalation_signals=[
                str(x) for x in (row.get("escalation_signals") or [])],
            payoff_signals=[str(x) for x in (row.get("payoff_signals") or [])],
            examples=[str(x) for x in (row.get("examples") or [])],
            counterexamples=[
                str(x) for x in (row.get("counterexamples") or [])],
            evidence=[
                Evidence(chapter=chapter.number, quote=quote)
                for quote in quotes
            ],
            source_book=source_book,
        ))
        if len(out) >= max_patterns:
            break
    return out


def mine_patterns(
    provider,
    chapters: list[Chapter],
    *,
    source_book: str = "",
    existing_names: list[str] | None = None,
    max_per_chapter: int = 3,
    max_total: int = 20,
    on_step: Callable[[str], None] | None = None,
) -> dict:
    """逐章挖模式；同名合并证据。返回 patterns + 调用统计。

    `on_step` 只用于平台后台任务上报心跳（stage 人话文本），不改变提炼结果。
    """
    usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
    by_name: dict[str, NarrativePattern] = {}
    existing = [str(x) for x in (existing_names or [])]
    for index, chapter in enumerate(chapters, start=1):
        if on_step is not None:
            on_step(f"挖模式：第 {index}/{len(chapters)} 章")
        system, user = build_pattern_prompt(
            chapter.text,
            f"第{chapter.number}章 {chapter.title}",
            existing + list(by_name.keys()),
            max_patterns=max_per_chapter,
        )
        try:
            payload = _chat_json(provider, system, user, usage)
        except Exception:  # noqa: BLE001 —— 单章失败不拖垮整本
            continue
        for pattern in parse_patterns(
            payload,
            chapter=chapter,
            source_book=source_book,
            max_patterns=max_per_chapter,
        ):
            key = _norm(pattern.name)
            if key in by_name:
                by_name[key].evidence.extend(pattern.evidence)
                continue
            by_name[key] = pattern
            if len(by_name) >= max_total:
                break
        if len(by_name) >= max_total:
            break
    return {"patterns": list(by_name.values()), **usage}
