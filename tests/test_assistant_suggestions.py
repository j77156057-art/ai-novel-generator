"""助手页入口建议（批次三）的契约回归。

前端不再写死「继续推演 / 分析动机 / 查设定矛盾 / 给个开头钩子」四句：
建议由后端按项目事实生成。这里守三件事：

1. 端点是只读的：不新建 AgentRun、不写任何表；
2. 建议随项目状态变化（没正文 → 推「写第一段」；有正文 → 推「继续写」）；
3. 模型不可用时如实标注 `model_participated=false`，不把兜底说成模型想的。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.llm import provider as llm_provider_mod
from app.llm.provider import LocalFallbackLLMProvider
from app.llm.registry import reset_provider_registry
from app.main import app as fastapi_app
from app.models import Generation, Project


@pytest.fixture(autouse=True)
def _clean_state():
    reset_provider_registry()
    llm_provider_mod.reset_provider_cache()
    llm_provider_mod.reset_assistant_provider_cache()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    llm_provider_mod._PROVIDER = LocalFallbackLLMProvider()
    yield
    reset_provider_registry()
    llm_provider_mod.reset_provider_cache()
    llm_provider_mod.reset_assistant_provider_cache()


def _project(db, *, premise: str = "") -> Project:
    proj = Project(
        title="入口建议测试项目",
        target_length=5000,
        mode="quick",
        status="created",
        generation_length=3000,
        premise=premise,
    )
    db.add(proj)
    db.commit()
    db.refresh(proj)
    return proj


def _seed_generation(db, project_id: int, segment_no: int) -> None:
    db.add(Generation(
        project_id=project_id,
        segment_no=segment_no,
        text="第一段正文。" * 40,
    ))
    db.commit()


def test_empty_project_suggests_starting_to_write():
    db = SessionLocal()
    try:
        proj = _project(db, premise="一个雨夜的悬疑故事。")
    finally:
        db.close()

    with TestClient(fastapi_app) as client:
        resp = client.get("/api/assistant/suggestions", params={"project_id": proj.id})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["count"] >= 1
    assert data["facts"]["segments"] == 0
    # 本地兜底 provider 不能生成建议 → 必须如实标注
    assert data["model_participated"] is False
    labels = " ".join(item["label"] for item in data["suggestions"])
    assert "写" in labels or "第一" in labels


def test_project_with_body_suggests_continuing():
    db = SessionLocal()
    try:
        proj = _project(db, premise="一个雨夜的悬疑故事。")
        _seed_generation(db, proj.id, 1)
        _seed_generation(db, proj.id, 2)
    finally:
        db.close()

    with TestClient(fastapi_app) as client:
        resp = client.get("/api/assistant/suggestions", params={"project_id": proj.id})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["facts"]["segments"] == 2
    assert data["facts"]["last_segment_no"] == 2
    labels = " ".join(item["label"] for item in data["suggestions"])
    assert "继续" in labels


def test_unknown_project_returns_404():
    with TestClient(fastapi_app) as client:
        resp = client.get("/api/assistant/suggestions", params={"project_id": 999999})
    assert resp.status_code == 404


def test_suggestions_are_read_only():
    """只读端点：调用前后 AgentRun 行数不变。"""
    from sqlalchemy import func, select

    from app.models import AgentRun

    db = SessionLocal()
    try:
        proj = _project(db)
    finally:
        db.close()

    with TestClient(fastapi_app) as client:
        before = None
        db = SessionLocal()
        try:
            before = db.scalar(select(func.count(AgentRun.id)))
        finally:
            db.close()
        client.get("/api/assistant/suggestions", params={"project_id": proj.id})
        db = SessionLocal()
        try:
            after = db.scalar(select(func.count(AgentRun.id)))
        finally:
            db.close()
    assert before == after
