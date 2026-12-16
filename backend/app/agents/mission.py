"""内部 Agent 任务图。

平台拥有很多专业能力，但用户只应该面对一个总 Agent。这个模块把一次用户
请求翻译成隐藏的任务图，供协调器和模型共同使用。它不执行工具，也不写库，
因此可以在任何入口复用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class AgentRole:
    key: str
    title: str
    purpose: str
    reads: tuple[str, ...]
    produces: str


ROLES: tuple[AgentRole, ...] = (
    AgentRole(
        "director", "导演 Agent", "维护全书目标、章节方向和长期因果",
        ("get_story_context", "get_kg_timeline", "get_workflow_state"),
        "direction",
    ),
    AgentRole(
        "character", "角色 Agent", "维护角色动机、知识边界、声纹和自主行动",
        ("get_character_profile", "get_experience_context", "get_fact_ledger"),
        "character_constraints",
    ),
    AgentRole(
        "scene", "场景 Agent", "组织场景空间、冲突、行动后果和对话",
        ("get_experience_context", "read_generation_segments"),
        "scene_beats",
    ),
    AgentRole(
        "simulator", "模拟器 Agent", "维护资源、属性、关系、时段和条件分支",
        ("get_experience_context", "get_fact_ledger"),
        "state_delta",
    ),
    AgentRole(
        "researcher", "研究 Agent", "补充联网资料、素材包和流派方法",
        ("web_search", "material_pack_search", "research_genre_pack"),
        "research_brief",
    ),
    AgentRole(
        "distiller", "蒸馏 Agent", "把语料、研究和反馈压缩成可检索的风格与叙事产物",
        ("reference_corpus", "research_brief", "feedback_memory"),
        "distill_artifact",
    ),
    AgentRole(
        "continuity", "连续性 Agent", "检查时间、地点、道具、因果和已知信息",
        ("get_story_context", "get_fact_ledger", "audit_generation"),
        "continuity_findings",
    ),
    AgentRole(
        "critic", "审稿 Agent", "检查钩子兑现、节奏、重复对白和人物 OOC",
        ("read_generation_segments", "get_reminders", "audit_text_quality"),
        "review_findings",
    ),
    AgentRole(
        "editor", "编辑 Agent", "合并各专业结果，形成可写入的下一步方案",
        (),
        "editorial_decision",
    ),
)

_ROLE_BY_KEY = {role.key: role for role in ROLES}


@dataclass(frozen=True)
class MissionPlan:
    intent: str
    roles: tuple[str, ...]
    parallel: tuple[tuple[str, ...], ...]
    handoffs: tuple[tuple[str, str], ...]
    write_policy: str

    def to_dict(self) -> dict:
        return {
            "intent": self.intent,
            "roles": list(self.roles),
            "parallel": [list(group) for group in self.parallel],
            "handoffs": [list(pair) for pair in self.handoffs],
            "write_policy": self.write_policy,
        }


def _has_any(text: str, words: Iterable[str]) -> bool:
    return any(word in text for word in words)


def plan_mission(query: str, *, mode: str = "flow", auto_pilot: bool = False) -> MissionPlan:
    """按用户意图选择最小 Agent 集合。

    这是路由建议，不是死板规则。模型仍可以根据工具结果追加角色，但必须先
    说明为什么需要追加，避免每个问题都把全平台所有 Agent 拉起来。
    """
    text = (query or "").strip().lower()
    roles: list[str] = []
    intent = "conversation"

    if _has_any(text, ("续写", "生成", "正文", "下一章", "改写", "重写", "继续写")):
        intent = "write"
        roles += ["director", "character", "scene", "continuity", "critic", "editor"]
    if _has_any(text, ("酒馆", "对话", "角色", "动机", "ooc", "人物")) and intent == "conversation":
        intent = "character_scene"
        roles += ["character", "scene", "continuity", "editor"]
    if _has_any(text, ("跑团", "冒险", "模拟", "属性", "资源", "关系", "加点", "后果")) and intent == "conversation":
        intent = "simulation"
        roles += ["character", "scene", "simulator", "continuity", "editor"]
    if _has_any(text, ("联网", "网页", "资料", "研究", "考据", "流派", "参考")) and intent == "conversation":
        intent = "research"
        roles += ["researcher", "continuity", "editor"]
    if _has_any(text, ("蒸馏", "提炼文风", "文风提炼", "风格档案", "语料画像")) and intent == "conversation":
        intent = "distill"
        roles += ["researcher", "distiller", "continuity", "editor"]
    if _has_any(text, ("检查", "漏洞", "重复", "审核", "诊断")) and intent == "conversation":
        intent = "review"
        roles += ["continuity", "critic", "editor"]
    if not roles:
        roles = ["director", "editor"] if mode == "free" else ["editor"]

    unique = tuple(dict.fromkeys(roles))
    if "editor" not in unique:
        unique += ("editor",)
    parallel = (tuple(role for role in unique if role not in ("editor",)),)
    if intent in {"write", "simulation", "character_scene"}:
        parallel = (
            tuple(role for role in unique if role in {"director", "character", "researcher"}),
            tuple(role for role in unique if role in {"scene", "simulator", "continuity", "critic"}),
        )
    handoffs = tuple(
        (role, "editor") for role in unique if role != "editor"
    )
    policy = (
        "auto_append_only; destructive_or_overwrite_requires_confirmation"
        if auto_pilot else "propose_writes; user_confirmation_required"
    )
    return MissionPlan(intent, unique, parallel, handoffs, policy)


def render_mission(plan: MissionPlan) -> str:
    """渲染成模型能执行的内部协作协议，不暴露给最终用户。"""
    role_lines = []
    for key in plan.roles:
        role = _ROLE_BY_KEY[key]
        tools = "、".join(role.reads) if role.reads else "各专业 Agent 的结果"
        role_lines.append(
            f"- {role.title}（{key}）：读取 {tools}；产出 {role.produces}。"
        )
    parallel_text = "；".join("、".join(group) for group in plan.parallel if group)
    handoff_text = "；".join(f"{source} → {target}" for source, target in plan.handoffs)
    return "\n".join([
        "【内部 Agent 任务图，不向用户解释实现细节】",
        f"任务类型：{plan.intent}",
        "参与角色：" + "、".join(plan.roles),
        "可并行读取：" + (parallel_text or "无"),
        "交接顺序：" + (handoff_text or "直接由编辑 Agent 处理"),
        "写入策略：" + plan.write_policy,
        "角色职责：",
        *role_lines,
        "协作纪律：每个角色只回答自己的职责，引用真实工具结果；编辑 Agent 合并前先消除冲突，"
        "不得把未确认的建议当成事实，也不得把角色秘密、未选择分支或幕后计划送进正文。",
    ])
