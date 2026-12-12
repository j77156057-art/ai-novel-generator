# -*- coding: utf-8 -*-
"""引擎单元重写：块级主引擎覆盖不足时，只改单元，不改章纲。

背景：计划层给每条弧声明了 ``engine``，块级门禁要求至少 40% 章节围绕
该引擎展开。如果单元目标本身只有“查账/救人”，模型写不出引擎交付点，
块会被反复打回。本模块做两件事：

1. 生成前预检：把引擎关键词少于 2 个的单元重写成带交付点的单元；
2. 块失败兜底：块因主引擎覆盖不足被打回时，只重写当前单元再重试。

边界：只改 ``goal/conflict/turn/result``，不改章号、不改弧、不新增重要
人物，也不直接写 chapter summary。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm.attributes import flag_modified

from app.agents.story_capacity import (
    ENGINE_COVERAGE_KEYWORDS,
    ENGINE_LABELS,
)
from app.plot_state.novelty import char_bigrams, jaccard

#: 预检时单元至少要有几个引擎关键词；低于这个值就重写。
ENGINE_UNIT_MIN_HITS = 2
#: 重写后的单元至少要有几个引擎关键词。
ENGINE_UNIT_REWRITE_HITS = 3
#: 每次生成前最多重写几个单元。
MAX_PREFLIGHT_REWRITES = 3
#: 每个块失败后最多兜底重写一次。
MAX_FAILURE_REWRITES = 1
#: 单元单个字段的最大长度（提示词要短）。
MAX_FIELD_CHARS = 160
#: 章纲里不允许出现的标签。
FORMULA_TAGS = ("转折：", "代价：", "选择：", "目标：")


def unit_text(unit: dict) -> str:
    """把单元的四个字段拼成一段，供关键词统计。"""
    return " ".join(
        str(unit.get(key) or "")
        for key in ("goal", "conflict", "turn", "result")
    )


def unit_engine_hits(unit: dict, engine: str) -> list[str]:
    """返回单元命中的引擎关键词（去重、保持顺序）。"""
    keywords = ENGINE_COVERAGE_KEYWORDS.get(engine) or ()
    text = unit_text(unit)
    return [keyword for keyword in keywords if keyword in text]


def _required_hits(engine: str, target: int) -> int:
    """引擎只有 1-2 个关键词时，不能要求 3 个不同关键词。"""
    keywords = ENGINE_COVERAGE_KEYWORDS.get(engine) or ()
    return max(1, min(int(target), len(keywords)))


def units_in_range(
    plan: dict,
    start: int,
    end: int,
) -> list[tuple[dict, dict, int]]:
    """返回覆盖 ``[start, end]`` 的 ``(arc, unit, index)``，按章号排序。"""
    rows: list[tuple[dict, dict, int]] = []
    for arc in plan.get("arcs") or []:
        if not isinstance(arc, dict):
            continue
        for index, unit in enumerate(arc.get("units") or []):
            if not isinstance(unit, dict):
                continue
            try:
                unit_start = int(unit.get("start"))
                unit_end = int(unit.get("end"))
            except (TypeError, ValueError):
                continue
            if unit_end < start or unit_start > end:
                continue
            rows.append((arc, unit, index))
    rows.sort(key=lambda row: int(row[1].get("start") or 0))
    return rows


def _characters(project) -> list[dict]:
    bible = getattr(project, "plot_bible", None)
    bible = bible if isinstance(bible, dict) else {}
    agent = (
        bible.get("outline_agent")
        if isinstance(bible.get("outline_agent"), dict) else {}
    )
    raw = agent.get("characters") or bible.get("characters") or []
    return [
        card for card in raw
        if isinstance(card, dict) and card.get("name")
    ]


def _character_names(characters: list[dict] | None) -> list[str]:
    return [
        str(card.get("name"))
        for card in characters or []
        if isinstance(card, dict) and card.get("name")
    ]


def _parse_json_object(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON 对象")
    return json.loads(text[start:end + 1])


def _add_usage(provider, usage: dict) -> None:
    last = getattr(provider, "last_usage", None)
    if not isinstance(last, dict):
        return
    usage["prompt_tokens"] += int(last.get("prompt_tokens") or 0)
    usage["completion_tokens"] += int(last.get("completion_tokens") or 0)
    usage["total_tokens"] += int(last.get("total_tokens") or 0)


def _prompt(
    title: str,
    arc: dict,
    unit: dict,
    engine: str,
    reasons: list[str],
    characters: list[dict] | None,
    forbidden_terms: list[str] | None,
) -> str:
    keywords = list(ENGINE_COVERAGE_KEYWORDS.get(engine) or ())[:14]
    required = _required_hits(engine, ENGINE_UNIT_REWRITE_HITS)
    names = "、".join(_character_names(characters)[:14]) or "未提供"
    lines = [
        f"《{title}》第{unit.get('start')}-{unit.get('end')}章单元重写。"
        "只改这一个单元，不改弧、不改章号。",
        "",
        f"当前弧：第{arc.get('start')}-{arc.get('end')}章"
        f"《{arc.get('title') or '未命名'}》",
        f"主引擎：{ENGINE_LABELS.get(engine, engine)}",
        f"弧目标：{arc.get('goal') or ''}",
        f"弧转折：{arc.get('turn') or ''}",
        f"弧回报：{arc.get('payoff') or ''}",
        "",
        "当前单元：",
        f"  目标：{unit.get('goal') or ''}",
        f"  冲突：{unit.get('conflict') or ''}",
        f"  转折：{unit.get('turn') or ''}",
        f"  结果：{unit.get('result') or ''}",
        "",
        "上次失败原因：",
        *[f"- {reason}" for reason in (reasons or ["主引擎覆盖不足"])[:6]],
        "",
        "要求：",
        "1. 章号范围不变，不改变弧的走向，不新增重要人物。",
        "2. goal/conflict/turn/result 每个字段 1-2 句，必须落到具体的人/事。",
        f"3. 至少出现 {required} 个引擎关键词：{'、'.join(keywords)}",
        "4. 结果字段必须写清一个不可逆的状态变化（决定/发现/答应/背叛/"
        "得到/失去）。",
        "5. 不要写「继续调查/完成指标/推进剧情」这类空话。",
        f"可用人物：{names}",
    ]
    if forbidden_terms:
        lines.append("禁写词：" + "、".join(forbidden_terms[:8]))
    lines.extend([
        "",
        '输出 JSON：{"unit":{"start":%d,"end":%d,'
        '"goal":"","conflict":"","turn":"","result":""}}'
        % (int(unit.get("start") or 0), int(unit.get("end") or 0)),
    ])
    return "\n".join(lines)


def _validate_rewritten_unit(
    old: dict,
    new: dict,
    engine: str,
    characters: list[dict] | None,
    forbidden_terms: list[str] | None,
    neighbors: list[dict] | None,
) -> list[str]:
    reasons: list[str] = []
    if new.get("start") != old.get("start") or new.get("end") != old.get("end"):
        reasons.append("章号范围被改动")
    for key in ("goal", "conflict", "turn", "result"):
        value = str(new.get(key) or "").strip()
        if not value:
            reasons.append(f"{key} 为空")
            continue
        if len(value) > MAX_FIELD_CHARS:
            reasons.append(f"{key} 超过 {MAX_FIELD_CHARS} 字")
        for tag in FORMULA_TAGS:
            if tag in value:
                reasons.append(f"{key} 出现标签「{tag}」")
                break
        for term in forbidden_terms or []:
            if term and term in value:
                reasons.append(f"{key} 出现禁写词「{term}」")
                break
    hits = unit_engine_hits(new, engine)
    required = _required_hits(engine, ENGINE_UNIT_REWRITE_HITS)
    if len(hits) < required:
        reasons.append(f"引擎关键词 {len(hits)} 个，至少 {required} 个")
    names = _character_names(characters)
    if names and not any(name in unit_text(new) for name in names):
        reasons.append("没有出现任何已有角色名")
    if neighbors:
        result_text = str(new.get("result") or "")
        for neighbor in neighbors:
            other = str(neighbor.get("result") or "")
            if jaccard(char_bigrams(result_text), char_bigrams(other)) >= 0.6:
                reasons.append("与相邻单元结果重复")
                break
    return reasons


def rewrite_unit_for_engine(
    provider,
    project,
    arc: dict,
    unit: dict,
    engine: str,
    reasons: list[str],
    *,
    characters: list[dict] | None = None,
    forbidden_terms: list[str] | None = None,
    neighbors: list[dict] | None = None,
    attempts: int = 2,
) -> dict:
    """调模型重写一个单元；返回报告，不原地修改 ``unit``。"""
    usage = {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }
    last_reasons: list[str] = []
    chars = characters if characters is not None else _characters(project)
    for _ in range(max(1, int(attempts))):
        try:
            raw = provider.chat(
                "你是网文大纲主编。只输出 JSON。",
                _prompt(
                    str(getattr(project, "title", "") or ""),
                    arc, unit, engine, reasons, chars, forbidden_terms,
                ),
            )
            usage["calls"] += 1
            _add_usage(provider, usage)
            payload = _parse_json_object(str(raw or ""))
        except Exception as exc:  # noqa: BLE001 - 单次失败可重试
            last_reasons = [f"模型调用/解析失败：{type(exc).__name__}: {exc}"]
            continue
        data = payload.get("unit") if isinstance(payload.get("unit"), dict) else payload
        if not isinstance(data, dict):
            last_reasons = ["模型没有返回 unit 对象"]
            continue
        new_unit = {
            "start": data.get("start", unit.get("start")),
            "end": data.get("end", unit.get("end")),
            "goal": str(data.get("goal") or "").strip(),
            "conflict": str(data.get("conflict") or "").strip(),
            "turn": str(data.get("turn") or "").strip(),
            "result": str(data.get("result") or "").strip(),
        }
        problems = _validate_rewritten_unit(
            unit, new_unit, engine, chars, forbidden_terms, neighbors)
        if not problems:
            return {
                "status": "rewritten",
                "unit": new_unit,
                "hits": unit_engine_hits(new_unit, engine),
                "reasons": [],
                **usage,
            }
        last_reasons = problems
    return {
        "status": "rejected",
        "unit": None,
        "hits": [],
        "reasons": last_reasons,
        **usage,
    }


def _write_backup(project, backup_dir) -> str | None:
    if backup_dir is None:
        return None
    path = Path(backup_dir)
    path.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    file = path / f"engine_units_{getattr(project, 'id', 'x')}_{stamp}.json"
    file.write_text(
        json.dumps(
            {
                "project_id": getattr(project, "id", None),
                "outline": getattr(project, "outline", []),
                "plot_bible": getattr(project, "plot_bible", {}),
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return str(file)


def ensure_engine_units(
    db,
    project,
    plan: dict,
    start: int,
    end: int,
    provider,
    *,
    max_units: int = MAX_PREFLIGHT_REWRITES,
    backup_dir=None,
    characters: list[dict] | None = None,
    forbidden_terms: list[str] | None = None,
) -> dict:
    """生成前预检：重写引擎关键词不足的单元，并落库。"""
    empty = {
        "status": "skipped",
        "rewrites": [],
        "rejected": {},
        "calls": 0,
        "tokens": {"prompt": 0, "completion": 0, "total": 0},
        "backup": None,
    }
    if not isinstance(plan, dict) or not plan.get("arcs"):
        return {**empty, "reason": "没有剧情计划"}
    targets = []
    for arc, unit, index in units_in_range(plan, start, end):
        engine = str(arc.get("engine") or "")
        if not engine or engine not in ENGINE_COVERAGE_KEYWORDS:
            continue
        required = _required_hits(engine, ENGINE_UNIT_MIN_HITS)
        if len(unit_engine_hits(unit, engine)) < required:
            targets.append((arc, unit, index))
    if not targets:
        return {**empty, "status": "clean"}

    backup = _write_backup(project, backup_dir)
    chars = characters if characters is not None else _characters(project)
    rewrites: list[int] = []
    rejected: dict[int, list[str]] = {}
    calls = 0
    tokens = {"prompt": 0, "completion": 0, "total": 0}
    for arc, unit, index in targets[:max(1, int(max_units))]:
        units = arc.get("units") or []
        neighbors = [
            item for offset, item in enumerate(units)
            if offset != index and abs(offset - index) <= 1
        ]
        result = rewrite_unit_for_engine(
            provider, project, arc, unit, str(arc["engine"]),
            ["单元引擎关键词不足"],
            characters=chars,
            forbidden_terms=forbidden_terms,
            neighbors=neighbors,
        )
        calls += int(result.get("calls") or 0)
        tokens["prompt"] += int(result.get("prompt_tokens") or 0)
        tokens["completion"] += int(result.get("completion_tokens") or 0)
        tokens["total"] += int(result.get("total_tokens") or 0)
        if result.get("status") == "rewritten":
            unit.update(result["unit"])
            rewrites.append(int(unit.get("start") or 0))
        else:
            rejected[int(unit.get("start") or 0)] = result.get("reasons") or []

    if rewrites:
        plan.setdefault("engine_unit_log", []).append({
            "at": datetime.now(timezone.utc).isoformat(),
            "range": [start, end],
            "rewrites": rewrites,
        })
        bible = dict(getattr(project, "plot_bible", None) or {})
        bible["story_plan"] = plan
        project.plot_bible = bible
        flag_modified(project, "plot_bible")
        db.commit()
    return {
        "status": "rewritten" if rewrites else "no_change",
        "rewrites": rewrites,
        "rejected": rejected,
        "calls": calls,
        "tokens": tokens,
        "backup": backup,
    }


def rewrite_current_unit_on_failure(
    provider,
    project,
    plan: dict,
    start: int,
    end: int,
    engine: str,
    reasons: list[str],
    *,
    characters: list[dict] | None = None,
    forbidden_terms: list[str] | None = None,
) -> dict:
    """块失败兜底：只重写覆盖 ``start`` 的单元，返回报告。"""
    if not isinstance(plan, dict) or not engine:
        return {"status": "skipped", "reason": "没有剧情计划或主引擎"}
    for arc in plan.get("arcs") or []:
        units = arc.get("units") or []
        for index, unit in enumerate(units):
            if not isinstance(unit, dict):
                continue
            try:
                unit_start = int(unit.get("start"))
                unit_end = int(unit.get("end"))
            except (TypeError, ValueError):
                continue
            if not (unit_start <= start <= unit_end):
                continue
            neighbors = [
                item for offset, item in enumerate(units)
                if offset != index and abs(offset - index) <= 1
            ]
            result = rewrite_unit_for_engine(
                provider, project, arc, unit, engine, reasons,
                characters=characters,
                forbidden_terms=forbidden_terms,
                neighbors=neighbors,
                attempts=1,
            )
            if result.get("status") == "rewritten":
                unit.update(result["unit"])
            return result
    return {"status": "skipped", "reason": "没有找到覆盖该块的单元"}
