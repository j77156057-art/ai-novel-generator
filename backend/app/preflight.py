"""阶段 D · 发布前检查（preflight）：只读、零 LLM、不落库。

5 项固定检查：body → word_count → coherence → continuity → eval_regression。
- 聚合：任一 block → block；否则任一 warn → warn；否则 ok（info 不影响）。
- 只读纪律：模块内不得写库（无事务提交、无写入调用），也不得改
  gen.quality_json。所有外部数据（坏 JSON、public_report 异常）一律降级为
  「无数据」，绝不抛错（导出前检查误报 500 比不检查更糟）。
- 文案 / 阈值口径唯一来源：AI 文案与通用提示在 exporting；本模块只定义
  各检查项的 message。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import coherence
from app.exporting import MSG_NO_BODY, non_empty
from app.generation import chapter_evidence
from app.models import EvalRun, Generation, Project

log = logging.getLogger(__name__)

#: 每个检查最多返回的 items 条数（超出只保留 count）。
MAX_ITEMS = 20

#: 5 个检查项的 id / label（固定顺序）。
CHECK_ORDER: tuple[tuple[str, str], ...] = (
    ("body", "正文完整性"),
    ("word_count", "字数"),
    ("coherence", "一致性"),
    ("continuity", "跨章连续性"),
    ("eval_regression", "评测回归"),
)

_VALID_PUBLIC_STATUS = {"passed", "review", "repaired"}
_VALID_CONTINUITY_STATUS = {"passed", "review"}


def _iso_utc(moment: datetime) -> str:
    """UTC 时刻 → %Y-%m-%dT%H:%M:%SZ（不用 eval_board._iso 的 +00:00 形式）。"""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _chars(text: str | None) -> int:
    """正文字符数（去掉全部空白，与「按段去空白字符数」口径一致）。"""
    return len("".join((text or "").split()))


def _load_quality(gen: Generation) -> dict | None:
    """解析 gen.quality_json；坏 JSON / 非 dict 一律返回 None（按无数据处理）。"""
    try:
        raw = json.loads(gen.quality_json or "{}")
    except (TypeError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _check(
    check_id: str,
    label: str,
    status: str,
    message: str,
    count: int = 0,
    items: list[dict] | None = None,
) -> dict:
    """统一的检查项结构（items 截断到 MAX_ITEMS，count 保留真实条数）。"""
    return {
        "id": check_id,
        "label": label,
        "status": status,
        "message": message,
        "count": int(count),
        "items": list(items or [])[:MAX_ITEMS],
    }


def check_body(gens: Sequence[Generation]) -> dict:
    """1) 正文完整性：无非空正文 block；有空正文行 warn；否则 ok。"""
    rows = list(gens)
    active = non_empty(rows)
    empty = [g for g in rows if not (g.text or "").strip()]
    total_chars = sum(_chars(g.text) for g in rows)
    items = [
        {"segment_no": g.segment_no, "chapter_range": g.chapter_range}
        for g in empty
    ]
    if not active:
        return _check("body", "正文完整性", "block", MSG_NO_BODY, len(empty), items)
    if empty:
        message = (
            f"{len(empty)} 段正文为空；共 {len(rows)} 段、{len(active)} 段有正文、"
            f"合计 {total_chars} 字"
        )
        return _check("body", "正文完整性", "warn", message, len(empty), items)
    message = f"共 {len(rows)} 段、合计 {total_chars} 字"
    return _check("body", "正文完整性", "ok", message, 0, [])


def check_word_count(project: Project, gens: Sequence[Generation]) -> dict:
    """2) 字数：serial 按段比 generation_length（0.5x / 2x，下限 200）；
    short 按全篇比 target_length 的一半。无正文 → ok。"""
    active = non_empty(gens)
    if not active:
        return _check("word_count", "字数", "ok", "尚无正文，无字数可比较", 0, [])

    work_type = str(getattr(project, "work_type", "serial") or "serial")
    if work_type == "short":
        target = int(getattr(project, "target_length", 5000) or 5000)
        total = sum(_chars(g.text) for g in active)
        threshold = round(target * 0.5)
        if total < threshold:
            items = [
                {
                    "segment_no": 0,
                    "chapter_range": None,
                    "chars": total,
                    "threshold": threshold,
                }
            ]
            message = f"全书 {total} 字，低于目标的一半（目标 {target} 字）"
            return _check("word_count", "字数", "warn", message, 1, items)
        return _check(
            "word_count", "字数", "ok", f"全书 {total} 字（目标 {target} 字）", 0, []
        )

    gen_len = int(getattr(project, "generation_length", 4000) or 4000)
    low = max(200, round(gen_len * 0.5))
    high = round(gen_len * 2)
    items: list[dict] = []
    for gen in sorted(active, key=lambda row: row.segment_no or 0):
        chars = _chars(gen.text)
        if chars < low:
            items.append({
                "segment_no": gen.segment_no,
                "chapter_range": gen.chapter_range,
                "chars": chars,
                "threshold": low,
            })
        elif chars > high:
            items.append({
                "segment_no": gen.segment_no,
                "chapter_range": gen.chapter_range,
                "chars": chars,
                "threshold": high,
            })
    if items:
        message = f"{len(items)} 段字数偏离目标（目标 {gen_len} 字/段）"
        return _check("word_count", "字数", "warn", message, len(items), items)
    message = f"各段字数都在目标区间内（目标 {gen_len} 字/段）"
    return _check("word_count", "字数", "ok", message, 0, [])


def check_coherence(gens: Sequence[Generation]) -> dict:
    """3) 一致性：未确认 blocking → block；未确认 review_required → warn；
    所有非空段都无 coherence dict → info。"""
    active = non_empty(gens)
    detected = False
    pending: list[dict[str, Any]] = []
    for gen in active:
        quality = _load_quality(gen)
        if quality is None:
            continue
        coh = quality.get("coherence")
        if not isinstance(coh, dict):
            continue
        detected = True
        findings = coh.get("findings")
        if not isinstance(findings, list):
            findings = []
        acked_raw = coh.get("acknowledged")
        acked = {str(k) for k in acked_raw} if isinstance(acked_raw, list) else set()
        for finding in findings:
            if not isinstance(finding, dict):
                continue
            key = str(finding.get("key") or "")
            if not key or key in acked:
                continue
            check_name = str(finding.get("check") or "")
            severity = str(
                finding.get("severity")
                or coherence.severity_of(check_name)
                or "advisory"
            )
            if severity not in {"blocking", "review_required"}:
                continue
            pending.append({
                "generation_id": getattr(gen, "id", None),
                "segment_no": gen.segment_no,
                "key": key,
                "check": check_name,
                "severity": severity,
                "message": str(finding.get("message") or ""),
            })

    if not detected:
        message = "尚未生成一致性检测结果（本检查不补跑）"
        return _check("coherence", "一致性", "info", message, 0, [])

    order = {"blocking": 0, "review_required": 1}
    pending.sort(
        key=lambda row: (
            order.get(row["severity"], 9),
            row.get("segment_no") or 0,
            row["key"],
        )
    )
    blocking = [row for row in pending if row["severity"] == "blocking"]
    total = len(pending)
    if blocking:
        message = f"有 {len(blocking)} 条必须处理的一致性问题（未确认）"
        return _check("coherence", "一致性", "block", message, total, pending)
    if pending:
        message = f"有 {total} 条需复核的一致性问题（未确认）"
        return _check("coherence", "一致性", "warn", message, total, pending)
    return _check("coherence", "一致性", "ok", "已检测的一致性检查无未确认问题", 0, [])


def check_continuity(db: Session, gens: Sequence[Generation]) -> dict:
    """4) 跨章连续性：逐段过 public_report 版本校验；只统计未处理且 high 的项。"""
    active = non_empty(gens)
    valid = 0
    items: list[dict[str, Any]] = []
    for gen in active:
        quality = _load_quality(gen)
        if quality is None:
            continue
        report = quality.get("chapter_evidence")
        if not isinstance(report, dict):
            continue
        try:
            public = chapter_evidence.public_report(gen, report)
        except Exception:  # noqa: BLE001 - 坏报告按无数据降级，preflight 不 500
            log.warning(
                "preflight continuity skipped: project=%s generation=%s",
                getattr(gen, "project_id", None),
                getattr(gen, "id", None),
            )
            continue
        if not isinstance(public, dict):
            continue
        if public.get("status") not in _VALID_PUBLIC_STATUS:
            continue
        review = public.get("continuity_review")
        if not isinstance(review, dict):
            continue
        if review.get("status") not in _VALID_CONTINUITY_STATUS:
            continue
        valid += 1
        decisions = review.get("decisions")
        if not isinstance(decisions, dict):
            decisions = {}
        checks = review.get("checks")
        if not isinstance(checks, list):
            checks = []
        for item in checks:
            if not isinstance(item, dict):
                continue
            key = str(item.get("id") or "")
            if not key:
                continue
            entry = decisions.get(key)
            decision = entry.get("decision") if isinstance(entry, dict) else None
            # 未处理 = decisions 无该 id，或裁决为 revise；accepted / rejected 算已处理
            if decision is not None and decision != "revise":
                continue
            if item.get("severity") != "high":
                continue
            items.append({
                "generation_id": getattr(gen, "id", None),
                "segment_no": gen.segment_no,
                "key": key,
                "severity": "high",
                "kind": str(item.get("kind") or ""),
                "reason": str(item.get("reason") or ""),
            })

    if valid == 0:
        message = "尚无有效的跨章连续性报告"
        return _check("continuity", "跨章连续性", "info", message, 0, [])
    if items:
        message = f"{len(items)} 条高优先级跨章连续性问题未处理"
        return _check("continuity", "跨章连续性", "warn", message, len(items), items)
    message = f"已核对 {valid} 段的跨章连续性报告，无高优先级问题"
    return _check("continuity", "跨章连续性", "ok", message, 0, [])


def check_eval_regression(
    db: Session, project_id: int, non_empty_count: int
) -> dict:
    """5) 评测回归：取最近一条 project 评测；章数不符视为过期（info）。"""
    row = db.scalars(
        select(EvalRun)
        .where(EvalRun.scope == "project", EvalRun.project_id == project_id)
        .order_by(EvalRun.id.desc())
        .limit(1)
    ).first()
    if row is None:
        message = "尚未做过评测，可在评测看板运行一次"
        return _check("eval_regression", "评测回归", "info", message, 0, [])
    chapters = int(row.chapters or 0)
    if chapters != non_empty_count:
        message = (
            f"评测结果已过期（评测 {chapters} 章 / 当前 {non_empty_count} 章），"
            "请到评测看板复跑"
        )
        return _check("eval_regression", "评测回归", "info", message, 0, [])

    regressed: list[Any] = []
    try:
        parsed = json.loads(row.regressed_json or "[]")
        if isinstance(parsed, list):
            regressed = parsed
    except (TypeError, ValueError):
        regressed = []
    if not regressed:
        message = "最近一次评测无指标回归"
        return _check("eval_regression", "评测回归", "ok", message, 0, [])
    items = [item for item in regressed if isinstance(item, dict)]
    message = f"最近一次评测相对基线有 {len(regressed)} 项指标回归"
    return _check(
        "eval_regression", "评测回归", "warn", message, len(regressed), items
    )


def build_report(
    db: Session, project: Project, gens: Sequence[Generation]
) -> dict:
    """按固定顺序拼 5 项 → 聚合 status / counts → 附 project_id / checked_at。"""
    rows = list(gens)
    checks = [
        check_body(rows),
        check_word_count(project, rows),
        check_coherence(rows),
        check_continuity(db, rows),
        check_eval_regression(db, project.id, len(non_empty(rows))),
    ]
    counts = {"block": 0, "warn": 0, "info": 0}
    for check in checks:
        status = check.get("status")
        if status in counts:
            counts[status] += 1
    if counts["block"] > 0:
        overall = "block"
    elif counts["warn"] > 0:
        overall = "warn"
    else:
        overall = "ok"
    return {
        "project_id": project.id,
        "status": overall,
        "counts": counts,
        "checks": checks,
        "checked_at": _iso_utc(datetime.now(timezone.utc)),
    }
