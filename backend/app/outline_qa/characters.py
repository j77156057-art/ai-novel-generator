# -*- coding: utf-8 -*-
"""人物档案完整性检查。

只做结构检查，不替作者编造背景：
- 必填字段是否齐全；
- 动机是否仍写着「未明确 / 待补」；
- 是否缺少成长弧线；
- 章纲高频出现的候选名字是否未登记。
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence

from app.outline_qa.schemas import QAIssue

#: 人物表的最小必填字段。
REQUIRED_FIELDS = ("name", "role", "motivation", "first_chapter")
#: 表示“还没想好”的占位词，命中即视为缺口。
_PENDING_WORDS = ("未明确", "待补", "待定", "未知")

#: 兼容旧数据的中文字段名；新增数据统一写英文键。
_FIRST_CHAPTER_KEYS = ("first_chapter", "首次出场章节")
_ARC_KEYS = ("arc", "成长弧线")
#: 同一角色的其他称呼；用于避免把「常客」这类别名当成未登记角色。
_ALIAS_KEYS = ("alias", "aliases", "别名", "曾用名")


def _value(character: dict, *keys: str) -> object:
    for key in keys:
        if key in character and not _blank(character.get(key)):
            return character.get(key)
    return None


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _chapter_of(character: dict) -> int:
    try:
        return int(_value(character, *_FIRST_CHAPTER_KEYS) or 0)
    except (TypeError, ValueError):
        return 0


def _has_chapter(character: dict) -> bool:
    return _chapter_of(character) > 0


def check_characters(
    characters: Sequence[dict],
    *,
    candidates: Iterable[str] | None = None,
    outline: Sequence[str] | None = None,
    min_mentions: int = 3,
) -> list[QAIssue]:
    """检查人物表，可选检查章纲中未登记的高频候选名字。"""
    issues: list[QAIssue] = []
    known: set[str] = set()

    for character in characters or []:
        if not isinstance(character, dict):
            continue
        name = str(character.get("name") or "").strip()
        if not name:
            continue
        known.add(name)
        for key in _ALIAS_KEYS:
            value = character.get(key)
            if isinstance(value, str) and value.strip():
                known.add(value.strip())
            elif isinstance(value, (list, tuple, set)):
                known.update(str(item).strip() for item in value if str(item).strip())
        chapter = _chapter_of(character)

        missing = [
            field for field in REQUIRED_FIELDS
            if (field != "first_chapter"
                and _blank(character.get(field)))
            or (field == "first_chapter" and not _has_chapter(character))
        ]
        if missing:
            issues.append(
                QAIssue(
                    chapter=chapter,
                    type="character",
                    severity="medium",
                    reason=f"角色「{name}」缺少字段：{'、'.join(missing)}",
                    evidence=name,
                    suggestion="补齐 role / motivation / first_chapter 后再开写",
                    meta={"name": name, "missing": missing},
                )
            )

        motivation = str(character.get("motivation") or "")
        if any(word in motivation for word in _PENDING_WORDS):
            issues.append(
                QAIssue(
                    chapter=chapter,
                    type="character",
                    severity="medium",
                    reason=f"角色「{name}」的动机仍未明确",
                    evidence=motivation[:60],
                    suggestion="从章纲提取实际目标；证据不足时写功能定位，不编造背景",
                    meta={"name": name},
                )
            )

        if _blank(_value(character, *_ARC_KEYS)):
            issues.append(
                QAIssue(
                    chapter=chapter,
                    type="character",
                    severity="low",
                    reason=f"角色「{name}」缺少成长弧线",
                    evidence=name,
                    suggestion="补一句从起点到终点的变化；次要角色可为空但需登记",
                    meta={"name": name},
                )
            )

    if candidates and outline:
        text = "\n".join(str(item) for item in outline)
        for raw_name in candidates:
            name = str(raw_name or "").strip()
            if not name or name in known:
                continue
            count = text.count(name)
            if count < min_mentions:
                continue
            issues.append(
                QAIssue(
                    chapter=0,
                    type="character",
                    severity="medium",
                    reason=f"章纲高频提到「{name}」{count} 次，但人物表未登记",
                    evidence=f"出现 {count} 次",
                    suggestion="登记 role / motivation / first_chapter，或确认是临时工具人",
                    meta={"name": name, "mentions": count},
                )
            )

    return issues
