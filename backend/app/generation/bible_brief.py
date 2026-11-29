"""剧情圣经的提示词压缩：按优先级裁剪，绝不从中间截断 JSON。

## 为什么需要

`json.dumps(bible)[:5000]` 是**字节截断**：圣经超过上限时，JSON 会断在字符串
中间（`Unterminated string`），模型收到的是坏 JSON；更糟的是排在后面的字段
整段丢失——无限流的 `dungeons` 常排在最后，实测项目 34 的 5 个副本只剩 2 个
进提示词，排纲时模型根本不知道后三个副本的存在。

本模块按**字段优先级**裁剪：先压长文本与超长列表，再从低优先级字段开始整项
丢弃，保证输出始终是合法 JSON，且高优先级字段（副本、角色）优先保留。

## 纪律

- **纯函数**：不读库、不调模型、不改入参（内部先复制）。
- **失败即空**：非 dict 入参返回空串，调用方按「没有圣经」处理。
- **绝不切半条**：列表按整项丢弃，字符串按字符截断并加省略号。
"""

from __future__ import annotations

import copy
import json
from typing import Any

#: 字段优先级（高 → 低）。裁剪从末尾开始，所以副本与角色最后才丢。
FIELD_PRIORITY: tuple[str, ...] = (
    "dungeons",
    "characters",
    "synopsis",
    "conflicts",
    "foreshadowing",
    "relationships",
    "direction",
    "background",
)

#: 第一阶段：长文本字段的单字段上限（字符）。
TEXT_CAPS: dict[str, int] = {
    "synopsis": 400,
    "direction": 300,
    "background": 300,
}

#: 副本字段的单字段上限。副本表是排纲的骨架，宁可压短每条，也不整项丢弃——
#: 实测 5 个副本的完整 JSON 有 3477 字，压短后仍能保留全部副本与章节区间。
DUNGEON_FIELD_CAPS: dict[str, int] = {
    "background": 60,
    "entry": 50,
    "rules": 120,
    "routes": 60,
    "settle": 50,
    "cost": 50,
}

#: 第二阶段：列表字段的条数上限。
LIST_CAPS: dict[str, int] = {
    "characters": 12,
    "relationships": 12,
    "conflicts": 8,
    "foreshadowing": 8,
}

#: 默认上限（与章纲起草原来的 5000 对齐）。
DEFAULT_MAX_CHARS = 5000

#: 伏笔条目里**不能进排纲提示**的键：`truth` 是答案本身，`hints` 是暗示点。
#: 排纲只需要知道「有这条伏笔、它属于哪一档」，知道答案就会提前写破。
_FORESHADOW_SECRET_KEYS: tuple[str, ...] = ("truth", "hints", "reveal_ratio", "reveal_span_ratio")


def _dump(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False)


def _strip_foreshadow_secrets(data: dict) -> bool:
    """伏笔只留 `name` / `tier`：答案与暗示点不进排纲提示。有改动返回 True。"""
    items = data.get("foreshadowing")
    if not isinstance(items, list):
        return False
    changed = False
    kept: list[Any] = []
    for item in items:
        if isinstance(item, dict):
            slim = {k: v for k, v in item.items() if k not in _FORESHADOW_SECRET_KEYS}
            if len(slim) != len(item):
                changed = True
            kept.append(slim)
        else:
            kept.append(item)
    if changed:
        data["foreshadowing"] = kept
    return changed


def _trim_text(data: dict) -> bool:
    """把超长的文本字段压到单字段上限；有改动返回 True。"""
    changed = False
    for key, cap in TEXT_CAPS.items():
        value = data.get(key)
        if isinstance(value, str) and len(value) > cap:
            data[key] = value[:cap] + "…"
            changed = True
    return changed


def _trim_lists(data: dict) -> bool:
    """把超长的列表字段截到条数上限；有改动返回 True。"""
    changed = False
    for key, cap in LIST_CAPS.items():
        value = data.get(key)
        if isinstance(value, list) and len(value) > cap:
            data[key] = value[:cap]
            changed = True
    return changed


def _trim_dungeons(data: dict) -> bool:
    """把副本的每个字段压到单字段上限；有改动返回 True。

    副本是排纲骨架，**不整项丢弃**：5 个副本的完整 JSON 有 3477 字，压短
    每个字段后仍能保留全部副本与章节区间，模型才知道每章属于哪个副本。
    """
    items = data.get("dungeons")
    if not isinstance(items, list):
        return False
    changed = False
    for item in items:
        if not isinstance(item, dict):
            continue
        for key, cap in DUNGEON_FIELD_CAPS.items():
            value = item.get(key)
            if isinstance(value, str) and len(value) > cap:
                item[key] = value[:cap] + "…"
                changed = True
            elif isinstance(value, list):
                joined = "；".join(str(v).strip() for v in value if str(v).strip())
                if len(joined) > cap:
                    item[key] = joined[:cap] + "…"
                    changed = True
    return changed


def compact_bible(bible: Any, *, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """把剧情圣经压成一段不超上限的合法 JSON 文本。

    裁剪顺序（每一步都重新序列化并检查长度）：

    0. 伏笔只留 `name` / `tier`——`truth`（答案）与 `hints`（暗示点）不进排纲提示，
       否则模型会提前把真相写进章纲；
    1. 副本每个字段压到单字段上限（保留全部副本与章节区间，不整项丢弃）；
    2. 长文本字段压到单字段上限（synopsis / direction / background）；
    3. 列表字段截到条数上限（characters / relationships / conflicts / foreshadowing）；
    4. 从最低优先级字段开始整项丢弃（background → direction → … → dungeons）；
    5. 只剩高优先级列表仍超限时，从末尾逐个丢条目（副本 / 角色）。

    任何一步满足上限就返回。全部丢完仍超限（极端情况）返回空串——
    宁可没有圣经，也不给模型一段坏 JSON。
    """
    if not isinstance(bible, dict):
        return ""
    limit = max(200, int(max_chars or DEFAULT_MAX_CHARS))
    # 深拷贝：下面的裁剪会原地改 dict / list，绝不能污染调用方的 plot_bible。
    data = {
        k: copy.deepcopy(v)
        for k, v in bible.items()
        if v not in (None, "", [], {})
    }
    if not data:
        return ""
    _strip_foreshadow_secrets(data)
    text = _dump(data)
    if len(text) <= limit:
        return text

    if _trim_dungeons(data):
        text = _dump(data)
        if len(text) <= limit:
            return text
    if _trim_text(data):
        text = _dump(data)
        if len(text) <= limit:
            return text
    if _trim_lists(data):
        text = _dump(data)
        if len(text) <= limit:
            return text

    # 从最低优先级字段开始整项丢弃；dungeons / characters 排在最后。
    for key in reversed(FIELD_PRIORITY):
        if key not in data:
            continue
        data.pop(key)
        text = _dump(data)
        if len(text) <= limit:
            return text

    # 只剩高优先级列表仍超限：从末尾逐个丢条目，不切半条。
    for key in ("dungeons", "characters"):
        items = data.get(key)
        if not isinstance(items, list):
            continue
        while items and len(_dump(data)) > limit:
            items.pop()
        text = _dump(data)
        if len(text) <= limit:
            return text
    return ""


__all__ = [
    "DEFAULT_MAX_CHARS",
    "FIELD_PRIORITY",
    "LIST_CAPS",
    "TEXT_CAPS",
    "compact_bible",
]
