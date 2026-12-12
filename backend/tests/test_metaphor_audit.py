# -*- coding: utf-8 -*-
"""比喻质量审计：抽象/陈词/装饰性收尾要被标记，正常比喻不误报。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation.metaphor_audit import (  # noqa: E402
    audit_metaphors,
    semantic_metaphor_audit,
)
from app.generation.simile_guard import simile_check  # noqa: E402


class _Provider:
    def __init__(self, payload: str):
        self.payload = payload
        self.calls: list[str] = []

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls.append(user)
        return self.payload


def _kinds(text: str) -> list[str]:
    return [item["kind"] for item in audit_metaphors(text)["issues"]]


def test_abstract_simile_flagged():
    assert _kinds("她说这话时语气很平，像在报天气预报。") == ["abstract"]


def test_cliche_flagged():
    assert _kinds("他喉咙里像堵了块什么，半天没说出话。") == ["cliche"]


def test_decorative_tail_flagged():
    text = "他低头看了一眼裤兜，汗印已经洇开了，形状像一小片没晒干的地图。"
    assert _kinds(text) == ["decorative_tail"]


def test_plain_concrete_simile_not_flagged():
    assert _kinds("镇口的槐树像一把撑开的伞，遮住了半条街。程野从树底下推车过去。") == []


def test_simile_check_quality_triggers_without_profile():
    check = simile_check("她说这话时语气很平，像在报天气预报。", {})
    assert check["exceeded"] is True
    assert check["reason"] == "quality"
    assert check["bad_count"] == 1


def test_semantic_audit_marks_ill_fitting_metaphor():
    text = (
        "六月的镇子像一只扣在灶台上的搪瓷盆，热得人没处躲。"
        "镇口的槐树像一把撑开的伞，遮住了半条街。"
        "程野从树底下推车过去。"
    )
    provider = _Provider('{"bad":[{"id":1,"reason":"城镇和搪瓷盆没有共同点"}]}')
    result = semantic_metaphor_audit(provider, text)
    assert result["checked"] is True
    assert result["count"] == 1
    assert result["bad"][0]["sentence"].startswith("六月的镇子像")
    assert provider.calls and "候选比喻" in provider.calls[0]


def test_semantic_audit_invalid_json_is_safe():
    text = "镇口的槐树像一把撑开的伞，遮住了半条街。程野从树底下推车过去。"
    provider = _Provider("我觉得都挺好")
    result = semantic_metaphor_audit(provider, text)
    assert result["checked"] is False
    assert result["count"] == 0
    assert result["error"] == "invalid_json"


def test_semantic_audit_skips_when_no_simile():
    provider = _Provider('{"bad":[]}')
    result = semantic_metaphor_audit(provider, "程野推车过去，天很热。")
    assert result["checked"] is False
    assert result["reason"] == "no_candidates"
    assert provider.calls == []
