# -*- coding: utf-8 -*-
"""自适应叙事评估：Lens / Pattern 的发现、验证、注册与书级分析。"""
from app.eval.analyzer import (
    Chapter,
    book_stats,
    read_text,
    select_key_chapters,
    split_chapters,
)
from app.eval.consolidation import (
    build_consolidation_prompt,
    consolidate,
    parse_consolidated,
    verify_across_books,
)
from app.eval.evolution import (
    adopt_profile,
    analyze_book,
    evolve_book,
    render_profile_markdown,
)
from app.eval.lens_discovery import discover_lenses, verify_lens
from app.eval.lens_gate import LensGateConfig, evaluate_lens
from app.eval.lens_registry import LensRegistry
from app.eval.pattern_miner import mine_patterns
from app.eval.schemas import (
    BookProfile,
    Evidence,
    META_LEVELS,
    NarrativeLens,
    NarrativePattern,
)

__all__ = [
    "BookProfile",
    "Chapter",
    "Evidence",
    "LensGateConfig",
    "LensRegistry",
    "META_LEVELS",
    "NarrativeLens",
    "NarrativePattern",
    "adopt_profile",
    "analyze_book",
    "book_stats",
    "build_consolidation_prompt",
    "consolidate",
    "discover_lenses",
    "evaluate_lens",
    "evolve_book",
    "mine_patterns",
    "parse_consolidated",
    "read_text",
    "render_profile_markdown",
    "select_key_chapters",
    "split_chapters",
    "verify_across_books",
    "verify_lens",
]
