"""Deterministic cross-chapter quality signals.

The model-based three-chapter reviewer is good at interpreting a single plot
thread. This module adds cheap, reproducible signals that can run on every
write. It never invents a plot fact and it never edits prose. It records
evidence so the next chapter prompt can address a real repeated line or a
verified stalled streak.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from app.ai_detection.features import extract
from app.ai_detection.plot_progress import digest

VERSION = "cross-chapter-v1"
_QUOTE_RE = re.compile(r"「([^」\n]{2,160})」|“([^”\n]{2,160})”|\"([^\"\n]{2,160})\"")
_SPACE_RE = re.compile(r"[\s，。！？、；：,.!?;:\"“”「」（）()《》<>—…]+")


def _normalise(text: str) -> str:
    return _SPACE_RE.sub("", str(text or "")).strip()


def _bigrams(text: str) -> set[str]:
    clean = _normalise(text)
    return {clean[i:i + 2] for i in range(max(0, len(clean) - 1))}


def _similarity(left: str, right: str) -> float:
    a, b = _bigrams(left), _bigrams(right)
    return len(a & b) / max(1, len(a | b))


def _dialogue(text: str) -> list[str]:
    return [next(value for value in match if value) for match in _QUOTE_RE.findall(str(text or ""))]


def _stalled_streak(reports: list[dict[str, Any] | None]) -> tuple[int, str | None]:
    """Return the longest trailing streak for one explicitly named plot line."""
    newest = reports[-1] if reports else None

    def stalled_threads(report: dict[str, Any] | None) -> set[str]:
        # Keep missing and malformed reports in the sequence. Filtering them
        # out would let an old stalled result bridge an unreviewed chapter.
        if not isinstance(report, dict):
            return set()
        lines = report.get("threads")
        if not isinstance(lines, list):
            lines = [report] if report.get("status") == "stalled" else []
        return {
            str(line.get("thread") or "").strip()
            for line in lines
            if isinstance(line, dict) and line.get("status") == "stalled"
            and str(line.get("thread") or "").strip()
        }

    candidates = stalled_threads(newest)
    best = (0, None)
    for thread in candidates:
        streak = 0
        for report in reversed(reports):
            if thread not in stalled_threads(report):
                break
            streak += 1
        if streak > best[0]:
            best = (streak, thread)
    return best


def audit(chapters: list[tuple[int, str]], *, reports: list[dict[str, Any] | None] | None = None) -> dict[str, Any]:
    """Audit the latest chapter against a bounded recent window.

    ``chapters`` must be ordered and contain the latest current chapter last.
    Reports, when present, are the corresponding plot-progress reports. They
    are treated as evidence only. A malformed report is ignored.
    """
    rows = [(int(number), str(text or "")) for number, text in chapters[-6:] if str(text or "").strip()]
    if not rows:
        return {"version": VERSION, "status": "insufficient_history", "window": 0, "findings": []}
    current_number, current_text = rows[-1]
    current_quotes = _dialogue(current_text)
    prior_quotes = [(number, quote) for number, text in rows[:-1] for quote in _dialogue(text)]
    repeated: list[dict[str, Any]] = []
    repeated_count = 0
    for quote in current_quotes:
        matches = [(number, previous) for number, previous in prior_quotes
                   if len(_normalise(quote)) >= 4 and (
                       _normalise(quote) in _normalise(previous)
                       or _normalise(previous) in _normalise(quote)
                       or _similarity(quote, previous) >= 0.78)]
        if matches:
            number, previous = max(matches, key=lambda item: _similarity(quote, item[1]))
            repeated.append({"chapter": number, "current": quote[:120], "previous": previous[:120]})
            repeated_count += len(matches)
    dialogue_ratio = round(repeated_count / max(1, len(current_quotes)), 4)

    ordered_reports = reports or []
    stalled_streak, stalled_thread = _stalled_streak(ordered_reports)
    findings: list[dict[str, Any]] = []
    if stalled_streak >= 2:
        findings.append({
            "id": "plot_stagnation_streak", "severity": "high" if stalled_streak >= 3 else "medium",
            "score": min(1.0, round(0.35 + stalled_streak * 0.18, 4)),
            "streak": stalled_streak, "thread": stalled_thread,
            "evidence": f"同一剧情线连续 {stalled_streak} 次三章推进复核停滞",
            "suggestion": "必须让该线产生可核验的信息、选择、代价或关系边界变化，不能只换地点或改说法。",
        })
    if repeated_count >= 2 and dialogue_ratio >= 1.0:
        findings.append({
            "id": "dialogue_repetition_streak", "severity": "high" if dialogue_ratio >= 0.75 else "medium",
            "score": round(min(1.0, dialogue_ratio), 4), "chapter": current_number,
            "ratio": dialogue_ratio, "evidence": repeated[:5],
            "suggestion": "避免复述上一章对白。让角色改变目标、语气、策略或承担新的后果。",
        })

    features = extract(current_text)
    # This is a secondary, text-only signal. It stays advisory because a quiet
    # chapter may be intentional when the plot reviewer has no stalled proof.
    if len(rows) >= 4 and features.get("stagnation_score", 0) >= 0.65 and not findings:
        findings.append({
            "id": "textual_stagnation_signal", "severity": "low",
            "score": round(float(features["stagnation_score"]), 4),
            "evidence": "当前章段间词汇新鲜度低且动作/因果词不足",
            "suggestion": "请复核本章是否产生了可观察的状态变化，不要仅凭该信号判定失败。",
        })
    status = "blocked" if any(item["severity"] == "high" for item in findings) else "review" if findings else "clear"
    return {
        "version": VERSION, "status": status, "window": len(rows),
        "current_chapter": current_number, "dialogue_count": len(current_quotes),
        "dialogue_repetition_ratio": dialogue_ratio, "stalled_streak": stalled_streak,
        "chapter_versions": [{"chapter": number, "version": digest(text)} for number, text in rows],
        "findings": findings,
    }


def verified(report: dict[str, Any] | None, chapters: list[tuple[int, str]]) -> bool:
    if not isinstance(report, dict) or report.get("version") != VERSION or not chapters:
        return False
    current = [(int(number), str(text or "")) for number, text in chapters[-6:] if str(text or "").strip()]
    expected = [{"chapter": number, "version": digest(text)} for number, text in current]
    return report.get("chapter_versions") == expected and report.get("current_chapter") == current[-1][0]


def next_hint(report: dict[str, Any] | None) -> str:
    if not isinstance(report, dict) or report.get("status") not in {"blocked", "review"}:
        return ""
    parts = [f["suggestion"] for f in report.get("findings", []) if isinstance(f, dict) and f.get("suggestion")]
    if not parts:
        return ""
    prefix = "【跨章节质量闸门】" if report.get("status") == "blocked" else "【跨章节复核提醒】"
    return prefix + "".join(parts[:2])
