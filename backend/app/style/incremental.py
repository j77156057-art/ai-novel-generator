# -*- coding: utf-8 -*-
"""第三层：增量重蒸的规划与辅助块失效。

旧流程本身已经按 5 章一片、按 chunk_key 断点复用，但有两个盲区：

1. 用户看不到「这次重蒸会重跑几片」；
2. 角色声音 / 文风漂移是全书 aux 块，正文片变了仍会复用旧结果。

本模块只做规划和失效，不调用模型：

- `plan_incremental`：按当前语料重算片 key，对比断点，给出复用/待跑清单；
- `should_refresh_aux`：有正文片变化时，aux 必须重跑；
- `invalidate_aux`：删除本 scope 的 aux 断点，让下次蒸馏重算。
"""
from __future__ import annotations

AUX_PREFIX = "aux_"


def diff_keys(current_keys: list[str], done_keys: set[str]) -> dict:
    """纯函数：对比当前片与已完成片。"""
    current = set(current_keys)
    reusable = sorted(current & done_keys)
    pending = sorted(current - done_keys)
    orphan = sorted(done_keys - current)
    return {
        "reusable": reusable,
        "pending": pending,
        "orphan": orphan,
        "reusable_count": len(reusable),
        "pending_count": len(pending),
        "orphan_count": len(orphan),
    }


def should_refresh_aux(pending_count: int) -> bool:
    """只要有正文片要重跑，aux 的输入就变了，必须重算。"""
    return int(pending_count) > 0


def _aux_rebuild_calls(cfg, books: int) -> int:
    """aux 重建的真实调用量粗估（**不是 aux 行数**）。

    正文片变化后 aux 必须重算，实际调用是：
    - 角色声音：完整/平衡档「主要角色逐个 + 其余按批」，快速档整本一批；
    - 文风漂移：每本书 1 次；
    - L2 角色档案：每本书按主要角色数逐个调用；
    - 角色名审计：每 60 个名字一批，按经验取 3 批。
    """
    from app.style.narrative import (
        MAX_VOICE_CHARACTERS,
        VOICE_BATCH_SIZE,
        VOICE_MAIN_CHARACTERS,
    )

    if getattr(cfg, "voice_mode", "targeted") == "single_batch":
        voice = 1
    else:
        main = min(VOICE_MAIN_CHARACTERS, MAX_VOICE_CHARACTERS)
        rest = max(0, MAX_VOICE_CHARACTERS - main)
        voice = main + (rest + VOICE_BATCH_SIZE - 1) // VOICE_BATCH_SIZE
    per_book = voice + 1 + VOICE_MAIN_CHARACTERS + 3
    return max(1, int(books)) * per_book


def _background_calls(project, cfg, *, empty_run: bool = False) -> int:
    """续跑附带的固定后台增强调用（粗估，只用于把账说清）。

    - 蒸馏前调查 1 次（`distill_investigation`）；
    - 蒸馏后维度发现 1 次（`auto_discover_dimensions`）；
    - 镜头档案：每本书 `选章数 + 1 次归纳 + 镜头数 × 3 对验证`，多书再加 1 次
      跨书归纳；镜头指纹命中或快速档不计。

    `empty_run=True`（无待跑片、无补维）时调查/发现拿不到新输入，任务会跳过，
    这里也不计。估算失败就报 0——宁可少报，也不让预览接口因为估算挂掉。
    """
    from app.style.narrative import TIER_FAST

    calls = 0
    try:
        from app.config import settings

        if not empty_run:
            if bool(getattr(settings, "distill_investigation", True)):
                calls += 1
            if bool(getattr(settings, "auto_discover_dimensions", True)):
                calls += 1
        if (cfg.key != TIER_FAST
                and bool(getattr(settings, "auto_lens_distill", True))):
            from app.style.lens_jobs import TIER_LIMITS, lens_profile_matches

            if not lens_profile_matches(project):
                limits = TIER_LIMITS.get(cfg.key, TIER_LIMITS["full"])
                books = max(1, len(project.reference_novel_ids or []))
                calls += books * (
                    limits["key_limit"] + 1 + limits["max_lenses"] * 3)
                if books > 1:
                    calls += 1
    except Exception:  # noqa: BLE001 —— 估算失败就不报后台数
        return 0
    return calls


def _latest_scope(db, project_id: int) -> str | None:
    """找断点最多的 scope 作为增量基线（版本升级后 scope 会变）。"""
    from sqlalchemy import func

    from app.models import DistillChunk

    row = db.query(
        DistillChunk.scope, func.count(DistillChunk.id)
    ).filter(DistillChunk.project_id == project_id).group_by(
        DistillChunk.scope
    ).order_by(func.count(DistillChunk.id).desc()).first()
    return str(row[0]) if row else None


def plan_incremental(db, project, *, max_chapters: int = 180) -> dict:
    """规划一次增量重蒸；返回片级清单与预计调用量。"""
    from app.models import DistillChunk
    from app.style.narrative import (
        MIN_CHAPTERS_PER_CHUNK,
        TIER_FAST,
        _chunk_key,
        _load_done_chunks,
        _load_novel_chapters,
        distill_resume_scope,
        resolve_tier,
        sample_chapters_for_tier,
        tier_with_sampling,
    )

    novel_ids = [
        int(item) for item in (project.reference_novel_ids or [])
        if str(item).isdigit()
    ]
    cfg = resolve_tier(getattr(project, "narrative_tier", None))
    cfg = tier_with_sampling(
        cfg, getattr(project, "narrative_sample_chapters", None))
    scope = distill_resume_scope(novel_ids, cfg, max_chapters, db)
    baseline_scope = _latest_scope(db, project.id) or scope
    done = _load_done_chunks(db, project.id, baseline_scope)

    current: list[dict] = []
    chapters_sampled = 0
    for novel_id in novel_ids:
        chapters = _load_novel_chapters(db, novel_id)
        if not chapters:
            continue
        sampled = sample_chapters_for_tier(chapters, cfg)
        chapters_sampled += len(sampled)
        for start in range(0, len(sampled), MIN_CHAPTERS_PER_CHUNK):
            chunk = sampled[start:start + MIN_CHAPTERS_PER_CHUNK]
            text = "\n\n".join(body for _, body in chunk if body)
            if not text:
                continue
            chapter_range = f"{chunk[0][0]}-{chunk[-1][0]}"
            current.append({
                "novel_id": novel_id,
                "range": chapter_range,
                "key": _chunk_key(novel_id, chapter_range, text),
            })

    diff = diff_keys([row["key"] for row in current], set(done))
    by_key = {row["key"]: row for row in current}
    pending_rows = [
        by_key[key] for key in diff["pending"] if key in by_key
    ]
    # 每片的真实调用数按片计算（第一片多一条反向禁忌；维度越多调用越多），
    # 不再拿固定倍数糊一个数。
    from app.style.narrative import chunk_call_count

    pending_calls = sum(
        chunk_call_count(
            cfg, db,
            first_chunk=str(row.get("range") or "").startswith("1-"),
        )
        for row in pending_rows
    )
    aux_rows = db.query(DistillChunk).filter(
        DistillChunk.project_id == project.id,
        DistillChunk.scope == baseline_scope,
        DistillChunk.chunk_key.like(f"{AUX_PREFIX}%"),
    ).count()
    refresh_aux = should_refresh_aux(diff["pending_count"])
    aux_calls = _aux_rebuild_calls(cfg, len(novel_ids)) if refresh_aux else 0
    scope_match = scope == baseline_scope
    # 跨版本复用旧片时，旧片不含新增维度，续跑会额外做一次补维调用。
    # 维度清单 = 固定 v9 深维 + 平台已采纳的动态维度；快速档不蒸馏这些
    # 维度（补了反而破坏档位语义），预估里也不计。
    from app.style.deep_dims import missing_dimensions

    missing_dims: list[str] = []
    if cfg.key != TIER_FAST:
        from app.style.dimension_registry import adopted_dimension_definitions

        extra_names = [
            item["name"] for item in adopted_dimension_definitions(db)
            if item.get("name")
        ]
        missing_dims = missing_dimensions(
            getattr(project, "style_narrative", None) or {}, extra_names)
    fill_calls = 1 if (not scope_match and missing_dims) else 0
    if diff["pending_count"] == 0:
        recommendation = (
            "无需重蒸：所有片与 aux 都可复用"
            if scope_match
            else "内容未变，但档位/版本/已采纳维度有变化：可复用旧片，"
                 "再用第二层补新维度，不必整本重蒸"
        )
    else:
        recommendation = (
            f"需重跑 {diff['pending_count']} 片"
            + (f"，并重算 aux（声音/L2/审计/漂移，约 {aux_calls} 次调用）"
               if refresh_aux else "")
            + ("" if scope_match else "；其余片复用旧 scope，新维度走第二层补维")
        )
    if fill_calls:
        recommendation += "（另含 1 次补维调用）"
    empty_run = diff["pending_count"] == 0 and fill_calls == 0
    background_calls = _background_calls(project, cfg, empty_run=empty_run)
    return {
        "scope": scope,
        "baseline_scope": baseline_scope,
        "scope_match": scope_match,
        "tier": cfg.key,
        "tier_name": getattr(cfg, "name", cfg.key),
        "chapters_sampled": chapters_sampled,
        "chunks_total": len(current),
        "reusable_chunks": diff["reusable_count"],
        "reusable_keys": diff["reusable"],
        "pending_chunks": pending_rows,
        "orphan_chunks": diff["orphan_count"],
        "aux_cached": aux_rows,
        "refresh_aux": refresh_aux,
        "aux_rebuild_calls": aux_calls,
        "deep_dims_missing": missing_dims,
        "deep_fill_calls": fill_calls,
        "pending_call_count": pending_calls,
        "estimated_calls": pending_calls + aux_calls + fill_calls,
        # 片级之外的后台增强调用（蒸馏前调查 / 维度发现 / 镜头档案）：
        # 不计进 `estimated_calls`（那是片级口径），单独报，避免「1 次调用」
        # 让用户以为续跑真的只花一次钱。
        "background_calls": background_calls,
        "estimated_total_calls": (
            pending_calls + aux_calls + fill_calls + background_calls
        ),
        "recommendation": recommendation,
    }


def invalidate_aux(db, project_id: int, scope: str) -> int:
    """删除本 scope 的 aux 断点；返回删除行数。"""
    from app.models import DistillChunk

    rows = db.query(DistillChunk).filter(
        DistillChunk.project_id == project_id,
        DistillChunk.scope == scope,
        DistillChunk.chunk_key.like(f"{AUX_PREFIX}%"),
    ).all()
    for row in rows:
        db.delete(row)
    if rows:
        db.commit()
    return len(rows)


def remap_aux(db, project_id: int, from_scope: str, to_scope: str) -> int:
    """把 aux 块改挂到新 scope（内容未变时复用，避免白算声音/漂移）。"""
    from app.models import DistillChunk

    if from_scope == to_scope:
        return 0
    rows = db.query(DistillChunk).filter(
        DistillChunk.project_id == project_id,
        DistillChunk.scope == from_scope,
        DistillChunk.chunk_key.like(f"{AUX_PREFIX}%"),
    ).all()
    for row in rows:
        row.scope = to_scope
    if rows:
        db.commit()
    return len(rows)


def remap_chunks(
    db,
    project_id: int,
    from_scope: str,
    to_scope: str,
    *,
    keep_keys: set[str] | None = None,
) -> int:
    """把旧 scope 里内容未变的片改挂到新 scope，让主流程直接复用。"""
    from app.models import DistillChunk

    if from_scope == to_scope:
        return 0
    rows = db.query(DistillChunk).filter(
        DistillChunk.project_id == project_id,
        DistillChunk.scope == from_scope,
    ).all()
    moved = 0
    for row in rows:
        if str(row.chunk_key).startswith(AUX_PREFIX):
            continue
        if keep_keys is not None and row.chunk_key not in keep_keys:
            continue
        row.scope = to_scope
        moved += 1
    if moved:
        db.commit()
    return moved


def incremental_summary(plan: dict) -> dict:
    """把计划压成前端/回执用的摘要。"""
    pending = plan.get("pending_chunks") or []
    return {
        "scope_match": plan.get("scope_match"),
        "reusable_chunks": plan.get("reusable_chunks"),
        "pending_chunks": len(pending),
        "pending_ranges": [row.get("range") for row in pending[:10]],
        "aux_cached": plan.get("aux_cached"),
        "refresh_aux": plan.get("refresh_aux"),
        "deep_dims_missing": len(plan.get("deep_dims_missing") or []),
        "deep_fill_calls": plan.get("deep_fill_calls", 0),
        "estimated_calls": plan.get("estimated_calls"),
        "background_calls": plan.get("background_calls", 0),
        "estimated_total_calls": plan.get(
            "estimated_total_calls", plan.get("estimated_calls")),
        "recommendation": plan.get("recommendation"),
    }


def prepare_incremental_run(db, project) -> dict:
    """为新 scope 做好增量准备：复用旧片；内容变了才清 aux。

    必须在 `project_narrative` 之前调用。调用后主流程会按新 scope 跑：
    未变片命中缓存、变化片重跑。跨版本复用可能缺新采纳维度，这些维度由
    第二层 `fill_deep_dimensions` 补。

    aux（角色声音/文风漂移）的输入是正文：正文没变时跟着旧片一起改挂到
    新 scope，不重算；正文有片变化（`refresh_aux`）才删除，让主流程重算。
    """
    plan = plan_incremental(db, project)
    if plan["scope_match"]:
        return {
            "action": "reuse",
            "moved": 0,
            "aux_moved": 0,
            "aux_removed": 0,
            "plan": plan,
        }
    moved = remap_chunks(
        db, project.id, plan["baseline_scope"], plan["scope"],
        keep_keys=set(plan["reusable_keys"]),
    )
    if plan.get("refresh_aux"):
        aux_moved = 0
        removed = invalidate_aux(db, project.id, plan["baseline_scope"])
    else:
        aux_moved = remap_aux(
            db, project.id, plan["baseline_scope"], plan["scope"])
        removed = 0
    return {
        "action": "remapped",
        "moved": moved,
        "aux_moved": aux_moved,
        "aux_removed": removed,
        "plan": plan,
    }
