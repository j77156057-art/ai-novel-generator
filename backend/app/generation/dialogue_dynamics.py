"""Render scene-specific interaction guidance from author-defined relationships."""
from __future__ import annotations

from typing import Any


def build_interaction_block(plot_bible: Any, scene: str | None, *, max_pairs: int = 3) -> str:
    """Describe only relationships explicitly named in the scene and plot bible.

    This is a prompt aid, not a plot generator. It never invents intimacy,
    conflict, history, or dialogue tics from a broad relationship label.
    """
    if not isinstance(plot_bible, dict) or not str(scene or "").strip():
        return ""
    characters = plot_bible.get("characters") or []
    names = []
    for item in characters:
        name = str(item.get("name") or "").strip() if isinstance(item, dict) else str(item or "").strip()
        if name and name in scene:
            names.append(name)
    active = set(names)
    if len(active) < 2:
        return ""
    rows = []
    seen = set()
    for relation in plot_bible.get("relationships") or []:
        if not isinstance(relation, dict):
            continue
        a = str(relation.get("a") or relation.get("source") or "").strip()
        b = str(relation.get("b") or relation.get("target") or "").strip()
        label = str(relation.get("relation") or relation.get("type") or "").strip()
        key = frozenset((a, b))
        if not a or not b or not label or a not in active or b not in active or key in seen:
            continue
        seen.add(key)
        rows.append(f"- {a} ↔ {b}（{label}）")
        if len(rows) >= max(1, max_pairs):
            break
    if not rows:
        return ""
    return (
        "【本场人物互动】以下关系来自作者设定，只约束人物之间的既有关系，不替他们编造往事。\n"
        + "\n".join(rows)
        + "\n让关系落到本场的回应方式：谁先开口、谁避开某个问题、谁替对方解围或故意把话带开，"
        "只选符合当前动机与场景的动作。多人交流不必按顺序轮流问答，旁人可以插话、误解、沉默或改变话题。"
        "语气词、停顿、改口和口头习惯按人物自然使用，不均摊、不设每句配额；让人物的目标和关系改变对白，"
        "不要复述关系标签，也不要为了显得口语而堆叠语气词。"
    )
