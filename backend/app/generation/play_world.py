# -*- coding: utf-8 -*-
"""文游世界状态引擎（纯函数内核，零 DB / 零 LLM / 零 IO）。

## 为什么单独一个模块

文游现状只把最近 4 轮的原始 `changes` 列表回灌给模型（`theatre.advance()` 的
`public.history`），第 5 轮起早期的道具 / 资源存量模型就看不到了；而且回灌的是
「一串 before/after」，模型要自己重建「现在有什么」。本模块把一条分支上全部
回合的 `changes` 折叠成**当前状态快照**，并对模型产出的 `changes` 做代码级校验。

## 三条硬纪律

1. **注入与校验必须走同一个入口**（`apply_turn` / `aggregate`）：只注入不校验
   等于把模型幻觉写进权威快照，比现状更危险。
2. **被拒绝的条目绝不进 `objects`**：只进 `ledger`（可审计）。
3. **纯函数**：同一输入必得同一输出，`GET /theatre/{tid}` 因此幂等。

## 命名

`generation/world_state.py` 已被「写后检查末章」的写作模块占用，
`ai_detection/world_state.py` 同名亦存在；本模块按架构文档改名 `play_world.py`。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable

#: 落库 schema 版本；不符则由 `from_payload` 回退重算。
WORLD_STATE_VERSION = "play-world-v1"

#: `StateChange.kind` 的六类（与 `theatre.StateChange` 逐字一致）。
OBJECT_KINDS = ("scene", "character", "relationship", "resource", "rule", "item")

#: ledger 封顶条数（可回放最近 50 条变更）。
LEDGER_LIMIT = 50

#: 单回合最多注入提示词的对象数（超出记 `truncated`）。
MAX_OBJECTS_IN_PROMPT = 40

#: 单回合 `changes` 上限（`theatre.Result.changes` 已是 `max_length=8`，此条是防御）。
MAX_CHANGES_PER_TURN = 8

#: 秘密过滤的最小长度（沿用 `writer_snapshot` 的 `len(...) >= 3` 口径）。
SECRET_MIN_LEN = 3

#: 余额上限；超出即拒绝，不做静默截断。
QTY_MAX = 9999

#: 允许引擎 / 作者直接设定余额的来源（模型不行，见 R9）。
_BALANCE_ORIGINS = ("engine", "author")

#: 结构化数量运算只对这两类开放。
_QUANTITY_KINDS = ("item", "resource")


@dataclass(frozen=True)
class ObjectEntry:
    """一个 `(kind, target)` 对象的当前状态。"""

    kind: str
    target: str
    after: str | dict
    reason: str
    turn_id: int
    seq: int
    origin: str
    origin_ref: str
    mixed: bool = False
    depleted: bool = False


@dataclass(frozen=True)
class LedgerEntry:
    """一条变更留痕（含被拒绝的）。"""

    turn_id: int
    seq: int
    kind: str
    target: str
    before: str | dict | None
    after: str | dict
    reason: str
    accepted: bool
    reject_reason: str


#: 移动留痕保留条数（B16）。
PLACES_MOVES_LIMIT = 20
#: 一张地图最多多少个地点节点（避免把整个设定集塞进提示词）。
MAX_PLACE_NODES = 24
#: 单次移动的代价范围。
MOVE_COST_MIN, MOVE_COST_MAX = 1, 5


@dataclass(frozen=True)
class PlaceNode:
    """一个地点节点（B17 由 `freeze()` 从 `StoryCard(kind="scene")` 冻结）。"""

    name: str
    location: str = ""
    time: str = ""
    atmosphere: str = ""
    senses: str = ""
    card_id: int | None = None
    neighbors: tuple[str, ...] = ()
    origin: str = "card"


@dataclass(frozen=True)
class MoveLog:
    """一次移动的留痕（含被拒的）。与 `theatre.PlaceMove`（模型声明）区分。"""

    turn_id: int
    seq: int
    to: str
    origin_from: str
    cost: int
    reason: str
    accepted: bool
    reject_reason: str


@dataclass(frozen=True)
class Places:
    """本分支的地图 + 当前位置 + 移动留痕。`nodes` 为空 = 地图未启用。"""

    current: str | None = None
    nodes: dict[str, PlaceNode] = field(default_factory=dict)
    moves: tuple[MoveLog, ...] = ()
    spent: int = 0
    #: "" | "declared" | "fallback_fully_connected"
    adjacency: str = ""
    budget: int | None = None
    #: "" | "card" | "opening" | "inherited"
    origin: str = ""


@dataclass(frozen=True)
class WorldState:
    """一条分支上的聚合世界状态。"""

    version: str = WORLD_STATE_VERSION
    objects: dict[str, dict[str, ObjectEntry]] = field(default_factory=dict)
    ledger: tuple[LedgerEntry, ...] = ()
    checkpoint: int | None = None
    turn_count: int = 0
    #: 仅**本回合**被丢弃的条目。
    dropped: tuple[LedgerEntry, ...] = ()
    #: B16 地图（新顶层键，不进 `objects`）。节点数为 0 = 未启用 → 三个投影都不出键。
    places: Places = field(default_factory=Places)


# ── 小工具 ────────────────────────────────────────────────────────────────


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("+-").isdigit():
        return int(value.strip())
    return None


def _clean_secrets(secrets: Iterable[str] | None) -> tuple[str, ...]:
    """只保留长度 ≥ `SECRET_MIN_LEN` 的秘密串（2 字秘密误杀风险高）。"""
    out: list[str] = []
    for item in secrets or ():
        text = str(item or "").strip()
        if len(text) >= SECRET_MIN_LEN:
            out.append(text)
    return tuple(out)


def _flatten(value: Any) -> str:
    """把 `after`（str 或结构化 dict）摊平成可做子串匹配的一维文本。"""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(value)


def _contains_secret(value: Any, secrets: tuple[str, ...]) -> bool:
    if not secrets:
        return False
    text = _flatten(value)
    return any(secret in text for secret in secrets)


def _public_text(value: Any, private_values: Iterable[str], limit: int = 300) -> str:
    """与 `theatre.writer_snapshot.public_text` 同口径：命中私密串即置空。"""
    text = str(value or "").strip()[:limit]
    for secret in private_values:
        if secret and secret in text:
            return ""
    return text


# ── 已知对象来源（B9 / B12） ──────────────────────────────────────────────


def _known_from(
    scene: dict | None,
    objects: dict[str, dict[str, ObjectEntry]],
) -> dict[str, set[str] | None]:
    """由场景卡 + 已聚合对象算出各类白名单。`None` = 不校验。"""
    data = scene if isinstance(scene, dict) else {}
    cast = {
        str(item.get("name")).strip()
        for item in (data.get("cast") or [])
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    }
    card_by_kind: dict[str, set[str]] = {}
    for card in data.get("engine_cards") or []:
        if not isinstance(card, dict):
            continue
        title = str(card.get("title") or "").strip()
        if not title:
            continue
        card_by_kind.setdefault(str(card.get("kind") or ""), set()).add(title)
    prior = {kind: set(objs) for kind, objs in objects.items()}
    empty: set[str] = set()
    return {
        "character": cast | prior.get("character", empty),
        "relationship": cast | prior.get("relationship", empty),
        "item": card_by_kind.get("item", empty) | prior.get("item", empty),
        "resource": (
            card_by_kind.get("item", empty)
            | card_by_kind.get("custom", empty)
            | card_by_kind.get("faction", empty)
            | prior.get("resource", empty)
        ),
        "rule": card_by_kind.get("rule", empty) | prior.get("rule", empty),
        # 场景可自由命名，不做白名单校验。
        "scene": None,
    }


def known_objects(scene: dict, prior: WorldState) -> dict[str, set[str] | None]:
    """校验用的已知对象来源。

    Args:
        scene: 开场冻结的场景快照（`cast` / `engine_cards`）。
        prior: 上一回合的世界状态。

    Returns:
        `{kind: 已知 target 集合}`；`scene` 类为 `None`（不校验）。
    """
    objects = prior.objects if isinstance(prior, WorldState) else {}
    return _known_from(scene, objects)


# ── 校验（B9，R1–R12 中不依赖余额的部分） ────────────────────────────────


def _rejected(
    change: Any,
    reason: str,
    turn_id: int,
    secrets: tuple[str, ...] = (),
) -> LedgerEntry:
    """构造一条被拒条目。

    R7（`contains_secret`）命中时**必须抹掉含秘密的字段**：ledger 会随
    `world_state` 一起回给前端，秘密留在审计留痕里等于换个地方泄漏。
    逐字段判断，保留不含秘密的部分（否则连「哪个对象越界」都查不出来）。
    """
    def safe(value: Any) -> str:
        text = _text(value)
        return "" if _contains_secret(text, secrets) else text

    data = change if isinstance(change, dict) else {}
    after = data.get("after")
    return LedgerEntry(
        turn_id=turn_id, seq=0, kind=safe(data.get("kind")),
        target=safe(data.get("target")),
        before=None,
        after="" if _contains_secret(after, secrets) else (
            after if isinstance(after, (str, dict)) else _text(after)),
        reason=safe(data.get("reason")),
        accepted=False, reject_reason=reason,
    )


def _validate_one(
    change: Any,
    known: dict[str, set[str] | None],
    secrets: tuple[str, ...],
) -> str:
    """返回空串表示通过；否则返回可读的 `reject_reason`。"""
    if not isinstance(change, dict):
        return "malformed：状态变化不是对象"
    kind = change.get("kind")
    if kind not in OBJECT_KINDS:
        return f"malformed：未知的 kind「{kind}」"
    target = change.get("target")
    if not isinstance(target, str) or not target.strip():
        return "malformed：target 为空"
    after = change.get("after")
    # 只有 **engine origin** 可以写结构化 `after`（B13 成长写回：属性/技能）。
    # 模型侧仍只允许文本，老自由文本走 legacy 分支，445 行既有测试零影响。
    if not isinstance(after, str) and not (
            isinstance(after, dict) and str(change.get("origin") or "") == "engine"):
        return "malformed：after 必须是文本"
    reason = change.get("reason")
    if reason is not None and not isinstance(reason, str):
        return "malformed：reason 必须是文本"

    if secrets:
        # 与 `theatre._leaks_private` 的 7 个字段同口径：`owner` / `unit` 也会被
        # 引擎写进结构化 `after`，漏扫等于给秘密留了一条进提示词的路。
        for value in (kind, target, after, reason or "", change.get("before"),
                      change.get("unit"), change.get("owner")):
            if _contains_secret(value, secrets):
                # 原因里**不能**带 target：target 本身可能就是秘密。
                return "contains_secret：状态变化里出现了角色私密串"

    allowed = known.get(kind)
    if allowed is not None and target not in allowed:
        return f"unknown_{kind}：道具卡与既有状态里都没有「{target}」"

    op = change.get("op")
    if op is not None:
        if kind not in _QUANTITY_KINDS:
            return f"op_only_for_item_resource：{kind} 不支持数量运算"
        if op == "set" and str(change.get("origin") or "model") not in _BALANCE_ORIGINS:
            return "model_cannot_set_balance：模型不能直接改写余额"
        if change.get("qty") is None:
            return "malformed：给了 op 却没有 qty"
    return ""


def validate_changes(
    changes: list[dict],
    known: dict[str, set[str] | None],
    *,
    secrets: Iterable[str] = (),
    turn_id: int = 0,
) -> tuple[list[dict], list[LedgerEntry]]:
    """校验模型产出的一回合 `changes`。

    Args:
        changes: 模型返回的原始变更列表。
        known: `known_objects()` 的结果。
        secrets: 角色私密串（长度 < 3 的会被忽略）。
        turn_id: 写进 `LedgerEntry.turn_id` 的回合 id（聚合时由调用方给）。

    Returns:
        `(accepted, dropped)`。`dropped` 的 `reject_reason` 可读。
    """
    if not isinstance(changes, list):
        return [], []
    clean_secrets = _clean_secrets(secrets)
    accepted: list[dict] = []
    dropped: list[LedgerEntry] = []
    for index, change in enumerate(changes):
        if index >= MAX_CHANGES_PER_TURN:
            dropped.append(_rejected(
                change, "too_many：单回合状态变化超过 8 条", turn_id, clean_secrets))
            continue
        reason = _validate_one(change, known, clean_secrets)
        if reason:
            dropped.append(_rejected(change, reason, turn_id, clean_secrets))
            continue
        accepted.append(change)
    return accepted, dropped


# ── 应用（写回） ──────────────────────────────────────────────────────────


def _structured(
    prev: ObjectEntry | None,
    change: dict,
    target: str,
) -> tuple[dict | None, bool, str]:
    """结构化数量运算；返回 `(after, mixed, reject_reason)`。

    数量由引擎算，模型只声明「获得 / 消耗 N 个」（V5：拒绝透支）。
    """
    op = change.get("op")
    qty = change.get("qty")
    unit = str(change.get("unit") or "").strip()
    owner = change.get("owner")
    name = change.get("name")
    if isinstance(name, str) and name.strip() and name.strip() != target:
        return None, False, f"name_mismatch：{target} 的名称与既有条目不一致"

    prior_after = prev.after if prev is not None else None
    structured_prior = prior_after if isinstance(prior_after, dict) else None
    mixed = bool(prev.mixed) if prev is not None else False
    if prev is not None and structured_prior is None:
        # 先 legacy 后结构化：余额无据可依，标记为「数量未跟踪」。
        mixed = True

    if structured_prior is None:
        # 首次出现，或此前只有自由文本：按「无余额」起算，只接受 gain。
        if op != "gain":
            return None, mixed, f"no_prior_balance：{target} 还没有可用的余额记录"
        qty_new = int(qty)
        old_unit = ""
        old_owner = ""
    else:
        qty_old = int(structured_prior.get("qty") or 0)
        old_unit = str(structured_prior.get("unit") or "")
        old_owner = str(structured_prior.get("owner") or "")
        if unit and old_unit and unit != old_unit:
            return None, mixed, f"unit_mismatch：{old_unit} vs {unit}"
        if op == "gain":
            qty_new = qty_old + int(qty)
        elif op == "lose":
            qty_new = qty_old - int(qty)
            if qty_new < 0:
                return None, mixed, (
                    f"insufficient：{target} 现有 {qty_old}，尝试消耗 {int(qty)}")
        else:  # set —— 已在 validate_changes 里挡住模型来源
            qty_new = int(qty)

    if qty_new > QTY_MAX:
        return None, mixed, f"balance_overflow：{target} 余额超过上限 {QTY_MAX}"

    after = {
        "name": target,
        "qty": qty_new,
        "unit": unit or old_unit,
        "owner": str(owner).strip() if isinstance(owner, str) and owner.strip() else old_owner,
    }
    return after, mixed, ""


def _compute_after(
    prev: ObjectEntry | None,
    change: dict,
) -> tuple[str | dict | None, dict, str]:
    """算出新 `after`；返回 `(after, extra, reject_reason)`。

    `extra` 带 `origin` / `origin_ref` / `mixed` / `depleted`。
    """
    target = str(change.get("target") or "").strip()
    kind = str(change.get("kind") or "")
    origin = str(change.get("origin") or "model")
    origin_ref = str(change.get("origin_ref") or "")
    reason = _text(change.get("reason"))
    op = change.get("op")

    if op is not None and kind in _QUANTITY_KINDS:
        after, mixed, reject = _structured(prev, change, target)
        if reject:
            return None, {}, reject
        return after, {
            "origin": origin if origin in _BALANCE_ORIGINS else "model",
            "origin_ref": origin_ref,
            "mixed": bool(mixed),
            "depleted": int(after.get("qty") or 0) == 0,
        }, ""

    # —— engine 的结构化 after（成长写回）——
    raw_after = change.get("after")
    if isinstance(raw_after, dict) and origin == "engine":
        return dict(raw_after), {
            "origin": "engine",
            "origin_ref": origin_ref,
            "mixed": bool(prev.mixed) if prev is not None else False,
            "depleted": False,
        }, ""

    # —— legacy：自由文本 ——
    if prev is not None and isinstance(prev.after, dict):
        # 结构化优先：legacy 变更只更新 reason / turn_id / seq，余额不动。
        return prev.after, {
            "origin": prev.origin,
            "origin_ref": prev.origin_ref,
            "mixed": True,
            "depleted": bool(prev.depleted),
        }, ""
    return _text(change.get("after")), {
        "origin": "legacy_text",
        "origin_ref": origin_ref,
        "mixed": bool(prev.mixed) if prev is not None else False,
        "depleted": False,
    }, ""


def _apply(
    objects: dict[str, dict[str, ObjectEntry]],
    ledger: list[LedgerEntry],
    turn: dict,
    scene: dict | None,
    secrets: tuple[str, ...],
) -> list[LedgerEntry]:
    """把一个回合折叠进 `objects` / `ledger`；返回本回合被丢弃的条目。"""
    turn_id = turn.get("id")
    turn_id = int(turn_id) if isinstance(turn_id, int) else 0
    known = _known_from(scene, objects)
    accepted, dropped = validate_changes(
        turn.get("changes") or [], known, secrets=secrets, turn_id=turn_id)
    for change in accepted:
        kind = str(change["kind"])
        target = str(change["target"]).strip()
        bucket = objects.get(kind) or {}
        prev = bucket.get(target)
        after, extra, reject = _compute_after(prev, change)
        if reject or after is None:
            dropped.append(LedgerEntry(
                turn_id=turn_id, seq=0, kind=kind, target=target,
                before=prev.after if prev is not None else None,
                after=_text(change.get("after")),
                reason=_text(change.get("reason")),
                accepted=False, reject_reason=reject or "malformed",
            ))
            continue
        seq = (prev.seq + 1) if prev is not None else 1
        entry = ObjectEntry(
            kind=kind, target=target, after=after,
            reason=_text(change.get("reason")),
            turn_id=turn_id, seq=seq,
            origin=extra["origin"], origin_ref=extra["origin_ref"],
            mixed=bool(extra["mixed"]), depleted=bool(extra["depleted"]),
        )
        bucket[target] = entry
        objects[kind] = bucket
        ledger.append(LedgerEntry(
            turn_id=turn_id, seq=seq, kind=kind, target=target,
            before=prev.after if prev is not None else None,
            after=after, reason=entry.reason,
            accepted=True, reject_reason="",
        ))
    for item in dropped:
        ledger.append(item)
    return dropped


def empty_state() -> WorldState:
    """空世界状态。"""
    return WorldState()


_PLACE_TEXT_FIELDS = ("location", "time", "atmosphere", "senses")


def _place_names(raw) -> tuple[str, ...]:
    """邻接表字段的四种写法都认：list / 逗号 / 顿号 / 斜杠 / 换行。"""
    if isinstance(raw, (list, tuple)):
        items = [str(item).strip() for item in raw]
    elif isinstance(raw, str):
        items = [part.strip() for part in re.split(r"[,，、/\n;；]+", raw)]
    else:
        return ()
    return tuple(dict.fromkeys(item for item in items if item))


def build_places(scene: dict | None, prior: Places | None = None) -> Places:
    """从冻结的 `scene["place_nodes"]` 建初始图（B16/B17）。零 IO、零 LLM。

    - **`place_nodes` 为空 → 地图未启用**（返回空 `Places`）。这条是硬约束：
      未启用地图时 `to_payload` / `render_for_prompt` / `project_public` 三者
      都不出 `"places"` 键，逐字节等于改造前。
    - 邻接表：正向声明补**反向边**（无向图）。
    - 全部节点都没声明邻接 → `adjacency="fallback_fully_connected"`
      （任意两节点互通；不标注就是「有图走不动」的假功能，标注了才不会误导）。
    - `current`：优先 `prior.current`；否则匹配 `scene["place"]`；否则由
      `scene["place"]` 合成一个 `origin="opening"` 节点。
    - `budget`：`engine_cards` 里 `kind="rule"` 且 `fields` 含「移动预算」的整数。
    """
    data = scene if isinstance(scene, dict) else {}
    base = prior if isinstance(prior, Places) else Places()
    nodes: dict[str, PlaceNode] = dict(base.nodes)
    origin = base.origin or ""
    for raw in list(data.get("place_nodes") or [])[:MAX_PLACE_NODES]:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()[:80]
        if not name or name in nodes:
            continue
        nodes[name] = PlaceNode(
            name=name,
            location=str(raw.get("location") or "").strip()[:300],
            time=str(raw.get("time") or "").strip()[:300],
            atmosphere=str(raw.get("atmosphere") or "").strip()[:300],
            senses=str(raw.get("senses") or "").strip()[:300],
            card_id=raw.get("card_id") if isinstance(raw.get("card_id"), int) else None,
            neighbors=_place_names(raw.get("neighbors")),
            origin=str(raw.get("origin") or "card"),
        )
    if not nodes:
        return Places()

    place = str(data.get("place") or "").strip()[:80]
    if place and place not in nodes and len(nodes) < MAX_PLACE_NODES:
        nodes[place] = PlaceNode(name=place, origin="opening")

    # 反向边补齐（无向图）
    linked: dict[str, set[str]] = {name: set(node.neighbors) for name, node in nodes.items()}
    for name, node in list(nodes.items()):
        for target in node.neighbors:
            if target in linked:
                linked[target].add(name)
    declared_any = any(node.neighbors for node in nodes.values())
    normalized = {
        name: replace(node, neighbors=tuple(sorted(linked[name])))
        for name, node in nodes.items()
    }

    current = base.current if base.current in normalized else (place if place in normalized else None)
    if current is None:
        current = next(iter(normalized), None)
    budget = base.budget if isinstance(base.budget, int) else None
    if budget is None:
        for card in (data.get("engine_cards") or []):
            fields = card.get("fields") if isinstance(card, dict) else None
            if not isinstance(fields, dict) or str(card.get("kind") or "") != "rule":
                continue
            value = _as_int(fields.get("移动预算"))
            if value is not None and value > 0:
                budget = value
                break
    return Places(
        current=current,
        nodes=normalized,
        moves=tuple(base.moves),
        spent=int(base.spent or 0),
        adjacency="declared" if declared_any else "fallback_fully_connected",
        budget=budget,
        origin=origin or ("inherited" if base.nodes else "card"),
    )


def _apply_move(
    places: Places,
    move: dict,
    *,
    turn_id: int,
    seq: int,
    secrets: tuple[str, ...],
) -> Places:
    """把一次移动声明折进地图（R13–R17）。被拒 → 记留痕、`current` 不变。"""
    to = str(move.get("to") or "").strip()
    reason = str(move.get("reason") or "").strip()
    cost = _as_int(move.get("cost"))
    current = places.current or ""

    def rejected(code: str) -> Places:
        # B5-O1：`move_contains_secret` 命中时**必须**把 `to` / `reason` 一起抹掉
        # ——留痕会随 `world_state.places.moves` 回给前端，秘密留在审计记录里
        # 等于换个地方泄漏（与 `_rejected()` 的 R7 逐字段脱敏同一口径）。
        secret_hit = code.startswith("move_contains_secret")
        log = MoveLog(turn_id=turn_id, seq=seq,
                      to="" if secret_hit else to,
                      origin_from=current,
                      cost=cost if isinstance(cost, int) else 0,
                      reason="" if secret_hit else reason,
                      accepted=False, reject_reason=code)
        return replace(places, moves=(*places.moves, log)[-PLACES_MOVES_LIMIT:])

    if not places.nodes:
        return rejected("unknown_place：本场没有启用场景地图")
    if not to or len(to) > 80:
        return rejected("malformed_move：目标地点为空")
    if cost is None or not MOVE_COST_MIN <= cost <= MOVE_COST_MAX:
        return rejected(
            f"malformed_move：移动代价必须是 {MOVE_COST_MIN}–{MOVE_COST_MAX} 的整数")
    if secrets and (_contains_secret(to, secrets) or _contains_secret(reason, secrets)):
        return rejected("move_contains_secret：移动声明里出现了角色私密串")
    if to not in places.nodes:
        return rejected(f"unknown_place：地图里没有「{to}」")
    if places.adjacency != "fallback_fully_connected":
        node = places.nodes.get(current)
        if node is not None and to != current and to not in node.neighbors:
            return rejected(f"not_adjacent：「{current}」与「{to}」不相邻")
    if places.budget is not None and places.spent + cost > places.budget:
        return rejected(
            f"move_budget_exhausted：预算 {places.budget}，已用 {places.spent}，本次 {cost}")
    log = MoveLog(turn_id=turn_id, seq=seq, to=to, origin_from=current,
                  cost=cost, reason=reason, accepted=True, reject_reason="")
    return replace(places, current=to, spent=places.spent + cost,
                   moves=(*places.moves, log)[-PLACES_MOVES_LIMIT:])


def aggregate(
    turns: list[dict],
    *,
    scene: dict | None = None,
    secrets: Iterable[str] = (),
    prior: WorldState | None = None,
) -> WorldState:
    """把一条分支（root → 当前）的全部回合折叠成当前状态。

    纯函数：零 DB、零 LLM、零 IO。同一输入必得同一输出。

    Args:
        turns: `[{id:int, changes:[...], ...}]`，按 path 顺序。
        scene: 开场场景快照（校验白名单用）；缺省则只按已聚合对象校验。
        secrets: 角色私密串（R7）。
        prior: 起始状态（跨场继承的 seed）；缺省为空状态。

    Returns:
        聚合后的 `WorldState`。
    """
    base = prior if isinstance(prior, WorldState) else empty_state()
    objects: dict[str, dict[str, ObjectEntry]] = {
        kind: dict(bucket) for kind, bucket in base.objects.items()
    }
    ledger: list[LedgerEntry] = list(base.ledger)
    clean_secrets = _clean_secrets(secrets)
    dropped: list[LedgerEntry] = []
    places = build_places(scene, base.places)
    rows = turns if isinstance(turns, list) else []
    for turn in rows:
        if not isinstance(turn, dict):
            continue
        dropped = _apply(objects, ledger, turn, scene, clean_secrets)
        move = turn.get("move")
        if isinstance(move, dict) and places.nodes:
            turn_id = turn.get("id")
            places = _apply_move(
                places, move, turn_id=turn_id if isinstance(turn_id, int) else 0,
                seq=len(places.moves) + 1, secrets=clean_secrets)
    return WorldState(
        version=WORLD_STATE_VERSION,
        objects=objects,
        ledger=tuple(ledger[-LEDGER_LIMIT:]),
        checkpoint=base.checkpoint,
        turn_count=base.turn_count + len(rows),
        dropped=tuple(dropped),
        places=places,
    )


def apply_turn(
    prior: WorldState,
    turn: dict,
    *,
    scene: dict,
    secrets: Iterable[str] = (),
) -> WorldState:
    """`aggregate` 的单步增量版。

    **注入与校验必须走同一个入口**（B2 与 B9 同批）：不存在「只注入不校验」
    的代码路径。
    """
    return aggregate([turn], scene=scene, secrets=secrets, prior=prior)


# ── 序列化 ────────────────────────────────────────────────────────────────


def _entry_to_payload(entry: ObjectEntry) -> dict:
    return {
        "after": entry.after,
        "reason": entry.reason,
        "turn_id": entry.turn_id,
        "seq": entry.seq,
        "origin": entry.origin,
        "origin_ref": entry.origin_ref,
        "mixed": bool(entry.mixed),
        "depleted": bool(entry.depleted),
    }


def _ledger_to_payload(entry: LedgerEntry) -> dict:
    return {
        "turn_id": entry.turn_id,
        "seq": entry.seq,
        "kind": entry.kind,
        "target": entry.target,
        "before": entry.before,
        "after": entry.after,
        "reason": entry.reason,
        "accepted": bool(entry.accepted),
        "reject_reason": entry.reject_reason,
    }


def ledger_payload(entry: LedgerEntry) -> dict:
    """单条 ledger 的落库形状（`round.dropped` / `world_state.ledger` 共用）。"""
    return _ledger_to_payload(entry)


def to_payload(state: WorldState) -> dict:
    """落库形状（`theatre_turn.payload["world_state"]`）。

    键按字典序排，保证同一状态多次序列化逐字节相同。
    """
    objects = state.objects if isinstance(state, WorldState) else {}
    payload = {
        "version": WORLD_STATE_VERSION,
        "objects": {
            kind: {
                target: _entry_to_payload(objects[kind][target])
                for target in sorted(objects[kind])
            }
            for kind in sorted(objects)
        },
        "ledger": [_ledger_to_payload(item) for item in state.ledger],
        "checkpoint": state.checkpoint,
        "turn_count": int(state.turn_count),
        "dropped": [_ledger_to_payload(item) for item in state.dropped],
    }
    places = _places_payload(state.places)
    if places is not None:
        payload["places"] = places
    return payload


def _places_payload(places: Places | None) -> dict | None:
    """落库形状；**节点数为 0 返回 None（调用方据此不出键）**。"""
    if not isinstance(places, Places) or not places.nodes:
        return None
    return {
        "current": places.current,
        "nodes": {
            name: {
                "location": node.location, "time": node.time,
                "atmosphere": node.atmosphere, "senses": node.senses,
                "card_id": node.card_id, "neighbors": list(node.neighbors),
                "origin": node.origin,
            }
            for name, node in sorted(places.nodes.items())
        },
        "moves": [
            {"turn_id": item.turn_id, "seq": item.seq, "to": item.to,
             "origin_from": item.origin_from, "cost": item.cost,
             "reason": item.reason, "accepted": bool(item.accepted),
             "reject_reason": item.reject_reason}
            for item in places.moves
        ],
        "spent": int(places.spent),
        "adjacency": places.adjacency,
        "budget": places.budget,
        "origin": places.origin,
    }


def _places_from_payload(raw: Any) -> Places:
    """读回落库的 `places`；形状坏掉 → 空 `Places()`，不抛。"""
    if not isinstance(raw, dict):
        return Places()
    raw_nodes = raw.get("nodes")
    if not isinstance(raw_nodes, dict):
        return Places()
    nodes: dict[str, PlaceNode] = {}
    for name in list(raw_nodes)[:MAX_PLACE_NODES]:
        data = raw_nodes[name]
        if not isinstance(data, dict):
            continue
        key = str(name).strip()[:80]
        if not key:
            continue
        nodes[key] = PlaceNode(
            name=key,
            location=_text(data.get("location"))[:300],
            time=_text(data.get("time"))[:300],
            atmosphere=_text(data.get("atmosphere"))[:300],
            senses=_text(data.get("senses"))[:300],
            card_id=data.get("card_id") if isinstance(data.get("card_id"), int) else None,
            neighbors=_place_names(data.get("neighbors")),
            origin=_text(data.get("origin")) or "card",
        )
    if not nodes:
        return Places()
    moves: list[MoveLog] = []
    for item in (raw.get("moves") or [])[-PLACES_MOVES_LIMIT:]:
        if not isinstance(item, dict):
            continue
        moves.append(MoveLog(
            turn_id=item.get("turn_id") if isinstance(item.get("turn_id"), int) else 0,
            seq=item.get("seq") if isinstance(item.get("seq"), int) else 0,
            to=_text(item.get("to")), origin_from=_text(item.get("origin_from")),
            cost=item.get("cost") if isinstance(item.get("cost"), int) else 0,
            reason=_text(item.get("reason")),
            accepted=bool(item.get("accepted")),
            reject_reason=_text(item.get("reject_reason")),
        ))
    current = raw.get("current")
    current = str(current).strip()[:80] if isinstance(current, str) else None
    if current not in nodes:
        current = next(iter(sorted(nodes)), None)
    return Places(
        current=current, nodes=nodes, moves=tuple(moves),
        spent=_as_int(raw.get("spent")) or 0,
        adjacency=_text(raw.get("adjacency")),
        budget=_as_int(raw.get("budget")),
        origin=_text(raw.get("origin")),
    )


def _entry_from_payload(kind: str, target: str, data: Any) -> ObjectEntry | None:
    if not isinstance(data, dict):
        return None
    after = data.get("after")
    if not isinstance(after, (str, dict)):
        return None
    turn_id = data.get("turn_id")
    seq = data.get("seq")
    return ObjectEntry(
        kind=kind, target=target, after=after,
        reason=_text(data.get("reason")),
        turn_id=turn_id if isinstance(turn_id, int) else 0,
        seq=seq if isinstance(seq, int) else 1,
        origin=_text(data.get("origin")) or "model",
        origin_ref=_text(data.get("origin_ref")),
        mixed=bool(data.get("mixed")),
        depleted=bool(data.get("depleted")),
    )


def _ledger_from_payload(data: Any) -> LedgerEntry | None:
    if not isinstance(data, dict):
        return None
    after = data.get("after")
    if not isinstance(after, (str, dict)):
        return None
    before = data.get("before")
    return LedgerEntry(
        turn_id=data.get("turn_id") if isinstance(data.get("turn_id"), int) else 0,
        seq=data.get("seq") if isinstance(data.get("seq"), int) else 0,
        kind=_text(data.get("kind")),
        target=_text(data.get("target")),
        before=before if isinstance(before, (str, dict)) else None,
        after=after,
        reason=_text(data.get("reason")),
        accepted=bool(data.get("accepted")),
        reject_reason=_text(data.get("reject_reason")),
    )


def from_payload(
    payload: dict | None,
    *,
    fallback_turns: list[dict] | None = None,
) -> WorldState:
    """读回落库的世界状态。

    payload 缺失 / 版本不符 / 形状坏掉 → 用 `fallback_turns` 重算（历史行兼容）。
    """
    if isinstance(payload, dict) and payload.get("version") == WORLD_STATE_VERSION:
        raw_objects = payload.get("objects")
        if isinstance(raw_objects, dict):
            objects: dict[str, dict[str, ObjectEntry]] = {}
            for kind, bucket in raw_objects.items():
                if kind not in OBJECT_KINDS or not isinstance(bucket, dict):
                    continue
                for target, data in bucket.items():
                    entry = _entry_from_payload(kind, str(target), data)
                    if entry is not None:
                        objects.setdefault(kind, {})[str(target)] = entry
            ledger = tuple(
                item for item in (
                    _ledger_from_payload(raw) for raw in (payload.get("ledger") or [])
                ) if item is not None
            )
            dropped = tuple(
                item for item in (
                    _ledger_from_payload(raw) for raw in (payload.get("dropped") or [])
                ) if item is not None
            )
            checkpoint = payload.get("checkpoint")
            turn_count = payload.get("turn_count")
            return WorldState(
                version=WORLD_STATE_VERSION,
                objects=objects,
                ledger=ledger[-LEDGER_LIMIT:],
                checkpoint=checkpoint if isinstance(checkpoint, int) else None,
                turn_count=turn_count if isinstance(turn_count, int) else 0,
                dropped=dropped,
                places=_places_from_payload(payload.get("places")),
            )
    if fallback_turns:
        return aggregate(fallback_turns)
    return empty_state()


# ── 投影 ──────────────────────────────────────────────────────────────────


def render_for_prompt(
    state: WorldState,
    *,
    limit: int = MAX_OBJECTS_IN_PROMPT,
) -> dict:
    """注入 `public` 的聚合块。

    **不得含 hook / memories / plans / secret**——本函数只读 `objects`。
    对象总数超过 `limit` 时按 `turn_id` 降序取前 `limit`，`truncated` 记被裁掉的条数。
    """
    objects = state.objects if isinstance(state, WorldState) else {}
    flat: list[ObjectEntry] = [
        entry for bucket in objects.values() for entry in bucket.values()
    ]
    truncated = 0
    if len(flat) > max(0, int(limit)):
        flat.sort(key=lambda e: (-int(e.turn_id), e.kind, e.target))
        truncated = len(flat) - max(0, int(limit))
        flat = flat[: max(0, int(limit))]
    out: dict[str, dict[str, dict]] = {kind: {} for kind in OBJECT_KINDS}
    for entry in flat:
        item = {
            "after": entry.after,
            "reason": entry.reason,
            "since_turn": entry.turn_id,
        }
        # B13：角色的属性/技能是结构化 after，提到顶层让模型直接看到（§3.10）。
        if entry.kind == "character" and isinstance(entry.after, dict):
            for key in ("attributes", "skills"):
                if isinstance(entry.after.get(key), dict):
                    item[key] = entry.after[key]
        out.setdefault(entry.kind, {})[entry.target] = item
    out["truncated"] = truncated
    places = state.places if isinstance(state, WorldState) else Places()
    if places.nodes:
        # 无节点时**不出键**：未启用地图时输出与改造前逐字节相同。
        out["places"] = {
            "current": places.current,
            "nodes": {
                name: {"neighbors": list(node.neighbors),
                       "location": node.location, "atmosphere": node.atmosphere}
                for name, node in sorted(places.nodes.items())
            },
            "adjacency": places.adjacency,
            "budget_left": (None if places.budget is None
                            else max(0, places.budget - places.spent)),
        }
    return out


def project_public(
    state: WorldState,
    private_values: list[str],
) -> dict | None:
    """`writer_snapshot` 用的公开投影。

    空状态返回 **`None`**（不是 `{}`）——与 `parse_quality` 的 `None` vs `{}`
    纪律一致：没有状态 ≠ 查过且为空。`ledger` 不投影。
    """
    objects = state.objects if isinstance(state, WorldState) else {}
    if not objects:
        return None
    secrets = [str(item or "") for item in (private_values or []) if str(item or "")]
    projected: dict[str, dict[str, dict]] = {}
    for kind in sorted(objects):
        bucket = objects[kind]
        for target in sorted(bucket):
            entry = bucket[target]
            name = _public_text(target, secrets, 80)
            if not name:
                continue
            after_value: str | dict = entry.after
            if isinstance(after_value, dict):
                if _contains_secret(after_value, tuple(secrets)):
                    after_value = ""
                else:
                    after_value = dict(after_value)
            else:
                after_value = _public_text(after_value, secrets, 300)
            reason = _public_text(entry.reason, secrets, 300)
            if not after_value and not reason:
                continue
            projected.setdefault(kind, {})[name] = {
                "after": after_value,
                "reason": reason,
                "turn_id": entry.turn_id,
                "seq": entry.seq,
                "depleted": bool(entry.depleted),
            }
    if not projected:
        return None
    out = {
        "version": WORLD_STATE_VERSION,
        "objects": projected,
        "checkpoint": state.checkpoint,
        "turn_count": int(state.turn_count),
    }
    public_places = _places_public(state.places, secrets)
    if public_places is not None:
        out["places"] = public_places
    return out


def _places_public(places: Places | None, secrets: list[str]) -> dict | None:
    """`writer_snapshot` 用的地图投影；节点数为 0 / 全被过滤 → None（不出键）。

    每个字段过 `_public_text`（命中私密串即置空）；**名字命中私密串的节点整条丢弃**
    （字段为空不丢节点——裸节点是合法的）。
    """
    if not isinstance(places, Places) or not places.nodes:
        return None
    nodes: dict[str, dict] = {}
    for name in sorted(places.nodes):
        node = places.nodes[name]
        public_name = _public_text(name, secrets, 80)
        if not public_name:
            continue
        row = {
            "location": _public_text(node.location, secrets, 300),
            "time": _public_text(node.time, secrets, 300),
            "atmosphere": _public_text(node.atmosphere, secrets, 300),
            "senses": _public_text(node.senses, secrets, 300),
            "neighbors": [n for n in node.neighbors if _public_text(n, secrets, 80)],
        }
        # 字段为空不丢节点（裸节点是合法的）；**名字命中私密串才整条丢弃**。
        nodes[public_name] = {key: value for key, value in row.items() if value}
    if not nodes:
        return None
    return {
        "current": _public_text(places.current or "", secrets, 80) or None,
        "nodes": nodes,
        "spent": int(places.spent),
        "adjacency": places.adjacency,
        "budget": places.budget,
        "origin": places.origin,
    }


# ── 跨场继承（B3） ────────────────────────────────────────────────────────


def seed_for_inherit(
    previous_state: WorldState,
    *,
    from_turn_id: int,
    chapter: int,
    from_chapter: int | None = None,
    secrets: Iterable[str] = (),
) -> dict:
    """返回 `scene["world_state_seed"]`：快照 + 血缘，**不带 ledger**。

    Args:
        previous_state: 上一场在 `selection.source` 处的世界状态。
        from_turn_id: 继承来源的 `theatre_turn.id`。
        chapter: 新场所在章节。
        from_chapter: 上一场所在章节（写进 reason 前缀）；缺省用「上一场」。
        secrets: 再跑一次 R7（`previous` 是 `detail()` 的返回值，
            其 `rounds[].changes` 未过秘密过滤）。
    """
    objects = previous_state.objects if isinstance(previous_state, WorldState) else {}
    clean = _clean_secrets(secrets)
    prefix = f"继承自第 {from_chapter} 场：" if isinstance(from_chapter, int) else "继承自上一场："
    seed_objects: dict[str, dict[str, dict]] = {}
    for kind in sorted(objects):
        bucket = objects[kind]
        for target in sorted(bucket):
            entry = bucket[target]
            if _contains_secret(target, clean) or _contains_secret(
                    entry.after, clean) or _contains_secret(entry.reason, clean):
                continue
            seed_objects.setdefault(kind, {})[target] = {
                "after": entry.after,
                "reason": prefix + entry.reason,
                "turn_id": entry.turn_id,
                "seq": entry.seq,
                "origin": "inherited",
                "origin_ref": f"turn:{int(from_turn_id)}",
                "mixed": bool(entry.mixed),
                "depleted": bool(entry.depleted),
            }
    seed = {
        "version": WORLD_STATE_VERSION,
        "from_turn_id": int(from_turn_id),
        "inherited_at_chapter": int(chapter),
        "objects": seed_objects,
    }
    places = previous_state.places if isinstance(previous_state, WorldState) else Places()
    if places.nodes:
        # 跨场继承地图：留痕清空（上一场的移动不带进新场），current / spent 保留。
        seed["places"] = {
            "current": places.current,
            "nodes": {
                name: {
                    "location": node.location, "time": node.time,
                    "atmosphere": node.atmosphere, "senses": node.senses,
                    "card_id": node.card_id, "neighbors": list(node.neighbors),
                    "origin": "inherited",
                }
                for name, node in sorted(places.nodes.items())
            },
            "moves": [],
            "spent": int(places.spent),
            "adjacency": places.adjacency,
            "budget": places.budget,
            "origin": "inherited",
        }
    return seed
