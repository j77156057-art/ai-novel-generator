# -*- coding: utf-8 -*-
"""从模式中提出候选 Lens，并用“高信号章 vs 低信号章”的成对判断验证。

Lens 是观察角度，不是维度；必须能区分“更能体现它的章”和“不能体现它的章”。
"""
from __future__ import annotations

import json
import re
from typing import Callable

from app.eval.analyzer import Chapter
from app.eval.schemas import META_LEVELS, Evidence, NarrativeLens, NarrativePattern


def _parse_json(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start <= -1 or end <= start:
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


def build_lens_prompt(
    patterns: list[NarrativePattern],
    existing_lenses: list[str],
    *,
    max_lenses: int = 5,
) -> tuple[str, str]:
    existing = "、".join(existing_lenses[:40]) or "（暂无）"
    pattern_rows = [
        {
            "name": item.name,
            "function": item.function,
            "setup": item.setup_signals[:3],
            "payoff": item.payoff_signals[:3],
            "evidence": [f"第{e.chapter}章：{e.quote[:40]}" for e in item.evidence[:2]],
        }
        for item in patterns[:20]
    ]
    system = (
        "你是一位叙事学研究者。下面是从一本书里挖出的写作模式。\n"
        "请从这些模式中归纳出**可迁移的观察角度（Lens）**，而不是新的维度清单。\n\n"
        "Lens 必须是一个“问题”，例如：\n"
        "- 信息不对称：这一章谁知道了什么、谁还不知道？\n"
        "- 债与承诺：这一章谁欠谁、谁答应过什么？\n"
        "- 物件回流：哪个物件被重复、变奏、最后原样返回？\n\n"
        "要求：\n"
        f"1. meta_level 必须是：{', '.join(META_LEVELS)} 之一。\n"
        "2. 必须说明现有镜头为什么覆盖不到它。\n"
        "3. 必须给至少 2 条可观察信号。\n"
        "4. 必须给至少 1 个例子和 1 个反例。\n"
        "5. 必须用 patterns 字段注明它由上面哪些模式归纳而来，"
        "名称必须与给定模式完全一致（至少 1 条）。\n"
        f"6. 最多 {max_lenses} 条，宁缺毋滥。\n"
        "7. 不要提出“人物描写”“情绪表达”这种泛维度；要提具体、可判断的问题。\n\n"
        "输出 JSON：\n"
        '{"lenses":[{"name":"","meta_level":"information","question":"",'
        '"signals":[""],"examples":[""],"counterexamples":[""],'
        '"rationale":"","patterns":[""]}]}'
    )
    user = (
        f"已有镜头（不要重复）：{existing}\n\n"
        f"模式：\n{json.dumps(pattern_rows, ensure_ascii=False, indent=1)}\n\n"
        "请输出候选镜头 JSON。"
    )
    return system, user


def parse_lenses(
    raw: dict,
    *,
    patterns: list[NarrativePattern],
    source_book: str = "",
    key_chapter_count: int = 1,
    max_lenses: int = 5,
) -> list[NarrativeLens]:
    rows = raw.get("lenses")
    if not isinstance(rows, list):
        return []
    by_name = {pattern.name: pattern for pattern in patterns}
    out: list[NarrativeLens] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        question = str(row.get("question") or "").strip()
        meta_level = str(row.get("meta_level") or "").strip()
        signals = [str(x).strip() for x in (row.get("signals") or []) if str(x).strip()]
        if not name or not question or not signals:
            continue
        if meta_level not in META_LEVELS:
            continue
        # 证据只取这条镜头自己声明的模式，避免所有镜头共用第一批证据。
        cited = [
            str(x).strip() for x in (row.get("patterns") or []) if str(x).strip()
        ]
        matched = [by_name[item] for item in cited if item in by_name]
        if not matched:
            continue
        evidence = [
            evidence for pattern in matched for evidence in pattern.evidence
        ][:3]
        if not evidence:
            continue
        chapters = {item.chapter for item in evidence}
        coverage = min(1.0, len(chapters) / max(1, key_chapter_count))
        out.append(NarrativeLens(
            name=name,
            meta_level=meta_level,
            question=question,
            signals=signals,
            examples=[str(x) for x in (row.get("examples") or [])],
            counterexamples=[str(x) for x in (row.get("counterexamples") or [])],
            rationale=str(row.get("rationale") or ""),
            evidence=evidence,
            source_book=source_book,
            coverage=round(coverage, 3),
        ))
        if len(out) >= max_lenses:
            break
    return out


def build_verification_prompt(
    lens: NarrativeLens,
    chapter_a: Chapter,
    chapter_b: Chapter,
) -> tuple[str, str]:
    system = (
        "你是一位严格的小说编辑。下面有一个观察镜头，以及两段章节。\n"
        "请判断：哪一段**更能体现**这个镜头？\n"
        "只判断镜头是否被文本体现，不判断哪段写得更好。\n"
        '输出 JSON：{"winner":"A|B|差不多","reason":""}'
    )
    user = (
        f"镜头：{lens.name}\n"
        f"它要回答的问题：{lens.question}\n"
        f"可观察信号：{'、'.join(lens.signals)}\n\n"
        f"【A】第{chapter_a.number}章 {chapter_a.title}\n"
        f"{chapter_a.text[:2200]}\n\n"
        f"【B】第{chapter_b.number}章 {chapter_b.title}\n"
        f"{chapter_b.text[:2200]}\n\n"
        "请输出 JSON。"
    )
    return system, user


def verify_lens(
    provider,
    lens: NarrativeLens,
    pairs: list[tuple[Chapter, Chapter]],
    *,
    usage: dict | None = None,
    on_step: Callable[[str], None] | None = None,
) -> NarrativeLens:
    """pairs 是 (高信号章, 低信号章)；期望模型选 A。"""
    usage = usage if usage is not None else {
        "calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
    wins = 0
    for index, (high, low) in enumerate(pairs, start=1):
        if on_step is not None:
            on_step(f"验证镜头：{lens.name}（{index}/{len(pairs)}）")
        system, user = build_verification_prompt(lens, high, low)
        try:
            payload = _chat_json(provider, system, user, usage)
        except Exception:  # noqa: BLE001
            continue
        if str(payload.get("winner") or "").strip().upper() == "A":
            wins += 1
    lens.win_rate = round(wins / max(1, len(pairs)), 3)
    lens.confidence = lens.win_rate
    return lens


def discover_lenses(
    provider,
    patterns: list[NarrativePattern],
    *,
    existing_lenses: list[str] | None = None,
    source_book: str = "",
    key_chapter_count: int = 1,
    max_lenses: int = 5,
) -> dict:
    usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
    system, user = build_lens_prompt(
        patterns, [str(x) for x in (existing_lenses or [])],
        max_lenses=max_lenses)
    try:
        payload = _chat_json(provider, system, user, usage)
    except Exception as exc:  # noqa: BLE001
        return {"lenses": [], "error": f"{type(exc).__name__}: {exc}", **usage}
    return {
        "lenses": parse_lenses(
            payload,
            patterns=patterns,
            source_book=source_book,
            key_chapter_count=key_chapter_count,
            max_lenses=max_lenses,
        ),
        **usage,
    }
