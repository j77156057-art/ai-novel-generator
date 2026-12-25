# -*- coding: utf-8 -*-
"""去 AI 味 · 再跑一次（A11）：`POST /generations/{gid}/deslop-rerun`。

跑法：pytest tests/test_deslop_rerun.py -q
"""
from __future__ import annotations

import json
import pathlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.creative_feedback import text_version
from app.db import Base, get_db
from app.models import Generation, Project
from app.routers import deslop

ORIGINAL = "陈默盯着屏幕，没说话。\n他掏出手机：三点整。"
CLEANER = "陈默看了一眼屏幕。\n手机亮着，上面显示三点整。"
CLEANER2 = "陈默把手机扣在桌上。\n屏幕朝下，上面显示三点整。"
CLEAN_TEXT = "他推开门，风灌进来。\n屋里没人。"


class _Provider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.replies.pop(0) if self.replies else ""


class _Fallback:
    """`LocalFallbackLLMProvider` 的替身（isinstance 检查用真类）。"""


@pytest.fixture
def env(monkeypatch):
    engine_ = create_engine("sqlite://", poolclass=StaticPool,
                            connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine_)
    factory = sessionmaker(engine_)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="夜渡", plot_bible={}),
            Project(id=2, title="别的书", plot_bible={}),
            Generation(id=1, project_id=1, segment_no=1, chapter_range="第1章",
                       text=ORIGINAL, summary={"one_line": "旧摘要"},
                       quality_json=json.dumps({"repetition": {"verdict": "ok"}})),
            Generation(id=2, project_id=1, segment_no=2, chapter_range="第2章",
                       text=CLEAN_TEXT, summary={},
                       quality_json=json.dumps({"repetition": {"verdict": "ok"}})),
        ])
    app = FastAPI()
    app.include_router(deslop.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep

    provider = _Provider([CLEANER, CLEANER, CLEANER, CLEANER])
    import app.llm.provider as provider_module

    monkeypatch.setattr(provider_module, "get_llm_provider", lambda: provider)
    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "report")
    monkeypatch.setattr(settings, "deslop_min_hits", 1)
    monkeypatch.setattr(settings, "deslop_max_rounds", 3)
    monkeypatch.setattr(settings, "deslop_min_gain_ratio", 0.10)
    with TestClient(app) as http:
        yield http, factory, provider
    engine_.dispose()


URL = "/api/projects/1/generations"


def _rerun(http, gid=1, version=None):
    return http.post(f"{URL}/{gid}/deslop-rerun",
                     json={"expected_text_version": version or text_version(ORIGINAL)})


# ── 源码级：不得有第二套多轮循环 ──────────────────────────────────────────


def test_router_has_no_second_round_loop():
    source = pathlib.Path(deslop.__file__).read_text(encoding="utf-8")
    assert "while rounds <" not in source
    assert "deslop_rewrite_once" not in source
    assert "_deslop_guard" in source


# ── 双向：可改 → 改；干净 → 不改 ──────────────────────────────────────────


def test_rerun_applies_and_records_trace(env):
    http, factory, provider = env
    response = _rerun(http)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] is True
    assert body["summary_stale"] is True
    assert body["text_version"] == text_version(CLEANER)
    deslop_info = body["deslop"]
    assert deslop_info["rounds"] >= 1
    assert deslop_info["original_text"] == ORIGINAL
    assert deslop_info["original_summary"] == {"one_line": "旧摘要"}
    assert deslop_info["restored"] is False
    assert deslop_info["rerun"]["count"] == 1
    assert len(deslop_info["rerun"]["passes"]) == 1
    assert deslop_info["rerun"]["before_text_version"] == text_version(ORIGINAL)
    with factory() as db:
        gen = db.get(Generation, 1)
        assert gen.text == CLEANER
        # U2：不改摘要，只标 stale
        assert gen.summary == {"one_line": "旧摘要"}
        saved = json.loads(gen.quality_json)["deslop"]
        assert saved["summary_stale"] is True
        assert saved["original_text"] == ORIGINAL


def test_rerun_keeps_the_first_original_and_stacks_history(env):
    http, factory, provider = env
    # 第 1 次再跑：第 1 轮采纳 CLEANER；第 2 轮投同一份回复（两次尝试都被
    # 护栏拒）→ 停手，正文停在 CLEANER。
    # 第 2 次再跑：第 1 轮采纳 CLEANER2（凝视清零）。
    provider.replies = [CLEANER, CLEANER, CLEANER, CLEANER2, CLEANER2]
    assert _rerun(http).json()["applied"] is True
    second = _rerun(http, version=text_version(CLEANER))
    assert second.status_code == 200, second.text
    assert second.json()["applied"] is True
    deslop_info = second.json()["deslop"]
    # 原稿仍是「引擎第一次动手之前」的那份
    assert deslop_info["original_text"] == ORIGINAL
    assert deslop_info["original_summary"] == {"one_line": "旧摘要"}
    assert deslop_info["rerun"]["count"] == 2
    assert len(deslop_info["rerun"]["passes"]) == 2


def test_rerun_on_clean_text_changes_nothing(env):
    http, factory, provider = env
    response = _rerun(http, gid=2, version=text_version(CLEAN_TEXT))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] is False
    assert body["summary_stale"] is False
    assert body["text_version"] == text_version(CLEAN_TEXT)
    with factory() as db:
        gen = db.get(Generation, 2)
        assert gen.text == CLEAN_TEXT
        assert "deslop" not in json.loads(gen.quality_json)


# ── 错误路径 ──────────────────────────────────────────────────────────────


def test_rerun_rejects_stale_text_version(env):
    http, _, _ = env
    response = _rerun(http, version="0" * 64)
    assert response.status_code == 409
    assert "正文已更新" in response.json()["detail"]


def test_rerun_rejects_when_the_project_switch_is_off(env):
    http, factory, _ = env
    with factory.begin() as db:
        db.get(Project, 1).plot_bible = {"deslop_mode": "off"}
    response = _rerun(http)
    assert response.status_code == 409
    assert "文风引擎已关闭" in response.json()["detail"]


def test_rerun_returns_503_without_a_writer_provider(env, monkeypatch):
    http, _, _ = env
    import app.llm.provider as provider_module

    monkeypatch.setattr(provider_module, "get_llm_provider",
                        lambda: provider_module.LocalFallbackLLMProvider())
    response = _rerun(http)
    assert response.status_code == 503


def test_rerun_rejects_cross_project_generation(env):
    http, _, _ = env
    assert http.post("/api/projects/2/generations/1/deslop-rerun",
                     json={"expected_text_version": text_version(ORIGINAL)}
                     ).status_code == 404


def test_rerun_cas_conflict_returns_409(env, monkeypatch):
    """写侧 CAS：模型调用期间正文被别处改了 → 409，不覆盖。"""
    http, factory, _ = env
    from app.generation import engine as engine_module

    real = engine_module._deslop_guard

    def racing(db, project, provider, text, **kwargs):
        text, info = real(db, project, provider, text, **kwargs)
        with factory.begin() as other:
            other.get(Generation, 1).text = "别处改过的新正文"
        return text, info

    monkeypatch.setattr(engine_module, "_deslop_guard", racing)
    response = _rerun(http)
    assert response.status_code == 409
    assert "正文已更新" in response.json()["detail"]


def test_force_mode_does_not_beat_project_off(env):
    """项目级 `off` 时 `force_mode="rewrite"` 也不生效（端点据此 409）。"""
    from app.generation import engine as engine_module

    project = type("P", (), {"id": 1, "plot_bible": {"deslop_mode": "off"},
                             "reference_novel_ids": None})()
    text, info = engine_module._deslop_guard(
        None, project, None, ORIGINAL, max_chars=3000, chapter=1,
        force_mode="rewrite")
    assert text == ORIGINAL and info is None


# ── 与 restore 的交互 ─────────────────────────────────────────────────────


def test_rerun_after_restore_clears_the_restored_flag(env):
    http, factory, _ = env
    # 先走一次引擎（落 original_text），再还原，再 rerun
    assert _rerun(http).json()["applied"] is True
    restored = http.post(f"{URL}/1/deslop-restore",
                         json={"expected_text_version": text_version(CLEANER)})
    assert restored.status_code == 200, restored.text
    again = _rerun(http, version=text_version(ORIGINAL))
    assert again.status_code == 200, again.text
    assert again.json()["applied"] is True
    assert again.json()["deslop"]["restored"] is False
    with factory() as db:
        gen = db.get(Generation, 1)
        assert gen.text == CLEANER
        saved = json.loads(gen.quality_json)["deslop"]
        assert saved["restored"] is False
        assert saved["restored_at"] is None
        # 原稿仍是首次那份，且还原端点又可再走一次（不再 409 已还原过）
        assert saved["original_text"] == ORIGINAL
