"""只读的全书版本 / 因果图聚合。

这里不引入新的事实表。正文、KG 事件、伏笔、时间线和 Version 仍由各自的
权威表维护，本路由只把它们投影成前端可以一次读取的图结构。
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.generation import character_memory, plot_progress
from app.models import (
    ForeshadowLedger,
    Generation,
    KgEvent,
    KgEventLink,
    KgForeshadow,
    Project,
    Version,
)

router = APIRouter(prefix="/api/projects", tags=["story-graph"])


def _project_or_404(db: Session, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在")
    return project


def _text(value: Any, limit: int = 100) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit] + ("…" if len(text) > limit else "")


def _node(nodes: list[dict], node_id: str, kind: str, label: str, **extra: Any) -> None:
    nodes.append({"id": node_id, "kind": kind, "label": _text(label), **extra})


@router.get("/{project_id}/story-graph")
def get_story_graph(
    project_id: int,
    event_limit: int = Query(240, ge=1, le=600),
    generation_limit: int = Query(180, ge=1, le=500),
    db: Session = Depends(get_db),
) -> dict:
    """返回正文、总纲、伏笔、事件和版本的统一只读图。

    图是当前事实的快照。历史 KG 事件会保留在数据库，但只有
    ``is_current=true`` 的事件进入图，避免重写旧稿污染当前因果链。
    """
    project = _project_or_404(db, project_id)
    nodes: list[dict] = []
    edges: list[dict] = []
    seen_nodes: set[str] = set()

    def add_node(node_id: str, kind: str, label: str, **extra: Any) -> None:
        if node_id in seen_nodes:
            return
        seen_nodes.add(node_id)
        _node(nodes, node_id, kind, label, **extra)

    generations = db.scalars(
        select(Generation)
        .where(Generation.project_id == project_id)
        .order_by(Generation.segment_no.asc(), Generation.id.asc())
        .limit(generation_limit)
    ).all()
    generation_by_segment = {int(row.segment_no): row for row in generations if row.segment_no is not None}
    labels = db.execute(select(Generation.id, Generation.chapter_range).where(Generation.project_id == project_id)).all()
    chains = character_memory.decision_chains(generations, plot_progress.index_rows(labels))
    for chain in chains:
        for before, after in zip(chain["steps"], chain["steps"][1:]):
            edges.append(dict(source=f"generation:{before['generation_id']}",
                              target=f"generation:{after['generation_id']}", type="character_transition",
                              meta=dict(owner=chain["owner"], state=after["state"], ref=after["ref"])))
    for row in generations:
        add_node(
            f"generation:{row.id}", "generation", f"第 {row.segment_no} 段",
            generation_id=row.id, segment_no=row.segment_no,
            chapter=row.chapter_range, version=row.prompt_json and "captured" or None,
        )
    for previous, current in zip(generations, generations[1:]):
        edges.append({"source": f"generation:{previous.id}", "target": f"generation:{current.id}", "type": "follows"})

    events = db.scalars(
        select(KgEvent)
        .where(KgEvent.project_id == project_id, KgEvent.is_current.is_(True))
        .order_by(KgEvent.sequence.asc(), KgEvent.id.asc())
        .limit(event_limit)
    ).all()
    event_ids = [row.id for row in events]
    for row in events:
        add_node(
            f"event:{row.id}", "event", row.summary or row.event_type,
            event_id=row.id, event_type=row.event_type, chapter=row.chapter,
            segment_no=row.segment_no, confidence=row.confidence,
        )
        if row.segment_no in generation_by_segment:
            edges.append({"source": f"generation:{generation_by_segment[row.segment_no].id}", "target": f"event:{row.id}", "type": "contains"})
    if event_ids:
        links = db.scalars(
            select(KgEventLink).where(
                KgEventLink.project_id == project_id,
                KgEventLink.from_event_id.in_(event_ids),
                KgEventLink.to_event_id.in_(event_ids),
            )
        ).all()
        for link in links:
            edges.append({
                "source": f"event:{link.from_event_id}", "target": f"event:{link.to_event_id}",
                "type": link.link_type, "confidence": link.confidence,
            })

    ledger = db.scalars(
        select(ForeshadowLedger).where(ForeshadowLedger.project_id == project_id)
        .order_by(ForeshadowLedger.id.asc())
    ).all()
    for row in ledger:
        node_id = f"ledger-foreshadow:{row.id}"
        add_node(node_id, "foreshadow", row.title, foreshadow_id=row.id, source="author", status=row.status,
                 planted_chapter=row.planted_chapter, planned_chapter=row.planned_chapter,
                 resolved_chapter=row.resolved_chapter)
        for chapter, edge_type in ((row.planted_chapter, "plants"), (row.resolved_chapter, "pays_off")):
            if chapter is None:
                continue
            for event in events:
                if event.chapter == chapter:
                    edges.append({"source": node_id, "target": f"event:{event.id}", "type": edge_type})
                    break

    facts = db.scalars(
        select(KgForeshadow).where(KgForeshadow.project_id == project_id)
        .order_by(KgForeshadow.id.asc())
    ).all()
    for row in facts:
        node_id = f"kg-foreshadow:{row.id}"
        add_node(node_id, "foreshadow_fact", row.name, foreshadow_id=row.id, source="kg", status=row.status,
                 planted_chapter=row.planted_chapter, planned_chapter=row.planned_payoff_chapter,
                 resolved_chapter=row.actual_payoff_chapter)
        if row.planted_event_id:
            edges.append({"source": node_id, "target": f"event:{row.planted_event_id}", "type": "plants"})
        if row.payoff_event_id:
            edges.append({"source": node_id, "target": f"event:{row.payoff_event_id}", "type": "pays_off"})

    timeline = project.plot_timeline if isinstance(project.plot_timeline, dict) else {}
    timeline_nodes = timeline.get("nodes") if isinstance(timeline, dict) else None
    if not isinstance(timeline_nodes, list):
        timeline_nodes = ((timeline.get("planning") or {}).get("nodes") if isinstance(timeline, dict) else None) or []
    for index, item in enumerate(timeline_nodes):
        if not isinstance(item, dict):
            continue
        chapter = item.get("chapter") or item.get("chapter_start")
        node_id = f"timeline:{index}"
        add_node(node_id, "timeline", item.get("title") or item.get("name") or f"剧情节点 {index + 1}",
                 timeline_index=index, chapter=chapter, status=item.get("status"), current=item.get("current"))
        if chapter is not None:
            for event in events:
                if event.chapter == chapter:
                    edges.append({"source": node_id, "target": f"event:{event.id}", "type": "anchors"})

    versions = db.scalars(
        select(Version).where(Version.project_id == project_id)
        .order_by(Version.id.desc()).limit(120)
    ).all()
    for row in versions:
        snapshot: dict = {}
        if row.snapshot_json:
            if isinstance(row.snapshot_json, dict):
                snapshot = row.snapshot_json
            else:
                try:
                    snapshot = json.loads(row.snapshot_json)
                except (TypeError, ValueError):
                    snapshot = {}
        label = f"版本 #{row.id} · {row.kind or 'snapshot'}"
        add_node(f"version:{row.id}", "version", label, version_id=row.id, version_kind=row.kind,
                 is_restore=bool(row.is_restore), content_hash=row.content_hash,
                 created_at=row.created_at.isoformat() if row.created_at else None)
        target_kind = snapshot.get("target_kind") or snapshot.get("kind")
        target_id = snapshot.get("target_id")
        if target_kind in {"generation_text", "text"} and target_id:
            try:
                target = f"generation:{int(target_id)}"
            except (TypeError, ValueError):
                target = ""
            if target in seen_nodes:
                edges.append({"source": f"version:{row.id}", "target": target, "type": "revises"})

    return {
        "decision_chains": chains,
        "nodes": nodes,
        "edges": edges,
        "meta": {
            "project_id": project_id,
            "generation_truncated": len(labels) > len(generations),
            "timeline_revision": timeline.get("version") if isinstance(timeline, dict) else None,
            "current_generation": generations[-1].segment_no if generations else 0,
            "open_foreshadows": sum(1 for row in ledger if row.status == "open"),
            "counts": {
                "generations": len(generations), "events": len(events),
                "author_foreshadows": len(ledger), "fact_foreshadows": len(facts),
                "timeline_nodes": len([node for node in nodes if node["kind"] == "timeline"]),
                "versions": len(versions),
            },
        },
    }
