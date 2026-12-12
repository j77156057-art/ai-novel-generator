# -*- coding: utf-8 -*-
"""全书剧情预算 / 弧线计划：密度折算、结构校验、降级与大纲接入。"""
from __future__ import annotations

import json
import pathlib
import re
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents.author import generate_full_outline  # noqa: E402
from app.agents.story_budget import (  # noqa: E402
    build_story_budget,
    measure_story_map,
    render_budget_block,
)
from app.agents.story_plan import (  # noqa: E402
    ensure_story_plan,
    generate_story_plan,
    render_story_plan_block,
    suggested_arc_ranges,
    validate_skeleton,
)


class _DB:
    def commit(self):
        pass


def _project(**kwargs):
    base = dict(
        outline=[],
        plot_bible={},
        title="测试长篇",
        genre="都市",
        premise="一个普通人被卷进长线阴谋",
        target_length=600_000,
        generation_length=3000,
        reference_novel_ids=[],
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _story_map(
    chapters: int = 150,
    *,
    scenes_per_chapter: int = 6,
    peaks: tuple[int, ...] = (10, 20, 30, 60, 70, 80, 120, 130, 140),
    motifs: int = 4,
) -> dict:
    return {
        "chapters": [{"chapter_no": index} for index in range(1, chapters + 1)],
        "scenes": [
            {"chapter_no": index}
            for index in range(1, chapters + 1)
            for _ in range(scenes_per_chapter)
        ],
        "beats": [
            {
                "chapter_no": index,
                "beat": "情绪峰" if index in peaks else "推进",
            }
            for index in range(1, chapters + 1)
        ],
        "motifs": [{"term": f"母题{index}"} for index in range(motifs)],
    }


def _skeleton(
    chapters: int,
    arcs: int,
    *,
    gap_at: int | None = None,
    peaks_per_arc: int = 6,
) -> dict:
    ranges = suggested_arc_ranges(chapters, arcs)
    rows = []
    for index, (start, end) in enumerate(ranges, start=1):
        if gap_at == index:
            start += 1  # 故意留 1 章空档，验证自动补齐
        length = end - start + 1
        peaks = sorted({
            start + round(length * step / (peaks_per_arc + 1))
            for step in range(1, peaks_per_arc + 1)
        })
        rows.append({
            "start": start,
            "end": end,
            "title": f"第{index}弧",
            "goal": f"解决第{index}个阶段问题",
            "obstacle": f"第{index}个对手阻挡",
            "turn": f"第{index}次身份反转",
            "payoff": f"第{index}个阶段结果落地",
            "peaks": peaks,
        })
    return {
        "logline": "主角沿一条长线追查真相",
        "acts": [
            {"name": "第一幕", "start": 1, "end": chapters // 2, "goal": "", "turn": ""},
            {
                "name": "第二幕", "start": chapters // 2 + 1, "end": chapters,
                "goal": "", "turn": "",
            },
        ],
        "arcs": rows,
        "material_ledger": [
            {
                "name": f"线索{index}",
                "introduced": 1 + index * 5,
                "escalated": 20 + index * 5,
                "paid_off": min(chapters, 60 + index * 10),
                "note": "",
            }
            for index in range(15)
        ],
        "motif_ledger": [
            {"term": f"意象{index}", "setup": [1 + index, 40 + index],
             "payoff": [min(chapters, 120 + index)]}
            for index in range(8)
        ],
    }


def _units_payload(user: str, chapters_per_unit: int) -> dict:
    matched = re.search(
        r"要拆解的弧线：\n(\[.*?\])\n\n硬要求", user, flags=re.S)
    assert matched, user[:300]
    arcs = json.loads(matched.group(1))
    rows = []
    for arc in arcs:
        start, end = int(arc["start"]), int(arc["end"])
        items = []
        cursor = start
        index = 0
        while cursor <= end:
            index += 1
            unit_end = min(end, cursor + chapters_per_unit - 1)
            items.append({
                "start": cursor,
                "end": unit_end,
                "goal": f"单元{index}目标",
                "conflict": f"单元{index}冲突",
                "turn": f"单元{index}转折",
                "result": f"单元{index}交付状态变化",
            })
            cursor = unit_end + 1
        rows.append({"arc_start": start, "items": items})
    return {"units": rows}


class _PlanProvider:
    """只处理骨架/单元两步；其他提示词直接报错，避免误判。"""

    def __init__(self, chapters: int, arcs: int, *, bad_units: bool = False):
        self.chapters = chapters
        self.arcs = arcs
        self.bad_units = bad_units
        self.skeleton_calls = 0
        self.unit_calls = 0
        self.last_usage = {
            "prompt_tokens": 10,
            "completion_tokens": 20,
            "total_tokens": 30,
        }

    def chat(self, system, user, **kwargs):
        if "【第一步：全书骨架】" in user:
            self.skeleton_calls += 1
            return json.dumps(
                _skeleton(self.chapters, self.arcs), ensure_ascii=False)
        if "【第二步：剧情单元】" in user:
            self.unit_calls += 1
            if self.bad_units:
                return json.dumps({"units": []}, ensure_ascii=False)
            return json.dumps(
                _units_payload(user, 10), ensure_ascii=False)
        raise AssertionError(f"未预期的提示词：{user[:120]}")


def test_measure_story_map_density():
    metrics = measure_story_map(_story_map())
    assert metrics["chapters"] == 150
    assert metrics["arcs"] == 3
    assert metrics["chapters_per_arc"] == 50.0
    assert metrics["scenes_per_chapter"] == 6.0
    assert metrics["peaks_per_100"] == 6.0
    assert metrics["chapters_per_motif"] == 37.5


def test_measure_story_map_ignores_short_books():
    assert measure_story_map(_story_map(chapters=10)) is None


def test_budget_for_thousand_chapters_uses_default_density():
    budget = build_story_budget(None, _project(), 1000)
    assert budget["source"] == "default"
    assert budget["arcs"] == 19
    assert budget["peaks"] == 110
    assert budget["scenes"] == 5500
    assert budget["motifs"] == 26
    assert budget["plot_units"] == 95
    assert budget["chapters_per_arc"] == 53
    assert budget["chapters_per_unit"] == 11


def test_budget_uses_reference_density():
    metrics = measure_story_map(_story_map())
    budget = build_story_budget(
        None, _project(), 1000, references=[metrics])
    assert budget["source"] == "reference"
    assert budget["arcs"] == 20
    assert budget["scenes"] == 6000
    assert budget["peaks"] == 60
    assert budget["motifs"] == 27
    assert budget["plot_units"] == 100
    text = render_budget_block(budget)
    assert "20 条弧线" in text
    assert "不得把同一目标拆到多个单元反复拖延" in text


def test_validate_skeleton_repairs_gap_and_fills_peaks():
    budget = build_story_budget(None, _project(), 1000)
    plan, reasons, _warnings = validate_skeleton(
        _skeleton(1000, 19, gap_at=2), budget, chapters=1000)
    assert reasons == []
    assert plan["arcs"][0]["start"] == 1
    assert plan["arcs"][-1]["end"] == 1000
    for previous, current in zip(plan["arcs"], plan["arcs"][1:]):
        assert current["start"] == previous["end"] + 1
    assert all(arc["peaks"] for arc in plan["arcs"])


def test_validate_skeleton_rejects_wrong_arc_count():
    budget = build_story_budget(None, _project(), 1000)
    plan, reasons, _warnings = validate_skeleton(
        _skeleton(1000, 5), budget, chapters=1000)
    assert plan["arcs"]
    assert any("弧线 5 条" in reason for reason in reasons)


def test_generate_story_plan_builds_units():
    budget = build_story_budget(None, _project(), 200)
    provider = _PlanProvider(200, budget["arcs"])
    result = generate_story_plan(_project(), provider, budget)
    assert result["status"] == "generated"
    plan = result["plan"]
    assert len(plan["arcs"]) == budget["arcs"]
    assert plan["units_complete"] is True
    assert all(len(arc["units"]) >= 2 for arc in plan["arcs"])
    assert provider.skeleton_calls == 1
    assert provider.unit_calls == 1
    text = render_story_plan_block(plan, 116)
    assert "第 3/4 弧" in text
    assert "单元结果" in text
    assert "不得把本单元目标拖到下一单元" in text


def test_generate_story_plan_degrades_when_units_fail():
    budget = build_story_budget(None, _project(), 200)
    provider = _PlanProvider(200, budget["arcs"], bad_units=True)
    result = generate_story_plan(
        _project(), provider, budget, max_retries=0)
    assert result["status"] == "generated"
    assert result["plan"]["units_complete"] is False
    assert result["plan"]["warnings"]


def test_ensure_story_plan_reuses_matching_plan():
    project = _project(plot_bible={
        "story_plan": {"target_chapters": 200, "arcs": [{"start": 1, "end": 200}]}
    })

    class _Boom:
        def chat(self, *args, **kwargs):
            raise AssertionError("不应调用模型")

    result = ensure_story_plan(None, project, _Boom(), 200)
    assert result["status"] == "reused"
    assert result["plan"]["target_chapters"] == 200


def test_long_book_generates_and_persists_story_plan(monkeypatch):
    """200 章默认走弧线化；计划写进 plot_bible 并传给分块生成器。"""
    import app.agents.outline_state_generator as generator

    captured: dict = {}

    def fake_state_first(project, provider, **kwargs):
        captured.update(kwargs)
        events = [
            {
                "chapter": chapter,
                "title": f"章{chapter}",
                "summary": f"第{chapter}章事件推进，关系与真相同时变化。",
                "states": ["goal", "relationship"],
                "in_story_time": "",
            }
            for chapter in range(kwargs["start"], kwargs["end"] + 1)
        ]
        return {
            "status": "generated",
            "events": events,
            "timeline": [],
            "blocks": 20,
            "calls": 40,
            "characters": [{"name": "甲", "role": "主角"}],
            "logline": "主线",
            "block_reports": [],
            "arc_coverage": {"ok": True, "issues": []},
            "prompt_tokens": 1,
            "completion_tokens": 2,
            "total_tokens": 3,
        }

    monkeypatch.setattr(
        generator, "generate_state_first_outline", fake_state_first)
    provider = _PlanProvider(200, 4)
    project = _project()

    result = generate_full_outline(
        _DB(), project, provider, chapters=200, force=True)

    assert result["status"] == "generated"
    assert result["story_status"] == "generated"
    assert captured["story_plan"]["target_chapters"] == 200
    assert len(captured["story_plan"]["arcs"]) == 4
    assert captured["story_budget"]["arcs"] == 4
    assert project.plot_bible["story_plan"]["target_chapters"] == 200
    assert project.plot_bible["story_budget"]["arcs"] == 4
    assert len(project.outline) == 200
