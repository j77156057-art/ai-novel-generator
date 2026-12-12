# -*- coding: utf-8 -*-
"""连续性修复：只修扫描确认的真问题，跳过时间线假阳性。

与 ``semantic_repair`` 的区别：

- 先跑 ``scan_continuity``，把确定性冲突和语义真问题合并；
- 修人物身份时带角色表（周大勇=群主，不是加盟商）；
- 修规则冲突时带硬规则（停电夜不能打印小票）；
- 修因果时带物件/规则上下文；
- 候选稿先过确定性复扫，问题仍在就拒绝。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.outline_qa.continuity_scan import scan_continuity
from app.outline_qa.repair import (
    SUMMARY_MAX,
    SUMMARY_MIN,
    _apply_summaries,
    _parts,
    _write_backup,
)
from app.outline_qa.semantic_repair import (
    _candidate_problems,
    _issue_hint,
    _summary,
)


def _characters(project) -> list[dict]:
    bible = getattr(project, "plot_bible", None)
    bible = bible if isinstance(bible, dict) else {}
    agent = bible.get("outline_agent") if isinstance(
        bible.get("outline_agent"), dict) else {}
    return [
        card for card in (agent.get("characters") or [])
        if isinstance(card, dict) and card.get("name")
    ]


def _continuity_lines(scan: dict, chapter: int) -> list[str]:
    lines = []
    roles = (scan.get("characters") or {}).get("roles") or {}
    if roles:
        lines.append(
            "固定身份：" + "；".join(
                f"{name}={'/'.join(values)}"
                for name, values in list(roles.items())[:12]
            )
        )
    anchors = (scan.get("timeline") or {}).get("anchors") or []
    near = [
        item for item in anchors
        if abs(int(item["chapter"]) - chapter) <= 2
    ]
    if near:
        lines.append(
            "时间锚点：" + "；".join(
                f"第{item['chapter']}章=第{item['day']}天" for item in near
            )
        )
    for issue in (scan.get("rules") or {}).get("issues") or []:
        if int(issue.get("chapter") or 0) == chapter:
            lines.append(f"硬规则：{issue['reason']}（{issue['evidence']}）")
    for issue in (scan.get("objects") or {}).get("issues") or []:
        if int(issue.get("chapter") or 0) == chapter:
            lines.append(f"物件因果：{issue['reason']}（{issue['evidence']}）")
    return lines


def _prompt(
    title: str,
    chapter: int,
    outline: list[str],
    issues: list[dict],
    scan: dict,
) -> str:
    issue_lines = [
        f"- {item.get('type')}/{item.get('severity')}：{item.get('reason')}"
        + (f"（证据：{item.get('evidence')}）" if item.get("evidence") else "")
        for item in issues[:5]
    ]
    return "\n".join([
        f"《{title}》第{chapter}章连续性修复。只改这一章。",
        "",
        "本章当前稿：",
        _summary(outline, chapter),
        "",
        "连续性问题：",
        *issue_lines,
        "",
        "连续性上下文：",
        *(_continuity_lines(scan, chapter) or ["- 无"]),
        "",
        "修复要求：",
        f"1. {_issue_hint(issues[0] if issues else {})}",
        "2. 不得改变章号、标题和前后因果；不得新增重要人物。",
        f"3. {SUMMARY_MIN}-{SUMMARY_MAX} 字；至少两个有名有姓的人物；"
        "至少两类核心状态。",
        "4. 不要写「转折：」「代价：」这类标签。",
        "",
        '输出 JSON：{"chapter":%d,"summary":""}' % chapter,
    ])


def _recheck(
    project,
    outline: list[str],
    chapter: int,
    issue_type: str,
    start: int,
    end: int,
    candidate: str,
) -> list[str]:
    title = _parts(outline[chapter - 1])[1]
    trial = list(outline)
    trial[chapter - 1] = f"第{chapter}章《{title}》：{candidate}"
    proxy = SimpleNamespace(
        outline=trial,
        plot_bible=getattr(project, "plot_bible", {}),
    )
    scan = scan_continuity(proxy, start, end)
    remaining = [
        item for item in scan.get("deterministic_issues") or []
        if int(item.get("chapter") or 0) == chapter
        and str(item.get("type")) == issue_type
    ]
    return [item["reason"] for item in remaining]


def repair_continuity_issues(
    db,
    project,
    provider,
    start: int,
    end: int,
    *,
    semantic_issues: list[dict] | None = None,
    max_chapters: int = 20,
    backup_dir: Path | None = None,
) -> dict:
    """只修扫描确认的真问题；返回报告。"""
    outline = [str(item) for item in (getattr(project, "outline", None) or [])]
    start = max(1, int(start))
    end = min(len(outline), int(end))
    characters = _characters(project)
    scan = scan_continuity(project, start, end, semantic_issues=semantic_issues)
    targets: dict[int, list[dict]] = {}
    for issue in scan.get("deterministic_issues") or []:
        chapter = int(issue.get("chapter") or 0)
        if start <= chapter <= end:
            targets.setdefault(chapter, []).append(issue)
    semantic = scan.get("semantic") or {}
    for issue in semantic.get("true_issues") or []:
        chapter = int(issue.get("chapter") or 0)
        if start <= chapter <= end:
            targets.setdefault(chapter, []).append(issue)
    if not targets:
        return {
            "status": "clean",
            "fixed": [],
            "rejected": {},
            "skipped_false_positive": len(
                semantic.get("false_positive") or []),
            "calls": 0,
        }

    backup = _write_backup(
        project, outline, getattr(project, "plot_bible", {}) or {},
        start, end, backup_dir, "continuity")
    bible = getattr(project, "plot_bible", None)
    bible = bible if isinstance(bible, dict) else {}
    titles = {
        chapter: title
        for chapter, title, _ in (_parts(line) for line in outline)
        if chapter is not None
    }
    proposals: dict[int, str] = {}
    rejected: dict[int, list[str]] = {}
    calls = 0
    for chapter in sorted(targets)[:max(1, int(max_chapters))]:
        rows = targets[chapter]
        try:
            raw = provider.chat(
                "你是网文大纲主编。只输出 JSON。",
                _prompt(
                    str(getattr(project, "title", "") or ""),
                    chapter, outline, rows, scan,
                ),
            )
            calls += 1
            text = str(raw or "").strip()
            if text.startswith("```"):
                text = text.strip("`").replace("json", "", 1).strip()
            payload = json.loads(text)
        except Exception as exc:  # noqa: BLE001
            rejected[chapter] = [f"调用/解析失败：{type(exc).__name__}: {exc}"]
            continue
        summary = str(payload.get("summary") or "").strip()
        reasons = _candidate_problems(
            chapter, summary, outline, start, end, characters, [])
        if not reasons:
            for issue in rows:
                if str(issue.get("type")) in (
                    "timeline", "character", "plot_hole",
                ):
                    reasons.extend(_recheck(
                        project, outline, chapter,
                        str(issue.get("type")), start, end, summary,
                    ))
        if reasons:
            rejected[chapter] = list(dict.fromkeys(reasons))
            continue
        proposals[chapter] = summary

    if proposals:
        _apply_summaries(db, project, bible, outline, proposals, titles)

    return {
        "status": "repaired" if proposals else "no_change",
        "fixed": sorted(proposals),
        "rejected": rejected,
        "skipped_false_positive": len(semantic.get("false_positive") or []),
        "calls": calls,
        "backup": backup,
    }
