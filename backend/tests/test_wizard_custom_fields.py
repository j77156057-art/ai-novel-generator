"""自定义问题字段扩展：白名单、渲染、落库分派。"""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app import wizard_actions as actions  # noqa: E402
from app import wizard_flow as flow  # noqa: E402
from app.db import Base  # noqa: E402
from app.models import AssistantWizardSession, Project  # noqa: E402
from app.routers import assistant_wizard as wizard_router  # noqa: E402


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


def _ctx_with_custom(field: str, question: str = "主角最怕什么？") -> dict:
    return {
        "overrides": {
            "custom": [{
                "key": "custom:1", "title": "补充问题", "label": question[:12],
                "question": question, "field": field, "after": "genre",
            }],
        },
    }


def test_custom_fields_whitelist():
    assert flow.CUSTOM_FIELDS == {
        "premise", "protagonist", "world", "power", "tone", "direction",
    }
    # 每个字段都有人话落点，渲染/回执不会把英文键摊给用户。
    for field in flow.CUSTOM_FIELDS:
        assert flow.CUSTOM_FIELD_LABELS.get(field)


def test_q_custom_uses_registered_field():
    for field in ("protagonist", "world", "direction"):
        q = flow._q_custom("custom:1", {}, _ctx_with_custom(field))
        assert q["card"]["field"] == field


def test_msg_custom_names_target_field():
    text = flow._msg_custom("custom:1", _ctx_with_custom("world"))
    assert "世界观约束" in text
    assert "premise" not in text


def test_insert_question_accepts_field_and_rejects_unknown(db):
    project = Project(title="自定义字段测试")
    db.add(project)
    db.commit()
    db.refresh(project)
    session = AssistantWizardSession(
        project_id=project.id, step_key="genre", answers={}, history=[],
        overrides={}, status="active",
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    actions.apply(
        db, project, session,
        {"action": "insert_question", "question": "主角最怕什么？", "field": "protagonist"},
        ctx={},
    )
    db.refresh(session)
    assert session.overrides["custom"][0]["field"] == "protagonist"

    with pytest.raises(ValueError, match="只能落到这些字段"):
        actions.apply(
            db, project, session,
            {"action": "insert_question", "question": "问点什么？", "field": "not_a_field"},
            ctx={},
        )


def test_commit_premise_appends_without_overwrite():
    project = SimpleNamespace(premise="用户已写的故事概要")
    answers = {"custom:1": "这是一个关于复仇的故事。"}
    ok = wizard_router._commit_custom_premise(
        project, answers, {"key": "custom:1", "field": "premise"}
    )
    assert ok is True
    assert "用户已写的故事概要" in project.premise
    assert "这是一个关于复仇的故事。" in project.premise


def test_commit_direction_writes_plot_bible():
    project = SimpleNamespace(plot_bible={"characters": []})
    answers = {"custom:1": "最终主角会与旧友反目。"}
    ok = wizard_router._commit_custom_direction(
        project, answers, {"key": "custom:1", "field": "direction"}
    )
    assert ok is True
    assert "最终主角会与旧友反目。" in project.plot_bible["direction"]
    # 原有键不被抹掉
    assert project.plot_bible["characters"] == []
