"""Phase 3：旧蒸馏引擎冻结（legacy_engine_frozen）写入口 409。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import Base, get_db
from app.main import app
from app.models import Project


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


@pytest.fixture()
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _project(db) -> Project:
    project = Project(title="冻结测试", reference_novel_ids=[])
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_status_exposes_legacy_frozen(client, db, monkeypatch):
    project = _project(db)
    monkeypatch.setattr(settings, "legacy_engine_frozen", True, raising=False)
    body = client.get(f"/api/projects/{project.id}/style-engine/status").json()
    assert body["legacy_frozen"] is True
    monkeypatch.setattr(settings, "legacy_engine_frozen", False, raising=False)
    body = client.get(f"/api/projects/{project.id}/style-engine/status").json()
    assert body["legacy_frozen"] is False


def test_legacy_write_endpoints_return_409_when_frozen(client, db, monkeypatch):
    project = _project(db)
    monkeypatch.setattr(settings, "legacy_engine_frozen", True, raising=False)
    pid = project.id
    # 2027-01-01 旧文风蒸馏引擎彻底删除：`POST /distill` 与
    # `POST /style-narrative/repair` 两条路由已从 projects 路由移除
    # （现在是 404，不再是 guard 的 409），故只保留仍存在且仍受
    # `legacy_engine_frozen` 保护的口径写入端点。
    cases = [
        ("post", f"/api/projects/{pid}/style-narrative/personas",
         {"name": "阿明", "persona": {"性格": "冷静"}}),
    ]
    for method, url, body in cases:
        resp = getattr(client, method)(url, json=body) if body is not None \
            else getattr(client, method)(url)
        assert resp.status_code == 409, (url, resp.status_code, resp.text)
        assert "旧蒸馏引擎已冻结" in resp.json()["detail"]

