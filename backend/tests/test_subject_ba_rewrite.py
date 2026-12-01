"""「X把…」句式定向改写：定位、接受条件、失败保留原稿。

## 被钉住的行为

  S1  只认句首「X把」：`他看见周德海把…` 不算（主语不是周德海）。
  S2  对白内的句子不参与（台词是角色声音，不按叙述习惯改）。
  S3  低于告警线不触发（零模型调用）。
  S4  改写后「X把」句数必须减少，否则保留原稿。
  S5  字数越界 / 对白被删减 → 保留原稿。
  S6  开关关闭时只留告警、不花调用。
"""

from __future__ import annotations

import os
import sys

import pytest

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.config import settings  # noqa: E402
from app.generation import engine  # noqa: E402
from app.style import stylometry  # noqa: E402

TEXT = (
    "秦铁山把一瓢水添进老卤锅里。灶膛里的火苗舔着锅底。\n"
    "秦铁山把抹布搭在灶沿上，抬眼看了看门口。\n"
    "秦铁山把刀从案板底下抽出来，在围裙上蹭了两下。\n"
    "秦铁山把面下进锅里，拿筷子搅了搅。\n"
    "秦铁山把碗摆到柜台上，又退回去看火。\n"
    "秦铁山把铜板一枚枚码好，推到一边。\n"
    "秦铁山把灶膛的火压小，屋里暗下来。\n"
    "秦铁山把信揣进怀里，没说话。\n"
    "秦铁山把门板卸下来，靠在墙边。\n"
    "秦铁山把最后一碗面端出去，天已经黑透了。\n"
)


class _FakeProvider:
    """按脚本返回改写结果；记录调用次数。"""

    model = "fake"

    def __init__(self, reply: str):
        self.reply = reply
        self.calls = 0

    def variant(self, **kwargs):
        return self

    def chat(self, system: str, user: str, temperature: float | None = None) -> str:
        self.calls += 1
        return self.reply


# ---------------------------------------------------------------------------
# S1 / S2：定位
# ---------------------------------------------------------------------------


def test_only_sentence_initial_subject_counts():
    text = "秦铁山把门带上。他看见秦铁山把门带上。"
    hits = stylometry.subject_ba_sentences(text, "秦铁山")
    assert hits == ["秦铁山把门带上。"]


def test_dialogue_sentences_are_excluded():
    text = "秦铁山把门带上。“秦铁山把门带上。”"
    hits = stylometry.subject_ba_sentences(text, "秦铁山")
    assert hits == ["秦铁山把门带上。"]


def test_other_subject_not_matched():
    assert stylometry.subject_ba_sentences("沈砚秋把门带上。", "秦铁山") == []


# ---------------------------------------------------------------------------
# S3 / S6：不触发
# ---------------------------------------------------------------------------


def test_below_threshold_does_not_call_model():
    provider = _FakeProvider("不该被调用")
    text = "秦铁山把门带上。秦铁山把灯关了。"
    got, info = engine._subject_ba_rewrite_once(provider, text, "秦铁山", 4000)
    assert got == text
    assert info["reason"] == "below_threshold"
    assert provider.calls == 0


def test_switch_off_does_not_call_model(monkeypatch):
    monkeypatch.setattr(settings, "subject_ba_rewrite_enabled", False)
    provider = _FakeProvider("不该被调用")
    got, info = engine._subject_ba_rewrite_once(provider, TEXT, "秦铁山", 4000)
    assert got == TEXT
    assert info["reason"] == "开关关闭"
    assert provider.calls == 0


# ---------------------------------------------------------------------------
# S4 / S5：接受条件
# ---------------------------------------------------------------------------


def test_rewrite_reduces_subject_ba():
    """改写后句数减少、字数不越界 → 采纳。"""
    originals = stylometry.subject_ba_sentences(TEXT, "秦铁山")
    reply = "\n".join(
        f"【{i}】" + s.replace("秦铁山把", "秦铁山将", 1)
        for i, s in enumerate(originals, start=1)
    )
    provider = _FakeProvider(reply)
    got, info = engine._subject_ba_rewrite_once(provider, TEXT, "秦铁山", 4000)
    assert info["applied"] is True
    assert info["after"] < info["before"]
    assert len(stylometry.subject_ba_sentences(got, "秦铁山")) < 8


def test_no_reduction_keeps_original():
    """模型原样返回（没改）→ 句数没减少 → 保留原稿。"""
    reply = "\n".join(
        f"【{i}】{s}" for i, s in enumerate(
            stylometry.subject_ba_sentences(TEXT, "秦铁山"), start=1)
    )
    provider = _FakeProvider(reply)
    got, info = engine._subject_ba_rewrite_once(provider, TEXT, "秦铁山", 4000)
    assert got == TEXT
    assert info["applied"] is False


def test_unparsable_reply_keeps_original():
    provider = _FakeProvider("这不是编号格式")
    got, info = engine._subject_ba_rewrite_once(provider, TEXT, "秦铁山", 4000)
    assert got == TEXT
    assert info["applied"] is False


def test_length_overflow_keeps_original():
    """改写把整章撑过上限 → 保留原稿。"""
    long_reply = "\n".join(
        f"【{i}】" + "门被秦铁山带上，屋里静得很。" * 20 for i in range(1, 11)
    )
    provider = _FakeProvider(long_reply)
    got, info = engine._subject_ba_rewrite_once(provider, TEXT, "秦铁山", 400)
    assert got == TEXT
    assert info["applied"] is False
