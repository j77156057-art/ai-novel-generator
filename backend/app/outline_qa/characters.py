# -*- coding: utf-8 -*-
"""人物档案完整性检查。

只做结构检查，不替作者编造背景：
- 必填字段是否齐全；
- 动机是否仍写着「未明确 / 待补」；
- 是否缺少成长弧线；
- 章纲高频出现的候选名字是否未登记。
"""
from __future__ import annotations

import re
from collections import Counter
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

#: 保守的未登记名字启发式：只认“名字 + 说话动词”和高频老X/小X。
_SPEECH_RE = re.compile(
    r"(?<![\u4e00-\u9fff])([\u4e00-\u9fff]{2,4})(?=说|问|答|喊|笑|点头|摇头|皱眉)")
_NICK_RE = re.compile(
    r"(?<![\u4e00-\u9fff])([老小][\u4e00-\u9fff])(?=在|把|从|被|接|走|跑|站|坐|拿|看|点|摇|皱|说|问|答|来|去)")
_UMBRELLA_RE = re.compile(r"(城东灰伞|城西灰伞|灰伞人|黑伞人)")
#: 候选名以这些动词/助词结尾时，通常是“名字+动词”被截断，不是名字本身。
_BAD_SUFFIXES = frozenset({
    "追", "去", "在", "把", "从", "被", "和", "跟", "对", "向",
    "走", "跑", "站", "坐", "拿", "看", "问", "说", "道", "喊",
    "笑", "点", "摇", "皱", "没", "也", "还", "又", "才", "就",
    "不", "着", "了", "过", "完", "起", "开", "进", "出", "回", "来",
})
#: 常见泛称/场景词，避免把“护士说”“小票被”当成人物。
_GENERIC_NAMES = frozenset({
    "护士", "医生", "骑手", "顾客", "男人", "女人", "小孩", "孩子",
    "大家", "众人", "有人", "那人", "这人", "对方", "师傅", "老板",
    "店员", "保安", "警察", "司机", "病人", "老人", "老头", "老太太",
    "老太", "老手", "老师", "老地方", "老账", "小心", "小时", "小区",
    "小巷", "小店", "小票", "小字", "小数", "小伙", "小姐", "小费",
    "年轻人", "中年人", "老年人", "所有人", "其他人", "别人",
    "一个人", "两个人", "三个人", "一群人", "几个人", "没有人",
    "外面的人", "里面的人", "墙里的人", "人在门外", "群发消息",
    "直接", "转头", "回头", "抬头", "低头", "开口", "接着说",
})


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


def find_unregistered_names(
    outline: Sequence[str],
    known_names: Iterable[str],
    *,
    min_mentions: int = 3,
) -> list[tuple[str, int]]:
    """从章纲里保守地找高频、但人物表未登记的名字。

    只认「名字 + 说话动词」「老X/小X + 动作」和「X伞人」，并过滤常见泛称；
    返回 `(名字, 次数)`，按次数降序。调用方决定是否把它升级为问题。
    """
    known = {str(name).strip() for name in known_names if str(name).strip()}
    text = "\n".join(str(item) for item in outline)
    counts: Counter[str] = Counter()
    seen: set[tuple[int, int]] = set()
    for pattern in (_SPEECH_RE, _NICK_RE, _UMBRELLA_RE):
        for matched in pattern.finditer(text):
            span = (matched.start(), matched.end())
            if span in seen:
                continue
            seen.add(span)
            name = matched.group(1)
            if len(name) < 2 or name in known or name in _GENERIC_NAMES:
                continue
            if name[-1] in _BAD_SUFFIXES:
                continue
            counts[name] += 1
    return [
        (name, count) for name, count in counts.most_common()
        if count >= min_mentions
    ]


def check_characters(
    characters: Sequence[dict],
    *,
    candidates: Iterable[str] | None = None,
    outline: Sequence[str] | None = None,
    min_mentions: int = 3,
    scan_names: bool = False,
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

    if candidates is None and scan_names and outline:
        candidates = [
            name for name, _ in find_unregistered_names(
                outline, known, min_mentions=min_mentions)
        ]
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
