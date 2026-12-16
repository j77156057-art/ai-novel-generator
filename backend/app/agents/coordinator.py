"""Agent 控制面。

这里是 Assistant 与平台写入能力之间唯一的自动化边界。模型可以提出很多
动作，但协调器按风险策略决定哪些动作可以在 ``auto_pilot`` 下执行，哪些必须
回到用户确认卡。它不复制业务写入逻辑，真正的生成仍复用 assistant_generation
和既有 generation engine。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class AutonomyDecision:
    """一次自动化决策的可审计结果。"""

    kind: str
    status: str
    reason: str
    result: Mapping[str, Any] | None = None


@dataclass
class CoordinationResult:
    """协调器输出，供问答响应和 AgentRun 留痕共同消费。"""

    enabled: bool
    decisions: list[AutonomyDecision] = field(default_factory=list)

    @property
    def executed(self) -> list[AutonomyDecision]:
        return [item for item in self.decisions if item.status == "executed"]

    @property
    def deferred(self) -> list[AutonomyDecision]:
        return [item for item in self.decisions if item.status == "deferred"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "executed": [item.kind for item in self.executed],
            "deferred": [
                {"kind": item.kind, "reason": item.reason}
                for item in self.deferred
            ],
            "decisions": [
                {
                    "kind": item.kind,
                    "status": item.status,
                    "reason": item.reason,
                    **({"result": dict(item.result)} if item.result is not None else {}),
                }
                for item in self.decisions
            ],
        }


class AgentCoordinator:
    """把模型的动作提议路由给专业 Agent 或确认闸门。

    当前第一条自动执行能力是新增正文。它是幂等、可回滚、不会覆盖既有
    内容的动作。重写、删除、回滚、批量写入以及任何尚未声明为安全的动作，
    即使打开接管也只会保留为待确认卡片。
    """

    SAFE_AUTONOMOUS_ACTIONS = frozenset({("invoke_generation", "generate_next")})

    def __init__(self, *, db: Any, project: Any, enabled: bool) -> None:
        self.db = db
        self.project = project
        self.result = CoordinationResult(enabled=bool(enabled))

    def _defer(self, card: Mapping[str, Any], reason: str) -> None:
        self.result.decisions.append(
            AutonomyDecision(
                kind=str(card.get("kind") or "unknown"),
                status="deferred",
                reason=reason,
            )
        )

    @staticmethod
    def _public_result(value: Any) -> dict[str, Any]:
        """Keep the coordination trace small and never echo generated正文."""
        if not isinstance(value, Mapping):
            return {"ok": True}
        out: dict[str, Any] = {}
        for key in ("ok", "segment_no", "generation_id", "text_version", "status", "message"):
            item = value.get(key)
            if isinstance(item, (str, int, float, bool)) or item is None:
                out[key] = item
        segment = value.get("segment")
        if isinstance(segment, Mapping):
            for key in ("id", "segment_no", "chars", "text_version"):
                item = segment.get(key)
                if isinstance(item, (str, int, float, bool)) or item is None:
                    out.setdefault(key, item)
        return out or {"ok": True}

    def execute(self, cards: list[dict[str, Any]]) -> CoordinationResult:
        """执行可自动化动作，并原样保留需要确认的卡片。"""
        if not self.result.enabled:
            return self.result

        for card in cards:
            kind = str(card.get("kind") or "unknown")
            body = card.get("body") if isinstance(card.get("body"), Mapping) else {}
            action = str(body.get("action") or "")
            if (kind, action) not in self.SAFE_AUTONOMOUS_ACTIONS:
                self._defer(card, "该动作可能覆盖、删除或批量修改内容，仍需用户确认")
                continue

            try:
                from app.routers.assistant_generation import (
                    AssistantInvokeGenerationRequest,
                    _invoke_generation_impl,
                )

                request = AssistantInvokeGenerationRequest.model_validate(dict(body))
                response = _invoke_generation_impl(request, self.db, hold_lease=True)
                payload = response.body if hasattr(response, "body") else response
                if isinstance(payload, bytes):
                    payload = payload.decode("utf-8", errors="replace")
                if not isinstance(payload, Mapping):
                    payload = {"value": payload}
                self.result.decisions.append(
                    AutonomyDecision(
                        kind=kind,
                        status="executed",
                        reason="新增正文不会覆盖既有内容",
                        result=self._public_result(payload),
                    )
                )
            except Exception as exc:  # noqa: BLE001 — 自动化失败必须可见且可继续对话
                self.result.decisions.append(
                    AutonomyDecision(
                        kind=kind,
                        status="failed",
                        reason=f"自动执行失败：{type(exc).__name__}: {exc}",
                    )
                )
        return self.result
