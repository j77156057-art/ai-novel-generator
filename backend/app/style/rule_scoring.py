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
    """第四层：按生成正文实测指标调整规则权重，**落库**（零 LLM）。

    只核对「档案里真的有数字声称」的规则（书 7 这类规则只有 26 条，逐段跑
    成本可忽略）；没有数字的规则无法判定是否遵守，不调权。

    返回本次调整的规则条数。任何异常都不外抛——反馈是增强，不能拖垮生成。
    """
    profile = getattr(project, "style_narrative", None)
    if not isinstance(profile, dict):
        return 0
    try:
        if metric is None:
            from app.style.consistency import measure

            metric = measure(text or "")
        core = (metric or {}).get("core") or {}
        if not core:
            return 0
        generated: dict[str, float] = {}
        for metric_name, value in core.items():
            if value is None:
                continue
            if metric_name in ("短句占比", "长句占比", "对白字占比"):
                generated[metric_name] = float(value) * 100.0
            else:
                generated[metric_name] = float(value)

        rows: list[dict] = profile.get("feedback_rules") or []
        if not rows:
            # 老档案没有预计算索引：只扫有数字声称的条目（不遍历全部 3 万条）。
            for dim, items in (profile.get("rules") or {}).items():
                if dim in (CHARACTER_VOICE_DIMENSION, "文风漂移分析", "文笔量化审计"):
                    continue
                for item in items or []:
                    if _numeric_claims(_rule_text(item)):
                        rows.append({"dim": dim, "text": _rule_text(item)})

        updated = 0
        seen: set[str] = set()
        for row in rows:
            text_rule = row.get("text") or ""
            claims = _numeric_claims(text_rule)
            if not claims:
                continue
            rule_hash = hashlib.sha1(text_rule.encode("utf-8")).hexdigest()[:20]
            if rule_hash in seen:
                continue
            seen.add(rule_hash)
            checked = []
            for claim in claims:
                key = _FEEDBACK_METRIC_MAP.get(claim["metric"])
                actual = generated.get(key) if key else None
                if actual is None:
                    continue
                ok = abs(claim["value"] - actual) <= _claim_tolerance(
                    claim["metric"], claim["value"]
                )
                checked.append((claim, actual, ok))
            if not checked:
                continue
            bad = [(c, a) for c, a, ok in checked if not ok]
            if bad:
                claim, actual = bad[0]
                reason = (
                    f"模型未遵守：规则声称{claim['metric']} {claim['value']:g}，"
                    f"本段实测 {actual:.2f}，降权"
                )
                _bump_rule_weight(db, project.id, rule_hash, hit=False,
                                  reason=reason, config=config)
            else:
                claim, actual, _ = checked[0]
                reason = (
                    f"模型遵守：{claim['metric']} {claim['value']:g} ≈ 本段 {actual:.2f}，升权"
                )
                _bump_rule_weight(db, project.id, rule_hash, hit=True,
                                  reason=reason, config=config)
            updated += 1
        if updated:
            db.commit()
        return updated
    except Exception:  # noqa: BLE001 —— 反馈失败绝不拖垮生成
        logging.getLogger(__name__).warning("叙事规则反馈权重更新失败（已忽略）", exc_info=True)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return 0
