# -*- coding: utf-8 -*-
"""自进化接线：AI 腔归因到新维度 + 叙事蒸馏后自动排队镜头档案。"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation import engine  # noqa: E402
from app.style import jobs  # noqa: E402


def test_blame_dims_cover_new_dimensions_from_ai_flavor():
    used = [
        {"dim": "用词偏好", "hash": "h1"},
        {"dim": "语气正式度", "hash": "h2"},
        {"dim": "比喻与修辞", "hash": "h3"},
        {"dim": "段落过渡", "hash": "h4"},
        {"dim": "节奏控制", "hash": "h5"},
        {"dim": "幽默手法", "hash": "h6"},
        {"dim": "人物描写手法", "hash": "h7"},
    ]
    quality = {
        "style_gate": {"passed": True, "reasons": []},
        "ai_flavor_catalog": {"hits": [
            {"id": "t_jargon", "label": "抽象大词", "category": "tone",
             "count": 3},
            {"id": "p_uplift", "label": "段尾升华", "category": "prose",
             "count": 2},
        ]},
    }
    dims, reasons = engine._narrative_blame_dims(None, quality, used)
    assert {"用词偏好", "语气正式度", "比喻与修辞", "段落过渡",
            "节奏控制"} <= dims
    # 没有可信判据的维度不背锅。
    assert "幽默手法" not in dims
    assert "人物描写手法" not in dims
    assert any("ai_flavor" in reason for reason in reasons)


def test_blame_dims_include_gate_responsibility():
    used = [{"dim": "节奏控制", "hash": "h1"}, {"dim": "用词偏好", "hash": "h2"}]
    quality = {"style_gate": {"passed": False, "reasons": ["句长均值偏离"]}}
    dims, reasons = engine._narrative_blame_dims(None, quality, used)
    assert dims == {"节奏控制"}
    assert any(reason.startswith("gate:") for reason in reasons)


def test_rule_feedback_demotes_only_responsible_dims(monkeypatch):
    bumps = []

    def _bump(db, project_id, rule_hash, *, hit, reason, config):
        bumps.append((rule_hash, hit, reason))

    monkeypatch.setattr("app.style.narrative._bump_rule_weight", _bump)

    class _DB:
        def commit(self):
            pass

    used = [
        {"dim": "用词偏好", "hash": "h1"},
        {"dim": "幽默手法", "hash": "h2"},
    ]
    quality = {
        "style_gate": {"passed": True},
        "ai_flavor_catalog": {"hits": [
            {"id": "t_jargon", "label": "抽象大词", "category": "tone",
             "count": 2},
        ]},
    }
    updated = engine._apply_narrative_rule_feedback(
        _DB(), SimpleNamespace(id=1), quality, used)
    assert updated == 1
    assert [item[0] for item in bumps] == ["h1"]
    assert bumps[0][1] is False
    assert "ai_flavor" in bumps[0][2]


def test_lens_feedback_persists_usage_across_sessions():
    """JSON 列必须用新对象赋值，原地改同一个 dict 不会落库。

    2026-12-24：`win_rate` 断言从 0.6 改为 0.5（原样保留）。原实现对
    `style_gate.passed=True` 也升权（0.5 → 0.6），而该 gate 只硬判两项结构指标
    （`style/consistency.py:965`），与镜头判别力无关——修掉后「通过」不再动
    win_rate。本测试的本意是验证 usage 跨会话落库，win_rate 只是顺带断言。
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.db import Base
    from app.models import Project

    engine_db = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine_db)
    Session = sessionmaker(bind=engine_db)

    seed = Session()
    project = Project(title="镜头持久化", narrative_lenses={
        "lenses": [{
            "id": "l1", "name": "测试镜头", "status": "active",
            "usage": 0, "win_rate": 0.5,
        }],
    })
    seed.add(project)
    seed.commit()
    project_id = project.id
    seed.close()

    session = Session()
    loaded = session.get(Project, project_id)
    engine._apply_lens_feedback(
        session, loaded, {"style_gate": {"passed": True}},
        [{"id": "l1", "name": "测试镜头"}],
    )
    session.close()

    check = Session()
    saved = check.get(Project, project_id)
    lens = (saved.narrative_lenses or {})["lenses"][0]
    assert lens["usage"] == 1
    # 通过时不再升权：0.5 保持 0.5（原实现会变 0.6）。
    assert lens["win_rate"] == 0.5
    check.close()


def _lens_db():
    """建一个带单个 active 镜头的内存库，返回 (Session, project_id)。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.db import Base
    from app.models import Project

    engine_db = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine_db)
    Session = sessionmaker(bind=engine_db)
    seed = Session()
    project = Project(title="镜头信号", narrative_lenses={
        "lenses": [{
            "id": "l1", "name": "测试镜头", "status": "active",
            "usage": 0, "win_rate": 0.5,
        }],
    })
    seed.add(project)
    seed.commit()
    pid = project.id
    seed.close()
    return Session, pid


def test_lens_feedback_demotes_on_gate_failure():
    """闸门失败是真失败信号 → win_rate 必须下降。"""
    Session, pid = _lens_db()
    s = Session()
    engine._apply_lens_feedback(
        s, s.get(__import__("app.models", fromlist=["Project"]).Project, pid),
        {"style_gate": {"passed": False, "reasons": ["句长均值偏离"]}},
        [{"id": "l1", "name": "测试镜头"}],
    )
    s.close()
    c = Session()
    lens = (c.get(__import__("app.models", fromlist=["Project"]).Project, pid)
            .narrative_lenses or {})["lenses"][0]
    assert lens["usage"] == 1
    assert lens["win_rate"] == 0.4, "失败必须降权（0.5 × 0.8）"
    c.close()


def test_lens_feedback_demotes_on_ai_flavor_hits():
    """AI 腔规则命中也是真失败信号 → 即使 style_gate 通过也必须降权。

    这是修复的核心：旧实现只看 `style_gate.passed`，AI 腔命中（gate 通过）
    时会错误地给镜头**升权**。
    """
    Session, pid = _lens_db()
    s = Session()
    engine._apply_lens_feedback(
        s, s.get(__import__("app.models", fromlist=["Project"]).Project, pid),
        {"style_gate": {"passed": True},
         "ai_flavor_catalog": {"hits": [
             {"id": "p_colon_reveal", "label": "冒号揭示", "category": "prose",
              "count": 5},
         ]}},
        [{"id": "l1", "name": "测试镜头"}],
    )
    s.close()
    c = Session()
    lens = (c.get(__import__("app.models", fromlist=["Project"]).Project, pid)
            .narrative_lenses or {})["lenses"][0]
    assert lens["win_rate"] == 0.4, "AI 腔命中必须降权，不能因 gate 通过而升权"
    c.close()


def test_lens_feedback_never_inflates_win_rate():
    """回归护栏：任何信号组合都**不得**抬高 win_rate。

    旧实现对 `passed=True` 升权（0.5→0.6），导致 win_rate 持续向 1.0 收敛，
    使 `usage>=5 and win_rate<0.35` 的 retire 条件永不触发——整套自进化空转。
    """
    for quality in (
        {"style_gate": {"passed": True}},
        {"style_gate": {"passed": True}, "ai_flavor_catalog": {"hits": []}},
        {},
        {"style_gate": {"passed": False}},
        {"style_gate": {"passed": True},
         "ai_flavor_catalog": {"hits": [{"id": "x", "count": 1}]}},
    ):
        Session, pid = _lens_db()
        s = Session()
        Project = __import__("app.models", fromlist=["Project"]).Project
        engine._apply_lens_feedback(
            s, s.get(Project, pid), quality,
            [{"id": "l1", "name": "测试镜头"}],
        )
        s.close()
        c = Session()
        lens = (c.get(Project, pid).narrative_lenses or {})["lenses"][0]
        assert lens["win_rate"] <= 0.5, f"win_rate 被抬高：{quality} → {lens['win_rate']}"
        c.close()


def test_lens_feedback_can_retire_persistently_failing_lens():
    """持续失败且 usage≥5 的镜头必须能 retired（旧实现因升权永不触发）。"""
    Session, pid = _lens_db()
    Project = __import__("app.models", fromlist=["Project"]).Project
    for _ in range(6):
        s = Session()
        engine._apply_lens_feedback(
            s, s.get(Project, pid),
            {"style_gate": {"passed": False, "reasons": ["段数偏离"]}},
            [{"id": "l1", "name": "测试镜头"}],
        )
        s.close()
    c = Session()
    lens = (c.get(Project, pid).narrative_lenses or {})["lenses"][0]
    assert lens["usage"] == 6
    assert lens["win_rate"] < 0.35, f"6 次失败后胜率应 <0.35，实际 {lens['win_rate']}"
    assert lens["status"] == "retired", "持续失败的镜头必须能退役"
    c.close()


def test_interrupted_lens_notice_is_not_resumable():
    from app.style.jobs import _terminal_payload

    class _DB:
        def scalar(self, *args, **kwargs):
            return None

    run = SimpleNamespace(
        id=1, project_id=3, kind="narrative_lens", tier="full",
        status="failed", n_chapters=None, rule_count=None, rejected=None,
        started_at=None, finished_at=None, investigation_json=None,
        progress_total=10,
    )
    payload = _terminal_payload(_DB(), run, "distill_failed", interrupted=True)
    assert payload["resumable"] is False
    assert "镜头档案" in payload["message"]


def _patch_thread(monkeypatch):
    import threading

    captured: dict = {}

    class _Thread:
        def __init__(self, target=None, args=(), daemon=None, name=None):
            captured.update(target=target, args=args, name=name)

        def start(self):
            captured["started"] = True

    monkeypatch.setattr(threading, "Thread", _Thread)
    return captured


def test_auto_lens_dispatches_after_narrative(monkeypatch):
    import app.style.lens_jobs as lens_jobs

    monkeypatch.setattr(lens_jobs, "lens_profile_matches", lambda project: False)
    monkeypatch.setattr(jobs, "find_active_run", lambda *a, **k: None)
    created = {}

    def _create(db, project_id, tier, kind="narrative"):
        created.update(project_id=project_id, tier=tier, kind=kind)
        return SimpleNamespace(id=9)

    monkeypatch.setattr(jobs, "create_distill_run", _create)
    captured = _patch_thread(monkeypatch)
    project = SimpleNamespace(id=3, reference_novel_ids=[1])
    jobs._auto_start_lens_distill(None, project, "full")
    assert created == {
        "project_id": 3, "tier": "full", "kind": "narrative_lens"}
    assert captured["started"] is True
    assert captured["args"] == (9, 3, "full", False)


def test_auto_lens_skips_fast_cached_and_active(monkeypatch):
    import app.style.lens_jobs as lens_jobs

    calls = []
    monkeypatch.setattr(
        jobs, "create_distill_run", lambda *a, **k: calls.append(a))
    project = SimpleNamespace(id=3, reference_novel_ids=[1])

    jobs._auto_start_lens_distill(None, project, "fast")
    assert calls == []

    monkeypatch.setattr(lens_jobs, "lens_profile_matches", lambda project: True)
    jobs._auto_start_lens_distill(None, project, "full")
    assert calls == []

    monkeypatch.setattr(lens_jobs, "lens_profile_matches", lambda project: False)
    monkeypatch.setattr(
        jobs, "find_active_run", lambda *a, **k: SimpleNamespace(id=1))
    jobs._auto_start_lens_distill(None, project, "full")
    assert calls == []
