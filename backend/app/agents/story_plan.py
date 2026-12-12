# -*- coding: utf-8 -*-
"""全书剧情计划：把「预算」落成可执行的弧线 / 剧情单元 / 素材账本。

为什么需要它：状态先行生成器每块只看最近 6 章，模型不知道「这 10 章在
全书什么位置、这一弧要解决什么、这个单元必须交付什么结果」。于是最省力
的写法就是拖——同一目标反复查、同一冲突反复吵，1000 章写成 100 章的量。

本模块做三件事：

1. 先让模型产出**骨架**：logline / 幕 / 弧线 / 素材账本 / 母题账本；
2. 再按弧批量产出**剧情单元**（每单元约 10 章，必须有独立问题和结果）；
3. 用确定性规则校验（弧线首尾相接、单元覆盖、峰位、账本回收），
   不合格就带着原因重试；仍不合格则降级为「只有弧线」，绝不阻断大纲。

计划存 ``project.plot_bible["story_plan"]``，预算存 ``["story_budget"]``。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from app.agents.story_budget import (
    PLOT_UNITS_PER_ARC,
    build_story_budget,
    render_budget_block,
)
from app.agents.story_capacity import (
    ENGINE_LABELS,
    audit_story_capacity,
    should_block_capacity,
)

logger = logging.getLogger(__name__)

#: 少于这个章数不做弧线计划：短篇用旧的整篇规划更省。
MIN_PLAN_CHAPTERS = 200
#: 骨架最多重试次数；失败就降级，不阻断大纲。
DEFAULT_MAX_RETRIES = 1
#: 每次调用规划几条弧的剧情单元（控制单次输出长度）。
UNIT_BATCH_ARCS = 6
#: 单弧单元数上下限。
MIN_UNITS_PER_ARC = 2
MAX_UNITS_PER_ARC = 8
#: 账本最少条数（按母题预算折算，避免短书要求过高）。
MIN_MATERIALS = 4
MIN_MOTIFS = 3


def _clip(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(
        value, ensure_ascii=False)
    return text[:limit]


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


def _chat_json(provider, system: str, user: str, usage: dict) -> dict:
    raw = provider.chat(system, user)
    last = getattr(provider, "last_usage", None)
    if isinstance(last, dict):
        usage["prompt_tokens"] += int(last.get("prompt_tokens") or 0)
        usage["completion_tokens"] += int(last.get("completion_tokens") or 0)
        usage["total_tokens"] += int(last.get("total_tokens") or 0)
    usage["calls"] += 1
    return _parse_json_object(str(raw or ""))


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _character_names(project) -> list[str]:
    bible = getattr(project, "plot_bible", None)
    bible = bible if isinstance(bible, dict) else {}
    agent = bible.get("outline_agent") if isinstance(
        bible.get("outline_agent"), dict) else {}
    raw = agent.get("characters") or bible.get("characters") or []
    names: list[str] = []
    for card in raw if isinstance(raw, list) else []:
        if isinstance(card, dict) and card.get("name"):
            names.append(str(card["name"]))
    return names[:14]


def suggested_arc_ranges(chapters: int, arcs: int) -> list[tuple[int, int]]:
    """给模型一份建议弧线边界，显著降低「章号接不上」的概率。"""
    arcs = max(1, int(arcs))
    chapters = max(arcs, int(chapters))
    base, extra = divmod(chapters, arcs)
    ranges: list[tuple[int, int]] = []
    cursor = 1
    for index in range(arcs):
        length = base + (1 if index < extra else 0)
        ranges.append((cursor, cursor + length - 1))
        cursor += length
    return ranges


def _arc_grid_lines(chapters: int, arcs: int) -> str:
    return "、".join(
        f"{start}–{end}" for start, end in suggested_arc_ranges(chapters, arcs)
    )


def _project_header(project, budget: dict) -> list[str]:
    return [
        f"书名：{getattr(project, 'title', '') or '未命名'}",
        f"题材：{getattr(project, 'genre', '') or '未指定'}",
        f"核心设定：{_clip(getattr(project, 'premise', '') or '未提供', 800)}",
        f"全书计划：{budget.get('target_chapters')} 章",
    ]


def build_skeleton_prompt(
    project,
    budget: dict,
    *,
    guidance: str | None = None,
    failure_reasons: list[str] | None = None,
) -> tuple[str, str]:
    """第一步：只出全书骨架（幕 / 弧线 / 账本），不写剧情单元。"""
    chapters = int(budget.get("target_chapters") or 1)
    arcs = int(budget.get("arcs") or 1)
    peaks_per_arc = max(
        2, round(int(budget.get("peaks") or 0) / max(1, arcs)))
    system = (
        "你是长篇网文的总编剧。先不写任何一章，只设计全书骨架。"
        "只输出 JSON，不要解释、不要 Markdown。"
    )
    parts = [
        "【第一步：全书骨架】",
        *_project_header(project, budget),
        "",
        render_budget_block(budget),
        "",
        "建议弧线边界（可以微调，但必须首尾相接、覆盖第 1 章到最后一章）：",
        _arc_grid_lines(chapters, arcs),
    ]
    names = _character_names(project)
    if names:
        parts += ["", f"已有人物（保持名字与立场，不要另起一套）：{'、'.join(names)}"]
    all_outline = [str(line) for line in (getattr(project, "outline", None) or [])]
    outline = all_outline[-30:]
    if outline:
        parts += [
            "",
            f"已写章纲：第 1–{len(all_outline)} 章（只需衔接，不要重写已发生的事）：",
        ]
        parts += [f"- {_clip(line, 100)}" for line in outline]
    if guidance:
        parts += ["", f"创作要求：{_clip(guidance, 1200)}"]
    parts += [
        "",
        "硬要求：",
        f"1. arcs 必须正好 {arcs} 条（允许 ±20%），按章号升序，"
        f"首条从第 1 章开始，末条到第 {chapters} 章结束，中间不得留空档或重叠。",
        f"2. 每条弧 {budget.get('chapters_per_arc')} 章左右，必须写清 "
        "goal（本弧要解决什么）、obstacle（谁/什么在阻挡）、"
        "turn（中途发生什么变化）、payoff（本弧结束时必须交付的结果）。",
        "3. 每条弧至少 {peaks} 个情绪峰章号（peaks），峰位必须落在本弧范围内；"
        "峰与峰间隔不超过 15 章。".format(peaks=peaks_per_arc),
        "4. 相邻弧必须解决不同的问题；禁止把同一个目标拆成多条弧反复拖延，"
        "也禁止用「继续追查/继续修炼/继续赶路」当收束。",
        "5. acts 3–5 幕，覆盖全书；每幕写清 goal 与 turn。",
        f"6. material_ledger 至少 {max(MIN_MATERIALS, round(budget.get('motifs', 0) * 0.5))} 条："
        "关键道具/证据/人情/秘密，写清埋设、升级、回收章号。",
        f"7. motif_ledger 至少 {max(MIN_MOTIFS, round(budget.get('motifs', 0) * 0.3))} 条："
        "跨章母题（意象/口头禅/地点），写清 setup 与 payoff 章号。",
        "",
        "输出 JSON：",
        "{",
        '  "logline": "一句话主线",',
        '  "acts": [{"name": "", "start": 1, "end": 100, "goal": "", "turn": ""}],',
        '  "arcs": [{"start": 1, "end": 52, "title": "", "goal": "", '
        '"obstacle": "", "turn": "", "payoff": "", "peaks": [10, 30]}],',
        '  "material_ledger": [{"name": "", "introduced": 3, "escalated": 40, '
        '"paid_off": 120, "note": ""}],',
        '  "motif_ledger": [{"term": "", "setup": [5, 60], "payoff": [120]}]',
        "}",
    ]
    if failure_reasons:
        parts += ["", "上一轮未通过的原因（必须逐条修掉）："]
        parts += [f"- {reason}" for reason in failure_reasons[:12]]
    return system, "\n".join(parts)


def _normalize_arcs(raw: Any, chapters: int) -> tuple[list[dict], list[str]]:
    """把模型给的弧线整理成首尾相接的连续区间。

    模型最常见的错误是「上一弧 52 结束、下一弧从 54 开始」。只要整体顺序
    与长度合理，这里直接补成 53 开始，而不是为 1 章的偏差整本重试。
    """
    arcs: list[dict] = []
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        start, end = _as_int(row.get("start")), _as_int(row.get("end"))
        if start is None or end is None or end < start:
            continue
        arcs.append({
            "start": max(1, start),
            "end": min(chapters, end),
            "title": _text(row.get("title")),
            "goal": _text(row.get("goal")),
            "obstacle": _text(row.get("obstacle")),
            "turn": _text(row.get("turn")),
            "payoff": _text(row.get("payoff")),
            "peaks": [
                value for value in (
                    _as_int(item) for item in (row.get("peaks") or [])
                )
                if value is not None
            ],
        })
    arcs.sort(key=lambda item: (item["start"], item["end"]))
    # 去掉完全重复的起点，保留较长的一条。
    deduped: list[dict] = []
    for arc in arcs:
        if deduped and arc["start"] <= deduped[-1]["start"]:
            if arc["end"] > deduped[-1]["end"]:
                deduped[-1] = arc
            continue
        deduped.append(arc)

    reasons: list[str] = []
    normalized: list[dict] = []
    cursor = 1
    for arc in deduped:
        if arc["end"] < cursor:
            continue
        arc["start"] = cursor
        arc["end"] = min(chapters, arc["end"])
        normalized.append(arc)
        cursor = arc["end"] + 1
    if normalized:
        normalized[-1]["end"] = chapters
    if not normalized:
        reasons.append("没有可用的 arcs（缺少 start/end 或区间无效）")
        return [], reasons

    missing_fields: list[str] = []
    for index, arc in enumerate(normalized, start=1):
        if not arc["title"]:
            missing_fields.append(f"第{index}弧缺少标题")
        # goal/payoff 是弧线能否执行的关键；obstacle/turn 缺失只影响丰富度，
        # 不阻断整本计划（否则一个字段就能让 1000 章大纲退回无计划状态）。
        for key in ("goal", "payoff"):
            if not arc[key]:
                missing_fields.append(f"第{index}弧缺少 {key}")
    if missing_fields:
        reasons.extend(missing_fields[:8])
    return normalized, reasons


def _fill_peaks(arc: dict) -> list[str]:
    """补齐缺失/越界的峰位；返回警告，不阻断骨架。"""
    warnings: list[str] = []
    length = max(1, arc["end"] - arc["start"] + 1)
    raw = sorted({value for value in arc["peaks"] if value is not None})
    if raw and max(raw) <= length and arc["start"] > 1:
        # 模型偶尔给「弧内相对章号」，统一换算成全书章号。
        raw = [arc["start"] + value - 1 for value in raw]
    peaks = [value for value in raw if arc["start"] <= value <= arc["end"]]
    if not peaks:
        warnings.append(f"第{arc['start']}–{arc['end']}弧没有情绪峰，已按 70% 位置补位")
        peaks = [arc["start"] + max(0, round(length * 0.7) - 1)]
    arc["peaks"] = peaks
    return warnings


def _normalize_acts(raw: Any, chapters: int, arcs: list[dict]) -> list[dict]:
    acts: list[dict] = []
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        start, end = _as_int(row.get("start")), _as_int(row.get("end"))
        name = _text(row.get("name"))
        if start is None or end is None or end < start or not name:
            continue
        acts.append({
            "name": name,
            "start": max(1, start),
            "end": min(chapters, end),
            "goal": _text(row.get("goal")),
            "turn": _text(row.get("turn")),
        })
    acts.sort(key=lambda item: item["start"])
    if len(acts) >= 2:
        return acts
    # 幕结构缺失时按弧线均分派生，保证渲染时永远有幕信息。
    derived: list[dict] = []
    total = len(arcs)
    for index, label in enumerate(("第一幕", "第二幕", "第三幕", "第四幕")):
        lo = round(total * index / 4)
        hi = round(total * (index + 1) / 4)
        if lo >= hi:
            continue
        derived.append({
            "name": label,
            "start": arcs[lo]["start"],
            "end": arcs[hi - 1]["end"],
            "goal": "",
            "turn": "",
        })
    return derived


def _normalize_materials(raw: Any, chapters: int) -> list[dict]:
    rows: list[dict] = []
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        name = _text(row.get("name"))
        if not name:
            continue
        introduced = _as_int(row.get("introduced"))
        escalated = _as_int(row.get("escalated"))
        paid_off = _as_int(row.get("paid_off"))
        if introduced is None:
            continue
        introduced = max(1, min(chapters, introduced))
        escalated = (
            max(introduced, min(chapters, escalated))
            if escalated is not None else None
        )
        paid_off = (
            max(introduced, min(chapters, paid_off))
            if paid_off is not None else None
        )
        rows.append({
            "name": name,
            "introduced": introduced,
            "escalated": escalated,
            "paid_off": paid_off,
            "note": _text(row.get("note")),
        })
    rows.sort(key=lambda item: item["introduced"])
    return rows


def _normalize_motifs(raw: Any, chapters: int) -> list[dict]:
    rows: list[dict] = []
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        term = _text(row.get("term"))
        if not term:
            continue
        setup = sorted({
            value for value in (_as_int(item) for item in (row.get("setup") or []))
            if value is not None and 1 <= value <= chapters
        })
        payoff = sorted({
            value for value in (_as_int(item) for item in (row.get("payoff") or []))
            if value is not None and 1 <= value <= chapters
        })
        if not setup:
            continue
        rows.append({"term": term, "setup": setup, "payoff": payoff})
    rows.sort(key=lambda item: item["setup"][0])
    return rows


def validate_skeleton(
    payload: dict,
    budget: dict,
    *,
    chapters: int,
) -> tuple[dict, list[str], list[str]]:
    """校验骨架，返回 (计划, 阻断原因, 警告)。

    阻断原因只保留「结构不可用」的问题；峰位、账本数量等降级为警告，
    避免一个字段把整本 1000 章的大纲卡死。
    """
    chapters = max(1, int(chapters))
    arcs, reasons = _normalize_arcs(payload.get("arcs"), chapters)
    warnings: list[str] = []
    if not arcs:
        return {}, reasons, warnings

    expected = max(1, int(budget.get("arcs") or 1))
    tolerance = max(2, round(expected * 0.2))
    if abs(len(arcs) - expected) > tolerance:
        reasons.append(
            f"弧线 {len(arcs)} 条，预算 {expected} 条（允许 ±{tolerance}）"
        )

    for arc in arcs:
        warnings.extend(_fill_peaks(arc))

    total_peaks = sum(len(arc["peaks"]) for arc in arcs)
    peak_budget = max(1, int(budget.get("peaks") or 1))
    if total_peaks < peak_budget * 0.6:
        warnings.append(
            f"情绪峰 {total_peaks} 个，低于预算 {peak_budget} 的 60%"
        )

    materials = _normalize_materials(payload.get("material_ledger"), chapters)
    motifs = _normalize_motifs(payload.get("motif_ledger"), chapters)
    material_target = max(
        MIN_MATERIALS, round(int(budget.get("motifs") or 0) * 0.5))
    motif_target = max(
        MIN_MOTIFS, round(int(budget.get("motifs") or 0) * 0.3))
    if len(materials) < material_target:
        warnings.append(f"素材账本 {len(materials)} 条，少于目标 {material_target}")
    if len(motifs) < motif_target:
        warnings.append(f"母题账本 {len(motifs)} 条，少于目标 {motif_target}")

    plan = {
        "logline": _text(payload.get("logline")),
        "acts": _normalize_acts(payload.get("acts"), chapters, arcs),
        "arcs": arcs,
        "material_ledger": materials,
        "motif_ledger": motifs,
        "target_chapters": chapters,
        "warnings": warnings,
    }
    if not plan["logline"]:
        warnings.append("缺少 logline，已留空")
    return plan, reasons, warnings


def build_units_prompt(
    project,
    arcs: list[dict],
    budget: dict,
    *,
    guidance: str | None = None,
    failure_reasons: list[str] | None = None,
) -> tuple[str, str]:
    """第二步：为一批弧设计剧情单元（每单元约 10 章）。"""
    system = (
        "你是长篇网文的总编剧。只设计给定弧线内部的剧情单元，不写章节摘要。"
        "只输出 JSON，不要解释、不要 Markdown。"
    )
    parts = [
        "【第二步：剧情单元】",
        *_project_header(project, budget),
        "",
        f"每条弧拆成 3–{MAX_UNITS_PER_ARC} 个剧情单元（每单元约 "
        f"{budget.get('chapters_per_unit')} 章），单元必须首尾相接覆盖整条弧。",
        "",
        "要拆解的弧线：",
        json.dumps(arcs, ensure_ascii=False, indent=1),
        "",
        "硬要求：",
        "1. 每个单元必须有一个独立问题：goal（要达成什么）、"
        "conflict（谁/什么阻挡）、turn（中途变化）、"
        "result（单元末必须交付的结果）。",
        "2. result 必须是可验证的状态变化：谁知道了什么 / 谁和谁关系变了 / "
        "谁失去了什么 / 谁得到了什么。不能写「继续调查」「暂时脱身」。",
        "3. 相邻单元不得重复同一个目标；同一问题最多占一个单元。",
        "4. 单元区间必须连续覆盖弧的 start–end，不得留空档或重叠。",
        "5. 单元数量 3–8；弧较短时可以 2 个。",
        "",
        "输出 JSON：",
        '{"units":[{"arc_start":1,"items":[{"start":1,"end":10,'
        '"goal":"","conflict":"","turn":"","result":""}]}]}',
    ]
    if guidance:
        parts += ["", f"创作要求：{_clip(guidance, 1000)}"]
    if failure_reasons:
        parts += ["", "上一轮未通过的原因（必须逐条修掉）："]
        parts += [f"- {reason}" for reason in failure_reasons[:12]]
    return system, "\n".join(parts)


def _normalize_units(
    raw: Any,
    arc: dict,
    *,
    chapters_per_unit: int,
) -> tuple[list[dict], list[str]]:
    items: list[dict] = []
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        start, end = _as_int(row.get("start")), _as_int(row.get("end"))
        if start is None or end is None or end < start:
            continue
        items.append({
            "start": max(arc["start"], start),
            "end": min(arc["end"], end),
            "goal": _text(row.get("goal")),
            "conflict": _text(row.get("conflict")),
            "turn": _text(row.get("turn")),
            "result": _text(row.get("result")),
        })
    items.sort(key=lambda item: (item["start"], item["end"]))

    reasons: list[str] = []
    normalized: list[dict] = []
    cursor = arc["start"]
    for item in items:
        if item["end"] < cursor:
            continue
        item["start"] = cursor
        item["end"] = max(cursor, item["end"])
        normalized.append(item)
        cursor = item["end"] + 1
        if cursor > arc["end"]:
            break
    if not normalized:
        return [], [f"第{arc['start']}–{arc['end']}弧没有可用单元"]
    if normalized[-1]["end"] < arc["end"]:
        # 模型少写了一段：把最后一个单元延到弧尾，而不是整批重试。
        normalized[-1]["end"] = arc["end"]

    if len(normalized) < MIN_UNITS_PER_ARC:
        reasons.append(
            f"第{arc['start']}–{arc['end']}弧只有 {len(normalized)} 个单元"
        )
    if len(normalized) > MAX_UNITS_PER_ARC:
        reasons.append(
            f"第{arc['start']}–{arc['end']}弧有 {len(normalized)} 个单元，超过 "
            f"{MAX_UNITS_PER_ARC}"
        )
    missing: list[str] = []
    for index, unit in enumerate(normalized, start=1):
        # goal/result 决定这一单元是否真的推进；conflict/turn 只影响写法。
        for key in ("goal", "result"):
            if not unit[key]:
                missing.append(
                    f"第{arc['start']}–{arc['end']}弧第{index}单元缺少 {key}")
    if missing:
        reasons.extend(missing[:6])
    # 单元长度偏离过大只提示，不阻断（弧尾单元通常略短）。
    long_units = [
        unit for unit in normalized
        if unit["end"] - unit["start"] + 1 > max(14, chapters_per_unit * 2)
    ]
    if long_units:
        reasons.append(
            f"第{long_units[0]['start']}–{long_units[0]['end']}单元过长，"
            f"应拆成约 {chapters_per_unit} 章的小单元"
        )
    return normalized, reasons


def _apply_units(
    payload: dict,
    arcs: list[dict],
    *,
    chapters_per_unit: int,
) -> tuple[dict[int, list[dict]], list[str]]:
    rows = payload.get("units")
    by_arc: dict[int, list[dict]] = {}
    reasons: list[str] = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            arc_start = _as_int(row.get("arc_start"))
            if arc_start is None:
                continue
            arc = next(
                (item for item in arcs if item["start"] == arc_start), None)
            if arc is None:
                continue
            units, unit_reasons = _normalize_units(
                row.get("items"), arc, chapters_per_unit=chapters_per_unit)
            reasons.extend(unit_reasons)
            if units:
                by_arc[arc["start"]] = units
    missing = [arc for arc in arcs if arc["start"] not in by_arc]
    if missing:
        reasons.append(
            "缺少弧线单元：" + "、".join(
                f"{arc['start']}–{arc['end']}" for arc in missing[:6])
        )
    return by_arc, reasons


def generate_story_plan(
    project,
    provider,
    budget: dict,
    *,
    guidance: str | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> dict:
    """生成全书剧情计划；失败返回 failed，由调用方降级为「只有预算」。"""
    chapters = int(budget.get("target_chapters") or 0)
    if chapters < MIN_PLAN_CHAPTERS:
        return {
            "status": "skipped",
            "reason": f"少于 {MIN_PLAN_CHAPTERS} 章，不需要弧线计划",
            "plan": None,
        }
    usage = {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }
    reasons: list[str] = []
    plan: dict = {}
    for attempt in range(max(0, int(max_retries)) + 1):
        system, user = build_skeleton_prompt(
            project, budget, guidance=guidance, failure_reasons=reasons)
        try:
            payload = _chat_json(provider, system, user, usage)
        except Exception as exc:  # noqa: BLE001 - 单次失败可重试
            reasons = [f"模型调用/解析失败：{type(exc).__name__}: {exc}"]
            continue
        plan, reasons, _warnings = validate_skeleton(
            payload, budget, chapters=chapters)
        if not reasons:
            break
        if attempt >= max_retries:
            return {
                "status": "failed",
                "reason": "全书骨架未通过：" + "；".join(reasons[:5]),
                "reasons": reasons,
                "budget": budget,
                "plan": None,
                "calls": usage["calls"],
                "prompt_tokens": usage["prompt_tokens"],
                "completion_tokens": usage["completion_tokens"],
                "total_tokens": usage["total_tokens"],
            }
    if not plan:
        return {
            "status": "failed",
            "reason": "全书骨架为空",
            "budget": budget,
            "plan": None,
            "calls": usage["calls"],
        }

    arcs = plan["arcs"]
    chapters_per_unit = int(budget.get("chapters_per_unit") or 10)
    units_complete = True
    for offset in range(0, len(arcs), UNIT_BATCH_ARCS):
        batch = arcs[offset:offset + UNIT_BATCH_ARCS]
        unit_reasons: list[str] = []
        by_arc: dict[int, list[dict]] = {}
        for attempt in range(max(0, int(max_retries)) + 1):
            system, user = build_units_prompt(
                project, batch, budget,
                guidance=guidance, failure_reasons=unit_reasons)
            try:
                payload = _chat_json(provider, system, user, usage)
            except Exception as exc:  # noqa: BLE001
                unit_reasons = [
                    f"模型调用/解析失败：{type(exc).__name__}: {exc}"]
                continue
            by_arc, unit_reasons = _apply_units(
                payload, batch, chapters_per_unit=chapters_per_unit)
            if not unit_reasons:
                break
        for arc in batch:
            units = by_arc.get(arc["start"])
            if units:
                arc["units"] = units
            else:
                units_complete = False
                plan.setdefault("warnings", []).append(
                    f"第{arc['start']}–{arc['end']}弧缺少可用剧情单元")

    plan.update({
        "units_complete": units_complete,
        "budget_arcs": int(budget.get("arcs") or len(arcs)),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    })
    capacity = audit_story_capacity(plan, chapters)
    plan["capacity"] = capacity
    if capacity.get("level") != "ok":
        plan.setdefault("warnings", []).extend(capacity.get("risks") or [])
    if should_block_capacity(capacity, chapters):
        return {
            "status": "capacity_blocked",
            "reason": "故事容量不足：" + "；".join(
                (capacity.get("risks") or [])[:3]
            ) + "。" + "；".join((capacity.get("suggestions") or [])[:2]),
            "capacity": capacity,
            "budget": budget,
            "plan": plan,
            "calls": usage["calls"],
            "prompt_tokens": usage["prompt_tokens"],
            "completion_tokens": usage["completion_tokens"],
            "total_tokens": usage["total_tokens"],
        }
    return {
        "status": "generated",
        "plan": plan,
        "budget": budget,
        "capacity": capacity,
        "calls": usage["calls"],
        "prompt_tokens": usage["prompt_tokens"],
        "completion_tokens": usage["completion_tokens"],
        "total_tokens": usage["total_tokens"],
    }


def existing_story_plan(project) -> dict | None:
    bible = getattr(project, "plot_bible", None)
    if not isinstance(bible, dict):
        return None
    plan = bible.get("story_plan")
    return plan if isinstance(plan, dict) and plan.get("arcs") else None


def ensure_story_plan(
    db,
    project,
    provider,
    chapters: int,
    *,
    guidance: str | None = None,
    force: bool = False,
) -> dict:
    """复用或生成剧情计划；任何失败都返回 plan=None，不阻断大纲。"""
    budget = build_story_budget(db, project, chapters)
    existing = existing_story_plan(project)
    if (
        not force
        and existing
        and int(existing.get("target_chapters") or 0) == int(chapters)
    ):
        capacity = audit_story_capacity(existing, chapters)
        if should_block_capacity(capacity, chapters):
            return {
                "status": "capacity_blocked",
                "reason": "故事容量不足：" + "；".join(
                    (capacity.get("risks") or [])[:3]
                ) + "。" + "；".join((capacity.get("suggestions") or [])[:2]),
                "capacity": capacity,
                "plan": existing,
                "budget": budget,
                "calls": 0,
            }
        plan = dict(existing)
        plan["capacity"] = capacity
        return {
            "status": "reused",
            "plan": plan,
            "budget": budget,
            "capacity": capacity,
            "calls": 0,
        }
    result = generate_story_plan(
        project, provider, budget, guidance=guidance)
    if result.get("status") == "capacity_blocked":
        return {
            "status": "capacity_blocked",
            "reason": result.get("reason") or "故事容量不足",
            "capacity": result.get("capacity"),
            "plan": result.get("plan"),
            "budget": budget,
            "calls": result.get("calls", 0),
            "tokens": {
                "prompt": result.get("prompt_tokens", 0),
                "completion": result.get("completion_tokens", 0),
                "total": result.get("total_tokens", 0),
            },
        }
    if result.get("status") != "generated":
        logger.warning(
            "全书剧情计划生成失败：%s", result.get("reason") or "未知原因")
        return {
            "status": "failed",
            "reason": result.get("reason") or "全书剧情计划生成失败",
            "plan": None,
            "budget": budget,
            "calls": result.get("calls", 0),
            "tokens": {
                "prompt": result.get("prompt_tokens", 0),
                "completion": result.get("completion_tokens", 0),
                "total": result.get("total_tokens", 0),
            },
        }
    plan = result["plan"]
    plan["budget"] = budget
    return {
        "status": "generated",
        "plan": plan,
        "budget": budget,
        "capacity": result.get("capacity"),
        "calls": result.get("calls", 0),
        "tokens": {
            "prompt": result.get("prompt_tokens", 0),
            "completion": result.get("completion_tokens", 0),
            "total": result.get("total_tokens", 0),
        },
    }


def _arc_at(plan: dict, chapter_no: int) -> tuple[int, dict] | tuple[None, None]:
    for index, arc in enumerate(plan.get("arcs") or [], start=1):
        if arc["start"] <= chapter_no <= arc["end"]:
            return index, arc
    return None, None


def _unit_at(arc: dict, chapter_no: int) -> tuple[int, dict] | tuple[None, None]:
    for index, unit in enumerate(arc.get("units") or [], start=1):
        if unit["start"] <= chapter_no <= unit["end"]:
            return index, unit
    return None, None


def render_story_plan_block(
    plan: dict | None,
    chapter_no: int,
    *,
    budget: dict | None = None,
    max_chars: int = 1500,
) -> str:
    """渲染当前章节所在的弧/单元，作为块内提示。

    只给「本块必须推进到哪里」，不写正文；没有计划时退回预算块。
    """
    if not isinstance(plan, dict) or not plan.get("arcs"):
        return render_budget_block(budget)
    total_arcs = len(plan["arcs"])
    index, arc = _arc_at(plan, int(chapter_no))
    if arc is None:
        return render_budget_block(budget or plan.get("budget"))
    act = next(
        (
            item for item in plan.get("acts") or []
            if item["start"] <= chapter_no <= item["end"]
        ),
        None,
    )
    unit_index, unit = _unit_at(arc, int(chapter_no))
    lines = [
        f"【全书剧情计划｜第 {index}/{total_arcs} 弧】",
        f"主线：{_clip(plan.get('logline') or '', 120)}",
    ]
    if act:
        lines.append(
            f"所在幕：{act.get('name')}（{act['start']}–{act['end']} 章）"
            + (f"｜幕目标：{_clip(act.get('goal'), 80)}" if act.get("goal") else "")
        )
    lines += [
        f"当前弧（第 {arc['start']}–{arc['end']} 章，还剩 "
        f"{arc['end'] - chapter_no + 1} 章）：《{arc.get('title') or '未命名'}》",
    ]
    if arc.get("engine"):
        lines.append(
            f"  主引擎：{ENGINE_LABELS.get(arc['engine'], arc['engine'])}"
            "（本块 10 章至少 5 章要围绕这个引擎的具体冲突展开，"
            "不能只写人物对话或查账）"
        )
    lines += [
        f"  弧目标：{_clip(arc.get('goal'), 100)}",
        f"  阻碍：{_clip(arc.get('obstacle'), 100)}",
        f"  转折：{_clip(arc.get('turn'), 100)}",
        f"  本弧收束（第 {arc['end']} 章前必须交付）：{_clip(arc.get('payoff'), 120)}",
    ]
    units = arc.get("units") or []
    if unit:
        lines += [
            f"当前单元（第 {unit_index}/{len(units)} 个，第 {unit['start']}–"
            f"{unit['end']} 章）：目标：{_clip(unit.get('goal'), 80)}；"
            f"冲突：{_clip(unit.get('conflict'), 80)}",
            f"  单元转折：{_clip(unit.get('turn'), 80)}",
            f"  单元结果（第 {unit['end']} 章前必须完成）："
            f"{_clip(unit.get('result'), 120)}",
        ]
        if unit_index and unit_index < len(units):
            following = units[unit_index]
            lines.append(
                f"下一单元（第 {following['start']} 章起）："
                f"{_clip(following.get('goal'), 80)}"
            )
        completed = units[:unit_index - 1] if unit_index else []
        if completed:
            lines.append(
                "本弧已完成单元（不得重复其结果/问题）：" + "；".join(
                    f"第{item['start']}–{item['end']}章："
                    f"{_clip(item.get('result'), 80)}"
                    for item in completed[-2:]
                )
            )
    elif units:
        lines.append("本块落在单元边界，按当前弧目标推进到下一单元。")
    lines.append(
        "进度纪律：本块必须推进到当前单元的结果；不得重复上一单元已解决的问题；"
        "不得把本单元目标拖到下一单元；每章至少改变 2 类核心状态。"
    )
    peaks = [str(value) for value in arc.get("peaks") or []]
    if peaks:
        lines.append(f"本弧情绪峰：第 {'、'.join(peaks[:8])} 章（峰位必须有事件，不能只是对话）")

    active_materials = [
        item for item in plan.get("material_ledger") or []
        if item.get("introduced", 1) <= chapter_no
        and (item.get("paid_off") or 10**9) >= chapter_no
    ]
    if active_materials:
        lines.append(
            "在账素材（本弧内要推进或回收）："
            + "；".join(
                f"{item['name']}（第{item['introduced']}章埋"
                + (f"，第{item['paid_off']}章回收" if item.get("paid_off") else "")
                + "）"
                for item in active_materials[:5]
            )
        )
    motifs = [
        item for item in plan.get("motif_ledger") or []
        if item.get("setup") and min(item["setup"]) <= chapter_no
        and (not item.get("payoff") or max(item["payoff"]) >= chapter_no)
    ]
    if motifs:
        lines.append(
            "在账母题：" + "、".join(
                f"{item['term']}（第{'、'.join(str(v) for v in item['setup'][:3])}章埋）"
                for item in motifs[:4]
            )
        )
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[:max_chars].rstrip() + "…"
