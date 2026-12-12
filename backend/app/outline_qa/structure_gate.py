# -*- coding: utf-8 -*-
"""结构化章纲闸门：把“这章发生了什么”抽成必填字段并校验。

自然语言摘要可以靠解释、反应凑满字数；结构字段不行：

- event / new_info 为空 → 本章没有新事件；
- decision 与上一章相同 → 原地打转；
- state_change 不足 2 类 → 没有状态推进。

抽字段每 10 章一次调用；只有被标记的章才重写。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.outline_qa.repair import (
    SUMMARY_MAX,
    SUMMARY_MIN,
    _apply_summaries,
    _drop_block_regressions,
    _parts,
    _write_backup,
)
from app.outline_qa.semantic_repair import _candidate_problems

STATE_TYPES = ("relationship", "knowledge", "goal", "power")
_EMPTY_WORDS = ("", "无", "没有", "暂无", "无新信息", "无新增", "none", "null")

STRUCTURE_SYSTEM = (
    "你是网文大纲分析员，只做结构化抽取。没有的字段就留空，不要编。"
    "只输出 JSON，不要解释、不要 Markdown。"
)


def _summary(outline: list[str], chapter: int) -> str:
    if 1 <= chapter <= len(outline):
        return _parts(outline[chapter - 1])[2]
    return ""


def _parse_json_object(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON 对象")
    return json.loads(text[start:end + 1])


def build_structure_prompt(
    title: str,
    outline: list[str],
    start: int,
    end: int,
    *,
    max_chars: int = 220,
) -> str:
    """抽字段提示词；只抽 start–end 内的章。"""
    lines = [
        f"第{chapter}章：{_summary(outline, chapter)[:max_chars]}"
        for chapter in range(start, end + 1)
    ]
    return "\n".join([
        f"《{title}》第 {start}–{end} 章，逐章抽取结构字段。",
        "",
        "字段定义：",
        "- event：本章发生的核心事件（谁做了什么），没有就留空；",
        "- obstacle：主要阻碍，没有就留空；",
        "- decision：主角或关键人物做出的选择，没有就留空；",
        "- cost：这个选择付出的代价，没有就留空；",
        "- new_info：本章新增的事实/规则/线索/身份，只写新出现的；"
        "解释、确认、复述前文、情绪反应都不算；",
        "- state_change：本章改变的状态类别数组，"
        "取值只能是 relationship / knowledge / goal / power；",
        "- resolved：本章明确回收的伏笔标题数组，没有就空数组。",
        "",
        "硬要求：",
        "1. 没有新信息就把 new_info 留空，不要用“确认/解释/反应”凑。",
        "2. 不得编造章纲里没有的事件。",
        "3. 每章只输出一条，不得漏章。",
        "",
        "输出 JSON：",
        '{"chapters":[{"chapter":812,"event":"","obstacle":"","decision":"",'
        '"cost":"","new_info":"","state_change":["knowledge"],"resolved":[]}]}',
        "",
        "章纲：",
        *lines,
    ])


def parse_structure_reply(raw: str, start: int, end: int) -> list[dict]:
    """解析并按章号排序；越界、重复、字段类型错的条目丢弃。"""
    payload = _parse_json_object(raw)
    rows = payload.get("chapters")
    if not isinstance(rows, list):
        raise ValueError("回执缺少 chapters 数组")
    parsed: list[dict] = []
    seen: set[int] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        try:
            chapter = int(item.get("chapter"))
        except (TypeError, ValueError):
            continue
        if chapter < start or chapter > end or chapter in seen:
            continue
        states = item.get("state_change")
        states = states if isinstance(states, list) else []
        cleaned_states = [
            str(value).strip() for value in states
            if str(value).strip() in STATE_TYPES
        ]
        resolved = item.get("resolved")
        resolved = resolved if isinstance(resolved, list) else []
        seen.add(chapter)
        parsed.append({
            "chapter": chapter,
            "event": str(item.get("event") or "").strip(),
            "obstacle": str(item.get("obstacle") or "").strip(),
            "decision": str(item.get("decision") or "").strip(),
            "cost": str(item.get("cost") or "").strip(),
            "new_info": str(item.get("new_info") or "").strip(),
            "state_change": list(dict.fromkeys(cleaned_states)),
            "resolved": [
                str(value).strip() for value in resolved if str(value).strip()
            ],
        })
    parsed.sort(key=lambda row: row["chapter"])
    return parsed


def _blank(value: str) -> bool:
    return str(value or "").strip().lower() in _EMPTY_WORDS


def structure_problems(
    row: dict,
    previous: dict | None = None,
    profile: dict | None = None,
) -> list[str]:
    """按字段判定本章是否空转；返回人类可读原因。"""
    reasons: list[str] = []
    min_types = int((profile or {}).get("min_state_types") or 2)
    if _blank(row.get("event")):
        reasons.append("event 为空：本章没有可陈述的核心事件")
    if _blank(row.get("new_info")):
        reasons.append("new_info 为空：没有新增事实/规则/线索")
    if len(set(row.get("state_change") or [])) < min_types:
        reasons.append(
            f"state_change 不足 {min_types} 类：没有状态推进")
    if previous is not None and not _blank(row.get("decision")):
        left = re.sub(r"\s+", "", str(row.get("decision")))
        right = re.sub(r"\s+", "", str(previous.get("decision")))
        if left and right and left == right:
            reasons.append("decision 与上一章相同：选择没有变化")
    return reasons


def extract_structures(
    provider,
    title: str,
    outline: list[str],
    start: int,
    end: int,
    *,
    temperature: float | None = 0.0,
    profile: dict | None = None,
) -> dict:
    """抽一段章纲的结构字段；返回 rows 与问题章。"""
    prompt = build_structure_prompt(title, outline, start, end)
    raw = provider.chat(STRUCTURE_SYSTEM, prompt, temperature=temperature)
    rows = parse_structure_reply(raw, start, end)
    by_chapter = {row["chapter"]: row for row in rows}
    problems: dict[int, list[str]] = {}
    for chapter in range(start, end + 1):
        row = by_chapter.get(chapter)
        if row is None:
            problems[chapter] = ["结构字段缺失"]
            continue
        reasons = structure_problems(
            row, by_chapter.get(chapter - 1), profile)
        if reasons:
            problems[chapter] = reasons
    usage = getattr(provider, "last_usage", None)
    usage = usage if isinstance(usage, dict) else {}
    return {
        "range": [start, end],
        "rows": rows,
        "problems": problems,
        "missing": [
            chapter for chapter in range(start, end + 1)
            if chapter not in by_chapter
        ],
        "calls": 1,
        "total_tokens": int(usage.get("total_tokens") or 0),
    }


def _characters(project) -> list[dict]:
    bible = getattr(project, "plot_bible", None)
    bible = bible if isinstance(bible, dict) else {}
    agent = bible.get("outline_agent") if isinstance(
        bible.get("outline_agent"), dict) else {}
    return [
        card for card in (agent.get("characters") or [])
        if isinstance(card, dict) and card.get("name")
    ]


def _repair_prompt(
    title: str,
    chapter: int,
    outline: list[str],
    reasons: list[str],
) -> str:
    return "\n".join([
        f"《{title}》第{chapter}章结构化重写。只改这一章。",
        "",
        "本章当前稿：",
        _summary(outline, chapter),
        "",
        "结构问题：",
        *[f"- {reason}" for reason in reasons[:5]],
        "",
        "重写要求：",
        "1. 必须新增一个具体事件或新信息，不能只写解释、确认、群内反应。",
        "2. 主角必须做出与上一章不同的选择，并改变关系/知识/目标/力量中"
        "至少两类。",
        f"3. {SUMMARY_MIN}-{SUMMARY_MAX} 字；至少两个有名有姓的人物。",
        "4. 保留本章在弧/单元中的功能，不得改章号、标题和前后因果。",
        "5. 不要写「转折：」「代价：」「选择：」这类标签。",
        "",
        '输出 JSON：{"chapter":%d,"summary":""}' % chapter,
    ])


def repair_flagged(
    db,
    project,
    provider,
    start: int,
    end: int,
    flags: dict[int, list[str]],
    *,
    max_chapters: int = 10,
    backup_dir: Path | None = None,
) -> dict:
    """按“章号 → 原因”定向重写；候选稿过校验才写回。"""
    outline = [str(item) for item in (getattr(project, "outline", None) or [])]
    start = max(1, int(start))
    end = min(len(outline), int(end))
    targets = {
        chapter: reasons for chapter, reasons in flags.items()
        if start <= chapter <= end and reasons
    }
    if not targets:
        return {"status": "clean", "fixed": [], "rejected": {}, "calls": 0}
    backup = _write_backup(
        project, outline, getattr(project, "plot_bible", {}) or {},
        start, end, backup_dir, "structure")
    bible = getattr(project, "plot_bible", None)
    bible = bible if isinstance(bible, dict) else {}
    characters = _characters(project)
    titles = {
        chapter: title
        for chapter, title, _ in (_parts(line) for line in outline)
        if chapter is not None
    }
    proposals: dict[int, str] = {}
    rejected: dict[int, list[str]] = {}
    calls = 0
    for chapter in sorted(targets)[:max(1, int(max_chapters))]:
        try:
            raw = provider.chat(
                "你是网文大纲主编。只输出 JSON。",
                _repair_prompt(
                    str(getattr(project, "title", "") or ""),
                    chapter, outline, targets[chapter],
                ),
            )
            calls += 1
            payload = _parse_json_object(str(raw or ""))
        except Exception as exc:  # noqa: BLE001
            rejected[chapter] = [f"调用/解析失败：{type(exc).__name__}: {exc}"]
            continue
        summary = str(payload.get("summary") or "").strip()
        reasons = _candidate_problems(
            chapter, summary, outline, start, end, characters, [])
        if reasons:
            rejected[chapter] = reasons
            continue
        proposals[chapter] = summary
    _drop_block_regressions(outline, start, end, proposals, rejected)
    if proposals:
        _apply_summaries(db, project, bible, outline, proposals, titles)
    return {
        "status": "repaired" if proposals else "no_change",
        "fixed": sorted(proposals),
        "rejected": rejected,
        "calls": calls,
        "backup": backup,
    }


def structure_gate(
    db,
    project,
    provider,
    start: int,
    end: int,
    *,
    max_chapters: int = 10,
    backup_dir: Path | None = None,
    profile: dict | None = None,
) -> dict:
    """抽字段 → 标记 → 重写 → 复抽；返回两轮报告。"""
    outline = [str(item) for item in (getattr(project, "outline", None) or [])]
    start = max(1, int(start))
    end = min(len(outline), int(end))
    if end - start + 1 < 2:
        return {"status": "skipped", "reason": "区间太短"}
    title = str(getattr(project, "title", "") or "")
    before = extract_structures(
        provider, title, outline, start, end, profile=profile)
    repair = repair_flagged(
        db, project, provider, start, end, before["problems"],
        max_chapters=max_chapters, backup_dir=backup_dir,
    )
    after = {
        "problems": before["problems"],
        "missing": before["missing"],
        "calls": 0,
    }
    if repair["fixed"]:
        outline = [
            str(item) for item in (getattr(project, "outline", None) or [])
        ]
        after = extract_structures(
            provider, title, outline, start, end, profile=profile)
    return {
        "status": repair["status"],
        "before": {
            "problems": before["problems"],
            "missing": before["missing"],
            "calls": before["calls"],
        },
        "repair": repair,
        "after": {
            "problems": after["problems"],
            "missing": after["missing"],
            "calls": after["calls"],
        },
        "remaining": len(after["problems"]),
    }
