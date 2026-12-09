# -*- coding: utf-8 -*-
"""写作接入：批量写作前门禁与每 10 章水位检查。

放在 `app/generation` 而不是 `app/outline_qa`：质检内核保持无数据库依赖，
这里负责读项目、组装人物/时间线，并把结果写回 `plot_bible.outline_qa`。
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone

from app.generation import chapter_labels
from app.models import Project
from app.outline_qa import evaluate_gate

#: 水位检查间隔：每 10 章一次。
WATERMARK_EVERY = 10


class WritingGateBlocked(ValueError):
    """写作门禁返回 block；调用方转成 409，并带上结构化原因。"""

    def __init__(self, payload: dict, *, stage: str, chapter: int | None = None):
        self.payload = payload
        self.stage = stage
        self.chapter = chapter
        reasons = "；".join(str(item) for item in payload.get("blocking") or [])
        super().__init__(f"写作门禁未通过（{stage}）：{reasons}")

    def to_dict(self) -> dict:
        return {
            "error": "writing_gate_blocked",
            "stage": self.stage,
            "chapter": self.chapter,
            "gate": self.payload,
        }


def _bible(project: Project) -> dict:
    return project.plot_bible if isinstance(project.plot_bible, dict) else {}


def _characters(bible: dict) -> list[dict]:
    agent = bible.get("outline_agent") if isinstance(bible.get("outline_agent"), dict) else {}
    top = [item for item in (bible.get("characters") or []) if isinstance(item, dict)]
    agent_cards = [
        item for item in (agent.get("characters") or []) if isinstance(item, dict)
    ]
    return top if len(top) >= len(agent_cards) else agent_cards


def _timeline(bible: dict) -> list[dict]:
    agent = bible.get("outline_agent") if isinstance(bible.get("outline_agent"), dict) else {}
    return [item for item in (agent.get("timeline") or []) if isinstance(item, dict)]


def evaluate_writing_gate(project: Project) -> dict:
    """跑一次确定性写作门禁；项目没有章纲时返回 skipped，不误拦。"""
    outline = [str(item) for item in (project.outline or [])]
    if not outline:
        return {
            "status": "skipped",
            "reason": "项目还没有章纲",
            "checks": {},
            "issues": [],
            "blocking": [],
            "warnings": [],
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
    bible = _bible(project)
    result = evaluate_gate(
        outline, _timeline(bible), _characters(bible),
        require_start_at_one=False,
    )
    payload = result.to_dict()
    payload["generated_at"] = datetime.now(timezone.utc).isoformat()
    return payload


def run_writing_gate(
    db,
    project: Project,
    *,
    stage: str,
    chapter: int | None = None,
    persist: bool = True,
) -> dict:
    """运行门禁；`stage=prewrite|watermark` 时写回 last_gate / last_watermark。"""
    payload = evaluate_writing_gate(project)
    payload["stage"] = stage
    payload["chapter"] = chapter
    if persist:
        bible = copy.deepcopy(_bible(project))
        qa = bible.get("outline_qa") if isinstance(bible.get("outline_qa"), dict) else {}
        qa["last_gate"] = payload
        if stage == "watermark":
            qa["last_watermark"] = payload
        bible["outline_qa"] = qa
        project.plot_bible = bible
        db.commit()
    return payload


def ensure_writing_gate(
    db,
    project: Project,
    *,
    stage: str = "prewrite",
    chapter: int | None = None,
) -> dict:
    """写作前门禁：block 时抛 `WritingGateBlocked`，其余原样返回报告。"""
    payload = run_writing_gate(
        db, project, stage=stage, chapter=chapter, persist=True)
    if payload.get("status") == "block":
        raise WritingGateBlocked(payload, stage=stage, chapter=chapter)
    return payload


def watermark_chapter(
    label: str | None,
    *,
    every: int = WATERMARK_EVERY,
) -> int | None:
    """标签区间跨过 10 的整数倍时返回该章号，否则 None。

    例：`第8–12章` → 10；`第10章` → 10；`第11章` → None。
    """
    span = chapter_labels.label_span(label)
    if not span:
        return None
    start, end = span
    first = ((start + every - 1) // every) * every
    return first if first <= end else None
