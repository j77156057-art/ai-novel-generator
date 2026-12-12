# -*- coding: utf-8 -*-
"""Lens 准入与防膨胀门禁。

门槛是制度，不是自觉：新镜头必须证明自己能看到旧镜头看不到的东西，
并且不能把活跃镜头数量撑爆。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.eval.schemas import META_LEVELS, NarrativeLens


@dataclass(frozen=True)
class LensGateConfig:
    max_active: int = 12
    min_win_rate: float = 0.60
    min_coverage: float = 0.05
    max_redundancy: float = 0.70
    min_usage: int = 0
    min_criteria: int = 3
    max_criteria: int = 7


def _grams(text: str) -> set[str]:
    text = str(text or "")
    return {text[i:i + 2] for i in range(max(0, len(text) - 1))}


def lens_grams(lens: NarrativeLens) -> set[str]:
    parts = [lens.name, lens.question, *lens.signals]
    grams: set[str] = set()
    for part in parts:
        grams |= _grams(part)
    return grams


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def redundancy_with(lens: NarrativeLens, existing: list[NarrativeLens]) -> float:
    target = lens_grams(lens)
    return max(
        (jaccard(target, lens_grams(item)) for item in existing),
        default=0.0,
    )


def evaluate_lens(
    lens: NarrativeLens,
    existing: list[NarrativeLens],
    *,
    config: LensGateConfig | None = None,
    retire_names: list[str] | None = None,
    merge_into: str | None = None,
) -> dict:
    """返回 `{ok, reasons, redundancy, active_count}`，不修改输入。"""
    config = config or LensGateConfig()
    active = [item for item in existing if item.status == "active"]
    reasons: list[str] = []

    if not lens.name or not lens.question:
        reasons.append("缺少名称或核心问题")
    if lens.meta_level not in META_LEVELS:
        reasons.append(f"meta_level 非法：{lens.meta_level}")
    if not lens.signals:
        reasons.append("缺少可观察信号")
    if lens.win_rate < config.min_win_rate:
        reasons.append(
            f"判别力 win_rate {lens.win_rate:.2f} < {config.min_win_rate:.2f}")
    if lens.coverage < config.min_coverage:
        reasons.append(
            f"覆盖 {lens.coverage:.2f} < {config.min_coverage:.2f}")
    if lens.usage < config.min_usage:
        reasons.append(f"使用率 {lens.usage} < {config.min_usage}")
    # 同名视为“更新已有镜头”，不算重复提案；只和别的镜头比冗余。
    redundancy = redundancy_with(
        lens,
        [
            item for item in existing
            if item.status in ("active", "candidate")
            and item.name != lens.name
        ],
    )
    if redundancy > config.max_redundancy:
        reasons.append(
            f"与现有镜头冗余 {redundancy:.2f} > {config.max_redundancy:.2f}")

    active_count = len(active)
    if active_count >= config.max_active:
        if merge_into:
            target = next((item for item in active if item.name == merge_into), None)
            if target is None:
                reasons.append(f"merge_into 不存在：{merge_into}")
        elif retire_names:
            valid = {
                item.name for item in active
                if item.name in set(retire_names)
            }
            if not valid:
                reasons.append("活跃镜头已达上限，且没有可退休的镜头")
        else:
            reasons.append(
                f"活跃镜头 {active_count} 已达上限 {config.max_active}，"
                "需要 retire 或 merge 才能新增")

    return {
        "ok": not reasons,
        "reasons": reasons,
        "redundancy": round(redundancy, 3),
        "active_count": active_count,
    }


def criteria_count_ok(count: int, config: LensGateConfig | None = None) -> bool:
    config = config or LensGateConfig()
    return config.min_criteria <= int(count) <= config.max_criteria
