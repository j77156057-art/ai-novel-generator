# -*- coding: utf-8 -*-
"""去 AI 味 · 记忆进主链（A12）：`_deslop_lessons` → `_prompt(lessons=...)`。

跑法：pytest tests/test_deslop_lessons.py -q
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import Base
from app.generation import deslop_guard as guard
from app.generation import engine
from app.models import AIFlavorMemory, Project

ORIGINAL = "陈默盯着屏幕，没说话。\n他掏出手机：三点整。"
LESSON = "把「仿佛」换成具体动作，别用机械比喻。"


@pytest.fixture
def db():
    engine_ = create_engine("sqlite://", poolclass=StaticPool,
                            connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine_)
    factory = sessionmaker(engine_)
    with factory() as session:
        session.add(Project(id=1, title="夜渡", plot_bible={}))
        session.commit()
        yield session
    engine_.dispose()


def _remember(db, *, solution=LESSON, flagged=False, active=True, scope="project"):
    row = AIFlavorMemory(
        scope=scope, project_id=1 if scope == "project" else None,
        issue_key="仿佛-机械比喻", summary="机械比喻太多", solution=solution,
        severity="high", active=active, hit_count=3, flagged_ineffective=flagged,
    )
    db.add(row)
    db.commit()
    return row


# ── 无记忆 → 逐字节不变（回归基线） ────────────────────────────────────────


def test_no_memory_returns_empty_block(db):
    assert engine._deslop_lessons(db, db.get(Project, 1)) == ""


def test_prompt_without_lessons_is_byte_identical():
    flagged = guard.flagged_sentences(ORIGINAL)
    plain = guard._prompt(ORIGINAL, flagged, 1, 6)
    with_empty = guard._prompt(ORIGINAL, flagged, 1, 6, lessons="")
    blank = guard._prompt(ORIGINAL, flagged, 1, 6, lessons="   ")
    assert with_empty == plain == blank
    assert "上一轮没改动的教训" not in plain[1]


# ── 有记忆 → 进 prompt ────────────────────────────────────────────────────


def test_memory_renders_into_the_rewrite_prompt(db):
    _remember(db)
    block = engine._deslop_lessons(db, db.get(Project, 1))
    assert LESSON in block
    flagged = guard.flagged_sentences(ORIGINAL)
    system, user = guard._prompt(ORIGINAL, flagged, 1, 6, lessons=block)
    assert "【上一轮没改动的教训】" in user
    assert LESSON in user
    # 注入位置是 user 末尾（system 不变）
    assert system == guard._prompt(ORIGINAL, flagged, 1, 6)[0]
    assert user.index("【原文】") < user.index("【上一轮没改动的教训】")


def test_flagged_ineffective_memories_do_not_reach_the_prompt(db):
    _remember(db, solution="这条已经证明没用：把破折号删掉", flagged=True)
    assert engine._deslop_lessons(db, db.get(Project, 1)) == ""


def test_inactive_memories_do_not_reach_the_prompt(db):
    _remember(db, active=False)
    assert engine._deslop_lessons(db, db.get(Project, 1)) == ""


def test_rewrite_once_sends_the_lesson_to_the_provider(db):
    _remember(db)
    block = engine._deslop_lessons(db, db.get(Project, 1))
    seen: list[str] = []

    class _P:
        def variant(self, **k):
            return self

        def chat(self, system, user, **kwargs):
            seen.append(user)
            return ORIGINAL.replace("盯着", "看着")

    report = guard.build_report(ORIGINAL)
    guard.deslop_rewrite_once(_P(), ORIGINAL, report["flagged"], max_chars=3000,
                              lessons=block)
    assert seen and LESSON in seen[0]


# ── 异常隔离 ──────────────────────────────────────────────────────────────


def test_load_failure_returns_empty_and_never_breaks_the_guard(db, monkeypatch):
    from app.agents import ai_flavor_memory

    def boom(*a, **k):
        raise RuntimeError("记忆库坏了")

    monkeypatch.setattr(ai_flavor_memory, "load_memories", boom)
    project = db.get(Project, 1)
    assert engine._deslop_lessons(db, project) == ""

    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "report")
    text, info = engine._deslop_guard(
        db, simple_project(), None, ORIGINAL, max_chars=3000, chapter=1)
    assert text == ORIGINAL
    assert info is not None and info["stop_reason"] == "report_only"


def simple_project():
    """`_deslop_guard` 在 report 模式下只读 `plot_bible` 与 `id`。"""
    return SimpleNamespace(id=1, plot_bible={}, reference_novel_ids=None)
