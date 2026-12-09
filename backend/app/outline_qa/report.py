# -*- coding: utf-8 -*-
"""章纲体检报告：汇总问题、生成可序列化回执。"""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from app.outline_qa.schemas import QAIssue, QAReport


def summarize_issues(issues: Sequence[QAIssue]) -> dict[str, Any]:
    """按类型/严重度/涉及章节汇总。"""
    chapters = {issue.chapter for issue in issues if issue.chapter}
    return {
        "total": len(issues),
        "by_type": dict(Counter(issue.type for issue in issues)),
        "by_severity": dict(Counter(issue.severity for issue in issues)),
        "chapters": len(chapters),
    }


def build_report(
    project_id: int,
    issues: Sequence[QAIssue],
    *,
    total_chapters: int,
    metrics: dict[str, Any] | None = None,
    generated_at: str | None = None,
) -> QAReport:
    """生成报告；`generated_at` 可注入，便于测试。"""
    summary = summarize_issues(issues)
    merged = dict(metrics or {})
    merged["summary"] = summary
    return QAReport(
        project_id=project_id,
        total_chapters=total_chapters,
        issues=list(issues),
        metrics=merged,
        generated_at=generated_at or datetime.now(timezone.utc).isoformat(),
    )


def report_to_dict(report: QAReport) -> dict[str, Any]:
    """报告转 dict，保证可直接 JSON 序列化。"""
    return report.to_dict()


def _issue_keys(issues: Sequence[QAIssue]) -> set[tuple[int, str]]:
    return {(issue.chapter, issue.type) for issue in issues}


def compare_issue_sets(
    before: Sequence[QAIssue],
    after: Sequence[QAIssue],
) -> dict[str, Any]:
    """按 `(章号, 类型)` 对比两批问题：修复 / 新增 / 仍存在。

    不用 reason 做键：同一类问题换一句描述仍算同一处，避免对比噪声。
    """
    before_keys = _issue_keys(before)
    after_keys = _issue_keys(after)
    fixed = sorted(before_keys - after_keys)
    new = sorted(after_keys - before_keys)
    persisting = sorted(before_keys & after_keys)
    return {
        "before": len(before_keys),
        "after": len(after_keys),
        "fixed": len(fixed),
        "new": len(new),
        "persisting": len(persisting),
        "fixed_keys": [list(key) for key in fixed],
        "new_keys": [list(key) for key in new],
        "persisting_keys": [list(key) for key in persisting],
    }


def compare_reports(before: QAReport, after: QAReport) -> dict[str, Any]:
    """对比两份体检回执，附上各自的 summary。"""
    result = compare_issue_sets(before.issues, after.issues)
    result.update({
        "before_project": before.project_id,
        "after_project": after.project_id,
        "summary_before": before.metrics.get("summary"),
        "summary_after": after.metrics.get("summary"),
    })
    return result


def evaluate_rounds(
    reports: Sequence[QAReport],
    *,
    min_improvement: float = 0.3,
    consecutive: int = 2,
) -> dict[str, Any]:
    """按时间顺序评估多轮体检，给出「是否应停止继续改写」的建议。

    改善率 = 本轮修掉的问题数 / 上一轮问题数（按 `(章号, 类型)` 计）。
    连续 `consecutive` 轮改善低于 `min_improvement` 时建议停止；最新一轮
    已无问题也直接停止。报告数量不足时不会误判为停止。
    """
    if not reports:
        return {
            "stop": True,
            "reason": "没有审计报告",
            "min_improvement": min_improvement,
            "consecutive": consecutive,
            "rounds": [],
        }
    rounds: list[dict[str, Any]] = []
    low_streak = 0
    for index in range(1, len(reports)):
        diff = compare_reports(reports[index - 1], reports[index])
        before_total = int(diff["before"])
        improvement = (
            int(diff["fixed"]) / before_total if before_total else 0.0
        )
        below = improvement < min_improvement
        low_streak = low_streak + 1 if below else 0
        rounds.append({
            "round": index,
            "before": diff["before"],
            "after": diff["after"],
            "fixed": diff["fixed"],
            "new": diff["new"],
            "persisting": diff["persisting"],
            "improvement": round(improvement, 4),
            "below_threshold": below,
        })

    if not reports[-1].issues:
        stop, reason = True, "最新一轮已无问题"
    elif len(reports) < consecutive + 1:
        stop = False
        reason = f"至少需要 {consecutive + 1} 轮报告才能判断"
    elif low_streak >= consecutive:
        stop = True
        reason = f"连续 {consecutive} 轮改善低于 {min_improvement:.0%}"
    else:
        stop, reason = False, "改善仍高于阈值，可继续"
    return {
        "stop": stop,
        "reason": reason,
        "min_improvement": min_improvement,
        "consecutive": consecutive,
        "rounds": rounds,
    }
