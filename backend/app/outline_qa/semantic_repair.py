# -*- coding: utf-8 -*-
"""语义定向修复 v2：按问题 brief 换 beat，整弧查重，修后复审计。

与 ``repair_range`` 的区别：

- 知道“和谁重复”：从审计原因/证据里找重复对象，并补上整弧最相似章；
- 知道“要换什么”：按问题类型给 brief（重复换 beat、漏洞补因果、
  时间线修锚点、人物补改口），而不是笼统地“重写”；
- 整弧查重：新稿要和本弧所有章比，不只相邻两章；
- 修后复审计：每轮修完重新审计，仍被标记的章节进 ``unresolved``，
  最多两轮，避免“修一个又造一个”的震荡。
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

from app.outline_qa.audit import audit_outline
from app.outline_qa.repair import (
    SUMMARY_MAX,
    SUMMARY_MIN,
    _apply_summaries,
    _drop_block_regressions,
    _fit_summary,
    _parse_json_object,
    _parts,
    _write_backup,
)
from app.plot_state import audit_chapters
from app.plot_state.novelty import char_bigrams, jaccard

SIMILARITY_LIMIT = 0.55
SHARED_PHRASE_MIN = 6
MAX_ROUNDS = 2
MAX_CHAPTERS = 20
FORMULA_TAGS = ("转折：", "代价：", "选择：", "目标：")


def _summary(outline: list[str], chapter: int) -> str:
    if 1 <= chapter <= len(outline):
        return _parts(outline[chapter - 1])[2]
    return ""


def _similar_chapters(
    outline: list[str],
    chapter: int,
    start: int,
    end: int,
    *,
    limit: int = 3,
) -> list[tuple[int, float]]:
    text = _summary(outline, chapter)
    if not text:
        return []
    grams = char_bigrams(text)
    rows = []
    for other in range(max(1, start), min(len(outline), end) + 1):
        if other == chapter:
            continue
        score = jaccard(grams, char_bigrams(_summary(outline, other)))
        if score > 0:
            rows.append((other, round(score, 2)))
    rows.sort(key=lambda item: item[1], reverse=True)
    return rows[:limit]


def _counterparts(
    issue: dict,
    outline: list[str],
    start: int,
    end: int,
) -> list[int]:
    chapter = int(issue.get("chapter") or 0)
    found: list[int] = []
    for matched in re.finditer(r"第\s*(\d+)\s*章", str(issue.get("reason") or "")):
        value = int(matched.group(1))
        if value != chapter and start <= value <= end:
            found.append(value)
    for other, _score in _similar_chapters(outline, chapter, start, end):
        if other not in found:
            found.append(other)
    return found[:3]


def _shared_phrases(
    left: str,
    right: str,
    *,
    min_len: int = SHARED_PHRASE_MIN,
    limit: int = 5,
) -> list[str]:
    if not left or not right:
        return []
    matcher = difflib.SequenceMatcher(None, left, right)
    phrases = []
    for block in matcher.get_matching_blocks():
        if block.size < min_len:
            continue
        phrase = left[block.a:block.a + block.size].strip()
        if phrase and phrase not in phrases:
            phrases.append(phrase)
    phrases.sort(key=len, reverse=True)
    return phrases[:limit]


def _recurring(
    phrase: str,
    outline: list[str],
    start: int,
    end: int,
    cache: dict[str, int],
) -> bool:
    """短语在整段出现 3 次以上，视为系列事实，而不是抄来的 beat。"""
    count = cache.get(phrase)
    if count is None:
        count = sum(
            1 for chapter in range(max(1, start), min(len(outline), end) + 1)
            if phrase in _summary(outline, chapter)
        )
        cache[phrase] = count
    return count >= 3


def _candidate_problems(
    chapter: int,
    summary: str,
    outline: list[str],
    start: int,
    end: int,
    characters: list[dict],
    shared_phrases: list[str],
) -> list[str]:
    reasons: list[str] = []
    if not (SUMMARY_MIN <= len(summary) <= SUMMARY_MAX):
        reasons.append(f"summary {len(summary)} 字，要求 {SUMMARY_MIN}-{SUMMARY_MAX}")
    for tag in FORMULA_TAGS:
        if tag in summary:
            reasons.append(f"出现标签「{tag}」")
            break
    report = audit_chapters([summary], start_chapter=chapter)
    if len(report.chapters[0].core_categories) < 2:
        reasons.append("核心状态不足 2 类")
    names = [
        str(card.get("name")) for card in characters
        if isinstance(card, dict) and card.get("name")
    ]
    if names and sum(1 for name in names if name in summary) < 2:
        reasons.append("有名人物不足 2 人")
    for phrase in shared_phrases:
        if phrase and phrase in summary:
            reasons.append(f"仍包含重复 beat「{phrase}」")
            break
    grams = char_bigrams(summary)
    for other in range(max(1, start), min(len(outline), end) + 1):
        if other == chapter:
            continue
        score = jaccard(grams, char_bigrams(_summary(outline, other)))
        if score >= SIMILARITY_LIMIT:
            reasons.append(f"与第{other}章相似度过高（{score:.2f}）")
            break
    return reasons


def _issue_hint(issue: dict) -> str:
    kind = str(issue.get("type") or "")
    if kind in ("semantic_duplicate", "repetitive"):
        return (
            "换一个 beat：换对象、换场景、换动作、换结果；"
            "不要只换同义词，不得重复共享短语。"
        )
    if kind == "plot_hole":
        return "补因果：谁提供信息、为什么知道、代价是什么；不得新增重要人物。"
    if kind == "timeline":
        return "写清时间先后和具体锚点，不要用模糊的‘前一天/后来’。"
    if kind == "character":
        return "补人物改口/态度变化的铺垫，不要让人物凭空变脸。"
    return "解决审计指出的问题，保留本章在弧/单元中的功能。"


def _prompt(
    title: str,
    chapter: int,
    outline: list[str],
    issues: list[dict],
    counterparts: list[int],
    shared: list[str],
    arc: dict | None,
    unit: dict | None,
    characters: list[dict],
) -> str:
    current = _summary(outline, chapter)
    counterpart_lines = []
    for other in counterparts:
        counterpart_lines.append(f"- 第{other}章：{_summary(outline, other)[:220]}")
    issue_lines = []
    for issue in issues[:4]:
        issue_lines.append(
            f"- {issue.get('type')}/{issue.get('severity')}：{issue.get('reason')}"
            + (f"（证据：{issue.get('evidence')}）" if issue.get("evidence") else "")
            + (f"（建议：{issue.get('suggestion')}）" if issue.get("suggestion") else "")
        )
    names = "、".join(
        str(card.get("name")) for card in characters
        if isinstance(card, dict) and card.get("name")
    )
    lines = [
        f"《{title}》第{chapter}章语义定向修复。只改这一章。",
        "",
        f"当前弧：《{arc.get('title') if arc else '未命名'}》"
        f"（{arc.get('start') if arc else '?'}-{arc.get('end') if arc else '?'}）",
        f"弧目标：{arc.get('goal') if arc else ''}",
    ]
    if unit:
        lines.extend([
            f"当前单元：{unit.get('start')}-{unit.get('end')}",
            f"单元目标：{unit.get('goal')}",
            f"单元结果：{unit.get('result')}",
        ])
    lines.extend([
        "",
        "本章当前稿：",
        current,
        "",
        "重复/冲突对象：",
        *(counterpart_lines or ["- 无"]),
        "",
        "共享 beat（禁止重复）：",
        *([f"- {phrase}" for phrase in shared] or ["- 无"]),
        "",
        "审计问题：",
        *issue_lines,
        "",
        "修复要求：",
        f"1. {_issue_hint(issues[0] if issues else {})}",
        "2. 保留本章在弧/单元中的功能，不得改变章号、标题和前后因果。",
        "3. 150-280 字；至少两个有名有姓的人物；至少两类核心状态。",
        "4. 不要写「转折：」「代价：」这类标签。",
        f"可用人物：{names or '未提供'}",
        "",
        '输出 JSON：{"chapter":%d,"summary":""}' % chapter,
    ])
    return "\n".join(lines)


def _arc_unit_for(plan: dict | None, chapter: int) -> tuple[dict | None, dict | None]:
    for arc in (plan or {}).get("arcs") or []:
        if not isinstance(arc, dict):
            continue
        if not (int(arc.get("start") or 0) <= chapter <= int(arc.get("end") or 0)):
            continue
        for unit in arc.get("units") or []:
            if isinstance(unit, dict) and int(unit.get("start") or 0) <= chapter <= int(unit.get("end") or 0):
                return arc, unit
        return arc, None
    return None, None


def repair_semantic_issues(
    db,
    project,
    provider,
    start: int,
    end: int,
    *,
    max_rounds: int = MAX_ROUNDS,
    max_chapters: int = MAX_CHAPTERS,
    severities: tuple[str, ...] = ("high", "medium"),
    backup_dir: Path | None = None,
) -> dict:
    """按语义审计问题定向修复；返回报告，不抛出业务异常。"""
    outline = [str(item) for item in (getattr(project, "outline", None) or [])]
    start = max(1, int(start))
    end = min(len(outline), int(end))
    if end - start + 1 < 2:
        return {"status": "skipped", "reason": "区间太短"}
    bible = getattr(project, "plot_bible", None)
    bible = bible if isinstance(bible, dict) else {}
    agent = bible.get("outline_agent") if isinstance(
        bible.get("outline_agent"), dict) else {}
    characters = [
        card for card in (agent.get("characters") or [])
        if isinstance(card, dict) and card.get("name")
    ]
    plan = bible.get("story_plan") if isinstance(
        bible.get("story_plan"), dict) else None
    titles = {
        chapter: title
        for chapter, title, _ in (_parts(line) for line in outline)
        if chapter is not None
    }
    backup = _write_backup(
        project, outline, bible, start, end, backup_dir, "semantic")

    calls = 0
    rounds: list[dict] = []
    repaired_all: list[int] = []
    attempted: set[int] = set()
    unresolved: dict[int, list[str]] = {}
    recurring_cache: dict[str, int] = {}
    for round_index in range(1, max(1, int(max_rounds)) + 1):
        audit = audit_outline(
            provider, str(getattr(project, "title", "") or ""), outline,
            start=start, end=end, characters=characters,
            chunk_size=40, overlap=5, severities=severities,
            passes=2,
        )
        calls += int(audit.get("calls") or 0)
        issues = [item.to_dict() for item in audit.get("issues") or []]
        if not issues:
            break
        by_chapter: dict[int, list[dict]] = {}
        for issue in issues:
            chapter = int(issue.get("chapter") or 0)
            if start <= chapter <= end:
                by_chapter.setdefault(chapter, []).append(issue)
        rank = {"high": 0, "medium": 1}
        targets = sorted(
            by_chapter.items(),
            key=lambda pair: (
                min(rank.get(str(i.get("severity")), 9) for i in pair[1]),
                pair[0],
            ),
        )[:max(1, int(max_chapters))]
        proposals: dict[int, str] = {}
        rejected: dict[int, list[str]] = {}
        for chapter, rows in targets:
            if chapter in attempted:
                # 同一章本轮已修过仍被标记：不再无限重写，留给 unresolved。
                continue
            arc, unit = _arc_unit_for(plan, chapter)
            counterparts = _counterparts(rows[0], outline, start, end)
            shared: list[str] = []
            for other in counterparts:
                shared.extend(_shared_phrases(
                    _summary(outline, chapter), _summary(outline, other)))
            shared = list(dict.fromkeys(shared))[:5]
            # 手术、旧仓库这类贯穿多章的事实不能当“抄 beat”禁写，
            # 否则改一版就违反连续性，候选必被拒。
            shared = [
                phrase for phrase in shared
                if not _recurring(
                    phrase, outline, start, end, recurring_cache)
            ][:5]
            try:
                raw = provider.chat(
                    "你是网文大纲主编。只输出 JSON。",
                    _prompt(
                        str(getattr(project, "title", "") or ""), chapter,
                        outline, rows, counterparts, shared, arc, unit,
                        characters,
                    ),
                )
                calls += 1
                payload = _parse_json_object(str(raw or ""))
            except Exception as exc:  # noqa: BLE001
                rejected[chapter] = [f"调用/解析失败：{type(exc).__name__}: {exc}"]
                continue
            summary = str(payload.get("summary") or "").strip()
            summary = _fit_summary(summary)
            reasons = _candidate_problems(
                chapter, summary, outline, start, end, characters, shared)
            if reasons:
                rejected[chapter] = reasons
                continue
            proposals[chapter] = summary
            attempted.add(chapter)
        _drop_block_regressions(outline, start, end, proposals, rejected)
        if not proposals:
            rounds.append({
                "round": round_index,
                "audited": len(issues),
                "repaired": [],
                "rejected": rejected,
            })
            break
        _apply_summaries(db, project, bible, outline, proposals, titles)
        repaired_all.extend(sorted(proposals))
        rounds.append({
            "round": round_index,
            "audited": len(issues),
            "repaired": sorted(proposals),
            "rejected": rejected,
        })

    final = audit_outline(
        provider, str(getattr(project, "title", "") or ""), outline,
        start=start, end=end, characters=characters,
        chunk_size=40, overlap=5, severities=severities,
        passes=2,
    )
    calls += int(final.get("calls") or 0)
    for item in final.get("issues") or []:
        row = item.to_dict()
        chapter = int(row.get("chapter") or 0)
        if start <= chapter <= end:
            unresolved.setdefault(chapter, []).append(
                f"{row.get('type')}/{row.get('severity')}：{row.get('reason')}"
            )
    return {
        "status": "repaired" if repaired_all else "no_change",
        "repaired": sorted(set(repaired_all)),
        "unresolved": unresolved,
        "rounds": rounds,
        "calls": calls,
        "backup": backup,
        "final_issues": sum(len(items) for items in unresolved.values()),
    }
