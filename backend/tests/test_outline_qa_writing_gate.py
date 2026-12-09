# -*- coding: utf-8 -*-
"""M5 写作接入：写作前门禁与每 10 章水位检查。"""
from __future__ import annotations

import json
import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.generation import engine as engine_module  # noqa: E402
from app.generation.engine import generate_loop  # noqa: E402
from app.generation.writing_gate import (  # noqa: E402
    WritingGateBlocked,
    ensure_writing_gate,
    run_writing_gate,
    watermark_chapter,
)
from app.models import Project  # noqa: E402

Base.metadata.create_all(bind=engine)

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "outline_qa" / "project50_expanded_1000.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))
OUTLINE = DATA["outline"][:10]
CHARACTERS = DATA["characters"][:1]
TIMELINE = [
    {"chapter": i, "in_story_time": f"第{i}天", "event": f"事件{i}"}
    for i in range(1, 11)
]


def _seed(db, *, outline: list[str] | None = None) -> Project:
    project = Project(title="写作门禁测试")
    project.outline = list(OUTLINE if outline is None else outline)
    project.plot_bible = {
        "characters": CHARACTERS,
        "outline_agent": {"timeline": TIMELINE},
    }
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_prewrite_gate_persists_last_gate():
    db = SessionLocal()
    project = _seed(db)
    payload = run_writing_gate(db, project, stage="prewrite")
    assert payload["status"] == "pass"
    db.expire_all()
    current = db.get(Project, project.id)
    last_gate = current.plot_bible["outline_qa"]["last_gate"]
    assert last_gate["status"] == "pass"
    assert last_gate["stage"] == "prewrite"
    assert last_gate["checks"]["chapters"]["total"] == 10
    db.close()


def test_prewrite_gate_blocks_non_sequential_outline():
    db = SessionLocal()
    project = _seed(db, outline=["第1章《起》：事件一", "第3章《跳》：事件三"])
    with pytest.raises(WritingGateBlocked) as exc:
        ensure_writing_gate(db, project, stage="prewrite")
    payload = exc.value.to_dict()
    assert payload["error"] == "writing_gate_blocked"
    assert payload["stage"] == "prewrite"
    assert "章号不是 1..N 连续" in payload["gate"]["blocking"]
    db.close()


def test_watermark_chapter_boundaries():
    assert watermark_chapter("第10章") == 10
    assert watermark_chapter("第8–12章") == 10
    assert watermark_chapter("第11章") is None
    assert watermark_chapter("第19–21章") == 20
    assert watermark_chapter(None) is None


def test_watermark_persists_last_watermark():
    db = SessionLocal()
    project = _seed(db)
    payload = run_writing_gate(db, project, stage="watermark", chapter=10)
    assert payload["status"] == "pass"
    db.expire_all()
    current = db.get(Project, project.id)
    qa = current.plot_bible["outline_qa"]
    assert qa["last_watermark"]["stage"] == "watermark"
    assert qa["last_watermark"]["chapter"] == 10
    assert qa["last_gate"]["chapter"] == 10
    db.close()


def test_no_outline_skips_without_blocking():
    db = SessionLocal()
    project = _seed(db, outline=[])
    payload = ensure_writing_gate(db, project, stage="prewrite")
    assert payload["status"] == "skipped"
    assert payload["reason"] == "项目还没有章纲"
    db.close()


def test_prewrite_gate_allows_partial_outline_starting_later():
    db = SessionLocal()
    project = _seed(db, outline=[
        "第43章《夜单》：陈默在雨夜送单，巷口摔了一跤，看见路人头顶的数字。",
        "第44章《旧巷》：陈默回到巷口，发现墙上的旧伞不见了，只剩一圈水印。",
    ])
    payload = run_writing_gate(db, project, stage="prewrite")
    assert payload["status"] == "pass"
    assert payload["checks"]["chapters"]["sequential"] is True
    assert payload["checks"]["chapters"]["start_at_one"] is False
    db.close()


def test_generate_loop_runs_prewrite_and_watermark(monkeypatch):
    db = SessionLocal()
    project = _seed(db)
    calls: list[str] = []

    def fake_generate(db_, project_, *args, **kwargs):
        calls.append(str(kwargs.get("chapter_range")))
        return {
            "segment_no": 1,
            "summary": "第10章摘要",
            "system_prompt": "system",
            "constraints": [],
        }

    monkeypatch.setattr(engine_module, "generate_next_segment", fake_generate)
    results = generate_loop(
        db, project, segments=1, chapter_labels=["第10章"])
    assert calls == ["第10章"]
    assert results[0]["watermark"]["status"] == "pass"
    assert results[0]["watermark"]["chapter"] == 10
    db.expire_all()
    current = db.get(Project, project.id)
    qa = current.plot_bible["outline_qa"]
    assert qa["last_gate"]["stage"] == "watermark"
    assert qa["last_gate"]["chapter"] == 10
    assert qa["last_watermark"]["chapter"] == 10
    db.close()


def test_generate_loop_blocks_before_calling_engine(monkeypatch):
    db = SessionLocal()
    project = _seed(db, outline=["第1章《起》：事件一", "第3章《跳》：事件三"])
    calls: list[str] = []

    def fake_generate(*args, **kwargs):
        calls.append("called")
        return {}

    monkeypatch.setattr(engine_module, "generate_next_segment", fake_generate)
    with pytest.raises(WritingGateBlocked):
        generate_loop(db, project, segments=1, chapter_labels=["第1章"])
    assert calls == []
    db.close()
