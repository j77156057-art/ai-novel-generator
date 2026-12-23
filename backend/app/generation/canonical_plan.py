"""Canonical, versioned projection of the author confirmed story plan.

The product already has a rich co-writing plan and a separate long outline
planner. This module is deliberately additive. It turns the confirmed legacy
plan into stable nodes that can be projected before writing and compared after
writing, without making a model claim that a free text description was a
verified character transformation.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

VERSION = "plan.v1"
_WORD = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]{2,}")


def _id(kind: str, key: str, plan_id: str) -> str:
    # Node identity survives plan revisions. `plan_id` scopes the snapshot and
    # evidence version, while a stable entity key identifies the same story fact.
    digest = hashlib.sha256(f"{kind}:{key}".encode()).hexdigest()[:16]
    return f"{kind}_{digest}"


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall(str(text or "")))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build(plan: dict[str, Any], *, plan_id: str, source: str = "author",
          parent_plan_id: str | None = None, chapter_outline: list[str] | None = None,
          links: list[dict[str, Any]] | None = None,
          fact_registry: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Convert the existing five-section plan into a stable canonical graph."""
    overview = plan.get("overview") or {}
    volumes = plan.get("volumes") or []
    timeline = plan.get("timeline") or []
    characters = plan.get("characters") or []
    threads = plan.get("threads") or []
    nodes: list[dict[str, Any]] = []
    nodes.append({
        "id": _id("overview", "root", plan_id), "type": "overview", "parent_id": None,
        "order": 0, "title": "全书愿景", "summary": str(overview.get("synopsis") or ""),
        "source": source, "status": "confirmed", "depends_on": [],
    })
    root = nodes[0]["id"]
    for index, volume in enumerate(volumes):
        nodes.append({
            "id": _id("volume", f"{volume.get('start')}:{volume.get('end')}:{volume.get('title')}", plan_id), "type": "volume", "parent_id": root,
            "order": index, "chapter_start": volume.get("start"), "chapter_end": volume.get("end"),
            "title": str(volume.get("title") or ""),
            "summary": str(volume.get("goal") or ""), "turn": str(volume.get("turn") or ""),
            "source": source, "status": "confirmed", "depends_on": [],
        })
    events_by_chapter = {}
    for event in timeline:
        chapter = event.get("chapter")
        if type(chapter) is not int:
            continue
        events_by_chapter[chapter] = event
    outline = chapter_outline or []
    chapter_total = max(
        max((int(v.get("end") or 0) for v in volumes), default=0),
        len(outline), max(events_by_chapter, default=0),
    )
    chapter_nodes = {}
    for chapter in range(1, chapter_total + 1):
        event = events_by_chapter.get(chapter, {})
        chapter_text = str(outline[chapter - 1] or "") if chapter <= len(outline) else ""
        if not chapter_text and not event:
            continue
        parent = next((n["id"] for n in nodes if n["type"] == "volume"
                       and n.get("chapter_start", 0) <= chapter <= n.get("chapter_end", 0)), root)
        chapter_node = {
            "id": _id("chapter", str(chapter), plan_id), "type": "chapter", "parent_id": parent,
            "order": chapter, "chapter": chapter,
            "title": str(event.get("event") or chapter_text)[:80],
            "summary": chapter_text or str(event.get("event") or ""),
            "chapter_outline": chapter_text, "cause": str(event.get("cause") or ""),
            "time": str(event.get("time") or ""), "tension": event.get("tension"),
            "source": source, "status": "confirmed", "depends_on": [],
        }
        chapter_nodes[chapter] = chapter_node
        nodes.append(chapter_node)
    for link in links or []:
        source_chapter, target_chapter = link.get("source"), link.get("target")
        if type(source_chapter) is int and type(target_chapter) is int and source_chapter in chapter_nodes and target_chapter in chapter_nodes:
            chapter_nodes[target_chapter]["depends_on"].append({
                "node_id": chapter_nodes[source_chapter]["id"],
                "reason": str(link.get("reason") or ""), "source": source,
            })

    arcs: list[dict[str, Any]] = []
    for index, character in enumerate(characters):
        name = str(character.get("name") or "").strip()
        if not name:
            continue
        # The legacy `change` is a design intention. Mark it planned and
        # unverified so downstream checks cannot mistake it for written proof.
        arc_id = _id("character", name, plan_id)
        arcs.append({
            "id": arc_id, "character_id": _id("character", name, plan_id),
            "name": name, "node_id": arc_id,
            "desire": str(character.get("desire") or ""),
            "motive": str(character.get("motive") or ""),
            "flaw": str(character.get("flaw") or ""),
            "change_intent": str(character.get("change") or ""),
            "checkpoints": [{
                "id": _id("arc_checkpoint", f"{name}:{item.get('chapter')}:{index}", plan_id),
                **item, "evidence_refs": [], "status": "planned",
            } for index, item in enumerate(character.get("arc_checkpoints") or [])
              if isinstance(item, dict)],
            "source": source, "status": "confirmed",
        })

    thread_rows: list[dict[str, Any]] = []
    for index, thread in enumerate(threads):
        thread_id = _id("thread", str(thread.get("question") or index), plan_id)
        echo_points = thread.get("echo_points") or [{
            "chapter": thread.get("echo"), "escalation": str(thread.get("escalation") or ""),
        }]
        thread_rows.append({
            "id": thread_id, "name": str(thread.get("question") or ""), "node_id": thread_id,
            "plant": {"chapter": thread.get("plant"), "clue": str(thread.get("clue") or "")},
            "echoes": [{
                "chapter": item.get("chapter"), "intent": str(item.get("escalation") or ""),
                "interpretation_shift": str(item.get("interpretation_shift") or ""),
                "reader_knows": str(item.get("reader_knows") or ""),
                "character_knows": str(item.get("character_knows") or ""),
                "cost": str(item.get("cost") or ""),
            } for item in echo_points if isinstance(item, dict)],
            "resolve": {"chapter": thread.get("resolve"), "expected_payoff": str(thread.get("answer") or "")},
            "evidence": [str(item) for item in (thread.get("evidence") or [])],
            "status": "open", "depends_on": [], "source": source,
        })

    relationships = []
    for index, relation in enumerate(plan.get("relationships") or []):
        if not isinstance(relation, dict):
            continue
        relationship_id = _id("relationship", f"{relation.get('left')}:{relation.get('right')}", plan_id)
        relationships.append({
            "id": relationship_id,
            "left": str(relation.get("left") or ""), "right": str(relation.get("right") or ""),
            "initial_state": str(relation.get("initial_state") or ""),
            "each_desire": str(relation.get("each_desire") or ""),
            "dependency": str(relation.get("dependency") or ""),
            "tension": str(relation.get("tension") or ""),
            "target_state": str(relation.get("target_state") or ""),
            "checkpoints": [{"id": _id("relationship_checkpoint", f"{index}:{point.get('chapter')}", plan_id),
                             **point, "status": "planned", "evidence_refs": []}
                            for point in relation.get("checkpoints", []) if isinstance(point, dict)],
            "status": "confirmed", "source": source,
        })

    return {
        "schema_version": VERSION, "plan_id": plan_id, "source": source,
        "status": "confirmed", "parent_plan_id": parent_plan_id,
        "created_at": _now(), "authority": {"author_confirmed": True, "locked_nodes": []},
        "nodes": nodes, "character_arcs": arcs, "relationships": relationships,
        "threads": thread_rows, "fact_registry": fact_registry or [],
        "projection_policy": {"include": ["chapter_goal", "active_arc_next", "due_threads", "forbidden_reveals"],
                              "max_items_per_type": 3},
        "change_log": [],
    }


def project(plan: dict[str, Any], chapter: int, *, characters: set[str] | None = None) -> dict[str, Any]:
    """Return a bounded, spoiler-safe contract for one chapter.

    Future payoff text must never be present in this projection. The writing
    system may receive it directly, so a warning that contains the answer
    would still disclose the answer.
    """
    nodes = [n for n in plan.get("nodes", []) if isinstance(n, dict)]
    current = next((n for n in nodes if n.get("type") == "chapter" and n.get("chapter") == chapter), None)
    previous = sorted(
        (n for n in nodes if n.get("type") == "chapter"
         and isinstance(n.get("chapter"), int) and n["chapter"] < chapter),
        key=lambda n: n["chapter"],
    )[-2:]
    due = []
    forbidden = []
    for thread in plan.get("threads", []):
        if not isinstance(thread, dict):
            continue
        plant = (thread.get("plant") or {}).get("chapter")
        resolve = (thread.get("resolve") or {}).get("chapter")
        if type(plant) is int and type(resolve) is int and plant <= chapter <= resolve:
            echoes = [item for item in thread.get("echoes", []) if isinstance(item, dict)]
            echo = next((item for item in echoes if item.get("chapter") == chapter), None)
            if chapter == resolve:
                stage = "resolve"
            elif chapter == plant:
                stage = "plant"
            elif echo:
                stage = "echo"
            else:
                stage = "carry"
            item = {"id": thread.get("id"), "name": thread.get("name"), "stage": stage}
            if stage == "plant":
                item["clue"] = (thread.get("plant") or {}).get("clue")
            elif stage == "echo":
                item.update({key: echo.get(key) for key in (
                    "intent", "interpretation_shift", "reader_knows", "character_knows", "cost",
                ) if echo.get(key)})
            elif stage == "resolve":
                # The answer is visible only in its planned resolution chapter.
                item["payoff"] = (thread.get("resolve") or {}).get("expected_payoff")
            item["reader_knows"] = echo.get("reader_knows", "") if echo else ""
            item["character_knows"] = echo.get("character_knows", "") if echo else ""
            due.append(item)
            if chapter < resolve:
                forbidden.append({"thread": thread.get("name"), "until": resolve})
    arcs = []
    for arc in plan.get("character_arcs", []):
        if not isinstance(arc, dict):
            continue
        points = [p for p in arc.get("checkpoints", []) if isinstance(p, dict)]
        point = next((p for p in points if p.get("chapter") == chapter), None)
        if point is None and current:
            name = str(arc.get("name") or "")
            if name and name in str(current.get("chapter_outline") or ""):
                point = {"chapter": chapter, "pressure": "依本章章纲和正文状态判断",
                         "choice": "按照本章具体事件推进人物目标", "status": "inferred"}
        if point:
            arcs.append({"name": arc.get("name"), "desire": arc.get("desire"), "flaw": arc.get("flaw"),
                         "next_checkpoint": point or (points[0] if points else None)})
    relation_points = []
    for relation in plan.get("relationships", []):
        if not isinstance(relation, dict):
            continue
        for point in relation.get("checkpoints", []):
            if isinstance(point, dict) and point.get("chapter") == chapter:
                relation_points.append({
                    "id": relation.get("id"), "left": relation.get("left"), "right": relation.get("right"),
                    "tension": relation.get("tension"), "pressure": point.get("pressure"),
                    "choice": point.get("choice"), "effect": point.get("effect"), "cost": point.get("cost"),
                })
    current_text = " ".join(str((current or {}).get(key) or "")
                            for key in ("title", "summary", "chapter_outline", "cause"))
    arcs.sort(key=lambda arc: (
        (arc.get("next_checkpoint") or {}).get("chapter") != chapter,
        {"primary": 0, "secondary": 1, "offscreen": 2}.get(
            (arc.get("next_checkpoint") or {}).get("spotlight"), 3),
        str(arc.get("name") or ""),
    ))
    relation_points.sort(key=lambda relation: (
        -(int(bool(relation.get("left") and relation["left"] in current_text))
          + int(bool(relation.get("right") and relation["right"] in current_text))),
        str(relation.get("left") or ""), str(relation.get("right") or ""),
    ))
    thread_by_id = {thread.get("id"): thread for thread in plan.get("threads", [])
                    if isinstance(thread, dict)}
    stage_priority = {"resolve": 0, "echo": 1, "plant": 2, "carry": 3}
    due.sort(key=lambda item: (
        stage_priority.get(item.get("stage"), 4),
        (thread_by_id.get(item.get("id")) or {}).get("resolve", {}).get("chapter", 99999),
        str(item.get("name") or ""),
    ))
    forbidden.sort(key=lambda item: (item.get("until", 99999), str(item.get("thread") or "")))
    limit = 3
    from app.agents.story_fact_registry import project as project_facts

    facts = project_facts(plan.get("fact_registry") or [], chapter, chapter,
                          characters=characters)
    return {"plan_id": plan.get("plan_id"), "chapter": chapter,
            "current": current, "previous": previous, "character_arcs": arcs[:limit],
            "relationship_points": relation_points[:limit],
            "due_threads": due[:limit], "forbidden_reveals": forbidden[:limit],
            "omitted": {"character_arcs": max(0, len(arcs) - limit),
                        "relationship_points": max(0, len(relation_points) - limit),
                        "due_threads": max(0, len(due) - limit),
                        "forbidden_reveals": max(0, len(forbidden) - limit)},
            "shared_facts": sorted(facts, key=lambda fact: (
                not any(point["chapter"] == chapter for point in fact["milestones"]),
                not bool(fact["private_knowledge"]),
                not bool(fact["anchors"]), fact["id"]
            ))[:8]}


def writer_thread_boundaries(
    plan: dict[str, Any], chapter: int, *, scene: str = "", characters: set[str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Keep every beat due this chapter and a small number of relevant carried threads."""
    rows = []
    for thread in plan.get("threads", []):
        plant, resolve = thread["plant"], thread["resolve"]
        if not plant["chapter"] <= chapter <= resolve["chapter"]:
            continue
        earlier = {}
        today = None
        last_beat = plant["chapter"]
        for echo in sorted(thread["echoes"], key=lambda point: point["chapter"]):
            if echo["chapter"] == chapter:
                today = echo
            if echo["chapter"] >= chapter:
                break
            last_beat = echo["chapter"]
            for key in ("reader_knows", "character_knows"):
                if echo.get(key):
                    earlier[key] = {"chapter": last_beat, "text": echo[key]}
        row = {"name": thread["name"], "clue": plant["clue"], "prior": earlier,
               "resolve_chapter": resolve["chapter"]}
        if chapter == resolve["chapter"]:
            row.update(stage="resolve", payoff=resolve["expected_payoff"])
        elif chapter == plant["chapter"]:
            row.update(stage="plant")
        elif today:
            row.update(stage="echo", current={key: today[key] for key in (
                "intent", "interpretation_shift", "reader_knows", "character_knows", "cost",
            ) if today.get(key)})
        else:
            row.update(stage="carry")
        anchors = (thread["name"], plant["clue"])
        mentioned = any(anchor and anchor in scene for anchor in anchors)
        prior_cast = earlier.get("character_knows", {}).get("text", "")
        relevant_cast = any(name and name in prior_cast for name in (characters or ()))
        rows.append(({"resolve": 0, "echo": 1, "plant": 2, "carry": 3}[row["stage"]],
                     not mentioned, not relevant_cast, -last_beat, resolve["chapter"], thread["name"], row))
    rows.sort(key=lambda item: item[:-1])
    due = [row for *_, row in rows if row["stage"] != "carry"]
    carry = [row for *_, row in rows if row["stage"] == "carry"]
    return due + carry[:4], max(0, len(carry) - 4)


def compare(plan: dict[str, Any], chapter: int, text: str) -> dict[str, Any]:
    """Collect lexical evidence candidates without claiming semantic success.

    Missing terms are unverified. They cannot prove that a plot point failed,
    and a lexical hit cannot prove that it was fulfilled.
    """
    projection = project(plan, chapter)
    body = str(text or "")
    checks = []
    current = projection.get("current") or {}
    outline_text = str(current.get("chapter_outline") or "")
    if current:
        checks.append({
            "kind": "chapter_outline", "status": "present" if outline_text else "unplanned",
            "node_id": current.get("id"), "chapter": chapter,
        })
    expected = _tokens(f"{current.get('cause', '')} {current.get('summary', '')}")
    hits = sorted(token for token in expected if token in body)[:12]
    if current:
        checks.append({"kind": "chapter_goal", "status": "candidate" if hits else "unverified",
                       "evidence": hits, "node_id": current.get("id")})
    for thread in projection.get("due_threads", []):
        expected_text = " ".join(str(thread.get(key) or "") for key in (
            "clue", "intent", "interpretation_shift", "reader_knows", "character_knows", "cost",
        ))
        evidence = [word for word in _tokens(expected_text) if word in body]
        if thread.get("stage") == "resolve":
            answer_hits = [word for word in _tokens(thread.get("payoff") or "") if word in body]
            status = "candidate" if answer_hits else "unverified"
            evidence += answer_hits
        else:
            status = "candidate" if evidence else "unverified"
        checks.append({"kind": "thread", "thread_id": thread.get("id"), "stage": thread.get("stage"),
                       "status": status, "evidence": sorted(set(evidence))[:12]})
    for arc in projection.get("character_arcs", []):
        point = arc.get("next_checkpoint") or {}
        evidence = [word for word in _tokens(" ".join(point.get("evidence") or []) + " " + point.get("choice", ""))
                    if word in body]
        checks.append({"kind": "character_arc", "character": arc.get("name"),
                       "status": "candidate" if evidence else "unverified", "evidence": sorted(evidence)[:12],
                       "checkpoint_id": point.get("id")})
    early = []
    for thread in plan.get("threads", []):
        resolve = (thread.get("resolve") or {}).get("chapter")
        answer = str((thread.get("resolve") or {}).get("expected_payoff") or "").strip()
        if type(resolve) is int and chapter < resolve and len(answer) >= 4 and answer in body:
            early.append({"thread": thread.get("name"), "until": resolve})
    for item in early:
        checks.append({
            "kind": "forbidden_reveal", "status": "candidate",
            "evidence": "正文与计划中的后续答案出现逐字重合，需人工确认是否提前揭底。",
            "thread": item.get("thread"), "until": item.get("until"),
        })
    statuses = [item["status"] for item in checks]
    overall = "review" if any(status == "candidate" for status in statuses) else "unverified" if statuses else "no_signal"
    return {"version": VERSION, "plan_id": plan.get("plan_id"), "chapter": chapter,
            "status": overall, "checks": checks,
            "body_hash": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "projection": projection,
            "note": "词面匹配仅提供候选证据，不代表剧情兑现或角色成长通过。"}


def _change_label(kind: str, item: dict[str, Any]) -> str:
    if kind == "chapter":
        return f"第{item.get('chapter')}章 {item.get('title') or ''}".strip()
    if kind == "volume":
        return str(item.get("title") or "未命名分卷")
    if kind == "character_arc":
        return str(item.get("name") or "未命名人物")
    if kind == "relationship":
        return f"{item.get('left') or ''} 与 {item.get('right') or ''}".strip()
    if kind == "thread":
        return str(item.get("name") or "未命名伏笔")
    return str(item.get("title") or "全书愿景")


def _change_text(kind: str, item: dict[str, Any] | None) -> str:
    if not item:
        return ""
    if kind == "chapter":
        return f"{item.get('cause') or ''} → {item.get('summary') or ''}"
    if kind == "volume":
        return f"目标：{item.get('summary') or ''}；转折：{item.get('turn') or ''}"
    if kind == "character_arc":
        checkpoints = item.get("checkpoints") or []
        return (f"欲望：{item.get('desire') or ''}；缺陷：{item.get('flaw') or ''}；"
                f"变化：{item.get('change_intent') or ''}；关键章："
                + ",".join(str(point.get("chapter")) for point in checkpoints[:8]))
    if kind == "relationship":
        checkpoints = item.get("checkpoints") or []
        return (f"{item.get('initial_state') or ''} → {item.get('target_state') or ''}；"
                f"关键章：" + ",".join(str(point.get("chapter")) for point in checkpoints[:8]))
    if kind == "thread":
        plant = item.get("plant") or {}
        resolve = item.get("resolve") or {}
        echoes = item.get("echoes") or []
        return (f"第{plant.get('chapter')}章埋设「{plant.get('clue') or ''}」；"
                f"第{resolve.get('chapter')}章回收「{resolve.get('expected_payoff') or ''}」；"
                f"回响章：" + ",".join(str(point.get("chapter")) for point in echoes[:8]))
    if kind == "shared_fact":
        milestones = item.get("milestones") or []
        return (f"{item.get('statement') or '隐藏事实'}；知情节点："
                + ",".join(f"{moment.get('chapter')}章/{moment.get('kind')}" for moment in milestones[:8]))
    return str(item.get("summary") or "")


def diff_versions(previous: dict[str, Any] | None, current: dict[str, Any], *,
                  detail_limit: int = 48) -> dict[str, Any]:
    """Summarize a confirmed plan revision without copying full book snapshots.

    Chapter-level changes are represented as ranges and counts. A bounded set
    of character, relationship, thread, and shared-fact examples retains useful
    context without duplicating a very large outline into every saved version.
    """
    if previous is None:
        previous = {"nodes": [], "character_arcs": [], "relationships": [], "threads": []}
    collections = {
        "overview": [item for item in current.get("nodes", []) if item.get("type") == "overview"],
        "volume": [item for item in current.get("nodes", []) if item.get("type") == "volume"],
        "chapter": [item for item in current.get("nodes", []) if item.get("type") == "chapter"],
        "character_arc": current.get("character_arcs", []),
        "relationship": current.get("relationships", []),
        "thread": current.get("threads", []),
        "shared_fact": current.get("fact_registry", []),
    }
    old_collections = {
        "overview": [item for item in previous.get("nodes", []) if item.get("type") == "overview"],
        "volume": [item for item in previous.get("nodes", []) if item.get("type") == "volume"],
        "chapter": [item for item in previous.get("nodes", []) if item.get("type") == "chapter"],
        "character_arc": previous.get("character_arcs", []),
        "relationship": previous.get("relationships", []),
        "thread": previous.get("threads", []),
        "shared_fact": previous.get("fact_registry", []),
    }
    counts = {}
    examples = []
    chapter_changes: dict[str, list[int]] = {"added": [], "removed": [], "changed": []}
    for kind, rows in collections.items():
        old_rows = {item["id"]: item for item in old_collections[kind] if isinstance(item, dict) and item.get("id")}
        new_rows = {item["id"]: item for item in rows if isinstance(item, dict) and item.get("id")}
        added = set(new_rows) - set(old_rows)
        removed = set(old_rows) - set(new_rows)
        changed = {key for key in set(old_rows) & set(new_rows) if old_rows[key] != new_rows[key]}
        counts[kind] = {"added": len(added), "removed": len(removed), "changed": len(changed)}
        for action, identifiers in (("added", added), ("removed", removed), ("changed", changed)):
            for entity_id in sorted(identifiers):
                old_item = old_rows.get(entity_id)
                new_item = new_rows.get(entity_id)
                item = new_item or old_item or {}
                if kind == "chapter":
                    chapter = item.get("chapter")
                    if type(chapter) is int:
                        chapter_changes[action].append(chapter)
                    continue
                if len(examples) < detail_limit:
                    examples.append({
                        "kind": kind, "action": action, "entity_id": entity_id,
                        "label": _change_label(kind, item),
                        "before": _change_text(kind, old_item)[:360],
                        "after": _change_text(kind, new_item)[:360],
                    })

    def ranges(numbers: list[int]) -> list[list[int]]:
        ordered = sorted(set(numbers))
        output = []
        for number in ordered:
            if output and number == output[-1][1] + 1:
                output[-1][1] = number
            else:
                output.append([number, number])
        return output

    non_chapter_changes = sum(
        value for kind, group in counts.items() if kind != "chapter" for value in group.values()
    )
    return {
        "schema_version": VERSION,
        "parent_plan_id": previous.get("plan_id"),
        "plan_id": current.get("plan_id"),
        "counts": counts,
        "chapter_ranges": {action: ranges(numbers) for action, numbers in chapter_changes.items()},
        "examples": examples,
        "omitted_examples": max(0, non_chapter_changes - len(examples)),
        "note": "变化记录是两个确认版总纲的结构差异，正文是否落实仍需单独审读。",
    }
