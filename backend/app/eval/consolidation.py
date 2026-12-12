# -*- coding: utf-8 -*-
"""跨书镜头归纳：把多本书里重复出现的模式，压成少数可迁移的观察镜头。

单书归纳出来的常常是“这本书的写法”（遗信、纸猪头、共享单车），
只有跨书重复出现的才配叫镜头（物件回流、公共舆论、时间刻度）。

流程：
    多本 BookProfile -> 跨书归纳 -> 逐书成对验证 -> 门禁 -> Registry

与单书 `evolution.analyze_book` 的区别：
- 归纳的输入是**多本书的模式**，并要求每条镜头至少被两本书支持；
- 验证在**每本书**上分别做，取各书判别力的平均值；
- coverage 表示“在几本书上有效”，不是“覆盖几章”。
"""
from __future__ import annotations

import json
import re

from app.eval.analyzer import Chapter
from app.eval.lens_discovery import build_verification_prompt
from app.eval.lens_gate import LensGateConfig, evaluate_lens
from app.eval.lens_registry import LensRegistry
from app.eval.schemas import (
    META_LEVELS,
    BookProfile,
    Evidence,
    NarrativeLens,
)

MIN_BOOKS = 2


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


def build_consolidation_prompt(
    profiles: list[BookProfile],
    existing_lenses: list[str],
    *,
    max_lenses: int = 3,
) -> tuple[str, str]:
    existing = "、".join(existing_lenses[:40]) or "（暂无）"
    books = []
    for profile in profiles:
        books.append({
            "book": profile.title,
            "patterns": [
                {
                    "name": pattern.name,
                    "function": pattern.function[:120],
                    "evidence": (
                        f"第{pattern.evidence[0].chapter}章"
                        f"「{pattern.evidence[0].quote[:30]}」"
                        if pattern.evidence else ""
                    ),
                }
                for pattern in profile.patterns[:20]
            ],
        })
    system = (
        "你是一位叙事学研究者。下面是多本书各自挖出的写作模式。\n"
        "请归纳**跨书可迁移的观察镜头（Lens）**——不是某一本书的剧情装置。\n\n"
        "硬要求：\n"
        f"1. 每条镜头必须由**至少 {MIN_BOOKS} 本书**的模式支持，并在 support 里"
        "逐条列出书名与模式名；名称必须与给定数据完全一致。\n"
        "2. 镜头必须是一个可判断的问题，能用来问任意一章；"
        "不要提“遗信”“纸猪头”这种单书道具。\n"
        f"3. meta_level 必须是：{', '.join(META_LEVELS)} 之一。\n"
        "4. 必须给至少 2 条可观察信号、1 个例子、1 个反例。\n"
        "5. 说明它与已有镜头/单书模式的区别。\n"
        f"6. 最多 {max_lenses} 条，宁缺毋滥。\n\n"
        "输出 JSON：\n"
        '{"lenses":[{"name":"","meta_level":"structure","question":"",'
        '"signals":[""],"examples":[""],"counterexamples":[""],'
        '"rationale":"","support":[{"book":"","patterns":[""]}]}]}'
    )
    user = (
        f"已有镜头（不要重复）：{existing}\n\n"
        f"各书模式：\n{json.dumps(books, ensure_ascii=False, indent=1)}\n\n"
        "请输出跨书镜头 JSON。"
    )
    return system, user


def parse_consolidated(
    payload: dict,
    profiles: list[BookProfile],
    *,
    max_lenses: int = 3,
) -> list[NarrativeLens]:
    """校验“至少两本书支持”；书名/模式名必须能对上，否则丢弃。"""
    rows = payload.get("lenses")
    if not isinstance(rows, list):
        return []
    by_book = {
        profile.title: {pattern.name: pattern for pattern in profile.patterns}
        for profile in profiles
    }
    out: list[NarrativeLens] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        question = str(row.get("question") or "").strip()
        meta_level = str(row.get("meta_level") or "").strip()
        signals = [
            str(x).strip() for x in (row.get("signals") or []) if str(x).strip()
        ]
        if not name or not question or not signals:
            continue
        if meta_level not in META_LEVELS:
            continue

        supported_books: list[str] = []
        matched = []
        for item in row.get("support") or []:
            if not isinstance(item, dict):
                continue
            book = str(item.get("book") or "").strip()
            if book not in by_book:
                continue
            names = [
                str(x).strip() for x in (item.get("patterns") or [])
                if str(x).strip()
            ]
            hits = [by_book[book][x] for x in names if x in by_book[book]]
            if not hits:
                continue
            supported_books.append(book)
            matched.extend(hits)
        supported_books = list(dict.fromkeys(supported_books))
        if len(supported_books) < MIN_BOOKS:
            continue

        evidence: list[Evidence] = []
        for pattern in matched:
            for item in pattern.evidence[:1]:
                evidence.append(Evidence(
                    chapter=item.chapter,
                    quote=item.quote,
                    note=pattern.source_book,
                ))
        if not evidence:
            continue

        out.append(NarrativeLens(
            name=name,
            meta_level=meta_level,
            question=question,
            signals=signals,
            examples=[str(x) for x in (row.get("examples") or [])],
            counterexamples=[
                str(x) for x in (row.get("counterexamples") or [])
            ],
            rationale=str(row.get("rationale") or ""),
            evidence=evidence[:6],
            source_book="跨书：" + "、".join(supported_books),
            source_books=supported_books,
            # 归纳阶段的覆盖 = 支持书数 / 总书数；验证后会改成“有效书数”。
            coverage=round(len(supported_books) / max(1, len(profiles)), 3),
        ))
        if len(out) >= max_lenses:
            break
    return out


def _pairs_for_book(
    chapters: list[Chapter],
    key_numbers: list[int],
    *,
    limit: int = 3,
) -> list[tuple[Chapter, Chapter]]:
    by_number = {item.number: item for item in chapters}
    keys = [by_number[x] for x in key_numbers if x in by_number]
    if not keys:
        return []
    step = max(1, len(keys) // limit)
    highs = keys[::step][:limit]
    key_set = set(key_numbers)
    lows = [
        item for item in chapters
        if item.number not in key_set and item.stats.get("chars", 0) > 300
    ]
    if not lows:
        return []
    low_step = max(1, len(lows) // len(highs))
    lows = lows[::low_step][:len(highs)]
    return list(zip(highs, lows))


def verify_across_books(
    provider,
    lens: NarrativeLens,
    books: dict[str, tuple[list[Chapter], list[int]]],
    *,
    per_book: int = 3,
    usage: dict | None = None,
) -> NarrativeLens:
    """逐书做“高信号章 vs 低信号章”成对验证，记录每本书的判别力。"""
    usage = usage if usage is not None else {
        "calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
    rates: dict[str, float] = {}
    for title, (chapters, key_numbers) in books.items():
        pairs = _pairs_for_book(chapters, key_numbers, limit=per_book)
        if not pairs:
            continue
        wins = 0
        for high, low in pairs:
            system, user = build_verification_prompt(lens, high, low)
            try:
                payload = _chat_json(provider, system, user, usage)
            except Exception:  # noqa: BLE001 —— 单次失败按未命中计
                continue
            if str(payload.get("winner") or "").strip().upper() == "A":
                wins += 1
        rates[title] = round(wins / len(pairs), 3)
    lens.book_win_rates = rates
    if rates:
        lens.win_rate = round(sum(rates.values()) / len(rates), 3)
        lens.coverage = round(
            sum(1 for rate in rates.values() if rate >= 0.5) / len(rates), 3)
        # 保守置信度：取最差的一本，避免被一本高分拉高。
        lens.confidence = min(rates.values())
    return lens


def consolidate(
    provider,
    profiles: list[BookProfile],
    books: dict[str, tuple[list[Chapter], list[int]]],
    registry: LensRegistry,
    *,
    approve: bool = False,
    max_lenses: int = 3,
    per_book: int = 3,
    gate_config: LensGateConfig | None = None,
) -> dict:
    """跨书归纳 -> 逐书验证 -> 门禁 -> Registry。"""
    registry.load()
    gate_config = gate_config or LensGateConfig()
    usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}

    system, user = build_consolidation_prompt(
        profiles, [item.name for item in registry.lenses],
        max_lenses=max_lenses,
    )
    try:
        payload = _chat_json(provider, system, user, usage)
    except Exception as exc:  # noqa: BLE001
        return {
            "error": f"{type(exc).__name__}: {exc}",
            "adopted": [], "candidates": [], "rejected": [], "usage": usage,
        }

    lenses = parse_consolidated(payload, profiles, max_lenses=max_lenses)
    for lens in lenses:
        verify_across_books(
            provider, lens, books, per_book=per_book, usage=usage)

    adopted: list[str] = []
    candidates: list[str] = []
    rejected: list[dict] = []
    for lens in lenses:
        result = evaluate_lens(lens, registry.lenses, config=gate_config)
        if not result["ok"]:
            lens.status = "rejected"
            lens.rejection_reasons = list(result["reasons"])
            registry.upsert_lens(lens)
            rejected.append({"name": lens.name, "reasons": result["reasons"]})
            continue
        lens.status = "active" if approve else "candidate"
        registry.upsert_lens(lens)
        (adopted if approve else candidates).append(lens.name)

    for profile in profiles:
        for pattern in profile.patterns:
            registry.upsert_pattern(pattern)
    registry.save()
    return {
        "adopted": adopted,
        "candidates": candidates,
        "rejected": rejected,
        "lenses": lenses,
        "usage": usage,
    }
