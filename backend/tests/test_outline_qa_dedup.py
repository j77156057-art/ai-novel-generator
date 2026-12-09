# -*- coding: utf-8 -*-
"""C3 纯函数：目标选择、提示词、解析、合并、备份。"""
from __future__ import annotations

import copy
import json
import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa.dedup import (  # noqa: E402
    build_dedup_prompt,
    merge_dedup,
    parse_dedup_response,
    plan_dedup,
    select_targets,
    write_backup,
)


def _outline(n: int = 5) -> list[str]:
    return [f"第{i}章《章{i}》：事件{i}推进" for i in range(1, n + 1)]


def _bible() -> dict:
    return {
        "outline_agent": {
            "events": [
                {"chapter": i, "title": f"章{i}", "summary": f"事件{i}推进"}
                for i in range(1, 6)
            ],
            "timeline": [
                {"chapter": i, "in_story_time": f"第{i}天", "event": f"事件{i}"}
                for i in range(1, 6)
            ],
        }
    }


def test_select_targets_filters_prioritizes_and_caps():
    issues = [
        {"chapter": 2, "type": "filler", "severity": "high", "reason": "a"},
        {"chapter": 3, "type": "repetitive", "severity": "medium", "reason": "b"},
        {"chapter": 4, "type": "filler", "severity": "low", "reason": "c"},
        {"chapter": 5, "type": "weird", "severity": "high", "reason": "d"},
        {"chapter": 6, "type": "semantic_duplicate", "severity": "medium", "reason": "e"},
    ]
    targets = select_targets(issues, max_chapters=3)
    assert [target["chapter"] for target in targets] == [2, 3, 6]
    assert all(target["thread"] for target in targets)


def test_build_dedup_prompt_marks_targets_and_issues():
    targets = select_targets(
        [{"chapter": 2, "type": "filler", "severity": "high",
          "reason": "原地解释", "suggestion": "换支线"}])
    prompt = build_dedup_prompt("测试书", _outline(), [], targets, context=1)
    assert "【需改】第2章" in prompt
    assert "原地解释" in prompt
    assert "强制支线" in prompt
    assert "【上下文】第1章" in prompt


def test_parse_dedup_response_filters_invalid_rows():
    raw = json.dumps({
        "events": [
            {"chapter": 2, "title": "新题", "summary": "新事件推进"},
            {"chapter": 3, "title": "空", "summary": ""},
            {"chapter": 4, "title": "越界", "summary": "越界事件"},
            {"chapter": 2, "title": "长", "summary": "字" * 201},
        ]
    }, ensure_ascii=False)
    proposals = parse_dedup_response(raw, {2, 3})
    assert list(proposals) == [2]
    assert proposals[2]["title"] == "新题"


def test_plan_dedup_uses_provider_and_chunks():
    issues = [
        {"chapter": 2, "type": "filler", "severity": "high", "reason": "a"},
        {"chapter": 4, "type": "repetitive", "severity": "medium", "reason": "b"},
    ]

    class _Provider:
        def __init__(self):
            self.calls = 0

        def chat(self, system, user, **kwargs):
            self.calls += 1
            return json.dumps({
                "events": [
                    {"chapter": 2, "title": "新二", "summary": "第二章新推进"},
                    {"chapter": 4, "title": "新四", "summary": "第四章新推进"},
                ]
            }, ensure_ascii=False)

    provider = _Provider()
    result = plan_dedup(provider, "测试书", _outline(), [], issues, batch_size=1)
    assert provider.calls == 2
    assert result["chunks"] == 2
    assert set(result["proposals"]) == {2, 4}
    assert result["failed_batches"] == []


def test_plan_dedup_records_failed_batch():
    class _Failing:
        def chat(self, system, user, **kwargs):
            raise RuntimeError("模型失败")

    result = plan_dedup(
        _Failing(), "测试书", _outline(), [],
        [{"chapter": 2, "type": "filler", "severity": "high", "reason": "a"}],
        retries=0,
    )
    assert result["proposals"] == {}
    assert result["failed_batches"] == [[2]]


def test_merge_dedup_updates_only_targets_and_preserves_inputs():
    outline = _outline()
    bible = _bible()
    outline_before = copy.deepcopy(outline)
    bible_before = copy.deepcopy(bible)
    new_outline, new_bible, applied, skipped = merge_dedup(
        outline, bible, {2: {"title": "新题", "summary": "第二章新推进"}})

    assert applied == [2]
    assert skipped == []
    assert len(new_outline) == len(outline)
    assert new_outline[0] == outline[0]
    assert new_outline[1] == "第2章《新题》：第二章新推进"
    events = new_bible["outline_agent"]["events"]
    assert events[1]["title"] == "新题"
    assert events[1]["summary"] == "第二章新推进"
    timeline = new_bible["outline_agent"]["timeline"]
    assert timeline[1]["event"] == "第二章新推进"
    assert outline == outline_before
    assert bible == bible_before


def test_merge_dedup_skips_invalid_proposals():
    outline = _outline(3)
    _, _, applied, skipped = merge_dedup(
        outline, _bible(), {
            2: {"title": "新", "summary": ""},
            9: {"title": "越界", "summary": "越界"},
        })
    assert applied == []
    assert skipped == [2, 9]


def test_write_backup_roundtrip(tmp_path):
    path = write_backup(tmp_path, 50, _outline(3), {"a": 1})
    payload = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    assert payload["outline"][0].startswith("第1章")
    assert payload["plot_bible"] == {"a": 1}
