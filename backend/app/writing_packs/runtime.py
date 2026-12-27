# -*- coding: utf-8 -*-
"""WritingPack 只读运行时：把声明式写作包渲染成工作流清单 / 章节视图 / 设定面板。

- 数据只读：仅读取项目 row、StoryCard、ChapterDraft、Generation；不写库、不改正文/章纲/设定。
- 渲染只认协议白名单数据源；所有值都转成纯文本，前端用 Vue 插值转义，不用 v-html。
- `sample_context()` 是不依赖数据库的中性样例，用于生成/校验/启用前的自动预览自检；
  `build_project_context(db, project)` 读取真实项目数据供运行视图使用。
"""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from app.writing_packs.schema import (
    CHAPTER_SOURCES, SETTING_FIELD_LABELS, SETTING_FIELD_ORDER,
    SETTING_SOURCE_FIELDS, SETTING_SOURCES,
)

_SAMPLE: dict[str, Any] = {
    "project": {
        "id": 0, "title": "示例作品", "genre": "悬疑", "work_type": "serial",
        "premise": "一封迟到的信把两位旧友重新拉回同一桩旧案。", "target_length": 80000,
        "generation_length": 2000,
    },
    "plot_bible": {
        "synopsis": "两位旧友沿着旧车票上的线索追查十年前的失踪案。",
        "characters": [
            {"name": "沈砚", "role": "调查记者", "motivation": "找到失踪的妹妹"},
            {"name": "顾临", "role": "旧书店店主", "motivation": "守住一条旧线索"},
        ],
        "relationships": [{"a": "沈砚", "b": "顾临", "relation": "互相试探的旧友"}],
        "foreshadowing": ["第一章出现的旧车票", "每夜十点的钟声"],
    },
    "story_cards": [
        {"kind": "item", "title": "旧车票", "fields": {"summary": "缺角的末班车票", "unit": "张"}},
        {"kind": "rule", "title": "旧书店规矩", "fields": {"summary": "天黑后不接待生客"}},
    ],
    "outline": [
        "第1章《末班车票》：沈砚在旧书里翻出一张缺角的车票。",
        "第2章《十点的钟声》：钟声响起时，顾临说十年前也有人问过同样的问题。",
        "第3章《迟到的人》：第三位知情者出现在雨夜。",
    ],
    "chapter_drafts": [{"chapter_no": 1, "word_count": 1600, "text": ""}],
    "generations": [{"segment_no": 1, "chapter_range": "1", "text": "一" * 2100}],
}

_CHAPTER_RE = re.compile(r"^第\s*(\d+)\s*章\s*[《<]?(.*?)[》>]?\s*[：:]\s*(.*)$")
_WORK_TYPE_LABELS = {"serial": "连载", "short": "短篇"}


def sample_context() -> dict[str, Any]:
    return copy.deepcopy(_SAMPLE)


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _text(value: Any, limit: int = 600) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        parts = [_text(v, limit) for v in value]
        return " / ".join(p for p in parts if p)[:limit]
    if isinstance(value, dict):
        return "；".join(f"{k}：{_text(v, 200)}" for k, v in value.items() if _text(v, 200))[:limit]
    return str(value).strip()[:limit]


def _norm_outline(outline: Any) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for idx, raw in enumerate(_as_list(outline), start=1):
        title, summary = "", ""
        if isinstance(raw, str):
            text = raw.strip()
            match = _CHAPTER_RE.match(text)
            if match:
                title = match.group(2).strip()
                summary = match.group(3).strip()
            else:
                summary = text
        elif isinstance(raw, dict):
            title = _text(raw.get("title") or raw.get("chapter_title") or raw.get("name"), 80)
            summary = _text(
                raw.get("summary") or raw.get("outline") or raw.get("description")
                or raw.get("synopsis") or raw.get("beats"), 600,
            )
        if not title:
            title = f"第{idx}章"
        entries.append({"title": title, "summary": summary})
    return entries


def _paragraphs(text: Any) -> list[str]:
    return [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]


def _word_count(text: Any) -> int:
    return len(re.sub(r"\s+", "", str(text or "")))


def _generation_chapters(range_text: Any) -> list[int]:
    raw = str(range_text or "").strip()
    if not raw:
        return []
    nums = [int(n) for n in re.findall(r"\d+", raw)]
    if not nums:
        return []
    if len(nums) == 1:
        return [nums[0]]
    lo, hi = min(nums[0], nums[1]), max(nums[0], nums[1])
    return list(range(lo, hi + 1))


def _chapter_rows(context: dict[str, Any]) -> list[dict[str, Any]]:
    outline = _norm_outline(context.get("outline"))
    drafts = [d for d in _as_list(context.get("chapter_drafts")) if isinstance(d, dict)]
    gens = [g for g in _as_list(context.get("generations")) if isinstance(g, dict)]
    max_ch = len(outline)
    for d in drafts:
        try:
            max_ch = max(max_ch, int(d.get("chapter_no") or d.get("segment_no") or 0))
        except (TypeError, ValueError):
            continue
    for g in gens:
        for ch in _generation_chapters(g.get("chapter_range")):
            max_ch = max(max_ch, ch)
    max_ch = max(max_ch, 0)
    rows: list[dict[str, Any]] = []
    for ch in range(1, max_ch + 1):
        ol = outline[ch - 1] if ch <= len(outline) else None
        ch_drafts = []
        for d in drafts:
            no = d.get("chapter_no")
            if no is None:
                no = d.get("segment_no")
            try:
                if int(no or 0) == ch:
                    ch_drafts.append(d)
            except (TypeError, ValueError):
                continue
        ch_gens = [g for g in gens if ch in _generation_chapters(g.get("chapter_range"))]
        draft_words = sum(
            int(d.get("word_count") or 0) or _word_count(d.get("text")) for d in ch_drafts
        )
        gen_words = sum(_word_count(g.get("text")) for g in ch_gens)
        words = draft_words + gen_words
        count = len(ch_drafts) + len(ch_gens)
        written = count > 0
        has_outline = bool(ol and (ol.get("summary") or ol.get("title")))
        if has_outline and written:
            status = "已写正文"
        elif has_outline:
            status = "已列章纲"
        elif written:
            status = "有正文无章纲"
        else:
            status = "待补充"
        rows.append({
            "chapter_no": ch,
            "title": (ol or {}).get("title") or f"第{ch}章",
            "outline": (ol or {}).get("summary") or "",
            "has_outline": has_outline,
            "written": written,
            "word_count": words,
            "draft_count": count,
            "outline_status": "已列章纲" if has_outline else "缺失",
            "chapter_status": status,
            "written_flag": "是" if written else "否",
        })
    return rows


def _chapter_cell(source: str, row: dict[str, Any]) -> str:
    if source == "chapter_no":
        return f"第{row['chapter_no']}章"
    if source == "chapter_title":
        return row["title"] or "未命名"
    if source == "chapter_outline":
        return row["outline"] or "—"
    if source == "outline_status":
        return row["outline_status"]
    if source == "chapter_status":
        return row["chapter_status"]
    if source == "word_count":
        return f"{int(row['word_count']):,} 字"
    if source == "draft_count":
        return f"{int(row['draft_count'])} 段"
    if source == "written_flag":
        return row["written_flag"]
    return "—"


def _render_chapter_view(pack: dict[str, Any], context: dict[str, Any], **meta: Any) -> dict[str, Any]:
    section = pack.get("chapter_view") or {}
    rows = _chapter_rows(context)
    columns = [
        {"id": c.get("id"), "label": c.get("label"), "source": c.get("source"), "hint": c.get("hint", "")}
        for c in (section.get("columns") or [])
    ]
    rendered_rows = []
    written = 0
    outlined = 0
    for row in rows:
        if row["written"]:
            written += 1
        if row["has_outline"]:
            outlined += 1
        rendered_rows.append({
            "chapter_no": row["chapter_no"],
            "chapter_title": row["title"],
            "chapter_status": row["chapter_status"],
            "written": row["written"],
            "cells": [
                {"id": c["id"], "label": c["label"], "source": c["source"],
                 "text": _chapter_cell(str(c["source"]), row)}
                for c in columns
            ],
        })
    return {
        **meta,
        "surface": "chapter_view",
        "title": section.get("title") or pack.get("name"),
        "subtitle": section.get("subtitle", ""),
        "columns": columns,
        "rows": rendered_rows,
        "footnotes": list(section.get("footnotes") or []),
        "total_chapters": len(rows),
        "written_chapters": written,
        "outlined_chapters": outlined,
    }


def _field_value(key: str, data: dict[str, Any]) -> str:
    if key == "role":
        return _text(data.get("role") or data.get("identity"), 120)
    if key == "motivation":
        return _text(data.get("motivation"), 200)
    if key == "a":
        return _text(data.get("a"), 80)
    if key == "b":
        return _text(data.get("b"), 80)
    if key == "relation":
        return _text(data.get("relation") or data.get("relationship"), 120)
    if key == "kind":
        return _text(data.get("kind"), 40)
    if key == "title":
        return _text(data.get("title"), 120)
    if key == "summary":
        return _text(data.get("summary"), 240)
    if key == "details":
        return _text(data.get("fields") if isinstance(data.get("fields"), dict) else data.get("details"), 300)
    return ""


def _make_item(title: str, *, subtitle: str = "", text: str = "",
               fields: list[dict[str, str]] | None = None) -> dict[str, Any]:
    clean_fields = [f for f in (fields or []) if f.get("value")]
    return {"title": title or "未命名", "subtitle": subtitle, "text": text, "fields": clean_fields}


def _setting_items(source: str, context: dict[str, Any], fields: list[str]) -> list[dict[str, Any]]:
    project = _as_dict(context.get("project"))
    bible = _as_dict(context.get("plot_bible"))
    cards = [c for c in _as_list(context.get("story_cards")) if isinstance(c, dict)]
    items: list[dict[str, Any]] = []

    def with_fields(data: dict[str, Any], keys: list[str]) -> list[dict[str, str]]:
        return [
            {"key": k, "label": SETTING_FIELD_LABELS.get(k, k), "value": _field_value(k, data)}
            for k in keys if _field_value(k, data)
        ]

    if source == "bible.synopsis":
        synopsis = _text(bible.get("synopsis"), 800)
        if synopsis:
            items.append(_make_item("故事梗概", text=synopsis))
    elif source == "bible.characters":
        chars = [c for c in _as_list(bible.get("characters")) if isinstance(c, dict)]
        for ch in chars:
            name = _text(ch.get("name") or ch.get("title"), 80)
            role = _text(ch.get("role") or ch.get("identity"), 120)
            motivation = _text(ch.get("motivation"), 200)
            item_fields = []
            if "role" in fields and role:
                item_fields.append({"key": "role", "label": SETTING_FIELD_LABELS["role"], "value": role})
            if "motivation" in fields and motivation:
                item_fields.append({"key": "motivation", "label": SETTING_FIELD_LABELS["motivation"], "value": motivation})
            if not fields:
                # 未指定字段时只展示名字（避免偷偷多展示设定）。
                item_fields = []
            items.append(_make_item(name or "未命名角色", fields=item_fields))
    elif source == "bible.relationships":
        rels = [r for r in _as_list(bible.get("relationships")) if isinstance(r, dict)]
        for rel in rels:
            a, b, relation = _text(rel.get("a"), 60), _text(rel.get("b"), 60), _text(rel.get("relation"), 120)
            title = f"{a or '？'} × {b or '？'}"
            item_fields = []
            if "relation" in fields and relation:
                item_fields.append({"key": "relation", "label": "关系", "value": relation})
            if "a" in fields and a:
                item_fields.append({"key": "a", "label": SETTING_FIELD_LABELS["a"], "value": a})
            if "b" in fields and b:
                item_fields.append({"key": "b", "label": SETTING_FIELD_LABELS["b"], "value": b})
            items.append(_make_item(title, fields=item_fields))
    elif source == "bible.foreshadowing":
        for raw in _as_list(bible.get("foreshadowing")):
            txt = _text(raw, 200)
            if txt:
                items.append(_make_item(txt))
    elif source == "story_cards":
        for card in cards:
            raw_fields = card.get("fields") if isinstance(card.get("fields"), dict) else {}
            item_fields = []
            if "kind" in fields and card.get("kind"):
                item_fields.append({"key": "kind", "label": "类型", "value": _text(card.get("kind"), 40)})
            if "title" in fields and card.get("title"):
                item_fields.append({"key": "title", "label": "标题", "value": _text(card.get("title"), 120)})
            if "summary" in fields and raw_fields.get("summary"):
                item_fields.append({"key": "summary", "label": "概要", "value": _text(raw_fields.get("summary"), 240)})
            if "details" in fields and raw_fields:
                item_fields.append({"key": "details", "label": "设定细节", "value": _text(raw_fields, 300)})
            items.append(_make_item(_text(card.get("title"), 120) or "未命名设定卡", fields=item_fields))
    elif source == "project.premise":
        premise = _text(project.get("premise"), 800)
        if premise:
            items.append(_make_item(_text(project.get("title"), 80) or "作品前提", text=premise))
    elif source == "project.meta":
        meta_fields = list(fields) or ["genre", "work_type", "target_length", "premise"]
        genre = _text(project.get("genre"), 40)
        work_type_raw = _text(project.get("work_type"), 20) or "serial"
        work_type = _WORK_TYPE_LABELS.get(work_type_raw, work_type_raw)
        try:
            target_len = f"{int(project.get('target_length') or 0):,} 字"
        except (TypeError, ValueError):
            target_len = "未设置"
        values = {
            "genre": genre, "work_type": work_type,
            "target_length": target_len if project.get("target_length") else "",
            "premise": _text(project.get("premise"), 800),
        }
        item_fields = [
            {"key": k, "label": SETTING_FIELD_LABELS.get(k, k), "value": values.get(k, "")}
            for k in meta_fields if values.get(k)
        ]
        items.append(_make_item(_text(project.get("title"), 80) or "作品信息", fields=item_fields))
    return items


def _render_setting_panel(pack: dict[str, Any], context: dict[str, Any], **meta: Any) -> dict[str, Any]:
    section = pack.get("setting_panel") or {}
    groups: list[dict[str, Any]] = []
    for group in section.get("groups") or []:
        source = str(group.get("source") or "")
        if source not in SETTING_SOURCE_FIELDS:
            raise ValueError(f"未知设定面板数据源：{source}")
        fields = [f for f in (group.get("fields") or []) if f in SETTING_SOURCE_FIELDS[source]]
        all_items = _setting_items(source, context, fields)
        max_items = int(group.get("max_items") or 6)
        shown = all_items[:max_items]
        groups.append({
            "id": group.get("id"),
            "title": group.get("title"),
            "source": source,
            "source_label": SETTING_SOURCES.get(source, source),
            "display": group.get("display") or "cards",
            "fields": [{"key": f, "label": SETTING_FIELD_LABELS.get(f, f)} for f in fields],
            "items": shown,
            "total": len(all_items),
            "shown": len(shown),
            "truncated": max(0, len(all_items) - len(shown)),
            "empty_text": "项目里还没有这一类设定数据。",
        })
    return {
        **meta,
        "surface": "setting_panel",
        "title": section.get("title") or pack.get("name"),
        "subtitle": section.get("subtitle", ""),
        "groups": groups,
        "footnotes": list(section.get("footnotes") or []),
    }


def _render_workflow(pack: dict[str, Any], **meta: Any) -> dict[str, Any]:
    section = pack.get("workflow") or {}
    return {
        **meta,
        "surface": "workflow",
        "title": _text(section.get("title"), 60) or pack.get("name") or "写作工作流",
        "subtitle": section.get("subtitle", ""),
        "note": section.get("note", ""),
        "steps": [
            {
                "id": s.get("id"), "label": s.get("label"),
                "description": s.get("description", ""),
                "checklist": [{"id": f"{s.get('id')}_{i}", "text": text}
                              for i, text in enumerate(s.get("checklist") or [], start=1)],
            }
            for s in (section.get("steps") or [])
        ],
    }


def _pack_meta(pack: dict[str, Any], revision: Any = None) -> dict[str, Any]:
    return {
        "pack_id": pack.get("id"),
        "name": pack.get("name"),
        "description": pack.get("description", ""),
        "glyph": pack.get("glyph", "包"),
        "accent": pack.get("accent", "#166953"),
        "revision": revision,
    }


def render_pack(pack: dict[str, Any], context: dict[str, Any], *,
                revision: Any = None) -> dict[str, Any]:
    """按 surface 渲染一个写作包；未知 surface/数据源抛 ValueError。"""
    if not isinstance(pack, dict):
        raise ValueError("写作包必须是对象")
    surface = str(pack.get("surface") or "")
    meta = _pack_meta(pack, revision)
    if surface == "workflow":
        return _render_workflow(pack, **meta)
    if surface == "chapter_view":
        return _render_chapter_view(pack, context, **meta)
    if surface == "setting_panel":
        return _render_setting_panel(pack, context, **meta)
    raise ValueError(f"未知的写作包 surface：{surface!r}")


def dry_run_errors(pack: dict[str, Any]) -> tuple[list[str], dict[str, Any] | None]:
    """用中性样例自动预览自检：任何分组为空、列/步骤缺失都算不通过。"""
    try:
        preview = render_pack(pack, sample_context(), revision="dry-run")
    except Exception as exc:  # noqa: BLE001
        return [f"预览渲染失败：{exc}"], None
    errors: list[str] = []
    surface = pack.get("surface")
    if surface == "chapter_view":
        if not preview.get("rows"):
            errors.append("章节视图预览没有任何章节行")
        if not preview.get("columns"):
            errors.append("章节视图没有列")
    elif surface == "setting_panel":
        for group in preview.get("groups") or []:
            if not group.get("items"):
                errors.append(f"设定面板分组「{group.get('title')}」在样例数据上没有任何内容（检查数据源/字段/作品数据）")
    elif surface == "workflow":
        if not preview.get("steps"):
            errors.append("工作流没有任何步骤")
        for step in preview.get("steps") or []:
            if not step.get("checklist"):
                errors.append(f"工作流步骤「{step.get('label')}」没有检查项")
    else:
        errors.append(f"未知 surface：{surface!r}")
    return errors, preview


# ── 真实项目只读上下文 ─────────────────────────────────────────────────────

def build_project_context(db: Any, project: Any) -> dict[str, Any]:
    """从现有数据库只读构建上下文：Project + StoryCard + ChapterDraft + Generation。"""
    from app.models import ChapterDraft, Generation, StoryCard

    cards = (
        db.query(StoryCard)
        .filter(StoryCard.project_id == project.id, StoryCard.enabled.is_(True))
        .order_by(StoryCard.sort_order.asc(), StoryCard.id.asc())
        .all()
    )
    drafts = (
        db.query(ChapterDraft)
        .filter(ChapterDraft.project_id == project.id)
        .order_by(ChapterDraft.chapter_no.asc(), ChapterDraft.segment_no.asc())
        .all()
    )
    gens = (
        db.query(Generation)
        .filter(Generation.project_id == project.id)
        .order_by(Generation.segment_no.asc(), Generation.id.asc())
        .all()
    )
    return {
        "project": {
            "id": project.id, "title": project.title, "genre": project.genre or "",
            "work_type": project.work_type or "serial",
            "premise": project.premise or "",
            "target_length": project.target_length or 0,
            "generation_length": project.generation_length or 0,
        },
        "plot_bible": _as_dict(project.plot_bible),
        "story_cards": [
            {"kind": c.kind, "title": c.title, "fields": _as_dict(c.fields)}
            for c in cards
        ],
        "outline": _as_list(project.outline),
        "chapter_drafts": [
            {"chapter_no": d.chapter_no, "segment_no": d.segment_no,
             "word_count": d.word_count or 0, "text": d.text or ""}
            for d in drafts
        ],
        "generations": [
            {"segment_no": g.segment_no, "chapter_range": g.chapter_range,
             "text": g.text or ""}
            for g in gens
        ],
    }


def render_runtime(project_id: int, project_title: str, context: dict[str, Any],
                   active_records: list[dict[str, Any]]) -> dict[str, Any]:
    """把当前项目已启用的写作包渲染成三块运行视图。"""
    workflow: list[dict[str, Any]] = []
    chapter_views: list[dict[str, Any]] = []
    setting_panels: list[dict[str, Any]] = []
    for rec in active_records:
        pack = rec.get("pack") or {}
        rendered = render_pack(pack, context, revision=rec.get("revision"))
        rendered["enabled_at"] = rec.get("enabled_at")
        surface = rendered.get("surface")
        if surface == "workflow":
            workflow.append(rendered)
        elif surface == "chapter_view":
            chapter_views.append(rendered)
        elif surface == "setting_panel":
            setting_panels.append(rendered)
    rows = _chapter_rows(context)
    bible = _as_dict(context.get("plot_bible"))
    return {
        "project_id": project_id,
        "project_title": project_title,
        "active_count": len(active_records),
        "workflow": workflow,
        "chapter_views": chapter_views,
        "setting_panels": setting_panels,
        "context_summary": {
            "outline_chapters": len(_as_list(context.get("outline"))),
            "written_chapters": sum(1 for r in rows if r["written"]),
            "characters": len(_as_list(bible.get("characters"))),
            "foreshadowing": len(_as_list(bible.get("foreshadowing"))),
            "story_cards": len(_as_list(context.get("story_cards"))),
        },
    }


__all__ = [
    "sample_context", "render_pack", "dry_run_errors", "build_project_context",
    "render_runtime", "CHAPTER_SOURCES",
]
