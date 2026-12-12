# -*- coding: utf-8 -*-
"""引擎单元重写：预检、块失败兜底、校验与落库。"""
from __future__ import annotations

import json
import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents import engine_units  # noqa: E402
from app.agents.engine_units import (  # noqa: E402
    ensure_engine_units,
    rewrite_current_unit_on_failure,
    rewrite_unit_for_engine,
    unit_engine_hits,
)


class _Provider:
    def __init__(self, reply):
        self.reply = reply
        self.calls = 0
        self.last_usage = {
            "prompt_tokens": 10,
            "completion_tokens": 20,
            "total_tokens": 30,
        }

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.reply


class _DB:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


def _unit(start, goal, conflict="灰伞人破坏", turn="陈默发现线索",
          result="林甜甜完成试炼"):
    return {
        "start": start,
        "end": start + 9,
        "goal": goal,
        "conflict": conflict,
        "turn": turn,
        "result": result,
    }


def _project():
    return SimpleNamespace(
        id=1,
        title="测试书",
        outline=[],
        plot_bible={
            "outline_agent": {
                "characters": [{"name": "陈默"}, {"name": "林甜甜"}],
            }
        },
    )


def _plan(weak=True):
    first = _unit(
        351,
        "林甜甜的倒计时再次出现" if weak
        else "陈默喜欢林甜甜，决定向她表白，两人在一起",
    )
    return {
        "arcs": [
            {
                "start": 351,
                "end": 400,
                "title": "林甜甜的倒计时",
                "engine": "romance",
                "goal": "林甜甜要在试炼里保住自己的判断",
                "turn": "林甜甜拒绝被替，自己完成试炼",
                "payoff": "两人确定关系",
                "units": [
                    first,
                    _unit(361, "林甜甜在电话里说我在，陈默说我等你",
                          result="她决定继续"),
                    _unit(371, "陈默舍不得放手，却答应不替她，林甜甜说别走",
                          result="灰伞人退走"),
                    _unit(381, "林甜甜喜欢陈默，心动又害怕失去他",
                          result="她完成试炼"),
                    _unit(391, "两人表白，确定在一起",
                          result="墙没有惩罚"),
                ],
            }
        ]
    }


_VALID_REPLY = json.dumps(
    {
        "unit": {
            "start": 351,
            "end": 360,
            "goal": "林甜甜的倒计时出现，陈默第一次承认自己怕失去她。",
            "conflict": "林甜甜拒绝陈默替她，陈默说我在，她舍不得挂电话。",
            "turn": "林甜甜说别走，陈默答应在门外等她。",
            "result": "林甜甜第一次脸红，心跳加快，说我喜欢你。",
        }
    },
    ensure_ascii=False,
)


def test_unit_engine_hits_counts_keywords():
    unit = _unit(351, "陈默喜欢林甜甜，决定向她表白，两人在一起")
    hits = unit_engine_hits(unit, "romance")
    assert {"喜欢", "表白", "在一起"} <= set(hits)


def test_required_hits_handles_single_keyword_engine():
    from app.agents.engine_units import _required_hits
    from app.agents.story_capacity import ENGINE_COVERAGE_KEYWORDS

    ENGINE_COVERAGE_KEYWORDS["single_test"] = ("暗号",)
    try:
        assert _required_hits("single_test", 3) == 1
        assert _required_hits("single_test", 2) == 1
        assert _required_hits("romance", 3) == 3
    finally:
        ENGINE_COVERAGE_KEYWORDS.pop("single_test", None)


def test_rewrite_unit_for_engine_accepts_valid():
    provider = _Provider(_VALID_REPLY)
    result = rewrite_unit_for_engine(
        provider, _project(), _plan()["arcs"][0],
        _plan()["arcs"][0]["units"][0], "romance", ["覆盖不足"],
    )
    assert result["status"] == "rewritten"
    assert result["hits"]
    assert result["calls"] == 1
    assert result["total_tokens"] == 30


def test_rewrite_unit_for_engine_rejects_missing_keywords():
    reply = json.dumps(
        {
            "unit": {
                "start": 351, "end": 360,
                "goal": "林甜甜继续试炼",
                "conflict": "灰伞人破坏",
                "turn": "陈默发现线索",
                "result": "林甜甜完成试炼",
            }
        },
        ensure_ascii=False,
    )
    provider = _Provider(reply)
    result = rewrite_unit_for_engine(
        provider, _project(), _plan()["arcs"][0],
        _plan()["arcs"][0]["units"][0], "romance", ["覆盖不足"],
    )
    assert result["status"] == "rejected"
    assert any("引擎关键词" in reason for reason in result["reasons"])


def test_rewrite_rejects_range_change():
    reply = json.loads(_VALID_REPLY)
    reply["unit"]["start"] = 352
    provider = _Provider(json.dumps(reply, ensure_ascii=False))
    result = rewrite_unit_for_engine(
        provider, _project(), _plan()["arcs"][0],
        _plan()["arcs"][0]["units"][0], "romance", ["覆盖不足"],
    )
    assert result["status"] == "rejected"
    assert "章号范围被改动" in result["reasons"]


def test_ensure_engine_units_rewrites_weak_units(monkeypatch, tmp_path):
    monkeypatch.setattr(engine_units, "flag_modified", lambda *args, **kwargs: None)
    project = _project()
    plan = _plan()
    db = _DB()
    provider = _Provider(_VALID_REPLY)
    result = ensure_engine_units(
        db, project, plan, 351, 400, provider,
        max_units=3, backup_dir=tmp_path,
    )
    assert result["status"] == "rewritten"
    assert result["rewrites"] == [351]
    assert provider.calls == 1
    assert db.commits == 1
    updated = plan["arcs"][0]["units"][0]
    assert len(unit_engine_hits(updated, "romance")) >= 3
    assert list(tmp_path.glob("engine_units_*.json"))


def test_ensure_engine_units_skips_clean_units(monkeypatch):
    monkeypatch.setattr(engine_units, "flag_modified", lambda *args, **kwargs: None)
    project = _project()
    plan = _plan(weak=False)
    provider = _Provider(_VALID_REPLY)
    result = ensure_engine_units(
        _DB(), project, plan, 351, 400, provider, max_units=3,
    )
    assert result["status"] == "clean"
    assert provider.calls == 0


def test_rewrite_current_unit_on_failure_updates_unit():
    project = _project()
    plan = _plan()
    provider = _Provider(_VALID_REPLY)
    result = rewrite_current_unit_on_failure(
        provider, project, plan, 351, 360, "romance",
        ["本块主引擎「感情线」只覆盖 3/10 章"],
    )
    assert result["status"] == "rewritten"
    assert "喜欢" in plan["arcs"][0]["units"][0]["result"]
