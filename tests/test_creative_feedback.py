"""作者反馈账本的持久化、校验与提示词注入契约。"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.creative_feedback import text_version
from app.assistant_memory import prompt_block
from app.models import AgentRun, AssistantMessage, Generation, Project
from app.routers.assistant_feedback import (
    CreativeFeedbackRequest,
    list_creative_feedback,
    record_creative_feedback,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def project(db):
    project = Project(title="反馈账本", target_length=5000, mode="quick")
    db.add(project)
    db.commit()
    return project


def test_feedback_is_idempotent_and_updates_latest_author_signal(db, project):
    generation = Generation(project_id=project.id, segment_no=3, text="雨停在客栈门外。")
    run = AgentRun(project_id=project.id, role="assistant", status="success", request_hash="r" * 64)
    db.add_all([generation, run])
    db.commit()

    first = record_creative_feedback(
        CreativeFeedbackRequest(
            project_id=project.id,
            target_key="segment:3",
            feedback="revise",
            instruction="结尾再克制一点",
            target_excerpt="雨停在客栈门外。",
            segment_no=3,
            agent_run_id=run.id,
        ), db,
    )
    second = record_creative_feedback(
        CreativeFeedbackRequest(
            project_id=project.id,
            target_key="segment:3",
            feedback="accepted",
            segment_no=3,
            agent_run_id=run.id,
        ), db,
    )
    rows = db.query(AssistantMessage).filter_by(kind="creative_feedback").all()
    assert first["feedback"]["id"] == second["feedback"]["id"]
    assert len(rows) == 1
    assert second["feedback"]["feedback"] == "accepted"

    listed = list_creative_feedback(project.id, None, 100, db)
    assert listed["count"] == 1
    assert listed["items"][0]["target_key"] == "segment:3"


def test_feedback_enters_future_assistant_prompt(db, project):
    db.add(AssistantMessage(
        project_id=project.id,
        role="user",
        kind="creative_feedback",
        text="按此调整",
        payload={
            "target_key": "segment:3",
            "target_kind": "generation",
            "feedback": "revise",
            "instruction": "不要替主角解释动机",
            "target_excerpt": "他终于明白了一切。",
        },
    ))
    db.commit()
    block = prompt_block(db, project.id, query="接着写", chat_session_id="new")
    assert "作者对具体创作结果的反馈记录" in block
    assert "不要替主角解释动机" in block


def test_feedback_rejects_foreign_generation(db, project):
    foreign = Project(title="另一部", target_length=1000, mode="quick")
    db.add(foreign)
    db.commit()
    generation = Generation(project_id=foreign.id, segment_no=1, text="别的正文")
    db.add(generation)
    db.commit()
    with pytest.raises(HTTPException) as error:
        record_creative_feedback(
            CreativeFeedbackRequest(
                project_id=project.id,
                target_key="segment:1",
                feedback="accepted",
                segment_no=1,
            ), db,
        )
    assert error.value.status_code == 404


@pytest.fixture
def client(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.db import get_db
    from app.routers import assistant_feedback

    app = FastAPI()
    app.include_router(assistant_feedback.router)
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


URL = "/api/assistant/creative-feedback"


def test_explicit_preference_reaches_writer_edit_and_revoke(db, project, client):
    from app.generation import engine
    from app.assistant_store import list_messages
    from app.routers.generation import _to_generation_out

    class Offline:
        def chat(self, *args, **kwargs):
            raise AssertionError("不应调用模型")

    project.reference_novel_ids = []
    gen = Generation(project_id=project.id, segment_no=1, text="只是一场雨。")
    db.add(gen)
    db.commit()
    version = _to_generation_out(gen, preview=2)["text_version"]
    key = f"generation:{gen.id}:{version}"
    data = dict(project_id=project.id, target_key=key, feedback="revise",
                target_excerpt="非真实摘录", instruction="这次别写铃声", expected_revision=0)
    result = client.post(URL, json=data)
    assert result.status_code == 200
    item = result.json()["feedback"]
    assert item["target_excerpt"] == gen.text and item["segment_no"] == 1
    assert not list_messages(db, project.id)
    assert client.post(URL, json=data).json()["feedback"] == item
    assert client.post(URL, json={**data, "feedback": "accepted"}).status_code == 409

    def prompts():
        return (prompt_block(db, project.id, query="继续"),
                engine._prepare_generation(db, project, provider=Offline()).user,
                engine._build_generation_prompts(db, project, before_segment=1,
                                                 provider=Offline(), rewrite_before_chars=6)[1])

    chat, *writing = prompts()
    assert "这次别写铃声" in chat
    assert all("这次别写铃声" not in p for p in writing)
    path = f"{URL}/{item['id']}/preference"
    body = dict(project_id=project.id, expected_revision=1, preference="以动作表达紧张")
    assert client.patch(path, json=body).status_code == 200
    assert all("以动作表达紧张" in p for p in prompts())
    assert client.patch(path, json=body).status_code == 409
    assert client.patch(path, json={**body, "project_id": project.id + 1}).status_code == 404
    assert client.patch(path, json={**body, "expected_revision": 2, "preference": "少用独白"}).status_code == 200
    assert all("少用独白" in p and "以动作表达紧张" not in p for p in prompts())
    assert client.patch(path, json={**body, "expected_revision": 3, "preference": ""}).status_code == 200
    assert all("少用独白" not in p for p in prompts())
    gen.text += "有人来了。"
    db.commit()
    assert client.post(URL, json=data).status_code == 409
    assert client.get(URL, params={"project_id": project.id, "target_key": key}).json()["count"] == 1


def test_reply_card_isolation_paging_and_validation(db, project, client):
    from app.creative_feedback import reply_metadata
    from app.assistant_store import record_message
    from app.assistant_memory import should_extract

    run = AgentRun(project_id=project.id, role="assistant", status="success", request_hash="r"*64)
    other = Project(title="另一本", target_length=1000, mode="quick")
    db.add_all([run, other])
    db.commit()
    record_message(db, project.id, role="assistant", text="让雨声盖过脚步",
                   payload=reply_metadata(run.id, [{"title": "换一个开头"}]), chat_session_id="s")
    data = dict(project_id=project.id, target_key=f"run:{run.id}", target_kind="plan",
                agent_run_id=run.id, feedback="accepted", chat_session_id="s")
    assert client.post(URL, json=data).json()["feedback"]["target_excerpt"] == "让雨声盖过脚步"
    card = dict(data, target_kind="action_card", target_key=f"card:{run.id}:0")
    assert client.post(URL, json=card).json()["feedback"]["target_excerpt"] == "换一个开头"
    assert client.post(URL, json=dict(card, target_key=f"card:{run.id}:1")).status_code == 422
    assert client.post(URL, json=dict(data, chat_session_id="other")).status_code == 409
    assert client.post(URL, json=dict(data, project_id=other.id)).status_code == 404
    assert client.post(URL, json=dict(data, target_key="generation:1")).status_code == 422
    assert client.post(URL, json=dict(data, preference="不能自动保存")).status_code == 422
    assert not should_extract("只讨论这条反馈，以后别写内心独白")
    params = {"project_id": project.id, "limit": 1}
    page = client.get(URL, params=params).json()
    assert page["items"][0]["target_kind"] == "action_card"
    for extra in [{"target_key": data["target_key"]}, {"before_id": page["before_id"]}]:
        assert client.get(URL, params={**params, **extra}).json()["items"][0]["target_kind"] == "plan"
    assert client.get(URL, params={"project_id": other.id}).json()["count"] == 0
    assert "让雨声盖过脚步" not in prompt_block(db, other.id)


def test_incomplete_assistant_run_cannot_receive_feedback(db, project, client):
    run = AgentRun(project_id=project.id, role="assistant", status="failed", request_hash="f" * 64)
    db.add(run)
    db.commit()
    db.add(AssistantMessage(
        project_id=project.id,
        role="assistant",
        kind="plain",
        text="半截回复",
        payload={"agent_run_id": run.id, "card_titles": ["半截卡"]},
    ))
    db.commit()
    response = client.post(URL, json={
        "project_id": project.id,
        "target_key": f"run:{run.id}",
        "target_kind": "plan",
        "agent_run_id": run.id,
        "feedback": "accepted",
    })
    assert response.status_code == 409


def test_legacy_feedback_row_can_be_confirmed_as_preference(db, project, client):
    """账本上线前的旧反馈没有 revision / preference，也应可安全升级。"""
    generation = Generation(project_id=project.id, segment_no=7, text="旧稿仍在这里。")
    db.add(generation)
    db.commit()
    row = AssistantMessage(
        project_id=project.id,
        role="user",
        kind="creative_feedback",
        dedupe_key="legacy-feedback",
        text="采纳",
        payload={
            "target_key": f"segment:{generation.segment_no}",
            "target_kind": "generation",
            "feedback": "accepted",
            "instruction": "",
            "target_excerpt": generation.text,
            "segment_no": generation.segment_no,
            "generation_id": generation.id,
            "text_version": text_version(generation.text),
        },
    )
    db.add(row)
    db.commit()
    response = client.patch(
        f"{URL}/{row.id}/preference",
        json={"project_id": project.id, "expected_revision": 1, "preference": "保留短句节奏"},
    )
    assert response.status_code == 200
    item = response.json()["feedback"]
    assert item["revision"] == 2
    assert item["preference"] == "保留短句节奏"
    body = {"project_id": project.id, "expected_revision": 2, "feedback": "revise",
            "target_key": f"generation:{generation.id}:{text_version(generation.text)}"}
    edited = client.post(URL, json=body).json()["feedback"]
    assert edited["id"] == row.id and edited["revision"] == 3
    assert edited["preference"] == "保留短句节奏"
    assert client.post(URL, json={**body, "feedback": "rejected"}).status_code == 409
    assert client.get(URL, params={"project_id": project.id}).json()["count"] == 1


def test_manual_edit_cannot_overwrite_later_version(db, project, monkeypatch):
    from app.routers import generation as router
    from sqlalchemy import update

    calls = []
    monkeypatch.setattr(router, "_resync_after_manual_edit",
                        lambda *args: calls.append(args[-1]) or {"errors": []})
    gen = Generation(project_id=project.id, segment_no=1, text="初稿。", review_json="{}")
    db.add(gen)
    db.commit()
    pid, gid = project.id, gen.id
    def save(value, version):
        return router.update_generation_text(pid, gid, router.UpdateGenerationTextBody(
            text=value, expected_text_version=text_version(version)), db)

    out = save("二稿。", "初稿。")
    assert out["text_version"] == text_version("二稿。") and gen.review_json is None
    with pytest.raises(HTTPException) as stale:
        save("误覆盖。", "初稿。")
    assert stale.value.status_code == 409
    # 另一个会话更新时，本会话仍持有旧 ORM 对象。验证 SQL 层也阻止覆盖。
    db.execute(update(Generation).where(Generation.id == gid).values(
        text="三稿。").execution_options(synchronize_session=False))
    assert gen.text == "二稿。"
    with pytest.raises(HTTPException) as raced:
        save("误覆盖。", "二稿。")
    assert raced.value.status_code == 409
    assert calls == ["二稿。"]


def test_feedback_rule_limit_is_reversible(db, project, client):
    from app.creative_feedback import MAX_RULES, feedback_context
    items = []
    for index in range(MAX_RULES + 1):
        gen = Generation(project_id=project.id, segment_no=index + 1, text=f"第{index}稿")
        db.add(gen)
        db.commit()
        items.append(client.post(URL, json={
            "project_id": project.id, "feedback": "accepted",
            "target_key": f"generation:{gen.id}:{text_version(gen.text)}",
        }).json()["feedback"])
    def confirm(item, value, revision=1):
        return client.patch(f"{URL}/{item['id']}/preference", json={
            "project_id": project.id, "expected_revision": revision, "preference": value,
        })
    for index, item in enumerate(items[:-1]):
        assert confirm(item, f"已确认{index}").status_code == 200
    assert confirm(items[-1], "候补").status_code == 409
    assert "候补" not in feedback_context(db, project.id)[0]
    assert confirm(items[0], "", 2).status_code == 200
    assert confirm(items[-1], "候补").status_code == 200
    assert "候补" in feedback_context(db, project.id)[0]
