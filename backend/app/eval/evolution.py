# -*- coding: utf-8 -*-
"""自进化编排：整本书 → 模式 → 候选 Lens → 成对验证 → 门禁 → 注册表。

这是“模型自己发现该看什么”的最小闭环：
- 发现：Pattern Miner / Lens Discovery
- 验证：高信号章 vs 低信号章成对判断
- 准入：LensGate（判别力、覆盖、冗余、活跃上限）
- 记忆：LensRegistry
"""
from __future__ import annotations

from typing import Callable

from app.eval.analyzer import (
    Chapter,
    book_stats,
    select_key_chapters,
    split_chapters,
)
from app.eval.lens_discovery import discover_lenses, verify_lens
from app.eval.lens_gate import LensGateConfig, evaluate_lens
from app.eval.lens_registry import LensRegistry
from app.eval.pattern_miner import mine_patterns
from app.eval.schemas import BookProfile, NarrativeLens


def _low_signal_chapters(
    chapters: list[Chapter],
    key_numbers: set[int],
    *,
    limit: int = 3,
) -> list[Chapter]:
    candidates = [
        item for item in chapters
        if item.number not in key_numbers and item.stats.get("chars", 0) > 300
    ]
    if not candidates:
        return []
    step = max(1, len(candidates) // limit)
    return candidates[::step][:limit]


def analyze_chapters(
    provider,
    chapters: list[Chapter],
    title: str,
    *,
    key_limit: int = 12,
    max_patterns: int = 20,
    max_lenses: int = 5,
    on_step: Callable[[str], None] | None = None,
) -> tuple[BookProfile, dict]:
    """对已经切好的章节跑「选章 → 挖模式 → 提镜头 → 成对验证」。"""
    stats = book_stats(chapters)
    keys = select_key_chapters(chapters, limit=key_limit)
    mined = mine_patterns(
        provider, keys,
        source_book=title,
        max_per_chapter=3,
        max_total=max_patterns,
        on_step=on_step,
    )
    if on_step is not None:
        on_step("归纳候选镜头")
    discovered = discover_lenses(
        provider,
        mined["patterns"],
        source_book=title,
        key_chapter_count=len(keys),
        max_lenses=max_lenses,
    )
    key_numbers = {item.number for item in keys}
    lows = _low_signal_chapters(chapters, key_numbers, limit=3)
    # 从全书分散取高信号章，而不是只测最前面 3 章——否则中后段的镜头
    # 永远没有机会被验证（真机：《青梅》第 204 章的镜头被判 0.0）。
    step = max(1, len(keys) // 3)
    highs = keys[::step][:3]
    pairs = [
        (high, low)
        for high, low in zip(highs, lows * max(1, len(highs)))
        if low is not None
    ][:3]

    lenses: list[NarrativeLens] = []
    verify_usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
    for lens in discovered.get("lenses", []):
        lenses.append(verify_lens(
            provider, lens, pairs, usage=verify_usage, on_step=on_step))

    usage = {
        "calls": mined.get("calls", 0) + discovered.get("calls", 0)
        + verify_usage["calls"],
        "prompt_tokens": mined.get("prompt_tokens", 0)
        + discovered.get("prompt_tokens", 0)
        + verify_usage["prompt_tokens"],
        "completion_tokens": mined.get("completion_tokens", 0)
        + discovered.get("completion_tokens", 0)
        + verify_usage["completion_tokens"],
    }
    profile = BookProfile(
        title=title,
        chapters=len(chapters),
        chars=sum(item.stats["chars"] for item in chapters),
        key_chapters=[item.number for item in keys],
        patterns=mined["patterns"],
        lenses=lenses,
        stats=stats,
        notes=[
            f"高信号章：{len(keys)}",
            f"低信号对照章：{len(lows)}",
            f"模式证据已做原文校验：是",
        ],
    )
    return profile, usage


def analyze_book(
    provider,
    text: str,
    title: str,
    *,
    key_limit: int = 12,
    max_patterns: int = 20,
    max_lenses: int = 5,
) -> tuple[BookProfile, dict]:
    chapters = split_chapters(text)
    return analyze_chapters(
        provider, chapters, title,
        key_limit=key_limit,
        max_patterns=max_patterns,
        max_lenses=max_lenses,
    )


def evolve_book(
    provider,
    text: str,
    title: str,
    registry: LensRegistry,
    *,
    approve: bool = False,
    key_limit: int = 12,
    max_patterns: int = 20,
    max_lenses: int = 5,
    gate_config: LensGateConfig | None = None,
) -> dict:
    registry.load()
    profile, usage = analyze_book(
        provider, text, title,
        key_limit=key_limit,
        max_patterns=max_patterns,
        max_lenses=max_lenses,
    )
    gate_config = gate_config or LensGateConfig()
    adopted: list[str] = []
    candidates: list[str] = []
    rejected: list[dict] = []

    for lens in profile.lenses:
        result = evaluate_lens(
            lens, registry.lenses, config=gate_config)
        if not result["ok"]:
            lens.status = "rejected"
            lens.rejection_reasons = list(result["reasons"])
            registry.upsert_lens(lens)
            rejected.append({"name": lens.name, "reasons": result["reasons"]})
            continue
        lens.status = "active" if approve else "candidate"
        registry.upsert_lens(lens)
        if approve:
            adopted.append(lens.name)
        else:
            candidates.append(lens.name)

    for pattern in profile.patterns:
        registry.upsert_pattern(pattern)

    registry.save()
    return {
        "title": title,
        "stats": profile.stats,
        "key_chapters": profile.key_chapters,
        "patterns": len(profile.patterns),
        "lenses": [item.to_dict() for item in profile.lenses],
        "adopted": adopted,
        "candidates": candidates,
        "rejected": rejected,
        "usage": usage,
    }


def adopt_profile(
    profile: BookProfile,
    registry: LensRegistry,
    *,
    approve: bool = False,
    gate_config: LensGateConfig | None = None,
) -> dict:
    """把已生成的 BookProfile 走同一套门禁写入 Registry。"""
    registry.load()
    gate_config = gate_config or LensGateConfig()
    adopted: list[str] = []
    candidates: list[str] = []
    rejected: list[dict] = []
    for lens in profile.lenses:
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
    for pattern in profile.patterns:
        registry.upsert_pattern(pattern)
    registry.save()
    return {
        "title": profile.title,
        "patterns": len(profile.patterns),
        "adopted": adopted,
        "candidates": candidates,
        "rejected": rejected,
    }


def render_profile_markdown(profile: BookProfile) -> str:
    lines = [
        f"# {profile.title}｜自适应叙事分析",
        "",
    ]
    if profile.chapters:
        lines += [
            f"- 章节：{profile.chapters}",
            f"- 字数：{profile.chars}",
        ]
    if profile.key_chapters:
        lines.append(f"- 高信号章：{profile.key_chapters}")
    if profile.stats:
        lines.append(f"- 统计：{profile.stats}")
    lines += [
        "",
        "## 模式卡",
        "",
    ]
    for pattern in profile.patterns:
        lines += [
            f"### {pattern.name}",
            f"- 功能：{pattern.function}",
            f"- 埋线：{'；'.join(pattern.setup_signals) or '—'}",
            f"- 推进：{'；'.join(pattern.escalation_signals) or '—'}",
            f"- 回收：{'；'.join(pattern.payoff_signals) or '—'}",
            f"- 证据：{'；'.join(f'第{e.chapter}章「{e.quote[:40]}」' for e in pattern.evidence[:2]) or '—'}",
            f"- 反例：{'；'.join(pattern.counterexamples) or '—'}",
            "",
        ]
    lines += ["## 候选镜头", ""]
    for lens in profile.lenses:
        lines += [
            f"### {lens.name}（{lens.meta_level}）",
            f"- 状态：{lens.status}",
            f"- 问题：{lens.question}",
            f"- 信号：{'；'.join(lens.signals) or '—'}",
            f"- 判别力：{lens.win_rate}；覆盖：{lens.coverage}",
        ]
        if lens.book_win_rates:
            rates = "；".join(
                f"{book}={rate}" for book, rate in lens.book_win_rates.items())
            lines.append(f"- 各书判别力：{rates}")
        if lens.source_books:
            lines.append(f"- 支持书：{'、'.join(lens.source_books)}")
        if lens.rejection_reasons:
            lines.append(f"- 拒绝原因：{'；'.join(lens.rejection_reasons)}")
        lines += [
            f"- 理由：{lens.rationale}",
            "",
        ]
    if profile.notes:
        lines += ["## 备注", "", *[f"- {note}" for note in profile.notes], ""]
    return "\n".join(lines)
