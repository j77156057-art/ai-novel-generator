# -*- coding: utf-8 -*-
"""章纲质量检查的确定性内核。

模块边界：
- 只做计算，不读数据库、不调用模型；
- 语义审计与改写分别放在 `audit` / `dedup`（后续能力），不混进这里；
- CLI、API 与测试共用同一套 `QAIssue / QAReport` 数据结构。
"""
from __future__ import annotations

from app.outline_qa.audit import (
    AuditCache,
    audit_outline,
    build_audit_prompt,
    parse_audit_issues,
)
from app.outline_qa.characters import (
    REQUIRED_FIELDS,
    check_characters,
    find_unregistered_names,
)
from app.outline_qa.dedup import (
    DEFAULT_BACKUP_KEEP,
    HARD_MAX_CHAPTERS,
    THREADS,
    build_dedup_prompt,
    merge_dedup,
    parse_dedup_response,
    plan_dedup,
    select_targets,
    write_backup,
)
from app.outline_qa.gate import GateResult, evaluate_gate
from app.outline_qa.report import (
    build_report,
    compare_issue_sets,
    compare_reports,
    evaluate_rounds,
    report_to_dict,
    summarize_issues,
)
from app.outline_qa.schemas import (
    ISSUE_TYPES,
    SEVERITIES,
    DedupPlan,
    QAIssue,
    QAReport,
)
from app.outline_qa.similarity import (
    adjacent_similarities,
    char_ngrams,
    find_adjacent_duplicates,
    jaccard,
    normalize_text,
    outline_body,
)
from app.outline_qa.timeline import check_timeline, normalize_timeline, parse_day
from app.outline_qa.titles import (
    check_titles,
    parse_title,
    title_stats,
)

__all__ = [
    "ISSUE_TYPES",
    "SEVERITIES",
    "AuditCache",
    "DedupPlan",
    "DEFAULT_BACKUP_KEEP",
    "GateResult",
    "HARD_MAX_CHAPTERS",
    "QAIssue",
    "QAReport",
    "REQUIRED_FIELDS",
    "THREADS",
    "adjacent_similarities",
    "audit_outline",
    "build_audit_prompt",
    "build_dedup_prompt",
    "build_report",
    "char_ngrams",
    "check_characters",
    "check_timeline",
    "check_titles",
    "compare_issue_sets",
    "compare_reports",
    "evaluate_gate",
    "evaluate_rounds",
    "find_adjacent_duplicates",
    "find_unregistered_names",
    "jaccard",
    "merge_dedup",
    "normalize_text",
    "normalize_timeline",
    "outline_body",
    "parse_audit_issues",
    "parse_day",
    "parse_dedup_response",
    "parse_title",
    "plan_dedup",
    "report_to_dict",
    "select_targets",
    "summarize_issues",
    "title_stats",
    "write_backup",
]
