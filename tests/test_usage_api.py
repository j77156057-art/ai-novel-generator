# -*- coding: utf-8 -*-
"""阶段 B · 成本看板 API 验收测试（``/api/usage/*`` + 写生成入口的 402 预算护栏）。

覆盖口径：

* ``GET /api/usage/summary``：空库契约（键集合、默认 unset、by_day 补零、CNY）；
  ``days`` 参数 1..366（越界 422）；种子数据后的聚合与未计价/未上报计数；
* ``GET /api/usage/config``：默认值（0/0/True/{}，CNY per 1M tokens，max_days=366）；
* ``PUT /api/usage/config``：部分更新不覆盖未传键；0 = 不限；未知字段 422；
  负数/非数字 422；坏定价 400（中文原因）；pricing 整张覆盖、``{}`` 清空；
* **预算护栏**：超限且启用拦截时，``/api/generate``、``/api/generate-stream``、
  ``/api/generate-loop``、``/api/regenerate-stream`` 在调模型前一律 402
  （detail ``error=budget_exceeded`` / ``scope`` / 中文 message）；
  ``enforce=False`` 不拦；未设预算不拦（默认关闭）。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.llm import metering  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AppSetting, Generation, LlmUsageEvent, Project  # noqa: E402

PRICING = {"dashscope:qwen-plus": {"input": 10.0, "output": 20.0}}


def _wipe(session) -> None:
    session.query(LlmUsageEvent).delete()
    session.query(AppSetting).filter(AppSetting.key.like("usage.%")).delete(synchronize_session=False)
    session.commit()


@pytest.fixture()
def client():
    # 全量建表（含 projects 等业务表，供 402 用例创建项目）；幂等。
    Base.metadata.create_all(bind=engine)
    AppSetting.__table__.create(bind=engine, checkfirst=True)
    LlmUsageEvent.__table__.create(bind=engine, checkfirst=True)
    with SessionLocal() as s:
        _wipe(s)
    yield TestClient(app)
    with SessionLocal() as s:
        _wipe(s)


@pytest.fixture()
def project_id():
    """建一个真实 Project 行，用完删掉（402 拦截发生在任何写库之前）。"""
    with SessionLocal() as s:
        p = Project(title="usage-api-test", genre="都市")
        s.add(p)
        s.commit()
        pid = int(p.id)
    yield pid
    with SessionLocal() as s:
        s.query(Generation).filter(Generation.project_id == pid).delete(synchronize_session=False)
        s.query(Project).filter(Project.id == pid).delete(synchronize_session=False)
        s.commit()


def _seed_over_budget() -> int:
    """写一条 ¥2.00 的 priced 调用 + 日预算 ¥1.00（enforce=True）→ 今日超限。"""
    now = datetime.now(timezone.utc)
    with SessionLocal() as s:
        metering.save_usage_config(
            s, {"daily_limit_cny": 1.0, "enforce": True, "pricing": PRICING}
        )
        rid = metering.record_usage(
            role="writer", provider="dashscope", model="qwen-plus",
            usage={"prompt_tokens": 100_000, "completion_tokens": 50_000, "total_tokens": 150_000},
            now=now, db=s,
        )
    assert rid is not None
    return rid


# ---------------------------------------------------------------------------
# 1) summary 契约与参数校验
# ---------------------------------------------------------------------------


def test_summary_empty_contract(client):
    res = client.get("/api/usage/summary")
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {
        "generated_at", "currency", "price_unit", "window_days", "utc_offset_hours",
        "budget", "totals", "by_role", "by_model", "by_day", "by_project",
        "project_budgets", "recent",
    }
    assert body["currency"] == "CNY"
    assert body["price_unit"] == "CNY per 1M tokens"
    assert body["window_days"] == 30
    assert body["utc_offset_hours"] == 8.0
    assert body["budget"]["status"] == "unset"
    assert body["budget"]["blocked"] is False
    assert body["budget"]["exceeded"] is False
    assert body["budget"]["enforce"] is True
    assert body["budget"]["daily_limit_cny"] == 0.0
    assert body["totals"] == {
        "calls": 0, "unreported_calls": 0, "unpriced_calls": 0,
        "prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0,
        "cached_tokens": 0, "total_tokens": 0, "cost_cny": 0.0,
    }
    assert body["by_role"] == [] and body["by_model"] == [] and body["recent"] == []
    assert len(body["by_day"]) == 30
    assert all(day["calls"] == 0 and day["cost_cny"] == 0.0 for day in body["by_day"])


@pytest.mark.parametrize("days", [0, 367, 1000])
def test_summary_days_out_of_range_is_422(client, days):
    assert client.get(f"/api/usage/summary?days={days}").status_code == 422


def test_summary_days_bounds_and_non_numeric(client):
    assert client.get("/api/usage/summary?days=1").status_code == 200
    assert len(client.get("/api/usage/summary?days=1").json()["by_day"]) == 1
    assert client.get("/api/usage/summary?days=366").status_code == 200
    assert len(client.get("/api/usage/summary?days=366").json()["by_day"]) == 366
    assert client.get("/api/usage/summary?days=abc").status_code == 422


# ---------------------------------------------------------------------------
# 2) config 读写与校验
# ---------------------------------------------------------------------------


def test_config_defaults(client):
    res = client.get("/api/usage/config")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["daily_limit_cny"] == 0.0
    assert body["monthly_limit_cny"] == 0.0
    assert body["enforce"] is True
    assert body["pricing"] == {}
    assert body["project_budgets"] == {}
    assert body["currency"] == "CNY"
    assert body["price_unit"] == "CNY per 1M tokens"
    assert body["max_days"] == 366
    assert body["utc_offset_hours"] == 8.0


def test_put_config_partial_update_keeps_unset_keys(client):
    r1 = client.put(
        "/api/usage/config",
        json={
            "daily_limit_cny": 20,
            "pricing": {"DashScope:qwen-plus": {"input": 2, "output": 8}},
        },
    )
    assert r1.status_code == 200, r1.text
    cfg = r1.json()
    assert cfg["daily_limit_cny"] == 20.0
    assert cfg["monthly_limit_cny"] == 0.0
    assert cfg["enforce"] is True
    assert cfg["pricing"] == {"dashscope:qwen-plus": {"input": 2.0, "output": 8.0}}

    # 只改月上限：日上限与定价必须保留。
    r2 = client.put("/api/usage/config", json={"monthly_limit_cny": 300})
    assert r2.status_code == 200, r2.text
    cfg2 = r2.json()
    assert cfg2["daily_limit_cny"] == 20.0
    assert cfg2["monthly_limit_cny"] == 300.0
    assert cfg2["pricing"] == {"dashscope:qwen-plus": {"input": 2.0, "output": 8.0}}

    # PUT 只发 enforce → 其余不动。
    r3 = client.put("/api/usage/config", json={"enforce": False})
    assert r3.status_code == 200
    assert r3.json()["daily_limit_cny"] == 20.0
    assert r3.json()["enforce"] is False
    assert client.get("/api/usage/config").json() == r3.json()


def test_put_config_zero_clears_limit_and_returns_to_unset(client):
    client.put("/api/usage/config", json={"daily_limit_cny": 20, "monthly_limit_cny": 100})
    r = client.put("/api/usage/config", json={"daily_limit_cny": 0, "monthly_limit_cny": 0})
    assert r.status_code == 200
    assert r.json()["daily_limit_cny"] == 0.0 and r.json()["monthly_limit_cny"] == 0.0
    assert client.get("/api/usage/summary").json()["budget"]["status"] == "unset"


def test_put_config_rejects_unknown_field_and_bad_numbers(client):
    assert client.put("/api/usage/config", json={"budget": 10}).status_code == 422
    assert client.put("/api/usage/config", json={"daily_limit_cny": -1}).status_code == 422
    assert client.put("/api/usage/config", json={"monthly_limit_cny": -0.01}).status_code == 422
    assert client.put("/api/usage/config", json={"daily_limit_cny": "abc"}).status_code == 422
    assert client.put("/api/usage/config", json={"enforce": "yes"}).status_code == 422


def test_put_config_bad_pricing_is_400_with_reason(client):
    for bad in (
        {"no-colon": {"input": 1, "output": 2}},
        {"dashscope:qwen-plus": {"input": 1}},
        {"dashscope:qwen-plus": {"input": -1, "output": 2}},
        {"dashscope:qwen-plus": {"input": 1, "output": 2, "x": 3}},
    ):
        res = client.put("/api/usage/config", json={"pricing": bad})
        assert res.status_code == 400, (bad, res.text)
        assert isinstance(res.json()["detail"], str) and res.json()["detail"]
    # 校验失败不得落库：配置仍是默认空定价。
    assert client.get("/api/usage/config").json()["pricing"] == {}


def test_put_config_pricing_roundtrip_and_clear(client):
    pricing = {
        "dashscope:qwen-plus": {"input": 2.0, "output": 8.0},
        "dashscope:*": {"input": 1.0, "output": 1.0},
    }
    r = client.put("/api/usage/config", json={"pricing": pricing})
    assert r.status_code == 200, r.text
    assert r.json()["pricing"] == pricing
    assert client.get("/api/usage/config").json()["pricing"] == pricing

    cleared = client.put("/api/usage/config", json={"pricing": {}})
    assert cleared.status_code == 200
    assert cleared.json()["pricing"] == {}


# ---------------------------------------------------------------------------
# 3) 看板数据反映真实计量
# ---------------------------------------------------------------------------


def test_summary_reflects_seeded_paid_and_unpriced_calls(client):
    now = datetime.now(timezone.utc)
    with SessionLocal() as s:
        metering.save_usage_config(s, {"pricing": PRICING})
        metering.record_usage(
            role="writer", provider="dashscope", model="qwen-plus",
            usage={"prompt_tokens": 100_000, "completion_tokens": 50_000, "total_tokens": 150_000},
            stream=False, now=now, db=s,
        )
        metering.record_usage(
            role="assistant", provider="zhipu", model="glm-4-flash",
            usage={"prompt_tokens": 50, "completion_tokens": 25}, now=now, db=s,
        )
        metering.record_usage(
            role="writer", provider="minimax", model="MiniMax-M3.1-Flash-Preview",
            usage=None, stream=True, now=now, db=s,
        )

    body = client.get("/api/usage/summary?days=7").json()
    assert len(body["by_day"]) == 7
    today = body["by_day"][-1]
    assert today["calls"] == 3
    assert today["cost_cny"] == pytest.approx(2.0)
    assert body["totals"]["calls"] == 3
    assert body["totals"]["unpriced_calls"] == 1
    assert body["totals"]["unreported_calls"] == 1
    assert body["totals"]["prompt_tokens"] == 100_050
    assert body["totals"]["completion_tokens"] == 50_025
    assert body["totals"]["cost_cny"] == pytest.approx(2.0)

    by_model = {(m["provider"], m["model"]): m for m in body["by_model"]}
    assert by_model[("dashscope", "qwen-plus")]["priced"] is True
    assert by_model[("dashscope", "qwen-plus")]["cost_cny"] == pytest.approx(2.0)
    assert by_model[("zhipu", "glm-4-flash")]["priced"] is False
    assert by_model[("minimax", "MiniMax-M3.1-Flash-Preview")]["priced"] is False
    assert [r["role"] for r in body["recent"]] == ["writer", "assistant", "writer"]
    assert body["recent"][0]["cost_cny"] is None  # 未上报 → 未计价


# ---------------------------------------------------------------------------
# 4) 预算护栏：四个写生成入口在调模型前 402
# ---------------------------------------------------------------------------


def test_generate_returns_402_when_budget_blocked(client, project_id):
    _seed_over_budget()
    res = client.post("/api/generate", json={"project_id": project_id})
    assert res.status_code == 402, res.text
    detail = res.json()["detail"]
    assert detail["error"] == "budget_exceeded"
    assert detail["scope"] == "daily"
    assert detail["used_cny"] == pytest.approx(2.0)
    assert detail["limit_cny"] == pytest.approx(1.0)
    assert "今日写作预算已用尽" in detail["message"]


def test_all_writer_entrypoints_return_402_when_budget_blocked(client, project_id):
    _seed_over_budget()
    calls = [
        ("/api/generate", {"project_id": project_id}),
        ("/api/generate-stream", {"project_id": project_id}),
        ("/api/generate-loop", {"project_id": project_id}),
        ("/api/regenerate-stream", {"project_id": project_id, "segment_no": 1}),
    ]
    for url, payload in calls:
        res = client.post(url, json=payload)
        assert res.status_code == 402, (url, res.status_code, res.text[:200])
        assert res.json()["detail"]["error"] == "budget_exceeded", url


def test_generate_plan_is_not_blocked_by_budget(client, project_id):
    """`/generate-plan` 只拼提示词、不调模型：不应被预算拦（402 是给模型调用的）。"""
    _seed_over_budget()
    res = client.post("/api/generate-plan", json={"project_id": project_id})
    assert res.status_code != 402, res.text[:200]


def test_enforce_off_means_exceeded_but_not_blocked(client, project_id):
    from app.routers.generation import _ensure_budget

    _seed_over_budget()
    with SessionLocal() as s:
        metering.save_usage_config(s, {"enforce": False})
        st = metering.budget_status(s)
        assert st["exceeded"] is True and st["blocked"] is False
        _ensure_budget(s)  # 不抛：仅提醒、不拦截

        metering.save_usage_config(s, {"enforce": True})
        with pytest.raises(HTTPException) as ei:
            _ensure_budget(s)
        assert ei.value.status_code == 402
        assert ei.value.detail["error"] == "budget_exceeded"


def test_no_budget_means_gate_is_noop(client, project_id):
    """默认（未设任何预算）→ 护栏函数不抛，与阶段 B 之前等价。"""
    from app.routers.generation import _ensure_budget

    with SessionLocal() as s:
        assert metering.get_usage_config(s)["daily_limit_cny"] == 0.0
        _ensure_budget(s)


# ---------------------------------------------------------------------------
# 5) 按项目维度的预算（阶段 B 扩展）：配置 + 402 + usage_scope 接线
# ---------------------------------------------------------------------------


def test_put_config_project_budgets_roundtrip_and_validation(client, project_id):
    res = client.put(
        "/api/usage/config",
        json={
            "project_budgets": {
                str(project_id): {"daily_limit_cny": 5, "monthly_limit_cny": 0},
            }
        },
    )
    assert res.status_code == 200, res.text
    cfg = res.json()
    assert cfg["project_budgets"] == {
        str(project_id): {"daily_limit_cny": 5.0, "monthly_limit_cny": 0.0}
    }
    assert client.get("/api/usage/config").json()["project_budgets"] == cfg["project_budgets"]

    # 只改全局日上限：项目预算保留。
    r2 = client.put("/api/usage/config", json={"daily_limit_cny": 20})
    assert r2.status_code == 200
    assert r2.json()["project_budgets"] == cfg["project_budgets"]
    assert r2.json()["daily_limit_cny"] == 20.0

    # 坏键 / 坏值 → 400；不落库。
    for bad in (
        {"abc": {"daily_limit_cny": 1}},
        {"0": {"daily_limit_cny": 1}},
        {str(project_id): {"daily_limit_cny": -1}},
        {str(project_id): {"daily_limit_cny": 1, "x": 2}},
        {str(project_id): "no"},
    ):
        r = client.put("/api/usage/config", json={"project_budgets": bad})
        assert r.status_code == 400, (bad, r.text)
    assert client.get("/api/usage/config").json()["project_budgets"] == cfg["project_budgets"]

    # 全 0 条目归一化移除；{} 清空。
    r3 = client.put(
        "/api/usage/config",
        json={"project_budgets": {str(project_id): {"daily_limit_cny": 0, "monthly_limit_cny": 0}}},
    )
    assert r3.status_code == 200
    assert r3.json()["project_budgets"] == {}


def test_generate_returns_402_when_project_budget_exceeded(client, project_id):
    """全局未设上限，只给本项目设 ¥1 日上限：花费 ¥2 后 /api/generate 402（scope=project_daily）。"""
    now = datetime.now(timezone.utc)
    with SessionLocal() as s:
        metering.save_usage_config(
            s,
            {
                "enforce": True,
                "pricing": PRICING,
                "project_budgets": {str(project_id): {"daily_limit_cny": 1.0, "monthly_limit_cny": 0}},
            },
        )
        rid = metering.record_usage(
            role="writer", provider="dashscope", model="qwen-plus",
            usage={"prompt_tokens": 100_000, "completion_tokens": 50_000},
            project_id=project_id, now=now, db=s,
        )
    assert rid is not None

    res = client.post("/api/generate", json={"project_id": project_id})
    assert res.status_code == 402, res.text
    detail = res.json()["detail"]
    assert detail["error"] == "budget_exceeded"
    assert detail["scope"] == "project_daily"
    assert detail["project_id"] == project_id
    assert detail["used_cny"] == pytest.approx(2.0)
    assert detail["limit_cny"] == pytest.approx(1.0)
    assert "本项目" in detail["message"]
    for url, payload in (
        ("/api/generate-stream", {"project_id": project_id}),
        ("/api/generate-loop", {"project_id": project_id}),
        ("/api/regenerate-stream", {"project_id": project_id, "segment_no": 1}),
    ):
        r = client.post(url, json=payload)
        assert r.status_code == 402, (url, r.text[:200])
        assert r.json()["detail"]["scope"] == "project_daily", url


def test_other_project_is_not_blocked_by_this_projects_budget(client, project_id):
    """项目的花费/上限不影响别的项目：本项目超限时，另一个空项目不被 402 拦。"""
    now = datetime.now(timezone.utc)
    with SessionLocal() as s:
        metering.save_usage_config(
            s,
            {
                "enforce": True,
                "pricing": PRICING,
                "project_budgets": {str(project_id): {"daily_limit_cny": 1.0}},
            },
        )
        metering.record_usage(
            role="writer", provider="dashscope", model="qwen-plus",
            usage={"prompt_tokens": 100_000, "completion_tokens": 50_000},
            project_id=project_id, now=now, db=s,
        )
        other = Project(title="usage-api-test-other", genre="都市")
        s.add(other)
        s.commit()
        other_id = int(other.id)
    try:
        with SessionLocal() as s:
            st = metering.budget_status(s, project_id=other_id)
            # 未设上限（别的项目的预算不会摊到它头上）→ unset，且不拦截。
            assert st["status"] == "unset" and st["blocked"] is False
            from app.routers.generation import _ensure_budget

            _ensure_budget(s, other_id)  # 不抛：别的项目不受本项目的项目预算约束
    finally:
        with SessionLocal() as s:
            s.query(Generation).filter(Generation.project_id == other_id).delete(synchronize_session=False)
            s.query(Project).filter(Project.id == other_id).delete(synchronize_session=False)
            s.commit()


def test_generate_sets_usage_scope_for_project_and_source(client, project_id, monkeypatch):
    """阶段 B 扩展：/generate 调引擎期间 contextvar 带 project_id 与 source=generate。"""
    from app.methods import auto as pack_auto
    from app.routers import generation as generation_mod

    captured: dict = {}

    def fake_generate(db, proj, **kwargs):
        captured["ctx"] = metering.current_usage_context()
        return {
            "segment_no": 1,
            "system_prompt": "",
            "user_prompt": "",
            "constraints": {},
            "rag_context": [],
        }

    monkeypatch.setattr(generation_mod, "generate_next_segment", fake_generate)
    monkeypatch.setattr(generation_mod, "_to_generation_out", lambda gen, *a, **k: {"id": gen.id})
    monkeypatch.setattr(pack_auto, "maybe_start_after_quality", lambda *a, **k: None)
    with SessionLocal() as s:
        s.add(Generation(project_id=project_id, text="正文", segment_no=1))
        s.commit()

    res = client.post("/api/generate", json={"project_id": project_id, "fast": True})
    assert res.status_code == 200, res.text
    assert captured["ctx"] == {"project_id": project_id, "source": "generate"}
    assert metering.current_usage_context() == {}  # 退出后恢复，不串到下一个请求


def test_generate_stream_sets_usage_scope_inside_generator(client, monkeypatch):
    """流式生成器在独立线程里跑：上下文必须在生成器内部设置（project_id + source）。"""
    from app.generation import engine as engine_mod
    from app.methods import auto as pack_auto

    with SessionLocal() as s:
        short = Project(title="usage-api-test-stream", genre="都市", work_type="short")
        s.add(short)
        s.commit()
        pid = int(short.id)

    captured: dict = {}

    def fake_stream(db, proj, **kwargs):
        captured["ctx"] = metering.current_usage_context()
        yield {"type": "done", "segment_no": 1}

    monkeypatch.setattr(engine_mod, "generate_next_segment_stream", fake_stream)
    monkeypatch.setattr(pack_auto, "maybe_start_after_quality", lambda *a, **k: None)
    try:
        res = client.post("/api/generate-stream", json={"project_id": pid, "fast": True})
        assert res.status_code == 200, res.text
        assert captured.get("ctx") == {"project_id": pid, "source": "generate-stream"}
    finally:
        with SessionLocal() as s:
            s.query(Generation).filter(Generation.project_id == pid).delete(synchronize_session=False)
            s.query(Project).filter(Project.id == pid).delete(synchronize_session=False)
            s.commit()
