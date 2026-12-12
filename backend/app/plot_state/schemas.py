# -*- coding: utf-8 -*-
"""剧情状态引擎的数据结构。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: 一章可以改变的状态维度。
STATE_CATEGORIES = (
    "goal", "relationship", "knowledge", "power",
    "resource", "death", "deadline", "location", "reversal",
)
#: 真正推动剧情的核心维度。
CORE_CATEGORIES = ("goal", "relationship", "knowledge", "power")
#: 只改变这些维度的章节视为“流程章”，不能连续堆叠。
PROCEDURAL_CATEGORIES = ("resource", "deadline", "location")

CATEGORY_LABELS = {
    "goal": "目标/计划",
    "relationship": "关系",
    "knowledge": "知识/真相",
    "power": "力量/权力",
    "resource": "资源",
    "death": "生死/冲突",
    "deadline": "期限",
    "location": "地点/世界",
    "reversal": "反转",
}


@dataclass
class ChapterState:
    chapter: int
    text: str
    categories: list[str] = field(default_factory=list)

    @property
    def core_categories(self) -> list[str]:
        return [item for item in self.categories if item in CORE_CATEGORIES]

    @property
    def procedural_only(self) -> bool:
        return bool(self.categories) and all(
            item in PROCEDURAL_CATEGORIES for item in self.categories
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter": self.chapter,
            "text": self.text,
            "categories": list(self.categories),
            "core_categories": self.core_categories,
            "procedural_only": self.procedural_only,
        }


@dataclass
class PlotStateReport:
    total: int
    avg_categories: float
    avg_core_categories: float
    zero: int
    ge3: int
    core: int
    procedural_only: int
    rates: dict[str, int]
    chapters: list[ChapterState] = field(default_factory=list)

    @property
    def zero_pct(self) -> float:
        return round(self.zero / self.total * 100, 1) if self.total else 0.0

    @property
    def ge3_pct(self) -> float:
        return round(self.ge3 / self.total * 100, 1) if self.total else 0.0

    @property
    def core_pct(self) -> float:
        return round(self.core / self.total * 100, 1) if self.total else 0.0

    @property
    def procedural_pct(self) -> float:
        return round(self.procedural_only / self.total * 100, 1) if self.total else 0.0

    def summary(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "avg_categories": self.avg_categories,
            "avg_core_categories": self.avg_core_categories,
            "zero": self.zero,
            "zero_pct": self.zero_pct,
            "ge3": self.ge3,
            "ge3_pct": self.ge3_pct,
            "core": self.core,
            "core_pct": self.core_pct,
            "procedural_only": self.procedural_only,
            "procedural_pct": self.procedural_pct,
            "rates": {
                CATEGORY_LABELS.get(key, key): value
                for key, value in self.rates.items()
            },
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.summary(),
            "chapters": [item.to_dict() for item in self.chapters],
        }
