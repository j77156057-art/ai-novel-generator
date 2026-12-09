# -*- coding: utf-8 -*-
"""语义去重：规划、解析与纯函数合并。

边界：
- 本模块只做规划与合并，不写数据库；
- 写库由 `backend/tools/outline_qa/dedup_io.py` 负责；
- 只改标题/概要，不增删章节，不改前 N 章前缀。
"""
from __future__ import annotations

import copy
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROMPT_VERSION = "dedup-v1"
DEFAULT_BATCH = 15
DEFAULT_MAX_CHAPTERS = 60
DEFAULT_CONTEXT = 3
#: 单轮改写硬上限：超过 60 章的成本与风险都不可控。
HARD_MAX_CHAPTERS = 60
#: 每个项目保留的最近快照份数；<=0 表示不清理。
DEFAULT_BACKUP_KEEP = 20

#: 可切换的支线；按章号轮换，避免所有改写都落在同一条线上。
THREADS = (
    "跑单群与异常订单",
    "甜甜奶茶店与空杯墙",
    "周大勇女儿的手术与欠款",
    "赵小满的新骑手线",
    "李想/常客与看墙",
    "老赵/老钱的旧账",
    "老葛儿子学费",
    "小郑的未结",
    "灰伞人与九十九只杯",
    "顾长生的旧账与接伞规则",
    "改命者的佣金",
    "墙里的时间与林父",
    "第三店开业",
)

SYSTEM = (
    "你是网文大纲主编，负责把注水/重复章节改写成有实质推进的章节。"
    "只输出 JSON，不要解释、不要 Markdown。"
)

_ALLOWED_TYPES = frozenset({
    "filler", "repetitive", "semantic_duplicate",
    "plot_hole", "character", "timeline",
})
_LINE_RE = re.compile(r"^第(\d+)章《([^》]*)》[：:](.*)$", re.S)


def _parse_json_object(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON 对象")
    return json.loads(text[start:end + 1])


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _issue_dict(item: Any) -> dict:
    if hasattr(item, "to_dict"):
        return item.to_dict()
    return dict(item) if isinstance(item, dict) else {}


def select_targets(
    issues: list[Any],
    *,
    max_chapters: int = DEFAULT_MAX_CHAPTERS,
) -> list[dict]:
    """从审计问题里选出要改写的章节；high 优先，再按章号。"""
    by_chapter: dict[int, list[dict]] = {}
    for raw in issues:
        issue = _issue_dict(raw)
        chapter = _as_int(issue.get("chapter"))
        severity = str(issue.get("severity") or "")
        issue_type = str(issue.get("type") or "")
        if chapter is None or chapter < 1:
            continue
        if severity not in ("high", "medium"):
            continue
        if issue_type not in _ALLOWED_TYPES:
            continue
        by_chapter.setdefault(chapter, []).append(issue)

    rank = {"high": 0, "medium": 1}
    ordered = sorted(
        by_chapter.items(),
        key=lambda pair: (
            min(rank.get(str(i.get("severity")), 9) for i in pair[1]),
            pair[0],
        ),
    )
    selected = ordered[:min(max(1, max_chapters), HARD_MAX_CHAPTERS)]
    selected.sort(key=lambda pair: pair[0])
    targets = []
    for index, (chapter, rows) in enumerate(selected):
        targets.append({
            "chapter": chapter,
            "issues": rows,
            "thread": THREADS[(chapter - 1) % len(THREADS)],
        })
    return targets


def build_dedup_prompt(
    title: str,
    outline: list[str],
    characters: list[dict] | None,
    targets: list[dict],
    *,
    context: int = DEFAULT_CONTEXT,
    max_chars: int = 180,
) -> str:
    """为一批目标章拼改写提示词；上下文用于衔接，只要求改目标章。"""
    chapters = [int(target["chapter"]) for target in targets]
    lo = max(1, min(chapters) - context)
    hi = min(len(outline), max(chapters) + context)
    lines = []
    for chapter in range(lo, hi + 1):
        mark = "【需改】" if chapter in chapters else "【上下文】"
        lines.append(f"{mark}{str(outline[chapter - 1])[:max_chars]}")

    issue_lines = []
    for target in targets:
        chapter = int(target["chapter"])
        issue_lines.append(f"第{chapter}章 强制支线：{target['thread']}")
        for issue in target["issues"]:
            issue_lines.append(
                f"  - {issue.get('type')}/{issue.get('severity')}："
                f"{issue.get('reason')}"
                f"（建议：{issue.get('suggestion') or '无'}）"
            )

    people = "、".join(
        f"{card.get('name')}（{str(card.get('role') or '')[:30]}）"
        for card in (characters or [])
        if isinstance(card, dict) and card.get("name")
    )
    return "\n".join([
        f"《{title}》 章纲去重改写（{PROMPT_VERSION}）",
        f"人物：{people or '未提供'}",
        "",
        "审计指出的问题与强制支线：",
        *issue_lines,
        "",
        "要求：",
        "1. 只输出标记【需改】的章节，章号不变；summary 50~90 字。",
        "2. 每章至少一个新信息：新订单、新规则、新代价、新障碍或人物新决定。",
        "3. 不得复述上一章已发生的动作、解释或决定；相邻重复必须换到指定支线。",
        "4. 标题 2~6 字，不得与相邻章同名；与上下文自然衔接，不新增矛盾设定。",
        "5. 不要用「X说」连续转述；让人物做选择、付代价。",
        "",
        "输出 JSON：",
        '{"events":[{"chapter":123,"title":"","summary":""}]}',
        "",
        "章纲与上下文：",
        *lines,
    ])


def parse_dedup_response(raw: str, targets: set[int]) -> dict[int, dict]:
    """解析改写回执；只接受目标章、非空概要、合理长度。"""
    payload = _parse_json_object(raw)
    rows = payload.get("events")
    proposals: dict[int, dict] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        chapter = _as_int(row.get("chapter"))
        if chapter is None or chapter not in targets:
            continue
        summary = str(row.get("summary") or "").strip()
        if not summary or len(summary) > 200:
            continue
        title = str(row.get("title") or "").strip()
        proposals[chapter] = {
            "title": title[:12],
            "summary": summary,
        }
    return proposals


def plan_dedup(
    provider,
    title: str,
    outline: list[str],
    characters: list[dict] | None,
    issues: list[Any],
    *,
    batch_size: int = DEFAULT_BATCH,
    max_chapters: int = DEFAULT_MAX_CHAPTERS,
    context: int = DEFAULT_CONTEXT,
    retries: int = 1,
) -> dict[str, Any]:
    """分块生成改写提案；只调模型，不写库。"""
    targets = select_targets(issues, max_chapters=max_chapters)
    if not targets:
        return {
            "targets": [],
            "proposals": {},
            "chunks": 0,
            "failed_batches": [],
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "model": str(getattr(provider, "model", "") or ""),
            "elapsed_seconds": 0.0,
        }
    proposals: dict[int, dict] = {}
    failed_batches: list[list[int]] = []
    chunks = 0
    calls = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    started = time.perf_counter()
    for start in range(0, len(targets), max(1, batch_size)):
        batch = targets[start:start + max(1, batch_size)]
        chapters = {int(target["chapter"]) for target in batch}
        prompt = build_dedup_prompt(
            title, outline, characters, batch, context=context)
        parsed: dict[int, dict] = {}
        succeeded = False
        for attempt in range(retries + 1):
            try:
                calls += 1
                raw = provider.chat(SYSTEM, prompt)
                usage = getattr(provider, "last_usage", None)
                if isinstance(usage, dict):
                    prompt_tokens += int(usage.get("prompt_tokens") or 0)
                    completion_tokens += int(usage.get("completion_tokens") or 0)
                    total_tokens += int(usage.get("total_tokens") or 0)
                parsed = parse_dedup_response(raw, chapters)
                succeeded = True
                break
            except Exception:  # noqa: BLE001 —— 单批失败不拖垮整轮
                if attempt >= retries:
                    failed_batches.append(sorted(chapters))
        if succeeded:
            proposals.update(parsed)
        chunks += 1

    # 标题撞邻居时退回旧标题，避免去重同时引入新的相邻同名。
    for chapter, proposal in proposals.items():
        current = _current_title(outline, chapter)
        neighbor_titles = {
            _current_title(outline, chapter - 1),
            _current_title(outline, chapter + 1),
        }
        if proposal["title"] and (
            proposal["title"] in neighbor_titles
            or proposal["title"] == current
        ):
            proposal["title"] = ""

    return {
        "targets": targets,
        "proposals": proposals,
        "chunks": chunks,
        "failed_batches": failed_batches,
        "calls": calls,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "model": str(getattr(provider, "model", "") or ""),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
    }


def _current_title(outline: list[str], chapter: int) -> str:
    if chapter < 1 or chapter > len(outline):
        return ""
    matched = _LINE_RE.match(str(outline[chapter - 1]))
    return matched.group(2) if matched else ""


def merge_dedup(
    outline: list[str],
    bible: dict,
    proposals: dict[int, dict],
) -> tuple[list[str], dict, list[int], list[int]]:
    """纯函数合并：只改目标章标题/概要，同步 events/timeline。

    返回 `(新章纲, 新bible, 已应用章号, 跳过章号)`，不修改入参。
    """
    new_outline = [str(item) for item in outline]
    new_bible = copy.deepcopy(bible if isinstance(bible, dict) else {})
    applied: list[int] = []
    skipped: list[int] = []

    for chapter in sorted(proposals):
        if chapter < 1 or chapter > len(new_outline):
            skipped.append(chapter)
            continue
        matched = _LINE_RE.match(new_outline[chapter - 1])
        if not matched:
            skipped.append(chapter)
            continue
        old_title = matched.group(2)
        proposal = proposals[chapter]
        summary = str(proposal.get("summary") or "").strip()
        if not summary:
            skipped.append(chapter)
            continue
        title = str(proposal.get("title") or "").strip() or old_title
        new_outline[chapter - 1] = f"第{chapter}章《{title}》：{summary}"
        applied.append(chapter)

    agent = new_bible.get("outline_agent")
    if not isinstance(agent, dict):
        agent = {}
        new_bible["outline_agent"] = agent
    events = [e for e in (agent.get("events") or []) if isinstance(e, dict)]
    for event in events:
        chapter = _as_int(event.get("chapter"))
        if chapter in proposals and chapter in applied:
            event["title"] = _title_of(new_outline, chapter)
            event["summary"] = proposals[chapter]["summary"]
    agent["events"] = events

    timeline = [t for t in (agent.get("timeline") or []) if isinstance(t, dict)]
    for item in timeline:
        chapter = _as_int(item.get("chapter"))
        if chapter in proposals and chapter in applied:
            item["event"] = proposals[chapter]["summary"][:40]
    agent["timeline"] = timeline

    return new_outline, new_bible, applied, skipped


def _title_of(outline: list[str], chapter: int) -> str:
    matched = _LINE_RE.match(str(outline[chapter - 1]))
    return matched.group(2) if matched else ""


def write_backup(
    backup_dir: str | Path,
    project_id: int,
    outline: list[str],
    bible: dict,
    *,
    prefix: str = "before_dedup",
    keep: int = DEFAULT_BACKUP_KEEP,
) -> str:
    """写回滚快照；返回文件路径。

    快照按日期分目录：`<backup_dir>/<YYYY-MM-DD>/`。写完后只保留该项目
    最近 `keep` 份快照（跨日期目录统计），`keep<=0` 表示不清理。
    """
    base_dir = Path(backup_dir)
    stamp = datetime.now(timezone.utc)
    target_dir = base_dir / stamp.strftime("%Y-%m-%d")
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / (
        f"project{project_id}_{prefix}_{stamp.strftime('%Y%m%d-%H%M%S-%f')}.json"
    )
    path.write_text(json.dumps(
        {"outline": outline, "plot_bible": bible},
        ensure_ascii=False, indent=1,
    ), encoding="utf-8")
    _prune_backups(base_dir, project_id, keep=keep)
    return str(path)


def _prune_backups(base_dir: Path, project_id: int, *, keep: int) -> None:
    """只清理本模块命名的项目快照，避免误删手工备份。"""
    if keep <= 0:
        return
    files = sorted(
        base_dir.rglob(f"project{project_id}_*.json"),
        key=lambda item: item.stat().st_mtime,
    )
    for path in files[:-keep]:
        try:
            path.unlink()
        except OSError:
            # 清理失败不影响本次快照落盘；下次写入会再试。
            continue
