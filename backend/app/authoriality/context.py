"""Phase B（最小闭环）：作者性合约 → Writer 提示词软焦点层 + 可解释 prompt trace。

## 分层与硬边界

- **硬层**：连续性事实、角色知情边界、已锁定剧情/必须发生的章节节点、待兑现伏笔、
  物件/位置状态、安全/权限约束——仍由既有 prompt 块原样保留；本模块不裁剪、
  不重写、不替代它们。冲突时以硬事实/安全约束为准；trace 记录这些通道在本次
  提示词中“存在且始终保留”（`hard_layer.channels`）。
- **软层**：作者 `confirmed/pinned` 的作者性合约（当前章有效条目 + 逐章策略）：
  * `focus_count` 限制本场**重点展开的焦点锚点**数（`scene_priority` + `obsession`；
    pinned 优先、其次 scene_priority），超出部分不注入并写入 `omitted_entries`
    （`reason="focus_budget_exceeded"`）；
  * `pov_notice/pov_ignore/pov_misread`、`silence`、`underwrite` 全部按当前章
    作用域选入（它们是写法/注意力约束，不是可无限扩大的焦点）；
  * `pov_misread` 可带结构化三元组 `pov_character/misread_target/misread_action`，
    渲染为可按演的视角人物 / 误读对象 / 可见行动；旧文本条目仍兼容；
  * 章节策略可带 `required_change`（本章必须发生的变化 / 关系突破 / 兑现）。
    高潮 / 终章或 `closure_level=high` 的收尾章自动要求一次不可逆选择，且书级
    `underwrite`（“只留悬念 / 不重新交代”）只服务前中场、在这些章会被省略并写入
    trace（`reason="book_underwrite_deferred_to_closing"`），避免压住兑付；
  * 章节策略可带 `must_not`（写后逐条负向验收）与 `ending_action`（终章最后动作）；
    书级焦点按历史验收 `focus_usage` 做衰减冷却：用过的锚点默认冷却 1 章，只是复读的
    冷却 2 章（`reason="authorial_focus_cooldown"`），并明确要求再次出现必须带来变化；
  * 焦点权重：章/场作用域（当前触发）> 卷作用域（当前卷权重，需总纲分卷可解析）> 书级；
    同一书级/卷级焦点还受最近 N 章最多选入 K 次的窗口上限约束；每个已选焦点锚点在
    正文中出现次数超过 `motif_cap` 会被审计算出 `overused` 并阻断/返修；
  * 当前章选入作者确认/置顶的 `silence` 或 `pov_misread` 时，`极短纯对白段占比`
    单项硬闸降级为影子记录（度量/告警/trace 保留，其它硬指标不变）；
  * 未确认（`proposed`）、已停用（`retired`）、作用域不适用或当前卷不匹配的
    `volume` 条目不会进入提示词，原因逐条写进 trace（`reason`）。
- **默认零变化**：项目没有合约行、或没有生效条目且当前章未设置策略时，不返回
  提示词块，也不写 trace；旧项目/旧测试的 prompt 与 quality 逐字节不变。
- **不碰**：Creative Spark、文学仲裁、候选池打分、去 AI 味改写/补写/压缩默认逻辑；
  本模块不调用模型、不写库。
"""
from __future__ import annotations

import copy
import hashlib
import re
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authoriality.contract import (
    CLOSURE_LABELS,
    KIND_LABELS,
    MAX_CHAPTER,
    POV_STRUCTURED_FIELDS,
    ROLE_META,
    _scope_matches,
    build_effective,
    resolve_chapter_entries,
)
from app.models import AuthorialContract
from app.config import settings

TRACE_VERSION = 1

#: 硬层通道：channel key → 中文标签。缺省时只记录实际存在的通道；safety 恒记录。
HARD_CHANNEL_LABELS: dict[str, str] = {
    "safety_permissions": "安全 / 权限 / 平台约束",
    "continuity_facts": "连续性事实 / 跨章台账",
    "cast_and_knowledge_scope": "角色知情边界 / 本章可用阵容",
    "required_chapter_nodes": "已锁定章纲 / 必须发生的章节节点",
    "pending_foreshadowing": "待兑现伏笔 / 期限",
    "object_holding_state": "物件与位置 / 持有状态",
    "story_cards": "作者设定卡事实",
    "canon_world_facts": "知识图谱 / 世界事实",
    "replay_guard": "不得复述前情的硬约束",
}

_SOFT_REASON_BY_KIND: dict[str, str] = {
    "scene_priority": "scene_priority_selected",
    "obsession": "obsession_selected",
    "pov_notice": "pov_notice_selected",
    "pov_ignore": "pov_ignore_selected",
    "pov_misread": "pov_misread_selected",
    "silence": "silence_selected",
    "underwrite": "underwrite_selected",
}

_FOCUS_KINDS = frozenset({"scene_priority", "obsession"})
_SHORT_TEXT_LIMIT = 160
_GATE_WAIVER_KINDS: tuple[str, ...] = ("silence", "pov_misread")
_DIALOGUE_GATE_METRIC = "极短纯对白段占比"
_ACTION_LABELS = {
    "burned": "烧毁", "destroyed": "销毁", "consumed": "用尽", "handed_over": "交出",
    "lost": "遗失", "opened": "拆开/打开", "closed": "关闭/锁上", "power_off": "停电",
    "healed": "伤口愈合", "reacquired": "重新获得",
}
_FACT_LABELS = {
    "time": "时间/期限", "number": "数字/数量", "testimony": "口供/知情",
    "location": "位置", "custody": "持有人",
}


def _clip(text: Any, limit: int = _SHORT_TEXT_LIMIT) -> str:
    value = str(text or "")
    return value if len(value) <= limit else value[: max(1, limit - 1)] + "…"


def _is_closing_chapter(effective: Mapping[str, Any]) -> bool:
    """高收束/收尾章：书级“只留悬念”省略项不再压制兑现（由 trap 规则处理）。"""
    role = str(effective.get("chapter_role") or "normal")
    closure = str(effective.get("closure_level") or "medium")
    return closure == "high" or role in {"climax", "finale"}


def _is_structured_misread(item: Mapping[str, Any]) -> bool:
    return item.get("kind") == "pov_misread" and all(
        isinstance(item.get(field), str) and bool(str(item.get(field)).strip())
        for field in POV_STRUCTURED_FIELDS
    )


def _safe_chapter(chapter: Any) -> int | None:
    if isinstance(chapter, bool) or chapter is None:
        return None
    try:
        value = int(chapter)
    except (TypeError, ValueError):
        return None
    return value if 1 <= value <= MAX_CHAPTER else None


_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def _cn_number(text: str) -> int | None:
    value = str(text or "").strip()
    if not value:
        return None
    if value.isdigit():
        return int(value)
    if value in _CN_DIGITS:
        return _CN_DIGITS[value]
    if "十" in value:
        left, _, right = value.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        if (left and left not in _CN_DIGITS) or (right and right not in _CN_DIGITS):
            return None
        return tens * 10 + ones
    return None


def _volume_ref_matches(ref: Any, volume: Mapping[str, Any]) -> bool:
    """把 scope_ref（卷名/卷号/第N卷/起止章）匹配到当前卷。"""
    raw = str(ref or "").strip()
    if not raw or not isinstance(volume, Mapping):
        return False
    title = str(volume.get("title") or "").strip()
    if title and (
        raw.casefold() == title.casefold()
        or (len(title) >= 2 and (title.casefold() in raw.casefold() or raw.casefold() in title.casefold()))
    ):
        return True
    try:
        index = int(volume.get("index") or 0)
        start = int(volume.get("start") or 0)
        end = int(volume.get("end") or 0)
    except (TypeError, ValueError):
        return False
    cleaned = re.sub(r"(?:第|[卷部篇\s])", "", raw)
    number = _cn_number(cleaned)
    if number is not None and index and number == index:
        return True
    m = re.fullmatch(r"\s*(\d+)\s*[-–—~至]\s*(\d+)\s*", raw)
    if m and int(m.group(1)) == start and int(m.group(2)) == end:
        return True
    return False


def resolve_current_volume(db: Any, project_id: int, chapter: int) -> dict[str, Any] | None:
    """只读解析当前章所属卷（来自当前生效全书总纲的 volumes）。

    没有总纲/分卷或读取失败时返回 None；不写库、不调模型。
    """
    if db is None or not project_id or not chapter:
        return None
    try:
        from app.generation import story_plan

        row = story_plan.active_row(db, project_id)
        if row is None:
            return None
        payload = getattr(row, "payload", None)
        plan = payload.get("plan") if isinstance(payload, Mapping) else None
        volumes = plan.get("volumes") if isinstance(plan, Mapping) else None
        for index, item in enumerate(volumes or [], 1):
            if not isinstance(item, Mapping):
                continue
            try:
                start, end = int(item.get("start")), int(item.get("end"))
            except (TypeError, ValueError):
                continue
            if start <= int(chapter) <= end:
                return {
                    "index": index,
                    "title": str(item.get("title") or "").strip(),
                    "start": start,
                    "end": end,
                }
    except Exception:  # noqa: BLE001 —— 总纲缺失/旧库不影响原行为
        return None
    return None


def _scope_weight(item: Mapping[str, Any], current_volume: Mapping[str, Any] | None = None) -> float:
    scope = str(item.get("scope") or "book")
    if scope == "scene":
        base = 4.0
    elif scope == "chapter":
        base = 3.0
    elif scope == "volume":
        base = 2.0 if current_volume and _volume_ref_matches(item.get("scope_ref"), current_volume) else 0.0
    elif scope == "book":
        base = 1.0
    else:
        base = 0.0
    if base <= 0:
        return 0.0
    if item.get("status") == "pinned":
        base += 0.75
    if item.get("kind") == "scene_priority":
        base += 0.25
    return base


def _prior_ledger_snapshot(
    audits: list[dict[str, Any]] | None,
    chapter: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """取最近一次已审阅验收的不可逆状态/事实账本快照，供下一章 Writer 提示使用。"""
    reviewed = [
        audit for audit in (audits or [])
        if isinstance(audit, dict)
        and audit.get("status") == "reviewed"
        and 0 < int(audit.get("chapter") or 0) < int(chapter)
    ]
    if not reviewed:
        return [], [], []
    latest = max(reviewed, key=lambda audit: int(audit.get("chapter") or 0))
    states = [
        {
            "subject": str(entry.get("subject") or ""),
            "action": str(entry.get("action") or ""),
            "state": str(entry.get("state") or ""),
            "chapter": int(entry.get("chapter") or 0),
        }
        for entry in (latest.get("ledger_after") or [])[:12]
        if isinstance(entry, Mapping) and str(entry.get("subject") or "").strip()
    ]
    facts = [
        {
            "category": str(entry.get("category") or ""),
            "subject": str(entry.get("subject") or ""),
            "value": str(entry.get("value") or ""),
            "holder": str(entry.get("holder") or ""),
            "speaker": str(entry.get("speaker") or ""),
            "chapter": int(entry.get("chapter") or 0),
        }
        for entry in (latest.get("fact_ledger_after") or [])[:12]
        if isinstance(entry, Mapping) and str(entry.get("subject") or "").strip()
    ]
    objects = [
        {
            "object": str(entry.get("object") or ""),
            "holder": str(entry.get("holder") or ""),
            "state": str(entry.get("state") or ""),
            "first_seen_chapter": int(entry.get("first_seen_chapter") or 0),
            "last_seen_chapter": int(entry.get("last_seen_chapter") or 0),
            "irreversible_action": str(entry.get("irreversible_action") or ""),
        }
        for entry in (latest.get("object_ledger_after") or [])[:12]
        if isinstance(entry, Mapping) and str(entry.get("object") or "").strip()
    ]
    return states, facts, objects


def _hard_layer_trace(hard_channels: Mapping[str, Any] | None) -> dict[str, Any]:
    channels: list[dict[str, Any]] = []
    supplied = dict(hard_channels or {})

    def add(name: str, chars: int = 0, *, source: str = "existing_prompt_block") -> None:
        channels.append(
            {
                "id": f"hard:{name}",
                "label": HARD_CHANNEL_LABELS.get(name, name),
                "source": source,
                "reason": "always_retained",
                "chars": int(chars),
            }
        )

    # 安全/权限/平台约束不依赖调用方传值，恒视为存在（硬层最高优先）。
    add("safety_permissions", 0, source="system_policy")
    for name, label in HARD_CHANNEL_LABELS.items():
        if name == "safety_permissions" or name not in supplied:
            continue
        raw = supplied.get(name)
        if isinstance(raw, bool):
            if not raw:
                continue
            chars = 0
        else:
            try:
                chars = int(raw)
            except (TypeError, ValueError):
                chars = 0
            if chars <= 0:
                continue
        add(name, chars)
    return {
        "policy": "hard_facts_and_safety_always_win",
        "channels": channels,
    }


def build_soft_selection(
    entries: list[dict[str, Any]],
    chapter_policies: dict[str, Any] | None,
    chapter: int,
    *,
    focus_history: list[dict[str, Any]] | None = None,
    current_volume: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """纯函数：给定合约条目/策略，决定注入与省略（不碰 DB/模型/文件）。"""
    policies = chapter_policies if isinstance(chapter_policies, dict) else {}
    effective = build_effective(entries, policies, chapter)
    active = resolve_chapter_entries(entries, chapter)
    if current_volume:
        active_ids = {str(item.get("id") or "") for item in active}
        for item in entries:
            if (
                isinstance(item, dict)
                and item.get("status") in ("confirmed", "pinned")
                and str(item.get("scope") or "book") == "volume"
                and str(item.get("id") or "") not in active_ids
                and _volume_ref_matches(item.get("scope_ref"), current_volume)
            ):
                active.append(copy.deepcopy(item))
    policy_raw = policies.get(str(chapter))
    has_author_policy = isinstance(policy_raw, dict)
    closing_chapter = _is_closing_chapter(effective)

    focus_indexed = [
        (index, item)
        for index, item in enumerate(active)
        if item.get("kind") in _FOCUS_KINDS and _scope_weight(item, current_volume) > 0
    ]
    focus_indexed.sort(
        key=lambda pair: (-_scope_weight(pair[1], current_volume), pair[0])
    )
    focus_limit = max(1, min(3, int(effective.get("focus_count") or 1)))
    # 焦点衰减 / 冷却：上一章用过的书级/卷级焦点默认冷却 1 章；只是复读或超出
    # 母题上限的冷却 2 章；最近 N 章用满 K 次的再触发窗口上限。章/场作用域是
    # 作者明确为本章触发，绕过冷却/窗口上限；历史为空时旧行为不变。
    cooldown: dict[str, dict[str, Any]] = {}
    if focus_history:
        from app.authoriality.acceptance import focus_cooldown_state

        cooldown = focus_cooldown_state(focus_history)
    cooled_ids: dict[str, dict[str, Any]] = {}
    window_capped: dict[str, dict[str, Any]] = {}
    window = max(2, int(getattr(settings, "authorial_motif_window", 4)))
    window_max = max(1, int(getattr(settings, "authorial_motif_window_max", 2)))
    eligible_focus: list[tuple[int, dict[str, Any]]] = []
    for index, item in focus_indexed:
        item_id = str(item.get("id") or "")
        state = cooldown.get(item_id)
        scope = str(item.get("scope") or "book")
        if scope in ("book", "volume") and state:
            if int(state.get("cooldown_until_chapter") or 0) >= chapter:
                cooled_ids[item_id] = state
                continue
            recent = [
                int(ch) for ch in (state.get("use_chapters") or [])
                if chapter - window <= int(ch) < chapter
            ]
            if len(recent) >= window_max:
                window_capped[item_id] = {
                    **state,
                    "recent_use_chapters": recent,
                    "window": window,
                    "window_max": window_max,
                }
                continue
        eligible_focus.append((index, item))
    selected_focus = [item for _, item in eligible_focus[:focus_limit]]
    selected_focus_ids = {str(item.get("id") or "") for item in selected_focus}
    selected_other = [
        item
        for item in active
        if item.get("kind") not in _FOCUS_KINDS
        and item.get("kind") in _SOFT_REASON_BY_KIND
        # 书级 underwrite（“只留悬念/不必重新交代”）只服务前中场；
        # 进入高潮/终章/高收束章时从本块省略，避免压住本章必须发生的兑现。
        and not (
            closing_chapter
            and item.get("kind") == "underwrite"
            and str(item.get("scope") or "book") == "book"
        )
    ]
    book_underwrite_deferred_ids = [
        str(item.get("id") or "")
        for item in active
        if closing_chapter
        and item.get("kind") == "underwrite"
        and str(item.get("scope") or "book") == "book"
    ]
    selected_ids = selected_focus_ids | {str(item.get("id") or "") for item in selected_other}

    soft_layer: list[dict[str, Any]] = []
    for item in active:
        item_id = str(item.get("id") or "")
        if item_id not in selected_ids:
            continue
        kind = str(item.get("kind") or "")
        record = {
            "id": item_id,
            "kind": kind,
            "kind_label": KIND_LABELS.get(kind, kind),
            "text": str(item.get("text") or ""),
            "source": str(item.get("source") or "author"),
            "status": str(item.get("status") or ""),
            "scope": str(item.get("scope") or "book"),
            "scope_ref": item.get("scope_ref"),
            "reason": _SOFT_REASON_BY_KIND.get(kind, "selected"),
        }
        for field in POV_STRUCTURED_FIELDS:
            value = item.get(field)
            if isinstance(value, str) and value.strip():
                record[field] = value.strip()
        soft_layer.append(record)

    omitted_entries: list[dict[str, Any]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        if item_id in selected_ids:
            continue
        kind = str(item.get("kind") or "")
        status = str(item.get("status") or "")
        scope = str(item.get("scope") or "book")
        record: dict[str, Any] = {
            "id": item_id,
            "kind": kind,
            "text": _clip(item.get("text")),
            "status": status,
            "scope": scope,
            "scope_ref": item.get("scope_ref"),
        }
        if status == "proposed":
            record["reason"] = "awaiting_author_confirmation"
        elif status == "retired":
            record["reason"] = "retired"
        elif status not in ("confirmed", "pinned"):
            record["reason"] = "inactive_status"
        elif not (
            _scope_matches(item, chapter)
            or (
                scope == "volume"
                and current_volume is not None
                and _volume_ref_matches(item.get("scope_ref"), current_volume)
            )
        ):
            record["reason"] = (
                ("volume_scope_not_resolved" if current_volume is None else "volume_not_current")
                if scope == "volume" else "scope_not_applicable"
            )
        elif closing_chapter and kind == "underwrite" and scope == "book":
            record["reason"] = "book_underwrite_deferred_to_closing"
            record["deferred_for"] = "closing_chapter"
        elif kind in _FOCUS_KINDS:
            if item_id in cooled_ids:
                state = cooled_ids[item_id]
                record["reason"] = "authorial_focus_cooldown"
                record["last_used_chapter"] = state.get("last_used_chapter")
                record["cooldown_until_chapter"] = state.get("cooldown_until_chapter")
                record["repeat_only"] = bool(state.get("repeat_only"))
                record["overused"] = bool(state.get("overused"))
                omitted_entries.append(record)
                continue
            if item_id in window_capped:
                state = window_capped[item_id]
                record["reason"] = "authorial_focus_window_cap"
                record["recent_use_chapters"] = state.get("recent_use_chapters")
                record["window"] = state.get("window")
                record["window_max"] = state.get("window_max")
                if item.get("status") == "pinned":
                    record["pinned_but_motif_capped"] = True
                omitted_entries.append(record)
                continue
            if item.get("status") == "pinned":
                record["pinned_but_over_budget"] = True
            record["reason"] = "focus_budget_exceeded"
            record["focus_count"] = focus_limit
        elif kind not in _SOFT_REASON_BY_KIND:
            record["reason"] = "unsupported_kind"
        else:
            record["reason"] = "not_selected"
        omitted_entries.append(record)

    chapter_policy = {
        "source": "author" if has_author_policy else "default",
        "chapter_role": effective["chapter_role"],
        "closure_level": effective["closure_level"],
        "linger_budget": effective["linger_budget"],
        "focus_count": focus_limit,
        "required_change": effective.get("required_change"),
    }
    if effective.get("must_not"):
        chapter_policy["must_not"] = list(effective.get("must_not") or [])
    if effective.get("ending_action"):
        chapter_policy["ending_action"] = effective.get("ending_action")
    waiver_kinds = sorted(
        {
            str(item.get("kind") or "")
            for item in selected_other
            if str(item.get("kind") or "") in _GATE_WAIVER_KINDS
        }
    )
    dialogue_gate_waiver = None
    if waiver_kinds:
        dialogue_gate_waiver = {
            "gate_metric": _DIALOGUE_GATE_METRIC,
            "mode": "shadow_only",
            "reason": "author_confirmed_silence_or_pov_misread",
            "source_kinds": waiver_kinds,
            "selected_entry_ids": [
                item["id"]
                for item in selected_other
                if str(item.get("kind") or "") in _GATE_WAIVER_KINDS
            ],
        }
    prior_irreversible_states, prior_facts, prior_objects = _prior_ledger_snapshot(
        focus_history, chapter
    )
    return {
        "effective": effective,
        "soft_layer": soft_layer,
        "omitted_entries": omitted_entries,
        "chapter_policy": chapter_policy,
        "focus_limit": focus_limit,
        "active_count": len(active),
        "has_author_policy": has_author_policy,
        "closing_chapter": closing_chapter,
        "book_underwrite_deferred_ids": book_underwrite_deferred_ids,
        "focus_cooldown": [
            {
                "id": entry_id,
                **state,
            }
            for entry_id, state in cooled_ids.items()
        ],
        "focus_window_caps": [
            {"id": entry_id, **state}
            for entry_id, state in window_capped.items()
        ],
        "prior_irreversible_states": prior_irreversible_states,
        "prior_facts": prior_facts,
        "prior_objects": prior_objects,
        "current_volume": dict(current_volume) if current_volume else None,
        "motif_cap": int(getattr(settings, "authorial_motif_cap", 4)),
        "motif_window": window,
        "motif_window_max": window_max,
        "focus_history_chapters": sorted(
            {
                int(audit.get("chapter") or 0)
                for audit in (focus_history or [])
                if isinstance(audit, dict) and int(audit.get("chapter") or 0) > 0
            }
        ),
        "dialogue_gate_waiver": dialogue_gate_waiver,
    }


def render_authorial_block(
    chapter: int,
    selection: dict[str, Any],
) -> str:
    """把选定软层/章节策略渲染为 Writer 可读的中文块（不含内部 ID）。"""
    effective = selection["effective"]
    policy = selection["chapter_policy"]
    soft = selection["soft_layer"]
    role = str(effective.get("chapter_role") or "normal")
    role_label = ROLE_META.get(role, ROLE_META["normal"])["label"]
    closure = str(effective.get("closure_level") or "medium")
    closure_label = CLOSURE_LABELS.get(closure, closure)
    linger = float(effective.get("linger_budget") or 0.0)
    focus_limit = int(selection.get("focus_limit") or 1)
    required_change = str(effective.get("required_change") or "").strip()
    must_not = [str(item).strip() for item in (effective.get("must_not") or []) if str(item).strip()]
    ending_action = str(effective.get("ending_action") or "").strip()
    closing_chapter = bool(selection.get("closing_chapter"))

    lines: list[str] = [
        "【作者性合约（作者确认 · 软焦点层 · 硬事实优先）】",
        (
            f"本章：第 {chapter} 章 · 章节角色：{role_label} · 结束方式：{closure_label} · "
            f"停留预算：{linger:.2f} · 重点展开焦点上限：{focus_limit} 个"
            "（上限，不要求凑满；没有合适焦点就按本章硬约束推进）"
        ),
        (
            "硬事实与优先级：连续性事实、角色知情边界、已锁定剧情与必须发生的章节节点、"
            "待兑现伏笔、物件/位置状态、安全与权限约束始终高于本块偏好；冲突时以硬事实、"
            "既有约束与角色知情边界为准。本块只约束本场写法与取舍，不得新增或篡改硬事实。"
        ),
    ]

    if required_change or closing_chapter:
        lines += ["", "【本章必须发生的变化 / 兑现（优先于留白、省略与“不先开口”偏好）】"]
        if required_change:
            lines += [f"- {required_change}"]
        if closing_chapter:
            lines += [
                (
                    "- 本章要求高收束：必须发生一次不可逆的选择 / 关系突破 / 兑现；结果要发生在正文里"
                    "（不能只准备、承诺或推到下一章），并让人物付出代价或使关系 / 局面回不去。"
                    "不要用新秘密或新悬念收尾。"
                ),
                (
                    "- 若与「不解释 / 留白」「不肯先开口」「允许省略 / 只留悬念」等偏好冲突，"
                    "以本章必须发生的变化为准：偏好只决定表达方式，不能取消变化本身。"
                ),
                (
                    "- 书级『允许省略』在本章不再压制兑现；此前埋下的核心疑点 / 关系"
                    "必须在本章给出结果或让人物做出选择。"
                ),
            ]
        else:
            lines += [
                (
                    "- 这一变化必须发生在正文里，并让人物付出代价或改变下一步；"
                    "不要仅靠旁白解释。"
                )
            ]

    if must_not:
        lines += ["", "【本章禁止（负向验收；违反任一条不能交付）】"]
        lines += [f"- 不得：{item}" for item in must_not]

    if ending_action:
        lines += [
            "",
            "【合同指定的最后动作（终章收束门会核对最后一段是否停在这里）】",
            f"- {ending_action}",
        ]

    prior_states = list(selection.get("prior_irreversible_states") or [])
    if prior_states:
        lines += [
            "",
            "【前序不可逆状态（硬约束；不得无过程复活/撤销；确需找回/归还须写出明确过程）】",
        ]
        for entry in prior_states:
            action = str(entry.get("action") or "")
            state = str(entry.get("state") or _ACTION_LABELS.get(action, action))
            lines.append(f"- {entry.get('subject')}：第 {entry.get('chapter')} 章 {state}")

    prior_facts = list(selection.get("prior_facts") or [])
    if prior_facts:
        lines += [
            "",
            "【前序关键事实（时间/数字/口供/位置/持有人；改写须写出明确变化过程并保持一致）】",
        ]
        for entry in prior_facts:
            category = str(entry.get("category") or "")
            label = _FACT_LABELS.get(category, category or "事实")
            subject = str(entry.get("subject") or "")
            if category == "custody":
                text = f"{subject} 持有人={entry.get('holder') or entry.get('value')}"
            elif category == "testimony":
                text = f"{subject}（{entry.get('speaker') or '某人'} 的说法）={entry.get('value')}"
            else:
                text = f"{subject}={entry.get('value')}"
            lines.append(f"- [{label}] {text}（第 {entry.get('chapter')} 章）")

    prior_objects = list(selection.get("prior_objects") or [])
    if prior_objects:
        lines += [
            "",
            "【前序关键物件状态（五项账：首次出现/持有人/当前状态/最后出现/不可逆；不得无过程改持有人或重复交出/冲洗）】",
        ]
        for entry in prior_objects:
            action = str(entry.get("irreversible_action") or "")
            action_label = _ACTION_LABELS.get(action, action) if action else "无"
            lines.append(
                f"- {entry.get('object')}：持有人={entry.get('holder') or '未记录'}；"
                f"状态={entry.get('state') or '未记录'}；"
                f"首次第 {entry.get('first_seen_chapter') or '?'} 章、最后第 {entry.get('last_seen_chapter') or '?'} 章；"
                f"不可逆动作={action_label}"
            )

    scene_items = [
        item for item in soft
        if item["kind"] == "scene_priority"
    ]
    if scene_items:
        lines += ["", "【本场非写不可的瞬间（优先围绕它组织场景）】"]
        lines += [f"- {item['text']}" for item in scene_items]

    obsessions = [item for item in soft if item["kind"] == "obsession"]
    if obsessions:
        lines += ["", "【值得停留的偏爱锚点（道具 / 动作 / 关系细节；可以多给一点笔墨）】"]
        lines += [f"- {item['text']}" for item in obsessions]
    if scene_items or obsessions:
        motif_cap = int(selection.get("motif_cap") or getattr(settings, "authorial_motif_cap", 4))
        lines += [
            "",
            "【焦点使用纪律 / 母题上限】",
            (
                f"- 每个已选焦点锚点在本章正文中明确出现（含同义复述）不超过 {motif_cap} 次；"
                "超出会被视为复读，触发返修并冷却。"
            ),
            (
                "- 同一个道具 / 意象再次出现时，必须带来与上次不同的新信息、新状态"
                "或关系变化；不要原样复读或只贴标签。若本章没有新变化，宁可少写或不写。"
            ),
        ]

    pov_lines = []
    for label, kind in (("会注意", "pov_notice"), ("会忽略", "pov_ignore")):
        texts = [item["text"] for item in soft if item["kind"] == kind]
        if texts:
            pov_lines.append(f"- {label}：" + "；".join(texts))
    structured_misreads = [
        item for item in soft if _is_structured_misread(item)
    ]
    legacy_misreads = [
        item["text"] for item in soft
        if item["kind"] == "pov_misread" and not _is_structured_misread(item)
    ]
    for item in structured_misreads:
        pov_lines.append(
            f"- 会误读（视角人物：{item['pov_character']}；误读对象：{item['misread_target']}）："
            f"{item['text']}。可见行动：{item['misread_action']}。"
            "不要用旁白解释，让读者从对方反应里看出不对。"
        )
    if legacy_misreads:
        pov_lines.append("- 会误读：" + "；".join(legacy_misreads))
    if pov_lines:
        lines += ["", "【当前视角人物的注意力（只写他能感知的；不要替读者补全）】"]
        lines += pov_lines

    silence = [item["text"] for item in soft if item["kind"] == "silence"]
    if silence:
        lines += ["", "【不解释 / 留白（不要把潜台词说透）】"]
        lines += [f"- {text}" for text in silence]

    underwrite = [item["text"] for item in soft if item["kind"] == "underwrite"]
    if underwrite:
        if closing_chapter:
            lines += ["", "【可省略的背景（只表示不必重讲设定，不等于禁止兑现本章变化）】"]
        else:
            lines += ["", "【允许省略 / 不必重复解释的设定（不要重新交代）】"]
        lines += [f"- {text}" for text in underwrite]

    if closing_chapter:
        closing_tail = (
            "本章进入高收束：可以并且必须让此前留白的内容通过行动 / 结果兑现；"
            "留白只决定怎么说，不决定是否发生。"
        )
    else:
        closing_tail = "不要解释「不解释」的内容；不要重复展开「允许省略」的设定。"
    lines += [
        "",
        "【停留与结束方式】",
        (
            f"本章按「{role_label}」写，收束程度：{closure_label}。"
            f"允许在已选偏爱细节/闲笔上按停留预算（{linger:.2f}；越高越允许放慢）多停留一点，"
            "但不要为凑满焦点、留白或回响而硬加内容，也不必把本章写成独立完整的小作文。"
            + closing_tail
        ),
    ]
    return "\n".join(lines)


def prepare_authorial_context(
    db: Session,
    project: Any,
    *,
    chapter: int | None,
    hard_channels: Mapping[str, Any] | None = None,
) -> tuple[str | None, dict[str, Any] | None]:
    """只读装配当前章的作者性软层块 + trace；无生效合约时返回 ``(None, None)``。

    调用方负责把返回的块注入 Writer user prompt，并把 trace 落进 quality/generation
    留痕；本函数不 commit、不修改项目/合约、不调用模型。
    """
    normalized = _safe_chapter(chapter)
    if normalized is None or project is None or getattr(project, "id", None) is None:
        return None, None
    row = db.scalar(
        select(AuthorialContract).where(AuthorialContract.project_id == project.id)
    )
    if row is None:
        return None, None
    entries = row.entries if isinstance(row.entries, list) else []
    policies = row.chapter_policies if isinstance(row.chapter_policies, dict) else {}
    current_volume = resolve_current_volume(db, project.id, normalized)
    selection = build_soft_selection(
        entries, policies, normalized, current_volume=current_volume
    )
    if not selection["active_count"] and not selection["has_author_policy"]:
        return None, None
    # 只读历史验收：为焦点冷却提供上一章及更早的 focus_usage；无历史时零变化。
    try:
        from app.authoriality.acceptance import load_prior_audits

        focus_history = load_prior_audits(db, project.id, normalized)
    except Exception:  # noqa: BLE001 —— 历史不可用只影响冷却，不阻断作者性软层
        focus_history = []
    if focus_history or current_volume:
        selection = build_soft_selection(
            entries, policies, normalized, focus_history=focus_history,
            current_volume=current_volume,
        )

    block = render_authorial_block(normalized, selection)
    trace: dict[str, Any] = {
        "mode": "active",
        "version": TRACE_VERSION,
        "chapter": normalized,
        "contract_revision": int(row.revision or 0),
        "injected": True,
        "chapter_policy": dict(selection["chapter_policy"]),
        "focus_limit": int(selection["focus_limit"]),
        "closing_chapter": bool(selection.get("closing_chapter")),
        "book_underwrite_deferred_ids": list(
            selection.get("book_underwrite_deferred_ids") or []
        ),
        "soft_layer": list(selection["soft_layer"]),
        "omitted_entries": list(selection["omitted_entries"]),
        "hard_layer": _hard_layer_trace(hard_channels),
        "prompt_block": {
            "chars": len(block),
            "sha256": hashlib.sha256(block.encode("utf-8")).hexdigest(),
        },
        "roles": {
            "hard": "always_retained_and_precedence",
            "soft": "author_confirmed_only_with_focus_budget",
        },
        "gate_waivers": (
            [dict(selection["dialogue_gate_waiver"])]
            if isinstance(selection.get("dialogue_gate_waiver"), dict)
            else []
        ),
        "generator": "authoriality.context.prepare_authorial_context",
    }
    if selection.get("focus_cooldown"):
        trace["focus_cooldown"] = list(selection.get("focus_cooldown") or [])
    if selection.get("focus_history_chapters"):
        trace["focus_history_chapters"] = list(selection.get("focus_history_chapters") or [])
    if selection.get("focus_window_caps"):
        trace["focus_window_caps"] = list(selection.get("focus_window_caps") or [])
    if selection.get("current_volume"):
        trace["current_volume"] = dict(selection["current_volume"])
    if any(
        item.get("kind") in _FOCUS_KINDS
        for item in (selection.get("soft_layer") or [])
    ):
        trace["motif_cap"] = int(selection.get("motif_cap") or 4)
    if selection.get("prior_irreversible_states"):
        trace["prior_irreversible_states"] = len(
            selection.get("prior_irreversible_states") or []
        )
    if selection.get("prior_facts"):
        trace["prior_facts"] = len(selection.get("prior_facts") or [])
    if selection.get("prior_objects"):
        trace["prior_objects"] = len(selection.get("prior_objects") or [])
    return block, trace


def authorial_dialogue_gate_waiver(
    db: Session,
    project: Any,
    *,
    chapter: int | None,
) -> dict[str, Any] | None:
    """只读返回本章的极短对白闸门豁免；仅作者确认/置顶的 silence 或 pov_misread 生效。

    只放宽「极短纯对白段占比」一条硬判（改为影子记录）；长度、段数及其它
    硬指标不受影响。无合约、仅 proposed/retired、作用域不适用或仅含其它
    条目时返回 None，保持原有闸门与提示词行为。
    """
    normalized = _safe_chapter(chapter)
    if normalized is None or project is None or getattr(project, "id", None) is None:
        return None
    row = db.scalar(
        select(AuthorialContract).where(AuthorialContract.project_id == project.id)
    )
    if row is None:
        return None
    entries = row.entries if isinstance(row.entries, list) else []
    policies = row.chapter_policies if isinstance(row.chapter_policies, dict) else {}
    selection = build_soft_selection(
        entries, policies, normalized,
        current_volume=resolve_current_volume(db, project.id, normalized),
    )
    waiver = selection.get("dialogue_gate_waiver")
    return dict(waiver) if isinstance(waiver, dict) else None


def format_hard_channel_summary(trace: Mapping[str, Any] | None) -> list[str]:
    """测试/调试辅助：把 trace 的硬层通道折成 'id(chars)' 列表（纯函数）。"""
    if not isinstance(trace, Mapping):
        return []
    hard = trace.get("hard_layer") if isinstance(trace.get("hard_layer"), Mapping) else {}
    out: list[str] = []
    for item in hard.get("channels") or []:
        if isinstance(item, Mapping):
            out.append(f"{item.get('id')}({item.get('chars', 0)})")
    return out


__all__ = [
    "HARD_CHANNEL_LABELS",
    "TRACE_VERSION",
    "authorial_dialogue_gate_waiver",
    "build_soft_selection",
    "format_hard_channel_summary",
    "prepare_authorial_context",
    "render_authorial_block",
    "resolve_current_volume",
]
