# -*- coding: utf-8 -*-
"""C1 验收：纯函数无 DB/网络依赖、幂等、不修改输入。"""
from __future__ import annotations

import copy
import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa import (  # noqa: E402
    check_characters,
    check_timeline,
    check_titles,
    find_adjacent_duplicates,
    normalize_timeline,
)


def _inputs():
    outline = [
        "第1章《甲》：陈默进门。",
        "第2章《乙》：陈默进门。",
        "第3章《丙》：老赵说这事不对。",
        "第4章《丁》：老赵又问了一句。",
        "第5章《戊》：老赵转身走了。",
    ]
    timeline = [
        {"chapter": 1, "in_story_time": "第31天", "event": "a"},
        {"chapter": 2, "in_story_time": "第9天", "event": "b"},
    ]
    characters = [{
        "name": "陈默",
        "role": "骑手",
        "motivation": "活下去",
        "first_chapter": 1,
        "arc": "从自保到担责",
    }]
    return outline, timeline, characters


def _snapshot(outline, timeline, characters):
    similarity = [
        issue.to_dict() for issue in find_adjacent_duplicates(
            outline, stopwords=("陈默",))
    ]
    titles = [issue.to_dict() for issue in check_titles(outline)]
    people = [
        issue.to_dict() for issue in check_characters(
            characters, candidates=["老赵"], outline=outline)
    ]
    time_issues = [issue.to_dict() for issue in check_timeline(timeline)]
    normalized, changed = normalize_timeline(timeline)
    return {
        "similarity": similarity,
        "titles": titles,
        "characters": people,
        "timeline": time_issues,
        "normalized": normalized,
        "changed": changed,
    }


def test_core_functions_are_idempotent_and_do_not_mutate_inputs():
    outline, timeline, characters = _inputs()
    outline_before = copy.deepcopy(outline)
    timeline_before = copy.deepcopy(timeline)
    characters_before = copy.deepcopy(characters)

    first = _snapshot(outline, timeline, characters)
    second = _snapshot(outline, timeline, characters)

    assert first == second
    assert outline == outline_before
    assert timeline == timeline_before
    assert characters == characters_before


def test_core_package_has_no_database_or_network_imports():
    package = BACKEND / "app" / "outline_qa"
    forbidden = (
        "from app.db",
        "import app.db",
        "SessionLocal",
        "sqlalchemy",
        "import requests",
        "import httpx",
        "urllib.request",
        "app.llm",
    )
    for path in sorted(package.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"{path.name} 命中禁用依赖：{token}"
