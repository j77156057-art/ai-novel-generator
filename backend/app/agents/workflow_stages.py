"""作品阶段模型：按**产物**而不是工序序号回答「现在有什么、还能深化什么」。

与 `workflow.py` 的分工：

- `workflow.py` 的 `steps` 仍是原有的线性工序链（判据、派发、动作提案），
  agent 工具和既有测试继续用它；
- 本模块只做**只读聚合**：把项目现有的产物（故事构思 / 大纲·章纲 / 角色卡 /
  文风档案 / 正文 / 校验）各算一张阶段卡，给前端替代固定进度条。

三条纪律：

1. 只读：不写库、不调模型、不改变任何工序状态。
2. 阶段之间用 `requires` 表达依赖，不算全局百分比 —— 用户可以从任意已就绪
   的阶段进入查看或继续深化，不被一条进度条推着走。
3. 产物数字全部来自现有表/字段，缺数据就说缺，不编造「完成度」。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

#: 阶段顺序只用于找「当前焦点」，不用于判罚；用户仍可点任意就绪阶段。
_STAGE_ORDER = ("concept", "outline", "cards", "style", "body", "review")

_STATE_LABELS = {
    "done": "已完成",
    "pending": "待做",
    "blocked": "卡住",
    "skipped": "不适用",
}


def _state_label(state: str, reason: str = "") -> str:
    if state == "done":
        return "已完成"
    if state == "skipped":
        return "不适用"
    if state == "blocked":
        return "卡住"
    return "下一步" if reason else _STATE_LABELS.get(state, "待做")


def _outline_entries(project: Any) -> list[str]:
    from app.generation.chapter_outline import normalize_outline

    try:
        return normalize_outline(getattr(project, "outline", None))
    except Exception:  # noqa: BLE001 —— 章纲格式异常不拖垮阶段卡
        raw = getattr(project, "outline", None)
        return [str(x) for x in raw] if isinstance(raw, (list, tuple)) else []


def _confirmed_chapters(entries: list[str]) -> int:
    from app.generation.chapter_outline import chapter_status

    count = 0
    for index in range(1, len(entries) + 1):
        try:
            if chapter_status(entries, index) == "confirmed":
                count += 1
        except Exception:  # noqa: BLE001
            continue
    return count


def _is_short(project: Any) -> bool:
    return str(getattr(project, "work_type", None) or "serial").strip().lower() == "short"


def _concept_stage(project: Any) -> dict[str, Any]:
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    chars = [c for c in (bible.get("characters") or []) if isinstance(c, dict)]
    rels = bible.get("relationships") or []
    conflicts = bible.get("conflicts") or []
    premise = str(getattr(project, "premise", "") or "").strip()
    has_concept = bool(premise or bible.get("synopsis") or chars)
    if has_concept:
        state, reason = "done", "故事构思已成型。"
    else:
        state, reason = "pending", "还没有故事构思：先定题材、主角和核心冲突。"
    summary = (
        f"{len(chars)} 个角色 · {len(rels)} 条关系 · {len(conflicts)} 条冲突"
        if has_concept else "还没有故事构思"
    )
    return {
        "id": "concept",
        "title": "故事构思",
        "state": state,
        "state_label": _state_label(state),
        "reason": reason,
        "artifact": {
            "kind": "concept",
            "count": len(chars),
            "summary": summary,
            "view": {"route": f"/projects/{project.id}", "label": "打开项目"},
        },
        "deepen_hint": (
            "我们继续深化故事构思：主角的处境、核心冲突和世界观还有哪里需要补？"
        ),
        "requires": [],
        "actions": ["propose_outline", "plan_outline"],
    }


def _outline_stage(project: Any, short: bool) -> dict[str, Any]:
    entries = _outline_entries(project)
    if short:
        return {
            "id": "outline",
            "title": "大纲 · 章纲",
            "state": "skipped",
            "state_label": "不适用",
            "reason": "短篇按整篇写，不排章纲。",
            "artifact": {
                "kind": "outline", "count": 0, "summary": "短篇不排章纲",
                "view": {"route": f"/projects/{project.id}", "label": "打开项目"},
            },
            "deepen_hint": "我们继续深化这一篇的整体构思和结尾。",
            "requires": ["concept"],
            "actions": [],
        }
    confirmed = _confirmed_chapters(entries)
    if entries:
        state = "done"
        reason = f"章纲 {len(entries)} 章，已确认 {confirmed} 章。"
    else:
        state = "pending"
        reason = "还没有章纲：先列每一章要发生什么。"
    summary = (
        f"{len(entries)} 章 · 已确认 {confirmed}" if entries else "还没有章纲"
    )
    return {
        "id": "outline",
        "title": "大纲 · 章纲",
        "state": state,
        "state_label": _state_label(state),
        "reason": reason,
        "artifact": {
            "kind": "outline",
            "count": len(entries),
            "summary": summary,
            "view": {
                "route": f"/projects/{project.id}/outline",
                "label": "查看章纲",
            },
        },
        "deepen_hint": (
            "我们继续深化大纲：这一章的节奏、转折和伏笔该怎么安排？"
        ),
        "requires": ["concept"],
        "actions": ["propose_outline", "plan_outline", "extend_plan", "replan_timeline"],
    }


def _cards_stage(project: Any) -> dict[str, Any]:
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    chars = [c for c in (bible.get("characters") or []) if isinstance(c, dict)]
    with_card = 0
    for char in chars:
        card = char.get("card") if isinstance(char.get("card"), dict) else {}
        if card.get("身份") or card.get("声纹") or card.get("能力"):
            with_card += 1
    if not chars:
        state, reason = "skipped", "还没有角色，角色卡不适用。"
    elif with_card:
        state = "done"
        reason = f"{with_card}/{len(chars)} 个角色有角色卡。"
    else:
        state, reason = "pending", "有角色但还没有角色卡。"
    return {
        "id": "cards",
        "title": "角色卡",
        "state": state,
        "state_label": _state_label(state),
        "reason": reason,
        "artifact": {
            "kind": "cards",
            "count": with_card,
            "summary": (
                f"{with_card}/{len(chars)} 个角色有卡" if chars else "没有角色"
            ),
            "view": {
                "route": f"/projects/{project.id}/cards",
                "label": "查看角色卡",
            },
        },
        "deepen_hint": (
            "我们继续深化角色卡：谁的声纹、动机或能力上限还不够清楚？"
        ),
        "requires": ["concept"],
        "actions": [],
    }


def _tier_label(key: str) -> str:
    """档位键 → 可读名（`full` / `balanced` / `fast` 是内部键，不摆给作者）。"""
    if not key:
        return ""
    try:
        from app.style.tier_config import resolve_tier

        return resolve_tier(key).name
    except Exception:  # noqa: BLE001 —— 档位表读不到就不显示档位
        return ""


def _style_stage(project: Any) -> dict[str, Any]:
    refs = getattr(project, "reference_novel_ids", None) or []
    if isinstance(refs, (str, int)):
        refs = [refs]
    # 旧项目级文风档案（`style_narrative`）列已删除（R90）：这里只剩统计档案
    # `style_profile`（纯统计、零 LLM）能表示「项目上已有文风产物」。
    has_profile = bool(getattr(project, "style_profile", None))
    tier = _tier_label(str(getattr(project, "narrative_tier", "") or "").strip())
    if not refs:
        state, reason = "skipped", "没有选参考语料，不提炼文风档案。"
        summary = "未启用文风档案"
    elif has_profile:
        state = "done"
        reason = "文风档案已就位。"
        summary = f"{len(refs)} 本参考书 · {tier or '档案已就位'}"
    else:
        state = "pending"
        reason = "选了参考语料，但还没提炼文风档案。"
        summary = f"{len(refs)} 本参考书 · 还没提炼"
    return {
        "id": "style",
        "title": "文风档案",
        "state": state,
        "state_label": _state_label(state),
        "reason": reason,
        "artifact": {
            "kind": "style",
            "count": len(refs),
            "summary": summary,
            "view": {
                "route": f"/projects/{project.id}/kg",
                "label": "查看文风与图谱",
            },
        },
        "deepen_hint": (
            "我们继续深化文风：这本书还该保留哪些特征、去掉哪些腔调？"
        ),
        "requires": ["concept"],
        "actions": [],
    }


def _body_counts(db: Any, project: Any) -> tuple[int, int, str | None]:
    from app.models import Generation

    row = db.execute(
        select(
            func.count(Generation.id),
            func.coalesce(func.sum(func.length(Generation.text)), 0),
        ).where(Generation.project_id == project.id)
    ).one()
    count, chars = int(row[0] or 0), int(row[1] or 0)
    latest = db.scalar(
        select(Generation.chapter_range)
        .where(Generation.project_id == project.id)
        .order_by(Generation.segment_no.desc())
        .limit(1)
    )
    return count, chars, latest


def _body_stage(db: Any, project: Any, short: bool, outline_ok: bool) -> dict[str, Any]:
    count, chars, latest = _body_counts(db, project)
    if count:
        state = "done"
        reason = f"已写出 {count} 段。"
    elif short:
        state, reason = "pending", "还没有正文：可以一次写完整篇。"
    elif not outline_ok:
        state = "blocked"
        reason = "没有章纲 —— 写出来的正文过不了正文审查（先补规划）。"
    else:
        state, reason = "pending", "还没有正文：按章纲写第一段。"
    return {
        "id": "body",
        "title": "正文",
        "state": state,
        "state_label": _state_label(state),
        "reason": reason,
        "artifact": {
            "kind": "body",
            "count": count,
            "summary": (
                f"{count} 段 · {chars:,} 字" if count else "还没有正文"
            ),
            "view": {
                "route": f"/projects/{project.id}",
                "label": "打开写作台",
            },
        },
        "deepen_hint": (
            "我们继续推进正文：下一段该写什么、现在还有哪些坑没填？"
        ),
        "requires": ["concept"] if short else ["outline"],
        "actions": ["invoke_generation", "extend_plan", "replan_timeline"],
    }


def _review_stage(db: Any, project: Any, body_count: int) -> dict[str, Any]:
    from app.models import EditProposal, Generation

    contracts = (
        ((getattr(project, "plot_timeline", None) or {}).get("planning") or {})
        .get("segment_contracts")
        or {}
    )
    segs = list(db.scalars(
        select(Generation.segment_no).where(Generation.project_id == project.id)
    ).all())
    missing = [int(s) for s in segs if not contracts.get(str(s))]
    pending = int(db.scalar(
        select(func.count(EditProposal.id)).where(
            EditProposal.project_id == project.id,
            EditProposal.status == "pending",
        )
    ) or 0)
    acceptance = (
        ((getattr(project, "plot_timeline", None) or {}).get("pending_acceptance") or {})
    )
    if not body_count:
        state, reason = "skipped", "还没有正文可审。"
    elif missing and not _is_short(project):
        state = "blocked"
        reason = f"第 {'、'.join(str(x) for x in missing)} 段没有段落基准。"
    elif pending:
        state = "pending"
        reason = f"有 {pending} 条待批的修改建议。"
    elif acceptance.get("state") == "accepted":
        state = "done"
        reason = "正文审查已通过。"
    else:
        state, reason = "pending", "还没做整段验收（要先跑一次整段检查）。"
    summary = (
        f"{pending} 条待批 · {len(contracts)}/{len(segs)} 段有段落基准"
        if pending else f"没有待批 · {len(contracts)}/{len(segs)} 段有段落基准"
    ) if segs else "还没有正文"
    return {
        "id": "review",
        "title": "校验与审查",
        "state": state,
        "state_label": _state_label(state),
        "reason": reason,
        "artifact": {
            "kind": "review",
            "count": pending,
            "summary": summary,
            "view": {
                "route": f"/projects/{project.id}/assistant",
                "label": "去助手处理",
            },
        },
        "deepen_hint": (
            "我们一起做正文审查：现在最该核对哪一段、有没有和设定冲突的地方？"
        ),
        "requires": ["body"],
        "actions": [
            "close_acceptance", "apply_body_repair",
            "derived_rebuild", "unlock_generation",
        ],
    }


def build_stages(db: Any, project: Any) -> list[dict[str, Any]]:
    """只读聚合：按产物生成阶段卡（不写库、不算百分比）。"""
    short = _is_short(project)
    concept = _concept_stage(project)
    outline = _outline_stage(project, short)
    cards = _cards_stage(project)
    style = _style_stage(project)
    body_count = _body_counts(db, project)[0]
    body = _body_stage(
        db, project, short,
        outline_ok=bool(_outline_entries(project)) if not short else True,
    )
    review = _review_stage(db, project, body_count)
    stages = [concept, outline, cards, style, body, review]
    # 当前焦点：第一个既不是 done 也不是 skipped 的阶段（只做展示，不做判罚）。
    focus = next(
        (s["id"] for s in stages if s["state"] not in ("done", "skipped")),
        None,
    )
    for stage in stages:
        stage["focus"] = stage["id"] == focus
    return stages
