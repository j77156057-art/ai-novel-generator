# -*- coding: utf-8 -*-
"""R90 回归：规则归纳的 JSON 解析必须同时接受对象与顶层数组。

背景（真实 E2E 取证）：`glm-4-flash` 在规则归纳提示下稳定返回顶层数组
`[{rule, dim, scope, evidence}, …]`，旧 `_json()` 只按「首个 { 到末个 }」
切片 → `JSONDecodeError: Extra data` → `run_induction` 静默 0 条规则。
本文件锁住修复后的四种输入形态与两个调用点的数组兼容。
"""
from __future__ import annotations

import json

import pytest

from app.style.rule_induction import (
    _json,
    _as_list,
    _as_object,
    _presence_verdicts,
    induce_rules,
)

#: 与真实现场一致的顶层数组形态（字段含 rule/dim/scope/beat/evidence）。
_ARRAY_PAYLOAD = [
    {
        "rule": "用短句连续推进，动作先于解释。",
        "dim": "节奏控制",
        "scope": {"scenes": ["戏班排练"], "beat": "铺垫"},
        "evidence": {"high": "他一脚踢翻戏箱。", "low": "他心中十分难过。"},
    },
    {
        "rule": "对话逐步变短，最后只留一句问话收尾。",
        "dim": "对白风格",
        "scope": {"scenes": ["夜深独酌"], "beat": "余波"},
        "evidence": {"high": "「你走不走？」", "low": "「我此刻心情非常复杂。」"},
    },
]


class _FakeProvider:
    """只实现 `chat()` 的假渠道：返回预置文本，不联网、不建库。"""

    def __init__(self, reply: str):
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def chat(self, system: str, user: str, constraints=None, **kwargs) -> str:
        self.calls.append((system, user))
        return self.reply


# ── 1. `_json` 四种输入形态 ─────────────────────────────────────────


def test_json_accepts_plain_object():
    value = _json('{"rules": [{"rule": "x"}]}')
    assert isinstance(value, dict)
    assert value["rules"][0]["rule"] == "x"


def test_json_accepts_fenced_object():
    value = _json('```json\n{"winner": "A", "reason": "更符合节拍"}\n```')
    assert value == {"winner": "A", "reason": "更符合节拍"}


def test_json_accepts_top_level_array():
    value = _json(json.dumps(_ARRAY_PAYLOAD, ensure_ascii=False))
    assert isinstance(value, list)
    assert [item["dim"] for item in value] == ["节奏控制", "对白风格"]


def test_json_accepts_fenced_array_with_trailing_prose():
    """原失败形态：围栏数组 + 尾随解释文字（旧实现 Extra data）。"""
    raw = (
        "```json\n"
        + json.dumps(_ARRAY_PAYLOAD, ensure_ascii=False, indent=1)
        + "\n```\n\n以上 2 条规则均来自 A/B 对比，供参考。"
    )
    value = _json(raw)
    assert isinstance(value, list)
    assert len(value) == 2


def test_json_rejects_non_json_with_legacy_message():
    with pytest.raises(ValueError, match="模型输出不是 JSON"):
        _json("这段没有任何 JSON，只是在说话。")


# ── 1b. 「单元素数组包对象」归一助手（attempt2 实测形态） ──────────


def test_as_object_unwraps_single_element_array():
    assert _as_object({"a": 1}) == {"a": 1}
    assert _as_object([{"a": 1}]) == {"a": 1}
    assert _as_object([]) is None
    assert _as_object([{"a": 1}, {"b": 2}]) is None


def test_as_list_accepts_direct_array_and_wrapped_object():
    assert _as_list([1, 2], "items") == [1, 2]
    assert _as_list({"items": [1, 2]}, "items") == [1, 2]
    assert _as_list([{"items": [1, 2]}], "items") == [1, 2]
    # 多个包裹对象：按顺序拼平（attempt2 验证实测 20 个包裹）。
    assert _as_list(
        [{"items": [1, 2]}, {"items": [3]}], "items"
    ) == [1, 2, 3]
    assert _as_list({"items": "bad"}, "items") == []
    assert _as_list({"other": [1]}, "items") == []


# ── 2. `induce_rules` 接受顶层数组 ──────────────────────────────────


def test_induce_rules_accepts_top_level_array():
    provider = _FakeProvider(json.dumps(_ARRAY_PAYLOAD, ensure_ascii=False))
    rules = induce_rules(
        provider,
        "高共鸣片段正文。" * 20,
        "平淡片段正文。" * 20,
        genre="古典",
        forbidden_names=set(),
        scene_types=["戏班排练", "夜深独酌"],
        focus_dims=["节奏控制"],
        all_dims=["节奏控制", "对白风格"],
    )
    assert len(rules) >= 1
    # `_clean_rule` 会剥掉句末标点；这里只锁「文本被清洗后仍保留核心写法」。
    assert rules[0]["rule"].startswith("用短句连续推进，动作先于解释")
    assert rules[0]["dim"] == "节奏控制"
    assert rules[0]["scope"] == {"scenes": ["戏班排练"], "beat": "铺垫"}
    assert rules[0]["evidence"]["high"] == "他一脚踢翻戏箱。"
    assert provider.calls, "应当真实发起一次归纳调用（假渠道）"


def test_induce_rules_still_accepts_object_shape():
    provider = _FakeProvider(
        json.dumps({"rules": _ARRAY_PAYLOAD}, ensure_ascii=False)
    )
    rules = induce_rules(
        provider, "高共鸣片段正文。" * 20, "平淡片段正文。" * 20,
        genre="古典", forbidden_names=set(), scene_types=[], focus_dims=[],
        all_dims=[],
    )
    assert len(rules) == 2


def test_induce_rules_accepts_single_element_array_wrapping_object():
    """attempt2 实测：模型把 {"rules": [...]} 包成 [{"rules": [...]}]。"""
    provider = _FakeProvider(
        json.dumps([{"rules": _ARRAY_PAYLOAD}], ensure_ascii=False)
    )
    rules = induce_rules(
        provider, "高共鸣片段正文。" * 20, "平淡片段正文。" * 20,
        genre="古典", forbidden_names=set(), scene_types=[], focus_dims=[],
        all_dims=[],
    )
    assert len(rules) == 2


# ── 3. `_presence_verdicts` 接受数组 ────────────────────────────────


def test_presence_verdicts_accepts_top_level_array():
    verdicts = [
        {"index": 1, "a": True, "b": False, "reason": "A 段有原文依据"},
        {"index": 2, "a": False, "b": True, "reason": "B 段有原文依据"},
    ]
    provider = _FakeProvider(json.dumps(verdicts, ensure_ascii=False))
    parsed = _presence_verdicts(
        provider,
        [{"rule": "r1"}, {"rule": "r2"}],
        "A 段正文。" * 20,
        "B 段正文。" * 20,
    )
    assert set(parsed) == {1, 2}
    assert parsed[1]["a"] is True
    assert parsed[2]["b"] is True
    assert provider.calls, "应当真实发起一次验证调用（假渠道）"


def test_presence_verdicts_accepts_object_shape():
    provider = _FakeProvider(json.dumps(
        {"verdicts": [{"index": 1, "a": True, "b": False}]},
        ensure_ascii=False,
    ))
    parsed = _presence_verdicts(provider, [{"rule": "r1"}], "A。" * 20, "B。" * 20)
    assert parsed[1]["a"] is True


def test_presence_verdicts_accepts_single_element_array_wrapping_object():
    """attempt2 实测形态：[{"verdicts": [{index, a, b, reason}]}]。"""
    payload = [{"verdicts": [
        {"index": 1, "a": False, "b": True, "reason": "B 段有依据"},
    ]}]
    provider = _FakeProvider(json.dumps(payload, ensure_ascii=False))
    parsed = _presence_verdicts(provider, [{"rule": "r1"}], "A。" * 20, "B。" * 20)
    assert set(parsed) == {1}
    assert parsed[1]["b"] is True
    assert parsed[1]["reason"] == "B 段有依据"


def test_presence_verdicts_accepts_multi_wrapper_array():
    """attempt2 规则多时实测形态：每条规则一个 {"verdicts": [...]} 包裹。"""
    payload = [
        {"verdicts": [{"index": 1, "a": True, "b": False, "reason": "r1"}]},
        {"verdicts": [{"index": 2, "a": False, "b": True, "reason": "r2"}]},
    ]
    provider = _FakeProvider(json.dumps(payload, ensure_ascii=False))
    parsed = _presence_verdicts(
        provider, [{"rule": "r1"}, {"rule": "r2"}], "A。" * 20, "B。" * 20,
    )
    assert set(parsed) == {1, 2}
    assert parsed[1]["a"] is True
    assert parsed[2]["b"] is True
    assert parsed[1]["reason"] == "r1"
