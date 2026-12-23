import json
import sys
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

sys.path.insert(0, "backend")

from app.generation import engine
from app.generation.narrative_runtime import build_narrative_runtime_context
from app.routers.generation import _selected_theatre_context


def test_generation_runtime_context_keeps_public_character_rules():
    project = SimpleNamespace(
        id=1,
        plot_bible={
            "characters": [
                {
                    "name": "林砚",
                    "motivation": "查清旧案",
                    "voice": {"style": "短句，少用感叹"},
                    "secret": "幕后身份不公开",
                }
            ]
        },
    )
    ctx = {
        "reminders": {"character_constraints": [{"name": "林砚", "motivation": "查清旧案"}]},
        "constraints": {"characters": ["林砚"], "plotholes": []},
        "prior_blocks": [],
    }
    runtime, block = engine._narrative_runtime_for_generation(
        None, project, ctx, "旧案线索", 1, "上一场在码头",
    )
    assert runtime["version"] == "narrative-runtime-v1"
    assert runtime["scene"]["place"] == ""
    assert runtime["scene"]["active_conflicts"] == ["旧案线索"]
    assert "林砚" in block and "查清旧案" in block
    assert "幕后身份" not in block


def test_writer_receives_owner_scoped_verified_character_memory(monkeypatch):
    project = SimpleNamespace(id=7)
    runtime = {"characters": [{"name": "林砚"}, {"name": "顾遥"}]}
    recalled = {
        "林砚": [{"chapter": 2, "kind": "promise", "state": "pending", "quote": "林砚答应把钥匙还给顾遥。"}],
        "顾遥": [{"chapter": 2, "kind": "belief", "state": "suspected", "quote": "顾遥猜测林砚已经看过那封信。"}],
    }
    monkeypatch.setattr(
        "app.generation.character_memory.recall",
        lambda db, project_id, chapter, segment, names: recalled,
    )

    block = engine._attach_character_memory(object(), project, runtime, 3, 9)

    assert runtime["character_memory"] == recalled
    assert "【跨章节人物记忆】" in block
    assert "林砚记得" in block and "顾遥记得" in block
    assert "pending" in block and "suspected" in block
    assert "林砚答应把钥匙还给顾遥" in block
    assert "顾遥猜测林砚已经看过那封信" in block
    assert "具体物件、金额、时间和行动结果" in block
    assert "改变选择、语气或关系边界" in block


def test_writer_memory_names_verified_information_source_and_channel(monkeypatch):
    project = SimpleNamespace(id=7)
    runtime = {"characters": [{"name": "闻青"}]}
    recalled = {"闻青": [{
        "kind": "knowledge", "state": "heard", "source_character": "余舟",
        "fact": "备用柜密码是0427", "quote": "闻青听余舟说，备用柜密码是0427。",
        "source": {"chapter": 2, "generation_id": 13, "version": "a" * 64},
    }]}
    monkeypatch.setattr(
        "app.generation.character_memory.recall_ledger",
        lambda db, project_id, chapter, segment, names: recalled,
    )
    block = engine._attach_character_memory(object(), project, runtime, 3, 9)
    assert "【跨章节人物记忆】" in block
    assert "知识传递：heard · 来源人物 余舟" in block
    assert "备用柜密码是0427" in block
    assert "来源第2章 · 当前版本有效" in block


def test_agent_continuity_survives_verified_memory_failure(monkeypatch):
    project = SimpleNamespace(id=7)
    runtime = {"characters": [{"name": "林砚"}]}
    monkeypatch.setattr(
        "app.generation.character_agent_state.recall",
        lambda *args: {"林砚": {"id": "character:林砚", "history": [{
            "chapter": 2, "last_intent": "拒绝", "last_mode": "speak", "turns": 1,
            "last_public": {"line": "我不去。", "intent": "拒绝", "mode": "speak"},
        }]}},
    )
    def fail_memory(*args):
        raise RuntimeError("fixture memory unavailable")
    monkeypatch.setattr("app.generation.character_memory.recall", fail_memory)

    block = engine._attach_character_memory(object(), project, runtime, 3, 9)

    assert runtime["character_agents"]["林砚"]["id"] == "character:林砚"
    assert "角色代理连续性" in block and "我不去。" in block


def test_writer_memory_is_empty_for_opening_or_missing_database(monkeypatch):
    project = SimpleNamespace(id=7)
    runtime = {"characters": [{"name": "林砚"}]}
    called = []
    monkeypatch.setattr(
        "app.generation.character_memory.recall",
        lambda *args: called.append(args) or {"林砚": [{"quote": "不该读取"}]},
    )

    assert engine._attach_character_memory(None, project, runtime, 3, 9) == ""
    assert engine._attach_character_memory(object(), project, runtime, 1, 9) == ""
    assert called == []


def test_generation_runtime_uses_only_selected_public_theatre_state():
    project = SimpleNamespace(id=1, plot_bible={"characters": []})
    ctx = {
        "reminders": {},
        "constraints": {"characters": ["林砚"], "plotholes": []},
        "prior_blocks": [],
    }
    theatre = {
        "source_id": 22,
        "root_id": 20,
        "round_ids": [20, 22],
        "content_hash": "a" * 64,
        "scene": {"chapter": 4, "place": "北岸碼頭", "conflict": "截住信使"},
        "characters": [{
            "name": "林砚", "goal": "取回密信", "boundary": "不伤及无辜",
            "profile": {"speech": "短句，克制"},
        }],
        "events": [{
            "round_id": 22,
            "event": "信使撞开侧门",
            "moves": [{"name": "林砚", "action": "挡住出口", "speech": "站住。"}],
            "consequence": "信封掉在地上",
        }],
        "current_state": None,
    }

    runtime, block = engine._narrative_runtime_for_generation(
        None, project, ctx, "截住信使", 4, "", theatre_context=theatre,
    )

    assert runtime["scene"]["place"] == "北岸碼頭"
    assert runtime["characters"][0]["current_goal"] == "取回密信"
    assert runtime["theatre_source"] == {
        "source_id": 22, "root_id": 20, "round_ids": [20, 22], "content_hash": "a" * 64,
    }
    assert "信使撞开侧门" in block
    assert "私下判断" in block
    assert "尚未选择的行动" in block


def test_theatre_reference_rejects_a_future_chapter(monkeypatch):
    project = SimpleNamespace(id=7)
    snapshot = {"scene": {"chapter": 5}, "source_id": 12}
    monkeypatch.setattr(
        "app.generation.theatre.writer_snapshot",
        lambda db, project_id, round_id: snapshot,
    )

    assert _selected_theatre_context(None, project, 12, 5) is snapshot
    with pytest.raises(HTTPException) as future:
        _selected_theatre_context(None, project, 12, 4)
    assert future.value.status_code == 409


def test_selected_theatre_reference_does_not_silently_disappear(monkeypatch):
    project = SimpleNamespace(id=1, plot_bible={})
    monkeypatch.setattr(
        engine, "_build_narrative_runtime_context",
        lambda **kwargs: (_ for _ in ()).throw(ValueError("fixture failure")),
    )

    with pytest.raises(RuntimeError, match="移除参照后重试"):
        engine._narrative_runtime_for_generation(
            None, project, {"reminders": {}, "constraints": {}, "prior_blocks": []},
            "章纲", 1, "", theatre_context={"source_id": 4},
        )


def test_generate_body_accepts_optional_theatre_round_id():
    from app.routers.generation import GenerateBody, RegenerateBody

    assert GenerateBody(project_id=1).theatre_round_id is None
    assert GenerateBody(project_id=1, theatre_round_id=9).theatre_round_id == 9
    assert RegenerateBody(project_id=1, segment_no=2).theatre_round_id is None
    assert RegenerateBody(project_id=1, segment_no=2, theatre_round_id=9).theatre_round_id == 9
    with pytest.raises(ValueError):
        GenerateBody(project_id=1, theatre_round_id=0)
    with pytest.raises(ValueError):
        RegenerateBody(project_id=1, segment_no=2, theatre_round_id=0)


def test_narrative_runtime_report_is_attached_without_changing_existing_quality(monkeypatch):
    class FakeDb:
        def scalars(self, _stmt):
            return self

        def all(self):
            return []

    project = SimpleNamespace(id=1)
    ctx = {
        "narrative_runtime": {
            "version": "narrative-runtime-v1",
            "characters": [{"name": "甲", "current_goal": "取回信"}],
            "scene": {"place": "码头"},
            "theatre_source": {"source_id": 8, "content_hash": "b" * 64},
            "state_snapshot": {"version": 3, "content_hash": "c" * 64},
        }
    }
    quality = {"style_gate": {"passed": True}}
    warnings = []
    monkeypatch.setattr(engine.settings, "narrative_runtime_mode", "report", raising=False)
    engine._attach_narrative_runtime_report(
        FakeDb(), project, '甲说：“把信给我。”', ctx, quality, warnings,
    )
    report = quality["narrative_runtime"]
    assert report["version"] == "narrative-runtime-v1"
    assert report["theatre_source"]["source_id"] == 8
    assert report["state_snapshot"]["version"] == 3
    assert quality["style_gate"]["passed"] is True
    assert isinstance(report["checks"], dict)


def test_narrative_runtime_report_failure_is_visible_without_blocking_publication(monkeypatch):
    class FakeDb:
        def scalars(self, _stmt):
            return self

        def all(self):
            return []

    monkeypatch.setattr(
        engine, "_run_narrative_runtime",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("fixture failure")),
    )
    ctx = {"narrative_runtime": {
        "version": "narrative-runtime-v1",
        "characters": [{"name": "甲", "current_goal": "取回信"}],
        "scene": {"place": "码头"},
    }}
    quality = {"style_gate": {"passed": True}}
    warnings = []

    engine._attach_narrative_runtime_report(
        FakeDb(), SimpleNamespace(id=1), "甲把信收进衣袋。", ctx, quality, warnings,
    )

    report = quality["narrative_runtime"]
    assert report["status"] == "unavailable"
    assert "未完成" in report["warning"]
    assert report["error_type"] == "RuntimeError"
    assert warnings == [report["warning"]]
    assert quality["style_gate"]["passed"] is True


def test_narrative_runtime_rewrite_accepts_only_strictly_improved_candidate(monkeypatch):
    class FakeDb:
        def scalars(self, _stmt):
            return self

        def all(self):
            return []

    class Provider:
        def chat(self, _system, _user):
            return "林砚收起刀，将信塞入怀中，沿着码头石阶往仓库走去。"

    runtime = build_narrative_runtime_context(character_cards=[{
        "name": "林砚", "底线": ["绝不杀人"],
    }])
    monkeypatch.setattr(engine.settings, "narrative_runtime_mode", "rewrite", raising=False)
    original = "林砚杀了守卫后，将信塞入怀中，沿着码头石阶往仓库走去。"
    ctx = {"narrative_runtime": runtime}

    repaired, record = engine._repair_narrative_runtime_draft(
        FakeDb(), SimpleNamespace(id=1), Provider(), original, ctx,
    )

    assert repaired == "林砚收起刀，将信塞入怀中，沿着码头石阶往仓库走去。"
    assert record["accepted"] is True
    assert record["reason"] == "strict_improvement"


def test_narrative_runtime_rewrite_keeps_original_when_candidate_does_not_improve(monkeypatch):
    class FakeDb:
        def scalars(self, _stmt):
            return self

        def all(self):
            return []

    class Provider:
        def chat(self, _system, _user):
            return "林砚杀了守卫后，将信塞入怀中，沿着码头石阶往仓库走去。"

    runtime = build_narrative_runtime_context(character_cards=[{
        "name": "林砚", "底线": ["绝不杀人"],
    }])
    monkeypatch.setattr(engine.settings, "narrative_runtime_mode", "rewrite", raising=False)
    original = "林砚杀了守卫后，将信塞入怀中，沿着码头石阶往仓库走去。"

    repaired, record = engine._repair_narrative_runtime_draft(
        FakeDb(), SimpleNamespace(id=1), Provider(), original,
        {"narrative_runtime": runtime},
    )

    assert repaired == original
    assert record["accepted"] is False
    assert record["reason"] == "no_strict_improvement"


def test_story_runtime_block_prevents_generation_insert(monkeypatch):
    class FakeDb:
        def add(self, _row):
            raise AssertionError("blocked draft must not be inserted")

    monkeypatch.setattr(engine, "is_short_project", lambda _project: False)
    monkeypatch.setattr(engine, "_next_segment_no", lambda _db, _pid: 1)
    monkeypatch.setattr(engine, "_chapter_commit_meta", lambda _project, _label: None)
    report = {
        "blocked": True,
        "hard_violation_count": 1,
        "blocking_evidence": [{"card": "信封", "rule": "毁掉信"}],
    }

    with pytest.raises(engine.NarrativeRuntimeBlocked) as blocked:
        engine._commit_segment(
            FakeDb(), SimpleNamespace(id=1, plot_bible={}), "正文", "摘要",
            quality={"narrative_runtime": report},
        )

    assert blocked.value.to_dict()["blocked_by"] == "narrative_runtime"
