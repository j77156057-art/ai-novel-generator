"""一致性报告回传：done 负载必须带 `coherence`，否则界面永远看不到。

## 背景

一致性层（说话人 / 时间线 / 指代 / 伏笔 / 视角）的结果此前**只写进
`quality_json`**，三条生成路径的 done 负载都没回传它。前端因此一条都拿不到，
作者完全看不见这些检查——数据算了，但断在回传这一环。

## 被钉住的行为

  C1  续写流式 done 带 `coherence` 键（值可为 None，但键必须在）。
  C2  重生成流式 done 带 `coherence` 键。
  C3  同步生成响应带 `coherence` 键。
  C4  `coherence` 的值与 `quality_json.coherence` 同源（不是另算一份）。
  C5  关闭一致性层时值为 None，键仍在（前端据此区分「未检测」与「零问题」）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.db import Base  # noqa: E402


class _FakeProvider:
    """流式 + 非流式都能用的假 provider。"""

    def __init__(self, reply: str = "他推开门，屋里没有人。"):
        self.reply = reply

    def chat(self, system: str, user: str, constraints=None, **kwargs) -> str:
        return self.reply

    def stream_chat(self, system: str, user: str, constraints=None, stop_sequences=None):
        yield self.reply

    def summarize(self, text: str) -> str:
        return f"summary({len(text)})"

    def summarize_rollup(self, texts: list[str], level: str) -> str:
        return f"rollup({level}, {len(texts)})"


def _setup():
    """内存库 + 一个最小项目 + 一个填实的节点存档。

    时间线模式下节点缺 entry/exit 会 409（`needs_planning`），所以这里按
    `test_v23_stream_timeline` 的做法先落一份可用计划。
    """
    import app.models  # noqa: F401
    from app.generation.engine import _persist_timeline_state
    from app.generation.timeline import plan_timeline

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    session = Session()
    project = app.models.Project(
        title="一致性回传测试",
        target_length=30000,
        generation_length=3000,
        mode="quick",
        outline=["第1章：他推开门。"],
    )
    session.add(project)
    session.commit()
    session.refresh(project)

    state = plan_timeline(total_segments=10)
    state.nodes["n1"].title = "入职立足"
    state.nodes["n1"].entry_condition = "刚入职"
    state.nodes["n1"].exit_condition = "升至部门经理"
    state.nodes["n1"].emotion = "爽"
    state.nodes["n1"].segment_budget = 3
    _persist_timeline_state(session, project, state)
    session.refresh(project)
    return engine, Session, session, project


def _done_of(chunks: list[dict]) -> dict:
    done = [c for c in chunks if c.get("type") == "done"]
    assert done, "没有 done 事件"
    return done[-1]


# ---------------------------------------------------------------------------
# C1 / C4：续写流式
# ---------------------------------------------------------------------------


def test_stream_done_carries_coherence_key():
    from app.generation.engine import generate_next_segment_stream

    engine, Session, session, project = _setup()
    try:
        with patch("app.generation.engine._style_narrative", return_value=None):
            chunks = list(generate_next_segment_stream(
                session, project, novel_ids=None, provider=_FakeProvider()))
        done = _done_of(chunks)
        assert "coherence" in done, "done 必须带 coherence 键（值可为 None）"
    finally:
        session.close()
        engine.dispose()


def test_stream_coherence_matches_quality_json():
    """回传值必须与落库的 quality_json.coherence 同源，不能另算一份。"""
    from app.generation.engine import generate_next_segment_stream
    from app.models import Generation

    engine, Session, session, project = _setup()
    try:
        with patch("app.generation.engine._style_narrative", return_value=None):
            chunks = list(generate_next_segment_stream(
                session, project, novel_ids=None, provider=_FakeProvider()))
        done = _done_of(chunks)
        gen = session.query(Generation).filter(
            Generation.project_id == project.id).first()
        assert gen is not None
        import json

        quality = json.loads(gen.quality_json or "{}")
        assert done["coherence"] == quality.get("coherence")
    finally:
        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# C2：重生成流式
# ---------------------------------------------------------------------------


def test_regenerate_done_carries_coherence_key():
    from app.generation.engine import (
        generate_next_segment_stream,
        regenerate_segment_stream,
    )

    engine, Session, session, project = _setup()
    try:
        with patch("app.generation.engine._style_narrative", return_value=None):
            list(generate_next_segment_stream(
                session, project, novel_ids=None, provider=_FakeProvider()))
        session.close()

        session = Session()
        project = session.get(type(project), project.id)
        with patch("app.generation.engine._style_narrative", return_value=None):
            chunks = list(regenerate_segment_stream(
                session, project, segment_no=1, novel_ids=None,
                provider=_FakeProvider("他推开门，屋里还是没有人。")))
        done = _done_of(chunks)
        assert "coherence" in done, "重生成 done 也必须带 coherence 键"
    finally:
        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# C3：同步生成
# ---------------------------------------------------------------------------


def test_sync_generate_carries_coherence_key():
    from app.generation.engine import generate_next_segment

    engine, Session, session, project = _setup()
    try:
        with patch("app.generation.engine._style_narrative", return_value=None):
            result = generate_next_segment(
                session, project, novel_ids=None, provider=_FakeProvider())
        assert "coherence" in result, "同步生成响应必须带 coherence 键"
    finally:
        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# C5：关闭时值为 None，键仍在
# ---------------------------------------------------------------------------


def test_coherence_none_when_disabled():
    from app.config import settings
    from app.generation.engine import generate_next_segment

    engine, Session, session, project = _setup()
    original = settings.coherence_guard_mode
    try:
        settings.coherence_guard_mode = "off"
        with patch("app.generation.engine._style_narrative", return_value=None):
            result = generate_next_segment(
                session, project, novel_ids=None, provider=_FakeProvider())
        assert "coherence" in result
        assert result["coherence"] is None, "关闭时必须是 None，不是空 dict"
    finally:
        settings.coherence_guard_mode = original
        session.close()
        engine.dispose()
