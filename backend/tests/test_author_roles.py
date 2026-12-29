# -*- coding: utf-8 -*-
"""作者 → 大纲/写手 分化的编排规则。"""
from __future__ import annotations

import pathlib
import re
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents.author import (  # noqa: E402
    MAX_FULL_OUTLINE_CHAPTERS,
    _build_full_outline_prompt,
    _default_chapter_count,
    _has_chapter_outline,
    _parse_json_object,
    generate_full_outline,
    run_assistant_agent,
    run_author_agent,
    run_outline_agent,
)


def test_has_chapter_outline_str_and_dict():
    project = SimpleNamespace(outline=[
        "第1章《开端》：……",
        {"chapter": 2, "title": "第二章"},
    ])
    assert _has_chapter_outline(project, 1)
    assert _has_chapter_outline(project, 2)
    assert not _has_chapter_outline(project, 3)


def test_outline_blocks_without_any_outline():
    project = SimpleNamespace(outline=[])
    result = run_outline_agent(None, project, None)
    assert result["status"] == "blocked"


def test_outline_ok_when_chapter_exists():
    project = SimpleNamespace(outline=["第5章《X》：……"])
    result = run_outline_agent(None, project, None, chapter_range="第5章")
    assert result["status"] == "ok"


def test_outline_blocks_when_extend_fails(monkeypatch):
    import app.agents.plan_extension as plan_extension

    monkeypatch.setattr(
        plan_extension, "extend_plan",
        lambda *a, **k: {"status": "failed", "message": "章纲没写好"},
    )
    project = SimpleNamespace(outline=["第1章《开端》：……"])
    result = run_outline_agent(None, project, None, chapter_range="第2章")
    assert result["status"] == "blocked"
    assert "章纲没写好" in result["reason"]


def test_author_stops_before_writer_when_outline_blocked(monkeypatch):
    import app.agents.author as author

    called = {"writer": False}

    def _fake_writer(*args, **kwargs):
        called["writer"] = True
        return {"role": "writer", "status": "ok"}

    monkeypatch.setattr(author, "run_writer_agent", _fake_writer)
    project = SimpleNamespace(outline=[])
    result = run_author_agent(
        None, project, None, chapter_range="第1章", auto_rework=False)
    assert result["status"] == "blocked"
    assert called["writer"] is False
    assert result["writer"] is None


class _DB:
    def commit(self):
        pass


class _Provider:
    def __init__(self, reply):
        self.reply = reply

    def chat(self, system, user, **kwargs):
        return self.reply


def _project(outline=None):
    return SimpleNamespace(
        outline=outline or [], plot_bible={}, title="测试书", genre="都市",
        premise="测试设定", target_length=3000, generation_length=1000,
    )


def test_parse_json_object_strips_code_fence():
    assert _parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}


def test_full_outline_prompt_injects_written_brief():
    project = _project()
    system, user = _build_full_outline_prompt(
        project, 3, start=1, end=3,
        written_brief="【已写正文的连续性硬事实与时间推进】\n- 陈默已交八万押金。",
    )
    assert system
    assert "已写正文的连续性硬事实与时间推进" in user
    assert "陈默已交八万押金" in user


def test_full_outline_generates_and_persists():
    import json

    payload = {
        "logline": "主线",
        "characters": [{"name": "甲", "role": "主角"}],
        "events": [
            {"chapter": 1, "title": "开端", "summary": "开始"},
            {"chapter": 2, "title": "冲突", "summary": "冲突"},
            {"chapter": 3, "title": "转折", "summary": "转折"},
        ],
        "timeline": [{"chapter": 1, "in_story_time": "第一天", "event": "开始"}],
    }
    project = _project()
    result = generate_full_outline(
        _DB(), project, _Provider(json.dumps(payload, ensure_ascii=False)),
        chapters=3)
    assert result["status"] == "generated"
    assert len(project.outline) == 3
    assert project.outline[0].startswith("第1章")
    assert project.plot_bible["outline_agent"]["characters"][0]["name"] == "甲"


def test_full_outline_reports_missing_chapters():
    import json

    payload = {"events": [{"chapter": 1, "title": "开端", "summary": "开始"}]}
    project = _project()
    result = generate_full_outline(
        _DB(), project, _Provider(json.dumps(payload)), chapters=3)
    assert result["status"] == "incomplete"
    assert result["missing"] == [2, 3]


def test_full_outline_skips_existing_without_force():
    project = _project(outline=["第1章《旧》：旧稿"])
    result = generate_full_outline(_DB(), project, _Provider("{}"))
    assert result["status"] == "skipped"
    assert project.outline == ["第1章《旧》：旧稿"]


def test_default_chapter_count_supports_million_word_book():
    project = _project()
    project.target_length = 3_000_000
    project.generation_length = 3000
    assert _default_chapter_count(project) == 1000

    project.target_length = 100_000_000
    assert _default_chapter_count(project) == MAX_FULL_OUTLINE_CHAPTERS


def test_full_outline_chunks_large_books():
    import json

    class _ChunkProvider:
        def __init__(self):
            self.ranges = []

        def chat(self, system, user, **kwargs):
            matched = re.search(r"本次产出：第 (\d+) 章到第 (\d+) 章", user)
            assert matched, user[:200]
            start, end = int(matched.group(1)), int(matched.group(2))
            self.ranges.append((start, end))
            payload = {
                "events": [
                    {"chapter": c, "title": f"第{c}章", "summary": "推进"}
                    for c in range(start, end + 1)
                ],
                "timeline": [],
            }
            if start == 1:
                payload["logline"] = "主线"
                payload["characters"] = [{"name": "甲", "role": "主角"}]
            return json.dumps(payload, ensure_ascii=False)

    project = _project()
    project.target_length = 300_000
    project.generation_length = 1000
    provider = _ChunkProvider()
    result = generate_full_outline(
        _DB(), project, provider, state_first=False)

    # 300 章 → 200 + 100 两批；人物只在第一批产出。
    assert provider.ranges == [(1, 200), (201, 300)]
    assert result["status"] == "generated"
    assert result["chapters"] == 300
    assert result["missing"] == []
    assert result["chunks"] == 2
    assert len(project.outline) == 300
    assert project.plot_bible["outline_agent"]["characters"] == [
        {"name": "甲", "role": "主角"}
    ]


def test_full_outline_keep_existing_appends_without_touching_prefix():
    import json

    class _Provider:
        def __init__(self):
            self.ranges = []
            self.prompts = []

        def chat(self, system, user, **kwargs):
            matched = re.search(r"本次产出：第 (\d+) 章到第 (\d+) 章", user)
            assert matched, user[:200]
            start, end = int(matched.group(1)), int(matched.group(2))
            self.ranges.append((start, end))
            self.prompts.append(user)
            # 故意把旧章也重复输出，验证扩写模式不会覆盖已有章纲。
            payload = {
                "events": [
                    {"chapter": c, "title": f"新第{c}章", "summary": "新事件"}
                    for c in range(1, end + 1)
                ],
                "timeline": [],
            }
            return json.dumps(payload, ensure_ascii=False)

    old = ["第1章《旧一》：旧稿一", "第2章《旧二》：旧稿二", "第3章《旧三》：旧稿三"]
    project = _project(outline=list(old))
    project.plot_bible = {
        "outline_agent": {
            "logline": "旧主线",
            "characters": [{"name": "甲", "role": "主角"}],
            "events": [{"chapter": 1, "title": "旧一", "summary": "旧稿一"}],
            "timeline": [{"chapter": 1, "in_story_time": "第一天", "event": "开端"}],
        }
    }
    provider = _Provider()
    result = generate_full_outline(
        _DB(), project, provider, chapters=5, keep_existing=True)

    assert provider.ranges == [(4, 5)]
    assert "人物表（保持不变，本次不要重复输出）：甲" in provider.prompts[0]
    assert result["status"] == "generated"
    assert result["chapters"] == 5
    assert result["kept"] == 3
    assert result["missing"] == []
    assert project.outline[:3] == old
    assert project.outline[3].startswith("第4章《新第4章》")
    assert project.outline[4].startswith("第5章《新第5章》")
    agent = project.plot_bible["outline_agent"]
    assert agent["logline"] == "旧主线"
    assert agent["characters"] == [{"name": "甲", "role": "主角"}]
    assert agent["events"][0]["summary"] == "旧稿一"
    assert len(agent["events"]) == 3
    assert len(agent["timeline"]) == 1


def test_full_outline_keep_existing_noop_when_target_reached():
    project = _project(outline=["第1章《旧一》：旧稿一", "第2章《旧二》：旧稿二"])
    result = generate_full_outline(
        _DB(), project, _Provider("{}"), chapters=2, keep_existing=True)
    assert result["status"] == "generated"
    assert result["chapters"] == 2
    assert result["kept"] == 2
    assert result["chunks"] == 0
    assert project.outline == ["第1章《旧一》：旧稿一", "第2章《旧二》：旧稿二"]


def test_assistant_passes_clean_result():
    review = run_assistant_agent(
        None, None,
        outline={"status": "ok"},
        writer={"text": "正文", "quality": {"passed": True, "continuity_high": 0}},
    )
    assert review["status"] == "pass"
    assert review["rework"] is None


def test_assistant_fails_on_outline_blocked():
    review = run_assistant_agent(
        None, None,
        outline={"status": "blocked", "reason": "没有大纲"},
        writer={"text": "正文", "quality": {"passed": True}},
    )
    codes = {item["code"] for item in review["issues"]}
    assert "OUTLINE_BLOCKED" in codes
    assert review["status"] == "fail"


def test_assistant_fails_on_style_and_continuity():
    review = run_assistant_agent(
        None, None,
        outline={"status": "ok"},
        writer={"text": "正文", "quality": {"passed": False, "continuity_high": 1}},
    )
    codes = {item["code"] for item in review["issues"]}
    assert {"STYLE_GATE", "CONTINUITY"} <= codes
    assert review["rework"]["scope"] == "full"


def test_assistant_fails_on_empty_body():
    review = run_assistant_agent(
        None, None,
        outline={"status": "ok"},
        writer={"text": "", "quality": {"passed": True}},
    )
    assert "EMPTY_BODY" in {item["code"] for item in review["issues"]}


def test_assistant_uses_narrative_runtime_findings():
    review = run_assistant_agent(
        None, None,
        outline={"status": "ok"},
        writer={
            "text": "正文",
            "quality": {
                "passed": True,
                "narrative_runtime_status": "repair",
                "narrative_runtime_repairs": 1,
                "narrative_runtime_reasons": ["发现重复对白"],
            },
        },
    )
    issue = next(item for item in review["issues"] if item["code"] == "NARRATIVE_RUNTIME")
    assert issue["severity"] == "error"
    assert "重复对白" in issue["message"]


def test_author_includes_assistant_review_without_body(monkeypatch):
    import app.agents.author as author

    monkeypatch.setattr(
        author, "run_writer_agent",
        lambda *a, **k: {
            "role": "writer", "status": "ok", "chars": 2, "text": "正文",
            "quality": {"passed": True, "continuity_high": 0},
        },
    )
    project = SimpleNamespace(outline=["第1章《开端》：事件"])
    result = run_author_agent(None, project, None, chapter_range="第1章")
    assert result["status"] == "pass"
    assert result["assistant"]["status"] == "pass"
    assert "text" not in result["writer"]


def test_author_auto_replans_outline_when_missing(monkeypatch):
    import app.agents.author as author

    monkeypatch.setattr(
        author, "run_outline_agent",
        lambda *a, **k: {"role": "outline", "status": "blocked", "reason": "没有大纲"},
    )
    monkeypatch.setattr(
        author, "generate_full_outline",
        lambda *a, **k: {"role": "outline", "status": "generated", "chapters": 3},
    )
    monkeypatch.setattr(
        author, "run_writer_agent",
        lambda *a, **k: {
            "role": "writer", "status": "ok", "chars": 2, "text": "正文",
            "quality": {"passed": True, "continuity_high": 0},
        },
    )
    project = SimpleNamespace(outline=[])
    result = run_author_agent(None, project, None, chapter_range="第1章")
    assert result["status"] == "pass"
    assert result["rework_rounds"] == 1
    assert result["manual_required"] is False


def test_author_marks_body_issue_for_manual(monkeypatch):
    import app.agents.author as author

    monkeypatch.setattr(
        author, "run_outline_agent",
        lambda *a, **k: {"role": "outline", "status": "ok"},
    )
    monkeypatch.setattr(
        author, "run_writer_agent",
        lambda *a, **k: {
            "role": "writer", "status": "ok", "chars": 2, "text": "正文",
            "quality": {"passed": False, "continuity_high": 0},
        },
    )
    project = SimpleNamespace(outline=["第1章《开端》：事件"])
    result = run_author_agent(None, project, None, chapter_range="第1章")
    assert result["status"] == "fail"
    assert result["rework_rounds"] == 0
    assert result["manual_required"] is True


def test_writer_quality_falls_back_to_committed_generation(monkeypatch):
    """`generate_next_segment` 不回传 quality 时，写手按落库行取闸门结论。

    否则 `_quality_brief({})` 永远给 passed=False，助理会误报 STYLE_GATE。
    """
    import json as _json

    import app.agents.author as author
    import app.generation.engine as engine

    quality = {
        "passed": True,
        "style_gate": {"passed": True},
        "continuity_check": {"high": 0},
        "deslop": {"rewrite": {"applied": True}},
    }

    class _Row:
        quality_json = _json.dumps(quality)

    class _Result:
        def scalars(self):
            return self

        def first(self):
            return _Row()

    class _WriterDB:
        def execute(self, stmt):
            return _Result()

    monkeypatch.setattr(
        engine, "generate_next_segment",
        lambda *a, **k: {"text": "正文", "segment_no": 3},
    )
    result = author.run_writer_agent(
        _WriterDB(), SimpleNamespace(id=7), None, chapter_range="第3章")
    assert result["quality"]["passed"] is True
    assert result["quality"]["continuity_high"] == 0
    assert result["quality"]["deslop_rewrite"] is True


def test_author_can_disable_auto_rework(monkeypatch):
    import app.agents.author as author

    monkeypatch.setattr(
        author, "run_outline_agent",
        lambda *a, **k: {"role": "outline", "status": "blocked", "reason": "没有大纲"},
    )
    project = SimpleNamespace(outline=[])
    result = run_author_agent(
        None, project, None, chapter_range="第1章", auto_rework=False)
    assert result["status"] == "blocked"
    assert result["rework_rounds"] == 0


def test_recent_events_filters_prefix_for_range_regeneration():
    """区间重生成时 prior 只能取前缀范围内的事件，不能拿全书最后几章。"""
    from app.agents.author import _recent_events

    project = SimpleNamespace(plot_bible={
        "outline_agent": {
            "events": [
                {"chapter": index, "summary": f"事件{index}"}
                for index in range(1, 101)
            ]
        }
    })
    outline = [f"第{index}章《旧{index}》：旧稿{index}" for index in range(1, 35)]
    events = _recent_events(project, outline)

    assert [item["chapter"] for item in events] == list(range(19, 35))
