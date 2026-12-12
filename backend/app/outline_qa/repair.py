# -*- coding: utf-8 -*-
"""语义审计后的定向修复：把重复/漏洞章节改写成有推进的版本。

边界：只改写指定章节，不增删章节；写库前自动备份。调用方负责决定
何时跑（建议每 100 章一次），本模块不主动调度。
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.outline_qa.audit import audit_outline
from app.plot_state import audit_chapters
from app.plot_state.audit import audit_blocks
from app.plot_state.novelty import char_bigrams, jaccard

SUMMARY_MIN = 150
SUMMARY_MAX = 280
BATCH_SIZE = 5
MAX_CHAPTERS = 20
BLOCK_SIZE = 10
TITLE_RE = re.compile(r"^第(\d+)章《([^》]*)》[：:](.*)$", re.S)
#: 块配额缺口对应的修复要求。
QUOTA_LABELS = {
    "relationship": "关系变化（信任/背叛/结盟/决裂）",
    "knowledge": "知识/真相（发现/查清/确认）",
    "goal": "目标/计划（决定/改变计划/接下任务）",
    "reversal": "反转（意外翻盘/真相反打/局势逆转）",
    "core": "核心状态（目标/关系/知识/力量，任选至少两类）",
}


def _characters(bible: dict) -> list[dict]:
    agent = (
        bible.get("outline_agent")
        if isinstance(bible.get("outline_agent"), dict) else {}
    )
    top = [item for item in (bible.get("characters") or []) if isinstance(item, dict)]
    agent_cards = [
        item for item in (agent.get("characters") or []) if isinstance(item, dict)
    ]
    return top if len(top) >= len(agent_cards) else agent_cards


def _parse_json_object(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON 对象")
    return json.loads(text[start:end + 1])


def _parts(line: str) -> tuple[int | None, str, str]:
    matched = TITLE_RE.match(str(line))
    if not matched:
        return None, "", str(line)
    return int(matched.group(1)), matched.group(2), matched.group(3)


def _fit_summary(text: str, limit: int = SUMMARY_MAX) -> str:
    """模型偶尔超长；按句子边界压回上限，避免整条候选被丢弃。"""
    if len(text) <= limit:
        return text
    parts = re.split(r"(?<=[。！？])", text)
    out = ""
    for part in parts:
        if len(out) + len(part) > limit:
            break
        out += part
    out = out.strip()
    if len(out) < SUMMARY_MIN:
        out = text[:limit].rstrip("，、；：") + "。"
    return out


def _block_report(
    outline: list[str],
    block_start: int,
    block_end: int,
    *,
    override: dict[int, str] | None = None,
) -> dict | None:
    """审计一个 10 章块；``override`` 用于在写库前试算候选稿。"""
    texts = []
    for chapter in range(block_start, block_end + 1):
        if override and chapter in override:
            texts.append(override[chapter])
        else:
            texts.append(_parts(outline[chapter - 1])[2])
    if not texts:
        return None
    report = audit_chapters(texts, start_chapter=block_start)
    blocks = audit_blocks(report, block_size=len(texts))
    return blocks[0] if blocks else None


def _range_blocks(
    outline: list[str],
    start: int,
    end: int,
) -> list[dict]:
    """按生产边界切块：从 ``start`` 起每 10 章一块。"""
    blocks = []
    for block_start in range(start, end + 1, BLOCK_SIZE):
        block_end = min(block_start + BLOCK_SIZE - 1, end)
        block = _block_report(outline, block_start, block_end)
        if block is not None:
            blocks.append(block)
    return blocks


def _block_missing(block: dict) -> list[str]:
    """列出该块还缺哪些配额（含流程章超限时的 ``core``）。"""
    length = int(block.get("length") or 0)
    quotas = {
        "relationship": max(1, round(length * 0.3)),
        "knowledge": max(1, round(length * 0.3)),
        "goal": max(1, round(length * 0.2)),
        "reversal": max(1, round(length * 0.2)),
    }
    counts = block.get("counts") or {}
    missing = [
        key for key, quota in quotas.items()
        if int(counts.get(key) or 0) < quota
    ]
    max_procedural = max(1, round(length * 0.2))
    if (
        int(block.get("procedural") or 0) > max_procedural
        or int(block.get("max_procedural_run") or 0) > 2
    ):
        missing.append("core")
    return missing


def _drop_block_regressions(
    outline: list[str],
    start: int,
    end: int,
    proposals: dict[int, str],
    rejected: dict[int, list[str]],
) -> None:
    """修复前达标、修复后不达标的块，撤回该块全部提案。

    定向修复只看单章，容易把块里最后一处「反转/关系」改没；这里用
    块级试算兜底，保证修复不会把已达标块改坏。
    """
    for block in _range_blocks(outline, start, end):
        if not block.get("ok"):
            continue
        chapters = [
            chapter for chapter in range(block["start"], block["end"] + 1)
            if chapter in proposals
        ]
        if not chapters:
            continue
        candidate = _block_report(
            outline, block["start"], block["end"], override=proposals)
        if candidate is None or candidate.get("ok"):
            continue
        reason = "修复会破坏 10 章块配额：" + "；".join(candidate["failures"])
        for chapter in chapters:
            proposals.pop(chapter, None)
            rejected[chapter] = [reason]


def _select_targets(issues: list[dict], *, max_chapters: int) -> list[dict]:
    by_chapter: dict[int, list[dict]] = {}
    for item in issues:
        try:
            chapter = int(item.get("chapter"))
        except (TypeError, ValueError):
            continue
        if chapter < 1:
            continue
        by_chapter.setdefault(chapter, []).append(item)
    rank = {"high": 0, "medium": 1}
    ordered = sorted(
        by_chapter.items(),
        key=lambda pair: (
            min(rank.get(str(i.get("severity")), 9) for i in pair[1]),
            pair[0],
        ),
    )
    return [
        {"chapter": chapter, "issues": rows}
        for chapter, rows in ordered[:min(max(1, max_chapters), MAX_CHAPTERS)]
    ]


def _prompt(
    title: str,
    outline: list[str],
    characters: list[dict],
    batch: list[dict],
    *,
    radius: int = 2,
) -> str:
    chapters = [item["chapter"] for item in batch]
    lo = max(1, min(chapters) - radius)
    hi = min(len(outline), max(chapters) + radius)
    context = []
    for chapter in range(lo, hi + 1):
        mark = "【需改】" if chapter in chapters else "【上下文】"
        context.append(f"{mark}{str(outline[chapter - 1])[:220]}")
    people = "、".join(
        f"{card.get('name')}（{str(card.get('role') or '')[:16]}）"
        for card in characters
        if isinstance(card, dict) and card.get("name")
    )
    issue_lines = []
    for item in batch:
        chapter = item["chapter"]
        issue_lines.append(f"第{chapter}章：")
        for issue in item["issues"][:4]:
            issue_lines.append(
                f"  - {issue.get('type')}/{issue.get('severity')}："
                f"{issue.get('reason')}"
                f"（建议：{str(issue.get('suggestion') or '无')[:60]}）"
            )
    return "\n".join([
        f"《{title}》章纲定向修复。只改写【需改】章节，【上下文】只用于衔接。",
        f"人物：{people or '未提供'}",
        "",
        "审计问题：",
        *issue_lines,
        "",
        "要求：",
        "1. 只输出【需改】章节，章号不变；summary 150-280 字。",
        "2. 必须解决指定问题：删除与相邻章重复的动作/决定；补上缺失因果；"
        "修正人物状态或时间锚点。",
        "3. 每章至少两类核心状态：目标/关系/知识/力量；不要只写动作和环境。",
        "4. 不得与上下文矛盾；不得新增重要人物；不得改变未要求修改的事实。",
        "5. 不要写「转折：」「代价：」这类标签；标题保持原样。",
        "",
        '输出 JSON：{"events":[{"chapter":123,"title":"","summary":""}]}',
        "",
        "章纲与上下文：",
        *context,
    ])


def _validate(
    chapter: int,
    summary: str,
    outline: list[str],
    titles: dict[int, str],
    *,
    min_chars: int = SUMMARY_MIN,
) -> list[str]:
    reasons = []
    if not (min_chars <= len(summary) <= SUMMARY_MAX):
        reasons.append(f"summary {len(summary)} 字，要求 {min_chars}-{SUMMARY_MAX}")
    for tag in ("转折：", "代价：", "选择：", "目标："):
        if tag in summary:
            reasons.append(f"出现标签「{tag}」")
            break
    report = audit_chapters([summary], start_chapter=chapter)
    if len(report.chapters[0].core_categories) < 2:
        reasons.append("核心状态不足 2 类")
    prev = _parts(outline[chapter - 2])[2] if chapter > 1 else ""
    nxt = _parts(outline[chapter])[2] if chapter < len(outline) else ""
    if prev and jaccard(char_bigrams(summary), char_bigrams(prev)) >= 0.55:
        reasons.append("与上一章相似度过高")
    if nxt and jaccard(char_bigrams(summary), char_bigrams(nxt)) >= 0.55:
        reasons.append("与下一章相似度过高")
    title = titles.get(chapter) or ""
    if title and len(title) > 12:
        reasons.append("标题过长")
    return reasons


def _write_backup(
    project,
    outline: list[str],
    bible: dict,
    start: int,
    end: int,
    backup_dir: Path | None,
    prefix: str,
) -> str | None:
    if backup_dir is None:
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    path = backup_dir / f"{prefix}_{project.id}_{stamp}.json"
    path.write_text(
        json.dumps(
            {
                "project_id": project.id,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "start": start,
                "end": end,
                "outline": outline,
                "plot_bible": bible,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return str(path)


def _apply_summaries(
    db,
    project,
    bible: dict,
    outline: list[str],
    summaries: dict[int, str],
    titles: dict[int, str],
) -> None:
    """把通过的改写写回 outline / events / timeline，并提交。"""
    bible = copy.deepcopy(bible)
    agent = (
        bible.get("outline_agent")
        if isinstance(bible.get("outline_agent"), dict) else {}
    )
    events = [dict(item) for item in (agent.get("events") or []) if isinstance(item, dict)]
    timeline = [dict(item) for item in (agent.get("timeline") or []) if isinstance(item, dict)]
    event_by_chapter = {
        int(item.get("chapter")): item for item in events
        if str(item.get("chapter") or "").isdigit()
    }
    timeline_by_chapter = {
        int(item.get("chapter")): item for item in timeline
        if str(item.get("chapter") or "").isdigit()
    }
    for chapter, summary in summaries.items():
        title = titles.get(chapter) or f"第{chapter}章"
        outline[chapter - 1] = f"第{chapter}章《{title}》：{summary}"
        event = event_by_chapter.get(chapter)
        if event is not None:
            event["summary"] = summary
        else:
            events.append({"chapter": chapter, "title": title, "summary": summary})
        item = timeline_by_chapter.get(chapter)
        if item is not None:
            item["event"] = summary[:40]
    events.sort(key=lambda item: int(item.get("chapter") or 0))
    timeline.sort(key=lambda item: int(item.get("chapter") or 0))
    project.outline = outline
    from app.plot_state import audit_outline as audit_text

    bible["outline_agent"] = {
        **agent,
        "events": events,
        "timeline": timeline,
        "plot_state": audit_text(outline).summary(),
    }
    # JSON 列必须显式换成一个**新对象**才会被判脏；
    # 这里不用 ORM 的脏标记，保证 outline_qa 核心包不依赖数据库层。
    project.plot_bible = json.loads(json.dumps(bible, ensure_ascii=False))
    db.commit()


def repair_range(
    db,
    project,
    provider,
    start: int,
    end: int,
    *,
    max_chapters: int = MAX_CHAPTERS,
    backup_dir: Path | None = None,
) -> dict:
    """审计并修复 ``[start, end]``；返回报告，不抛出业务异常。"""
    outline = [str(item) for item in (project.outline or [])]
    start = max(1, int(start))
    end = min(len(outline), int(end))
    if end - start + 1 < 20:
        return {"status": "skipped", "reason": "区间太短"}
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    characters = _characters(bible)
    audit = audit_outline(
        provider,
        str(project.title or ""),
        outline,
        start=start,
        end=end,
        characters=characters,
        chunk_size=40,
        overlap=5,
        severities=("high", "medium"),
    )
    issues = [item.to_dict() for item in audit["issues"]]
    targets = _select_targets(issues, max_chapters=max_chapters)
    if not targets:
        return {
            "status": "clean",
            "audited": len(issues),
            "repaired": [],
            "calls": audit["calls"],
            "issues": issues,
        }

    backup_path = _write_backup(
        project, outline, bible, start, end, backup_dir, "repair")

    titles = {
        chapter: title
        for chapter, title, _ in (_parts(line) for line in outline)
        if chapter is not None
    }
    proposals: dict[int, str] = {}
    rejected: dict[int, list[str]] = {}
    calls = audit["calls"]
    for offset in range(0, len(targets), BATCH_SIZE):
        batch = targets[offset:offset + BATCH_SIZE]
        try:
            raw = provider.chat("你是网文大纲主编。只输出 JSON。",
                                _prompt(str(project.title or ""), outline,
                                        characters, batch))
            calls += 1
            payload = _parse_json_object(str(raw or ""))
        except Exception:  # noqa: BLE001 - 单批失败不阻断
            continue
        for row in payload.get("events") or []:
            if not isinstance(row, dict):
                continue
            try:
                chapter = int(row.get("chapter"))
            except (TypeError, ValueError):
                continue
            if chapter not in {item["chapter"] for item in batch}:
                continue
            summary = str(row.get("summary") or "").strip()
            reasons = _validate(chapter, summary, outline, titles)
            if reasons:
                rejected[chapter] = reasons
                continue
            proposals[chapter] = summary

    # 单章都合规，但同一块里多处改写可能把配额改没；块级兜底撤回。
    _drop_block_regressions(outline, start, end, proposals, rejected)

    if not proposals:
        return {
            "status": "no_change",
            "audited": len(issues),
            "repaired": [],
            "rejected": rejected,
            "calls": calls,
            "backup": str(backup_path) if backup_path else None,
        }

    _apply_summaries(db, project, bible, outline, proposals, titles)

    return {
        "status": "repaired",
        "audited": len(issues),
        "repaired": sorted(proposals),
        "rejected": rejected,
        "calls": calls,
        "backup": str(backup_path) if backup_path else None,
    }


def _quota_prompt(
    title: str,
    outline: list[str],
    characters: list[dict],
    block: dict,
    missing: list[str],
    chapter: int,
) -> str:
    counts = block.get("counts") or {}
    labels = "、".join(QUOTA_LABELS.get(key, key) for key in missing)
    context = []
    for item in range(max(1, block["start"] - 1), min(len(outline), block["end"] + 1) + 1):
        mark = "【需改】" if item == chapter else "【上下文】"
        context.append(f"{mark}{str(outline[item - 1])[:220]}")
    people = "、".join(
        f"{card.get('name')}（{str(card.get('role') or '')[:16]}）"
        for card in characters
        if isinstance(card, dict) and card.get("name")
    )
    return "\n".join([
        f"《{title}》10 章块配额修复。只改写第{chapter}章，其他章只作上下文。",
        f"人物：{people or '未提供'}",
        (
            f"块 {block['start']}-{block['end']} 当前计数："
            f"关系 {counts.get('relationship', 0)}、"
            f"知识 {counts.get('knowledge', 0)}、"
            f"目标 {counts.get('goal', 0)}、"
            f"反转 {counts.get('reversal', 0)}、"
            f"流程章 {block.get('procedural', 0)}。"
        ),
        f"本块缺口：{labels}。",
        "",
        "要求：",
        "1. 保留原章事实、人物、因果与标题，不新增重要人物。",
        "2. 必须在第{}章补上缺口对应的状态变化；反转要用「却/没想到/反被/"
        "原来」等自然表达，不能只写计划或动作。".format(chapter),
        "3. summary 150-280 字；至少两类核心状态；不得与上下文矛盾。",
        "4. 不要写「转折：」「代价：」这类标签。",
        "",
        '输出 JSON：{"events":[{"chapter":%d,"summary":""}]}' % chapter,
        "",
        "章纲与上下文：",
        *context,
    ])


def repair_block_quotas(
    db,
    project,
    provider,
    start: int,
    end: int,
    *,
    max_blocks: int = 10,
    attempts_per_block: int = 3,
    min_chars: int = SUMMARY_MIN,
    backup_dir: Path | None = None,
) -> dict:
    """按 10 章块补齐配额缺口（关系/知识/目标/反转/核心状态）。

    与 ``repair_range`` 的区别：这里不跑语义审计，只做确定性块审计；
    每个缺口块最多试 ``attempts_per_block`` 个候选章，改写后必须让整块
    达标才写库。用于修复「定向改写把配额改没」以及生成后的残留缺口。
    """
    outline = [str(item) for item in (project.outline or [])]
    start = max(1, int(start))
    end = min(len(outline), int(end))
    if end < start:
        return {"status": "skipped", "reason": "区间为空"}
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    characters = _characters(bible)
    titles = {
        chapter: title
        for chapter, title, _ in (_parts(line) for line in outline)
        if chapter is not None
    }
    blocks = _range_blocks(outline, start, end)
    failed = [block for block in blocks if not block.get("ok")]
    if not failed:
        return {
            "status": "clean",
            "blocks": len(blocks),
            "failed": [],
            "repaired": [],
            "rejected": {},
            "calls": 0,
        }

    backup_path = _write_backup(
        project, outline, bible, start, end, backup_dir, "quota")

    repaired: dict[int, str] = {}
    rejected: dict[int, list[str]] = {}
    calls = 0
    for block in failed[:max_blocks]:
        missing = _block_missing(block)
        if not missing:
            continue
        # 优先改状态最少、且还没覆盖缺口类别的章，减少对主线的扰动。
        candidates = sorted(
            range(block["start"], block["end"] + 1),
            key=lambda chapter: (
                len(audit_chapters(
                    [_parts(outline[chapter - 1])[2]],
                    start_chapter=chapter,
                ).chapters[0].categories),
                chapter,
            ),
        )
        for chapter in candidates[:attempts_per_block]:
            try:
                raw = provider.chat(
                    "你是网文大纲主编。只输出 JSON。",
                    _quota_prompt(
                        str(project.title or ""), outline, characters,
                        block, missing, chapter,
                    ),
                )
                calls += 1
                payload = _parse_json_object(str(raw or ""))
            except Exception:  # noqa: BLE001 - 单章失败换下一章
                continue
            summary = ""
            for row in payload.get("events") or []:
                if not isinstance(row, dict):
                    continue
                try:
                    row_chapter = int(row.get("chapter"))
                except (TypeError, ValueError):
                    continue
                if row_chapter == chapter:
                    summary = str(row.get("summary") or "").strip()
                    break
            if not summary:
                continue
            summary = _fit_summary(summary)
            reasons = _validate(
                chapter, summary, outline, titles, min_chars=min_chars)
            candidate = _block_report(
                outline, block["start"], block["end"],
                override={chapter: summary},
            )
            if candidate is None or not candidate.get("ok"):
                failures = candidate["failures"] if candidate else ["块审计失败"]
                reasons.append("块配额仍未达标：" + "；".join(failures))
            if reasons:
                rejected[chapter] = reasons
                continue
            outline[chapter - 1] = (
                f"第{chapter}章《{titles.get(chapter) or f'第{chapter}章'}》：{summary}"
            )
            repaired[chapter] = summary
            break

    if not repaired:
        return {
            "status": "no_change",
            "blocks": len(blocks),
            "failed": [
                {
                    "range": [block["start"], block["end"]],
                    "failures": block["failures"],
                }
                for block in failed
            ],
            "repaired": [],
            "rejected": rejected,
            "calls": calls,
            "backup": backup_path,
        }

    _apply_summaries(db, project, bible, outline, repaired, titles)
    remaining = [
        block for block in _range_blocks(outline, start, end)
        if not block.get("ok")
    ]
    return {
        "status": "repaired",
        "blocks": len(blocks),
        "failed": [
            {
                "range": [block["start"], block["end"]],
                "failures": block["failures"],
            }
            for block in failed
        ],
        "remaining": [
            {
                "range": [block["start"], block["end"]],
                "failures": block["failures"],
            }
            for block in remaining
        ],
        "repaired": sorted(repaired),
        "rejected": rejected,
        "calls": calls,
        "backup": backup_path,
    }
