"""蒸馏 Agent 的统一外壳。

真正的长任务仍由 ``app.style.jobs`` 执行。本模块只负责把现有作业包装成
统一 Agent 任务和产物语义，避免另造一套蒸馏引擎，也方便助理 Agent 在内部
安排研究、文风提炼和产物审核。
"""

from __future__ import annotations

from typing import Any, Mapping

from app.agents.contracts import AgentArtifact, AgentTask


def build_distiller_task(
    *,
    objective: str = "style",
    tier: str = "full",
    kind: str = "narrative",
    project_id: int | None = None,
) -> AgentTask:
    """生成蒸馏后台作业的统一声明，不调用模型。"""

    objective = str(objective or "style").strip().lower()
    if objective not in {"style", "genre", "corpus", "ai_flavor"}:
        objective = "style"
    return AgentTask(
        task_id=f"distiller.{objective}",
        agent="distiller",
        objective=objective,
        inputs=("reference_corpus", "research_brief", "feedback_memory"),
        write_policy="write_distill_artifact",
        requires_review=True,
        metadata={"tier": tier, "kind": kind, "project_id": project_id},
    )


def distiller_artifact(
    run: Mapping[str, Any] | Any,
    *,
    objective: str = "style",
) -> AgentArtifact:
    """把已有 DistillRun/API 回执转换成统一产物摘要。"""

    def read(name: str, default: Any = None) -> Any:
        if isinstance(run, Mapping):
            return run.get(name, default)
        return getattr(run, name, default)

    return AgentArtifact(
        artifact_id=f"distiller.{objective}",
        kind="distill_artifact",
        producer="distiller",
        status=str(read("status", "unknown")),
        summary={
            key: read(key)
            for key in (
                "id", "job_id", "kind", "tier", "stage", "rule_count",
                "n_chapters", "rejected", "health",
            )
            if read(key) is not None
        },
        confidence=(1.0 if str(read("status")) == "success" else None),
    )


def build_distiller_inputs(db: Any, project_id: int, *, limit: int = 20) -> dict[str, Any]:
    """为蒸馏 Agent 组装研究输入，包含作者验收反馈摘要。"""
    try:
        from app.agents.feedback import distiller_feedback_context

        feedback = distiller_feedback_context(db, int(project_id), limit=limit)
    except Exception:  # noqa: BLE001 — 反馈缺失不阻断原有蒸馏作业
        feedback = {"count": 0, "items": [], "source": "author_pipeline"}
    return {
        "feedback_memory": feedback,
        "visibility": "quality_summary_only",
        "note": "蒸馏 Agent 可用作者验收统计调整方法包，不读取正文原文。",
    }


def run_distiller_agent(
    *,
    run: Mapping[str, Any] | Any,
    objective: str = "style",
    db: Any | None = None,
    project_id: int | None = None,
) -> dict[str, Any]:
    """兼容旧作业系统的统一回执入口。

    调用方继续负责创建/调度后台作业，这里只规范回执形状，因而不会重复
    调用模型或改变现有蒸馏成本。
    """

    tier = run.get("tier", "full") if isinstance(run, Mapping) else getattr(run, "tier", "full")
    task = build_distiller_task(objective=objective, tier=str(tier))
    artifact = distiller_artifact(run, objective=objective)
    inputs = (
        build_distiller_inputs(db, int(project_id))
        if db is not None and project_id is not None else None
    )
    return {
        "agent": "distiller",
        "task": task.to_dict(),
        "artifact": artifact.to_dict(),
        "inputs": inputs,
        "next_action": "index_and_review" if artifact.status == "success" else "retry_or_resume",
    }
