# -*- coding: utf-8 -*-
"""自由/流程模式与 AI 接管。

三件事必须钉住：
1. 偏好存在 `session.overrides`（老会话零迁移），读取口径稳定；
2. AI 接管只代答**非关键项**：题材、字数、段数以及角色卡/确认始终留给用户；
3. 自由模式给问答 agent 的附加指令只在该模式出现，流程模式逐字节不变。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import wizard_flow as flow
from app.db import Base
from app.models import AssistantWizardSession, Project
from app.routers import assistant_wizard as wizard
from app.routers.assistant import AssistantQARequest, _qa_mode_block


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


def _ctx(**overrides) -> dict:
    base = {
        "novels": [],
        "overrides": {},
        "project_has_corpus": False,
        "project_corpus_ids": [],
        "needs_distill": False,
        "project_genre": None,
        "generation_length": 3000,
    }
    base.update(overrides)
    return base


# ── 偏好存取 ─────────────────────────────────────────────────────────


def test_prefs_roundtrip_in_session_overrides():
    session = SimpleNamespace(overrides={})
    assert wizard._assistant_prefs(session) == ("flow", False)

    wizard._apply_prefs(session, mode="free", auto_pilot=True)
    assert session.overrides == {"mode": "free", "auto_pilot": True}
    assert wizard._assistant_prefs(session) == ("free", True)

    # 只改一个字段时，另一个保持不变。
    wizard._apply_prefs(session, auto_pilot=False)
    assert wizard._assistant_prefs(session) == ("free", False)

    # 非法 pattern 不落库，避免前端拼错把模式写坏。
    wizard._apply_prefs(session, mode="wat")
    assert wizard._assistant_prefs(session)[0] == "free"


# ── 自动代答只跨非关键项 ─────────────────────────────────────────────


def test_fill_defaults_skips_key_steps_and_tail_gates():
    project = SimpleNamespace(title="测试书", genre=None)
    answers = {
        "branch": flow.KIND_ORIGINAL,
        "work_type": "serial",
        "corpus": [],
    }
    filled = wizard._fill_defaults(
        answers,
        _ctx(),
        project,
        "genre",
        stop_steps=wizard.AI_KEY_STEPS | wizard.AI_TAIL_STEPS,
    )

    assert filled, "非关键项应当被代答"
    # 关键项一个都不能代答。
    for key in ("genre", "length", "chapters"):
        assert key not in answers, f"{key} 是必须问用户的步骤，不能被默认值覆盖"
    # 代表性非关键项被补上。
    assert "pov" in answers
    assert answers.get("outline") is True


def test_auto_fill_endpoint_advances_to_next_key_step(db):
    project = Project(title="测试书", target_length=5000, mode="quick")
    db.add(project)
    db.commit()
    db.refresh(project)

    session = AssistantWizardSession(
        project_id=project.id,
        kind=flow.KIND_ORIGINAL,
        step_key="pov",
        answers={"branch": flow.KIND_ORIGINAL, "work_type": "serial", "corpus": []},
        history=["branch", "work_type", "corpus"],
        status="active",
        overrides={},
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    out = wizard.auto_fill(
        project.id, wizard.WizardAutoFillIn(auto_pilot=True), db,
    )

    assert out["session"]["auto_pilot"] is True
    assert out["session"]["mode"] == "flow"
    # 停在下一个关键问题（题材），而不是继续问写法/主角等。
    assert out["session"]["step_key"] in wizard.AI_KEY_STEPS
    assert out["session"]["answers"].get("pov"), "非关键项 pov 应已代答"
    assert out["session"]["answers"].get("length") in (None, ""), "字数必须留给用户"


def test_advance_auto_fills_after_corpus_and_stops_at_genre(db):
    project = Project(title="测试书", target_length=5000, mode="quick")
    db.add(project)
    db.commit()
    db.refresh(project)

    out = wizard.start(
        wizard.WizardStartIn(project_id=project.id, mode="flow"), db,
    )
    assert out["question"]["step"] == "branch"

    out = wizard.answer(
        project.id,
        wizard.WizardAnswerIn(
            step_key="branch", value=flow.KIND_ORIGINAL, auto_pilot=True,
        ),
        BackgroundTasks(),
        db,
    )
    assert out["question"]["step"] == "work_type"

    out = wizard.answer(
        project.id,
        wizard.WizardAnswerIn(step_key="work_type", value="serial"),
        BackgroundTasks(),
        db,
    )
    assert out["question"]["step"] == "corpus"

    # 答完语料后开启接管：distill 等非关键项应被代答，停在题材。
    out = wizard.answer(
        project.id,
        wizard.WizardAnswerIn(step_key="corpus", value=[], auto_pilot=True),
        BackgroundTasks(),
        db,
    )
    assert out["session"]["auto_pilot"] is True
    assert out["question"]["step"] == "genre"
    assert out["session"]["answers"].get("pov"), "pov 应已被 AI 代答"
    assert "length" not in out["session"]["answers"]


# ── 退出引导：释放会话锁 ─────────────────────────────────────────────


def test_abort_marks_session_and_unlocks_state(db):
    """退出只把会话标记 aborted：不写项目、可重复点、之后能重新开始。"""
    project = Project(title="退出测试", target_length=5000, mode="quick")
    db.add(project)
    db.commit()
    db.refresh(project)

    started = wizard.start(
        wizard.WizardStartIn(project_id=project.id, mode="flow"), db,
    )
    assert started["session"]["status"] == "active"

    out = wizard.abort(project.id, db)
    assert out["session"] is None
    assert out["question"] is None

    db.expire_all()
    row = (
        db.query(AssistantWizardSession)
        .filter(AssistantWizardSession.project_id == project.id)
        .one()
    )
    assert row.status == "aborted"

    # 幂等：两个标签页先后点「退出引导」时，后点的那个不该看到 409。
    again = wizard.abort(project.id, db)
    assert again["session"] is None

    # 退出不等于重启：重新开始时拿到的是一条新会话。
    restarted = wizard.start(
        wizard.WizardStartIn(project_id=project.id, mode="flow"), db,
    )
    assert restarted["session"]["status"] == "active"
    assert restarted["session"]["id"] != started["session"]["id"]


# ── 自由模式提示词 ───────────────────────────────────────────────────


def test_free_mode_block_only_in_free_mode():
    assert _qa_mode_block("flow", False) == ""
    assert _qa_mode_block("flow", True) == ""

    block = _qa_mode_block("free", False)
    assert "自由创作" in block
    assert "题材、目标字数、计划段数" in block
    assert "AI 接管已开启" not in block

    takeover = _qa_mode_block("free", True)
    assert "AI 接管已开启" in takeover


def test_qa_request_accepts_mode_fields():
    req = AssistantQARequest(
        project_id=1, query="帮我写本小说", mode="free", auto_pilot=True,
    )
    assert req.mode == "free"
    assert req.auto_pilot is True
