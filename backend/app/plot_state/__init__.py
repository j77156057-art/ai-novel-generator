# -*- coding: utf-8 -*-
"""剧情状态引擎：分类、审计、校验与生成契约。

边界：只做纯计算，不读数据库、不调模型；DB/CLI 在 `tools/plot_state`。
"""
from __future__ import annotations

from app.plot_state.audit import (
    audit_blocks,
    audit_chapters,
    audit_events,
    audit_outline,
    find_procedural_runs,
    validate_chapters,
    validate_text,
)
from app.plot_state.contract import REFERENCE_TARGETS, STATE_CONTRACT, state_contract
from app.plot_state.lexicon import CATEGORY_KEYWORDS, classify_categories
from app.plot_state.novelty import (
    audit_arc_coverage,
    audit_pacing,
    char_bigrams,
    find_repetitions,
    jaccard,
)
from app.plot_state.schemas import (
    CATEGORY_LABELS,
    CORE_CATEGORIES,
    PROCEDURAL_CATEGORIES,
    STATE_CATEGORIES,
    ChapterState,
    PlotStateReport,
)

__all__ = [
    "CATEGORY_KEYWORDS",
    "CATEGORY_LABELS",
    "CORE_CATEGORIES",
    "PROCEDURAL_CATEGORIES",
    "REFERENCE_TARGETS",
    "STATE_CATEGORIES",
    "STATE_CONTRACT",
    "ChapterState",
    "PlotStateReport",
    "audit_blocks",
    "audit_chapters",
    "audit_events",
    "audit_outline",
    "audit_arc_coverage",
    "audit_pacing",
    "char_bigrams",
    "classify_categories",
    "find_procedural_runs",
    "find_repetitions",
    "jaccard",
    "state_contract",
    "validate_chapters",
    "validate_text",
]
