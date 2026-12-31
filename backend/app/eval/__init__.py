# -*- coding: utf-8 -*-
"""自适应叙事评估：Lens / Pattern 的发现、验证、注册与书级分析。"""
from app.eval.analyzer import (
    Chapter,
    book_stats,
    read_text,
    select_key_chapters,
    split_chapters,
)
from app.eval.lens_discovery import discover_lenses, verify_lens
from app.eval.lens_gate import LensGateConfig, evaluate_lens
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
    "META_LEVELS",
    "NarrativeLens",
    "NarrativePattern",
    "book_stats",
    "discover_lenses",
    "evaluate_lens",
    "mine_patterns",
    "read_text",
    "select_key_chapters",
    "split_chapters",
    "verify_lens",
]
