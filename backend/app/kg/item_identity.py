# -*- coding: utf-8 -*-
"""物品身份归一：把 KG 里指同一件东西的多条 ``item`` 实体归成一组（**只读**）。

## 要解决的问题

``story_cards.sync_from_project`` 早先是「一个 KG 实体 = 一张道具卡」。同一个
物件被抽取器写成两条实体时（例：``信封`` 与 ``牛皮纸信封``），就会同步出两张
卡，提示词里同时出现两个持有者（``程野`` / ``许南``），跨段落物件归属漂移。

本模块只做一件事：**读** ``kg_entities`` 里 ``kind="item"`` 的实体，按保守规则
把它们归成 ``ItemGroup``。不写库、不改 KG 实体、不推断正文——归并结果由调用方
（``story_cards.sync_from_project`` / ``story_cards.resolve_item_cards``）消费。

## 归并口径（保守：宁可不并）

只取 ``kind="item"`` 且落在 **prompt 书白名单**里的实体（``prompt_scope_book_ids``
→ ``scope_sql_values``，与 ``_active_item_entries`` / ``sync_from_project`` 同口径），
三条规则任一命中即可并（规则之间取传递闭包）：

1. ``exact``：规范化名称完全相等（去空格 / 引号 / 标点；只影响比较，不改库值）；
2. ``alias``：一方名称出现在另一方 ``aliases`` 里（双向）；
3. ``containment_alias``：**名称包含 + 别名头部**——较短名是较长名的子串
   （较短名规范化后长度 ≥ 2），且**较长实体的 aliases 里存在非空 alias 是较短名
   的子串**（例：``信`` ⊂ ``信封``，``信封`` ⊂ ``牛皮纸信封``）。

其它情况一律不并。典型必须挡住的误并：``行李箱`` / ``二十四寸行李箱``——后者
没有 aliases，规则 3 的「别名头部」条件不成立，所以**两只箱子保持两组**。
单字短名（``信``）也不满足规则 3 的长度下限，不会被并进任何长名。

## owner 与名称

- ``canonical_name``：组内**最长**名称（``牛皮纸信封`` 优于 ``信封``），便于卡标题
  准确；短名与别名收进 ``names`` / ``aliases``。
- ``owner``：按组内实体 ``last_chapter`` 降序、其次 ``mention_count`` 降序、再次
  ``updated_at`` / ``id`` 选出「最新实体」，取其 ``attrs["held_by"]``；其它实体上
  找到的不同持有者写入 ``owner_conflicts``（不丢信息，供卡备注显式提示）。
- ``description``：取最新实体的描述；为空时取组内最长描述。

``KG_NAME_STOPLIST`` 从 ``app.generation.story_cards`` **延迟导入**（该模块在函数
调用前必然已加载；放模块级会形成 generation ↔ kg 的导入循环）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable

from sqlalchemy import func

from app.kg.book_scope import prompt_scope_book_ids, scope_sql_values
from app.models import KgEntity

#: 归一化时丢弃的字符：空白、各类中英文引号与常见标点。
#: 只用于「是不是同一个名字」的比较，不回写库里的原始写法。
_NAME_NOISE = frozenset(
    " \t\r\n\u3000"
    "\"'“”‘’`´«»「」『』《》〈〉"
    "，。、；：！？…—–·.,;:!?()（）[]【】{}<>/\\|~*$#@&+=_-"
    "％%"
)

#: 抽取器常产出的占位名：这类实体的名字不能当卡名，也不该参与归并。
#: 与 ``story_cards.KG_NAME_STOPLIST`` 保持同值；正常路径走延迟导入取权威值，
#: 这里只是导入失败时的兜底（例如被单测替换掉 ``app.generation.story_cards``）。
_FALLBACK_STOPLIST = frozenset(
    {"未知", "无", "其它", "其他", "不详", "未命名", "未知地点"}
)

#: 归并原因（按这个顺序拼进 ``merge_reason``）。
MERGE_REASONS = ("exact", "alias", "containment_alias")


@dataclass
class ItemGroup:
    """一组指同一件物品的 KG 实体（``entity_ids`` 为组成员）。

    前 11 个字段是调用方契约；``newest_entity_id`` / ``newest_attrs`` /
    ``newest_mentions`` 是给 ``story_cards.sync_from_project`` 用的缓存，避免它
    再按 id 回查一次实体（组已经选好了「最新实体」）。
    """

    canonical_name: str
    names: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    entity_ids: list[int] = field(default_factory=list)
    owner: str = ""
    owner_conflicts: list[str] = field(default_factory=list)
    description: str = ""
    last_chapter: int | None = None
    mention_count: int = 0
    #: ``exact`` / ``alias`` / ``containment_alias`` 的组合（"+" 连接）；
    #: 单实体组没有归并理由，留空串。
    merge_reason: str = ""
    #: 组内「最新实体」（owner 与描述取它的）。
    newest_entity_id: int | None = None
    newest_attrs: dict[str, Any] = field(default_factory=dict)
    newest_mentions: int = 0

    @property
    def merged_names(self) -> list[str]:
        """组内除规范名以外的写法（其它组员名 + 别名），供卡备注「已合并别名」。"""
        canonical = self.canonical_name
        merged = [name for name in self.names if name and name != canonical]
        merged.extend(
            alias
            for alias in self.aliases
            if alias and alias != canonical and alias not in self.names
        )
        return merged

    @property
    def is_merged(self) -> bool:
        """是否真的并过（组成员 > 1）。"""
        return len(self.entity_ids) > 1


def _project_id(project) -> int:
    """接受 Project ORM 对象（camp 外也塞 int 时不支持——书白名单需要对象字段）。"""
    value = getattr(project, "id", None)
    if value is None:
        raise TypeError("group_items 需要 Project 对象（依赖 active/continuation 书字段）")
    return int(value)


def name_stoplist() -> frozenset[str]:
    """占位名清单（权威值来自 story_cards；延迟导入避免循环依赖）。"""
    try:
        from app.generation.story_cards import KG_NAME_STOPLIST

        return frozenset(KG_NAME_STOPLIST)
    except Exception:  # noqa: BLE001 - 导入失败不该让归并整条链挂掉
        return _FALLBACK_STOPLIST


def normalize_item_name(value: Any) -> str:
    """名称的宽松比较形式：去空白 / 引号 / 标点，英文小写。

    只用于判断「是不是同一个名字」。空值返回 ``""``；调用方要自己处理空串
    （空名实体不参与归并，也不该成卡）。
    """
    text = str(value if value is not None else "").strip().lower()
    return "".join(char for char in text if char not in _NAME_NOISE)


def _alias_list(entity) -> list[str]:
    """实体 aliases → 去重后的非空字符串列表（兼容 JSON 列表 / 字符串 / None）。"""
    raw = getattr(entity, "aliases", None)
    values: list[Any]
    if isinstance(raw, (list, tuple)):
        values = list(raw)
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = [raw]
        values = list(parsed) if isinstance(parsed, (list, tuple)) else [parsed]
    else:
        values = []
    out: list[str] = []
    seen: set[str] = set()
    for item in values:
        text = str(item if item is not None else "").strip()
        if not text:
            continue
        key = normalize_item_name(text)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(text)
    return out


def _attrs_of(entity) -> dict[str, Any]:
    attrs = getattr(entity, "attrs", None)
    return attrs if isinstance(attrs, dict) else {}


def _text(value: Any) -> str:
    """attrs 里的标量/列表统一成展示文本。"""
    if isinstance(value, (list, tuple)):
        return "、".join(str(item).strip() for item in value if str(item or "").strip())
    return str(value if value is not None else "").strip()


def _recency_key(entity) -> tuple[int, int, float, int]:
    """「谁最新」的排序键：last_chapter → mention_count → updated_at → id。

    全部降序使用。``last_chapter`` 为 ``None`` 按 -1（比任何真实章号都旧）；
    ``updated_at`` 取 epoch 秒，缺列/非法值按 0（不因拿不到时间而改选别人）。
    """
    chapter = getattr(entity, "last_chapter", None)
    chapter_key = int(chapter) if chapter is not None else -1
    mentions = int(getattr(entity, "mention_count", 0) or 0)
    updated = getattr(entity, "updated_at", None)
    stamp = 0.0
    if isinstance(updated, datetime):
        try:
            stamp = updated.timestamp()
        except (OSError, OverflowError, ValueError):  # pragma: no cover - 极端老库行
            stamp = 0.0
    entity_id = int(getattr(entity, "id", 0) or 0)
    return (chapter_key, mentions, stamp, entity_id)


class _UnionFind:
    """并查集（带归并原因集合）。键用实体在本次查询结果里的下标。"""

    def __init__(self, size: int) -> None:
        self._parent = list(range(size))
        self._rank = [0] * size
        self._reasons: dict[int, set[str]] = {index: set() for index in range(size)}

    def find(self, key: int) -> int:
        parent = self._parent
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(self, left: int, right: int, reason: str) -> None:
        root_left = self.find(left)
        root_right = self.find(right)
        if root_left == root_right:
            # 已经连通：仍记录这条规则，merge_reason 才能反映「为什么并」。
            self._reasons[root_left].add(reason)
            return
        if self._rank[root_left] < self._rank[root_right]:
            root_left, root_right = root_right, root_left
        self._parent[root_right] = root_left
        if self._rank[root_left] == self._rank[root_right]:
            self._rank[root_left] += 1
        self._reasons[root_left] |= self._reasons.pop(root_right) | {reason}

    def reason_of(self, key: int) -> str:
        reasons = self._reasons.get(self.find(key), set())
        ordered = [reason for reason in MERGE_REASONS if reason in reasons]
        return "+".join(ordered)


def _group_entities(db, project) -> list:
    """本项目 prompt 书白名单内的 item 实体（已剔除占位名 / 空名）。"""
    project_id = _project_id(project)
    scope = scope_sql_values(prompt_scope_book_ids(project))
    rows = (
        db.query(KgEntity)
        .filter(
            KgEntity.project_id == project_id,
            KgEntity.kind == "item",
            func.coalesce(KgEntity.novel_id, -1).in_(scope),
        )
        .order_by(KgEntity.id.asc())
        .all()
    )
    stoplist = name_stoplist()
    usable = []
    for row in rows:
        name = str(getattr(row, "canonical_name", "") or "").strip()
        if not name or name in stoplist:
            continue
        # 规范化后为空（纯标点/引号）同样当无效名，避免并出没有标题的组。
        if not normalize_item_name(name):
            continue
        usable.append(row)
    return usable


def _union_all(entities) -> _UnionFind:
    """按三条保守规则合并实体下标（规则取传递闭包）。"""
    count = len(entities)
    union_find = _UnionFind(count)
    canon = [normalize_item_name(getattr(entity, "canonical_name", "")) for entity in entities]
    alias_norms = [
        [key for key in (normalize_item_name(alias) for alias in _alias_list(entity)) if key]
        for entity in entities
    ]

    # 规则 1：规范化名称完全相等。
    by_canon: dict[str, list[int]] = {}
    for index, key in enumerate(canon):
        by_canon.setdefault(key, []).append(index)
    for indexes in by_canon.values():
        for other in indexes[1:]:
            union_find.union(indexes[0], other, "exact")

    # 规则 2：一方名称出现在另一方 aliases 里（双向）。遍历「alias 所有者 ×
    # 名称等于该 alias 的实体」，两个方向都会命中。
    for owner_index, aliases in enumerate(alias_norms):
        for alias in aliases:
            for target_index in by_canon.get(alias, []):
                if target_index != owner_index:
                    union_find.union(owner_index, target_index, "alias")

    # 规则 3：名称包含 + 别名头部。较短名（≥2 字）是较长名的子串，且较长实体的
    # aliases 里存在非空 alias 是较短名的子串。alias 等于较短名就不算本规则
    # （那是规则 2），这里只收「别名头部」这一条独立证据。
    #
    # 实现上按「**去重后的 alias** × 名称」扫，而不是逐实体 × 逐实体：一个项目
    # 的物品实体可能上千条，而 alias 去重后少得多，O(实体²) 会把同步拖慢。
    alias_owners: dict[str, list[int]] = {}
    for owner_index, aliases in enumerate(alias_norms):
        for alias in aliases:
            if alias and alias != canon[owner_index]:
                alias_owners.setdefault(alias, []).append(owner_index)
    for alias, owners in alias_owners.items():
        for short_index, short_key in enumerate(canon):
            if len(short_key) < 2 or short_key == alias:
                continue
            if alias not in short_key:
                continue
            for owner_index in owners:
                owner_key = canon[owner_index]
                if owner_index == short_index or short_key == owner_key:
                    continue
                if short_key in owner_key:
                    union_find.union(owner_index, short_index, "containment_alias")
    return union_find


def _build_group(members, union_find: _UnionFind) -> ItemGroup:
    """把同一根下的实体整理成一个 ``ItemGroup``。"""
    # ``members`` 是 (全局下标, 实体) —— 归并原因记在全局下标上。
    indices = [index for index, _entity in members]
    entities = [entity for _index, entity in members]
    ordered = sorted(
        entities,
        key=lambda entity: _recency_key(entity),
        reverse=True,
    )
    newest = ordered[0]
    newest_attrs = dict(_attrs_of(newest))
    owner = _text(newest_attrs.get("held_by"))

    owner_conflicts: list[str] = []
    for entity in ordered[1:]:
        holder = _text(_attrs_of(entity).get("held_by"))
        if holder and holder != owner and holder not in owner_conflicts:
            owner_conflicts.append(holder)

    # 规范名取最长；同长时取更新/提及更多的那个，保证结果稳定。
    canonical_entity = max(
        entities,
        key=lambda entity: (len(normalize_item_name(entity.canonical_name)),) + _recency_key(entity),
    )
    canonical_name = str(canonical_entity.canonical_name or "").strip()

    names: list[str] = []
    name_keys: set[str] = set()
    for entity in sorted(
        entities,
        key=lambda entity: (len(normalize_item_name(entity.canonical_name)),) + _recency_key(entity),
        reverse=True,
    ):
        name = str(entity.canonical_name or "").strip()
        key = normalize_item_name(name)
        if not key or key in name_keys:
            continue
        name_keys.add(key)
        names.append(name)

    stoplist = name_stoplist()
    aliases: list[str] = []
    alias_keys: set[str] = set()
    for entity in ordered:
        for alias in _alias_list(entity):
            if alias in stoplist:
                continue
            key = normalize_item_name(alias)
            if not key or key in alias_keys or key in name_keys:
                continue
            alias_keys.add(key)
            aliases.append(alias)
    aliases.sort(key=lambda value: (-len(normalize_item_name(value)), value))

    newest_description = _text(newest_attrs.get("description"))
    description = newest_description
    if not description:
        description = max(
            (_text(_attrs_of(entity).get("description")) for entity in entities),
            key=len,
            default="",
        )

    chapters = [
        int(entity.last_chapter)
        for entity in entities
        if getattr(entity, "last_chapter", None) is not None
    ]
    last_chapter = max(chapters) if chapters else None
    mention_count = sum(int(getattr(entity, "mention_count", 0) or 0) for entity in entities)
    newest_mentions = int(getattr(newest, "mention_count", 0) or 0)
    entity_ids = sorted(
        int(entity.id)
        for entity in entities
        if getattr(entity, "id", None) is not None
    )

    return ItemGroup(
        canonical_name=canonical_name,
        names=names,
        aliases=aliases,
        entity_ids=entity_ids,
        owner=owner,
        owner_conflicts=owner_conflicts,
        description=description,
        last_chapter=last_chapter,
        mention_count=mention_count,
        # 同组任何成员下标都指向同一个根，取第一个即可。
        merge_reason=union_find.reason_of(indices[0]) if len(entities) > 1 else "",
        newest_entity_id=int(newest.id) if getattr(newest, "id", None) is not None else None,
        newest_attrs=newest_attrs,
        newest_mentions=newest_mentions,
    )


def group_items(db, project) -> list[ItemGroup]:
    """读取项目里的 KG 物品实体，按保守规则归组（只读，不写库）。

    Args:
        db: SQLAlchemy Session。
        project: ``Project`` ORM 对象（需要 ``active_novel_id`` /
            ``continuation_novel_id`` 算 prompt 书白名单）。

    Returns:
        ``ItemGroup`` 列表，按 ``mention_count`` 降序、``last_chapter`` 降序、
        规范名升序排列（与旧同步逻辑「按提及次数取前 N」的取舍一致）。
        没有可导入的物品实体时返回空列表。
    """
    entities = _group_entities(db, project)
    if not entities:
        return []
    union_find = _union_all(entities)
    groups_by_root: dict[int, list[tuple[int, object]]] = {}
    for index, entity in enumerate(entities):
        groups_by_root.setdefault(union_find.find(index), []).append((index, entity))
    groups = [_build_group(members, union_find) for members in groups_by_root.values()]
    groups.sort(
        key=lambda group: (
            -group.mention_count,
            -(group.last_chapter if group.last_chapter is not None else 0),
            group.canonical_name,
        )
    )
    return groups


def group_item_names(groups: Iterable[ItemGroup]) -> dict[str, tuple[str, ...]]:
    """``{规范名: 组内所有名称}``，供调用方按卡标题做组归属。"""
    return {group.canonical_name: tuple(group.names) for group in groups}


def owner_for_group(group: ItemGroup) -> str:
    """组口径的唯一持有者（可能是空串：最新实体没记 ``held_by``）。"""
    return str(group.owner or "").strip()
