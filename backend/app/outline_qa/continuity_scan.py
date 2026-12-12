# -*- coding: utf-8 -*-
"""连续性确定性扫描：先分真假，再决定修不修。

语义审计会把“正常的跨天”误报成时间线冲突，也会把人物身份、物件来源
混在一起。本模块只做规则可判的部分：

- 时间线：只报“后章天数 < 前章天数且没有回忆标记”；
- 人物：用角色表抓“加盟商周大勇”这类明确身份冲突；
- 物件：关键物件首次出现时，前文没有任何铺垫；
- 规则：停电夜却打印小票这类硬冲突；
- 语义问题分类：把时间线假阳性挑出来，人物/因果保留为待核实。
"""
from __future__ import annotations

import re
from typing import Any

DAY_RE = re.compile(r"第\s*(\d+)\s*[天日]")
FLASHBACK_WORDS = ("回忆", "插叙", "闪回", "多年前", "三年前", "十年前")
KEY_OBJECTS = (
    "无主杯", "送行簿", "底账", "伞骨", "母杯", "代划券", "空杯墙",
)
ROLE_WORDS = (
    "加盟商", "供应商", "区域经理", "群主", "店主", "守店人", "骑手",
    "候选人", "收单人", "持伞人",
)
#: 角色卡 role 字段到“允许出现的身份词”的映射。
ROLE_ALIASES: dict[str, tuple[str, ...]] = {
    "群主": ("群主", "骑手", "跑单", "外卖"),
    "骑手": ("骑手", "跑单", "外卖", "群主"),
    "店主": ("店主", "守店人", "奶茶", "分店"),
    "守店人": ("守店人", "店主", "候补", "总店"),
    "主角": (),
    "女主": (),
    "引路人": (),
}


def _summary(outline: list[str], chapter: int) -> str:
    if 1 <= chapter <= len(outline):
        line = str(outline[chapter - 1])
        return line.split("：", 1)[1] if "：" in line else line
    return ""


def _day(text: str) -> int | None:
    matched = DAY_RE.search(str(text or ""))
    return int(matched.group(1)) if matched else None


def scan_timeline(outline: list[str], start: int, end: int) -> dict:
    anchors = []
    issues = []
    previous: tuple[int, int] | None = None
    for chapter in range(max(1, start), min(len(outline), end) + 1):
        text = _summary(outline, chapter)
        day = _day(text)
        if day is None:
            continue
        anchors.append({"chapter": chapter, "day": day})
        if previous and day < previous[1]:
            if not any(word in text for word in FLASHBACK_WORDS):
                issues.append({
                    "chapter": chapter,
                    "type": "timeline",
                    "severity": "high",
                    "reason": f"第{chapter}章第{day}天早于第{previous[0]}章第{previous[1]}天",
                    "evidence": f"第{previous[0]}章：第{previous[1]}天；第{chapter}章：第{day}天",
                })
        previous = (chapter, day)
    return {"anchors": anchors, "issues": issues}


def _canonical_roles(characters: list[dict]) -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    for card in characters:
        if not isinstance(card, dict) or not card.get("name"):
            continue
        name = str(card["name"])
        role = str(card.get("role") or "")
        allowed: list[str] = []
        for key, aliases in ROLE_ALIASES.items():
            if key in role:
                allowed.extend(aliases)
        if allowed:
            result[name] = tuple(dict.fromkeys(allowed))
    return result


def scan_character_roles(
    outline: list[str],
    characters: list[dict],
    start: int,
    end: int,
) -> dict:
    roles = _canonical_roles(characters)
    issues = []
    for chapter in range(max(1, start), min(len(outline), end) + 1):
        text = _summary(outline, chapter)
        for name, allowed in roles.items():
            for role_word in ROLE_WORDS:
                if role_word in allowed:
                    continue
                patterns = (
                    f"{role_word}{name}",
                    f"{name}是{role_word}",
                    f"{name}成了{role_word}",
                    f"{name}当上{role_word}",
                )
                if any(pattern in text for pattern in patterns):
                    issues.append({
                        "chapter": chapter,
                        "type": "character",
                        "severity": "high",
                        "reason": f"{name}的固定身份不含「{role_word}」",
                        "evidence": f"第{chapter}章出现「{role_word}{name}」",
                    })
                    break
    return {"roles": roles, "issues": issues}


def scan_objects(outline: list[str], start: int, end: int) -> dict:
    issues = []
    for obj in KEY_OBJECTS:
        first = None
        for chapter in range(max(1, start), min(len(outline), end) + 1):
            if obj in _summary(outline, chapter):
                first = chapter
                break
        if first is None:
            continue
        prior = any(obj in _summary(outline, chapter) for chapter in range(1, first))
        if not prior:
            issues.append({
                "chapter": first,
                "type": "plot_hole",
                "severity": "medium",
                "reason": f"「{obj}」首次出现，前文没有铺垫",
                "evidence": f"第{first}章首次出现「{obj}」",
            })
    return {"issues": issues}


def scan_rules(outline: list[str], start: int, end: int) -> dict:
    issues = []
    blackout = None
    for chapter in range(max(1, start), min(len(outline), end) + 1):
        text = _summary(outline, chapter)
        if "停电" in text and ("打不出" in text or "不能打印" in text):
            blackout = chapter
        if blackout and chapter > blackout and "停电" in text and (
            "补印" in text or "打印" in text
        ):
            issues.append({
                "chapter": chapter,
                "type": "plot_hole",
                "severity": "high",
                "reason": "停电夜打不出小票，后章却又补印",
                "evidence": f"第{blackout}章停电打不出；第{chapter}章停电补印",
            })
    return {"issues": issues}


def classify_semantic_issues(
    issues: list[dict],
    outline: list[str],
    start: int,
    end: int,
) -> dict:
    timeline = scan_timeline(outline, start, end)
    days = {item["chapter"]: item["day"] for item in timeline["anchors"]}
    true_issues = []
    false_positive = []
    for issue in issues:
        if str(issue.get("type")) != "timeline":
            true_issues.append(issue)
            continue
        chapter = int(issue.get("chapter") or 0)
        day = days.get(chapter)
        if day is None:
            true_issues.append(issue)
            continue
        previous = [
            value for key, value in days.items() if key < chapter
        ]
        following = [
            value for key, value in days.items() if key > chapter
        ]
        monotonic = (
            (not previous or day >= max(previous))
            and (not following or day <= min(following))
        )
        if monotonic:
            false_positive.append(issue)
        else:
            true_issues.append(issue)
    return {
        "true_issues": true_issues,
        "false_positive": false_positive,
        "timeline_anchors": timeline["anchors"],
    }


def scan_continuity(
    project,
    start: int,
    end: int,
    *,
    semantic_issues: list[dict] | None = None,
) -> dict:
    outline = [str(item) for item in (getattr(project, "outline", None) or [])]
    bible = getattr(project, "plot_bible", None)
    bible = bible if isinstance(bible, dict) else {}
    agent = bible.get("outline_agent") if isinstance(
        bible.get("outline_agent"), dict) else {}
    characters = [
        card for card in (agent.get("characters") or [])
        if isinstance(card, dict) and card.get("name")
    ]
    timeline = scan_timeline(outline, start, end)
    roles = scan_character_roles(outline, characters, start, end)
    objects = scan_objects(outline, start, end)
    rules = scan_rules(outline, start, end)
    semantic = (
        classify_semantic_issues(semantic_issues, outline, start, end)
        if semantic_issues is not None else None
    )
    deterministic = (
        timeline["issues"] + roles["issues"] + objects["issues"] + rules["issues"]
    )
    return {
        "range": [start, end],
        "deterministic_issues": deterministic,
        "timeline": timeline,
        "characters": roles,
        "objects": objects,
        "rules": rules,
        "semantic": semantic,
        "summary": {
            "deterministic": len(deterministic),
            "semantic_true": len(semantic["true_issues"]) if semantic else 0,
            "semantic_false_positive": (
                len(semantic["false_positive"]) if semantic else 0
            ),
        },
    }
