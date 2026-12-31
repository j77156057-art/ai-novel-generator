# -*- coding: utf-8 -*-
"""蒸馏产物的**维度级重蒸**。

背景：现有蒸馏只能整本重跑（3173 章要很久）。审核回执指出某个维度不合格时，
没必要重蒸全部维度——这里只重抽指定维度，把结果合并回现有档案，其余维度
原样保留。

边界：
- 必须已有完整档案才能做维度级重蒸（没有基底就无从合并）。
- 只替换 `NARRATIVE_DIMENSIONS` 白名单里的维度；目标任务外的维度不动。
- 写库只动 `project.style_narrative`，不改正文、不改其他项目字段。
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

from app.models import Project
from app.style.narrative import (
    ensure_rule_scores,
    extract_narrative_profile,
    resolve_distill_provider,
)
from app.style.narrative_dimensions import NARRATIVE_DIMENSIONS
from app.style.tier_config import resolve_tier


def rerun_narrative_dimensions(
    db,
    project: Project,
    dimensions: list[str],
    *,
    provider=None,
    max_chapters: int | None = None,
    max_concurrent: int = 2,
    merge: bool = True,
    min_keep_ratio: float = 0.9,
    progress=None,
    heartbeat=None,
) -> dict:
    """只重蒸指定维度，并合并回 `project.style_narrative`。

    `merge=True`（默认）：新规则**追加**到旧规则后面，按文本去重，旧规则一条不丢。
    维度级重蒸通常只采样少量章节，产出远少于全量档案（实测 21 章只出 24 条，
    而全量是 2798 条）——直接替换会让档案瞬间缩水。

    `merge=False`：用新结果替换该维度，但若新条数低于旧条数的
    `min_keep_ratio`，拒绝写库并返回 `rejected_by_guard`。
    """
    archive = project.style_narrative
    if not isinstance(archive, dict) or not archive.get("rules"):
        return {
            "status": "blocked",
            "reason": "还没有完整蒸馏档案，先完整蒸馏一次再做维度级重蒸",
        }
    valid = [d for d in dimensions if d in NARRATIVE_DIMENSIONS]
    if not valid:
        return {"status": "failed", "reason": "没有可重蒸的有效维度"}

    novel_ids = list(project.reference_novel_ids or [])
    if not novel_ids:
        return {"status": "failed", "reason": "项目未选参考语料"}

    cfg = resolve_tier(archive.get("tier") or project.narrative_tier)
    # 「重蒸多少章」必须写进 `sample_cap`：完整档是百分比采样，只传
    # `max_chapters` 不生效（实测会读全本 3173 章、切 635 片）。默认最多 120 章。
    cap = int(max_chapters or min(int(archive.get("n_chapters") or 180), 120))
    rerun_cfg = replace(cfg, dimensions=tuple(valid), sample_cap=cap)
    profile = extract_narrative_profile(
        db, project, novel_ids,
        provider=provider or resolve_distill_provider(),
        max_chapters=cap,
        tier=rerun_cfg,
        resume=False,
        # 维度重蒸是局部补蒸，默认低并发；小范围验证可降到 1，避免打满渠道。
        max_concurrent=max(1, int(max_concurrent)),
        progress=progress,
        heartbeat=heartbeat,
        # 只蒸请求的维度；角色声音/漂移等辅助步骤跳过（否则白跑几十次调用，
        # 且维度白名单不含它们时会触发 KeyError）。
        with_aux=False,
    )

    fresh_rules = profile.get("rules") or {}
    merged_rules = dict(archive.get("rules") or {})
    stats: dict[str, dict] = {}
    for dim in valid:
        if dim not in fresh_rules:
            continue
        old = list(merged_rules.get(dim) or [])
        fresh = list(fresh_rules.get(dim) or [])
        if merge:
            seen = {_rule_signature(item) for item in old}
            added = [item for item in fresh if _rule_signature(item) not in seen]
            merged_rules[dim] = old + added
            stats[dim] = {
                "before": len(old),
                "fresh": len(fresh),
                "added": len(added),
                "after": len(old) + len(added),
            }
        else:
            if old and len(fresh) < len(old) * float(min_keep_ratio):
                return {
                    "status": "rejected_by_guard",
                    "reason": (
                        f"{dim} 新规则 {len(fresh)} 条，低于旧档案 {len(old)} 条的 "
                        f"{int(float(min_keep_ratio) * 100)}%，拒绝覆盖；"
                        "可改用 merge=True 或扩大采样章数"
                    ),
                    "dimensions": valid,
                }
            merged_rules[dim] = fresh
            stats[dim] = {
                "before": len(old),
                "fresh": len(fresh),
                "added": len(fresh),
                "after": len(fresh),
            }
    project.style_narrative = {
        **archive,
        "rules": merged_rules,
        "dimension_rerun": {
            "dimensions": valid,
            "at": datetime.now(timezone.utc).isoformat(),
            "source_ids": novel_ids,
            "merge": bool(merge),
            "stats": stats,
        },
    }
    # 派生缓存必须跟着重建：`rule_shortlist` 决定渲染时能不能选到新维度，
    # `audit_metrics` 是生成侧自测判据的基准来源（如「笑点」）。
    # 不 force 的话版本号没变 → 直接返回旧缓存 → 新规则永远进不了提示词。
    ensure_rule_scores(db, project.style_narrative, novel_ids, force=True)
    db.commit()
    return {
        "status": "regenerated",
        "merge": bool(merge),
        "dimensions": valid,
        "rules": {dim: stats.get(dim, {}).get("after", 0) for dim in valid},
        "stats": stats,
        "rejected": profile.get("rejected"),
    }


def _rule_signature(item) -> tuple:
    """规则的合并去重键：同一章、同一规则文本视为同一条。"""
    if not isinstance(item, dict):
        return (None, None, str(item)[:80])
    return (
        item.get("novel_id"),
        item.get("chapter_no"),
        (item.get("rule") or "")[:80],
    )
