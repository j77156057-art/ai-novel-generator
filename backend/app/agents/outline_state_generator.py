# -*- coding: utf-8 -*-
"""状态先行的大纲分块生成器。

流程（每一块 8~10 章）：

1. 先让模型只规划每章 ``states`` 与三个 beat；
2. 再按计划写 150~250 字 summary；
3. 用剧情状态引擎做单块硬校验（核心状态、10 章配额、流程章）；
4. 不通过就带着失败原因重写，连续失败则返回 ``blocked``，绝不写库。

边界：本模块只调模型、做校验，不读写数据库；写库由
``app.agents.author.generate_full_outline`` 负责。
"""
from __future__ import annotations

import json
import re
from typing import Any

from app.agents.continuity import empty_ledger, render_ledger, update_ledger
from app.plot_state import (
    CATEGORY_KEYWORDS,
    CATEGORY_LABELS,
    CORE_CATEGORIES,
    STATE_CATEGORIES,
    audit_blocks,
    audit_chapters,
)

DEFAULT_BLOCK_SIZE = 10
DEFAULT_MAX_RETRIES = 1
SUMMARY_MIN = 150
SUMMARY_MAX = 280

_LABEL_TO_CATEGORY: dict[str, str] = {
    label: key for key, label in CATEGORY_LABELS.items()
}
_LABEL_TO_CATEGORY.update({
    "目标": "goal",
    "计划": "goal",
    "关系变化": "relationship",
    "知识": "knowledge",
    "真相": "knowledge",
    "力量": "power",
    "权力": "power",
    "生死": "death",
    "冲突": "death",
    "地点": "location",
    "世界": "location",
    "转折": "reversal",
})
_FORMULA_TAGS = ("转折：", "代价：", "选择：", "目标：")

_CORE_HINTS = {
    "goal": "决定/计划/目标/打算/交易/条件/选择/拒绝/答应",
    "relationship": (
        "信任/背叛/答应/拒绝/发火/吵/不信/求/拦住/替/护/挡/陪/帮/"
        "欠/人情/托付/担心/怕/主动/认可/并肩/一起"
    ),
    "knowledge": (
        "发现/真相/秘密/原来/知道/查清/线索/证据/怀疑/认出/揭穿/隐瞒/骗"
    ),
    "power": "接伞/接杯/认主/换主/清零/得到/失去/能力",
}

#: 通用质量契约：每 10 章块至少出现多少次（可按 API 覆盖；0 = 关闭）。
#: 只约束“大纲里有没有这条线”，不替代人工审稿。
DEFAULT_QUALITY_TARGETS: dict[str, int] = {
    "goal": 3,
    "relationship": 3,
    "knowledge": 4,
    "power": 2,
    "reversal": 3,
}


def _scaled_target(target: int, length: int) -> int:
    """把 10 章目标按块长度折算；不足 10 章时至少 1 次。"""
    if target <= 0 or length <= 0:
        return 0
    return max(1, round(target * length / 10))


def _quality_line(targets: dict[str, int], length: int) -> str:
    parts = [
        f"{CATEGORY_LABELS.get(key, key)}≥{_scaled_target(value, length)}"
        for key, value in targets.items()
        if value
    ]
    return "本块质量目标：" + "、".join(parts)


def _quality_gaps(
    counts: dict[str, int],
    targets: dict[str, int],
    length: int,
) -> list[str]:
    """返回块级质量缺口描述。"""
    gaps: list[str] = []
    for category, target in targets.items():
        required = _scaled_target(int(target), length)
        if required and counts.get(category, 0) < required:
            gaps.append(
                f"{CATEGORY_LABELS.get(category, category)} "
                f"{counts.get(category, 0)} < {required}（质量目标）"
            )
    return gaps


def _targets_for_chapter(
    story_plan: dict | None,
    base: dict[str, int],
    chapter: int,
) -> dict[str, int]:
    """按弧覆盖块级质量目标；弧没配就沿用全局默认。"""
    targets = dict(base)
    if not isinstance(story_plan, dict):
        return targets
    for arc in story_plan.get("arcs") or []:
        if not isinstance(arc, dict) or not isinstance(
            arc.get("quality_targets"), dict
        ):
            continue
        try:
            start = int(arc.get("start") or 0)
            end = int(arc.get("end") or 0)
        except (TypeError, ValueError):
            continue
        if not (start <= chapter <= end):
            continue
        for key, value in arc["quality_targets"].items():
            try:
                targets[str(key)] = int(value)
            except (TypeError, ValueError):
                continue
        break
    return targets


def _parse_json_object(raw: str) -> dict:
    """从模型回执里取出 JSON 对象；容忍 ```json 围栏与前后废话。"""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON 对象")
    return json.loads(text[start:end + 1])


def _clip(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(
        value, ensure_ascii=False)
    return text[:limit]


def _project_header(project) -> list[str]:
    return [
        f"书名：{getattr(project, 'title', '') or '未命名'}",
        f"题材：{getattr(project, 'genre', '') or '未指定'}",
        f"核心设定：{_clip(getattr(project, 'premise', '') or '未提供', 600)}",
    ]


def _bible(project) -> dict:
    value = getattr(project, "plot_bible", None)
    return value if isinstance(value, dict) else {}


def _character_lines(characters: list[dict] | None) -> str:
    lines: list[str] = []
    for card in (characters or [])[:14]:
        if not isinstance(card, dict) or not card.get("name"):
            continue
        role = str(card.get("role") or "")
        goal = str(card.get("goal") or card.get("motivation") or "")
        aliases = "、".join(str(value) for value in (card.get("aliases") or []) if value)
        mention = f"（可称 {aliases}）" if aliases else ""
        lines.append(f"- {card['name']}{mention}｜{role}｜{_clip(goal, 80)}")
    return "\n".join(lines)


def _prior_lines(prior: list[dict] | None, limit: int = 16) -> str:
    lines: list[str] = []
    for item in (prior or [])[-limit:]:
        if not isinstance(item, dict):
            continue
        chapter = item.get("chapter")
        title = str(item.get("title") or "")
        summary = _clip(item.get("summary") or item.get("text") or "", 120)
        prefix = f"第{chapter}章" if chapter else "前文"
        lines.append(f"- {prefix}《{title}》：{summary}")
    return "\n".join(lines)


def _quota_line(length: int) -> str:
    relationship = max(1, round(length * 0.3))
    knowledge = max(1, round(length * 0.3))
    goal = max(1, round(length * 0.2))
    reversal = max(1, round(length * 0.2))
    procedural = max(1, round(length * 0.2))
    return (
        f"本块 {length} 章至少：关系 {relationship} 次、知识 {knowledge} 次、"
        f"目标 {goal} 次、反转 {reversal} 次；流程章不超过 {procedural} 章，"
        "且不能连续 3 章。"
    )


def _failure_block(reasons: list[str]) -> str:
    if not reasons:
        return ""
    return "\n".join(["", "上一轮未通过的原因（必须逐条修掉）：", *[
        f"- {reason}" for reason in reasons[:20]
    ]])


def build_plan_prompt(
    project,
    *,
    start: int,
    end: int,
    prior: list[dict] | None,
    characters: list[dict] | None,
    guidance: str | None = None,
    guidance_limit: int = 1200,
    enforce_block_quotas: bool = True,
    forbidden_terms: list[str] | None = None,
    failure_reasons: list[str] | None = None,
    existing_titles: set[str] | None = None,
    quality_targets: dict[str, int] | None = None,
    story_block: str | None = None,
    continuity_block: str | None = None,
) -> tuple[str, str]:
    """第一步：只规划每章 states / beats / 标题。"""
    length = end - start + 1
    system = (
        "你是网文大纲规划 agent。第一步只规划每章的状态变化，不写 summary。"
        "只输出 JSON，不要解释、不要 Markdown。"
    )
    parts = [
        "【第一步：状态规划】",
        *_project_header(project),
    ]
    if story_block:
        parts += ["", story_block]
    if continuity_block:
        parts += ["", continuity_block]
    parts += [
        "",
        "人物表（保持名字与立场不变）：",
        _character_lines(characters) or "未提供；请在本块同时给出 5~12 个人物。",
        "",
        "最近章节（衔接用，不要重复上一章已发生的动作）：",
        _prior_lines(prior) or "无，本块是开篇。",
        "",
        "状态维度（states 必须使用英文 key）：",
        "goal=目标/计划，relationship=关系，knowledge=知识/真相，"
        "power=力量/权力，resource=资源，death=生死/冲突，deadline=期限，"
        "location=地点/世界，reversal=反转。",
        "",
        "硬要求：",
        f"1. 只规划第 {start} 章到第 {end} 章，共 {length} 章，章号连续，不得缺章。",
        "2. 每章 states 至少 2 类，其中至少 2 类来自 "
        "goal/relationship/knowledge/power。",
        f"3. {_quota_line(length)}" if enforce_block_quotas else
        "3. 短分段按总纲安排实际转折和收束，不为了配额制造反转或节外生枝。",
        "4. 每章给 3 个 beat：目标、阻碍、转折/代价；主角必须做一个主动选择。",
        "5. 标题 2~6 字，不得与已有标题重复，也不得与相邻章同名。",
        "6. 不要写 summary，不要写正文。",
    ]
    if story_block:
        parts.append(
            "7. 必须服从上方全书剧情计划：当前剧情单元的结果要在单元末章前完成，"
            "不得把同一目标拖到下一单元，也不得重复上一单元已解决的问题。")
    if quality_targets:
        number = 8 if story_block else 7
        parts.append(f"{number}. {_quality_line(quality_targets, length)}")
    if existing_titles:
        sample = "、".join(sorted(existing_titles)[:600])
        parts += [
            "",
            f"全书已有标题（新标题不得与这些重复，参考前 600 个）：{sample}",
        ]
    if guidance:
        parts += ["", f"本段创作要求：{_clip(guidance, guidance_limit)}"]
    if forbidden_terms:
        parts += ["", f"禁写词（本段不得出现）：{'、'.join(forbidden_terms[:30])}"]
    if not characters:
        parts += [
            "",
            "另外在 JSON 顶层输出：",
            '"logline": "一句话主线",',
            '"characters": [{"name": "", "role": "", "goal": "", "arc": ""}]（5~12 个）',
        ]
    parts += [
        "",
        "输出 JSON：",
        '{"plans":[{"chapter":%d,"title":"","states":["goal","relationship"],'
        '"beats":["","",""],"in_story_time":""}]}' % start,
    ]
    parts.append(_failure_block(failure_reasons or []))
    return system, "\n".join(parts)


def build_summary_prompt(
    project,
    *,
    plans: list[dict],
    prior: list[dict] | None,
    characters: list[dict] | None,
    guidance: str | None = None,
    guidance_limit: int = 1200,
    forbidden_terms: list[str] | None = None,
    failure_reasons: list[str] | None = None,
    previous_events: list[dict] | None = None,
    quality_targets: dict[str, int] | None = None,
    story_block: str | None = None,
    continuity_block: str | None = None,
    promise_block: str | None = None,
    fixed_cast: bool = False,
) -> tuple[str, str]:
    """第二步：按状态计划写 summary。"""
    system = (
        "你是网文大纲主编。第二步根据状态计划写每章 summary。"
        "只输出 JSON，不要解释、不要 Markdown。"
    )
    parts = [
        "【第二步：章节摘要】",
        *_project_header(project),
    ]
    if story_block:
        parts += ["", story_block]
    if continuity_block:
        parts += ["", continuity_block]
    if promise_block:
        parts += [
            "",
            "【未兑现承诺｜本章至少推进或回收一条，不要只复述】",
            promise_block,
        ]
    parts += [
        "",
        "人物表：",
        _character_lines(characters) or "未提供",
        "",
        "最近章节（衔接用）：",
        _prior_lines(prior) or "无，本块是开篇。",
        "",
        "本块状态计划（章号、标题、states、beats 必须照此写）：",
        json.dumps(plans, ensure_ascii=False, indent=1),
        "",
        "硬要求：",
        "1. 每章 summary 150~280 字，写清目标、阻碍、转折、代价/钩子。",
        ("2. 使用人物表中的姓名或已列称呼；主角做主动选择。每章至少涉及"
         "两名已登场人物，可以通过行动的后果涉及未到场人物；若当章只有一人已登场，按单人章写。"
         if fixed_cast else "2. 至少涉及 2 名不同的登记人物；主角必须做主动选择。"),
        "3. 不得复述上一章已发生的动作；相邻章不得用同一种结尾方式。",
        "4. 不要写「转折：」「代价：」「选择：」这类标签。",
        "5. 严格按计划的章号和标题输出，不得缺章、不得改章号。",
        "6. summary 里要自然出现与 states 对应的动作或信息词；"
        "可用词参考（自然使用，不要硬塞）：",
        "   关系：信任/背叛/答应/拒绝/发火/吵/不信/求/拦住/替/护/挡/陪/帮/"
        "欠/人情/托付/担心/怕/主动/认可/并肩/一起",
        "   知识：发现/真相/秘密/原来/知道/查清/线索/证据/怀疑/认出/揭穿/隐瞒",
        "   目标：决定/计划/目标/打算/交易/条件/选择/拒绝/答应",
        "   力量：接伞/接杯/认主/换主/清零/得到/失去/能力",
    ]
    if fixed_cast and characters:
        cast_names = [str(card.get("name")) for card in characters
                      if isinstance(card, dict) and card.get("name")]
        if cast_names:
            parts.append(
                "本块人物硬约束：每章 summary 必须原样写出至少两名人物姓名。"
                "不要只写‘他/她/对方’，可用姓名：" + "、".join(cast_names[:14])
            )
    if story_block:
        parts.append(
            "7. 必须按上方全书剧情计划推进：单元结果要在单元末章前交付；"
            "不得用回忆/解释/赶路/吃饭等日常填充章节。")
    if quality_targets:
        number = 8 if story_block else 7
        parts.append(f"{number}. {_quality_line(quality_targets, len(plans))}")
    if guidance:
        parts += ["", f"本段创作要求：{_clip(guidance, guidance_limit)}"]
    if forbidden_terms:
        parts += ["", f"禁写词（本段不得出现）：{'、'.join(forbidden_terms[:30])}"]
    if previous_events:
        parts += ["", "上一轮不合格的章节（请重写这些章，其他章可保留）："]
        for event in previous_events[:12]:
            parts.append(
                f"- 第{event.get('chapter')}章：{_clip(event.get('summary') or '', 160)}"
            )
    parts += [
        "",
        "输出 JSON：",
        '{"events":[{"chapter":%d,"title":"","summary":""}]}' % plans[0]["chapter"],
    ]
    parts.append(_failure_block(failure_reasons or []))
    return system, "\n".join(parts)


def build_repair_prompt(
    project,
    *,
    plan: dict,
    event: dict | None,
    previous_event: dict | None,
    next_event: dict | None,
    characters: list[dict] | None,
    guidance: str | None = None,
    guidance_limit: int = 1200,
    forbidden_terms: list[str] | None = None,
    failure_reasons: list[str] | None = None,
    required_categories: list[str] | None = None,
    fixed_cast: bool = False,
) -> tuple[str, str]:
    """整块重写失败后，只修问题章。"""
    system = "你是网文大纲主编。只重写指定的一章，只输出 JSON。"
    parts = [
        "【单章修复】",
        *_project_header(project),
        "",
        "人物表：",
        _character_lines(characters) or "未提供",
        "",
        f"本章计划：{json.dumps(plan, ensure_ascii=False)}",
        f"上一章结尾：{_clip((previous_event or {}).get('summary') or '', 180) or '无'}",
        f"下一章开头：{_clip((next_event or {}).get('summary') or '', 180) or '无'}",
        f"原稿：{_clip((event or {}).get('summary') or '', 260) or '无'}",
        "",
        "必须修掉的问题：",
        *[f"- {reason}" for reason in (failure_reasons or [])[:8]],
        "",
        "要求：",
        "1. 只重写这一章，summary 150~250 字。",
        "2. 至少出现 2 类核心状态（目标/关系/知识/力量），并自然使用对应关键词。",
        (f"3. 至少涉及 {min(2, len(characters or []))} 名人物表中的不同人物，"
         "可以使用已列称呼；主角做主动选择。"
         if fixed_cast else "3. 至少涉及 2 名不同的登记人物；主角做主动选择。"),
        "4. 不要写「转折：」「代价：」「选择：」标签。",
        "5. 与上一章、下一章自然衔接，不复述已经发生的动作。",
        "",
        "可用词参考：",
        "   关系：信任/背叛/答应/拒绝/发火/吵/不信/求/拦住/替/护/挡/陪/帮/"
        "欠/人情/托付/担心/怕/主动/认可/并肩/一起",
        "   知识：发现/真相/秘密/原来/知道/查清/线索/证据/怀疑/认出/揭穿/隐瞒",
        "   目标：决定/计划/目标/打算/交易/条件/选择/拒绝/答应",
        "   力量：接伞/接杯/认主/换主/清零/得到/失去/能力",
        "",
        '输出 JSON：{"chapter":%d,"title":"%s","summary":""}' % (
            plan["chapter"], plan["title"]),
    ]
    if fixed_cast and characters:
        cast_names = [str(card.get("name")) for card in characters
                      if isinstance(card, dict) and card.get("name")]
        if cast_names:
            parts.append(
                "人物硬约束：summary 必须原样写出至少两名人物姓名，不能只用代词。"
                "本章可用姓名：" + "、".join(cast_names[:14])
            )
    if required_categories:
        parts += [
            "",
            "本章必须补上的状态："
            + "、".join(
                CATEGORY_LABELS.get(item, item)
                for item in required_categories),
        ]
    if guidance:
        parts += ["", f"本段创作要求：{_clip(guidance, guidance_limit)}"]
    if forbidden_terms:
        parts += ["", f"禁写词（本段不得出现）：{'、'.join(forbidden_terms[:30])}"]
    return system, "\n".join(parts)


def _eligible_cast(characters: list[dict] | None, chapter: int, fixed_cast: bool) -> list[dict]:
    return [
        card for card in (characters or [])
        if isinstance(card, dict) and card.get("name")
        and (not fixed_cast or card.get("debut", 1) <= chapter)
    ]


def _summary_structure_reasons(
    summary: str,
    *,
    chapter: int,
    characters: list[dict] | None,
    forbidden_terms: list[str] | None,
    fixed_cast: bool,
) -> list[str]:
    reasons: list[str] = []
    if len(summary) < SUMMARY_MIN or len(summary) > SUMMARY_MAX:
        reasons.append(
            f"第{chapter}章 summary {len(summary)} 字，"
            f"要求 {SUMMARY_MIN}~{SUMMARY_MAX} 字")
    for tag in _FORMULA_TAGS:
        if tag in summary:
            reasons.append(f"第{chapter}章 summary 出现标签「{tag}」")
            break
    for term in forbidden_terms or []:
        if term and term in summary:
            reasons.append(f"第{chapter}章 summary 出现禁写词「{term}」")
    eligible = _eligible_cast(characters, chapter, fixed_cast)
    minimum = min(2, len({card["name"] for card in eligible})) if fixed_cast else 2
    if eligible and len(_characters_in(summary, eligible)) < minimum:
        reasons.append(f"第{chapter}章 summary 少于 {minimum} 名不同的已登记人物")
    return reasons


def _validate_single_event(
    summary: str,
    *,
    plan: dict,
    characters: list[dict] | None,
    forbidden_terms: list[str] | None,
    required_categories: list[str] | None = None,
    fixed_cast: bool = False,
) -> tuple[dict | None, list[str]]:
    reasons = _summary_structure_reasons(
        summary, chapter=plan["chapter"], characters=characters,
        forbidden_terms=forbidden_terms, fixed_cast=fixed_cast,
    )
    report = audit_chapters([summary], start_chapter=plan["chapter"])
    actual_categories = report.chapters[0].categories
    if len(report.chapters[0].core_categories) < 2:
        hints = "；".join(
            f"{CATEGORY_LABELS.get(item, item)}可用词：{_category_hint(item)}"
            for item in CORE_CATEGORIES
        )
        reasons.append(
            f"第{plan['chapter']}章实际核心状态 "
            f"{len(report.chapters[0].core_categories)} 类，至少 2 类；{hints}")
    for category in required_categories or []:
        if category not in actual_categories:
            reasons.append(
                f"第{plan['chapter']}章缺少必须补上的状态："
                f"{CATEGORY_LABELS.get(category, category)}；"
                f"可用词：{_category_hint(category)}")
    if reasons:
        return None, reasons
    return {
        "chapter": plan["chapter"],
        "title": plan["title"],
        "summary": summary,
        "states": plan["states"],
        "in_story_time": plan.get("in_story_time") or "",
    }, []


def _repair_block(
    project,
    provider,
    *,
    plans: list[dict],
    events: list[dict],
    characters: list[dict] | None,
    guidance: str | None,
    forbidden_terms: list[str] | None,
    max_retries: int,
    usage: dict,
    guidance_limit: int = 1200,
    quality_targets: dict[str, int] | None = None,
    fixed_cast: bool = False,
) -> tuple[list[dict], list[int]]:
    """只重写有摘要结构问题、核心状态缺口或质量缺口的章节。"""
    by_chapter = {event["chapter"]: event for event in events}
    chapter_reports = {}
    repair_targets: dict[int, set[str]] = {}
    structure_issues: dict[int, list[str]] = {}
    for plan in plans:
        chapter = plan["chapter"]
        event = by_chapter.get(chapter)
        if event is None:
            return [], []
        reasons = _summary_structure_reasons(
            event["summary"], chapter=chapter, characters=characters,
            forbidden_terms=forbidden_terms, fixed_cast=fixed_cast,
        )
        if reasons:
            structure_issues[chapter] = reasons
            repair_targets.setdefault(chapter, set())
        report = audit_chapters([event["summary"]], start_chapter=chapter)
        chapter_reports[chapter] = report.chapters[0]
        if len(report.chapters[0].core_categories) < 2:
            missing = [
                item for item in CORE_CATEGORIES
                if item not in report.chapters[0].categories
            ][:2]
            repair_targets.setdefault(chapter, set()).update(missing)

    block_report = audit_blocks(
        audit_chapters(
            [event["summary"] for event in events],
            start_chapter=plans[0]["chapter"],
        ),
        block_size=len(events),
    )
    counts = block_report[0]["counts"] if block_report else {}
    for category, target in (quality_targets or {}).items():
        required = _scaled_target(int(target), len(events))
        missing = required - counts.get(category, 0)
        if missing <= 0:
            continue
        candidates = [
            plan["chapter"] for plan in plans
            if category not in chapter_reports[plan["chapter"]].categories
        ]
        for chapter in candidates[:missing]:
            repair_targets.setdefault(chapter, set()).add(category)

    if not repair_targets:
        return [by_chapter[plan["chapter"]] for plan in plans], []

    repaired: list[int] = []
    for chapter in sorted(repair_targets):
        plan = next(item for item in plans if item["chapter"] == chapter)
        event = by_chapter[chapter]
        required_categories = sorted(repair_targets[chapter])
        reasons = list(structure_issues.get(chapter, []))
        if required_categories:
            reasons.append(f"第{chapter}章需要补上：" + "、".join(
                CATEGORY_LABELS.get(item, item) for item in required_categories))
        repair_cast = _eligible_cast(characters, chapter, fixed_cast)
        fixed = False
        for attempt in range(max_retries + 1):
            attempt_reasons = [
                *reasons,
                f"这是第 {attempt + 1}/{max_retries + 1} 次修订。请改用与上一候选不同的叙述路径，"
                "并显式写出两名可用人物的姓名，不要复用上一候选的代词结构。",
            ]
            system, user = build_repair_prompt(
                project,
                plan=plan,
                event=event,
                previous_event=by_chapter.get(chapter - 1),
                next_event=by_chapter.get(chapter + 1),
                characters=repair_cast,
                guidance=guidance,
                guidance_limit=guidance_limit,
                forbidden_terms=forbidden_terms,
                failure_reasons=attempt_reasons,
                required_categories=required_categories,
                fixed_cast=fixed_cast,
            )
            try:
                payload = _chat_json(provider, system, user, usage)
            except Exception as exc:  # noqa: BLE001
                reasons = [
                    f"模型调用/解析失败：{type(exc).__name__}: {exc}"]
                continue
            summary = str(payload.get("summary") or "").strip()
            new_event, reasons = _validate_single_event(
                summary,
                plan=plan,
                characters=characters,
                forbidden_terms=forbidden_terms,
                required_categories=required_categories,
                fixed_cast=fixed_cast,
            )
            if new_event:
                by_chapter[chapter] = new_event
                repaired.append(chapter)
                fixed = True
                break
        if not fixed:
            return [], repaired
    return [by_chapter[plan["chapter"]] for plan in plans], repaired


def _chat_json(provider, system: str, user: str, usage: dict) -> dict:
    """调用模型并解析 JSON；usage 是可变累加器。"""
    raw = provider.chat(system, user)
    last = getattr(provider, "last_usage", None)
    if isinstance(last, dict):
        usage["prompt_tokens"] += int(last.get("prompt_tokens") or 0)
        usage["completion_tokens"] += int(last.get("completion_tokens") or 0)
        usage["total_tokens"] += int(last.get("total_tokens") or 0)
    usage["calls"] += 1
    return _parse_json_object(str(raw or ""))


def _normalize_states(raw: Any) -> list[str]:
    result: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        key = str(item or "").strip()
        category = key if key in STATE_CATEGORIES else _LABEL_TO_CATEGORY.get(key)
        if category and category not in result:
            result.append(category)
    return result


def _validate_plans(
    payload: dict,
    *,
    start: int,
    end: int,
    used_titles: set[str],
    forbidden_terms: list[str] | None = None,
) -> tuple[list[dict], list[str], str, list[dict]]:
    plans_raw = payload.get("plans")
    reasons: list[str] = []
    if not isinstance(plans_raw, list):
        return [], ["没有返回 plans 数组"], "", []
    by_chapter: dict[int, dict] = {}
    for row in plans_raw:
        if not isinstance(row, dict):
            continue
        try:
            chapter = int(row.get("chapter"))
        except (TypeError, ValueError):
            continue
        if chapter < start or chapter > end:
            continue
        title = str(row.get("title") or "").strip()
        states = _normalize_states(row.get("states"))
        core = [item for item in states if item in CORE_CATEGORIES]
        beats = [
            str(item).strip() for item in (row.get("beats") or [])
            if str(item).strip()
        ]
        if not title:
            reasons.append(f"第{chapter}章缺少标题")
        elif len(title) > 12:
            reasons.append(f"第{chapter}章标题《{title}》超过 12 字")
        elif title in used_titles:
            reasons.append(f"第{chapter}章标题《{title}》与已有标题重复")
        for term in forbidden_terms or []:
            if term and term in title:
                reasons.append(f"第{chapter}章标题出现禁写词「{term}」")
        if len(states) < 2:
            reasons.append(
                f"第{chapter}章 states 只有 {len(states)} 类，至少 2 类")
        if len(core) < 1:
            reasons.append(
                f"第{chapter}章核心状态 0 类，"
                "至少 1 类来自 goal/relationship/knowledge/power")
        if len(beats) < 3:
            reasons.append(f"第{chapter}章 beat 只有 {len(beats)} 个，至少 3 个")
        by_chapter[chapter] = {
            "chapter": chapter,
            "title": title,
            "states": states,
            "beats": beats,
            "in_story_time": str(row.get("in_story_time") or ""),
        }
    missing = [chapter for chapter in range(start, end + 1)
               if chapter not in by_chapter]
    if missing:
        reasons.append(f"缺少章节：{missing[:12]}")
    titles = [item["title"] for item in by_chapter.values()]
    duplicates = sorted({title for title in titles if titles.count(title) > 1})
    if duplicates:
        reasons.append(f"本块标题重复：{duplicates}")
    logline = str(payload.get("logline") or "")
    characters = [
        item for item in (payload.get("characters") or [])
        if isinstance(item, dict) and item.get("name")
    ]
    return (
        [by_chapter[chapter] for chapter in sorted(by_chapter)],
        reasons,
        logline,
        characters,
    )


def _characters_in(text: str, characters: list[dict] | None) -> set[str]:
    """Identify canonical people once, even when several aliases appear."""
    forms: dict[str, set[str]] = {}
    for card in characters or []:
        if not isinstance(card, dict) or not card.get("name"):
            continue
        name = str(card["name"])
        for raw in [name, *(card.get("aliases") or [])]:
            if isinstance(raw, str) and raw.strip():
                forms.setdefault(raw.strip(), set()).add(name)
    if not forms:
        return set()
    # Match the longest form at each position, so 林师父 does not count as
    # two people when someone else uses 师父 as an alias.
    pattern = "|".join(re.escape(form) for form in sorted(forms, key=lambda form: (-len(form), form)))
    return {next(iter(forms[match.group()])) for match in re.finditer(pattern, text)
            if len(forms[match.group()]) == 1}


def _category_hint(category: str) -> str:
    return _CORE_HINTS.get(category) or "/".join(
        CATEGORY_KEYWORDS.get(category, ())[:8])


def _engine_coverage_reason(events: list[dict], engine: str | None) -> str:
    """块内至少四成章节要围绕本弧主引擎展开。"""
    if not engine:
        return ""
    from app.agents.story_capacity import (
        ENGINE_COVERAGE_KEYWORDS,
        ENGINE_LABELS,
        chapter_matches_engine,
    )

    if engine not in ENGINE_COVERAGE_KEYWORDS:
        return ""
    covered = sum(
        1 for event in events
        if chapter_matches_engine(str(event.get("summary") or ""), engine)
    )
    required = max(1, round(len(events) * 0.4))
    if covered >= required:
        return ""
    return (
        f"本块主引擎「{ENGINE_LABELS.get(engine, engine)}」只覆盖 "
        f"{covered}/{len(events)} 章，至少 {required} 章要围绕"
        "该引擎的具体冲突展开，不能只写人物对话或查账"
    )


def _validate_events(
    payload: dict,
    *,
    plans: list[dict],
    characters: list[dict] | None,
    used_titles: set[str],
    forbidden_terms: list[str] | None,
    quality_targets: dict[str, int] | None = None,
    prior: list[dict] | None = None,
    enable_repetition: bool = False,
    engine: str | None = None,
    enforce_block_quotas: bool = True,
    fixed_cast: bool = False,
) -> tuple[list[dict], list[str]]:
    rows = payload.get("events")
    if not isinstance(rows, list):
        return [], ["没有返回 events 数组"]
    by_chapter: dict[int, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            chapter = int(row.get("chapter"))
        except (TypeError, ValueError):
            continue
        by_chapter[chapter] = row

    reasons: list[str] = []
    events: list[dict] = []
    for plan in plans:
        chapter = plan["chapter"]
        row = by_chapter.get(chapter)
        if row is None:
            reasons.append(f"缺少第{chapter}章 summary")
            continue
        summary = str(row.get("summary") or "").strip()
        title = plan["title"]
        reasons.extend(_summary_structure_reasons(
            summary, chapter=chapter, characters=characters,
            forbidden_terms=forbidden_terms, fixed_cast=fixed_cast,
        ))
        if title in used_titles:
            reasons.append(f"第{chapter}章标题《{title}》与已有标题重复")
        events.append({
            "chapter": chapter,
            "title": title,
            "summary": summary,
            "states": plan["states"],
            "in_story_time": plan.get("in_story_time") or "",
        })

    if len(events) != len(plans):
        return events, reasons

    report = audit_chapters(
        [event["summary"] for event in events],
        start_chapter=plans[0]["chapter"],
    )
    for chapter_state in report.chapters:
        if len(chapter_state.core_categories) < 2:
            hints = "；".join(
                f"{CATEGORY_LABELS.get(item, item)}可用词：{_category_hint(item)}"
                for item in CORE_CATEGORIES
            )
            reasons.append(
                f"第{chapter_state.chapter}章实际核心状态 "
                f"{len(chapter_state.core_categories)} 类，至少 2 类；{hints}"
            )

    block_report = audit_blocks(report, block_size=len(events))
    if block_report:
        if enforce_block_quotas and not block_report[0]["ok"]:
            reasons.extend(block_report[0]["failures"])
        gaps = _quality_gaps(
            block_report[0]["counts"],
            quality_targets or {},
            len(events),
        )
        if gaps:
            reasons.append(
                f"块 {plans[0]['chapter']}-{plans[-1]['chapter']}："
                + "；".join(gaps))

    if engine:
        coverage_reason = _engine_coverage_reason(events, engine)
        if coverage_reason:
            reasons.append(coverage_reason)

    if enable_repetition:
        from app.plot_state.novelty import find_repetitions

        history = [item for item in (prior or []) if isinstance(item, dict)]
        hits = find_repetitions(history + events, window=20)
        block_start = plans[0]["chapter"]
        block_end = plans[-1]["chapter"]
        for hit in hits:
            if not block_start <= hit["chapter"] <= block_end:
                continue
            reasons.append(
                f"第{hit['chapter']}章与第{hit['similar_to']}章高度相似"
                f"（{hit['reason']}，相似度 {hit['score']}），必须换一个事件推进，"
                "不得换词重写同一段")
            if len(reasons) >= 12:
                break
    return events, reasons


def _arc_engine(story_plan: dict | None, chapter: int) -> str:
    for arc in (story_plan or {}).get("arcs") or []:
        if not isinstance(arc, dict):
            continue
        try:
            if int(arc["start"]) <= chapter <= int(arc["end"]):
                return str(arc.get("engine") or "")
        except (KeyError, TypeError, ValueError):
            continue
    return ""


def _generate_block(
    project,
    provider,
    *,
    start: int,
    end: int,
    prior: list[dict] | None,
    characters: list[dict] | None,
    used_titles: set[str],
    guidance: str | None,
    forbidden_terms: list[str] | None,
    max_retries: int,
    usage: dict,
    guidance_limit: int = 1200,
    enforce_block_quotas: bool = True,
    fixed_cast: bool = False,
    quality_targets: dict[str, int] | None = None,
    story_plan: dict | None = None,
    story_budget: dict | None = None,
    continuity: dict | None = None,
    promise_lines: str | None = None,
    written_brief: str | None = None,
) -> dict:
    from app.agents.story_plan import render_story_plan_block

    story_block = render_story_plan_block(
        story_plan, start, budget=story_budget) or None
    continuity_block = "\n\n".join(
        part for part in (written_brief, render_ledger(continuity, start) or None) if part
    ) or None
    plan_reasons: list[str] = []
    plans: list[dict] = []
    logline = ""
    block_characters = list(characters or [])
    for attempt in range(max_retries + 1):
        system, user = build_plan_prompt(
            project,
            start=start, end=end,
            prior=prior,
            characters=block_characters or characters,
            guidance=guidance,
            guidance_limit=guidance_limit,
            enforce_block_quotas=enforce_block_quotas,
            forbidden_terms=forbidden_terms,
            failure_reasons=plan_reasons,
            existing_titles=used_titles,
            quality_targets=quality_targets,
            story_block=story_block,
            continuity_block=continuity_block,
        )
        try:
            payload = _chat_json(provider, system, user, usage)
        except Exception as exc:  # noqa: BLE001 —— 单次失败可重试
            plan_reasons = [f"模型调用/解析失败：{type(exc).__name__}: {exc}"]
            continue
        plans, plan_reasons, logline, new_characters = _validate_plans(
            payload, start=start, end=end, used_titles=used_titles,
            forbidden_terms=forbidden_terms)
        if new_characters and not fixed_cast:
            block_characters = new_characters
        if not plan_reasons:
            break
        if attempt >= max_retries:
            return {
                "status": "blocked",
                "failed_block": {
                    "start": start, "end": end,
                    "stage": "states",
                    "reasons": plan_reasons,
                },
                "reason": f"第{start}–{end}章状态规划未通过：{plan_reasons[0]}",
            }

    summary_reasons: list[str] = []
    previous_events: list[dict] = []
    engine_rewrites: list[dict] = []
    engine_rewrite_attempts = 0
    for attempt in range(max_retries + 1):
        system, user = build_summary_prompt(
            project,
            plans=plans,
            prior=prior,
            characters=block_characters or characters,
            guidance=guidance,
            guidance_limit=guidance_limit,
            forbidden_terms=forbidden_terms,
            failure_reasons=summary_reasons,
            previous_events=previous_events,
            quality_targets=quality_targets,
            story_block=story_block,
            continuity_block=continuity_block,
            promise_block=promise_lines,
            fixed_cast=fixed_cast,
        )
        try:
            payload = _chat_json(provider, system, user, usage)
        except Exception as exc:  # noqa: BLE001
            summary_reasons = [
                f"模型调用/解析失败：{type(exc).__name__}: {exc}"]
            continue
        events, summary_reasons = _validate_events(
            payload,
            plans=plans,
            characters=block_characters or characters,
            used_titles=used_titles,
            forbidden_terms=forbidden_terms,
            quality_targets=quality_targets,
            enforce_block_quotas=enforce_block_quotas,
            fixed_cast=fixed_cast,
            prior=prior,
            enable_repetition=story_plan is not None,
            engine=_arc_engine(story_plan, start),
        )
        if (
            summary_reasons
            and any("主引擎" in item for item in summary_reasons)
            and story_plan is not None
            and engine_rewrite_attempts < 1
        ):
            from app.agents.engine_units import rewrite_current_unit_on_failure

            rewrite = rewrite_current_unit_on_failure(
                provider, project, story_plan, start, end,
                _arc_engine(story_plan, start), summary_reasons,
                characters=block_characters or characters,
                forbidden_terms=forbidden_terms,
            )
            if rewrite.get("status") == "rewritten":
                story_block = render_story_plan_block(
                    story_plan, start, budget=story_budget) or None
                engine_rewrites.append(rewrite)
                engine_rewrite_attempts += 1
                previous_events = events
                continue
        if not summary_reasons:
            return {
                "status": "generated",
                "events": events,
                "plans": plans,
                "logline": logline,
                "characters": block_characters,
                "engine_rewrites": engine_rewrites,
            }
        previous_events = events
        if attempt >= max_retries:
            repaired_events, repaired = _repair_block(
                project, provider,
                plans=plans,
                events=events,
                characters=block_characters or characters,
                guidance=guidance,
                guidance_limit=guidance_limit,
                forbidden_terms=forbidden_terms,
                max_retries=max_retries,
                usage=usage,
                quality_targets=quality_targets,
                fixed_cast=fixed_cast,
            )
            if repaired_events:
                _, remaining_reasons = _validate_events(
                    {"events": repaired_events},
                    plans=plans,
                    characters=block_characters or characters,
                    used_titles=used_titles,
                    forbidden_terms=forbidden_terms,
                    quality_targets=quality_targets,
                    enforce_block_quotas=enforce_block_quotas,
                    fixed_cast=fixed_cast,
                    prior=prior,
                    enable_repetition=story_plan is not None,
                    engine=_arc_engine(story_plan, start),
                )
                if not remaining_reasons:
                    return {
                        "status": "generated",
                        "events": repaired_events,
                        "plans": plans,
                        "logline": logline,
                        "characters": block_characters,
                        "repaired": repaired,
                        "engine_rewrites": engine_rewrites,
                    }
            return {
                "status": "blocked",
                "failed_block": {
                    "start": start, "end": end,
                    "stage": "summary",
                    "reasons": summary_reasons,
                },
                "reason": f"第{start}–{end}章 summary 未通过：{summary_reasons[0]}",
                "engine_rewrites": engine_rewrites,
            }
    return {
        "status": "blocked",
        "failed_block": {
            "start": start, "end": end,
            "stage": "summary",
            "reasons": summary_reasons,
        },
        "reason": f"第{start}–{end}章生成失败",
        "engine_rewrites": engine_rewrites,
    }


def generate_state_first_outline(
    project,
    provider,
    *,
    chapters: int,
    start: int = 1,
    end: int | None = None,
    prior: list[dict] | None = None,
    characters: list[dict] | None = None,
    block_size: int = DEFAULT_BLOCK_SIZE,
    max_retries: int = DEFAULT_MAX_RETRIES,
    existing_titles: set[str] | None = None,
    guidance: str | None = None,
    guidance_limit: int = 1200,
    enforce_block_quotas: bool = True,
    fixed_cast: bool = False,
    forbidden_terms: list[str] | None = None,
    quality_targets: dict[str, int] | None = None,
    story_plan: dict | None = None,
    story_budget: dict | None = None,
    continuity: dict | None = None,
    promise_lines: str | None = None,
    written_brief: str | None = None,
) -> dict:
    """按块生成 ``[start, end]``，全部通过后才返回 generated。

    返回的 ``events`` 带真实章号；``plot_state`` 是本段汇总。
    ``blocked`` 时 ``events`` 只用于调试，调用方不得写库。
    ``story_plan`` 存在时，每块都会带上当前弧/单元目标，并启用重复检测。
    ``continuity`` 是跨块连续性账本，块间自动更新并注入下一块提示词。
    """
    start = max(1, int(start))
    end = min(int(chapters), int(end or chapters))
    block_size = max(2, int(block_size))
    max_retries = max(0, int(max_retries))
    resolved_targets = dict(DEFAULT_QUALITY_TARGETS) if enforce_block_quotas else {}
    resolved_targets.update(quality_targets or {})
    ledger = continuity if isinstance(continuity, dict) else empty_ledger()
    usage = {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }
    used_titles = set(existing_titles or set())
    all_events: list[dict] = []
    all_timeline: list[dict] = []
    block_reports: list[dict] = []
    logline = ""
    all_characters = list(characters or [])
    block_count = 0
    repaired_chapters: list[int] = []
    all_engine_rewrites: list[dict] = []
    cursor = start

    while cursor <= end:
        # 块边界必须与整段复检的 10 章块一致：从 start 起每 10 章一块。
        # 旧逻辑按「补齐绝对 10 章块」切分，start=35 会切成 35-40 + 41-50，
        # 复检却按 35-44 / 45-54 统计，导致 75-84 这类跨块区间漏检。
        block_end = min(end, cursor + block_size - 1)
        block_count += 1
        result = _generate_block(
            project, provider,
            start=cursor, end=block_end,
            prior=(prior if not all_events else all_events),
            characters=all_characters or characters,
            used_titles=used_titles,
            guidance=guidance,
            guidance_limit=guidance_limit,
            enforce_block_quotas=enforce_block_quotas,
            fixed_cast=fixed_cast,
            forbidden_terms=forbidden_terms,
            max_retries=max_retries,
            usage=usage,
            quality_targets=_targets_for_chapter(
                story_plan, resolved_targets, cursor),
            story_plan=story_plan,
            story_budget=story_budget,
            continuity=ledger,
            promise_lines=promise_lines,
            written_brief=written_brief,
        )
        all_engine_rewrites.extend(result.get("engine_rewrites") or [])
        if result["status"] != "generated":
            return {
                "status": "blocked",
                "reason": result.get("reason") or "状态先行生成失败",
                "failed_block": result.get("failed_block"),
                "events": all_events,
                "timeline": all_timeline,
                "blocks": block_count,
                "calls": usage["calls"],
                "prompt_tokens": usage["prompt_tokens"],
                "completion_tokens": usage["completion_tokens"],
                "total_tokens": usage["total_tokens"],
                "block_reports": block_reports,
                "characters": all_characters,
                "logline": logline,
                "repaired_chapters": repaired_chapters,
                "engine_rewrites": all_engine_rewrites,
                "continuity": ledger,
            }
        events = result["events"]
        all_events.extend(events)
        repaired_chapters.extend(result.get("repaired") or [])
        used_titles.update(event["title"] for event in events)
        for event in events:
            all_timeline.append({
                "chapter": event["chapter"],
                "in_story_time": event.get("in_story_time") or "",
                "event": event["summary"][:40],
            })
        if result.get("characters"):
            all_characters = result["characters"]
        ledger = update_ledger(ledger, events, all_characters, block_end)
        if result.get("logline"):
            logline = result["logline"]
        report = audit_chapters(
            [event["summary"] for event in events],
            start_chapter=cursor,
        )
        block_report = audit_blocks(report, block_size=len(events))
        block_reports.append({
            "start": cursor, "end": block_end,
            "repaired": result.get("repaired") or [],
            **(block_report[0] if block_report else {}),
        })
        cursor = block_end + 1

    # 整段再按真实 10 章块复检一次，防止块边界错位漏检；
    # 同时抓跨块的连续流程章（单块内 max_run 允许 2，跨块 3 章才是真拖）。
    from app.plot_state.novelty import audit_pacing

    pacing = audit_pacing(
        [event["summary"] for event in all_events],
        start_chapter=start,
        block_size=10,
    )
    full_blocks = pacing["blocks"]
    failed = pacing["failed_blocks"] if enforce_block_quotas else []
    procedural_runs = pacing["procedural_runs"]
    quality_failed: list[dict] = []
    for block in full_blocks:
        gaps = _quality_gaps(
            block["counts"],
            _targets_for_chapter(story_plan, resolved_targets, block["start"]),
            block["length"],
        )
        if gaps:
            quality_failed.append({**block, "failures": gaps})
    if failed or quality_failed or procedural_runs:
        if failed or quality_failed:
            first = failed[0] if failed else quality_failed[0]
        else:
            run = procedural_runs[0]
            first = {
                "start": run["start"],
                "end": run["end"],
                "failures": [
                    f"连续流程章 {run['length']} > 2（跨块）"
                ],
            }
        if failed:
            reason = f"{len(failed)} 个 10 章块未达标"
        elif quality_failed:
            reason = f"{len(quality_failed)} 个 10 章块未达到质量目标"
        else:
            reason = f"{len(procedural_runs)} 段连续流程章跨块堆积"
        return {
            "status": "blocked",
            "reason": reason,
            "failed_block": first,
            "events": all_events,
            "timeline": all_timeline,
            "blocks": block_count,
            "calls": usage["calls"],
            "prompt_tokens": usage["prompt_tokens"],
            "completion_tokens": usage["completion_tokens"],
            "total_tokens": usage["total_tokens"],
            "block_reports": block_reports,
            "characters": all_characters,
            "logline": logline,
            "repaired_chapters": repaired_chapters,
            "quality_targets": resolved_targets,
            "engine_rewrites": all_engine_rewrites,
            "continuity": ledger,
        }

    arc_coverage = None
    if story_plan:
        from app.plot_state.novelty import audit_arc_coverage

        arc_coverage = audit_arc_coverage(story_plan, all_events)

    return {
        "status": "generated",
        "events": all_events,
        "timeline": all_timeline,
        "blocks": block_count,
        "calls": usage["calls"],
        "prompt_tokens": usage["prompt_tokens"],
        "completion_tokens": usage["completion_tokens"],
        "total_tokens": usage["total_tokens"],
        "block_reports": block_reports,
        "plot_state": pacing["summary"],
        "characters": all_characters,
        "logline": logline,
        "repaired_chapters": repaired_chapters,
        "quality_targets": resolved_targets,
        "arc_coverage": arc_coverage,
        "engine_rewrites": all_engine_rewrites,
        "continuity": ledger,
    }
