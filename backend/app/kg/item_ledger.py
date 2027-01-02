# -*- coding: utf-8 -*-
"""物品持有账本（P1）：把 KG/生成侧持有记录/物品身份归并收成**一个物件一行**。

## 为什么要有这一层

R94 审计发现，跨段物件漂移的根是 prompt 里同时出现多个互相矛盾的物件事实：

- ``item_identity`` 归并前，同一个信封被抽成 ``信封``（程野）/``牛皮纸信封``（许南）两条实体；
- ``generated.db`` 的 ``kg_item_holding`` 也按这两个名字各有一条「当前持有」记录；
- 于是【物品持有事实】同时写「信封：归程野」「牛皮纸信封：归许南」，设定卡也各写一张。

本模块只做**读 + 归并渲染**，零模型调用，不写任何库：

1. 用 ``item_identity.group_items`` 把同物件的多条实体归一组；
2. 用 ``item_holding_read.current_item_holdings`` 取每组的当前持有记录；
3. **一组只输出一行**：主持有者优先取 ``ItemGroup.owner``（KG 属性，与设定卡同源）；
   没有属性 owner 时取最新持有记录；与其它来源不一致的写进 ``conflicts`` /
   备注，而不是并列两个 owner；
4. 当前段没有任何物品提及（``_active_item_entries`` 为空，如新开一段还没抽提及）时，
   回退到项目里**全部**有持有记录/属性 owner 的物件组（最多 ``limit`` 条），
   避免【物品持有事实】块整块消失（旧实现只在「本段提及」时才有内容）。

渲染行由 ``format_item_ledger`` 负责；标题与优先级说明仍由
``prompts.render_item_holding_section`` 统一加，生成与重写共用同一份文本。
"""
from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import select

from app.kg import item_holding_read as holding_read
from app.kg.item_identity import ItemGroup, group_items, normalize_item_name

#: 无当前段提及时，账本最多列多少组（避免整块撑爆 prompt）。
DEFAULT_LIMIT = 12


def _group_key_map(groups: Iterable[ItemGroup]) -> dict[str, ItemGroup]:
    """规范化名称 → 所属组（含组员名与别名，便于把持有记录按名字并回组）。"""
    out: dict[str, ItemGroup] = {}
    for group in groups:
        names = [group.canonical_name, *group.names, *group.aliases]
        for name in names:
            key = normalize_item_name(name)
            if key and key not in out:
                out[key] = group
    return out


def _fact_owner(fact: dict) -> tuple[str, int | None, str]:
    """从 ``current_item_holdings`` 的一条事实里取「最新一条持有记录的 owner」。"""
    lines = [ln for ln in (fact.get("lines") or []) if isinstance(ln, dict)]
    if not lines:
        return "", None, ""
    lines.sort(
        key=lambda ln: (
            int(ln.get("order_key") or 0),
            int(ln.get("valid_from") or 0),
            int(ln.get("chapter") or 0),
        ),
        reverse=True,
    )
    top = lines[0]
    owner = str(top.get("owner_name") or "").strip()
    chapter = top.get("chapter")
    try:
        chapter = int(chapter) if chapter is not None else None
    except (TypeError, ValueError):
        chapter = None
    hold_type = str(top.get("hold_type") or "").strip()
    return owner, chapter, hold_type


def build_item_ledger(
    db: Any,
    project: Any,
    mentioned: Iterable[dict] | None = None,
    *,
    current_seg: int | None = None,
    generated_db: str | None = None,
    novel_id: int | None = None,
    limit: int = DEFAULT_LIMIT,
) -> list[dict[str, Any]]:
    """返回每个物件组一行的持有账本（只读）。

    Args:
        db: SQLAlchemy session；可为 None（测试/无库路径，退回纯持有记录查询）。
        project: 项目 ORM 对象。
        mentioned: 当前段提及的物品（``[{"name", "item_id"}]``）；空则回退全部组。
        current_seg: 当前段号（仅用于记录）。
        generated_db: 持有库路径（缺省用 settings）。
        novel_id: 读哪本书的组（续写/锚定书）；与 ``engine._book_for_project`` 同口径。
        limit: 最多返回多少组。

    Returns:
        ``[{name, names, owner, owner_source, holding_owner, chapter, hold_type,
        conflicts, note}]``；没有任何物品时返回 ``[]``。
    """
    mentioned = [item for item in (mentioned or []) if isinstance(item, dict)]
    groups: list[ItemGroup] = []
    if db is not None and project is not None:
        try:
            groups = group_items(db, project)
        except Exception:  # noqa: BLE001 —— 归并失败退回旧读通道
            groups = []
    if not groups:
        return []

    by_key = _group_key_map(groups)
    chosen: list[ItemGroup] = []
    seen: set[int] = set()

    def pick(group: ItemGroup) -> None:
        key = id(group)
        if key not in seen:
            seen.add(key)
            chosen.append(group)

    if mentioned:
        for item in mentioned:
            group = by_key.get(normalize_item_name(item.get("name")))
            if group is not None:
                pick(group)
    if not chosen:
        # 当前段还没有提及 → 用全部组，保证块不消失（由下面的持有/属性过滤）。
        chosen = list(groups)

    # 用组内所有名字去查持有记录（记录可能挂在短名/别名上）；一组可能命中多条。
    query: list[dict[str, Any]] = []
    for group in chosen:
        for name in dict.fromkeys([group.canonical_name, *group.names, *group.aliases]):
            if name:
                query.append({"name": name})
    facts: list[dict[str, Any]] = []
    try:
        facts = holding_read.current_item_holdings(
            query,
            db=db,
            project_id=getattr(project, "id", None),
            generated_db=generated_db,
            novel_id=novel_id,
        )
    except Exception:  # noqa: BLE001 —— 账本是增强，读不到不阻断生成
        facts = []

    facts_by_group: dict[int, list[dict[str, Any]]] = {}
    for fact in facts:
        group = by_key.get(normalize_item_name(fact.get("item_name")))
        if group is not None:
            facts_by_group.setdefault(id(group), []).append(fact)

    rows: list[dict[str, Any]] = []
    for group in chosen:
        group_facts = facts_by_group.get(id(group), [])
        owners: list[tuple[str, int | None, str]] = []
        for fact in group_facts:
            owner, chapter, hold_type = _fact_owner(fact)
            if owner:
                owners.append((owner, chapter, hold_type))
        # 最新持有记录：按 (chapter, 出现顺序) 取最后一个；同章取后者。
        owners.sort(key=lambda item: (item[1] if item[1] is not None else -1))
        latest = owners[-1] if owners else ("", None, "")
        holding_owner, chapter, hold_type = latest
        attr_owner = str(group.owner or "").strip()
        owner = attr_owner or holding_owner
        owner_source = "kg_attributes" if attr_owner else (
            "item_holding" if holding_owner else "")
        conflicts: list[str] = []
        for other in [*group.owner_conflicts, *(o[0] for o in owners)]:
            if other and other != owner and other not in conflicts:
                conflicts.append(other)
        if not owner and not group.description:
            continue
        rows.append({
            "name": group.canonical_name,
            "names": list(dict.fromkeys([*group.names, *group.aliases])),
            "owner": owner,
            "owner_source": owner_source,
            "holding_owner": holding_owner,
            "chapter": chapter,
            "hold_type": hold_type,
            "conflicts": conflicts,
            "note": "",
            "current_seg": current_seg,
        })
        if len(rows) >= limit:
            break
    return rows


def format_item_ledger(rows: Iterable[dict[str, Any]]) -> str:
    """一行一物件：``- 名称（别名：…）：归 X 持有（来源；另有旧记录：Y）``。"""
    lines: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        aliases = [str(a).strip() for a in (row.get("names") or []) if str(a).strip() and str(a).strip() != name]
        head = f"- {name}"
        if aliases:
            head += f"（曾用名：{'、'.join(aliases[:4])}）"
        owner = str(row.get("owner") or "").strip()
        if owner:
            if row.get("owner_source") == "kg_attributes":
                source = "KG 属性"
            elif row.get("hold_type"):
                source = f"持有记录，{row['hold_type']}"
            else:
                source = "持有记录"
            chapter = row.get("chapter")
            if chapter is not None and row.get("owner_source") != "kg_attributes":
                source += f"，第 {chapter} 段"
            body = f"归 {owner} 持有（{source}）"
            conflicts = [str(c).strip() for c in (row.get("conflicts") or []) if str(c).strip()]
            if conflicts:
                body += f"；另有旧记录：{'、'.join(conflicts[:3])}"
        else:
            body = "持有者未记录（不要凭空归属）"
        lines.append(f"{head}：{body}")
    return "\n".join(lines)


def _book_for_project(project: Any) -> int | None:
    """续写/锚定书 id（与 engine._book_for_project 同口径）；没有返回 None。"""
    for attr in ("continuation_novel_id", "active_novel_id"):
        try:
            value = getattr(project, attr, None)
        except Exception:  # noqa: BLE001
            value = None
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                continue
    return None


def project_object_ledger(db: Any, project: Any) -> dict[str, Any]:
    """项目级物件账本（只读投影，P3）。

    给界面 / 助手只读查询用：一组一行（P0 归并后的规范名 + 曾用名）、主持有者与
    来源、旧记录冲突，以及设定卡上的 owner（若与账本不一致会显式列出）。
    零模型调用、不写库。
    """
    from app.config import settings
    from app.models import StoryCard

    project_id = getattr(project, "id", None)
    rows = build_item_ledger(
        db, project, [], generated_db=settings.kg_generated_db,
        novel_id=_book_for_project(project),
    )
    cards = list(db.scalars(
        select(StoryCard).where(
            StoryCard.project_id == project_id, StoryCard.kind == "item",
        )
    ).all()) if db is not None and project_id is not None else []
    by_title: dict[str, Any] = {}
    for card in cards:
        if not getattr(card, "enabled", True):
            continue
        key = normalize_item_name(getattr(card, "title", ""))
        if key and key not in by_title:
            by_title[key] = card

    items: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for row in rows:
        name = str(row.get("name") or "")
        names = list(dict.fromkeys([name, *(row.get("names") or [])]))
        key = normalize_item_name(name)
        card = by_title.get(key)
        if card is None:
            for alias in names:
                card = by_title.get(normalize_item_name(alias))
                if card is not None:
                    break
        fields = getattr(card, "fields", None) if card is not None else None
        card_owner = str((fields or {}).get("owner") or "").strip() if isinstance(fields, dict) else ""
        items.append({
            "name": name,
            "aliases": [n for n in names if n and n != name],
            "owner": str(row.get("owner") or ""),
            "owner_source": str(row.get("owner_source") or ""),
            "holding_owner": str(row.get("holding_owner") or ""),
            "chapter": row.get("chapter"),
            "hold_type": str(row.get("hold_type") or ""),
            "conflicts": list(row.get("conflicts") or []),
            "card_id": int(getattr(card, "id", 0) or 0) if card is not None else None,
            "card_title": str(getattr(card, "title", "") or "") if card is not None else None,
            "card_owner": card_owner,
        })
        if row.get("conflicts"):
            conflicts.append({
                "item": name,
                "owner": str(row.get("owner") or ""),
                "conflicts": list(row.get("conflicts") or []),
            })
    return {
        "project_id": project_id,
        "version": "object-ledger-v1",
        "items": items,
        "ledger_conflicts": conflicts,
        "note": "只读投影：一组一行（按物品身份归并）；owner 优先 KG 属性、其次最新持有记录；冲突写「另有旧记录」。",
    }
