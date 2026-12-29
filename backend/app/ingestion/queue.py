# -*- coding: utf-8 -*-
"""语料自动蒸馏的后台队列入口（上传 / 附件投放共用）。

路由只负责 `background.add_task(...)`，真正的 DB session 在后台线程里新建：
请求线程的 session 在响应返回后就关了，不能跨线程复用。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import BackgroundTasks

logger = logging.getLogger(__name__)


def _record_pipeline_usage(
    novel_id: int, started_at: datetime, source: str,
) -> None:
    """把本次流水线的 LLM 用量/耗时落到 `pipeline_json`（独立短会话）。"""
    from app.db import SessionLocal
    from app.models import LlmUsageEvent, RawNovel
    from sqlalchemy import select

    db = SessionLocal()
    try:
        rows = db.scalars(
            select(LlmUsageEvent).where(LlmUsageEvent.source == source)
        ).all()

        def _naive(value):
            if value is None:
                return None
            return value.replace(tzinfo=None) if getattr(value, "tzinfo", None) else value

        start = _naive(started_at)
        rows = [r for r in rows if (_naive(r.created_at) or start) >= start]
        prompt = sum(int(r.prompt_tokens or 0) for r in rows)
        completion = sum(int(r.completion_tokens or 0) for r in rows)
        total = sum(int(r.total_tokens or 0) for r in rows)
        cost = sum(float(r.cost_cny or 0.0) for r in rows)
        usage = {
            "calls": len(rows),
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": total,
            "cost_cny": round(cost, 6),
            "by_role": {
                role: sum(1 for r in rows if str(r.role or "") == role)
                for role in sorted({str(r.role or "") for r in rows})
            },
            "models": sorted({str(r.model or "") for r in rows if r.model}),
        }
        elapsed = round(
            (datetime.now(timezone.utc) - started_at).total_seconds(), 2
        )
        novel = db.get(RawNovel, int(novel_id))
        if novel is not None:
            state = dict(novel.pipeline_json or {})
            if usage["calls"] or not isinstance(state.get("usage"), dict):
                state["usage"] = usage
            state["last_run_elapsed_sec"] = elapsed
            novel.pipeline_json = state
            db.commit()
    finally:
        db.close()


def process_in_background(novel_id: int, options: dict | None = None) -> None:
    from app.db import SessionLocal
    from app.llm.metering import usage_scope
    from app.style.corpus_pipeline import run_corpus_pipeline

    started = datetime.now(timezone.utc)
    source = f"corpus_pipeline:{int(novel_id)}"
    db = SessionLocal()
    try:
        # 归因到书：source 带 novel_id；后台线程没有请求级 project_id。
        with usage_scope(source=source):
            run_corpus_pipeline(db, int(novel_id), **(options or {}))
    except Exception:  # noqa: BLE001 - 后台失败写 pipeline_json，不能拖垮进程
        logger.exception("语料自动蒸馏失败 novel=%s", novel_id)
    finally:
        db.close()
        try:
            _record_pipeline_usage(int(novel_id), started, source)
        except Exception:  # noqa: BLE001 - 计量失败不拖垮已完成的流水线
            logger.exception("语料蒸馏用量记录失败 novel=%s", novel_id)


def queue_corpus_pipeline(
    background: BackgroundTasks,
    novel_id: int,
    options: dict | None = None,
) -> None:
    background.add_task(process_in_background, int(novel_id), options or {})


def induction_in_background(
    project_id: int,
    novel_id: int,
    max_pairs: int | None = None,
) -> None:
    """后台跑一次书级规则归纳，状态写 `pipeline_json.rule_induction`。

    长书（几百章）按 `induction_scale` 自动取 9–20 对，单次上限 120 条；
    请求线程立即返回，前端轮询 `GET /rule-induction/status`。
    """
    from datetime import datetime, timezone

    from app.db import SessionLocal
    from app.llm.provider import LocalFallbackLLMProvider, get_llm_provider
    from app.models import Project
    from app.style.rule_induction import (
        induction_scale,
        run_induction,
        save_induction_state,
    )
    from app.style.story_map import load_story_map

    db = SessionLocal()
    try:
        project = db.get(Project, int(project_id))
        if project is None:
            return
        chapters = len(
            (load_story_map(db, int(novel_id)) or {}).get("chapters") or []
        )
        default_n, default_pairs = induction_scale(chapters)
        pairs = int(max_pairs or default_pairs)
        pairs = max(1, min(pairs, 20))
        n = max(6, default_n if max_pairs is None else pairs + 1, pairs + 1)
        save_induction_state(
            db, int(novel_id),
            status="running",
            project_id=int(project_id),
            chapters=chapters,
            max_pairs=pairs,
            n_high=n,
            started_at=datetime.now(timezone.utc).isoformat(),
            finished_at=None,
            error=None,
            result=None,
        )
        provider = get_llm_provider()
        if isinstance(provider, LocalFallbackLLMProvider):
            save_induction_state(
                db, int(novel_id),
                status="failed",
                error="没有可用的 LLM 渠道，无法归纳",
                finished_at=datetime.now(timezone.utc).isoformat(),
            )
            return
        result = run_induction(
            db, project, int(novel_id), provider,
            max_pairs=pairs, n_high=n, n_low=n,
        )
        save_induction_state(
            db, int(novel_id),
            status="done",
            finished_at=datetime.now(timezone.utc).isoformat(),
            result={
                key: result.get(key)
                for key in (
                    "rules", "passed", "precision", "written",
                    "pairs", "scene_types", "focus_dims",
                )
            },
        )
    except Exception as exc:  # noqa: BLE001 - 后台失败写状态，不拖垮进程
        logger.exception("规则归纳失败 project=%s novel=%s", project_id, novel_id)
        try:
            db.rollback()
            save_induction_state(
                db, int(novel_id),
                status="failed",
                error=f"{type(exc).__name__}: {str(exc)[:500]}",
                finished_at=datetime.now(timezone.utc).isoformat(),
            )
        except Exception:  # noqa: BLE001
            logger.exception("规则归纳失败状态写入失败 novel=%s", novel_id)
    finally:
        db.close()


def queue_rule_induction(
    background: BackgroundTasks,
    project_id: int,
    novel_id: int,
    max_pairs: int | None = None,
) -> None:
    background.add_task(
        induction_in_background, int(project_id), int(novel_id), max_pairs,
    )
