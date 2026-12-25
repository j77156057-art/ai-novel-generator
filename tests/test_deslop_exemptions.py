# -*- coding: utf-8 -*-
"""去 AI 味 · 规则豁免（A9）：`exempt` 穿过 scan / locate_all / rewrite_reasons / 端点。

跑法：pytest tests/test_deslop_exemptions.py -q
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import Base, get_db
from app.generation import ai_flavor_catalog as catalog
from app.generation import deslop_guard as guard
from app.generation import engine
from app.models import Project
from app.routers import deslop

DASH_TEXT = "他停了一下——又走。" * 20


def _ids(report: dict) -> set[str]:
    return {rule["id"] for rule in report["rules"]}


# ── 缺省路径逐字节不变（回归基线） ────────────────────────────────────────


def test_scan_without_exempt_is_byte_identical():
    for text in (DASH_TEXT, "陈默盯着屏幕，没说话。\n他掏出手机：三点整。", ""):
        assert json.dumps(catalog.scan(text), ensure_ascii=False, sort_keys=True) == \
            json.dumps(catalog.scan(text, exempt=()), ensure_ascii=False, sort_keys=True)
    assert catalog.locate_all(DASH_TEXT) == catalog.locate_all(DASH_TEXT, exempt=())


def test_report_without_exempt_has_empty_exempted_and_same_numbers():
    plain = guard.build_report(DASH_TEXT)
    with_empty = guard.build_report(DASH_TEXT, exempt=())
    assert with_empty["exempted"] == []
    assert with_empty == plain


# ── 豁免生效（双向） ──────────────────────────────────────────────────────


def test_exempting_a_rule_removes_it_from_rules_enforced_and_reasons():
    before = catalog.scan(DASH_TEXT)
    assert "p_dash" in _ids(before)
    assert any(r["id"] == "p_dash" for r in before["enforced"])
    assert catalog.rewrite_reasons(DASH_TEXT)

    after = catalog.scan(DASH_TEXT, exempt=("p_dash",))
    assert "p_dash" not in _ids(after)
    assert after["enforced"] == []
    assert catalog.rewrite_reasons(DASH_TEXT, exempt=("p_dash",)) == []


def test_removing_the_exemption_restores_the_rule():
    exempt = ("p_dash",)
    assert "p_dash" not in _ids(catalog.scan(DASH_TEXT, exempt=exempt))
    assert "p_dash" in _ids(catalog.scan(DASH_TEXT, exempt=()))


def test_exempt_also_filters_flagged_sentences():
    flagged = guard.flagged_sentences(DASH_TEXT)
    assert any(item["rule_id"] == "p_dash" for item in flagged)
    assert all(item["rule_id"] != "p_dash"
               for item in guard.flagged_sentences(DASH_TEXT, exempt=("p_dash",)))


def test_build_report_echoes_exempted_rule_ids():
    report = guard.build_report(DASH_TEXT, exempt=("p_dash", "t_muse"))
    assert report["exempted"] == ["p_dash", "t_muse"]
    assert "p_dash" not in {r["id"] for r in report["rules"]}


def test_locate_all_honours_exempt():
    assert any(span.rule_id == "p_dash" for span in catalog.locate_all(DASH_TEXT))
    assert all(span.rule_id != "p_dash"
               for span in catalog.locate_all(DASH_TEXT, exempt=("p_dash",)))


def test_before_and_after_use_the_same_exempt(monkeypatch):
    """`deslop_rewrite_once` 的 before / after 必须是同一份 exempt。

    只传 before 会让 after 的 score 里还含被豁免规则 → 护栏误判「未下降」。
    """
    seen: list[tuple] = []
    real = guard.build_report

    def spy(text, reference_texts=None, *, exempt=()):
        seen.append(tuple(exempt))
        return real(text, reference_texts, exempt=exempt)

    monkeypatch.setattr(guard, "build_report", spy)

    class _P:
        def variant(self, **k):
            return self

        def chat(self, system, user, **kwargs):
            return DASH_TEXT.replace("——", "，")

    guard.deslop_rewrite_once(_P(), DASH_TEXT, guard.flagged_sentences(DASH_TEXT),
                              max_chars=3000, exempt=("p_dash",))
    assert seen and seen[0] == seen[-1] == ("p_dash",)


# ── `_flavor_exemptions` 读侧 ─────────────────────────────────────────────


def test_flavor_exemptions_filters_to_known_rule_ids():
    project = SimpleNamespace(plot_bible={"ai_flavor_exemptions": ["p_dash", "nope", "p_dash"]})
    assert engine._flavor_exemptions(project) == ("p_dash",)
    assert engine._flavor_exemptions(SimpleNamespace(plot_bible={})) == ()
    assert engine._flavor_exemptions(SimpleNamespace(plot_bible="坏")) == ()
    assert engine._flavor_exemptions(SimpleNamespace()) == ()


# ── 端点 ──────────────────────────────────────────────────────────────────


@pytest.fixture
def env():
    engine_ = create_engine("sqlite://", poolclass=StaticPool,
                            connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine_)
    factory = sessionmaker(engine_)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="夜渡", plot_bible={}),
            Project(id=2, title="别的书", plot_bible={}),
        ])
    app = FastAPI()
    app.include_router(deslop.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep
    with TestClient(app) as http:
        yield http, factory
    engine_.dispose()


URL = "/api/projects/1/deslop-exemptions"


def test_get_lists_rules_and_current_exemptions(env):
    http, _ = env
    body = http.get(URL).json()
    assert body["exemptions"] == []
    assert len(body["rules"]) == len(catalog.RULES)
    sample = body["rules"][0]
    assert set(sample) == {"id", "label", "category", "severity"}


def test_put_then_get_roundtrip(env):
    http, factory = env
    response = http.put(URL, json={"exemptions": ["p_dash", "t_muse", "p_dash"]})
    assert response.status_code == 200, response.text
    assert response.json()["exemptions"] == ["p_dash", "t_muse"]
    assert http.get(URL).json()["exemptions"] == ["p_dash", "t_muse"]
    with factory() as db:
        assert db.get(Project, 1).plot_bible["ai_flavor_exemptions"] == ["p_dash", "t_muse"]
        # 别的项目不受影响
        assert "ai_flavor_exemptions" not in (db.get(Project, 2).plot_bible or {})


def test_put_rejects_unknown_rule_id(env):
    http, _ = env
    response = http.put(URL, json={"exemptions": ["p_foo"]})
    assert response.status_code == 422
    assert "未知的规则编号" in response.json()["detail"]
    assert http.get(URL).json()["exemptions"] == []


def test_put_rejects_more_than_eight(env):
    http, _ = env
    response = http.put(URL, json={"exemptions": [r.id for r in catalog.RULES[:9]]})
    assert response.status_code == 422


def test_put_rejects_extra_body_fields(env):
    http, _ = env
    assert http.put(URL, json={"exemptions": [], "mode": "off"}).status_code == 422


# ── 端到端：豁免后 `_deslop_guard` 不再把该规则当命中 ─────────────────────


def test_guard_stops_triggering_on_an_exempted_rule(monkeypatch):
    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "rewrite")
    monkeypatch.setattr(settings, "deslop_min_hits", 1)

    project = SimpleNamespace(id=1, plot_bible={"ai_flavor_exemptions": ["p_dash"]},
                              reference_novel_ids=None)

    class _P:
        def chat(self, *a, **k):
            raise AssertionError("豁免后不该触发改写")

    text, info = engine._deslop_guard(
        None, project, _P(), DASH_TEXT, max_chars=3000, chapter=1)
    assert text == DASH_TEXT
    # upgrade2（U-D / T6.1）：`p_low_freq`（词面重复，mid）在 `DASH_TEXT * 20`
    # 这种 20 次重复的素材上会命中 → 不再是 below_threshold，而是「无标记句」。
    # 关键契约没变：不调模型（_P.chat 会炸）、原样返回。
    assert info["stop_reason"] == "no_flagged"
    assert all(item["rule_id"] != "p_dash" for item in info["flagged"])


def test_guard_still_triggers_without_the_exemption(monkeypatch):
    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "rewrite")
    monkeypatch.setattr(settings, "deslop_min_hits", 1)

    project = SimpleNamespace(id=1, plot_bible={}, reference_novel_ids=None)

    class _P:
        def variant(self, **k):
            return self

        def chat(self, system, user, **kwargs):
            return DASH_TEXT.replace("——", "，，")

    text, info = engine._deslop_guard(
        None, project, _P(), DASH_TEXT, max_chars=3000, chapter=1)
    assert info["rounds"] >= 1
    assert text != DASH_TEXT
