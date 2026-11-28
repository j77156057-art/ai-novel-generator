"""阶段卡：按产物聚合，替代前端固定进度条；steps 仍保持原样。"""
import os
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from app.db import Base  # noqa: E402
import app.models  # noqa: F401,E402
from app.agents.workflow import evaluate  # noqa: E402
from app.models import Generation, Project  # noqa: E402


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _stages(state):
    return {s["id"]: s for s in state["stages"]}


def test_stages_are_artifact_oriented_and_keep_steps(db):
    project = Project(
        title="阶段卡测试",
        premise="一个遗物整理师追查母亲旧案。",
        generation_length=3000,
        target_length=300000,
    )
    db.add(project)
    db.commit()

    state = evaluate(db, project)
    stages = _stages(state)

    assert [s["id"] for s in state["stages"]] == [
        "concept", "outline", "cards", "style", "body", "review",
    ]
    assert stages["concept"]["state"] == "done"
    assert stages["outline"]["state"] == "pending"
    # 没有章纲 → 正文阶段明确说明「先补规划」，不是空着。
    assert stages["body"]["state"] == "blocked"
    assert "章纲" in stages["body"]["reason"]
    # 自由生成 → 文风档案不适用。
    assert stages["style"]["state"] == "skipped"
    # 旧字段仍在：agent 工具与既有测试继续读 steps。
    assert state["steps"] and state["current_step"]
    # 没有算全局百分比，只有依赖。
    assert stages["body"]["requires"] == ["outline"]
    assert all("pct" not in s and "percent" not in s for s in state["stages"])


def test_stages_reflect_outline_body_and_contracts(db):
    project = Project(
        title="有章纲有正文",
        premise="旧案。",
        outline=["第1章 起", "第2章 承"],
        generation_length=3000,
        target_length=300000,
        plot_bible={
            "characters": [
                {"name": "许砚", "card": {"身份": {"性别": "男"}}},
                {"name": "罗建平"},
            ],
            "relationships": [{"a": "许砚", "b": "罗建平", "relation": "师徒"}],
        },
        plot_timeline={"planning": {"segment_contracts": {"1": {"node_id": "n1"}}}},
    )
    db.add(project)
    db.flush()
    db.add(Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章",
        text="正文" * 100,
    ))
    db.commit()

    stages = _stages(evaluate(db, project))
    assert stages["outline"]["state"] == "done"
    assert stages["outline"]["artifact"]["count"] == 2
    assert stages["cards"]["state"] == "done"
    assert stages["cards"]["artifact"]["count"] == 1
    assert stages["body"]["state"] == "done"
    assert stages["body"]["artifact"]["count"] == 1
    # 有正文、有契约 → 进入「还没做整段验收」，不是缺契约。
    assert stages["review"]["state"] == "pending"
    assert "整段验收" in stages["review"]["reason"]


def test_short_work_skips_outline_stage(db):
    project = Project(
        title="短篇", work_type="short", premise="一个短故事。",
        generation_length=3000, target_length=3000,
    )
    db.add(project)
    db.commit()
    stages = _stages(evaluate(db, project))
    assert stages["outline"]["state"] == "skipped"
    assert stages["body"]["requires"] == ["concept"]
