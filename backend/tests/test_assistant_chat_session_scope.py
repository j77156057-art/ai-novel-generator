"""助手「最近对话」按本机会话隔离。

背景：前端有「新建会话」，但后端取上文时只按项目取最近几轮——新会话会
继承旧会话的对话，旧会话里说错的话（如「章纲会被 409 拦」）会跨会话传染。
修复后：带 `chat_session_id` 时只取本会话消息；不带时保持原行为。

跑法：pytest tests/test_assistant_chat_session_scope.py -q
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.assistant_memory import _recent_dialog, prompt_block
from app.assistant_store import record_message
from app.db import Base
from app.models import Project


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


def _seed(db) -> Project:
    project = Project(
        title="会话隔离",
        genre="都市",
        style="默认",
        premise="只用来验证上下文隔离。",
        generation_length=3000,
        target_length=10000,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _two_sessions(db, project: Project) -> None:
    record_message(
        db, project.id, role="user", kind="plain",
        text="旧会话问题：章纲会被 409 拦吗？", chat_session_id="s-old",
    )
    record_message(
        db, project.id, role="assistant", kind="plain",
        text="旧会话回答：会被拦。", chat_session_id="s-old",
    )
    record_message(
        db, project.id, role="user", kind="plain",
        text="新会话问题：帮我改第 3 章章纲", chat_session_id="s-new",
    )
    record_message(
        db, project.id, role="assistant", kind="plain",
        text="新会话回答：卡已提好。", chat_session_id="s-new",
    )


def test_recent_dialog_scoped_by_chat_session(db):
    project = _seed(db)
    _two_sessions(db, project)

    scoped = _recent_dialog(db, project.id, chat_session_id="s-new")
    assert [text for _, text in scoped] == [
        "新会话问题：帮我改第 3 章章纲",
        "新会话回答：卡已提好。",
    ]

    # 不带会话 id：保持加字段前的行为（项目最近几轮都在）。
    legacy = _recent_dialog(db, project.id)
    assert len(legacy) == 4

    # 新会话还没有消息：从零开始，不继承任何旧会话。
    assert _recent_dialog(db, project.id, chat_session_id="s-fresh") == []


def test_prompt_block_does_not_leak_other_sessions(db):
    project = _seed(db)
    _two_sessions(db, project)

    block = prompt_block(db, project.id, query="继续", chat_session_id="s-new")
    assert "新会话问题" in block
    assert "旧会话问题" not in block
    assert "409" not in block


def test_messages_without_session_id_stay_visible_to_legacy_calls(db):
    """老消息（本列落地前写的）没有 chat_session_id：旧调用仍能读到。"""
    project = _seed(db)
    record_message(db, project.id, role="user", kind="plain", text="没有会话 id 的老问题")
    record_message(db, project.id, role="assistant", kind="plain", text="没有会话 id 的老回答")

    assert len(_recent_dialog(db, project.id)) == 2
    assert _recent_dialog(db, project.id, chat_session_id="s-new") == []
