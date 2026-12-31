# -*- coding: utf-8 -*-
"""阶段 B · LLM 计量与预算护栏验收测试（核心逻辑，直接对 ``app.llm.metering`` 断言）。

口径（不是照抄实现）：

* **定价**：单位「元 / 百万 token」；键 ``渠道:模型``（渠道小写），``渠道:*`` 通配；
  未配单价 → ``cost_cny = NULL``（不是 0 元）；非法配置严格拒绝（PUT 400）、宽容读跳过；
* **计量**：``record_usage`` 一行一次调用；显式 ``now`` 决定 ``usage_date``（按
  ``usage_utc_offset_hours`` 换算，不是 UTC 日）；``usage=None`` 仍记一行（未上报）；
  ``usage_scope`` 提供 project_id / source；写入失败只告警返回 None、绝不抛；
* **预算**：默认（未设上限）``status="unset"``、不拦；``enforce`` 开 + 超限 → ``blocked``；
  ``enforce`` 关 → ``exceeded`` 但不拦；只统计有价行（未计价不参与累计）；
  月上限与日上限各自独立判定，`scope` 先报 daily；跨月/跨日按本地日期切分；
* **pre_call_guard**：未设预算不拦；blocked 抛 ``BudgetExceededError``（RuntimeError 子类，
  payload 带 ``error=budget_exceeded``）；
* **汇总**：``by_day`` 补零到 days 天、``totals`` 与 by_day 同口径、``recent`` 全窗口倒序、
  ``by_model[].priced`` 反映**当前**定价表；``days`` 越界抛 ValueError。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402

from app.db import SessionLocal, engine  # noqa: E402
from app.llm import metering  # noqa: E402
from app.models import AppSetting, LlmUsageEvent  # noqa: E402

#: UTC 2026-12-25 04:00 = 东八区 2026-12-25 12:00（与默认 offset 8 配套）。
NOW = datetime(2026, 12, 25, 4, 0, 0, tzinfo=timezone.utc)
#: 东八区 2026-12-24 23:00（UTC 15:00）——验证按本地日切而不是 UTC 日切。
LATE_NIGHT_LOCAL_24 = datetime(2026, 12, 24, 15, 0, 0, tzinfo=timezone.utc)

PRICING = {"dashscope:qwen-plus": {"input": 10.0, "output": 20.0}}


def _wipe(session) -> None:
    session.query(LlmUsageEvent).delete()
    session.query(AppSetting).filter(AppSetting.key.like("usage.%")).delete(synchronize_session=False)
    session.commit()


@pytest.fixture()
def db():
    """干净的表 + 会话：只动 usage.* 键与 llm_usage_events 行，不碰别的表。"""
    AppSetting.__table__.create(bind=engine, checkfirst=True)
    LlmUsageEvent.__table__.create(bind=engine, checkfirst=True)
    session = SessionLocal()
    _wipe(session)
    try:
        yield session
    finally:
        _wipe(session)
        session.close()


def _record(db, **kwargs):
    """写一条默认的 priced 用量（prompt 100000 / completion 50000 → ¥2.00）。"""
    params = dict(
        role="writer",
        provider="dashscope",
        model="qwen-plus",
        usage={"prompt_tokens": 100000, "completion_tokens": 50000, "total_tokens": 150000},
        now=NOW,
        db=db,
    )
    params.update(kwargs)
    rid = metering.record_usage(**params)
    assert rid is not None, "record_usage 不应失败"
    return rid


def _set_pricing(db):
    metering.save_usage_config(db, {"pricing": PRICING})


# ---------------------------------------------------------------------------
# 1) 定价校验 / 解析 / 查价 / 估算
# ---------------------------------------------------------------------------


def test_validate_pricing_normalizes_provider_case_and_accepts_wildcard():
    out = metering.validate_pricing(
        {
            "DashScope:qwen-plus": {"input": 2, "output": 8},
            "dashscope:*": {"input": 1, "output": 1.5},
        }
    )
    assert out == {
        "dashscope:qwen-plus": {"input": 2.0, "output": 8.0},
        "dashscope:*": {"input": 1.0, "output": 1.5},
    }
    assert metering.validate_pricing({}) == {}


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-dict",
        {"no-colon": {"input": 1, "output": 1}},
        {":qwen": {"input": 1, "output": 1}},
        {"dashscope:": {"input": 1, "output": 1}},
        {"dashscope:qwen-plus": {"input": 1}},
        {"dashscope:qwen-plus": {"output": 1}},
        {"dashscope:qwen-plus": {"input": -1, "output": 1}},
        {"dashscope:qwen-plus": {"input": 1, "output": -0.5}},
        {"dashscope:qwen-plus": {"input": "cheap", "output": 1}},
        {"dashscope:qwen-plus": {"input": True, "output": 1}},
        {"dashscope:qwen-plus": {"input": 1, "output": 1, "extra": 2}},
        {"dashscope:qwen-plus": [1, 2]},
    ],
)
def test_validate_pricing_rejects_bad_shapes(bad):
    with pytest.raises(ValueError):
        metering.validate_pricing(bad)


def test_parse_pricing_drops_bad_items_and_keeps_good():
    raw = {
        "DashScope:qwen-plus": {"input": 2, "output": 8},
        "bad-key": {"input": 1, "output": 1},
        "dashscope:qwen-max": {"input": -1, "output": 3},
    }
    assert metering.parse_pricing(raw) == {"dashscope:qwen-plus": {"input": 2.0, "output": 8.0}}
    assert metering.parse_pricing(None) == {}
    assert metering.parse_pricing('{"dashscope:*": {"input": 1, "output": 2}}') == {
        "dashscope:*": {"input": 1.0, "output": 2.0}
    }


def test_price_for_exact_then_wildcard_then_miss():
    pricing = {
        "dashscope:qwen-plus": {"input": 10.0, "output": 20.0},
        "dashscope:*": {"input": 1.0, "output": 2.0},
    }
    assert metering.price_for(pricing, "DashScope", "qwen-plus") == (10.0, 20.0)
    assert metering.price_for(pricing, "dashscope", "other-model") == (1.0, 2.0)
    assert metering.price_for(pricing, "zhipu", "glm-4-flash") is None
    assert metering.price_for({}, "dashscope", "qwen-plus") is None
    assert metering.price_for(pricing, "", "qwen-plus") is None


def test_estimate_cost_is_per_million_tokens_and_returns_none_when_unpriced():
    assert metering.estimate_cost_cny(100_000, 50_000, (10.0, 20.0)) == 2.0
    assert metering.estimate_cost_cny(1_000, 1_000, (3.0, 6.0)) == 0.009
    assert metering.estimate_cost_cny(100, 50, None) is None
    assert metering.estimate_cost_cny(None, 50, (10.0, 20.0)) is None
    assert metering.estimate_cost_cny(100, None, (10.0, 20.0)) is None
    # 0 价格是合法的「免费模型」：应算出 0.0 而不是 None（有价、只是 0 元）。
    assert metering.estimate_cost_cny(100_000, 50_000, (0.0, 0.0)) == 0.0


def test_local_date_uses_configured_offset_not_utc_day():
    # UTC 24 日 16:00 → +8h 即 25 日 00:00（跨日）。
    boundary = datetime(2026, 12, 24, 16, 0, 0, tzinfo=timezone.utc)
    assert metering.local_date(boundary, offset_hours=8) == "2026-12-25"
    assert metering.local_date(boundary - timedelta(seconds=1), offset_hours=8) == "2026-12-24"
    # 负偏移（如纽约）：UTC 25 日 03:00 → -5h 为 24 日 22:00。
    utc_morning = datetime(2026, 12, 25, 3, 0, 0, tzinfo=timezone.utc)
    assert metering.local_date(utc_morning, offset_hours=-5) == "2026-12-24"
    # naive datetime 按 UTC 解释，不按本地进程时区。
    assert metering.local_date(datetime(2026, 12, 24, 16, 0, 0), offset_hours=8) == "2026-12-25"


# ---------------------------------------------------------------------------
# 2) 计量写入
# ---------------------------------------------------------------------------


def test_record_usage_writes_row_with_cost_and_scope_context(db):
    _set_pricing(db)
    with metering.usage_scope(project_id=42, source="generate-stream"):
        rid = metering.record_usage(
            role="writer",
            provider="dashscope",
            model="qwen-plus",
            usage={
                "prompt_tokens": 100_000,
                "completion_tokens": 50_000,
                "total_tokens": 150_000,
                "reasoning_tokens": 7_000,
                "cached_tokens": 3_000,
            },
            stream=True,
            finish_reason="stop",
            now=NOW,
            db=db,
        )
    assert rid is not None
    row = db.get(LlmUsageEvent, rid)
    db.refresh(row)
    assert row.role == "writer"
    assert row.provider == "dashscope"
    assert row.model == "qwen-plus"
    assert row.project_id == 42
    assert row.source == "generate-stream"
    assert row.prompt_tokens == 100_000
    assert row.completion_tokens == 50_000
    assert row.reasoning_tokens == 7_000
    assert row.cached_tokens == 3_000
    assert row.total_tokens == 150_000
    assert row.cost_cny == pytest.approx(2.0)
    assert row.usage_date == "2026-12-25"
    assert row.stream is True
    assert row.finish_reason == "stop"


def test_record_usage_context_is_restored_after_scope_exits():
    assert metering.current_usage_context() == {}
    with metering.usage_scope(project_id=5, source="generate"):
        assert metering.current_usage_context() == {"project_id": 5, "source": "generate"}
        with metering.usage_scope(source="inner"):
            assert metering.current_usage_context() == {"project_id": 5, "source": "inner"}
    assert metering.current_usage_context() == {}


def test_record_usage_unpriced_model_has_null_cost_not_zero(db):
    rid = _record(db)  # 没配单价
    row = db.get(LlmUsageEvent, rid)
    db.refresh(row)
    assert row.cost_cny is None
    assert row.total_tokens == 150_000  # token 照记


def test_record_usage_without_usage_still_records_an_unreported_call(db):
    rid = metering.record_usage(
        role="writer", provider="minimax", model="MiniMax-M3.1-Flash-Preview",
        usage=None, stream=True, now=NOW, db=db,
    )
    assert rid is not None
    row = db.get(LlmUsageEvent, rid)
    db.refresh(row)
    assert row.prompt_tokens is None and row.completion_tokens is None
    assert row.total_tokens is None
    assert row.cost_cny is None
    assert row.usage_date == "2026-12-25"


def test_record_usage_local_day_boundary_uses_offset(db):
    rid = _record(db, now=LATE_NIGHT_LOCAL_24)
    row = db.get(LlmUsageEvent, rid)
    db.refresh(row)
    # UTC 是 24 日 15:00，但东八区已是 24 日 23:00 → usage_date 24 日（不是 25 日）。
    assert row.usage_date == "2026-12-24"
    boundary = datetime(2026, 12, 24, 16, 0, 0, tzinfo=timezone.utc)
    rid2 = _record(db, now=boundary)
    assert db.get(LlmUsageEvent, rid2).usage_date == "2026-12-25"


def test_record_usage_swallows_failures_and_returns_none():
    class BrokenSession:
        def get(self, *a, **kw):
            raise RuntimeError("db down")

    # 注入坏会话：计量失败不得抛异常（旁路写入）。
    assert metering.record_usage(
        role="writer", provider="dashscope", model="qwen-plus",
        usage={"prompt_tokens": 1, "completion_tokens": 1}, db=BrokenSession(),
    ) is None


# ---------------------------------------------------------------------------
# 3) 预算状态与护栏
# ---------------------------------------------------------------------------


def test_budget_status_unset_by_default_and_registers_no_limits(db):
    _record(db)
    st = metering.budget_status(db, now=NOW)
    assert st["status"] == "unset"
    assert st["daily_limit_cny"] == 0.0 and st["monthly_limit_cny"] == 0.0
    assert st["exceeded"] is False and st["blocked"] is False
    assert st["today_used_cny"] == 0.0  # 未计价的行（cost NULL）不计入金额
    assert st["daily_remaining_cny"] is None and st["monthly_remaining_cny"] is None


def test_budget_daily_exceeded_blocks_when_enforce_on(db):
    _set_pricing(db)
    metering.save_usage_config(db, {"daily_limit_cny": 1.0, "enforce": True})
    _record(db)  # ¥2.00 > ¥1.00

    st = metering.budget_status(db, now=NOW)
    assert st["today_used_cny"] == pytest.approx(2.0)
    assert st["exceeded"] is True and st["blocked"] is True
    assert st["scope"] == "daily" and st["exceeded_scopes"] == ["daily"]
    assert st["status"] == "blocked"
    assert st["daily_remaining_cny"] == pytest.approx(-1.0)


def test_budget_exceeded_without_enforce_is_not_blocked(db):
    _set_pricing(db)
    metering.save_usage_config(db, {"daily_limit_cny": 1.0, "enforce": False})
    _record(db)

    st = metering.budget_status(db, now=NOW)
    assert st["exceeded"] is True and st["blocked"] is False
    assert st["status"] == "exceeded"
    # 未拦截 → pre_call_guard 不抛。
    metering.pre_call_guard("writer")


def test_budget_below_limit_is_ok(db):
    _set_pricing(db)
    metering.save_usage_config(db, {"daily_limit_cny": 5.0, "monthly_limit_cny": 50.0})
    _record(db)  # ¥2.00 / ¥5.00
    st = metering.budget_status(db, now=NOW)
    assert st["status"] == "ok"
    assert st["exceeded"] is False and st["blocked"] is False
    assert st["daily_remaining_cny"] == pytest.approx(3.0)


def test_budget_monthly_scope_and_other_months_not_counted(db):
    _set_pricing(db)
    metering.save_usage_config(db, {"monthly_limit_cny": 1.0, "daily_limit_cny": 0.0})
    # 上个月 ¥2.00：不计入本月。
    _record(db, now=datetime(2026, 11, 30, 4, 0, 0, tzinfo=timezone.utc))
    st = metering.budget_status(db, now=NOW)
    assert st["month_used_cny"] == pytest.approx(0.0)
    assert st["status"] == "ok"
    # 本月两笔（12-10 / 12-25）各 ¥2.00 → 月累计 ¥4.00 > ¥1.00，且无日上限 → scope=monthly。
    _record(db, now=datetime(2026, 12, 10, 4, 0, 0, tzinfo=timezone.utc))
    _record(db)
    st = metering.budget_status(db, now=NOW)
    assert st["month_used_cny"] == pytest.approx(4.0)
    assert st["exceeded"] is True and st["blocked"] is True
    assert st["scope"] == "monthly"
    assert st["today_used_cny"] == pytest.approx(2.0)


def test_budget_ignores_unpriced_calls(db):
    # 未配单价 → cost_cny 为 NULL；设了 ¥0.01 日预算也不该被「0 元」触发。
    metering.save_usage_config(db, {"daily_limit_cny": 0.01, "enforce": True})
    _record(db)
    st = metering.budget_status(db, now=NOW)
    assert st["today_used_cny"] == 0.0
    assert st["blocked"] is False


def test_pre_call_guard_raises_budget_exceeded_with_payload(db, monkeypatch):
    # 钉住「现在」：`pre_call_guard` 读真实时钟，而本文件的数据都记在 NOW 那天。
    # 不钉住的话这条用例只在「本地日 == 2026-12-25」当天才绿（跨日即红的时间炸弹）。
    monkeypatch.setattr(metering, "_utcnow", lambda: NOW)
    _set_pricing(db)
    metering.save_usage_config(db, {"daily_limit_cny": 1.0, "enforce": True})
    _record(db)

    with pytest.raises(metering.BudgetExceededError) as ei:
        metering.pre_call_guard("writer")
    err = ei.value
    assert isinstance(err, RuntimeError)  # 既有 except RuntimeError 兜底链不会漏接
    payload = err.as_dict()
    assert payload["error"] == "budget_exceeded"
    assert payload["scope"] == "daily"
    assert payload["used_cny"] == pytest.approx(2.0)
    assert payload["limit_cny"] == pytest.approx(1.0)
    assert "今日写作预算" in payload["message"]


def test_pre_call_guard_is_noop_when_no_budget(db):
    _record(db)
    metering.pre_call_guard("writer")  # 不抛即通过


def test_monthly_payload_message_names_month_scope(db, monkeypatch):
    # 与 daily 用例同理：`pre_call_guard` 读真实时钟，必须钉到数据所在那一天。
    # 否则跨本地月边界（东八区跨年）时月口径查不到 2026-12 的行 → 不抛（已真踩）。
    monkeypatch.setattr(metering, "_utcnow", lambda: NOW)
    _set_pricing(db)
    metering.save_usage_config(db, {"monthly_limit_cny": 1.0, "enforce": True})
    _record(db, now=datetime(2026, 12, 10, 4, 0, 0, tzinfo=timezone.utc))
    _record(db)
    with pytest.raises(metering.BudgetExceededError) as ei:
        metering.pre_call_guard("writer")
    payload = ei.value.as_dict()
    assert payload["scope"] == "monthly"
    assert "本月写作预算" in payload["message"]


# ---------------------------------------------------------------------------
# 4) 看板汇总
# ---------------------------------------------------------------------------


def test_usage_summary_aggregates_by_day_role_model_and_recent(db):
    _set_pricing(db)
    # 25 日：writer/priced（¥2.00）+ assistant/unpriced（有 usage 无单价）
    _record(db)
    metering.record_usage(
        role="assistant", provider="zhipu", model="glm-4-flash",
        usage={"prompt_tokens": 50, "completion_tokens": 25}, now=NOW, db=db,
    )
    # 24 日：writer 流式未上报 usage
    metering.record_usage(
        role="writer", provider="dashscope", model="qwen-plus",
        usage=None, stream=True, now=LATE_NIGHT_LOCAL_24, db=db,
    )
    # 窗口外（10-20，早于 30 天窗口起点 11-26）：只进 recent，不进窗口聚合
    metering.record_usage(
        role="assistant", provider="zhipu", model="glm-4-flash",
        usage={"prompt_tokens": 500, "completion_tokens": 100},
        now=datetime(2026, 10, 20, 4, 0, 0, tzinfo=timezone.utc), db=db,
    )

    s = metering.usage_summary(db, days=30, now=NOW)
    assert s["currency"] == "CNY"
    assert s["window_days"] == 30
    assert s["generated_at"] == NOW.isoformat()

    # 补零到 30 天、升序、最后一天 = 今天（本地日）
    assert len(s["by_day"]) == 30
    assert s["by_day"][0]["date"] == "2026-11-26"
    assert s["by_day"][-1]["date"] == "2026-12-25"
    assert s["by_day"][-1]["calls"] == 2
    assert s["by_day"][-1]["cost_cny"] == pytest.approx(2.0)
    assert s["by_day"][-2]["date"] == "2026-12-24"
    assert s["by_day"][-2]["calls"] == 1 and s["by_day"][-2]["unreported_calls"] == 1
    zero_day = s["by_day"][0]
    assert zero_day["calls"] == 0 and zero_day["cost_cny"] == 0.0

    t = s["totals"]
    assert t["calls"] == 3  # 窗口内 3 条（窗口外那条不算）
    assert t["prompt_tokens"] == 100_050
    assert t["completion_tokens"] == 50_025
    assert t["total_tokens"] == 150_075
    assert t["cost_cny"] == pytest.approx(2.0)
    assert t["unpriced_calls"] == 1  # assistant 有 usage 但无单价
    assert t["unreported_calls"] == 1  # 流式未上报

    by_model = {(m["provider"], m["model"]): m for m in s["by_model"]}
    assert by_model[("dashscope", "qwen-plus")]["priced"] is True
    assert by_model[("dashscope", "qwen-plus")]["calls"] == 2
    assert by_model[("dashscope", "qwen-plus")]["cost_cny"] == pytest.approx(2.0)
    assert by_model[("zhipu", "glm-4-flash")]["priced"] is False
    assert by_model[("zhipu", "glm-4-flash")]["cost_cny"] == 0.0

    by_role = {r["role"]: r for r in s["by_role"]}
    assert by_role["writer"]["calls"] == 2
    assert by_role["assistant"]["calls"] == 1

    # recent 是全局最近 20 条（含窗口外），按 id 倒序（后写入的在前）
    assert len(s["recent"]) == 4
    ids = [r["id"] for r in s["recent"]]
    assert ids == sorted(ids, reverse=True)
    assert s["recent"][0]["usage_date"] == "2026-10-20"  # 最后写入的那条（窗口外）
    assert s["recent"][-1]["usage_date"] == "2026-12-25"  # 最早写入的那条


def test_usage_summary_priced_flag_follows_current_pricing(db):
    _record(db)  # 无单价 → cost NULL
    s = metering.usage_summary(db, days=7, now=NOW)
    assert s["by_model"][0]["priced"] is False
    assert s["totals"]["unpriced_calls"] == 1
    # 事后补单价：历史行不重算（cost 仍 NULL），但 priced 标记按当前定价表 → True
    _set_pricing(db)
    s2 = metering.usage_summary(db, days=7, now=NOW)
    assert s2["by_model"][0]["priced"] is True
    assert s2["totals"]["cost_cny"] == 0.0
    assert s2["recent"][0]["cost_cny"] is None


def test_usage_summary_budget_block_is_reflected(db):
    _set_pricing(db)
    metering.save_usage_config(db, {"daily_limit_cny": 1.0, "enforce": True})
    _record(db)
    s = metering.usage_summary(db, days=7, now=NOW)
    assert s["budget"]["status"] == "blocked"
    assert s["budget"]["blocked"] is True
    assert s["budget"]["scope"] == "daily"
    assert s["budget"]["today"] == "2026-12-25"
    assert s["budget"]["month"] == "2026-12"


@pytest.mark.parametrize("bad_days", [0, -1, 367, True, "30", 1.5, None])
def test_usage_summary_rejects_bad_days(db, bad_days):
    with pytest.raises(ValueError):
        metering.usage_summary(db, days=bad_days, now=NOW)


# ---------------------------------------------------------------------------
# 5) provider 出口接线（_budget_guard / _meter_usage / role 标签）
# ---------------------------------------------------------------------------


def _stub_provider(role: str = "writer"):
    from app.llm import provider as provider_mod

    class _Stub(provider_mod.OpenAICompatibleChatProvider):
        label = "DashScope"

    p = _Stub("k", "http://unit.test/v1", "qwen-plus")
    p.usage_role = role
    return p


def test_provider_guard_runs_before_any_http_request(monkeypatch):
    import urllib.request

    from app.llm import provider as provider_mod

    p = _stub_provider()
    hits = {"urlopen": 0}

    def fake_guard():
        raise metering.BudgetExceededError({"error": "budget_exceeded", "message": "预算用尽"})

    monkeypatch.setattr(p, "_budget_guard", fake_guard)
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda *a, **kw: hits.__setitem__("urlopen", hits["urlopen"] + 1),
    )
    with pytest.raises(metering.BudgetExceededError):
        p.complete_message([{"role": "user", "content": "hi"}])
    assert hits["urlopen"] == 0
    gen = p.stream_chat_events("sys", "usr")
    with pytest.raises(metering.BudgetExceededError):
        next(gen)
    assert hits["urlopen"] == 0
    assert provider_mod is not None


def test_provider_budget_guard_blocks_only_when_blocked(db, monkeypatch):
    # 同上：钉住「现在」，避免跨日变红。
    monkeypatch.setattr(metering, "_utcnow", lambda: NOW)
    _set_pricing(db)
    p = _stub_provider("writer")
    p._budget_guard()  # 未设预算 → 直接通过

    metering.save_usage_config(db, {"daily_limit_cny": 1.0, "enforce": True})
    _record(db)  # ¥2.00 → 超限
    with pytest.raises(metering.BudgetExceededError) as ei:
        p._budget_guard()
    assert ei.value.as_dict()["error"] == "budget_exceeded"

    metering.save_usage_config(db, {"enforce": False})
    p._budget_guard()  # 关闭拦截 → 不抛


def test_provider_meter_usage_records_role_label_and_stream_flag(db):
    _set_pricing(db)
    p = _stub_provider("writer")
    p._meter_usage(
        usage={"prompt_tokens": 100_000, "completion_tokens": 50_000, "total_tokens": 150_000},
        model="qwen-plus",
        stream=True,
        finish_reason="stop",
    )
    with SessionLocal() as s:
        rows = s.query(LlmUsageEvent).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.role == "writer"
    assert row.provider == "dashscope"  # label 小写
    assert row.model == "qwen-plus"
    assert row.stream is True
    assert row.finish_reason == "stop"
    assert row.cost_cny == pytest.approx(2.0)


def test_complete_message_success_flows_to_metering(db, monkeypatch):
    import json
    import urllib.request

    payload = {
        "choices": [{"finish_reason": "stop", "message": {"content": "正文"}}],
        "usage": {"prompt_tokens": 1_000, "completion_tokens": 200, "total_tokens": 1_200},
    }
    raw = json.dumps(payload).encode("utf-8")

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    p = _stub_provider("writer")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: _Resp())
    monkeypatch.setattr(p, "_read_body", lambda resp, deadline: (raw, None))

    out = p.complete_message([{"role": "user", "content": "hi"}])
    assert out["content"] == "正文"

    with SessionLocal() as s:
        row = s.query(LlmUsageEvent).order_by(LlmUsageEvent.id.desc()).first()
    assert row is not None
    assert row.role == "writer" and row.provider == "dashscope"
    assert row.prompt_tokens == 1_000 and row.completion_tokens == 200 and row.total_tokens == 1_200
    assert row.stream is False and row.finish_reason == "stop" and row.model == "qwen-plus"
    assert row.cost_cny is None  # 本次没配单价 → 未计价（不是 0）


def test_tag_usage_role_marks_wrapper_and_nested_channels():
    from app.llm import provider as provider_mod

    class _Inner:
        pass

    class _Wrap:
        channels = [("primary", _Inner()), ("fallback", _Inner())]

    wrap = _Wrap()
    provider_mod._tag_usage_role(wrap, "kg_extract")
    assert wrap.usage_role == "kg_extract"
    assert all(inner.usage_role == "kg_extract" for _, inner in wrap.channels)

    class _Frozen:
        def __setattr__(self, key, value):
            raise TypeError("frozen")

    provider_mod._tag_usage_role(_Frozen(), "writer")  # 标签失败不得抛


# ---------------------------------------------------------------------------
# 6) 按项目维度的预算（阶段 B 扩展）
# ---------------------------------------------------------------------------


def _seed_project(db, pid: int, title: str | None = None) -> None:
    """建一个真实 Project 行（summary 要查项目标题）；用完由 _wipe_projects 清理。"""
    from app.models import Project

    Project.__table__.create(bind=engine, checkfirst=True)
    if db.get(Project, pid) is None:
        db.add(Project(id=pid, title=title or f"项目{pid}"))
        db.commit()


def _wipe_projects(db) -> None:
    from app.models import Project

    db.query(Project).filter(Project.id.in_([701, 702, 703])).delete(synchronize_session=False)
    db.commit()


def test_validate_project_budgets_normalizes_and_drops_zero_entries():
    out = metering.validate_project_budgets(
        {
            "12": {"daily_limit_cny": 5, "monthly_limit_cny": 50},
            "007": {"daily_limit_cny": 1.5},          # 月上限省略 = 0；前导零归一成 7
            "9": {"daily_limit_cny": 0, "monthly_limit_cny": 0},  # 全 0 = 不设限制 → 移除
        }
    )
    assert out == {
        "12": {"daily_limit_cny": 5.0, "monthly_limit_cny": 50.0},
        "7": {"daily_limit_cny": 1.5, "monthly_limit_cny": 0.0},
    }
    assert metering.validate_project_budgets({}) == {}


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-dict",
        {"abc": {"daily_limit_cny": 1}},
        {"0": {"daily_limit_cny": 1}},
        {"-3": {"daily_limit_cny": 1}},
        {"12": "no"},
        {"12": {"daily_limit_cny": -1}},
        {"12": {"monthly_limit_cny": "x"}},
        {"12": {"daily_limit_cny": True}},
        {"12": {"daily_limit_cny": 1, "shared": 2}},
    ],
)
def test_validate_project_budgets_rejects_bad_shapes(bad):
    with pytest.raises(ValueError):
        metering.validate_project_budgets(bad)


def test_parse_project_budgets_drops_bad_items():
    raw = {
        "12": {"daily_limit_cny": 5, "monthly_limit_cny": 50},
        "bad": {"daily_limit_cny": 1},
        "13": {"daily_limit_cny": -1},
    }
    assert metering.parse_project_budgets(raw) == {
        "12": {"daily_limit_cny": 5.0, "monthly_limit_cny": 50.0}
    }
    assert metering.parse_project_budgets(None) == {}


def test_project_budget_blocks_only_that_project(db):
    _set_pricing(db)
    metering.save_usage_config(
        db,
        {
            "enforce": True,
            "project_budgets": {"701": {"daily_limit_cny": 1.0, "monthly_limit_cny": 0}},
        },
    )
    _record(db, project_id=701)  # 项目 701 今日 ¥2.00 > ¥1.00（全局未设上限）
    _record(db, project_id=702)  # 项目 702 也有花费，但没设项目上限

    st701 = metering.budget_status(db, now=NOW, project_id=701)
    assert st701["status"] == "blocked"
    assert st701["blocked"] is True and st701["exceeded"] is True
    assert st701["scope"] == "project_daily"
    assert st701["exceeded_scopes"] == ["project_daily"]
    proj = st701["project"]
    assert proj["project_id"] == 701
    assert proj["today_used_cny"] == pytest.approx(2.0)  # 不含 702 的花费
    assert proj["daily_limit_cny"] == pytest.approx(1.0)
    assert proj["blocked"] is True and proj["scope"] == "project_daily"

    st702 = metering.budget_status(db, now=NOW, project_id=702)
    assert st702["status"] == "unset"  # 702 没有任何上限（全局未设 + 项目未设）
    assert st702["blocked"] is False
    assert st702["scope"] is None
    assert st702["project"]["today_used_cny"] == pytest.approx(2.0)
    assert st702["project"]["daily_limit_cny"] == 0.0

    # 不传 project_id 时只看全局（未设上限 → unset，且不带 project 段）
    st_global = metering.budget_status(db, now=NOW)
    assert st_global["status"] == "unset"
    assert st_global["blocked"] is False
    assert "project" not in st_global


def test_project_budget_payload_names_project_and_scope(db):
    _set_pricing(db)
    metering.save_usage_config(
        db,
        {"enforce": True, "project_budgets": {"701": {"daily_limit_cny": 1.0}}},
    )
    _record(db, project_id=701)
    st = metering.budget_status(db, now=NOW, project_id=701)
    payload = metering.budget_error_payload(st)
    assert payload["error"] == "budget_exceeded"
    assert payload["scope"] == "project_daily"
    assert payload["project_id"] == 701
    assert payload["used_cny"] == pytest.approx(2.0)
    assert payload["limit_cny"] == pytest.approx(1.0)
    assert "本项目（#701）今日写作预算" in payload["message"]


def test_project_monthly_scope(db):
    _set_pricing(db)
    metering.save_usage_config(
        db,
        {"enforce": True, "project_budgets": {"701": {"daily_limit_cny": 0, "monthly_limit_cny": 1.0}}},
    )
    _record(db, project_id=701, now=datetime(2026, 12, 10, 4, 0, 0, tzinfo=timezone.utc))
    _record(db, project_id=701)
    st = metering.budget_status(db, now=NOW, project_id=701)
    assert st["scope"] == "project_monthly"
    assert st["exceeded_scopes"] == ["project_monthly"]
    assert st["project"]["month_used_cny"] == pytest.approx(4.0)
    assert st["project"]["today_used_cny"] == pytest.approx(2.0)
    payload = metering.budget_error_payload(st)
    assert payload["scope"] == "project_monthly"
    assert "本项目（#701）本月写作预算" in payload["message"]


def test_global_limit_has_priority_over_project_scope(db):
    _set_pricing(db)
    metering.save_usage_config(
        db,
        {
            "daily_limit_cny": 1.0,
            "enforce": True,
            "project_budgets": {"701": {"daily_limit_cny": 1.0}},
        },
    )
    _record(db, project_id=701)
    st = metering.budget_status(db, now=NOW, project_id=701)
    assert st["exceeded_scopes"] == ["daily", "project_daily"]
    assert st["scope"] == "daily"  # 全局在前，保持既有 402 scope 语义
    assert st["project"]["blocked"] is True


def test_project_budget_exceeded_without_enforce_is_not_blocked(db):
    _set_pricing(db)
    metering.save_usage_config(
        db,
        {"enforce": False, "project_budgets": {"701": {"daily_limit_cny": 1.0}}},
    )
    _record(db, project_id=701)
    st = metering.budget_status(db, now=NOW, project_id=701)
    assert st["exceeded"] is True and st["blocked"] is False
    assert st["status"] == "exceeded"
    assert st["project"]["exceeded"] is True and st["project"]["blocked"] is False


def test_summary_carries_by_project_and_project_budget_usage(db):
    _set_pricing(db)
    try:
        _seed_project(db, 701, "长夜行")
        _seed_project(db, 702, "群星")
        metering.save_usage_config(
            db,
            {"project_budgets": {"701": {"daily_limit_cny": 1.0, "monthly_limit_cny": 0}}},
        )
        _record(db, project_id=701)  # ¥2.00
        _record(db, project_id=702)
        metering.record_usage(
            role="assistant", provider="zhipu", model="glm-4-flash",
            usage={"prompt_tokens": 500, "completion_tokens": 100}, now=NOW, db=db,
        )  # 未归属项目（project_id NULL）

        s = metering.usage_summary(db, days=7, now=NOW)
        by_project = {row["project_id"]: row for row in s["by_project"]}
        assert set(by_project) == {701, 702}  # NULL 不进 by_project
        assert by_project[701]["project_title"] == "长夜行"
        assert by_project[701]["calls"] == 1
        assert by_project[701]["cost_cny"] == pytest.approx(2.0)
        assert by_project[702]["project_title"] == "群星"
        # 窗口 totals 仍含未归属项目的那条
        assert s["totals"]["calls"] == 3

        budgets = {row["project_id"]: row for row in s["project_budgets"]}
        assert set(budgets) == {701}
        row = budgets[701]
        assert row["project_title"] == "长夜行"
        assert row["today_used_cny"] == pytest.approx(2.0)
        assert row["month_used_cny"] == pytest.approx(2.0)
        assert row["exceeded"] is True and row["blocked"] is True
        assert row["scope"] == "project_daily"
        assert row["status"] == "blocked"
    finally:
        _wipe_projects(db)
