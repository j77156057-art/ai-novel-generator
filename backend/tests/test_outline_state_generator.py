# -*- coding: utf-8 -*-
"""状态先行大纲生成器：分块、重写、阻断与写库衔接。"""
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
from app.agents.outline_state_generator import (  # noqa: E402
    _characters_in,
    _engine_coverage_reason,
    _summary_structure_reasons,
    generate_state_first_outline,
)
from app.plot_state import audit_chapters  # noqa: E402


class _DB:
    def commit(self):
        pass


def _project(outline=None):
    return SimpleNamespace(
        outline=outline or [],
        plot_bible={},
        title="测试书",
        genre="都市",
        premise="测试设定",
        target_length=3000,
        generation_length=1000,
    )


def _range_from(prompt: str) -> tuple[int, int]:
    matched = re.search(r"第 (\d+) 章到第 (\d+) 章", prompt)
    assert matched, prompt[:300]
    return int(matched.group(1)), int(matched.group(2))


class _StateProvider:
    """按提示词区分「状态规划」与「摘要」两步。"""

    def __init__(
        self, *,
        fail_summary_times: int = 0,
        forbidden: bool = False,
        plan_power: bool = False,
        bad_chapter: int | None = None,
        fail_repair: bool = False,
        plan_single_core: bool = False,
        omit_power: bool = False,
    ):
        self.fail_summary_times = fail_summary_times
        self.forbidden = forbidden
        self.plan_power = plan_power
        self.bad_chapter = bad_chapter
        self.fail_repair = fail_repair
        self.plan_single_core = plan_single_core
        self.omit_power = omit_power
        self.plan_calls = 0
        self.summary_calls = 0
        self.repair_calls = 0
        self.last_plans: list[dict] = []
        self.last_usage = {
            "prompt_tokens": 10,
            "completion_tokens": 20,
            "total_tokens": 30,
        }

    def _good_summary(self, chapter: int) -> str:
        summary = (
            f"陈默决定去查第{chapter}件事，林甜甜拦住他，"
            "说店里的杯又出了问题。他发现自己手里的收据本多了一行名字，"
            "关系因此紧张起来；没想到城东灰伞早一步动了手，"
            "他只能先护住林甜甜，再回头找线索。"
            "他先把杯放回原处，又去后厨翻出旧收据，"
            "确认名字不是自己写上去的。林甜甜问他打算怎么办，"
            "他说先把今晚撑过去，再去找城东灰伞要个说法。"
        )
        if self.forbidden:
            summary += "他在柜子后面看见打印机。"
        if not self.omit_power:
            summary += "他握紧伞柄，感觉伞认主更深了一层。"
        return summary

    def _repair_summary(self, chapter: int) -> str:
        """修复稿始终补上力量线，模拟平台自动补齐。"""
        summary = self._good_summary(chapter)
        if self.omit_power:
            summary += "他握紧伞柄，感觉伞认主更深了一层。"
        return summary

    def chat(self, system, user, **kwargs):
        if "【单章修复】" in user:
            self.repair_calls += 1
            matched = re.search(r'"chapter":\s*(\d+)', user)
            chapter = (
                int(matched.group(1)) if matched
                else self.last_plans[0]["chapter"]
            )
            plan = next(
                (item for item in self.last_plans
                 if item["chapter"] == chapter),
                self.last_plans[0],
            )
            return json.dumps({
                "chapter": chapter,
                "title": plan["title"],
                "summary": (
                    "太短。" if self.fail_repair
                    else self._repair_summary(chapter)
                ),
            }, ensure_ascii=False)
        if "【第一步：状态规划】" in user:
            self.plan_calls += 1
            start, end = _range_from(user)
            states = ["goal", "relationship", "knowledge", "reversal"]
            if self.plan_single_core:
                states = ["goal", "resource"]
            if self.plan_power:
                states.append("power")
            self.last_plans = [
                {
                    "chapter": chapter,
                    "title": f"测试{chapter}",
                    "states": list(states),
                    "beats": ["目标", "阻碍", "转折"],
                    "in_story_time": f"第{chapter}天",
                }
                for chapter in range(start, end + 1)
            ]
            return json.dumps({
                "plans": self.last_plans,
                "logline": "测试主线",
                "characters": [
                    {"name": "陈默", "role": "主角", "goal": "活下去"},
                    {"name": "林甜甜", "role": "店主", "goal": "守住店"},
                ],
            }, ensure_ascii=False)

        self.summary_calls += 1
        if self.summary_calls <= self.fail_summary_times:
            events = [
                {
                    "chapter": plan["chapter"],
                    "title": plan["title"],
                    "summary": "太短。",
                }
                for plan in self.last_plans
            ]
        else:
            events = []
            for plan in self.last_plans:
                if plan["chapter"] == self.bad_chapter:
                    summary = "陈默发现了一条线索。"
                else:
                    summary = self._good_summary(plan["chapter"])
                events.append({
                    "chapter": plan["chapter"],
                    "title": plan["title"],
                    "summary": summary,
                })
        return json.dumps({"events": events}, ensure_ascii=False)


def test_state_first_generates_ten_chapter_block():
    provider = _StateProvider()
    result = generate_state_first_outline(
        _project(), provider, chapters=10, start=1, end=10)

    assert result["status"] == "generated"
    assert len(result["events"]) == 10
    assert result["blocks"] == 1
    assert result["calls"] == 2
    assert result["block_reports"][0]["ok"] is True
    assert result["plot_state"]["core_pct"] == 100.0
    assert result["plot_state"]["procedural_pct"] == 0.0
    assert result["characters"][0]["name"] == "陈默"


def test_state_first_generates_full_volume_of_ten_blocks():
    provider = _StateProvider()
    result = generate_state_first_outline(
        _project(), provider, chapters=300, start=201, end=300)

    assert result["status"] == "generated"
    assert len(result["events"]) == 100
    assert result["blocks"] == 10
    assert len(result["block_reports"]) == 10
    assert all(block["ok"] for block in result["block_reports"])
    assert result["plot_state"]["total"] == 100
    assert result["plot_state"]["core_pct"] == 100.0
    assert result["plot_state"]["procedural_pct"] == 0.0


def test_state_first_allows_plan_mismatch_when_actual_core_enough():
    provider = _StateProvider(plan_power=True)
    result = generate_state_first_outline(
        _project(), provider, chapters=10, start=1, end=10)

    assert result["status"] == "generated"
    assert len(result["events"]) == 10
    assert result["plot_state"]["core_pct"] == 100.0


def test_state_first_allows_single_core_plan():
    provider = _StateProvider(plan_single_core=True)
    result = generate_state_first_outline(
        _project(), provider, chapters=10, start=1, end=10)

    assert result["status"] == "generated"
    assert len(result["events"]) == 10
    assert result["plot_state"]["core_pct"] == 100.0


def test_state_first_repairs_single_chapter():
    provider = _StateProvider(bad_chapter=1)
    result = generate_state_first_outline(
        _project(), provider, chapters=10, start=1, end=10,
        max_retries=0)

    assert result["status"] == "generated"
    assert result["repaired_chapters"] == [1]
    assert provider.repair_calls == 1
    assert all(
        len(event["summary"]) >= 150 for event in result["events"]
    )


def test_character_mentions_count_people_not_aliases():
    cast = [
        {"name": "林小真", "aliases": ["小真", "师父"]},
        {"name": "林师父", "aliases": ["老林"]},
        {"name": "赵三", "aliases": ["师父"]},
    ]
    assert _characters_in("林小真和小真说的是同一个人。", cast) == {"林小真"}
    assert _characters_in("林师父开了门。", cast) == {"林师父"}
    assert _characters_in("师父开了门。", cast) == set()
    assert _characters_in("小真和老林开了门。", cast) == {"林小真", "林师父"}


def test_fixed_cast_allows_solo_only_before_other_cast_debuts():
    summary = _StateProvider()._good_summary(1).replace("林甜甜", "那位店主")
    cast = [{"name": "陈默", "debut": 1}, {"name": "林甜甜", "debut": 2}]
    assert _summary_structure_reasons(
        summary, chapter=1, characters=cast, forbidden_terms=None, fixed_cast=True) == []
    assert any("少于 2 名" in reason for reason in _summary_structure_reasons(
        summary, chapter=2, characters=cast, forbidden_terms=None, fixed_cast=True))


def test_fixed_cast_repairs_identity_without_replacing_locked_names():
    class Provider(_StateProvider):
        def _good_summary(self, chapter: int) -> str:
            summary = super()._good_summary(chapter)
            return summary.replace("林甜甜", "那位店主") if chapter == 2 else summary

        def _repair_summary(self, chapter: int) -> str:
            return _StateProvider._good_summary(self, chapter)

    provider = Provider()
    cast = [{"name": "陈默", "debut": 1},
            {"name": "林甜甜（店主）", "aliases": ["林甜甜"], "debut": 1}]
    result = generate_state_first_outline(
        _project(), provider, chapters=10, max_retries=0, characters=cast, fixed_cast=True)
    assert result["status"] == "generated"
    assert result["characters"] == cast
    assert result["repaired_chapters"] == [2]
    assert provider.repair_calls == 1
    assert "林甜甜" in result["events"][1]["summary"]


def test_state_first_repairs_quality_target_gap():
    provider = _StateProvider(omit_power=True)
    result = generate_state_first_outline(
        _project(), provider, chapters=10, start=1, end=10,
        max_retries=0)

    assert result["status"] == "generated"
    assert result["quality_targets"]["power"] == 2
    assert result["repaired_chapters"]
    report = audit_chapters(
        [event["summary"] for event in result["events"]],
        start_chapter=1,
    )
    power_count = sum(
        1 for item in report.chapters if "power" in item.categories)
    assert power_count >= 2


def test_state_first_blocks_quality_target_gap():
    provider = _StateProvider(omit_power=True, fail_repair=True)
    result = generate_state_first_outline(
        _project(), provider, chapters=10, start=1, end=10,
        max_retries=0)

    assert result["status"] == "blocked"
    assert "质量目标" in result["reason"]
    assert any(
        "质量目标" in reason
        for reason in result["failed_block"]["reasons"]
    )


def test_state_first_retries_short_summaries():
    provider = _StateProvider(fail_summary_times=1)
    result = generate_state_first_outline(
        _project(), provider, chapters=10, start=1, end=10,
        max_retries=1)

    assert result["status"] == "generated"
    assert provider.plan_calls == 1
    assert provider.summary_calls == 2
    assert result["calls"] == 3


def test_state_first_blocks_after_retry_budget():
    provider = _StateProvider(fail_summary_times=99, fail_repair=True)
    result = generate_state_first_outline(
        _project(), provider, chapters=10, start=1, end=10,
        max_retries=1)

    assert result["status"] == "blocked"
    assert result["events"] == []
    assert result["failed_block"]["stage"] == "summary"
    assert any("summary" in reason for reason in result["failed_block"]["reasons"])


def test_state_first_blocks_forbidden_terms():
    provider = _StateProvider(forbidden=True)
    result = generate_state_first_outline(
        _project(), provider, chapters=10, start=1, end=10,
        max_retries=0, forbidden_terms=["打印机"])

    assert result["status"] == "blocked"
    assert "禁写词" in result["reason"]


def test_generate_full_outline_state_first_persists():
    project = _project()
    result = generate_full_outline(
        _DB(), project, _StateProvider(),
        chapters=10, force=True, state_first=True)

    assert result["status"] == "generated"
    assert result["state_first"] is True
    assert len(project.outline) == 10
    assert project.outline[0].startswith("第1章《测试1》")
    agent = project.plot_bible["outline_agent"]
    assert agent["generator"] == "state_first"
    assert len(agent["events"]) == 10
    assert len(agent["timeline"]) == 10
    assert agent["plot_state"]["core_pct"] == 100.0


def test_generate_full_outline_state_first_keeps_prefix():
    old = ["第1章《旧一》：旧稿"]
    project = _project(outline=list(old))
    result = generate_full_outline(
        _DB(), project, _StateProvider(),
        chapters=10, keep_existing=True, state_first=True)

    assert result["status"] == "generated"
    assert result["kept"] == 1
    assert project.outline[0] == old[0]
    assert len(project.outline) == 10
    assert project.outline[1].startswith("第2章《测试2》")


def test_generate_full_outline_state_first_replaces_range():
    old = [f"第{i}章《旧{i}》：旧稿{i}" for i in range(1, 6)]
    project = _project(outline=list(old))
    result = generate_full_outline(
        _DB(), project, _StateProvider(),
        chapters=5, state_first=True,
        replace_start=3, replace_end=4)

    assert result["status"] == "generated"
    assert result["replace_range"] == [3, 4]
    assert result["chapters"] == 5
    assert result["events"] == 2
    assert project.outline[0] == old[0]
    assert project.outline[1] == old[1]
    assert project.outline[2].startswith("第3章《测试3》")
    assert project.outline[3].startswith("第4章《测试4》")
    assert project.outline[4] == old[4]
    agent = project.plot_bible["outline_agent"]
    assert agent["generator"] == "state_first_range"
    assert agent["replaced_range"] == [3, 4]


def test_range_requires_state_first():
    old = [f"第{i}章《旧{i}》：旧稿{i}" for i in range(1, 4)]
    project = _project(outline=list(old))
    result = generate_full_outline(
        _DB(), project, _StateProvider(),
        chapters=3, replace_start=2, replace_end=2)

    assert result["status"] == "blocked"
    assert "state_first" in result["reason"]
    assert project.outline == old


def test_range_failure_keeps_outline():
    old = [f"第{i}章《旧{i}》：旧稿{i}" for i in range(1, 6)]
    project = _project(outline=list(old))
    result = generate_full_outline(
        _DB(), project, _StateProvider(
            fail_summary_times=99, fail_repair=True),
        chapters=5, state_first=True,
        replace_start=3, replace_end=4, max_retries=0)

    assert result["status"] == "blocked"
    assert project.outline == old


def test_state_first_aligns_blocks_when_start_not_on_boundary():
    """区间从 35 开始时，生成块必须与复检块同为 35-44 / 45-50。

    旧实现会切成 35-40 + 41-50，复检按 35-44 统计，跨块区间会漏检。
    """
    provider = _StateProvider()
    result = generate_state_first_outline(
        _project(), provider, chapters=50, start=35, end=50)

    assert result["status"] == "generated"
    assert result["blocks"] == 2
    assert result["block_reports"][0]["start"] == 35
    assert result["block_reports"][0]["end"] == 44
    assert result["block_reports"][1]["start"] == 45
    assert result["block_reports"][1]["end"] == 50


def test_targets_for_chapter_uses_arc_quality_targets():
    from app.agents.outline_state_generator import _targets_for_chapter

    plan = {
        "arcs": [
            {"start": 101, "end": 150, "quality_targets": {"power": 0}},
        ]
    }
    base = {"power": 2, "reversal": 3}

    assert _targets_for_chapter(plan, base, 131)["power"] == 0
    assert _targets_for_chapter(plan, base, 200)["power"] == 2


def test_engine_coverage_requires_four_tenths():
    low = (
        [{"summary": "陈默跨城去邻市谈判"} for _ in range(3)]
        + [{"summary": "陈默和林甜甜在店里说话"} for _ in range(7)]
    )
    reason = _engine_coverage_reason(low, "city")
    assert "只覆盖 3/10" in reason
    assert "跨城" in reason

    ok = (
        [{"summary": "陈默跨城去邻市谈判"} for _ in range(4)]
        + [{"summary": "陈默和林甜甜在店里说话"} for _ in range(6)]
    )
    assert _engine_coverage_reason(ok, "city") == ""


def test_engine_coverage_counts_romance_pair():
    events = (
        [{"summary": "陈默担心林甜甜，陪她守到天亮"} for _ in range(4)]
        + [{"summary": "陈默去站点查账"} for _ in range(6)]
    )
    assert _engine_coverage_reason(events, "romance") == ""

    lonely = (
        [{"summary": "陈默担心林甜甜，陪她守到天亮"} for _ in range(2)]
        + [{"summary": "陈默去站点查账"} for _ in range(8)]
    )
    assert "只覆盖 2/10" in _engine_coverage_reason(lonely, "romance")


def test_engine_coverage_ignores_unknown_engine():
    events = [{"summary": "陈默和林甜甜在店里说话"} for _ in range(10)]
    assert _engine_coverage_reason(events, "") == ""
    assert _engine_coverage_reason(events, "not-an-engine") == ""
