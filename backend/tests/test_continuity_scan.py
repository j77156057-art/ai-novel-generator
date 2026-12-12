# -*- coding: utf-8 -*-
"""连续性确定性扫描：时间线、人物、物件、规则。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa.continuity_scan import (  # noqa: E402
    classify_semantic_issues,
    scan_character_roles,
    scan_objects,
    scan_rules,
    scan_timeline,
)


def _outline(*summaries):
    return [
        f"第{index}章《第{index}章》：{text}"
        for index, text in enumerate(summaries, start=1)
    ]


def test_timeline_monotonic_no_issue():
    outline = _outline(
        "第1天清晨，陈默到店。",
        "第2天午后，陈默去站点。",
        "第2天傍晚，周大勇来电话。",
        "第3天，陈默查账。",
    )
    report = scan_timeline(outline, 1, 4)
    assert report["issues"] == []
    assert len(report["anchors"]) == 4


def test_timeline_backwards_issue():
    outline = _outline(
        "第3天清晨，陈默到店。",
        "第2天午后，陈默去站点。",
    )
    report = scan_timeline(outline, 1, 2)
    assert report["issues"]
    assert report["issues"][0]["chapter"] == 2


def test_timeline_flashback_skipped():
    outline = _outline(
        "第3天清晨，陈默到店。",
        "第2天午后，回忆里陈默去站点。",
    )
    assert scan_timeline(outline, 1, 2)["issues"] == []


def test_character_role_conflict():
    outline = _outline(
        "陈默到店，周大勇在群里发单。",
        "周大勇把加盟商周大勇、老钱约到城南店。",
    )
    characters = [
        {"name": "周大勇", "role": "跑单群主/骑手"},
        {"name": "老钱", "role": "店主"},
    ]
    report = scan_character_roles(outline, characters, 1, 2)
    assert report["issues"]
    assert report["issues"][0]["chapter"] == 2


def test_object_first_appearance():
    outline = _outline(
        "陈默在店里算账。",
        "林甜甜递来一杯奶茶。",
        "柜台角落多出一只没有寄件人的无主杯。",
    )
    report = scan_objects(outline, 1, 3)
    assert report["issues"]
    assert report["issues"][0]["chapter"] == 3


def test_rule_blackout_receipt():
    outline = _outline(
        "停电夜，机器打不出小票。",
        "陈默去站点找周大勇。",
        "停电后补印的小票被人送到店里。",
    )
    report = scan_rules(outline, 1, 3)
    assert report["issues"]
    assert report["issues"][0]["chapter"] == 3


def test_classify_semantic_timeline_false_positive():
    outline = _outline(
        "第1天清晨，陈默到店。",
        "第2天午后，陈默去站点。",
        "第3天，陈默查账。",
    )
    issues = [{
        "chapter": 2,
        "type": "timeline",
        "severity": "high",
        "reason": "第3天与第1天锚点冲突",
    }]
    report = classify_semantic_issues(issues, outline, 1, 3)
    assert report["false_positive"]
    assert report["true_issues"] == []
