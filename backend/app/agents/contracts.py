"""内部 Agent 协作契约。

平台对外只有一个总 Agent。内部的作者、蒸馏、体验和审校角色通过这里的
小型数据契约交接，避免每个入口各自发明一套字典。契约只描述任务和摘要，
不携带整章正文、秘密分支或模型原始思维链。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class AgentTask:
    """一次内部任务的声明。"""

    task_id: str
    agent: str
    objective: str
    inputs: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    write_policy: str = "read_only"
    requires_review: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "inputs": list(self.inputs),
            "depends_on": list(self.depends_on),
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class AgentArtifact:
    """Agent 产物的轻量索引。正文和原始模型输出不放在这里。"""

    artifact_id: str
    kind: str
    producer: str
    status: str
    summary: Mapping[str, Any] = field(default_factory=dict)
    source_tasks: tuple[str, ...] = ()
    confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "summary": dict(self.summary),
            "source_tasks": list(self.source_tasks),
        }


@dataclass(frozen=True)
class AgentHandoff:
    """从一个专业 Agent 交给另一个 Agent 的可公开摘要。"""

    source: str
    target: str
    artifacts: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    status: str = "ready"

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "artifacts": list(self.artifacts),
            "constraints": list(self.constraints),
        }


@dataclass(frozen=True)
class AgentDecision:
    """编辑 Agent 对多个专业结果做出的最终决定。"""

    decision: str
    accepted: tuple[str, ...] = ()
    rejected: tuple[str, ...] = ()
    reason: str = ""
    next_action: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "accepted": list(self.accepted),
            "rejected": list(self.rejected),
        }


# 这是内部组织图的单一真相源。mission.py 负责按用户意图裁剪它，
# 这里负责说明每个正式 Agent 能读什么、产出什么、能否写入。
AGENT_CONTRACTS: dict[str, dict[str, Any]] = {
    "assistant": {
        "title": "助理 Agent",
        "purpose": "理解用户意图、选择最小团队、收集证据并守住确认边界",
        "outputs": ("mission_plan", "coordination_result", "pending_action"),
        "write_policy": "route_and_propose",
    },
    "author": {
        "title": "作者 Agent",
        "purpose": "编排大纲、角色、场景、写手和终审，推动正文前进",
        "outputs": ("direction", "draft_segment", "author_report"),
        "write_policy": "write_generation_only",
    },
    "distiller": {
        "title": "蒸馏 Agent",
        "purpose": "把语料、研究和反馈压缩成可检索的风格与叙事方法产物",
        "outputs": ("research_brief", "style_rules", "distill_artifact"),
        "write_policy": "write_distill_artifact",
    },
    "experience": {
        "title": "体验 Agent",
        "purpose": "维护角色自主行为、场景状态、模拟器变量和公开剧情投影",
        "outputs": ("character_constraints", "scene_beats", "state_delta"),
        "write_policy": "write_experience_state",
    },
    "audit": {
        "title": "审校 Agent",
        "purpose": "检查连续性、伏笔兑现、OOC、重复对白和节奏风险",
        "outputs": ("continuity_findings", "review_findings", "acceptance"),
        "write_policy": "read_and_report",
    },
}


def contract_snapshot(keys: tuple[str, ...] | list[str] | None = None) -> dict[str, dict[str, Any]]:
    """返回给日志或内部提示词的稳定快照，避免暴露可变对象。"""

    wanted = tuple(keys or AGENT_CONTRACTS)
    return {
        key: {
            **AGENT_CONTRACTS[key],
            "outputs": list(AGENT_CONTRACTS[key]["outputs"]),
        }
        for key in wanted
        if key in AGENT_CONTRACTS
    }


def build_author_handoffs(
    *,
    outline: Mapping[str, Any] | None,
    writer: Mapping[str, Any] | None,
    review: Mapping[str, Any] | None,
) -> tuple[AgentArtifact, ...]:
    """把作者链路的三个阶段压成可审计产物摘要。"""

    outline = outline or {}
    writer = writer or {}
    review = review or {}
    outline_artifact = AgentArtifact(
        artifact_id="author.outline",
        kind="direction",
        producer="author.director",
        status=str(outline.get("status") or "unknown"),
        summary={
            key: outline[key]
            for key in ("chapters", "expected", "missing", "plot_state")
            if key in outline
        },
    )
    writer_artifact = AgentArtifact(
        artifact_id="author.draft_segment",
        kind="draft_segment",
        producer="author.writer",
        status=str(writer.get("status") or "unknown"),
        summary={
            key: writer[key]
            for key in ("segment_no", "chapter_range", "chars", "quality")
            if key in writer
        },
        source_tasks=("author.outline",),
    )
    review_artifact = AgentArtifact(
        artifact_id="author.acceptance",
        kind="acceptance",
        producer="audit.editor",
        status=str(review.get("status") or "unknown"),
        summary={
            key: review[key]
            for key in ("score", "issues", "rework", "status")
            if key in review
        },
        source_tasks=("author.draft_segment",),
        confidence=(float(review["score"]) / 100.0 if review.get("score") is not None else None),
    )
    return outline_artifact, writer_artifact, review_artifact


def render_contracts(keys: tuple[str, ...] | list[str] | None = None) -> str:
    """给内部 Agent 的短协议，不显示给最终用户。"""

    snapshot = contract_snapshot(keys)
    lines = ["内部 Agent 契约："]
    for key, item in snapshot.items():
        lines.append(
            f"- {key}（{item['title']}）：{item['purpose']}；"
            f"产物={'、'.join(item['outputs'])}；写入={item['write_policy']}。"
        )
    lines.append("交接只传事实摘要和约束，正文原文、秘密分支和模型思维链不得跨边界扩散。")
    return "\n".join(lines)
