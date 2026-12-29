# -*- coding: utf-8 -*-
"""镜头档案蒸馏任务（`kind=narrative_lens`）的后台执行体。

与旧 `run_distill_job` 的关系：

- **并行**，不是替换。旧任务继续写 `project.style_narrative`（统计/声音/禁忌词），
  本任务只写 `project.narrative_lenses`（模式卡 + 验证过的镜头）；
- 两者共用 `DistillRun` 的进度/回执/通知，前端轮询逻辑不变；
- 生成链路把本任务的产物作为独立的【镜头档案】块注入，旧块照旧。

产物是「参考书的写法」，不是剧情：镜头是提问，模式卡只保留功能与信号，
不写入参考书人物名/地名/专有名词，避免生成时照搬。
"""
from __future__ import annotations

import logging
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.eval.analyzer import chapters_from_pairs
from app.eval.evolution import adopt_profile, analyze_chapters
from app.eval.consolidation import consolidate
from app.eval.lens_registry import LensRegistry
from app.models import DistillRun, Project, RawNovel
from app.style.jobs import (
    STATUS_RUNNING,
    STATUS_SUCCESS,
    _mark_failed,
    _make_progress_writer,
    _terminal_payload,
    _utcnow,
    emit_notice,
)
from app.style.narrative import _load_novel_chapters, resolve_distill_provider

logger = logging.getLogger(__name__)

#: 产物版本。算法或 payload 结构变化时 +1，旧档案会被判定为不匹配并重跑。
LENS_VERSION = 1

#: 档位 -> 分析规模。镜头蒸馏比旧蒸馏便宜，但仍给三档一个明确的成本梯度。
TIER_LIMITS: dict[str, dict[str, int]] = {
    "fast": {"key_limit": 6, "max_patterns": 12, "max_lenses": 3, "per_book": 2},
    "balanced": {"key_limit": 10, "max_patterns": 16, "max_lenses": 4, "per_book": 3},
    "full": {"key_limit": 12, "max_patterns": 20, "max_lenses": 5, "per_book": 3},
}


def lens_fingerprint(project: Project) -> dict:
    """镜头档案的失效键：参考书集合 + 版本。不含正文哈希（不读全量语料）。"""
    return {
        "version": LENS_VERSION,
        "source_ids": sorted(
            int(item) for item in (project.reference_novel_ids or [])
        ),
    }


def lens_profile_matches(project: Project) -> bool:
    payload = getattr(project, "narrative_lenses", None)
    return (
        isinstance(payload, dict)
        and payload.get("fingerprint") == lens_fingerprint(project)
    )


def lens_profile_ready(project: Project) -> bool:
    """新全本分析产物是否足以让生成预检放行。

    旧叙事蒸馏要跑很多片，新管线（`kind=narrative_lens`）只产模式卡 + 镜头；
    只要指纹匹配且确有可渲染内容（至少一张模式卡或一个 active 镜头），
    就不该再被 `_require_distill_ready` 用旧档的判据拦住。
    """
    if not lens_profile_matches(project):
        return False
    payload = getattr(project, "narrative_lenses", None)
    if not isinstance(payload, dict):
        return False
    if any(
        isinstance(item, dict) and str(item.get("name") or "").strip()
        for item in (payload.get("patterns") or [])
    ):
        return True
    return any(
        isinstance(item, dict)
        and item.get("status", "active") == "active"
        and str(item.get("name") or "").strip()
        for item in (payload.get("lenses") or [])
    )


def _limits(tier: str) -> dict[str, int]:
    return TIER_LIMITS.get(tier or "full", TIER_LIMITS["full"])


def _dedupe_patterns(profiles) -> list[dict]:
    """按模式名去重；同名保留证据更多的一份。"""
    by_name: dict[str, dict] = {}
    for profile in profiles:
        for pattern in profile.patterns:
            row = pattern.to_dict()
            name = str(row.get("name") or "").strip()
            if not name:
                continue
            old = by_name.get(name)
            if old is None or len(row.get("evidence") or []) > len(old.get("evidence") or []):
                by_name[name] = row
    return list(by_name.values())


def run_lens_distill_job(
    job_id: int,
    project_id: int,
    tier: str,
    force: bool = False,
) -> None:
    """后台执行镜头蒸馏；任何异常都落 failed，不让任务停在 running。"""
    db = SessionLocal()
    try:
        run = db.get(DistillRun, job_id)
        if run is None:
            logger.error("镜头蒸馏任务行不存在 job_id=%s", job_id)
            return

        run.status = STATUS_RUNNING
        run.started_at = _utcnow()
        run.progress_at = run.started_at
        run.stage = "已受理，正在准备参考语料"
        run.progress_current = 0
        run.progress_total = 0
        run.error = None
        db.commit()

        project = db.get(Project, project_id)
        if project is None:
            raise ValueError(f"project {project_id} 不存在")
        ids = [int(item) for item in (project.reference_novel_ids or [])]
        if not ids:
            raise ValueError("项目未选参考语料，无法蒸馏镜头档案")

        # 命中缓存：只比对参考书集合 + 版本，不读正文。force=True 时强制重算。
        if not force and lens_profile_matches(project):
            payload = project.narrative_lenses if isinstance(
                project.narrative_lenses, dict) else {}
            lenses = [
                item for item in (payload.get("lenses") or [])
                if isinstance(item, dict)
            ]
            active_count = sum(
                1 for item in lenses if item.get("status") == "active")
            rejected_count = sum(
                1 for item in lenses if item.get("status") == "rejected")
            run.status = STATUS_SUCCESS
            run.stage = "命中已存镜头档案，无需重算"
            run.n_chapters = sum(
                int(item.get("chapters") or 0)
                for item in (payload.get("books") or [])
                if isinstance(item, dict)
            )
            run.rule_count = active_count
            run.rejected = rejected_count
            run.progress_total = 1
            run.progress_current = 1
            run.finished_at = _utcnow()
            run.progress_at = run.finished_at
            db.commit()
            payload = _terminal_payload(db, run, "distill_done")
            payload["message"] = (
                f"镜头档案已是最新，直接复用：{active_count} 个 active 镜头。"
            )
            payload.pop("n_dimensions", None)
            emit_notice(db, run, "distill_done", payload)
            return

        provider = resolve_distill_provider()
        limits = _limits(tier)
        progress = _make_progress_writer(job_id, db)
        # 预估步数只用于进度条分母：每本书 = 选章数 + 1 次归纳 + 镜头数×验证对；
        # 实际步数由 on_step 递增，超过预估也不会把进度条打回去。
        estimated_steps = len(ids) * (
            limits["key_limit"] + 1 + limits["max_lenses"] * 3
        ) + (1 if len(ids) > 1 else 0)
        estimated_steps = max(1, estimated_steps)
        done_steps = 0

        def step(stage: str) -> None:
            nonlocal done_steps
            done_steps += 1
            progress(stage, min(done_steps, estimated_steps), estimated_steps)

        profiles = []
        books: dict[str, tuple[list, list[int]]] = {}
        usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
        for index, novel_id in enumerate(ids, start=1):
            rows = _load_novel_chapters(db, novel_id)
            if not rows:
                progress(f"参考书 {novel_id} 没有可用章节，跳过",
                         done_steps, estimated_steps)
                continue
            novel = db.get(RawNovel, novel_id)
            title = (getattr(novel, "title", None) or f"参考书{novel_id}").strip()
            chapters = chapters_from_pairs(rows)
            progress(f"正在分析《{title}》", done_steps, estimated_steps)
            profile, book_usage = analyze_chapters(
                provider, chapters, title,
                key_limit=limits["key_limit"],
                max_patterns=limits["max_patterns"],
                max_lenses=limits["max_lenses"],
                on_step=step,
            )
            profiles.append(profile)
            books[title] = (chapters, profile.key_chapters)
            for key in usage:
                usage[key] += int(book_usage.get(key) or 0)
            progress(
                f"《{title}》完成：{len(profile.patterns)} 张模式卡 / "
                f"{len(profile.lenses)} 个候选镜头",
                done_steps, estimated_steps,
            )

        if not profiles:
            raise ValueError("参考书没有可用章节，镜头蒸馏无法产出")
        if not any(profile.patterns for profile in profiles):
            raise ValueError(
                "没有产出任何模式卡（可能是模型不可用或返回格式不合法），"
                "本次不写空档案"
            )

        with tempfile.TemporaryDirectory(prefix="novel-lenses-") as tmp:
            # 注册表改走持久化默认路径（tmp 只作旧上下文占位）：跨次蒸馏保留
            # usage / win_rate / status，否则每次都是临时文件，活跃上限与淘汰
            # 永远只在单次内生效。
            registry = LensRegistry()
            registry.load()
            if len(profiles) > 1:
                step("正在跨书归纳镜头")
                result = consolidate(
                    provider, profiles, books, registry,
                    approve=True,
                    max_lenses=limits["max_lenses"],
                    per_book=limits["per_book"],
                )
                if "error" in result:
                    raise ValueError(f"跨书归纳失败：{result['error']}")
                for key in usage:
                    usage[key] += int(result.get("usage", {}).get(key) or 0)
            else:
                result = adopt_profile(profiles[0], registry, approve=True)

            # 生成侧反馈合并：上一轮 `_apply_lens_feedback` 写在项目 JSON 里的
            # usage / win_rate / retired 状态，重新蒸馏时不能丢。
            old_payload = getattr(project, "narrative_lenses", None) or {}
            old_by_name = {
                str(item.get("name") or ""): item
                for item in (old_payload.get("lenses") or [])
                if isinstance(item, dict)
            }
            for item in registry.lenses:
                old = old_by_name.get(item.name)
                if not old:
                    continue
                item.usage = int(old.get("usage") or item.usage)
                item.win_rate = float(old.get("win_rate") or item.win_rate)
                if old.get("status") == "retired":
                    item.status = "retired"
            registry.save()

            active = [item.to_dict() for item in registry.active_lenses()]
            rejected = [
                item.to_dict() for item in registry.lenses
                if item.status == "rejected"
            ]
            patterns = _dedupe_patterns(profiles)

        payload = {
            "version": LENS_VERSION,
            "fingerprint": lens_fingerprint(project),
            "source_ids": ids,
            "built_at": datetime.now(timezone.utc).isoformat(),
            "tier": tier,
            "books": [
                {
                    "title": profile.title,
                    "chapters": profile.chapters,
                    "patterns": len(profile.patterns),
                    "lenses": len(profile.lenses),
                }
                for profile in profiles
            ],
            "lenses": active + rejected,
            "patterns": patterns,
            "usage": usage,
        }
        project.narrative_lenses = payload
        run.status = STATUS_SUCCESS
        run.stage = (
            f"镜头档案完成：{len(active)} 个 active 镜头 / "
            f"{len(patterns)} 张模式卡"
        )
        run.n_chapters = sum(profile.chapters for profile in profiles)
        run.rule_count = len(active)
        run.rejected = len(rejected)
        run.finished_at = _utcnow()
        run.progress_at = run.finished_at
        run.progress_total = max(run.progress_total, 1)
        run.progress_current = run.progress_total
        db.commit()

        notice = _terminal_payload(db, run, "distill_done")
        notice["message"] = (
            f"镜头档案完成：{len(profiles)} 本参考书，"
            f"{len(active)} 个 active 镜头，{len(patterns)} 张模式卡，"
            f"实际用时 {notice.get('elapsed_text') or '—'}。"
        )
        notice.pop("n_dimensions", None)
        emit_notice(db, run, "distill_done", notice)
    except Exception as exc:  # noqa: BLE001 —— 后台任务不得往外抛
        logger.exception(
            "镜头蒸馏失败 job_id=%s project_id=%s tier=%s",
            job_id, project_id, tier,
        )
        _mark_failed(db, job_id, exc)
        run = db.get(DistillRun, job_id)
        if run is not None:
            emit_notice(db, run, "distill_failed", _terminal_payload(
                db, run, "distill_failed"))
    finally:
        try:
            db.close()
        except Exception:  # noqa: BLE001
            pass
