# -*- coding: utf-8 -*-
"""阶段 B · LLM 计量与预算护栏（Writer 计量 / 成本看板的数据底座）。

## 职责

1. **计量**：``record_usage(...)`` 把一次真实 LLM 调用的 usage 落进
   ``llm_usage_events``（调用方 = ``llm/provider.py`` 的成功出口）。旁路写入：
   任何失败只告警，**绝不**影响模型调用结果。
2. **计价**：单价由用户在成本看板配置（``app_settings`` 的 ``usage.pricing_json``），
   单位「元 / 百万 token」。**不内置任何价格**——价格会变，内置一份等于编造；
   未配置单价的调用 ``cost_cny = NULL``（看板显示「未计价」，不按 0 元计入）。
3. **预算护栏**：``budget_status(db)`` 给出今日/本月已用与是否超限；
   ``pre_call_guard()`` 在真实模型调用前拦截（默认不设预算 → 不拦截，
   与阶段 B 之前逐字节等价）。
4. **上下文**：``usage_scope(project_id=..., source=...)`` 用 contextvar 给本次
   请求内产生的计量行标注项目/入口（缺省 NULL 也不影响计量）。

## 为什么预算/定价存 app_settings 而不是新表

都是「少量、人工可改的配置」，不是业务实体；app_settings 是现成的键值配置表
（settings / web_search / generation-tier 都在这），写入口唯一，不引入新迁移面。

## 默认关闭（与阶段 A 同一纪律）

- 不设 ``usage.budget_daily_cny`` / ``usage.budget_monthly_cny``（或设为 0）→
  ``status="unset"``，``pre_call_guard`` 永不拦截（只读 4 个配置键，不查汇总）；
- 不配 ``usage.pricing_json`` → 所有调用 ``cost_cny=NULL``，成本列显示「未计价」，
  不会出现「0 元」的假成本；token 计数照常。
"""
from __future__ import annotations

import contextvars
import json
import logging
import math
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator

logger = logging.getLogger(__name__)

#: 币种（看板与 API 的唯一口径；成本按人民币结算）。
CURRENCY = "CNY"
#: 单价单位说明：元 / 100 万 token。
PRICE_UNIT = "CNY per 1M tokens"

#: app_settings 键（与 settings 路由的 `llm.*` / `writer.*` 同表不同前缀，互不干扰）。
DB_KEY_DAILY = "usage.budget_daily_cny"
DB_KEY_MONTHLY = "usage.budget_monthly_cny"
DB_KEY_ENFORCE = "usage.budget_enforce"
DB_KEY_PRICING = "usage.pricing_json"
#: 按项目维度的日/月上限（JSON：{"<项目ID>": {"daily_limit_cny": .., "monthly_limit_cny": ..}}）。
#: 与全局上限**同时生效**（任一超限即拦）；未列出的项目只受全局上限约束。
DB_KEY_PROJECT_BUDGETS = "usage.project_budgets_json"

#: 调用角色/来源缺省值。
UNKNOWN_ROLE = "unknown"

#: 一次看板查询最多看多少天 / 最近调用取多少条。
MAX_DAYS = 366
RECENT_LIMIT = 20


# ---------------------------------------------------------------------------
# 上下文（project_id / source）
# ---------------------------------------------------------------------------

_usage_ctx: contextvars.ContextVar[dict] = contextvars.ContextVar(
    "llm_usage_ctx", default={}
)


@contextmanager
def usage_scope(*, project_id: int | None = None, source: str | None = None) -> Iterator[None]:
    """在当前上下文标注计量归属（项目 / 入口）。

    嵌套时内层覆盖外层同名字段；退出时恢复外层值。contextvar 在多线程 /
    asyncio 下按上下文隔离，不会串到别的请求。
    """
    current = dict(_usage_ctx.get() or {})
    if project_id is not None:
        try:
            current["project_id"] = int(project_id)
        except (TypeError, ValueError):
            pass
    if source is not None:
        current["source"] = str(source)
    token = _usage_ctx.set(current)
    try:
        yield
    finally:
        _usage_ctx.reset(token)


def current_usage_context() -> dict:
    """当前上下文里的 project_id / source（没有就是空 dict）。"""
    return dict(_usage_ctx.get() or {})


# ---------------------------------------------------------------------------
# 基础换算
# ---------------------------------------------------------------------------


def _offset_hours() -> float:
    """本地时区相对 UTC 的偏移（小时）。读 settings，读不到按东八区。"""
    try:
        from app.config import settings

        return float(getattr(settings, "usage_utc_offset_hours", 8.0))
    except Exception:  # pragma: no cover - 配置不可读时兜底
        return 8.0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def local_date(now: datetime | None = None, *, offset_hours: float | None = None) -> str:
    """UTC 时刻 → 本地日期字符串（预算日/月切分口径）。"""
    offset = _offset_hours() if offset_hours is None else float(offset_hours)
    ref = now or _utcnow()
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    ref = ref.astimezone(timezone.utc)
    return (ref + timedelta(hours=offset)).date().isoformat()


def _opt_int(value: Any) -> int | None:
    """非负整数；bool / None / 非法值 → None（不猜）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f < 0:
        return None
    return int(f)


def _require_nonneg_number(value: Any, label: str) -> float:
    """严格校验：必须是非负有限数字（bool 不算数字），否则 ValueError。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label}必须是数字（元），收到 {value!r}")
    f = float(value)
    if not math.isfinite(f) or f < 0:
        raise ValueError(f"{label}必须是非负有限数字，收到 {value!r}")
    return f


def _parse_limit(raw: Any) -> float:
    """读预算上限：空/缺省/非法 → 0（不限）；负数按 0。"""
    if raw is None or raw == "":
        return 0.0
    try:
        f = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(f) or f < 0:
        return 0.0
    return f


def _parse_bool(raw: Any, default: bool = True) -> bool:
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# 定价
# ---------------------------------------------------------------------------


def validate_pricing(raw: Any) -> dict[str, dict[str, float]]:
    """严格校验定价表（PUT 用），失败抛 ValueError。

    形态：``{"渠道:模型": {"input": 元/百万token, "output": 元/百万token}}``，
    渠道名统一小写、模型名保留原样（大小写有意义）；``"渠道:*"`` 为该渠道通配价。
    """
    if not isinstance(raw, dict):
        raise ValueError(
            "定价表必须是对象：{\"渠道:模型\": {\"input\": 数值, \"output\": 数值}}"
        )
    out: dict[str, dict[str, float]] = {}
    for raw_key, raw_val in raw.items():
        if not isinstance(raw_key, str) or ":" not in raw_key:
            raise ValueError(f"定价键必须是「渠道:模型」形式，收到 {raw_key!r}")
        prov, _, mdl = raw_key.partition(":")
        prov, mdl = prov.strip().lower(), mdl.strip()
        if not prov or not mdl:
            raise ValueError(f"定价键的渠道与模型都不能为空：{raw_key!r}")
        if not isinstance(raw_val, dict):
            raise ValueError(f"定价项 {raw_key} 必须是 {{input, output}} 对象")
        extra = sorted(set(raw_val) - {"input", "output"})
        if extra:
            raise ValueError(f"定价项 {raw_key} 含未知字段：{extra}")
        if "input" not in raw_val or "output" not in raw_val:
            raise ValueError(f"定价项 {raw_key} 必须同时给出 input 与 output")
        out[f"{prov}:{mdl}"] = {
            "input": _require_nonneg_number(raw_val["input"], f"{raw_key}.input"),
            "output": _require_nonneg_number(raw_val["output"], f"{raw_key}.output"),
        }
    return out


def parse_pricing(raw: Any) -> dict[str, dict[str, float]]:
    """宽容读定价表：坏项丢弃并告警，不让一个坏配置拖垮整张看板。"""
    if raw is None:
        return {}
    if isinstance(raw, str):
        raw = json.loads(raw) if raw.strip() else {}
    if not isinstance(raw, dict):
        raise ValueError("定价表不是对象")
    out: dict[str, dict[str, float]] = {}
    for raw_key, raw_val in raw.items():
        try:
            normalize_one = validate_pricing({raw_key: raw_val})
        except ValueError:
            logger.warning("忽略一条非法定价项：%r=%r", raw_key, raw_val)
            continue
        out.update(normalize_one)
    return out


def price_for(
    pricing: dict[str, dict[str, float]] | None,
    provider: str,
    model: str,
) -> tuple[float, float] | None:
    """查单价：先精确 ``provider:model``，再通配 ``provider:*``；都没有 → None。"""
    if not pricing:
        return None
    prov = str(provider or "").strip().lower()
    mdl = str(model or "").strip()
    if not prov or not mdl:
        return None
    for key in (f"{prov}:{mdl}", f"{prov}:*"):
        item = pricing.get(key)
        if isinstance(item, dict) and "input" in item and "output" in item:
            try:
                return float(item["input"]), float(item["output"])
            except (TypeError, ValueError):
                continue
    return None


def estimate_cost_cny(
    prompt_tokens: int | None,
    completion_tokens: int | None,
    price: tuple[float, float] | None,
) -> float | None:
    """按单价估算一次调用成本（元）。缺 token 或缺单价 → None（未计价）。"""
    if price is None or prompt_tokens is None or completion_tokens is None:
        return None
    inp, out = price
    cost = prompt_tokens / 1_000_000 * inp + completion_tokens / 1_000_000 * out
    return round(cost, 6)


# ---------------------------------------------------------------------------
# 按项目维度的预算上限
# ---------------------------------------------------------------------------


def validate_project_budgets(raw: Any) -> dict[str, dict[str, float]]:
    """严格校验项目预算表（PUT 用），失败抛 ValueError。

    形态：``{"<项目ID>": {"daily_limit_cny": 元, "monthly_limit_cny": 元}}``；
    键必须是正整数项目 ID；两个上限都填 0（或省略）= 不设项目限制（归一化时移除该项）。
    """
    if not isinstance(raw, dict):
        raise ValueError(
            "项目预算必须是对象：{\"<项目ID>\": {\"daily_limit_cny\": 数值, \"monthly_limit_cny\": 数值}}"
        )
    out: dict[str, dict[str, float]] = {}
    for raw_key, raw_val in raw.items():
        key = str(raw_key).strip()
        if not key.isdigit() or int(key) <= 0:
            raise ValueError(f"项目预算键必须是正整数项目 ID，收到 {raw_key!r}")
        pid = str(int(key))
        if not isinstance(raw_val, dict):
            raise ValueError(f"项目 {pid} 的预算必须是对象：{{daily_limit_cny, monthly_limit_cny}}")
        extra = sorted(set(raw_val) - {"daily_limit_cny", "monthly_limit_cny"})
        if extra:
            raise ValueError(f"项目 {pid} 的预算含未知字段：{extra}")
        daily_raw = raw_val.get("daily_limit_cny")
        monthly_raw = raw_val.get("monthly_limit_cny")
        daily = _require_nonneg_number(0 if daily_raw is None else daily_raw, f"项目 {pid} 的日预算")
        monthly = _require_nonneg_number(
            0 if monthly_raw is None else monthly_raw, f"项目 {pid} 的月预算"
        )
        if daily == 0 and monthly == 0:
            continue  # 两个上限都是 0 = 不设项目限制（等价于清除该项）
        out[pid] = {"daily_limit_cny": daily, "monthly_limit_cny": monthly}
    return out


def parse_project_budgets(raw: Any) -> dict[str, dict[str, float]]:
    """宽容读项目预算表：坏项丢弃并告警，不让一条坏配置拖垮预算判定。"""
    if raw is None:
        return {}
    if isinstance(raw, str):
        raw = json.loads(raw) if raw.strip() else {}
    if not isinstance(raw, dict):
        raise ValueError("项目预算不是对象")
    out: dict[str, dict[str, float]] = {}
    for raw_key, raw_val in raw.items():
        try:
            out.update(validate_project_budgets({raw_key: raw_val}))
        except ValueError:
            logger.warning("忽略一条非法的项目预算配置：%r=%r", raw_key, raw_val)
    return out


def _project_budgets_from_config(db) -> dict[str, dict[str, float]]:
    raw = _read_setting(db, DB_KEY_PROJECT_BUDGETS)
    if not raw:
        return {}
    try:
        return parse_project_budgets(json.loads(raw))
    except Exception:  # noqa: BLE001 - 配置坏了按「无项目预算」处理，不 500
        logger.warning("usage.project_budgets_json 不是合法 JSON，按未设项目预算处理", exc_info=True)
        return {}


# ---------------------------------------------------------------------------
# 配置读写
# ---------------------------------------------------------------------------


def _read_setting(db, key: str) -> str | None:
    from app.models import AppSetting

    row = db.get(AppSetting, key)
    return None if row is None else (row.value or "")


def get_usage_config(db) -> dict:
    """当前生效的预算/定价配置（缺省 = 未设预算、无单价、拦截开但前提不成立）。"""
    daily = _parse_limit(_read_setting(db, DB_KEY_DAILY))
    monthly = _parse_limit(_read_setting(db, DB_KEY_MONTHLY))
    enforce = _parse_bool(_read_setting(db, DB_KEY_ENFORCE), default=True)
    pricing: dict[str, dict[str, float]] = {}
    raw_pricing = _read_setting(db, DB_KEY_PRICING)
    if raw_pricing:
        try:
            pricing = parse_pricing(json.loads(raw_pricing))
        except Exception:  # noqa: BLE001 - 配置坏了按未计价处理，不 500
            logger.warning("usage.pricing_json 不是合法 JSON，按未配置单价处理", exc_info=True)
    return {
        "daily_limit_cny": daily,
        "monthly_limit_cny": monthly,
        "enforce": enforce,
        "pricing": pricing,
        "project_budgets": _project_budgets_from_config(db),
        "utc_offset_hours": _offset_hours(),
        "currency": CURRENCY,
        "price_unit": PRICE_UNIT,
        "max_days": MAX_DAYS,
    }


def save_usage_config(db, patch: dict) -> dict:
    """写入预算/定价配置（只写 ``patch`` 里出现且非 None 的键）。校验失败抛 ValueError。

    语义：``daily_limit_cny=0`` / ``monthly_limit_cny=0`` = 不限（存空串）；
    ``pricing={}`` = 清空全部单价。写入后返回最新配置。
    """
    from app.models import AppSetting

    def _put(key: str, value: str) -> None:
        db.flush()
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=value))
        else:
            row.value = value

    if patch.get("daily_limit_cny") is not None:
        v = _require_nonneg_number(patch["daily_limit_cny"], "日预算上限")
        _put(DB_KEY_DAILY, "" if v == 0 else repr(v))
    if patch.get("monthly_limit_cny") is not None:
        v = _require_nonneg_number(patch["monthly_limit_cny"], "月预算上限")
        _put(DB_KEY_MONTHLY, "" if v == 0 else repr(v))
    if patch.get("enforce") is not None:
        if not isinstance(patch["enforce"], bool):
            raise ValueError(f"enforce 必须是布尔值，收到 {patch['enforce']!r}")
        _put(DB_KEY_ENFORCE, "1" if patch["enforce"] else "0")
    if patch.get("pricing") is not None:
        normalized = validate_pricing(patch["pricing"])
        _put(DB_KEY_PRICING, json.dumps(normalized, ensure_ascii=False, sort_keys=True))
    if patch.get("project_budgets") is not None:
        normalized_pb = validate_project_budgets(patch["project_budgets"])
        _put(
            DB_KEY_PROJECT_BUDGETS,
            json.dumps(normalized_pb, ensure_ascii=False, sort_keys=True) if normalized_pb else "",
        )
    db.commit()
    return get_usage_config(db)


# ---------------------------------------------------------------------------
# 预算状态与护栏
# ---------------------------------------------------------------------------


def _cost_sum(
    db,
    *,
    today: str | None = None,
    ym: str | None = None,
    project_id: int | None = None,
) -> float:
    """已计价成本合计（元）。``today`` 给日口径，否则按 ``ym`` 月口径；可再按项目过滤。"""
    from sqlalchemy import func, select

    from app.models import LlmUsageEvent

    q = select(func.coalesce(func.sum(LlmUsageEvent.cost_cny), 0.0))
    if today is not None:
        q = q.where(LlmUsageEvent.usage_date == today)
    else:
        q = q.where(LlmUsageEvent.usage_date.like(f"{ym}-%"))
    if project_id is not None:
        q = q.where(LlmUsageEvent.project_id == project_id)
    return float(db.scalar(q) or 0.0)


def budget_status(
    db,
    now: datetime | None = None,
    project_id: int | None = None,
) -> dict:
    """今日/本月已用成本与预算判定（全局上限 + 可选的按项目上限）。

    - ``exceeded``：任一已设上限被用满（与 enforce 无关，看板要如实展示）；
    - ``blocked``：``exceeded and enforce``（真正会拦截调用的状态）；
    - ``status``：``unset``（没设任何上限）/ ``ok`` / ``exceeded``（超限但未开拦截）
      / ``blocked``（超限且拦截中）。

    传入 ``project_id`` 时，项目级上限与全局上限**同时生效**（任一超限即拦）：
    - 全局超限的 scope 仍是 ``daily`` / ``monthly``（优先级在前，保持既有语义）；
    - 项目超限的 scope 是 ``project_daily`` / ``project_monthly``；
    - 额外返回 ``project`` 段（项目自己的限额/已用/剩余/超限状态）；
    - 项目只累计 ``project_id`` 等于它的已计价调用（别的项目花费不算在它头上）。

    只统计 ``cost_cny`` 非 NULL 的行（未计价的调用没有金额，计入会低估或造假）。
    """
    cfg = get_usage_config(db)
    today = local_date(now)
    ym = today[:7]

    today_used = _cost_sum(db, today=today)
    month_used = _cost_sum(db, ym=ym)

    daily_limit = cfg["daily_limit_cny"]
    monthly_limit = cfg["monthly_limit_cny"]
    enforce = bool(cfg["enforce"])

    exceeded_scopes: list[str] = []
    if daily_limit > 0 and today_used >= daily_limit:
        exceeded_scopes.append("daily")
    if monthly_limit > 0 and month_used >= monthly_limit:
        exceeded_scopes.append("monthly")

    project_block: dict | None = None
    if project_id is not None:
        try:
            pid = int(project_id)
        except (TypeError, ValueError):
            pid = 0
        if pid > 0:
            limits = cfg["project_budgets"].get(str(pid)) or {}
            p_daily = float(limits.get("daily_limit_cny") or 0.0)
            p_monthly = float(limits.get("monthly_limit_cny") or 0.0)
            p_today = _cost_sum(db, today=today, project_id=pid)
            p_month = _cost_sum(db, ym=ym, project_id=pid)
            p_scopes: list[str] = []
            if p_daily > 0 and p_today >= p_daily:
                p_scopes.append("project_daily")
            if p_monthly > 0 and p_month >= p_monthly:
                p_scopes.append("project_monthly")
            exceeded_scopes.extend(p_scopes)
            project_block = {
                "project_id": pid,
                "daily_limit_cny": p_daily,
                "monthly_limit_cny": p_monthly,
                "today_used_cny": round(p_today, 6),
                "month_used_cny": round(p_month, 6),
                "daily_remaining_cny": (
                    round(p_daily - p_today, 6) if p_daily > 0 else None
                ),
                "monthly_remaining_cny": (
                    round(p_monthly - p_month, 6) if p_monthly > 0 else None
                ),
                "exceeded": bool(p_scopes),
                "blocked": bool(p_scopes) and enforce,
                "scope": p_scopes[0] if p_scopes else None,
                "exceeded_scopes": p_scopes,
            }

    exceeded = bool(exceeded_scopes)
    blocked = exceeded and enforce
    has_limits = daily_limit > 0 or monthly_limit > 0 or (
        project_block is not None
        and (project_block["daily_limit_cny"] > 0 or project_block["monthly_limit_cny"] > 0)
    )

    if not has_limits:
        status = "unset"
    elif blocked:
        status = "blocked"
    elif exceeded:
        status = "exceeded"
    else:
        status = "ok"

    result = {
        "daily_limit_cny": daily_limit,
        "monthly_limit_cny": monthly_limit,
        "enforce": enforce,
        "today": today,
        "month": ym,
        "today_used_cny": round(today_used, 6),
        "month_used_cny": round(month_used, 6),
        "daily_remaining_cny": (
            round(daily_limit - today_used, 6) if daily_limit > 0 else None
        ),
        "monthly_remaining_cny": (
            round(monthly_limit - month_used, 6) if monthly_limit > 0 else None
        ),
        "exceeded": exceeded,
        "blocked": blocked,
        "scope": exceeded_scopes[0] if exceeded_scopes else None,
        "exceeded_scopes": exceeded_scopes,
        "status": status,
    }
    if project_block is not None:
        result["project"] = project_block
    return result


class BudgetExceededError(RuntimeError):
    """预算护栏拦截：调用前已超预算（路由层转 402 / SSE error 事件）。

    继承 RuntimeError 是为了既有 ``except RuntimeError`` 兜底链不会漏接；
    路由层应**先** ``except BudgetExceededError`` 返回 402，再兜 RuntimeError 503。
    """

    def __init__(self, payload: dict):
        self.payload = dict(payload)
        super().__init__(str(self.payload.get("message") or "LLM 预算已用尽"))

    def as_dict(self) -> dict:
        return dict(self.payload)


def budget_error_payload(status: dict) -> dict:
    """把预算状态转成 402 的结构化 detail（错误码 + 中文说明 + 数字）。

    ``scope`` 为 ``daily`` / ``monthly``（全局）或 ``project_daily`` /
    ``project_monthly``（按项目）。项目范围时额外带 ``project_id``。
    """
    scope = status.get("scope") or "daily"
    project = status.get("project") if isinstance(status.get("project"), dict) else None
    project_id = None
    if scope == "project_monthly" and project:
        used = float(project.get("month_used_cny") or 0.0)
        limit = float(project.get("monthly_limit_cny") or 0.0)
        project_id = project.get("project_id")
        label = f"本项目（#{project_id}）本月写作预算"
    elif scope == "project_daily" and project:
        used = float(project.get("today_used_cny") or 0.0)
        limit = float(project.get("daily_limit_cny") or 0.0)
        project_id = project.get("project_id")
        label = f"本项目（#{project_id}）今日写作预算"
    elif scope == "monthly":
        used = float(status.get("month_used_cny") or 0.0)
        limit = float(status.get("monthly_limit_cny") or 0.0)
        label = "本月写作预算"
    else:
        used = float(status.get("today_used_cny") or 0.0)
        limit = float(status.get("daily_limit_cny") or 0.0)
        label = "今日写作预算"
    payload = {
        "error": "budget_exceeded",
        "scope": scope,
        "message": (
            f"{label}已用尽（已用 ¥{used:.2f} / 上限 ¥{limit:.2f}）。"
            "在「成本看板」调高预算、关闭超限拦截，或等待下个周期后再继续生成。"
        ),
        "used_cny": used,
        "limit_cny": limit,
        "today_used_cny": status.get("today_used_cny"),
        "month_used_cny": status.get("month_used_cny"),
        "daily_limit_cny": status.get("daily_limit_cny"),
        "monthly_limit_cny": status.get("monthly_limit_cny"),
    }
    if project_id is not None:
        payload["project_id"] = project_id
    return payload


def pre_call_guard(role: str = "") -> None:
    """真实模型调用前的预算闸门：超限且启用拦截 → 抛 BudgetExceededError。

    默认（未设预算 / enforce 关闭）不拦。读库/计算异常时**放行并告警**——
    预算系统是旁路控制，不能因为配置读取异常把整条生成链路拖死。
    """
    try:
        from app.db import SessionLocal

        session = SessionLocal()
        try:
            status = budget_status(session)
        finally:
            session.close()
    except Exception:  # noqa: BLE001 - 预算检查失败不阻断调用
        logger.warning("LLM 预算检查失败，已放行本次调用（role=%s）", role, exc_info=True)
        return
    if status.get("blocked"):
        raise BudgetExceededError(budget_error_payload(status))


# ---------------------------------------------------------------------------
# 计量写入
# ---------------------------------------------------------------------------


def record_usage(
    *,
    role: str,
    provider: str,
    model: str,
    usage: dict | None = None,
    stream: bool = False,
    finish_reason: str | None = None,
    project_id: int | None = None,
    source: str | None = None,
    now: datetime | None = None,
    db=None,
) -> int | None:
    """写入一行 LLM 用量计量，返回行 id；任何失败返回 None（告警不抛）。

    ``usage`` 为 None 也写一行（tokens 为 NULL）——流式渠道不回 usage 时，
    「发生过一次调用」本身是有价值的计量（看板「未上报用量」）。

    ``db`` 仅供测试注入会话；生产（provider 出口）不传，自建短会话并关闭。
    """
    ctx = current_usage_context()
    u = usage if isinstance(usage, dict) else {}

    prompt = _opt_int(u.get("prompt_tokens"))
    completion = _opt_int(u.get("completion_tokens"))
    reasoning = _opt_int(u.get("reasoning_tokens"))
    cached = _opt_int(u.get("cached_tokens"))
    total = _opt_int(u.get("total_tokens"))
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    if project_id is None:
        project_id = _opt_int(ctx.get("project_id"))
    if source is None:
        source = ctx.get("source")

    ref = now or _utcnow()
    own = db is None
    session = None
    try:
        from app.db import SessionLocal
        from app.models import LlmUsageEvent

        session = SessionLocal() if own else db
        pricing: dict[str, dict[str, float]] = {}
        raw_pricing = _read_setting(session, DB_KEY_PRICING)
        if raw_pricing:
            try:
                pricing = parse_pricing(json.loads(raw_pricing))
            except Exception:  # noqa: BLE001 - 坏配置按未计价，不影响计量
                pricing = {}
        cost = estimate_cost_cny(
            prompt, completion, price_for(pricing, provider, model)
        )
        row = LlmUsageEvent(
            created_at=ref,
            usage_date=local_date(ref),
            role=str(role or UNKNOWN_ROLE)[:16],
            provider=str(provider or "")[:32],
            model=str(model or "")[:128],
            project_id=project_id,
            source=(str(source)[:64] if source else None),
            prompt_tokens=prompt,
            completion_tokens=completion,
            reasoning_tokens=reasoning,
            cached_tokens=cached,
            total_tokens=total,
            cost_cny=cost,
            stream=bool(stream),
            finish_reason=(str(finish_reason)[:32] if finish_reason else None),
        )
        session.add(row)
        session.commit()
        return int(row.id) if row.id is not None else None
    except Exception:  # noqa: BLE001 - 计量是旁路，失败不得影响模型调用
        if own and session is not None:
            try:
                session.rollback()
            except Exception:  # noqa: BLE001
                pass
        logger.warning(
            "LLM 用量计量写入失败（角色=%s 渠道=%s 模型=%s）",
            role, provider, model, exc_info=True,
        )
        return None
    finally:
        if own and session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# 看板汇总
# ---------------------------------------------------------------------------


def _agg_columns():  # noqa: ANN202
    """by_day / by_role / by_model / totals 共用的一组聚合列（口径只写一份）。"""
    from sqlalchemy import case, func

    from app.models import LlmUsageEvent

    return [
        func.count(LlmUsageEvent.id).label("calls"),
        func.coalesce(
            func.sum(case((LlmUsageEvent.prompt_tokens.is_(None), 1), else_=0)), 0
        ).label("unreported_calls"),
        func.coalesce(
            func.sum(
                case(
                    (
                        LlmUsageEvent.prompt_tokens.is_not(None)
                        & LlmUsageEvent.cost_cny.is_(None),
                        1,
                    ),
                    else_=0,
                )
            ),
            0,
        ).label("unpriced_calls"),
        func.coalesce(func.sum(LlmUsageEvent.prompt_tokens), 0).label("prompt_tokens"),
        func.coalesce(func.sum(LlmUsageEvent.completion_tokens), 0).label("completion_tokens"),
        func.coalesce(func.sum(LlmUsageEvent.reasoning_tokens), 0).label("reasoning_tokens"),
        func.coalesce(func.sum(LlmUsageEvent.cached_tokens), 0).label("cached_tokens"),
        func.coalesce(func.sum(LlmUsageEvent.total_tokens), 0).label("total_tokens"),
        func.coalesce(func.sum(LlmUsageEvent.cost_cny), 0.0).label("cost_cny"),
    ]


def _agg_dict(row) -> dict:  # noqa: ANN001
    return {
        "calls": int(row.calls or 0),
        "unreported_calls": int(row.unreported_calls or 0),
        "unpriced_calls": int(row.unpriced_calls or 0),
        "prompt_tokens": int(row.prompt_tokens or 0),
        "completion_tokens": int(row.completion_tokens or 0),
        "reasoning_tokens": int(row.reasoning_tokens or 0),
        "cached_tokens": int(row.cached_tokens or 0),
        "total_tokens": int(row.total_tokens or 0),
        "cost_cny": round(float(row.cost_cny or 0.0), 6),
    }


_ZERO_AGG = {
    "calls": 0,
    "unreported_calls": 0,
    "unpriced_calls": 0,
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "reasoning_tokens": 0,
    "cached_tokens": 0,
    "total_tokens": 0,
    "cost_cny": 0.0,
}


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def usage_summary(db, days: int = 30, now: datetime | None = None) -> dict:
    """成本看板数据：预算状态 + 窗口总览 + 按角色/模型/日聚合 + 最近调用。

    窗口 = 含今天在内的最近 ``days`` 天（按本地日期）。按日数组补齐空白天，
    前端画趋势时不需要再对齐日期。
    """
    from sqlalchemy import select

    from app.models import LlmUsageEvent

    if not isinstance(days, int) or isinstance(days, bool) or days < 1 or days > MAX_DAYS:
        raise ValueError(f"days 必须是 1..{MAX_DAYS} 的整数，收到 {days!r}")

    cfg = get_usage_config(db)
    pricing = cfg["pricing"]
    today = local_date(now)
    today_d = date.fromisoformat(today)
    start_d = today_d - timedelta(days=days - 1)
    start = start_d.isoformat()

    # 1) 按日聚合（窗口内）
    day_rows = {
        row.usage_date: row
        for row in db.execute(
            select(LlmUsageEvent.usage_date, *_agg_columns())
            .where(LlmUsageEvent.usage_date >= start)
            .group_by(LlmUsageEvent.usage_date)
        ).all()
    }
    by_day: list[dict] = []
    totals = dict(_ZERO_AGG)
    for i in range(days):
        d = (start_d + timedelta(days=i)).isoformat()
        row = day_rows.get(d)
        agg = _agg_dict(row) if row is not None else dict(_ZERO_AGG)
        by_day.append({"date": d, **agg})
        for key in totals:
            totals[key] += agg[key]
    totals["cost_cny"] = round(totals["cost_cny"], 6)

    # 2) 按角色
    role_rows = db.execute(
        select(LlmUsageEvent.role, *_agg_columns())
        .where(LlmUsageEvent.usage_date >= start)
        .group_by(LlmUsageEvent.role)
    ).all()
    by_role = sorted(
        (
            {"role": str(r.role or UNKNOWN_ROLE), **_agg_dict(r)}
            for r in role_rows
        ),
        key=lambda x: (-x["cost_cny"], -x["calls"], x["role"]),
    )

    # 3) 按模型（带「当前是否已定价」标记，看板据此提示未定价模型）
    model_rows = db.execute(
        select(LlmUsageEvent.provider, LlmUsageEvent.model, *_agg_columns())
        .where(LlmUsageEvent.usage_date >= start)
        .group_by(LlmUsageEvent.provider, LlmUsageEvent.model)
    ).all()
    by_model = sorted(
        (
            {
                "provider": str(r.provider or ""),
                "model": str(r.model or ""),
                "priced": price_for(pricing, r.provider, r.model) is not None,
                **_agg_dict(r),
            }
            for r in model_rows
        ),
        key=lambda x: (-x["cost_cny"], -x["calls"], x["provider"], x["model"]),
    )

    # 4) 最近调用（全局最近 N 条，不限窗口）
    recent_rows = db.scalars(
        select(LlmUsageEvent).order_by(LlmUsageEvent.id.desc()).limit(RECENT_LIMIT)
    ).all()
    recent = [
        {
            "id": row.id,
            "created_at": _iso(row.created_at),
            "usage_date": row.usage_date,
            "role": row.role,
            "provider": row.provider,
            "model": row.model,
            "project_id": row.project_id,
            "source": row.source,
            "prompt_tokens": row.prompt_tokens,
            "completion_tokens": row.completion_tokens,
            "reasoning_tokens": row.reasoning_tokens,
            "cached_tokens": row.cached_tokens,
            "total_tokens": row.total_tokens,
            "cost_cny": row.cost_cny,
            "stream": bool(row.stream),
            "finish_reason": row.finish_reason,
        }
        for row in recent_rows
    ]

    # 5) 按项目聚合（窗口内；project_id 来自 usage_scope，NULL = 未归属）
    project_rows = db.execute(
        select(LlmUsageEvent.project_id, *_agg_columns())
        .where(
            LlmUsageEvent.usage_date >= start,
            LlmUsageEvent.project_id.is_not(None),
        )
        .group_by(LlmUsageEvent.project_id)
    ).all()
    pids = [int(r.project_id) for r in project_rows]
    budget_pids = [int(k) for k in cfg["project_budgets"].keys()]
    titles: dict[int, str] = {}
    all_ids = sorted(set(pids) | set(budget_pids))
    if all_ids:
        from app.models import Project

        titles = {
            int(pid): str(title or "")
            for pid, title in db.execute(
                select(Project.id, Project.title).where(Project.id.in_(all_ids))
            ).all()
        }
    by_project = sorted(
        (
            {
                "project_id": int(r.project_id),
                "project_title": titles.get(int(r.project_id)),
                **_agg_dict(r),
            }
            for r in project_rows
        ),
        key=lambda x: (-x["cost_cny"], -x["calls"], x["project_id"]),
    )

    # 6) 已配置的项目预算 + 各自今日/本月已用（看板展示进度与拦截态）
    ym = today[:7]
    enforce = bool(cfg["enforce"])
    project_budgets: list[dict] = []
    for pid_key, limits in sorted(
        cfg["project_budgets"].items(), key=lambda kv: int(kv[0])
    ):
        pid = int(pid_key)
        p_today = _cost_sum(db, today=today, project_id=pid)
        p_month = _cost_sum(db, ym=ym, project_id=pid)
        p_daily = float(limits.get("daily_limit_cny") or 0.0)
        p_monthly = float(limits.get("monthly_limit_cny") or 0.0)
        p_scopes: list[str] = []
        if p_daily > 0 and p_today >= p_daily:
            p_scopes.append("project_daily")
        if p_monthly > 0 and p_month >= p_monthly:
            p_scopes.append("project_monthly")
        project_budgets.append(
            {
                "project_id": pid,
                "project_title": titles.get(pid),
                "daily_limit_cny": p_daily,
                "monthly_limit_cny": p_monthly,
                "today_used_cny": round(p_today, 6),
                "month_used_cny": round(p_month, 6),
                "exceeded": bool(p_scopes),
                "blocked": bool(p_scopes) and enforce,
                "scope": p_scopes[0] if p_scopes else None,
                "status": (
                    "blocked" if (p_scopes and enforce) else ("exceeded" if p_scopes else "ok")
                ),
            }
        )

    return {
        "generated_at": _iso(now or _utcnow()),
        "currency": CURRENCY,
        "price_unit": PRICE_UNIT,
        "window_days": days,
        "utc_offset_hours": cfg["utc_offset_hours"],
        "budget": budget_status(db, now),
        "totals": totals,
        "by_role": by_role,
        "by_model": by_model,
        "by_day": by_day,
        "by_project": by_project,
        "project_budgets": project_budgets,
        "recent": recent,
    }
