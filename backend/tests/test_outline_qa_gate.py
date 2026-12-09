# -*- coding: utf-8 -*-
"""章纲门禁：pass / warn / block 的确定性判断。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa.gate import STATUS_BLOCK, STATUS_PASS, STATUS_WARN, evaluate_gate  # noqa: E402

TEXTS = [
    "陈默在巷口看见倒计时。",
    "林甜甜擦杯子。",
    "顾长生撑黑伞。",
    "周大勇推私单。",
    "赵小满送空杯。",
    "老钱翻收据本。",
    "老头扫医院门口。",
    "小禾拒绝接伞。",
    "灰伞人收杯。",
    "老太太排队等杯。",
    "小郑补名字。",
    "阿凯接杯清零。",
]


def _outline(titles: list[str], texts: list[str] | None = None) -> list[str]:
    texts = texts or TEXTS
    return [
        f"第{i + 1}章《{title}》：{texts[i % len(texts)]}"
        for i, title in enumerate(titles)
    ]


def _character(**overrides) -> dict:
    data = {
        "name": "陈默",
        "role": "骑手",
        "motivation": "找到接走死期的人",
        "first_chapter": 1,
        "arc": "从自保到担责",
    }
    data.update(overrides)
    return data


def _timeline(n: int) -> list[dict]:
    return [
        {"chapter": i, "in_story_time": f"第{i}天", "event": "推进"}
        for i in range(1, n + 1)
    ]


def test_gate_pass_clean():
    outline = _outline(["一", "二", "三"])
    result = evaluate_gate(outline, _timeline(3), [_character()])
    assert result.status == STATUS_PASS
    assert result.blocking == []
    assert result.checks["semantic"] == "not_run"


def test_gate_blocks_adjacent_same_title():
    outline = _outline(["同名", "同名", "三"])
    result = evaluate_gate(outline, _timeline(3), [_character()])
    assert result.status == STATUS_BLOCK
    assert any("相邻同名" in reason for reason in result.blocking)


def test_gate_blocks_timeline_regression():
    timeline = [
        {"chapter": 1, "in_story_time": "第31天"},
        {"chapter": 2, "in_story_time": "第9天"},
    ]
    result = evaluate_gate(_outline(["一", "二"]), timeline, [_character()])
    assert result.status == STATUS_BLOCK
    assert any("时间线" in reason for reason in result.blocking)


def test_gate_warns_duplicate_title_types():
    titles = ["A", "B", "C", "D", "E", "F", "A", "B", "C", "D", "E", "F"]
    outline = _outline(titles)
    result = evaluate_gate(outline, _timeline(12), [_character()])
    assert result.status == STATUS_WARN
    assert result.blocking == []
    assert any("重复标题" in reason for reason in result.warnings)


def test_gate_blocks_character_medium():
    result = evaluate_gate(
        _outline(["一", "二"]), _timeline(2), [_character(motivation="")])
    assert result.status == STATUS_BLOCK
    assert any("人物" in reason for reason in result.blocking)


def test_gate_blocks_empty_outline():
    result = evaluate_gate([], [], [])
    assert result.status == STATUS_BLOCK
    assert any("为空" in reason for reason in result.blocking)


def test_gate_prefix_mismatch_blocks():
    outline = _outline(["一", "二", "三"])
    result = evaluate_gate(
        outline, _timeline(3), [_character()],
        prefix_outline=["第1章《旧》：旧稿"])
    assert result.status == STATUS_BLOCK
    assert result.checks["chapters"]["prefix_ok"] is False


def test_gate_prefix_match_passes():
    outline = _outline(["一", "二", "三"])
    result = evaluate_gate(
        outline, _timeline(3), [_character()],
        prefix_outline=outline[:2])
    assert result.status == STATUS_PASS
    assert result.checks["chapters"]["prefix_ok"] is True


def test_gate_scan_names_is_opt_in():
    texts = ["老赵说这事不对。", "老赵问钱去哪了。", "老赵走前留了话。"]
    outline = _outline(["一", "二", "三"], texts=texts)
    result_off = evaluate_gate(outline, _timeline(3), [_character()])
    assert result_off.status == STATUS_PASS

    result_on = evaluate_gate(
        outline, _timeline(3), [_character()], scan_names=True)
    assert result_on.status == STATUS_BLOCK
    assert any("人物" in reason for reason in result_on.blocking)
