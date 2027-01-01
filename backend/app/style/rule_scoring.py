# -*- coding: utf-8 -*-
"""规则分档与生成反馈权重（从 `style/narrative.py` 拆出，Round82）。

- `RULE_SCORE_VERSION` / `RuleScoringConfig`：四层选条（硬过滤/权重/MMR/反馈）的版本与阈值；
- `_rule_text` / `_numeric_claims` / `_claim_tolerance`：规则正文的数字声称与对账；
- `record_narrative_feedback`：按生成实测指标调整规则权重（零 LLM、落库）；
- `_bump_rule_weight`：权重升降的唯一写入口。

只依赖维度常量与 `NarrativeRuleWeight` 表；不依赖旧蒸馏执行体。
"""
from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select

from app.style.narrative_dimensions import CHARACTER_VOICE_DIMENSION

RULE_SCORE_VERSION = 3


@dataclass(frozen=True)
class RuleScoringConfig:
    """四层选条的阈值与权重。改这里必须同时 +1 `RULE_SCORE_VERSION`。"""

    # ── 第一层 硬过滤 ──
    max_rule_chars: int = 280
    min_evidence_chars: int = 8
    vague_markers: tuple[str, ...] = ("可以", "有时", "或许", "往往")
    near_dup_similarity: float = 0.80

    # ── 第二层 四维权重（顺序：可执行 / 区分 / 证据 / 可验证）──
    weights: tuple[float, float, float, float] = (0.35, 0.28, 0.22, 0.15)
    #: 与对照书（5、6）的 2-gram 内容相似度；两本都 ≥ 该值 = 通用套话。
    #: 阈值来自实测分布：书 7 规则对两本对照书的中位相似度约 0.27，
    #: 0.45 只留下「换词也还是同一句话」的 top 一档。
    control_similarity: float = 0.45

    # ── 第三层 MMR ──
    mmr_lambda: float = 0.72
    mmr_pool_factor: int = 6
    coverage_bonus: float = 0.08

    # ── 聚类（证据章号散布）──
    spread_similarity: float = 0.60

    # ── 第四层 反馈 ──
    feedback_hit_step: float = 0.05
    feedback_miss_step: float = 0.10
    weight_min: float = 0.2
    weight_max: float = 2.0

DEFAULT_RULE_SCORING = RuleScoringConfig()

def _rule_text(item) -> str:
    return item.get("rule", "") if isinstance(item, dict) else str(item)

def _numeric_claims(text: str) -> list[dict]:
    """规则正文里对量化审计字段的声称。只认能对账的字段。"""
    patterns = (
        ("句长", r"句长\s*([\d.]+)\s*字"),
        ("句长", r"平均\s*([\d.]+)\s*字"),
        ("短句占比", r"短句(?:\(≤5字\))?占(?:比)?\s*([\d.]+)\s*%"),
        ("短句15占比", r"短句\(≤15字\)占(?:比)?\s*([\d.]+)\s*%"),
        ("长句占比", r"长句占(?:比)?\s*([\d.]+)\s*%"),
        ("对白占比", r"(?<!短)对白(?:字)?占(?:正文|比)?\s*([\d.]+)\s*%"),
        ("段均句数", r"段均句数\s*([\d.]+)"),
        ("动作承载", r"动作承载\s*([\d.]+)\s*/?千字"),
    )
    claims = []
    for metric, pattern in patterns:
        for m in re.finditer(pattern, text):
            claims.append({"metric": metric, "value": float(m.group(1)),
                           "raw": m.group(0)})
    return claims


def _claim_tolerance(metric: str, value: float) -> float:
    if metric in ("短句占比", "短句15占比", "长句占比", "对白占比"):
        return max(3.0, abs(value) * 0.2)
    if metric == "句长":
        return 2.5
    if metric == "段均句数":
        return 0.35
    return max(0.5, abs(value) * 0.25)

_FEEDBACK_METRIC_MAP = {
    "句长": "句长均值",
    "短句占比": "短句占比",
    "长句占比": "长句占比",
    "对白占比": "对白字占比",
    "段均句数": "段均句数",
}

def _bump_rule_weight(db, project_id: int, rule_hash: str, *, hit: bool,
                      reason: str, config: RuleScoringConfig) -> None:
    from app.models import NarrativeRuleWeight

    row = db.scalars(
        select(NarrativeRuleWeight).where(
            NarrativeRuleWeight.project_id == project_id,
            NarrativeRuleWeight.rule_hash == rule_hash,
        )
    ).first()
    if row is None:
        row = NarrativeRuleWeight(
            project_id=project_id, rule_hash=rule_hash, weight=1.0,
            hits=0, misses=0,
        )
    if hit:
        row.hits = int(row.hits or 0) + 1
        row.weight = min(config.weight_max, float(row.weight or 1.0) + config.feedback_hit_step)
    else:
        row.misses = int(row.misses or 0) + 1
        row.weight = max(config.weight_min, float(row.weight or 1.0) - config.feedback_miss_step)
    row.last_reason = reason
    row.updated_at = datetime.now(timezone.utc)
    db.add(row)

def record_narrative_feedback(db, project, text: str, *, metric: dict | None = None,
                              config: RuleScoringConfig = DEFAULT_RULE_SCORING) -> int:
    """第四层：按生成正文实测指标调整规则权重，**落库**（零 LLM）——R90 起恒 0。

    历史：只核对「项目级档案里真的有数字声称」的规则；项目级文风档案列
    `projects.style_narrative` 已删除（R90），没有规则声明可核对 → 提前返回 0。

    返回本次调整的规则条数。任何异常都不外抛——反馈是增强，不能拖垮生成。
    """
    # R90：旧项目级档案已删除，没有「带数字声称的规则」可核对。
    return 0
