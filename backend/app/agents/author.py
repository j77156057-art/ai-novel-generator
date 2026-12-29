# -*- coding: utf-8 -*-
"""作者 Agent 与它的两个下派角色：大纲 Agent / 写手 Agent。

分工（2026-12-05 多 Agent 分化）：

- **大纲 Agent**：只做规划。确保当前章的大纲/章纲存在，缺就补；
  它不写正文，也不改设定。
- **写手 Agent**：只写正文。调用既有生成引擎，不改大纲、不改设定。
- **作者 Agent**：只编排与汇总。先大纲、后写手，把两段产物打包上报
  给助理 Agent。

纪律：大纲缺失或缺当前章章纲时，作者 Agent 直接 `blocked`，
绝不让写手在没有章纲的情况下开写——那正是「第一章就完结」类漂移的入口。
"""
from __future__ import annotations

import json
import logging
import re

from sqlalchemy import select

from app.models import Project
from app.plot_state import STATE_CONTRACT, audit_outline
from app.agents.contracts import build_author_handoffs
from app.agents.mission import plan_mission
from app.generation.continuity_brief import written_continuity_brief


def _chapter_ordinal(label: str | None) -> int | None:
    if not label:
        return None
    import re

    matched = re.search(r"第\s*(\d+)\s*章", str(label))
    if matched:
        return int(matched.group(1))
    digits = re.search(r"\d+", str(label))
    return int(digits.group(0)) if digits else None


def _has_chapter_outline(project: Project, chapter: int) -> bool:
    """`project.outline` 里是否已有该章条目（字符串或 dict 两种形态都认）。"""
    for item in project.outline or []:
        if isinstance(item, dict):
            try:
                if int(item.get("chapter") or item.get("chapter_no") or 0) == chapter:
                    return True
            except (TypeError, ValueError):
                pass
            text = json.dumps(item, ensure_ascii=False)
        else:
            text = str(item)
        if f"第{chapter}章" in text:
            return True
    return False


#: 单次规划的最大章数。1000 章一次性输出会被截断；超过这个数就分批，
#: 每批只带上一批结尾做衔接，格式更稳，单次 token 也可控。
_FULL_OUTLINE_CHUNK = 200
#: 全书大纲章数上限：300 万字 / 3000 字 ≈ 1000 章，留 20% 余量。
MAX_FULL_OUTLINE_CHAPTERS = 1200


def _default_chapter_count(project: Project) -> int:
    total = int(project.target_length or 0)
    per = int(project.generation_length or 0) or 3000
    if total:
        return max(
            1, min(int(total / per), MAX_FULL_OUTLINE_CHAPTERS)
        )
    return len(project.outline or []) or 30


def _outline_titles(outline: list[str]) -> set[str]:
    """从章纲字符串里取标题，用于状态先行生成时避免撞名。"""
    titles: set[str] = set()
    for line in outline:
        matched = re.match(r"^第\d+章《([^》]*)》", str(line))
        if matched:
            titles.add(matched.group(1))
    return titles


def _bible_characters(project: Project) -> list[dict]:
    """读取已有的人物卡；兼容 outline_agent.characters 与人物卡两种位置。"""
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    agent = (
        bible.get("outline_agent")
        if isinstance(bible.get("outline_agent"), dict) else {}
    )
    raw = agent.get("characters")
    if not isinstance(raw, list):
        raw = bible.get("characters")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _recent_events(
    project: Project,
    outline: list[str],
    limit: int = 16,
) -> list[dict]:
    """取最近事件做衔接；没有结构化事件时退回最近几章章纲。"""
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    agent = (
        bible.get("outline_agent")
        if isinstance(bible.get("outline_agent"), dict) else {}
    )
    events = [
        item for item in (agent.get("events") or []) if isinstance(item, dict)
    ]
    if events:
        # 区间重生成时 `outline` 只是前缀：必须只取前缀范围内的事件，
        # 否则会把全书最后 6 章当成“上一批”，衔接直接错位。
        prefix_len = len(outline)
        eligible: list[dict] = []
        for item in events:
            try:
                chapter = int(item.get("chapter"))
            except (TypeError, ValueError):
                continue
            if 1 <= chapter <= prefix_len:
                eligible.append(item)
        if eligible:
            return eligible[-limit:]
    recent = outline[-limit:]
    start = len(outline) - len(recent) + 1
    return [
        {"chapter": start + index, "title": "", "summary": str(line)}
        for index, line in enumerate(recent)
    ]


def _write_outline_backup(
    project: Project,
    outline: list[str],
    bible: dict,
    *,
    prefix: str,
) -> str | None:
    """状态先行写库前的快照；没有项目 id（测试）时跳过。"""
    project_id = getattr(project, "id", None)
    if not project_id:
        return None
    import pathlib

    from app.outline_qa.dedup import write_backup

    return write_backup(
        pathlib.Path(__file__).resolve().parents[2] / "backups" / "outline-qa",
        int(project_id), outline, bible, prefix=prefix,
    )


def _build_full_outline_prompt(
    project: Project,
    chapters: int,
    *,
    start: int = 1,
    end: int | None = None,
    prior: list[dict] | None = None,
    characters: list[dict] | None = None,
    structure_block: str | None = None,
    written_brief: str | None = None,
) -> tuple[str, str]:
    """拼全书大纲提示词。`start/end` 是**本批**要产出的章节区间。

    第一批额外产出 logline / characters；后续批次只产出 events / timeline，
    并带上上一批结尾与人物表做衔接，避免重复输出人物、也避免风格漂移。
    """
    end = int(end or chapters)
    first = start <= 1
    # 已有章纲尽量多带：3M 字长篇经常是「已写几十章、再扩到上千章」，
    # 只带前 5 条会让新大纲和已写正文脱节。取最近 60 条，避免提示词失控。
    existing_lines = [str(x)[:120] for x in (project.outline or [])][-60:]
    existing = "\n".join(existing_lines)
    system = (
        "你是小说大纲规划 agent。一次性输出完整、可执行的全书大纲；"
        "只输出 JSON，不要解释、不要 Markdown。"
    )
    parts = [
        "为下面这部小说产出完整大纲。",
        "",
        f"标题：{project.title}",
        f"题材：{project.genre or '未指定'}",
        f"目标字数：{project.target_length or '未指定'}",
        f"单章字数：{project.generation_length or 3000}",
        f"全书计划章节数：{chapters}",
        f"本次产出：第 {start} 章到第 {end} 章",
        f"核心设定：{project.premise or '未提供'}",
    ]
    if structure_block:
        # 故事底图：当前批次在参考书里的结构位置与跨章意象，只借编排不搬剧情。
        parts += ["", structure_block]
    parts.append(
        f"现有章纲（最近 {len(existing_lines)} 章，务必保持一致）：{existing or '无'}"
    )
    if written_brief:
        parts += ["", written_brief]
    if prior:
        parts += ["", "上一批已规划的结尾（衔接用，不要重复输出）："]
        for item in prior[-3:]:
            parts.append(
                f"第{item.get('chapter')}章《{item.get('title') or ''}》："
                f"{str(item.get('summary') or '')[:120]}"
            )
    if characters:
        names = "、".join(
            str(c.get("name") or "")
            for c in characters
            if isinstance(c, dict) and c.get("name")
        )
        if names:
            parts += ["", f"人物表（保持不变，本次不要重复输出）：{names}"]

    if first:
        parts += [
            "",
            STATE_CONTRACT,
            "",
            "输出 JSON：",
            "{",
            '  "logline": "一句话主线",',
            '  "characters": [{"name": "", "role": "", "goal": "", "arc": "", "voice": ""}],',
            '  "events": [{"chapter": 1, "title": "", "summary": ""}],',
            '  "timeline": [{"chapter": 1, "in_story_time": "", "event": ""}]',
            "}",
            "",
            "要求：",
            f"1. events 必须覆盖第 {start} 章到第 {end} 章，每章一条，"
            "summary 80~150 字，写清目标、阻碍、转折、代价/钩子，"
            "并至少改变 2 类状态（至少 1 类来自关系/目标/知识/力量）。",
            "2. characters 5~12 个，role 写身份/立场，arc 写变化，voice 写说话特征。",
            "3. timeline 与 events 对齐，标出故事内时间。",
            "4. 不要输出 JSON 以外的任何字符。",
        ]
    else:
        parts += [
            "",
            STATE_CONTRACT,
            "",
            "输出 JSON（只输出本批章节，不要重复人物表）：",
            "{",
            f'  "events": [{{"chapter": {start}, "title": "", "summary": ""}}],',
            f'  "timeline": [{{"chapter": {start}, "in_story_time": "", "event": ""}}]',
            "}",
            "",
            "要求：",
            f"1. events 必须覆盖第 {start} 章到第 {end} 章，每章一条，"
            "summary 80~150 字，写清目标、阻碍、转折、代价/钩子，"
            "并至少改变 2 类状态（至少 1 类来自关系/目标/知识/力量）；"
            "与上一批结尾自然衔接。",
            (
                "2. 人物沿用上面的人物表，不要新增或改名。"
                if characters
                else "2. 沿用已有设定与已写章节里的人物，不要另起一套。"
            ),
            "3. timeline 与 events 对齐，标出故事内时间。",
            "4. 不要输出 JSON 以外的任何字符。",
        ]
    return system, "\n".join(parts)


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


def _event_chapter(item: dict) -> int | None:
    try:
        return int(item.get("chapter"))
    except (TypeError, ValueError):
        return None


def generate_full_outline(
    db,
    project: Project,
    provider,
    *,
    force: bool = False,
    chapters: int | None = None,
    keep_existing: bool = False,
    state_first: bool | None = None,
    block_size: int = 10,
    max_retries: int = 1,
    guidance: str | None = None,
    forbidden_terms: list[str] | None = None,
    replace_start: int | None = None,
    replace_end: int | None = None,
    quality_targets: dict[str, int] | None = None,
) -> dict:
    """一次性生成全书大纲/人物/事件/时间线（不设 max_tokens）。

    已有大纲的三种处理：
    - 默认（``force=False``）→ ``skipped``，不静默覆盖作者已确认的规划；
    - ``keep_existing=True`` → **保留现有章纲**，只补后面的章（扩写模式）；
    - ``force=True`` → 整本重写。

    ``state_first=None`` 时按篇幅自动选路：**≥200 章走状态先行**，短书走
    旧的 200 章分批路径。长书状态先行会先生成全书剧情预算与弧线计划，
    每块带上「当前弧/单元必须交付的结果」，防止 1000 章写成 100 章的剧情。

    ``replace_start/replace_end`` 是**区间重生成**：只替换这一段的章纲，
    前后章逐字保留；区间模式要求 ``state_first=True``。
    """
    existing_outline = [str(x) for x in (project.outline or [])]
    range_mode = replace_start is not None and replace_end is not None
    if range_mode and state_first is not True:
        return {
            "role": "outline", "status": "blocked",
            "reason": "区间重生成需要 state_first=true",
        }
    if project.outline and not force and not keep_existing and not range_mode:
        return {
            "role": "outline", "status": "skipped",
            "reason": "已有大纲，未覆盖（force=True 才重规划）",
            "chapters": len(project.outline),
        }
    if range_mode:
        total = len(existing_outline)
        if total == 0:
            return {
                "role": "outline", "status": "blocked",
                "reason": "项目还没有大纲，不能做区间重生成",
            }
        start = max(1, int(replace_start))
        end = min(total, int(replace_end))
        if start > end:
            return {
                "role": "outline", "status": "blocked",
                "reason": f"区间无效：{replace_start}–{replace_end}",
            }
        from app.agents.outline_state_generator import (
            generate_state_first_outline,
        )

        prefix = existing_outline[:start - 1]
        suffix = existing_outline[end:]
        existing_characters = _bible_characters(project)
        story_bible = (
            project.plot_bible if isinstance(project.plot_bible, dict) else {})
        story_plan = (
            story_bible.get("story_plan")
            if isinstance(story_bible.get("story_plan"), dict) else None
        )
        story_budget = (
            story_bible.get("story_budget")
            if isinstance(story_bible.get("story_budget"), dict) else None
        )
        continuity = (
            story_bible.get("continuity")
            if isinstance(story_bible.get("continuity"), dict) else None
        )
        written_brief = written_continuity_brief(db, project, before_chapter=start)
        engine_units = None
        if story_plan:
            from pathlib import Path

            from app.agents.engine_units import ensure_engine_units

            engine_units = ensure_engine_units(
                db, project, story_plan, start, end, provider,
                max_units=3,
                backup_dir=(
                    Path(__file__).resolve().parents[2]
                    / "backups" / "outline-qa"
                ),
                characters=existing_characters,
                forbidden_terms=forbidden_terms,
            )
        result = generate_state_first_outline(
            project, provider,
            chapters=end,
            start=start,
            end=end,
            prior=_recent_events(project, prefix) if prefix else [],
            characters=existing_characters,
            block_size=block_size,
            max_retries=max_retries,
            existing_titles=_outline_titles(prefix + suffix),
            guidance=guidance,
            forbidden_terms=forbidden_terms,
            quality_targets=quality_targets,
            story_plan=story_plan,
            story_budget=story_budget,
            continuity=continuity,
            written_brief=written_brief or None,
        )
        if result.get("status") != "generated":
            return {
                "role": "outline",
                "status": "blocked",
                "reason": result.get("reason") or "区间重生成未通过",
                "failed_block": result.get("failed_block"),
                "replace_range": [start, end],
                "state_first": True,
                "chunks": result.get("blocks", 0),
                "calls": result.get("calls", 0),
                "quality_targets": result.get("quality_targets", {}),
                "engine_units": engine_units,
                "engine_rewrites": result.get("engine_rewrites"),
                "tokens": {
                    "prompt": result.get("prompt_tokens", 0),
                    "completion": result.get("completion_tokens", 0),
                    "total": result.get("total_tokens", 0),
                },
            }

        generated = [
            f"第{event['chapter']}章《{event['title']}》：{event['summary']}"
            for event in result["events"]
        ]
        new_outline = prefix + generated + suffix
        if len(new_outline) != total:
            return {
                "role": "outline", "status": "blocked",
                "reason": "区间重生成改变了章节数量，拒绝写库",
            }
        plot_state = audit_outline(new_outline).summary()
        bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
        backup = _write_outline_backup(
            project, existing_outline, bible,
            prefix="before_state_first_range")
        project.outline = new_outline
        existing_agent = (
            bible.get("outline_agent")
            if isinstance(bible.get("outline_agent"), dict) else {}
        )
        existing_events = [
            item for item in (existing_agent.get("events") or [])
            if isinstance(item, dict)
        ]
        existing_timeline = [
            item for item in (existing_agent.get("timeline") or [])
            if isinstance(item, dict)
        ]
        merged_events = [
            item for item in existing_events
            if not (
                isinstance(item.get("chapter"), int)
                and start <= item["chapter"] <= end
            )
        ] + result["events"]
        merged_events.sort(
            key=lambda item: int(item.get("chapter") or 0)
        )
        merged_timeline = [
            item for item in existing_timeline
            if not (
                isinstance(item.get("chapter"), int)
                and start <= item["chapter"] <= end
            )
        ] + result["timeline"]
        merged_timeline.sort(
            key=lambda item: int(item.get("chapter") or 0)
        )
        continuity_fields = {}
        if result.get("continuity"):
            continuity_fields["continuity"] = result["continuity"]
        project.plot_bible = {
            **bible,
            **continuity_fields,
            "outline_agent": {
                "logline": existing_agent.get("logline") or result.get("logline") or "",
                "characters": (
                    result.get("characters")
                    or existing_agent.get("characters")
                    or existing_characters
                ),
                "events": merged_events,
                "timeline": merged_timeline,
                "plot_state": plot_state,
                "generator": "state_first_range",
                "replaced_range": [start, end],
                "block_reports": result.get("block_reports", []),
                "token_usage": {
                    "prompt_tokens": result.get("prompt_tokens", 0),
                    "completion_tokens": result.get("completion_tokens", 0),
                    "total_tokens": result.get("total_tokens", 0),
                },
            },
        }
        db.commit()
        return {
            "role": "outline",
            "status": "generated",
            "chapters": len(new_outline),
            "expected": total,
            "missing": [],
            "replace_range": [start, end],
            "backup": backup,
            "quality_targets": result.get("quality_targets", {}),
            "kept_prefix": start - 1,
            "kept_suffix": total - end,
            "characters": len(
                result.get("characters")
                or existing_agent.get("characters")
                or existing_characters
            ),
            "events": len(merged_events),
            "timeline": len(merged_timeline),
            "chunks": result.get("blocks", 0),
            "kept": start - 1,
            "plot_state": plot_state,
            "state_first": True,
            "block_size": block_size,
            "block_reports": result.get("block_reports", []),
            "calls": result.get("calls", 0),
            "engine_units": engine_units,
            "engine_rewrites": result.get("engine_rewrites"),
            "tokens": {
                "prompt": result.get("prompt_tokens", 0),
                "completion": result.get("completion_tokens", 0),
                "total": result.get("total_tokens", 0),
            },
        }
    count = min(
        max(1, int(chapters or _default_chapter_count(project))),
        MAX_FULL_OUTLINE_CHAPTERS,
    )
    if state_first is None:
        # 长书默认走弧线化/状态先行：1000 章只靠「最近 6 章」规划必拖。
        from app.agents.story_plan import MIN_PLAN_CHAPTERS

        state_first = count >= MIN_PLAN_CHAPTERS
    prefix_count = len(existing_outline) if keep_existing else 0
    if keep_existing and count <= prefix_count:
        return {
            "role": "outline", "status": "generated",
            "reason": f"现有章纲已有 {prefix_count} 章，目标 {count} 章无需扩写",
            "chapters": prefix_count,
            "expected": count,
            "missing": [],
            "characters": 0,
            "events": 0,
            "timeline": 0,
            "chunks": 0,
            "kept": prefix_count,
        }
    written_brief = written_continuity_brief(
        db, project,
        before_chapter=(prefix_count + 1) if prefix_count > 0 else None,
    )

    if state_first:
        from app.agents.outline_state_generator import (
            generate_state_first_outline,
        )
        from app.agents.story_plan import MIN_PLAN_CHAPTERS, ensure_story_plan

        existing_characters = _bible_characters(project)
        prior = (
            _recent_events(project, existing_outline)
            if keep_existing else []
        )
        existing_titles = (
            _outline_titles(existing_outline[:prefix_count])
            if keep_existing else set()
        )
        story_budget = None
        story_plan = None
        story_status = None
        engine_units = None
        continuity = (
            project.plot_bible.get("continuity")
            if isinstance(project.plot_bible, dict)
            and isinstance(project.plot_bible.get("continuity"), dict)
            else None
        )
        if count >= MIN_PLAN_CHAPTERS:
            # 先有全书弧线/单元，再按块写章纲；计划失败只降级，不阻断。
            story = ensure_story_plan(
                db, project, provider, count,
                guidance=guidance,
                force=force and not keep_existing,
            )
            story_budget = story.get("budget")
            story_plan = story.get("plan")
            story_status = story.get("status")
            if story_status == "capacity_blocked":
                return {
                    "role": "outline",
                    "status": "blocked",
                    "reason": story.get("reason") or "故事容量不足",
                    "capacity": story.get("capacity"),
                    "expected": count,
                    "chapters": len(existing_outline),
                    "state_first": True,
                    "story_status": story_status,
                    "story_budget": story_budget,
                    "story_plan": {
                        "arcs": len((story_plan or {}).get("arcs") or []),
                        "capacity": (story_plan or {}).get("capacity"),
                    } if story_plan else None,
                    "tokens": {
                        "prompt": story.get("tokens", {}).get("prompt", 0),
                        "completion": story.get("tokens", {}).get("completion", 0),
                        "total": story.get("tokens", {}).get("total", 0),
                    },
                }
        if story_plan:
            from pathlib import Path

            from app.agents.engine_units import ensure_engine_units

            engine_units = ensure_engine_units(
                db, project, story_plan, prefix_count + 1, count, provider,
                max_units=3,
                backup_dir=(
                    Path(__file__).resolve().parents[2]
                    / "backups" / "outline-qa"
                ),
                characters=existing_characters,
                forbidden_terms=forbidden_terms,
            )
        try:
            from app.outline_qa.genre_profile import resolve_profile
            from app.outline_qa.promise import promise_block

            qa_profile = resolve_profile(project, db)
            promise_lines = promise_block(
                db, project.id, prefix_count + 1,
                promise_types=qa_profile.get("promise_types"),
            )
        except Exception:  # noqa: BLE001 —— 台账缺失不影响生成
            logging.getLogger(__name__).warning(
                "伏笔台账读取失败，跳过承诺注入", exc_info=True)
            promise_lines = ""
        generated_result = generate_state_first_outline(
            project, provider,
            chapters=count,
            start=prefix_count + 1,
            end=count,
            prior=prior,
            characters=existing_characters,
            block_size=block_size,
            max_retries=max_retries,
            existing_titles=existing_titles,
            guidance=guidance,
            forbidden_terms=forbidden_terms,
            quality_targets=quality_targets,
            story_plan=story_plan,
            story_budget=story_budget,
            continuity=continuity,
            promise_lines=promise_lines,
            written_brief=written_brief or None,
        )
        if generated_result.get("status") != "generated":
            return {
                "role": "outline",
                "status": "blocked",
                "reason": generated_result.get("reason") or "状态先行大纲未通过",
                "failed_block": generated_result.get("failed_block"),
                "expected": count,
                "chapters": len(existing_outline),
                "state_first": True,
                "chunks": generated_result.get("blocks", 0),
                "calls": generated_result.get("calls", 0),
                "quality_targets": generated_result.get("quality_targets", {}),
                "story_status": story_status,
                "story_budget": story_budget,
                "story_plan": {
                    "arcs": len((story_plan or {}).get("arcs") or []),
                    "units_complete": (story_plan or {}).get(
                        "units_complete", False),
                    "capacity": (story_plan or {}).get("capacity"),
                } if story_plan else None,
                "engine_units": engine_units,
                "engine_rewrites": generated_result.get("engine_rewrites"),
                "tokens": {
                    "prompt": generated_result.get("prompt_tokens", 0),
                    "completion": generated_result.get("completion_tokens", 0),
                    "total": generated_result.get("total_tokens", 0),
                },
            }

        generated = [
            f"第{event['chapter']}章《{event['title']}》：{event['summary']}"
            for event in generated_result["events"]
        ]
        try:
            from app.outline_qa.promise import apply_resolved

            for event in generated_result["events"]:
                apply_resolved(
                    db, project.id, int(event["chapter"]),
                    str(event["summary"]),
                )
        except Exception:  # noqa: BLE001 —— 回收失败不推翻已生成章纲
            logging.getLogger(__name__).warning(
                "伏笔回收回写失败", exc_info=True)
        outline = existing_outline + generated if keep_existing else generated
        plot_state = audit_outline(outline).summary()
        bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
        backup = _write_outline_backup(
            project, existing_outline, bible, prefix="before_state_first")
        project.outline = outline
        existing_agent = (
            bible.get("outline_agent")
            if isinstance(bible.get("outline_agent"), dict) else {}
        )
        if keep_existing:
            kept_events = [
                item for item in (existing_agent.get("events") or [])
                if isinstance(item, dict)
            ]
            kept_timeline = [
                item for item in (existing_agent.get("timeline") or [])
                if isinstance(item, dict)
            ]
        else:
            kept_events = []
            kept_timeline = []
        story_fields = {}
        if story_budget:
            story_fields["story_budget"] = story_budget
        if story_plan:
            story_fields["story_plan"] = story_plan
        if generated_result.get("continuity"):
            story_fields["continuity"] = generated_result["continuity"]
        project.plot_bible = {
            **bible,
            **story_fields,
            "outline_agent": {
                "logline": (
                    generated_result.get("logline")
                    or existing_agent.get("logline") or ""
                ),
                "characters": (
                    generated_result.get("characters")
                    or existing_characters
                ),
                "events": kept_events + generated_result["events"],
                "timeline": kept_timeline + generated_result["timeline"],
                "plot_state": plot_state,
                "generator": "state_first",
                "block_reports": generated_result.get("block_reports", []),
                "token_usage": {
                    "prompt_tokens": generated_result.get("prompt_tokens", 0),
                    "completion_tokens": generated_result.get("completion_tokens", 0),
                    "total_tokens": generated_result.get("total_tokens", 0),
                },
            },
        }
        db.commit()

        present = {event["chapter"] for event in generated_result["events"]}
        if keep_existing:
            present |= set(range(1, prefix_count + 1))
        missing = [
            chapter for chapter in range(1, count + 1)
            if chapter not in present
        ]
        return {
            "role": "outline",
            "status": "generated" if not missing else "incomplete",
            "chapters": len(outline),
            "expected": count,
            "missing": missing,
            "characters": len(
                generated_result.get("characters") or existing_characters),
            "events": len(kept_events) + len(generated_result["events"]),
            "timeline": len(kept_timeline) + len(generated_result["timeline"]),
            "chunks": generated_result.get("blocks", 0),
            "kept": prefix_count,
            "backup": backup,
            "quality_targets": generated_result.get("quality_targets", {}),
            "plot_state": plot_state,
            "state_first": True,
            "block_size": block_size,
            "block_reports": generated_result.get("block_reports", []),
            "calls": generated_result.get("calls", 0),
            "story_status": story_status,
            "story_budget": story_budget,
            "story_plan": {
                "arcs": len((story_plan or {}).get("arcs") or []),
                "units_complete": (story_plan or {}).get(
                    "units_complete", False),
                "capacity": (story_plan or {}).get("capacity"),
            } if story_plan else None,
            "arc_coverage": generated_result.get("arc_coverage"),
            "engine_units": engine_units,
            "engine_rewrites": generated_result.get("engine_rewrites"),
            "tokens": {
                "prompt": generated_result.get("prompt_tokens", 0),
                "completion": generated_result.get("completion_tokens", 0),
                "total": generated_result.get("total_tokens", 0),
            },
        }

    merged_events: list[dict] = []
    merged_timeline: list[dict] = []
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    existing_agent = (
        bible.get("outline_agent")
        if isinstance(bible.get("outline_agent"), dict)
        else {}
    )
    characters: list[dict] = []
    logline = ""
    kept_events: list[dict] = []
    kept_timeline: list[dict] = []
    if keep_existing:
        raw_chars = existing_agent.get("characters")
        if not isinstance(raw_chars, list):
            raw_chars = bible.get("characters")
        if isinstance(raw_chars, list):
            characters = [c for c in raw_chars if isinstance(c, dict)]
        logline = str(existing_agent.get("logline") or "")
        raw = existing_agent.get("events")
        if isinstance(raw, list):
            kept_events = [e for e in raw if isinstance(e, dict)]
        raw = existing_agent.get("timeline")
        if isinstance(raw, list):
            kept_timeline = [t for t in raw if isinstance(t, dict)]
    chunks = 0
    start = prefix_count + 1
    while start <= count:
        end = min(count, start + _FULL_OUTLINE_CHUNK - 1)
        structure_block = ""
        try:
            from app.style.story_map import load_story_map, render_story_map_block

            blocks = []
            for nid in list(project.reference_novel_ids or [])[:3]:
                payload = load_story_map(db, int(nid))
                block = render_story_map_block(payload, chapter_no=start)
                if block:
                    blocks.append(block)
            structure_block = "\n".join(blocks)
        except Exception:  # noqa: BLE001 - 底图是增强，不阻断大纲
            structure_block = ""
        system, user = _build_full_outline_prompt(
            project, count, start=start, end=end,
            prior=merged_events[-3:], characters=characters,
            structure_block=structure_block or None,
            written_brief=written_brief or None,
        )
        raw = provider.chat(system, user)
        try:
            payload = _parse_json_object(raw)
        except ValueError as exc:
            return {
                "role": "outline", "status": "failed",
                "reason": f"第 {start}–{end} 章大纲解析失败：{exc}",
            }
        chunks += 1
        if start == 1:
            logline = str(payload.get("logline") or "")
            raw_chars = payload.get("characters")
            if isinstance(raw_chars, list):
                characters = [c for c in raw_chars if isinstance(c, dict)]
        raw_events = payload.get("events")
        if isinstance(raw_events, list):
            merged_events.extend(
                e for e in raw_events
                if isinstance(e, dict) and (
                    not keep_existing
                    or (_event_chapter(e) or 0) > prefix_count
                )
            )
        raw_timeline = payload.get("timeline")
        if isinstance(raw_timeline, list):
            merged_timeline.extend(
                t for t in raw_timeline
                if isinstance(t, dict) and (
                    not keep_existing
                    or (_event_chapter(t) or 0) > prefix_count
                )
            )
        start = end + 1

    # 按章号去重（后一批若重复了上一批的章，以最后一条为准）。
    by_chapter: dict[int, str] = {}
    for item in merged_events:
        try:
            chapter = int(item.get("chapter"))
        except (TypeError, ValueError):
            continue
        if chapter < 1 or chapter > count:
            continue
        if keep_existing and chapter <= prefix_count:
            # 扩写模式：已有章纲原样保留，模型重复输出也不覆盖。
            continue
        by_chapter[chapter] = (
            f"第{chapter}章《{item.get('title') or ''}》：{item.get('summary') or ''}"
        )
    generated = [by_chapter[c] for c in sorted(by_chapter)]
    if not generated:
        return {
            "role": "outline", "status": "failed",
            "reason": "模型没有产出章节事件",
        }
    outline = existing_outline + generated if keep_existing else generated

    project.outline = outline
    # 生成后立刻做一次剧情状态审计：不阻断生成，但把“每章改变了什么”
    # 落进 outline_agent.plot_state，供助理/前端与后续重规划判断。
    plot_state = audit_outline(outline).summary()
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    # 旁路键，不覆盖既有人设/关系；助理 Agent 审核时读这里。
    project.plot_bible = {
        **bible,
        "outline_agent": {
            "logline": logline,
            "characters": characters,
            "events": kept_events + merged_events,
            "timeline": kept_timeline + merged_timeline,
            "plot_state": plot_state,
        },
    }
    db.commit()

    present = set(by_chapter) | (
        set(range(1, prefix_count + 1)) if keep_existing else set()
    )
    missing = [c for c in range(1, count + 1) if c not in present]
    return {
        "role": "outline",
        "status": "generated" if not missing else "incomplete",
        "chapters": len(outline),
        "expected": count,
        "missing": missing,
        "characters": len(characters),
        "events": len(kept_events) + len(merged_events),
        "timeline": len(kept_timeline) + len(merged_timeline),
        "chunks": chunks,
        "kept": prefix_count,
        "plot_state": plot_state,
    }


def run_outline_agent(
    db, project: Project, provider, *,
    chapter_range: str | None = None,
    mode: str = "ensure",
    force: bool = False,
    chapters: int | None = None,
    keep_existing: bool = False,
    state_first: bool | None = None,
    block_size: int = 10,
    max_retries: int = 1,
    guidance: str | None = None,
    forbidden_terms: list[str] | None = None,
    replace_start: int | None = None,
    replace_end: int | None = None,
    quality_targets: dict[str, int] | None = None,
) -> dict:
    """大纲 Agent：`mode="ensure"` 补当前章；`mode="full"` 一次性出全书大纲。"""
    if mode == "full":
        return generate_full_outline(
            db, project, provider,
            force=force, chapters=chapters, keep_existing=keep_existing,
            state_first=state_first, block_size=block_size,
            max_retries=max_retries, guidance=guidance,
            forbidden_terms=forbidden_terms,
            replace_start=replace_start, replace_end=replace_end,
            quality_targets=quality_targets,
        )
    outline = project.outline if isinstance(project.outline, list) else []
    if not outline:
        return {
            "role": "outline", "status": "blocked",
            "reason": "项目还没有任何大纲，写手不能开写",
        }
    chapter = _chapter_ordinal(chapter_range)
    if chapter is None:
        return {
            "role": "outline", "status": "ok",
            "chapters": len(outline), "chapter": None,
        }
    if _has_chapter_outline(project, chapter):
        return {
            "role": "outline", "status": "ok",
            "chapters": len(outline), "chapter": chapter,
        }

    from app.agents.plan_extension import extend_plan

    result = extend_plan(db, project, provider, count=1)
    if result.get("status") != "extended":
        return {
            "role": "outline", "status": "blocked",
            "chapter": chapter,
            "reason": result.get("message") or "章纲扩展失败",
        }
    return {
        "role": "outline", "status": "extended",
        "chapters": len(project.outline or []), "chapter": chapter,
    }


def _quality_brief(quality: dict) -> dict:
    quality = quality or {}
    continuity = quality.get("continuity_check") or {}
    deslop = quality.get("deslop") or {}
    gate = quality.get("style_gate") or {}
    runtime = quality.get("narrative_runtime") or {}
    runtime_summary = runtime.get("summary") if isinstance(runtime, dict) else {}
    delivery = quality.get("delivery") if isinstance(quality.get("delivery"), dict) else None
    audit = quality.get("authorial_contract_audit") if isinstance(
        quality.get("authorial_contract_audit"), dict
    ) else None
    repair = audit.get("repair") if audit and isinstance(audit.get("repair"), dict) else None
    audit_summary = audit.get("summary") if audit and isinstance(audit.get("summary"), dict) else {}
    return {
        "passed": bool(gate.get("passed")),
        "final_delivery_passed": (
            bool(delivery.get("final_delivery_passed"))
            if delivery is not None else bool(quality.get("passed"))
        ),
        "delivery": (
            {
                key: delivery.get(key)
                for key in (
                    "structure_passed", "continuity_passed", "authorial_passed",
                    "finale_required", "finale_passed", "literary_passed",
                    "fact_continuity_passed", "final_delivery_passed", "status",
                )
            }
            if delivery is not None else None
        ),
        "contract_blocking": [
            str(item.get("message") or "")
            for item in (delivery.get("blocking") or [])[:6]
            if isinstance(item, dict)
        ] if delivery is not None else [],
        "contract_repair": (
            {
                key: repair.get(key)
                for key in ("enabled", "rounds", "text_changed", "outcome",
                            "initial_blocking", "final_blocking")
            }
            if repair is not None else None
        ),
        "contract_fact_summary": {
            key: audit_summary.get(key)
            for key in ("fact_events", "fact_ledger_after", "prior_fact_checks",
                        "fact_contradicted", "fact_uncertain", "motif_overused")
            if key in audit_summary
        } if audit is not None else {},
        "continuity_high": int(continuity.get("high") or 0),
        "deslop_rewrite": ((deslop.get("rewrite") or {}).get("applied")),
        "narrative_runtime_status": runtime.get("status") if isinstance(runtime, dict) else None,
        "narrative_runtime_repairs": int((runtime_summary or {}).get("repair_count") or 0),
        "narrative_runtime_reasons": list(runtime.get("repair_reasons") or [])[:6]
        if isinstance(runtime, dict) else [],
    }


def _committed_quality(db, project: Project, segment_no) -> dict:
    """读刚落库那一代的 quality_json。

    `generate_next_segment` 的返回值不含完整 quality（只回传 length/coherence
    等摘录），写手 Agent 直接读 `result["quality"]` 会永远拿到空 dict，
    `_quality_brief` 于是把 `passed` 记成 False——助理会在文风其实达标时误判
    `STYLE_GATE`。这里按段号回查刚提交的 Generation 行，以落库记录为准。
    """
    if segment_no is None:
        return {}
    from sqlalchemy import select

    from app.models import Generation

    row = db.execute(
        select(Generation)
        .where(
            Generation.project_id == project.id,
            Generation.segment_no == segment_no,
        )
        .order_by(Generation.id.desc())
    ).scalars().first()
    if row is None:
        return {}
    try:
        parsed = json.loads(row.quality_json or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _author_experience_context(
    db,
    project: Project,
    chapter_range: str | None,
) -> dict | None:
    """让作者在写前读取文游/角色剧场的公开状态。

    这是作者任务图第一次真正执行 Experience Agent 的位置。只调用只读工具，
    并且只拿公开投影。工具不可用时返回空值，正文继续沿用已有卡片和连续性
    上下文，避免把增强能力变成新阻断点。
    """
    project_id = getattr(project, "id", None)
    if db is None or project_id is None:
        return None
    try:
        from app.agents.registry import invoke_tool

        chapter = _chapter_ordinal(chapter_range)
        payload = invoke_tool(
            "get_experience_context",
            db=db,
            project_id=int(project_id),
            chapter=chapter,
            limit=1,
        )
        items = payload.get("items") if isinstance(payload, dict) else None
        snapshot = items[0] if isinstance(items, list) and items else None
        return snapshot if isinstance(snapshot, dict) else None
    except Exception:  # noqa: BLE001 — Experience Agent 是增强，不阻断正文
        logging.getLogger(__name__).warning(
            "作者写前读取体验状态失败 project=%s", project_id, exc_info=True
        )
        return None


def _author_post_audit(
    db, project: Project, *, segment_no: int | None = None,
    generation_id: int | None = None,
) -> dict | None:
    """写后执行审校 Agent 的只读生成审核，并裁成作者回执摘要。"""
    project_id = getattr(project, "id", None)
    if db is None or project_id is None:
        return None
    try:
        from app.agents.registry import invoke_tool

        if generation_id is None and segment_no is None:
            report = invoke_tool(
                "audit_generation", db=db, project_id=int(project_id)
            )
        else:
            from app.agents.audit import run_generation_audit

            project_row = db.get(Project, int(project_id))
            if project_row is None:
                return None
            diagnostic, stats = run_generation_audit(
                db,
                project_row,
                generation_id=(int(generation_id) if generation_id is not None else None),
                segment_no=(int(segment_no) if generation_id is None and segment_no is not None else None),
            )
            from app.agents.registry import _report_to_tool_result

            report = _report_to_tool_result(diagnostic, stats)
        if not isinstance(report, dict):
            return None
        issues = report.get("issues") or []
        compact = []
        for issue in issues[:12]:
            if not isinstance(issue, dict):
                continue
            compact.append({
                key: issue[key]
                for key in ("id", "severity", "title", "rule", "suggestion")
                if key in issue
            })
        return {
            "count": int(report.get("count") or len(issues)),
            "errors": sum(1 for item in issues if item.get("severity") == "error"),
            "warnings": sum(1 for item in issues if item.get("severity") == "warn"),
            "issues": compact,
            "scope": (report.get("stats") or {}).get("scope") or "segment",
            "segment_no": segment_no,
            "generation_id": generation_id,
        }
    except Exception:  # noqa: BLE001 — 审校增强失败必须可见但不能撤回正文
        logging.getLogger(__name__).warning(
            "作者写后审校 Agent 失败 project=%s", project_id, exc_info=True
        )
        return None


def _record_author_feedback(
    db,
    project: Project,
    writer: dict | None,
    review: dict | None,
    post_audit: dict | None,
    experience_used: bool = False,
) -> None:
    """把作者验收结果交给蒸馏侧的长期反馈账本。"""
    if db is None or not getattr(project, "id", None):
        return
    try:
        from app.agents.feedback import record_author_feedback

        writer = writer if isinstance(writer, dict) else {}
        record_author_feedback(
            db,
            int(project.id),
            segment_no=writer.get("segment_no"),
            review=review,
            quality=writer.get("quality"),
            post_audit=post_audit,
            experience_used=experience_used,
        )
    except Exception:  # noqa: BLE001 — 反馈是增强，不影响正文主链路
        logging.getLogger(__name__).warning(
            "作者验收反馈写入失败 project=%s", getattr(project, "id", None),
            exc_info=True,
        )


def _rework_task(
    *,
    writer: dict | None,
    review: dict | None,
    repair: dict | None,
    attempts: int,
) -> dict | None:
    """构造可恢复返修任务摘要，不携带正文。"""
    review = review if isinstance(review, dict) else {}
    writer = writer if isinstance(writer, dict) else {}
    if review.get("status") == "pass":
        return None
    issues = [
        {
            key: item[key]
            for key in ("code", "severity", "target", "message")
            if key in item
        }
        for item in (review.get("issues") or [])
        if isinstance(item, dict)
    ][:12]
    return {
        "status": "ready" if writer.get("segment_no") is not None else "blocked",
        "kind": "targeted_segment_repair",
        "segment_no": writer.get("segment_no"),
        "chapter_range": writer.get("chapter_range"),
        "attempts": int(attempts),
        "scope": (review.get("rework") or {}).get("scope") or "targeted",
        "targets": list((review.get("rework") or {}).get("targets") or []),
        "issues": issues,
        "last_repair": {
            key: repair[key]
            for key in ("ok", "changed", "rolled_back", "acceptance")
            if isinstance(repair, dict) and key in repair
        },
        "next_action": (
            "retry_same_segment" if writer.get("segment_no") is not None
            else "wait_for_writer_output"
        ),
    }


def run_writer_agent(
    db,
    project: Project,
    provider,
    *,
    chapter_range: str | None = None,
    novel_ids: list[int] | None = None,
    max_chars: int | None = None,
    fast_mode: bool = False,
    foreshadow_mode: str = "manual",
    theatre_context: dict | None = None,
) -> dict:
    """写手 Agent：只写正文，复用既有生成引擎。"""
    from app.generation.engine import generate_next_segment

    result = generate_next_segment(
        db, project,
        novel_ids=novel_ids,
        provider=provider,
        max_chars=max_chars,
        chapter_range=chapter_range,
        fast_mode=fast_mode,
        foreshadow_mode=foreshadow_mode,
        theatre_context=theatre_context,
    )
    quality = result.get("quality") or result.get("quality_json")
    if not isinstance(quality, dict) or not quality:
        quality = _committed_quality(db, project, result.get("segment_no"))
    return {
        "role": "writer", "status": "ok",
        "chapter_range": chapter_range,
        # 段号用于终审回执关联正文行（`assistant_reviews.generation_id`）。
        "segment_no": result.get("segment_no"),
        "generation_id": result.get("generation_id"),
        "chars": len(result.get("text") or ""),
        "text": result.get("text") or "",
        "quality": _quality_brief(quality) if isinstance(quality, dict) else {},
    }


def run_assistant_agent(
    db, project: Project, *, outline: dict | None, writer: dict | None
) -> dict:
    """助理 Agent：对作者上报的「大纲 + 写手产物」做最终审核。

    只出回执，不改正文、不改大纲。原因码：
        OUTLINE_BLOCKED  大纲未通过或缺章
        MISSING_CHAPTERS 大纲缺章（warn）
        EMPTY_BODY       写手没产出正文
        STYLE_GATE       文风硬指标未达标
        CONTINUITY       连续性存在 high 冲突
    """
    issues: list[dict] = []

    def _add(code: str, severity: str, target: str, message: str) -> None:
        issues.append({
            "code": code, "severity": severity,
            "target": target, "message": message,
        })

    outline = outline or {}
    outline_status = outline.get("status")
    if outline_status in ("blocked", "failed"):
        _add("OUTLINE_BLOCKED", "error", "outline",
             outline.get("reason") or "大纲未通过")
    elif outline_status == "incomplete":
        missing = outline.get("missing") or []
        _add("MISSING_CHAPTERS", "warn", "outline",
             f"大纲缺 {len(missing)} 章：{missing[:10]}")

    writer = writer or {}
    text = writer.get("text") or ""
    if not str(text).strip():
        _add("EMPTY_BODY", "error", "body", "写手没有产出正文")
    quality = writer.get("quality") or {}
    if quality and not quality.get("passed", True):
        _add("STYLE_GATE", "error", "body", "文风硬指标未达标")
    if isinstance(quality, dict) and quality.get("final_delivery_passed") is False:
        reasons = "；".join(quality.get("contract_blocking") or [])
        _add(
            "CONTRACT_ACCEPTANCE", "error", "body",
            "章节合同验收未通过，最终交付不通过"
            + (f"：{reasons}" if reasons else ""),
        )
    if int(quality.get("continuity_high") or 0) > 0:
        _add("CONTINUITY", "error", "body", "连续性存在 high 冲突")
    runtime_status = str(quality.get("narrative_runtime_status") or "")
    runtime_repairs = int(quality.get("narrative_runtime_repairs") or 0)
    if runtime_status in {"repair", "block"} or runtime_repairs > 0:
        reasons = "；".join(quality.get("narrative_runtime_reasons") or [])
        _add(
            "NARRATIVE_RUNTIME",
            "error",
            "body",
            f"叙事运行时验收未通过{('：' + reasons) if reasons else ''}",
        )

    errors = [i for i in issues if i["severity"] == "error"]
    warns = [i for i in issues if i["severity"] != "error"]
    score = max(0, 100 - 30 * len(errors) - 8 * len(warns))
    verdict = "pass" if not errors else "fail"
    targets = sorted({i["target"] for i in issues})
    if verdict == "pass":
        rework = None
    elif len(errors) >= 2:
        rework = {"scope": "full", "targets": targets}
    else:
        rework = {"scope": "targeted", "targets": targets}
    return {
        "role": "assistant", "status": verdict, "score": score,
        "issues": issues, "rework": rework,
    }


def save_assistant_review(
    db,
    project: Project,
    review: dict,
    *,
    writer: dict | None = None,
    chapter_range: str | None = None,
    round_no: int = 1,
) -> None:
    """把终审回执落库（`assistant_reviews`），失败只记日志、不影响编排。

    终审是编排层结论，必须可追溯：前端要能回答「这章为什么 fail、要返修
    哪里」，事后也要能查历史。写库失败不能让已经写好的正文白跑。
    """
    if db is None or project is None or not isinstance(review, dict):
        return
    try:
        from app.models import AssistantReview, Generation

        segment_no = (writer or {}).get("segment_no")
        generation_id = None
        if segment_no is not None:
            row = db.execute(
                select(Generation)
                .where(
                    Generation.project_id == project.id,
                    Generation.segment_no == segment_no,
                )
                .order_by(Generation.id.desc())
            ).scalars().first()
            if row is not None:
                generation_id = row.id
        db.add(AssistantReview(
            project_id=project.id,
            generation_id=generation_id,
            segment_no=segment_no,
            chapter_range=chapter_range,
            verdict=str(review.get("status") or "fail"),
            score=int(review.get("score") or 0),
            issues_json=json.dumps(review.get("issues") or [], ensure_ascii=False),
            rework_json=(
                json.dumps(review["rework"], ensure_ascii=False)
                if review.get("rework") else None
            ),
            round_no=int(round_no),
        ))
        db.commit()
    except Exception:  # noqa: BLE001 —— 留痕是增强，不能拖垮编排
        logging.getLogger(__name__).warning("助理终审回执落库失败", exc_info=True)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass


def _committed_text(db, project: Project, segment_no) -> str:
    """读刚落库那一代的正文（返修后重新审核用）。"""
    if segment_no is None:
        return ""
    from app.models import Generation

    row = db.execute(
        select(Generation)
        .where(
            Generation.project_id == project.id,
            Generation.segment_no == segment_no,
        )
        .order_by(Generation.id.desc())
    ).scalars().first()
    return (row.text or "") if row is not None else ""


def _committed_generation_id(db, project: Project, segment_no) -> int | None:
    """读取返修后当前段最新 Generation，锁定审校的具体版本。"""
    if db is None or segment_no is None:
        return None
    from app.models import Generation

    row = db.execute(
        select(Generation)
        .where(
            Generation.project_id == project.id,
            Generation.segment_no == segment_no,
        )
        .order_by(Generation.id.desc())
    ).scalars().first()
    return int(row.id) if row is not None else None


def _auto_repair_body(
    db, project: Project, segment_no: int, max_chars: int | None
) -> dict:
    """正文类终审失败后的自动返修（确定性修复 → 定向重写 → 验收回滚）。

    复用 `auto_repair_segment` 的完整链路，不另写一套修复逻辑。失败只回传
    错误，不抛——返修是增强，不能把已经写好的正文变成异常。
    """
    try:
        from app.routers.auto_repair import AutoRepairBody, run_auto_repair

        # 作者编排已持有项目级租约：走实现体，不再占一次（否则自锁）。
        result = run_auto_repair(
            project.id, int(segment_no),
            AutoRepairBody(apply_deterministic=True, use_model=True),
            db,
        )
        return {
            "ok": True,
            "changed": bool(result.get("changed")),
            "deterministic_applied": bool(result.get("deterministic_applied")),
            "rolled_back": bool(result.get("rolled_back")),
            "acceptance": result.get("acceptance"),
            "model": result.get("model"),
        }
    except Exception as exc:  # noqa: BLE001 —— 返修失败不推翻正文
        logging.getLogger(__name__).warning("正文自动返修失败", exc_info=True)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def run_author_agent(
    db,
    project: Project,
    provider,
    *,
    chapter_range: str | None = None,
    novel_ids: list[int] | None = None,
    max_chars: int | None = None,
    fast_mode: bool = False,
    foreshadow_mode: str = "manual",
    auto_rework: bool = True,
    max_rework_rounds: int = 1,
    outline_provider=None,
) -> dict:
    """作者 Agent：大纲 → 写手 → 助理终审；大纲类失败可自动返修。

    正文类问题（文风/连续性/叙事运行时）会进入当前段专用返修流，返修只替换
    同一段的当前稿本。大纲类问题仍走规划重试，不会把返修误变成下一章。

    `outline_provider`：大纲 Agent 用的 provider（缺省沿用 `provider`）。
    规划类任务与写正文的预算/渠道可以不同，路由层会分别取 assistant / writer。
    """
    planner = outline_provider or provider
    # 作者 Agent 复用总任务图的「写正文」裁剪结果。这里不重新路由模型，
    # 只把组织关系写入回执，让后台任务、助理问答和前端看到同一套协作语义。
    mission = plan_mission(
        "继续生成正文",
        mode="flow",
        auto_pilot=False,
    )
    experience = _author_experience_context(db, project, chapter_range)
    outline = run_outline_agent(
        db, project, planner, chapter_range=chapter_range)
    rounds = 0
    history: list[dict] = []

    if outline.get("status") == "blocked":
        if not auto_rework or max_rework_rounds <= 0:
            return {
                "role": "author", "status": "blocked",
                "chapter_range": chapter_range,
                "outline": outline, "writer": None, "assistant": None,
                "rework_rounds": 0, "review_history": [],
                "manual_required": True,
                "mission": mission.to_dict(),
                "contract_keys": ["author", "experience", "audit"],
                "handoffs": [],
                "rework_task": None,
                "experience_used": bool(experience),
                "post_audit": None,
            }
        # 没有大纲：自动重规划一次全书大纲，再继续写手。
        rounds += 1
        outline = generate_full_outline(db, project, planner, force=True)
        if outline.get("status") == "failed":
            return {
                "role": "author", "status": "blocked",
                "chapter_range": chapter_range,
                "outline": outline, "writer": None, "assistant": None,
                "rework_rounds": rounds, "review_history": [],
                "manual_required": True,
                "mission": mission.to_dict(),
                "contract_keys": ["author", "experience", "audit"],
                "handoffs": [],
                "rework_task": None,
                "experience_used": bool(experience),
                "post_audit": None,
            }

    writer = run_writer_agent(
        db, project, provider,
        chapter_range=chapter_range, novel_ids=novel_ids,
        max_chars=max_chars, fast_mode=fast_mode,
        foreshadow_mode=foreshadow_mode,
        theatre_context=experience,
    )
    review = run_assistant_agent(
        db, project, outline=outline, writer=writer)
    try:
        post_audit = _author_post_audit(
            db,
            project,
            segment_no=writer.get("segment_no"),
            generation_id=writer.get("generation_id"),
        )
    except TypeError:
        # 兼容旧的测试/插件桩：它们可能仍只接受 (db, project)。
        post_audit = _author_post_audit(db, project)
    history.append(review)
    save_assistant_review(
        db, project, review, writer=writer,
        chapter_range=chapter_range, round_no=rounds + 1,
    )

    while (
        auto_rework
        and review["status"] != "pass"
        and rounds < max_rework_rounds
    ):
        codes = {item["code"] for item in review["issues"]}
        if not (codes & {"OUTLINE_BLOCKED", "MISSING_CHAPTERS"}):
            break
        rounds += 1
        outline = generate_full_outline(db, project, planner, force=True)
        if outline.get("status") == "failed":
            break
        writer = run_writer_agent(
            db, project, provider,
            chapter_range=chapter_range, novel_ids=novel_ids,
            max_chars=max_chars, fast_mode=fast_mode,
            foreshadow_mode=foreshadow_mode,
            theatre_context=experience,
        )
        review = run_assistant_agent(
            db, project, outline=outline, writer=writer)
        try:
            post_audit = _author_post_audit(
                db,
                project,
                segment_no=writer.get("segment_no"),
                generation_id=writer.get("generation_id"),
            )
        except TypeError:
            post_audit = _author_post_audit(db, project)
        history.append(review)
        save_assistant_review(
            db, project, review, writer=writer,
            chapter_range=chapter_range, round_no=rounds + 1,
        )

    # 正文类失败（文风/连续性）：走专用返修流，不重写整章。
    # 大纲类失败已在上面处理；这里只处理「正文写出来了但没达标」。
    body_repair: dict | None = None
    if (
        auto_rework
        and review["status"] != "pass"
        and writer.get("segment_no") is not None
        and not ({i["code"] for i in review["issues"]}
                 & {"OUTLINE_BLOCKED", "MISSING_CHAPTERS", "EMPTY_BODY"})
    ):
        body_repair = _auto_repair_body(
            db, project, int(writer["segment_no"]), max_chars)
        if body_repair.get("ok") and body_repair.get("changed"):
            # 返修改的是同一段正文：重新取质量结论再审一次。
            writer = {
                **writer,
                "text": _committed_text(db, project, writer["segment_no"]),
                "quality": _quality_brief(
                    _committed_quality(db, project, writer["segment_no"])),
            }
            writer["generation_id"] = _committed_generation_id(
                db, project, writer.get("segment_no")
            )
            review = run_assistant_agent(
                db, project, outline=outline, writer=writer)
            try:
                post_audit = _author_post_audit(
                    db,
                    project,
                    segment_no=writer.get("segment_no"),
                    generation_id=writer.get("generation_id"),
                )
            except TypeError:
                post_audit = _author_post_audit(db, project)
            history.append(review)
            save_assistant_review(
                db, project, review, writer=writer,
                chapter_range=chapter_range, round_no=rounds + 1,
            )

    _record_author_feedback(
        db,
        project,
        writer,
        review,
        post_audit,
        experience_used=bool(experience),
    )
    # 正文全文只给助理审核用，不回传调用方，避免把整章塞进接口响应。
    public_writer = {k: v for k, v in writer.items() if k != "text"}
    handoffs = build_author_handoffs(
        outline=outline,
        writer=public_writer,
        review=review,
    )
    return {
        "role": "author", "status": review["status"],
        "chapter_range": chapter_range,
        "outline": outline, "writer": public_writer,
        "assistant": review,
        "body_repair": body_repair,
        "rework_task": _rework_task(
            writer=writer,
            review=review,
            repair=body_repair,
            attempts=rounds,
        ),
        "rework_rounds": rounds,
        "review_history": history,
        "manual_required": review["status"] != "pass",
        "experience_used": bool(experience),
        "post_audit": post_audit,
        # 只返回摘要产物，不把正文重新塞进作者任务回执。
        "mission": mission.to_dict(),
        "contract_keys": ["author", "experience", "audit"],
        "handoffs": [item.to_dict() for item in handoffs],
    }
