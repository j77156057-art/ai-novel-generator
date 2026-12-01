"""流派方法包**自动调研**：触发条件、去重、只出草稿。

## 被钉住的行为

  A1  没有专属包 → 值得研究；有内置包命中 → 不研究。
  A2  库里已有该流派记录（任何状态）→ 不再重复研究。
  A3  自动研究只存 draft，不自动启用。
  A4  研究成功后写一条 `genre_pack_draft` 对话消息（供前端一键启用）。
  A5  研究失败不抛异常、不写消息，只记日志。
  A6  写正文后质量不达标才补一次；质量达标不补。
  A7  开关关掉时完全不触发。
"""

from __future__ import annotations

import json
import os
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.db import Base  # noqa: E402
from app.methods import auto, custom, research  # noqa: E402
from app.models import AssistantMessage, Generation, GenreMethodPack, Project  # noqa: E402

_BODY = "这一节写可执行的写法纪律，不写剧情。" * 6


def _pack(**overrides):
    pack = {
        "id": "farming",
        "title": "种田流",
        "match": ["种田", "种田流", "经营"],
        "families": ["history"],
        "moments": {"concept": ["核心循环"], "draft": ["写正文纪律"]},
        "sections": {"核心循环": _BODY, "写正文纪律": _BODY, "阶段目标": _BODY},
        "source_urls": ["https://example.com/a"],
    }
    pack.update(overrides)
    return pack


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


@pytest.fixture(autouse=True)
def _reset_state():
    """进程内去重集合是模块级的：每个用例前后都清空，避免互相污染。"""
    auto._INFLIGHT.clear()
    auto._FAILED.clear()
    yield
    auto._INFLIGHT.clear()
    auto._FAILED.clear()
    auto._SESSION_FACTORY = None


@pytest.fixture()
def project(db):
    row = Project(title="测试项目", genre="种田流")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@pytest.fixture()
def bg_session(db):
    """后台线程开库：复用同一个内存库（StaticPool 保证同一连接）。"""
    auto._SESSION_FACTORY = lambda: db
    return db


# ---------------------------------------------------------------------------
# A1 / A2：触发条件
# ---------------------------------------------------------------------------


def test_needs_research_when_no_pack(db):
    assert auto.needs_research(db, "种田流") is True


def test_builtin_pack_means_no_research(db):
    # 「规则怪谈」有内置包，关键词命中 → 不需要研究
    assert auto.has_dedicated_pack(db, "规则怪谈") is True
    assert auto.needs_research(db, "规则怪谈") is False


def test_empty_genre_never_researches(db):
    assert auto.needs_research(db, "") is False
    assert auto.needs_research(db, "   ") is False


def test_existing_record_blocks_research(db):
    custom.save(db, _pack(), status="draft")
    assert auto.needs_research(db, "种田流") is False


def test_existing_record_found_by_title(db):
    """模型给的 id 是合法 slug 时，pack_id 不是 custom_<hash>，按标题也要认出来。"""
    custom.save(db, _pack(id="farming"), status="draft")
    assert auto.needs_research(db, "种田流") is False


# ---------------------------------------------------------------------------
# A3 / A4 / A5：研究结果落地
# ---------------------------------------------------------------------------


def _fake_research(monkeypatch, *, ok=True):
    def _run(db, genre, **kwargs):
        if not ok:
            return {"ok": False, "error": "模型输出不合规", "warnings": []}
        return {"ok": True, "pack": research.validate_pack(_pack(), genre=genre),
                "warnings": []}

    monkeypatch.setattr(research, "research_genre_pack", _run)


def test_auto_research_saves_draft_only(db, project, bg_session, monkeypatch):
    _fake_research(monkeypatch)
    auto._run_research("种田流", project.id)
    row = custom.get(db, "farming")
    assert row is not None
    assert row.status == "draft"
    # 草稿不参与匹配
    assert custom.match_for(db, "种田流") == []


def test_auto_research_writes_draft_message(db, project, bg_session, monkeypatch):
    _fake_research(monkeypatch)
    auto._run_research("种田流", project.id)
    rows = db.query(AssistantMessage).filter(
        AssistantMessage.kind == "genre_pack_draft"
    ).all()
    assert len(rows) == 1
    assert rows[0].payload["pack_id"] == "farming"
    assert "种田流" in rows[0].text


def test_auto_research_failure_is_silent(db, project, bg_session, monkeypatch):
    _fake_research(monkeypatch, ok=False)
    auto._run_research("种田流", project.id)  # 不抛
    assert db.query(GenreMethodPack).count() == 0
    assert db.query(AssistantMessage).count() == 0
    assert "种田流" in auto._FAILED


def test_maybe_start_skips_when_disabled(db, project, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "genre_pack_auto_research", False)
    assert auto.maybe_start(db, project, "种田流") is False


def test_maybe_start_skips_when_pack_exists(db, project):
    custom.save(db, _pack(), status="active")
    assert auto.maybe_start(db, project, "种田流") is False


# ---------------------------------------------------------------------------
# A6：写后质量补一次
# ---------------------------------------------------------------------------


def _add_generation(db, project, segment_no, quality):
    row = Generation(
        project_id=project.id,
        segment_no=segment_no,
        text="正文",
        quality_json=json.dumps(quality, ensure_ascii=False),
    )
    db.add(row)
    db.commit()
    return row


def test_quality_failed_detects_passed_false(db, project):
    _add_generation(db, project, 1, {"passed": False})
    assert auto.quality_failed(db, [1]) is True


def test_quality_failed_detects_degenerate(db, project):
    _add_generation(db, project, 1, {"passed": True, "repetition": {"verdict": "degenerate"}})
    assert auto.quality_failed(db, [1]) is True


def test_quality_failed_false_when_ok(db, project):
    _add_generation(db, project, 1, {"passed": True, "repetition": {"verdict": "ok"}})
    assert auto.quality_failed(db, [1]) is False


def test_quality_failed_ignores_missing_rows(db, project):
    assert auto.quality_failed(db, [99]) is False


def test_maybe_start_after_quality_triggers(db, project, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "genre_pack_research_on_quality", True)
    _add_generation(db, project, 1, {"passed": False})
    started: list[str] = []
    monkeypatch.setattr(
        auto, "maybe_start",
        lambda db_, proj, genre, reason="genre": started.append(reason) or True,
    )
    assert auto.maybe_start_after_quality(db, project, [1]) is True
    assert started == ["quality"]


def test_maybe_start_after_quality_skips_when_ok(db, project, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "genre_pack_research_on_quality", True)
    _add_generation(db, project, 1, {"passed": True})
    assert auto.maybe_start_after_quality(db, project, [1]) is False


def test_maybe_start_after_quality_respects_switch(db, project, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "genre_pack_research_on_quality", False)
    _add_generation(db, project, 1, {"passed": False})
    assert auto.maybe_start_after_quality(db, project, [1]) is False
