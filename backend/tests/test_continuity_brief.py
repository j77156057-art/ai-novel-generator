"""已写正文连续性简报：章纲/大纲规划前置事实与时间推进。"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.generation.continuity_brief import written_continuity_brief
from app.models import Generation, Project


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


def _project(db, texts):
    project = Project(
        title="测试项目", premise="医院押金", plot_bible={"characters": [{"name": "陈默"}]},
    )
    db.add(project)
    db.flush()
    for i, text in enumerate(texts, 1):
        db.add(Generation(
            project_id=project.id, segment_no=i,
            chapter_range=f"第{i}章", text=text,
        ))
    db.commit()
    db.refresh(project)
    return project


def test_brief_includes_facts_tail_and_time_instruction(db):
    project = _project(db, [
        "陈默把后门钥匙揣进兜里。",
        "晚上九点，陈默把八万押金交齐，余额只剩三百二。",
    ])
    brief = written_continuity_brief(db, project, before_chapter=3)
    assert "已写正文的连续性硬事实与时间推进" in brief
    assert "八万押金交齐" in brief
    assert "第2章" in brief
    assert "时间必须顺承最后一章结尾" in brief


def test_brief_is_empty_without_written_chapters(db):
    project = _project(db, [])
    assert written_continuity_brief(db, project, before_chapter=1) == ""


def test_brief_respects_before_chapter_and_max_chars(db):
    project = _project(db, [
        "陈默把后门钥匙揣进兜里。",
        "晚上九点，陈默把八万押金交齐，余额只剩三百二。",
    ])
    before = written_continuity_brief(db, project, before_chapter=2)
    assert "八万押金交齐" not in before
    long_tail = "陈默站在医院门口。" * 1000
    project2 = _project(db, [long_tail])
    brief = written_continuity_brief(db, project2, before_chapter=2, max_chars=400)
    assert len(brief) <= 400
    assert "时间必须顺承最后一章结尾" in brief


def test_full_outline_gets_written_brief_from_db(db):
    """真实大纲入口（经典分批路径）要把已写事实/时间带进提示词。"""
    import json

    from app.agents.author import generate_full_outline

    project = _project(db, ["晚上九点，陈默把八万押金交齐，余额只剩三百二。"])
    project.outline = []
    project.target_length = 9000
    project.generation_length = 3000
    project.genre = "都市"
    db.commit()

    class _Provider:
        def __init__(self):
            self.users = []

        def chat(self, system, user, **kwargs):
            self.users.append(user)
            payload = {
                "logline": "押金", "characters": [{"name": "陈默", "role": "主角"}],
                "events": [
                    {"chapter": i, "title": f"章{i}", "summary": "事件"} for i in (1, 2, 3)
                ],
                "timeline": [],
            }
            return json.dumps(payload, ensure_ascii=False)

    provider = _Provider()
    result = generate_full_outline(
        db, project, provider, chapters=3, state_first=False,
    )
    assert result["status"] == "generated"
    assert any(
        "已写正文最后一章结尾" in user and "八万押金交齐" in user
        for user in provider.users
    )
