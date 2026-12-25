# -*- coding: utf-8 -*-
"""「还原这一段」（A6）：正文与摘要同时回退、CAS、不可重复还原、摘要树重建。

跑法：pytest backend/tests/test_deslop_restore.py -q
"""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.creative_feedback import text_version
from app.db import Base, get_db
from app.models import Generation, Project
from app.routers import deslop

ORIGINAL_TEXT = "陈默把手机扣在桌上，屏幕朝下。"
REWRITTEN_TEXT = "陈默扣下手机。"
ORIGINAL_SUMMARY = "陈默收起了手机。"
REWRITTEN_SUMMARY = "陈默把手机扣下。"


def _quality(**deslop_extra) -> str:
    deslop_info = {
        "mode": "rewrite", "rounds": 2, "stop_reason": "max_rounds",
        "rewrite": {"applied": True},
        "original_text": ORIGINAL_TEXT,
        "original_summary": ORIGINAL_SUMMARY,
        "restored": False,
    }
    deslop_info.update(deslop_extra)
    return json.dumps({"repetition": {"verdict": "ok"}, "deslop": deslop_info},
                      ensure_ascii=False)


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="海港", plot_bible={}),
            Project(id=2, title="别的书", plot_bible={}),
            Generation(id=1, project_id=1, segment_no=1, chapter_range="第1章",
                       text=REWRITTEN_TEXT, summary=REWRITTEN_SUMMARY,
                       quality_json=_quality()),
            Generation(id=2, project_id=1, segment_no=2, chapter_range="第2章",
                       text=REWRITTEN_TEXT, summary=REWRITTEN_SUMMARY,
                       quality_json=_quality(original_summary=None)),
            Generation(id=3, project_id=1, segment_no=3, chapter_range="第3章",
                       text=REWRITTEN_TEXT, summary=REWRITTEN_SUMMARY,
                       quality_json=json.dumps({"repetition": {"verdict": "ok"}})),
            Generation(id=4, project_id=2, segment_no=1, chapter_range="第1章",
                       text=REWRITTEN_TEXT, summary=REWRITTEN_SUMMARY,
                       quality_json=_quality()),
        ])
    app = FastAPI()
    app.include_router(deslop.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep

    calls: list[int] = []

    def fake_rebuild(db, project, provider):
        calls.append(project.id)
        return {"l2_created": [], "spine_updated": False}

    import app.generation.engine as engine_module

    monkeypatch.setattr(engine_module, "rebuild_summary_tree", fake_rebuild)
    with TestClient(app) as http:
        yield http, factory, calls
    engine.dispose()


def _restore(http, gid=1, version=None):
    return http.post(
        f"/api/projects/1/generations/{gid}/deslop-restore",
        json={"expected_text_version": version or text_version(REWRITTEN_TEXT)})


def test_restore_reverts_text_and_summary_together(env):
    """V6：正文与摘要同时回到引擎动手前的值，摘要树重建，留痕 restored=true。"""
    http, factory, calls = env
    response = _restore(http)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["restored"] is True
    assert body["text_version"] == text_version(ORIGINAL_TEXT)
    assert calls == [1]
    with factory() as db:
        gen = db.get(Generation, 1)
        assert gen.text == ORIGINAL_TEXT
        assert gen.summary == ORIGINAL_SUMMARY
        quality = json.loads(gen.quality_json)
        assert quality["deslop"]["restored"] is True
        assert quality["deslop"]["restored_at"]
        # 原稿仍在（重复还原由 restored 标记挡住，不是靠删原稿）。
        assert quality["deslop"]["original_text"] == ORIGINAL_TEXT


def test_restore_rejects_stale_text_version(env):
    http, _, calls = env
    response = _restore(http, version="0" * 64)
    assert response.status_code == 409
    assert "正文已更新" in response.json()["detail"]
    assert calls == []


def test_restore_cannot_be_repeated(env):
    http, _, _ = env
    assert _restore(http).status_code == 200
    again = _restore(http, version=text_version(ORIGINAL_TEXT))
    assert again.status_code == 409
    assert "已经还原过" in again.json()["detail"]


def test_restore_requires_an_original_text(env):
    http, _, _ = env
    response = _restore(http, gid=3)
    assert response.status_code == 409
    assert "没有可还原" in response.json()["detail"]


def test_restore_keeps_summary_when_original_summary_is_null(env):
    """`original_summary` 为 NULL 表示引擎动手前还没算过摘要 → 不动 summary。"""
    http, factory, _ = env
    assert _restore(http, gid=2).status_code == 200
    with factory() as db:
        gen = db.get(Generation, 2)
        assert gen.text == ORIGINAL_TEXT
        assert gen.summary == REWRITTEN_SUMMARY


def test_restore_rejects_cross_project(env):
    http, _, _ = env
    assert http.post("/api/projects/1/generations/4/deslop-restore",
                     json={"expected_text_version": text_version(REWRITTEN_TEXT)}
                     ).status_code == 404
    assert http.post("/api/projects/1/generations/999/deslop-restore",
                     json={"expected_text_version": text_version(REWRITTEN_TEXT)}
                     ).status_code == 404


def test_restore_rejects_bad_body(env):
    http, _, _ = env
    assert http.post("/api/projects/1/generations/1/deslop-restore",
                     json={"expected_text_version": "不是哈希"}).status_code == 422
    assert http.post("/api/projects/1/generations/1/deslop-restore",
                     json={}).status_code == 422


# ── L2 三态开关 ───────────────────────────────────────────────────────────


def test_deslop_mode_switch_roundtrip(env):
    http, factory, _ = env
    assert http.get("/api/projects/1/deslop-mode").json()["mode"] in (
        "off", "report", "rewrite")
    for mode in ("off", "report", "rewrite"):
        response = http.put("/api/projects/1/deslop-mode", json={"mode": mode})
        assert response.status_code == 200
        assert response.json()["mode"] == mode
        assert http.get("/api/projects/1/deslop-mode").json()["mode"] == mode
    with factory() as db:
        assert db.get(Project, 1).plot_bible["deslop_mode"] == "rewrite"
        # 别的项目不受影响。
        assert "deslop_mode" not in db.get(Project, 2).plot_bible


def test_deslop_mode_rejects_unknown_value(env):
    http, _, _ = env
    assert http.put("/api/projects/1/deslop-mode",
                    json={"mode": "sometimes"}).status_code == 422
    assert http.put("/api/projects/9/deslop-mode",
                    json={"mode": "off"}).status_code == 404
