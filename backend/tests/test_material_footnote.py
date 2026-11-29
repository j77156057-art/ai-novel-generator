# -*- coding: utf-8 -*-
"""章节素材脚注：本章真正注入的素材要能追溯（标题 / 年份 / 来源链接）。

## 背景

素材包此前只把 `use_count` +1，正文落库后**没有任何记录**说明「这段参考了
哪几条素材」。作者想核对「这个拆迁流程是从哪来的」时无从查起。

## 被钉住的行为

  F1  直注路径：`hook.collect(used_ids=...)` 收集真正拼进 prompt 的素材 id。
  F2  工具轮路径：按渲染文本里的 `[#id]` 认回条目，不把目录块算成使用。
  F3  兜底路径：目录模式下直注 Top-N 时同样收集 id。
  F4  `store.footnote_rows` 只取可追溯字段，不复制摘要正文。
  F5  `_materials_snapshot` 无 id 时返回 None（与历史行同形）。
  F6  `_to_generation_out` 带 `materials` 键；NULL / 坏 JSON → 空数组。
  F7  重生成 / 手改正文 / 手写提交 / 提案改正文会清空脚注（正文已不是那一版）。
  F8  流式 done 带 `materials` 键（界面靠它即时显示，不必再拉一次列表）。
  F9  端到端：注入素材后，done 与落库都带脚注。
  F10 回滚正文时脚注一起退回（快照记 `before_materials_json`）。
"""

from __future__ import annotations

import json
import pathlib
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.db import Base  # noqa: E402
from app.materials import hook, store, tool  # noqa: E402
from app.materials.settings import MaterialSettings  # noqa: E402
from app.models import Generation, Project  # noqa: E402


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _project(db) -> Project:
    project = Project(
        title="脚注测试",
        genre="都市",
        premise="老城区改造。",
        outline=[f"第{i}章：第 {i} 章的拆迁与谈判。" for i in range(1, 4)],
        target_length=100000,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _seed(db, project: Project) -> list[int]:
    rows = store.add_many(
        db,
        project.id,
        [
            {
                "title": "拆迁谈判流程",
                "summary": "评估、公示、签约。",
                "use_case": "第 1 章 拆迁",
                "url": "https://example.com/a",
                "provider": "tavily",
                "category": "制度流程",
                "published_year": 2023,
            },
            {
                "title": "旧城改造补偿标准",
                "summary": "按面积与年限折算。",
                "use_case": "第 1 章 谈判",
                "url": "https://example.com/b",
                "provider": "brave",
                "category": "制度流程",
                "published_year": 2021,
            },
        ],
        status="usable",
    )
    return [r.id for r in rows]


# ---------------------------------------------------------------------------
# F1 / F3：直注与兜底都收集 id
# ---------------------------------------------------------------------------


def test_collect_reports_direct_injection_ids(db, monkeypatch):
    project = _project(db)
    ids = _seed(db, project)
    monkeypatch.setattr(store, "mark_used", lambda *a, **k: 1)

    used: list[int] = []
    blocks = hook.collect(
        db, project, 1,
        allow_tool_round=False,
        settings=MaterialSettings(auto_research=False, toc_threshold=999),
        used_ids=used,
    )
    assert any("拆迁谈判流程" in b for b in blocks)
    assert used, "直注路径必须回报真正拼进 prompt 的素材 id"
    assert set(used) <= set(ids)


def test_collect_reports_tool_round_ids(db, monkeypatch):
    """工具轮：只认渲染文本里的 `[#id]`，目录块不算使用。"""
    project = _project(db)
    ids = _seed(db, project)
    monkeypatch.setattr(store, "mark_used", lambda *a, **k: 1)

    rendered = f"[#{ids[0]}][2023][制度流程] 拆迁谈判流程\n  评估、公示、签约。"
    monkeypatch.setattr(tool, "gather_pack_blocks", lambda *a, **k: [rendered])

    used: list[int] = []
    blocks = hook.collect(
        db, project, 1,
        provider=object(), allow_tool_round=True,
        settings=MaterialSettings(auto_research=False, toc_threshold=0),
        used_ids=used,
    )
    assert any("拆迁谈判流程" in b for b in blocks)
    assert used == [ids[0]]


def test_collect_reports_fallback_ids(db, monkeypatch):
    """目录模式工具轮空手 → 直注 Top-N，同样要收集 id。"""
    project = _project(db)
    ids = _seed(db, project)
    monkeypatch.setattr(store, "mark_used", lambda *a, **k: 1)
    monkeypatch.setattr(tool, "gather_pack_blocks", lambda *a, **k: [])

    used: list[int] = []
    hook.collect(
        db, project, 1,
        provider=object(), allow_tool_round=True,
        settings=MaterialSettings(auto_research=False, toc_threshold=0),
        used_ids=used,
    )
    assert used, "兜底直注也必须回报素材 id"
    assert set(used) <= set(ids)


def test_collect_without_used_ids_is_unchanged(db, monkeypatch):
    """不传 `used_ids` 时行为与改动前一致（不报错、块内容不变）。"""
    project = _project(db)
    _seed(db, project)
    monkeypatch.setattr(store, "mark_used", lambda *a, **k: 1)

    blocks = hook.collect(
        db, project, 1,
        allow_tool_round=False,
        settings=MaterialSettings(auto_research=False, toc_threshold=999),
    )
    assert any("拆迁谈判流程" in b for b in blocks)


# ---------------------------------------------------------------------------
# F4：脚注快照字段
# ---------------------------------------------------------------------------


def test_footnote_rows_snapshot_fields(db):
    project = _project(db)
    ids = _seed(db, project)
    rows = store.footnote_rows(db, project.id, ids)
    assert [r["id"] for r in rows] == ids
    first = rows[0]
    assert first["title"] == "拆迁谈判流程"
    assert first["published_year"] == 2023
    assert first["url"] == "https://example.com/a"
    assert first["provider"] == "tavily"
    assert first["category"] == "制度流程"
    # 摘要只留够就地核对，不复制原文摘录（脚注不是第二份素材库）。
    assert first["summary"] == "评估、公示、签约。"
    assert "snippet" not in first


def test_footnote_summary_is_truncated(db):
    """摘要超长时截断到 `FOOTNOTE_SUMMARY_CHARS`，不让脚注变成第二份素材库。"""
    project = _project(db)
    long_summary = "甲" * 500
    rows = store.add_many(
        db, project.id,
        [{"title": "超长摘要素材", "summary": long_summary, "use_case": "第 1 章"}],
        status="usable",
    )
    foot = store.footnote_rows(db, project.id, [rows[0].id])[0]
    assert len(foot["summary"]) == store.FOOTNOTE_SUMMARY_CHARS
    assert foot["summary"].endswith("…")


def test_footnote_summary_falls_back_to_snippet(db):
    """没有 summary 时退回 snippet：脚注要能说清这条素材是什么。"""
    project = _project(db)
    rows = store.add_many(
        db, project.id,
        [{"title": "只有摘录", "snippet": "原文摘录内容", "use_case": "第 1 章"}],
        status="usable",
    )
    foot = store.footnote_rows(db, project.id, [rows[0].id])[0]
    assert foot["summary"] == "原文摘录内容"


def test_footnote_rows_skips_unknown_ids(db):
    project = _project(db)
    ids = _seed(db, project)
    rows = store.footnote_rows(db, project.id, [ids[0], 999999])
    assert [r["id"] for r in rows] == [ids[0]]


# ---------------------------------------------------------------------------
# F5：快照为空
# ---------------------------------------------------------------------------


def test_materials_snapshot_none_without_ids(db):
    from app.generation.engine import _materials_snapshot

    project = _project(db)
    assert _materials_snapshot(db, project, []) is None
    assert _materials_snapshot(db, project, None) is None


def test_materials_snapshot_serializes_rows(db):
    from app.generation.engine import _materials_snapshot

    project = _project(db)
    ids = _seed(db, project)
    raw = _materials_snapshot(db, project, ids)
    assert raw
    data = json.loads(raw)
    assert [d["id"] for d in data] == ids


# ---------------------------------------------------------------------------
# F6：出参带 materials
# ---------------------------------------------------------------------------


def test_generation_out_carries_materials(db):
    from app.routers.generation import _to_generation_out

    project = _project(db)
    ids = _seed(db, project)
    gen = Generation(
        project_id=project.id,
        segment_no=1,
        chapter_range="第1章",
        text="正文",
        summary={"text": "摘要"},
        materials_json=json.dumps(
            [{"id": ids[0], "title": "拆迁谈判流程", "published_year": 2023,
              "url": "https://example.com/a", "provider": "tavily",
              "category": "制度流程"}],
            ensure_ascii=False,
        ),
    )
    db.add(gen)
    db.commit()
    db.refresh(gen)

    out = _to_generation_out(gen)
    assert out["materials"] and out["materials"][0]["title"] == "拆迁谈判流程"


def test_generation_out_materials_empty_for_null_and_bad_json(db):
    from app.routers.generation import _to_generation_out

    project = _project(db)
    for raw in (None, "not-json", '{"a": 1}'):
        gen = Generation(
            project_id=project.id,
            segment_no=1,
            chapter_range="第1章",
            text="正文",
            summary={"text": "摘要"},
            materials_json=raw,
        )
        db.add(gen)
        db.commit()
        db.refresh(gen)
        assert _to_generation_out(gen)["materials"] == []
        db.delete(gen)
        db.commit()


# ---------------------------------------------------------------------------
# F7：正文变了，脚注必须跟着清
# ---------------------------------------------------------------------------


def test_manual_edit_clears_materials(db):
    from app.routers.generation import UpdateGenerationTextBody, update_generation_text

    project = _project(db)
    ids = _seed(db, project)
    gen = Generation(
        project_id=project.id,
        segment_no=1,
        chapter_range="第1章",
        text="旧正文",
        summary={"text": "摘要"},
        materials_json=json.dumps([{"id": ids[0], "title": "拆迁谈判流程"}]),
    )
    db.add(gen)
    db.commit()
    db.refresh(gen)

    update_generation_text(
        project.id, gen.id, UpdateGenerationTextBody(text="新正文"), db=db
    )
    db.refresh(gen)
    assert gen.materials_json is None, "手改正文后脚注必须清空"


def test_regenerate_clears_materials(db):
    """重生成不注入素材包：脚注随正文一起清空，不留上一版的清单。"""
    from app.generation.engine import regenerate_segment_stream

    project = _project(db)
    ids = _seed(db, project)
    gen = Generation(
        project_id=project.id,
        segment_no=1,
        chapter_range="第1章",
        text="旧正文，他推开门。",
        summary={"text": "摘要"},
        materials_json=json.dumps([{"id": ids[0], "title": "拆迁谈判流程"}]),
    )
    db.add(gen)
    db.commit()
    db.refresh(gen)

    class _FakeProvider:
        def chat(self, system, user, constraints=None, **kwargs):
            return "他推开门，屋里没有人。"

        def stream_chat(self, system, user, constraints=None, stop_sequences=None):
            yield "他推开门，屋里没有人。"

        def summarize(self, text):
            return f"summary({len(text)})"

        def summarize_rollup(self, texts, level):
            return f"rollup({level}, {len(texts)})"

    from unittest.mock import patch

    with patch("app.generation.engine._style_narrative", return_value=None):
        list(regenerate_segment_stream(
            db, project, segment_no=1, novel_ids=None, provider=_FakeProvider()))
    db.refresh(gen)
    assert gen.materials_json is None, "重生成后脚注必须清空"


# ---------------------------------------------------------------------------
# F8：流式 done 带 materials 键（界面靠它即时显示，不必再拉一次列表）
# ---------------------------------------------------------------------------


def test_stream_done_carries_materials_key():
    from unittest.mock import patch

    from app.generation.engine import (
        _persist_timeline_state,
        generate_next_segment_stream,
    )
    from app.generation.timeline import plan_timeline

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    session = Session()
    project = Project(
        title="脚注流式测试",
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

    class _FakeProvider:
        def chat(self, system, user, constraints=None, **kwargs):
            return "他推开门，屋里没有人。"

        def stream_chat(self, system, user, constraints=None, stop_sequences=None):
            yield "他推开门，屋里没有人。"

        def summarize(self, text):
            return f"summary({len(text)})"

        def summarize_rollup(self, texts, level):
            return f"rollup({level}, {len(texts)})"

    try:
        with patch("app.generation.engine._style_narrative", return_value=None):
            chunks = list(generate_next_segment_stream(
                session, project, novel_ids=None, provider=_FakeProvider()))
        done = [c for c in chunks if c.get("type") == "done"][-1]
        assert "materials" in done, "done 必须带 materials 键（值可为空数组）"
        assert done["materials"] == []
    finally:
        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# F9：端到端——注入素材后，done 与落库都带脚注
# ---------------------------------------------------------------------------


def test_stream_injected_material_lands_in_footnote():
    """注入素材 → done.materials 与 generations.materials_json 同源。"""
    from unittest.mock import patch

    from app.generation.engine import (
        _persist_timeline_state,
        generate_next_segment_stream,
    )
    from app.generation.timeline import plan_timeline
    from app.materials import pack

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    session = Session()
    project = Project(
        title="脚注端到端",
        target_length=30000,
        generation_length=3000,
        mode="quick",
        outline=["第1章：他推开门。"],
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    ids = _seed(session, project)
    state = plan_timeline(total_segments=10)
    state.nodes["n1"].title = "入职立足"
    state.nodes["n1"].entry_condition = "刚入职"
    state.nodes["n1"].exit_condition = "升至部门经理"
    state.nodes["n1"].emotion = "爽"
    state.nodes["n1"].segment_budget = 3
    _persist_timeline_state(session, project, state)
    session.refresh(project)

    class _FakeProvider:
        def chat(self, system, user, constraints=None, **kwargs):
            return "他推开门，屋里没有人。"

        def stream_chat(self, system, user, constraints=None, stop_sequences=None):
            yield "他推开门，屋里没有人。"

        def summarize(self, text):
            return f"summary({len(text)})"

        def summarize_rollup(self, texts, level):
            return f"rollup({level}, {len(texts)})"

    block = f"【本书素材包 · 已标注年份与适用处】\n[#{ids[0]}][2023][制度流程] 拆迁谈判流程"
    try:
        with patch("app.generation.engine._style_narrative", return_value=None), \
                patch.object(pack, "build_block", return_value=(block, [ids[0]])), \
                patch.object(pack, "needs_tool_round", return_value=False), \
                patch("app.materials.store.mark_used", return_value=1):
            chunks = list(generate_next_segment_stream(
                session, project, novel_ids=None, provider=_FakeProvider()))
        done = [c for c in chunks if c.get("type") == "done"][-1]
        assert [m["id"] for m in done["materials"]] == [ids[0]]
        assert done["materials"][0]["title"] == "拆迁谈判流程"
        assert done["materials"][0]["url"] == "https://example.com/a"

        gen = session.query(Generation).filter(
            Generation.project_id == project.id).first()
        assert gen is not None and gen.materials_json
        stored = json.loads(gen.materials_json)
        assert [m["id"] for m in stored] == [ids[0]]
    finally:
        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# F10：回滚正文时脚注一起退回
# ---------------------------------------------------------------------------


def test_rollback_restores_materials(db):
    """正文回滚必须连脚注一起退：否则界面显示「这段参考了重写版那批素材」。"""
    from app.agents.dialog.rollback import rollback_snapshot
    from app.agents.dialog.snapshot import begin_snapshot, finalize_snapshot

    project = _project(db)
    ids = _seed(db, project)
    old_footnote = json.dumps(
        [{"id": ids[0], "title": "拆迁谈判流程", "published_year": 2023,
          "url": "https://example.com/a", "provider": "tavily",
          "category": "制度流程", "summary": "评估、公示、签约。"}],
        ensure_ascii=False,
    )
    gen = Generation(
        project_id=project.id,
        segment_no=1,
        chapter_range="第1章",
        text="旧正文，他推开门。",
        summary={"text": "旧摘要"},
        materials_json=old_footnote,
    )
    db.add(gen)
    db.commit()
    db.refresh(gen)

    snap = begin_snapshot(db, project, gen, instruction="改一下")
    finalize_snapshot(
        db,
        snapshot_id=snap.id,
        generation_id=gen.id,
        segment_no=1,
        expected_before="旧正文，他推开门。",
        new_text="新正文，屋里没有人。",
        new_summary={"text": "新摘要"},
        materials_json=None,
    )
    db.commit()
    db.refresh(gen)
    assert gen.materials_json is None, "重写后脚注应清空"

    rollback_snapshot(db, project, snap.id, mode="text_only")
    db.refresh(gen)
    assert gen.text == "旧正文，他推开门。"
    assert gen.materials_json == old_footnote, "回滚必须把脚注一起退回去"
