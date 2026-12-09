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


def _build_full_outline_prompt(
    project: Project,
    chapters: int,
    *,
    start: int = 1,
    end: int | None = None,
    prior: list[dict] | None = None,
    characters: list[dict] | None = None,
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
        f"现有章纲（最近 {len(existing_lines)} 章，务必保持一致）：{existing or '无'}",
    ]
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
            "summary 40~80 字，写清冲突与推进。",
            "2. characters 5~12 个，role 写身份/立场，arc 写变化，voice 写说话特征。",
            "3. timeline 与 events 对齐，标出故事内时间。",
            "4. 不要输出 JSON 以外的任何字符。",
        ]
    else:
        parts += [
            "",
            "输出 JSON（只输出本批章节，不要重复人物表）：",
            "{",
            f'  "events": [{{"chapter": {start}, "title": "", "summary": ""}}],',
            f'  "timeline": [{{"chapter": {start}, "in_story_time": "", "event": ""}}]',
            "}",
            "",
            "要求：",
            f"1. events 必须覆盖第 {start} 章到第 {end} 章，每章一条，"
            "summary 40~80 字，写清冲突与推进；与上一批结尾自然衔接。",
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
) -> dict:
    """一次性生成全书大纲/人物/事件/时间线（不设 max_tokens）。

    已有大纲的三种处理：
    - 默认（``force=False``）→ ``skipped``，不静默覆盖作者已确认的规划；
    - ``keep_existing=True`` → **保留现有章纲**，只补后面的章（扩写模式）；
    - ``force=True`` → 整本重写。

    章数超过 200 时自动分批，每批带上一批结尾与人物表做衔接。
    """
    existing_outline = [str(x) for x in (project.outline or [])]
    if project.outline and not force and not keep_existing:
        return {
            "role": "outline", "status": "skipped",
            "reason": "已有大纲，未覆盖（force=True 才重规划）",
            "chapters": len(project.outline),
        }
    count = min(
        max(1, int(chapters or _default_chapter_count(project))),
        MAX_FULL_OUTLINE_CHAPTERS,
    )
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
        system, user = _build_full_outline_prompt(
            project, count, start=start, end=end,
            prior=merged_events[-3:], characters=characters,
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
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    # 旁路键，不覆盖既有人设/关系；助理 Agent 审核时读这里。
    project.plot_bible = {
        **bible,
        "outline_agent": {
            "logline": logline,
            "characters": characters,
            "events": kept_events + merged_events,
            "timeline": kept_timeline + merged_timeline,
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
    }


def run_outline_agent(
    db, project: Project, provider, *,
    chapter_range: str | None = None,
    mode: str = "ensure",
    force: bool = False,
    chapters: int | None = None,
    keep_existing: bool = False,
) -> dict:
    """大纲 Agent：`mode="ensure"` 补当前章；`mode="full"` 一次性出全书大纲。"""
    if mode == "full":
        return generate_full_outline(
            db, project, provider,
            force=force, chapters=chapters, keep_existing=keep_existing)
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
    return {
        "passed": bool(gate.get("passed")),
        "continuity_high": int(continuity.get("high") or 0),
        "deslop_rewrite": ((deslop.get("rewrite") or {}).get("applied")),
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
    )
    quality = result.get("quality") or result.get("quality_json")
    if not isinstance(quality, dict) or not quality:
        quality = _committed_quality(db, project, result.get("segment_no"))
    return {
        "role": "writer", "status": "ok",
        "chapter_range": chapter_range,
        # 段号用于终审回执关联正文行（`assistant_reviews.generation_id`）。
        "segment_no": result.get("segment_no"),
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
    if int(quality.get("continuity_high") or 0) > 0:
        _add("CONTINUITY", "error", "body", "连续性存在 high 冲突")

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

    正文类问题（文风/连续性/空正文）**不在本层自动重写**：那会新增一章而不是
    重写当前章，必须走专用重生成流。本层只做大纲类返修（缺大纲/缺章）。

    `outline_provider`：大纲 Agent 用的 provider（缺省沿用 `provider`）。
    规划类任务与写正文的预算/渠道可以不同，路由层会分别取 assistant / writer。
    """
    planner = outline_provider or provider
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
            }

    writer = run_writer_agent(
        db, project, provider,
        chapter_range=chapter_range, novel_ids=novel_ids,
        max_chars=max_chars, fast_mode=fast_mode,
        foreshadow_mode=foreshadow_mode,
    )
    review = run_assistant_agent(
        db, project, outline=outline, writer=writer)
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
        )
        review = run_assistant_agent(
            db, project, outline=outline, writer=writer)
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
            review = run_assistant_agent(
                db, project, outline=outline, writer=writer)
            history.append(review)
            save_assistant_review(
                db, project, review, writer=writer,
                chapter_range=chapter_range, round_no=rounds + 1,
            )

    # 正文全文只给助理审核用，不回传调用方，避免把整章塞进接口响应。
    public_writer = {k: v for k, v in writer.items() if k != "text"}
    return {
        "role": "author", "status": review["status"],
        "chapter_range": chapter_range,
        "outline": outline, "writer": public_writer,
        "assistant": review,
        "body_repair": body_repair,
        "rework_rounds": rounds,
        "review_history": history,
        "manual_required": review["status"] != "pass",
    }
