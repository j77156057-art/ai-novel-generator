# -*- coding: utf-8 -*-
"""自适应叙事 Lens/Pattern：切章、证据、门禁、注册与自进化闭环。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.eval.analyzer import (  # noqa: E402
    Chapter,
    chapters_from_pairs,
    select_key_chapters,
    split_chapters,
)
from app.eval.injection import render_lens_block  # noqa: E402
from app.eval.lens_gate import evaluate_lens  # noqa: E402
from app.eval.lens_discovery import parse_lenses  # noqa: E402
from app.eval.pattern_miner import parse_patterns  # noqa: E402
from app.eval.schemas import (  # noqa: E402
    Evidence,
    NarrativeLens,
    NarrativePattern,
)


def _book_text(chapters: int = 20) -> str:
    parts = []
    for index in range(1, chapters + 1):
        title = "信" if index == 1 else ("雪" if index == 2 else "日常")
        body = "陈白收到一封信，信上写着生日快乐。" + "他想起林婉秋。" * 80
        parts.append(f"第{index}章 {title}\n{body}")
    return "\n".join(parts)


def test_split_chapters_handles_chinese_and_cloud():
    chinese = "第一章 信\n" + "陈白收到一封信。" * 100 + "\n第2章 雪\n" + "下雪了。" * 100
    chapters = split_chapters(chinese)
    assert [item.number for item in chapters] == [1, 2]

    cloud = (
        "Chapter1 山野\n" + "夏天。" * 200
        + "\nChapter2 打劫\n" + "打劫。" * 200
    )
    chapters = split_chapters(cloud)
    assert [item.number for item in chapters] == [1, 2]
    assert chapters[0].title.startswith("Chapter 1 山野")


def test_split_chapters_filters_body_sentences():
    text = (
        "第16章 狭路相逢，逃不掉，躲不过，避不开\n" + "正文。" * 150
        + "\n第一节是必修课，工管三班今天人来的很齐。"
        "学姐依旧坐在讲桌前，维持秩序，统计名册。\n"
        + "第一回合，对面宿舍很来劲，只死了一个就团灭了他们。\n"
        + "正文。" * 150
        + "\n第17章 晚风。\n" + "正文。" * 150
    )
    chapters = split_chapters(text)
    assert [item.number for item in chapters] == [16, 17]
    assert "第一节是必修课" in chapters[0].text


def test_select_key_chapters_prefers_signals_and_edges():
    chapters = split_chapters(_book_text(20))
    keys = select_key_chapters(chapters, limit=6)
    numbers = {item.number for item in keys}
    assert 1 in numbers
    assert 2 in numbers
    assert 20 in numbers


def test_parse_patterns_drops_hallucinated_evidence():
    chapter = Chapter(1, "信", "陈白收到一封信，信上写着生日快乐。", {})
    raw = {"patterns": [
        {
            "name": "信件伏笔",
            "function": "用旧信埋旧事",
            "evidence": ["陈白收到一封信，信上写着生日快乐"],
        },
        {
            "name": "假模式",
            "function": "不存在的证据",
            "evidence": ["这句话不在原文里"],
        },
    ]}
    patterns = parse_patterns(raw, chapter=chapter)
    assert [item.name for item in patterns] == ["信件伏笔"]


def test_gate_rejects_redundant_lens():
    existing = [NarrativeLens(
        name="信息不对称",
        meta_level="information",
        question="谁不知道信？",
        signals=["信", "秘密"],
        status="active",
        win_rate=1.0,
        coverage=1.0,
    )]
    candidate = NarrativeLens(
        name="信息不对称性",
        meta_level="information",
        question="谁不知道信？",
        signals=["信", "秘密"],
        win_rate=0.8,
        coverage=0.5,
    )
    result = evaluate_lens(candidate, existing)
    assert not result["ok"]
    assert any("冗余" in reason for reason in result["reasons"])


def test_gate_allows_updating_same_lens():
    existing = [NarrativeLens(
        name="信息不对称",
        meta_level="information",
        question="谁不知道信？",
        signals=["信", "秘密"],
        status="active",
        win_rate=0.7,
        coverage=0.5,
    )]
    candidate = NarrativeLens(
        name="信息不对称",
        meta_level="information",
        question="谁不知道信？",
        signals=["信", "秘密"],
        win_rate=0.8,
        coverage=0.5,
    )
    result = evaluate_lens(candidate, existing)
    assert result["ok"]


def test_parse_lenses_uses_cited_pattern_evidence():
    patterns = [
        NarrativePattern(
            name="信件伏笔", function="用旧信埋旧事",
            evidence=[Evidence(1, "陈白收到一封信，信上写着生日快乐")]),
        NarrativePattern(
            name="雪夜双线", function="两条线在雪夜交汇",
            evidence=[Evidence(5, "雪落在两个人身上，谁也没有先开口")]),
    ]
    raw = {"lenses": [
        {
            "name": "只引信件",
            "meta_level": "information",
            "question": "谁知道信里写了什么？",
            "signals": ["信", "秘密"],
            "patterns": ["信件伏笔"],
        },
        {
            "name": "引用不存在的模式",
            "meta_level": "emotion",
            "question": "谁更难过了？",
            "signals": ["难过"],
            "patterns": ["不存在的模式"],
        },
    ]}
    lenses = parse_lenses(raw, patterns=patterns, key_chapter_count=10)
    assert [item.name for item in lenses] == ["只引信件"]
    assert lenses[0].evidence[0].chapter == 1
    assert lenses[0].coverage == 0.1


def test_chapters_from_pairs_skips_empty():
    chapters = chapters_from_pairs([(1, "正文" * 100), (2, "   ")])
    assert [item.number for item in chapters] == [1]
    assert chapters[0].title == "第1章"


def test_render_lens_block_filters_rejected_and_limits():
    payload = {
        "lenses": [
            {
                "name": "镜头A",
                "meta_level": "information",
                "question": "谁不知道信？",
                "signals": ["信", "秘密"],
                "status": "active",
                "win_rate": 0.8,
            },
            {
                "name": "镜头B",
                "meta_level": "emotion",
                "question": "谁更难过了？",
                "signals": ["哭"],
                "status": "rejected",
                "win_rate": 0.2,
            },
        ],
        "patterns": [{"name": "信件伏笔", "function": "用旧信埋旧事"}],
    }
    text = render_lens_block(payload, max_lenses=1, max_patterns=1)
    assert "镜头A" in text
    assert "镜头B" not in text
    assert "信件伏笔" in text
    assert render_lens_block(None) == ""
