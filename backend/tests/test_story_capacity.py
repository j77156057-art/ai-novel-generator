# -*- coding: utf-8 -*-
"""故事容量审计：目标章数是否超过材料承载量。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents.story_capacity import (  # noqa: E402
    audit_story_capacity,
    classify_engine,
    should_block_capacity,
)


def _arc(index: int, text: str) -> dict:
    start = (index - 1) * 50 + 1
    return {
        "start": start,
        "end": start + 49,
        "title": f"第{index}弧",
        "goal": text,
        "obstacle": "",
        "turn": "",
        "payoff": "",
    }


def _plan(arcs: list[dict], logline: str = "") -> dict:
    return {"logline": logline, "arcs": arcs}


def test_single_engine_plan_is_over_capacity():
    arcs = [
        _arc(i, "灰伞人转嫁链总部反扑，余党复活首领")
        for i in range(1, 21)
    ]
    report = audit_story_capacity(_plan(arcs), 1000)
    assert report["level"] == "over"
    assert report["distinct_engines"] == 1
    assert report["capacity_high"] == 80
    assert report["recommended_chapters"] == 100
    assert report["needed_engines"] == 12
    assert any("单一引擎过重" in risk for risk in report["risks"])
    assert any("缩到约 100 章" in item for item in report["suggestions"])


def test_diverse_plan_is_ok_and_tight():
    texts = [
        "送行单客户遗愿",
        "林甜甜信任答应",
        "秘密真相地图",
        "倒计时替死归零",
        "灰伞转嫁总部",
        "墙守店底账",
        "持伞守店人升级",
        "跑单群分店网络",
    ]
    arcs = [_arc(i + 1, texts[i % len(texts)]) for i in range(20)]
    ok = audit_story_capacity(_plan(arcs), 500)
    assert ok["level"] == "ok"
    assert ok["distinct_engines"] == 8
    assert ok["capacity_high"] == 640
    assert ok["needed_engines"] == 0

    tight = audit_story_capacity(_plan(arcs), 700)
    assert tight["level"] == "tight"

    over = audit_story_capacity(_plan(arcs), 900)
    assert over["level"] == "over"
    assert over["needed_engines"] == 4


def test_logline_only_covers_first_arc():
    arcs = [
        _arc(1, "七天倒计时替死，陈默要救林甜甜"),
        _arc(2, "灰伞转嫁总部反扑"),
        _arc(3, "墙守店底账考核"),
        _arc(4, "分店网络跑单群"),
        _arc(5, "秘密真相地图"),
    ]
    report = audit_story_capacity(
        _plan(arcs, "陈默只剩七天，必须找到替他接死期的人"), 250,
    )
    assert report["logline_arcs"] == [1]
    assert any("前提型 logline" in risk for risk in report["risks"])
    assert any("系列承诺" in item for item in report["suggestions"])


def test_classify_engine_prefers_specific_engine():
    assert classify_engine("灰伞人用转嫁链反扑总部")[0] == "faction"
    assert classify_engine("陈默接了一单送行，客户留下遗愿")[0] == "case"
    assert classify_engine("林甜甜选择信任陈默，答应帮忙")[0] == "relationship"


def test_declared_engine_overrides_keyword_guess():
    arcs = [
        {"start": 1, "end": 50, "title": "跨城", "goal": "另一座城",
         "engine": "city"},
        {"start": 51, "end": 100, "title": "议会", "goal": "投票",
         "engine": "politics"},
        {"start": 101, "end": 150, "title": "感情", "goal": "表白",
         "engine": "romance"},
        {"start": 151, "end": 200, "title": "案件", "goal": "送行单",
         "engine": "case"},
    ]
    report = audit_story_capacity({"arcs": arcs}, 200)
    assert report["engine_counts"] == {
        "city": 1, "politics": 1, "romance": 1, "case": 1,
    }
    assert not any("声明引擎" in risk for risk in report["risks"])


def test_declared_engine_without_keywords_is_flagged():
    arcs = [
        {"start": 1, "end": 50, "title": "感情", "goal": "灰伞转嫁总部",
         "engine": "romance"},
    ]
    report = audit_story_capacity({"arcs": arcs}, 100)
    assert any("声明引擎" in risk for risk in report["risks"])


def test_empty_plan_is_unknown():
    report = audit_story_capacity({"arcs": []}, 1000)
    assert report["level"] == "unknown"
    assert report["capacity_high"] == 0


def test_should_block_only_for_extreme_overload():
    assert should_block_capacity(
        {"level": "over", "capacity_high": 400, "target_chapters": 1000},
        1000,
    )
    # 1.5 倍是 over，但没到 2 倍，只警告不硬拦。
    assert not should_block_capacity(
        {"level": "over", "capacity_high": 400, "target_chapters": 600},
        600,
    )
    # 短篇不硬拦。
    assert not should_block_capacity(
        {"level": "over", "capacity_high": 80, "target_chapters": 400},
        400,
    )
