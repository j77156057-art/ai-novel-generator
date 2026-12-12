# -*- coding: utf-8 -*-
"""自适应叙事评估的核心数据结构。

Lens 是“观察角度/假设”，Pattern 是“可复用的写作模式”；
两者都不是硬编码维度，均可版本化、验证、退休。
"""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

#: 稳定的元层：镜头必须挂在其中一个之下，避免无限新增顶层维度。
META_LEVELS = (
    "information",   # 谁知道了什么、谁不知道
    "emotion",       # 情感方向/强度
    "relationship",  # 关系阶段与微差
    "stakes",        # 代价、风险、债
    "voice",         # 人物声音/潜台词
    "structure",     # 场景/续场、节拍、伏笔回收
    "prose",         # 文笔、节奏、意象、留白
    "theme",         # 主题、自我、救赎
)

LENS_STATUS = ("candidate", "active", "retired", "rejected")
PATTERN_STATUS = ("candidate", "active", "retired")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(name: str) -> str:
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]


@dataclass
class Evidence:
    chapter: int
    quote: str
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, row: dict) -> "Evidence":
        return cls(
            chapter=int(row.get("chapter") or 0),
            quote=str(row.get("quote") or ""),
            note=str(row.get("note") or ""),
        )


@dataclass
class NarrativePattern:
    name: str
    function: str
    setup_signals: list[str] = field(default_factory=list)
    escalation_signals: list[str] = field(default_factory=list)
    payoff_signals: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    counterexamples: list[str] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    source_book: str = ""
    status: str = "candidate"
    confidence: float = 0.5
    id: str = ""
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def __post_init__(self) -> None:
        if not self.id:
            self.id = _id(self.name)
        if self.status not in PATTERN_STATUS:
            self.status = "candidate"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["evidence"] = [item.to_dict() for item in self.evidence]
        return data

    @classmethod
    def from_dict(cls, row: dict) -> "NarrativePattern":
        return cls(
            name=str(row.get("name") or ""),
            function=str(row.get("function") or ""),
            setup_signals=[str(x) for x in (row.get("setup_signals") or [])],
            escalation_signals=[str(x) for x in (row.get("escalation_signals") or [])],
            payoff_signals=[str(x) for x in (row.get("payoff_signals") or [])],
            examples=[str(x) for x in (row.get("examples") or [])],
            counterexamples=[str(x) for x in (row.get("counterexamples") or [])],
            evidence=[Evidence.from_dict(x) for x in (row.get("evidence") or [])],
            source_book=str(row.get("source_book") or ""),
            status=str(row.get("status") or "candidate"),
            confidence=float(row.get("confidence") or 0.5),
            id=str(row.get("id") or ""),
            created_at=str(row.get("created_at") or _now()),
            updated_at=str(row.get("updated_at") or _now()),
        )


@dataclass
class NarrativeLens:
    name: str
    meta_level: str
    question: str
    signals: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    counterexamples: list[str] = field(default_factory=list)
    rationale: str = ""
    evidence: list[Evidence] = field(default_factory=list)
    source_book: str = ""
    #: 跨书归纳时，支持这条镜头的书名（单书镜头为空）。
    source_books: list[str] = field(default_factory=list)
    #: 跨书验证时，每本书上的判别力（书名 -> win_rate）。
    book_win_rates: dict[str, float] = field(default_factory=dict)
    #: 门禁拒绝原因（仅 status=rejected 时有值），用于防止下一轮重复提出。
    rejection_reasons: list[str] = field(default_factory=list)
    status: str = "candidate"
    confidence: float = 0.5
    win_rate: float = 0.0
    coverage: float = 0.0
    redundancy: float = 0.0
    usage: int = 0
    id: str = ""
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def __post_init__(self) -> None:
        if self.meta_level not in META_LEVELS:
            self.meta_level = "structure"
        if not self.id:
            self.id = _id(self.name)
        if self.status not in LENS_STATUS:
            self.status = "candidate"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["evidence"] = [item.to_dict() for item in self.evidence]
        return data

    @classmethod
    def from_dict(cls, row: dict) -> "NarrativeLens":
        return cls(
            name=str(row.get("name") or ""),
            meta_level=str(row.get("meta_level") or "structure"),
            question=str(row.get("question") or ""),
            signals=[str(x) for x in (row.get("signals") or [])],
            examples=[str(x) for x in (row.get("examples") or [])],
            counterexamples=[str(x) for x in (row.get("counterexamples") or [])],
            rationale=str(row.get("rationale") or ""),
            evidence=[Evidence.from_dict(x) for x in (row.get("evidence") or [])],
            source_book=str(row.get("source_book") or ""),
            source_books=[str(x) for x in (row.get("source_books") or [])],
            book_win_rates={
                str(key): float(value)
                for key, value in (row.get("book_win_rates") or {}).items()
            },
            rejection_reasons=[
                str(x) for x in (row.get("rejection_reasons") or [])
            ],
            status=str(row.get("status") or "candidate"),
            confidence=float(row.get("confidence") or 0.5),
            win_rate=float(row.get("win_rate") or 0.0),
            coverage=float(row.get("coverage") or 0.0),
            redundancy=float(row.get("redundancy") or 0.0),
            usage=int(row.get("usage") or 0),
            id=str(row.get("id") or ""),
            created_at=str(row.get("created_at") or _now()),
            updated_at=str(row.get("updated_at") or _now()),
        )


@dataclass
class BookProfile:
    title: str
    chapters: int
    chars: int
    key_chapters: list[int] = field(default_factory=list)
    patterns: list[NarrativePattern] = field(default_factory=list)
    lenses: list[NarrativeLens] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "chapters": self.chapters,
            "chars": self.chars,
            "key_chapters": list(self.key_chapters),
            "patterns": [item.to_dict() for item in self.patterns],
            "lenses": [item.to_dict() for item in self.lenses],
            "stats": dict(self.stats),
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, row: dict) -> "BookProfile":
        return cls(
            title=str(row.get("title") or ""),
            chapters=int(row.get("chapters") or 0),
            chars=int(row.get("chars") or 0),
            key_chapters=[int(x) for x in (row.get("key_chapters") or [])],
            patterns=[
                NarrativePattern.from_dict(item)
                for item in (row.get("patterns") or [])
                if isinstance(item, dict)
            ],
            lenses=[
                NarrativeLens.from_dict(item)
                for item in (row.get("lenses") or [])
                if isinstance(item, dict)
            ],
            stats=dict(row.get("stats") or {}),
            notes=[str(x) for x in (row.get("notes") or [])],
        )
