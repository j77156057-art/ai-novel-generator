"""视角（POV）数据结构：角色卡标记 + 章纲标注。

## 为什么需要这一层

多视角小说有两个硬需求，此前都没有数据载体：

1. **谁是视角人物**：`plot_bible.characters` 里没有这个字段，模型只能猜，
   群像容易塌成单主角。
2. **本章用谁的视角**：`outline` 是纯文本，没有视角标注，模型每章自己决定，
   跨章会漂移。

## 设计纪律

- **零迁移**：视角信息存在既有字段里——角色卡加 `pov` 键，章纲用行内标注
  `【视角：X】`。不加表、不改 schema。
- **向后兼容**：没有标注的章纲、没有 `pov` 键的角色卡，行为与旧版逐字节相同。
- **纯函数**：本模块不读库、不调模型，只做解析与渲染。
"""

from __future__ import annotations

import re
from typing import Any

#: 章纲里的视角标注。支持全角/半角括号与冒号：
#: `第3章《旧宅》【视角：周宁】：事件` / `第3章[视角:周宁]：事件`
_POV_ANNOTATION = re.compile(
    r"[【\[（(]\s*视角\s*[：:]\s*([^】\]）)]{1,20}?)\s*[】\]）)]"
)

#: 角色卡里表示「视角人物」的键写法。
POV_CARD_KEYS: tuple[str, ...] = ("pov", "视角", "is_pov", "视角人物")

#: 角色卡里表示「不是视角人物」的显式否定值。
_POV_FALSE = frozenset({"false", "0", "否", "no", "n", "非", "不是"})


def parse_outline_pov(entry: str | None) -> tuple[str, str]:
    """从章纲条目里取出视角标注，返回 `(视角人物, 去掉标注的条目)`。

    没有标注时返回 `("", 原条目)`——调用方据此判断「本章没指定视角」。
    标注可以出现在条目的任何位置（通常紧跟标题），取出后从正文里删掉，
    避免模型把「【视角：周宁】」当成正文内容照抄。
    """
    text = str(entry or "")
    match = _POV_ANNOTATION.search(text)
    if not match:
        return "", text
    pov = match.group(1).strip()
    cleaned = (text[: match.start()] + text[match.end() :]).strip()
    # 删掉标注后可能留下「：：」或「： 」这类残渣，压一下。
    cleaned = re.sub(r"[：:]\s*[：:]", "：", cleaned)
    return pov, cleaned


def annotate_outline_pov(entry: str, pov: str) -> str:
    """给章纲条目加上视角标注（已有标注则替换）。

    标注插在「第N章《标题》」之后、事件正文之前；找不到标题就插在最前面。
    """
    name = str(pov or "").strip()
    if not name:
        return str(entry or "")
    _old, cleaned = parse_outline_pov(entry)
    text = cleaned.strip()
    # 标题前缀：`第3章《旧宅》` 或 `第3章`
    m = re.match(r"^(\s*第\s*[0-9一二三四五六七八九十百]+\s*[章回节][^：:]{0,30}?)([：:])", text)
    if m:
        return f"{m.group(1)}【视角：{name}】{m.group(2)}{text[m.end():]}"
    return f"【视角：{name}】{text}"


def chapter_pov(outline: Any, chapter: int | None) -> str:
    """取第 `chapter` 章的视角人物；没有标注或章号越界返回空串。

    兼容 `outline` 的三种形态（list/tuple、换行字符串、其它），与
    `prompts.chapter_outline_entry` 同一套归一规则。
    """
    if not outline or not chapter:
        return ""
    entries: list[str]
    if isinstance(outline, (list, tuple)):
        entries = [str(x) for x in outline]
    elif isinstance(outline, str):
        entries = [line for line in outline.splitlines() if line.strip()]
    else:
        return ""
    if not (1 <= chapter <= len(entries)):
        return ""
    pov, _cleaned = parse_outline_pov(entries[chapter - 1])
    return pov


def character_is_pov(card: Any) -> bool:
    """角色卡是否标记为「视角人物」。

    兼容三种落点（与 `kg.bible.character_gender` 同口径）：
    - 平铺：`{"pov": true}` / `{"视角": "是"}`
    - 角色卡分组：`{"身份": {"pov": true}}`
    - 圣经角色条目：`{"card": {"身份": {"pov": true}}}`
    """
    if not isinstance(card, dict):
        return False
    sources: list[dict] = [card]
    ident = card.get("身份")
    if isinstance(ident, dict):
        sources.append(ident)
    nested = card.get("card")
    if isinstance(nested, dict):
        sources.append(nested)
        nested_ident = nested.get("身份")
        if isinstance(nested_ident, dict):
            sources.append(nested_ident)
    for src in sources:
        for key in POV_CARD_KEYS:
            if key not in src:
                continue
            raw = src.get(key)
            if isinstance(raw, bool):
                return raw
            text = str(raw or "").strip().lower()
            if not text:
                continue
            return text not in _POV_FALSE
    return False


def pov_characters(plot_bible: dict | None) -> list[str]:
    """从剧情圣经里取出所有视角人物的名字（按角色卡顺序）。"""
    if not isinstance(plot_bible, dict):
        return []
    chars = plot_bible.get("characters")
    if not isinstance(chars, list):
        return []
    out: list[str] = []
    for card in chars:
        if not isinstance(card, dict):
            continue
        name = str(card.get("name") or "").strip()
        if name and character_is_pov(card) and name not in out:
            out.append(name)
    return out


__all__ = [
    "POV_CARD_KEYS",
    "annotate_outline_pov",
    "chapter_pov",
    "character_is_pov",
    "parse_outline_pov",
    "pov_characters",
]
