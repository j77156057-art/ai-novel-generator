# -*- coding: utf-8 -*-
"""章纲质量检查的通用数据结构。

这里只放纯数据对象，不依赖数据库、模型或 FastAPI，方便 CLI、测试与
后续 API 共用同一套报告格式。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

#: 允许的问题类型。新增类型必须同步更新这里与文档。
ISSUE_TYPES = (
    "filler",
    "repetitive",
    "timeline",
    "character",
    "plot_hole",
    "semantic_duplicate",
    "title",
)

#: 严重度从高到低。
SEVERITIES = ("high", "medium", "low")


@dataclass
class QAIssue:
    """一条章纲质量问题。

    `chapter` 为 0 表示这是全书级问题（例如重复标题种数超限）。
    `source` 区分确定性问题与模型审计问题，便于门禁采用不同阈值。
    """

    chapter: int
    type: str
    severity: str
    reason: str
    evidence: str = ""
    suggestion: str = ""
    source: str = "deterministic"
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.type not in ISSUE_TYPES:
            raise ValueError(f"未知问题类型：{self.type}")
        if self.severity not in SEVERITIES:
            raise ValueError(f"未知严重度：{self.severity}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class QAReport:
    """一次体检的完整回执。"""

    project_id: int
    total_chapters: int
    issues: list[QAIssue] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    generated_at: str = ""
    version: str = "1"

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "total_chapters": self.total_chapters,
            "issues": [issue.to_dict() for issue in self.issues],
            "metrics": self.metrics,
            "generated_at": self.generated_at,
            "version": self.version,
        }


@dataclass
class DedupPlan:
    """去重计划：给某章指定新支线/新信息，只描述、不直接改数据。

    `chapter=0` 表示全书级计划；正常章节从 1 开始。
    """

    chapter: int
    reason: str
    thread: str = ""
    target_info: str = ""
    new_title: str = ""
    source: str = "audit"
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.chapter < 0:
            raise ValueError("chapter 不能为负数")
        if not str(self.reason or "").strip():
            raise ValueError("reason 不能为空")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
