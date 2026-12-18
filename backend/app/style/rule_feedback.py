# -*- coding: utf-8 -*-
"""规则卡的生成后反馈：注入 → 判定是否执行 → 权重回写。

离线验证回答「这条规则像不像参考书」；这里回答「模型这次到底有没有用」。
两者分开：验证决定卡能不能进检索，使用反馈决定它会不会被持续冷落。

权重存在 `style_rule_usage`（书级，按 card_id 聚合），`retrieve_cards`
把 weight 乘进检索分。持续没被执行的卡会从 1.0 慢慢降到 0.6，
不会一次判死，也不会永远占着 top-8。
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import StyleRuleCard, StyleRuleUsage

logger = logging.getLogger(__name__)

#: 判定开关；A/B 或调试时设 `DISABLE_RULE_WIN=1`。
DISABLE_ENV = "DISABLE_RULE_WIN"

#: 单次命中/未命中的权重步长与上下限。
WEIGHT_STEP = 0.05
WEIGHT_MIN = 0.6
WEIGHT_MAX = 1.4

#: 一次判定最多看多少张卡（注入上限 8，留一点余量）。
MAX_JUDGE_CARDS = 12

# A sustained drift is evidence against a card even when the model followed it.
# The penalty is slightly larger than the hit bonus so the net result of
# ``followed + sustained drift`` is a small decrease rather than a hidden gain.
DRIFT_WEIGHT_STEP = 0.08

_CALIBRATION_DIMENSIONS: dict[str, tuple[str, ...]] = {
    "句子长度": ("节奏控制",),
    "句长变化": ("节奏控制",),
    "短句比例": ("节奏控制",),
    "长句比例": ("节奏控制",),
    "对白比例": ("对白风格",),
    "比喻密度": ("比喻与修辞",),
    "抽象词密度": ("用词偏好", "语气正式度"),
    "修饰词密度": ("用词偏好",),
    "情绪直陈密度": ("情绪表达",),
    "模板化措辞密度": ("用词偏好", "语气正式度"),
    "场景停滞分数": ("剧情编排模式", "节拍序列"),
}


def enabled() -> bool:
    return os.environ.get(DISABLE_ENV) != "1"


def _json(raw: str) -> dict:
    text = str(raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|```$", "", text, flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        parsed = json.loads(text[start:end + 1])
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def load_rule_weights(db: Session, card_ids: list[str]) -> dict[str, float]:
    """读卡的使用权重；没有记录的卡默认 1.0。"""
    if not card_ids:
        return {}
    rows = db.scalars(
        select(StyleRuleUsage).where(StyleRuleUsage.card_id.in_(card_ids))
    ).all()
    return {row.card_id: float(row.weight or 1.0) for row in rows}


def judge_rule_usage(
    provider, text: str, cards: list[StyleRuleCard],
) -> dict[str, bool]:
    """让模型逐条判断：注入的卡有没有被正文执行。失败返回空 dict。"""
    cards = cards[:MAX_JUDGE_CARDS]
    if provider is None or not text or not cards:
        return {}
    listing = "\n".join(
        f"{i}. [{card.dim}] {card.text}"
        for i, card in enumerate(cards, start=1)
    )
    system = (
        "你是小说写作教练。下面是一段刚生成的小说正文，以及写作前注入的 N 条写法卡。"
        "请逐条判断：这条卡是否在正文里被实际执行？"
        "必须能在正文里找到具体句子支持；找不到就判 false。"
        "不要判断卡片本身好不好，只判断正文有没有做到。只输出 JSON："
        '{"verdicts":[{"index":1,"followed":true,"reason":"一句话"}]}'
    )
    user = "\n\n".join([
        "【写法卡】",
        listing,
        "【正文】",
        str(text)[:2500],
    ])
    try:
        raw = provider.chat(system, user)
    except Exception as exc:  # noqa: BLE001 - 反馈是增强，不阻断生成
        logger.warning("规则使用判定失败: %s", exc)
        return {}
    data = _json(raw)
    verdicts = data.get("verdicts") or []
    out: dict[str, bool] = {}
    for item in verdicts:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index") or 0)
        except (TypeError, ValueError):
            continue
        if 1 <= index <= len(cards):
            out[cards[index - 1].card_id] = bool(item.get("followed"))
    return out


def _card_novel_id(card: StyleRuleCard) -> int | None:
    source = card.source if isinstance(card.source, dict) else {}
    try:
        return int(source.get("novel_id") or 0) or None
    except (TypeError, ValueError):
        return None


def record_rule_usage(
    db: Session,
    cards: list[StyleRuleCard],
    followed: dict[str, bool],
    *,
    reason: str = "",
) -> dict:
    """把一次判定的 hit/miss 写进 `style_rule_usage`（调用方负责 commit）。"""
    if not followed:
        return {"hits": 0, "misses": 0}
    ids = [card.card_id for card in cards if card.card_id in followed]
    rows = {
        row.card_id: row
        for row in db.scalars(
            select(StyleRuleUsage).where(StyleRuleUsage.card_id.in_(ids))
        ).all()
    } if ids else {}
    hits = misses = 0
    for card in cards:
        if card.card_id not in followed:
            continue
        row = rows.get(card.card_id)
        if row is None:
            row = StyleRuleUsage(
                card_id=card.card_id,
                novel_id=_card_novel_id(card),
                weight=1.0,
            )
        if followed[card.card_id]:
            row.hits = int(row.hits or 0) + 1
            row.weight = min(WEIGHT_MAX, float(row.weight or 1.0) + WEIGHT_STEP)
            hits += 1
        else:
            row.misses = int(row.misses or 0) + 1
            row.weight = max(WEIGHT_MIN, float(row.weight or 1.0) - WEIGHT_STEP)
            misses += 1
        row.last_reason = reason[:500] if reason else None
        row.updated_at = datetime.now(timezone.utc)
        db.add(row)
    return {"hits": hits, "misses": misses}


def penalize_drifting_cards(
    db: Session,
    cards: list[StyleRuleCard],
    followed: dict[str, bool],
    trend: dict | None,
    *,
    reason: str = "",
    current_calibration: dict | None = None,
) -> int:
    """Slightly lower followed cards that match a sustained style drift.

    A trend is generated from several prior segments.  The current segment is
    therefore not allowed to penalize a card by itself.  Cards that were not
    followed are intentionally ignored here because `record_rule_usage` already
    handles that separate signal.
    """
    if not isinstance(trend, dict) or trend.get("status") != "drifting":
        return 0
    if (
        current_calibration is not None
        and current_calibration.get("status") not in (None, "calibrated")
    ):
        return 0
    labels = {
        str(item).strip()
        for item in (trend.get("drift_dimensions") or [])
        if str(item).strip()
    }
    # If the current segment has already returned to the reference band, the
    # old trend should not keep punishing the card.  Missing current metrics are
    # left to the caller's existing fallback behavior for backwards compatibility.
    current_metrics = (current_calibration or {}).get("metrics") or {}
    if current_metrics:
        labels = {
            label for label in labels
            if (current_metrics.get(next(
                (key for key, value in current_metrics.items()
                 if isinstance(value, dict) and value.get("label") == label),
                "",
            )) or {}).get("direction") in {"low", "high"}
        }
    target_dims = {
        dim
        for label in labels
        for dim in _CALIBRATION_DIMENSIONS.get(label, ())
    }
    if not target_dims:
        return 0
    ids = [card.card_id for card in cards if followed.get(card.card_id)]
    if not ids:
        return 0
    rows = {
        row.card_id: row
        for row in db.scalars(
            select(StyleRuleUsage).where(StyleRuleUsage.card_id.in_(ids))
        ).all()
    }
    changed = 0
    for card in cards:
        if card.card_id not in ids or card.dim not in target_dims:
            continue
        row = rows.get(card.card_id)
        if row is None:
            continue
        row.weight = max(WEIGHT_MIN, float(row.weight or 1.0) - DRIFT_WEIGHT_STEP)
        suffix = f"drift:{','.join(sorted(labels))[:120]}"
        row.last_reason = ";".join(item for item in (reason[:240], suffix) if item)
        row.updated_at = datetime.now(timezone.utc)
        db.add(row)
        changed += 1
    return changed
