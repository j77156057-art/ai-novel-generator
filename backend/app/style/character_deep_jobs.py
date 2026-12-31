"""人物深度画像后台任务（`kind=character_deep`）。

复用 `DistillRun` 的任务行：进度/状态/错误/看护字段与叙事蒸馏一致，
前端仍用 `GET /projects/{id}/distill/jobs/{job_id}` 轮询。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.db import SessionLocal
from app.models import DistillRun, Project, RawNovel
from app.style.character_deep import (
    MAX_CHARACTERS_DEFAULT, MAX_GROUPS_DEFAULT, run_character_deep,
)
from app.style.run_status import STATUS_FAILED, STATUS_RUNNING, STATUS_SUCCESS

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def run_character_deep_job(job_id: int) -> None:
    """后台执行体；异常一律落 failed，不在 running 上挂死。"""
    db = SessionLocal()
    try:
        run = db.get(DistillRun, job_id)
        if run is None:
            logger.error("深度画像任务行不存在 job_id=%s", job_id)
            return
        run.status = STATUS_RUNNING
        run.started_at = _utcnow()
        run.progress_at = run.started_at
        run.stage = "已受理，正在准备角色证据"
        run.progress_current = 0
        run.error = None
        db.commit()

        project = db.get(Project, run.project_id)
        if project is None:
            raise ValueError(f"project {run.project_id} 不存在")
        novel_id = int(run.novel_id or 0)
        if not novel_id:
            ids = [int(x) for x in (project.reference_novel_ids or [])]
            if not ids:
                raise ValueError("项目未选参考语料")
            novel_id = ids[0]
        if db.get(RawNovel, novel_id) is None:
            raise ValueError(f"语料 {novel_id} 不存在")

        scope = run.scope_json if isinstance(run.scope_json, dict) else {}
        characters = [str(x) for x in (scope.get("characters") or []) if str(x).strip()]
        max_characters = int(scope.get("max_characters") or MAX_CHARACTERS_DEFAULT)
        max_groups = int(scope.get("max_groups") or MAX_GROUPS_DEFAULT)

        from app.llm.metering import usage_scope
        from app.llm.routing import resolve_distill_provider

        provider = resolve_distill_provider()
        # Round64：计量按 **job** 归属，而不是按书归属。
        # 旧口径 `character_deep:<novel>` 是「这本书所有深度画像任务的累计」，
        # 于是第二个 job 的 usage 会把第一个 job 的调用也算进来
        # （R63 实测 job35=2 次、job36 显示 4 次 = 2+2）。
        source = f"character_deep:{novel_id}:{job_id}"

        def progress(stage: str, current: int, total: int) -> None:
            run.stage = stage
            run.progress_current = int(current)
            run.progress_total = int(total)
            run.progress_at = _utcnow()
            db.commit()

        # 旧代码固定 project_id=0，成本看板的「按项目」维度看不到深度画像；
        # 这里用 run.project_id，归属正确。
        with usage_scope(project_id=run.project_id, source=source):
            result = run_character_deep(
                db, novel_id, characters=characters,
                max_characters=max_characters, max_groups=max_groups,
                provider=provider, progress=progress,
            )
        usage = _usage_summary(db, source)
        run.status = STATUS_SUCCESS
        # 状态行同时写「结果计数」和「真实计量」：result.calls 是 builder 的逻辑
        # 调用数，usage.calls 是 provider 出口记录的实际调用数（含重试），
        # 两者不一致时用户能直接看到计费口径。
        run.stage = (
            f"深度画像完成：{result.get('profiles', 0)} 份 / "
            f"{result.get('observations', 0)} 条已核验观察"
            f"（{usage.get('calls', 0)} 次调用 / "
            f"{usage.get('total_tokens', 0):,} tokens）"
        )
        run.progress_current = run.progress_total or 1
        run.progress_total = run.progress_total or 1
        run.rule_count = int(result.get("profiles") or 0)
        run.n_chapters = int(result.get("groups") or 0)
        run.finished_at = _utcnow()
        run.progress_at = run.finished_at
        scope = dict(scope)
        scope["result"] = result
        scope["usage"] = usage
        run.scope_json = scope
        db.commit()

        from app.style.notices import emit_notice

        try:
            notice = {
                "job_id": run.id,
                "kind": "distill_done",
                "message": run.stage,
                "profiles": int(result.get("profiles") or 0),
                "observations": int(result.get("observations") or 0),
            }
            emit_notice(db, run, "distill_done", notice)
        except Exception:  # noqa: BLE001 - 通知失败不影响任务结果
            logger.warning("深度画像通知写入失败 job_id=%s", job_id, exc_info=True)
    except Exception as exc:  # noqa: BLE001 - 后台任务不得外抛
        logger.exception("深度画像失败 job_id=%s", job_id)
        try:
            run = db.get(DistillRun, job_id)
            if run is not None:
                run.status = STATUS_FAILED
                run.error = f"{type(exc).__name__}: {str(exc)[:400]}"
                run.stage = "深度画像失败"
                run.finished_at = _utcnow()
                run.progress_at = run.finished_at
                db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
    finally:
        db.close()


def _usage_summary(db, source: str) -> dict:
    from sqlalchemy import func

    from app.models import LlmUsageEvent

    row = db.query(
        func.count(LlmUsageEvent.id),
        func.coalesce(func.sum(LlmUsageEvent.total_tokens), 0),
    ).filter(LlmUsageEvent.source == source).one()
    return {"calls": int(row[0] or 0), "total_tokens": int(row[1] or 0)}
