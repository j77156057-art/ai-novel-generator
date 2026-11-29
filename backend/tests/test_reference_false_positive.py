"""指代检查的误报修复（2026-11-30）。

## 背景

多视角项目里「视角信息差被误报成指代无来源」这个判断**经实测不成立**：
一致性检查根本不读 pov 标记，多视角与单视角的判定完全一致。

真正的误报来自两处，与视角无关：

  R1  名词抽取把动词短语当名词：「那张缴费单摊在桌上」抽出「缴费单摊在桌」，
      永远匹配不到前文，于是每句都报「定指短语缺来源」。
  R2  「先提后解释」被误判：定指短语在本段后文或本章其它段落里立刻展开，
      读者不会卡住，却仍报「缺来源」。

## 被钉住的行为

  R1  定指短语只抽真正的名词（缴费单 / 男人 / 电话），不把动词带进来。
  R2  先提后解释不报；真正无来源仍要报。
  R3  多视角与单视角判定一致（视角标记不影响指代检查）。
  R4  宁可漏报不误报：抽不出干净名词时放弃，不硬报。
  R5  单字名词（猫/狗/门/灯）要能抽出并报出——此前被「至少 2 字」丢掉。
  R6  泛称单字（人/事/话）不报——报出来只是噪声。
"""

from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.coherence import _central_noun, run_coherence  # noqa: E402

MULTI = {
    "characters": [
        {"name": "周宁", "role": "记者", "pov": True},
        {"name": "林深", "role": "法医", "pov": True},
    ]
}
SINGLE = {
    "characters": [
        {"name": "周宁", "role": "记者"},
        {"name": "林深", "role": "法医"},
    ]
}
PRIOR = [
    {"chapter": 1, "text": "周宁在旧宅门口停下。她手里攥着一张缴费单，边角已经磨毛。"},
]


def _checks(text: str, bible: dict) -> list[str]:
    r = run_coherence(text, plot_bible=bible, outline=[], chapter=3, prior_chapters=PRIOR)
    return [f["check"] for f in r["findings"]]


# ---------------------------------------------------------------------------
# R1：名词抽取
# ---------------------------------------------------------------------------


def test_noun_extraction_stops_at_verb():
    """动词短语不能被当成名词——这是误报的主因。"""
    assert _central_noun("缴费单摊在桌") == "缴费单"
    assert _central_noun("男人站在巷口") == "男人"
    assert _central_noun("电话响了三次") == "电话"


def test_noun_extraction_keeps_verb_initial_nouns():
    """动词性语素开头的名词不能被切坏（缴费单 / 打火机）。"""
    assert _central_noun("缴费单") == "缴费单"
    assert _central_noun("打火机") == "打火机"


def test_noun_extraction_gives_up_on_dirty_phrase():
    """抽不出干净名词时返回空串（宁可漏报，不误报）。"""
    assert _central_noun("箱子很重") == ""
    assert _central_noun("合同签了字") == ""


# ---------------------------------------------------------------------------
# R2：先提后解释
# ---------------------------------------------------------------------------


def test_established_in_prior_is_not_reported():
    """前文已建立的物件，本章引用不该报。"""
    assert "definite_np_unknown" not in _checks("林深把那张缴费单摊在桌上。", MULTI)


def test_explained_later_in_same_paragraph_is_not_reported():
    """本段后文立刻展开的定指短语，读者不会卡住。"""
    text = "林深把那张化验单摊在桌上。\n化验单的边角已经磨毛。"
    assert "definite_np_unknown" not in _checks(text, MULTI)


def test_explained_in_other_paragraph_is_not_reported():
    """本章其它段落展开的定指短语，同样不算缺来源。"""
    text = "林深把那张化验单摊在桌上。\n\n化验单的边角已经磨毛。"
    assert "definite_np_unknown" not in _checks(text, MULTI)


def test_truly_unknown_is_still_reported():
    """真正无来源的定指短语仍要报——修复不能把检查改废。"""
    assert "definite_np_unknown" in _checks("林深把那张化验单摊在桌上。", MULTI)


# ---------------------------------------------------------------------------
# R3：视角标记不影响指代检查
# ---------------------------------------------------------------------------


def test_pov_marker_does_not_change_reference_check():
    """多视角与单视角的指代判定必须一致（视角信息差不是指代问题）。"""
    cases = [
        "林深把那张缴费单摊在桌上。",
        "林深把那张化验单摊在桌上。",
        "林深把那张化验单摊在桌上。\n化验单的边角已经磨毛。",
    ]
    for text in cases:
        assert _checks(text, MULTI) == _checks(text, SINGLE), text


# ---------------------------------------------------------------------------
# R5 / R6：单字名词
# ---------------------------------------------------------------------------


def test_single_char_noun_is_extracted():
    """单字名词此前被「至少 2 字」丢掉，导致「那只猫」整类漏报。"""
    assert _central_noun("猫跳上窗台") == "猫"
    assert _central_noun("狗趴在门口") == "狗"
    assert _central_noun("门被推开了") == "门"


def test_single_char_noun_is_reported_end_to_end():
    """抽得出就要报得出——修复不能只停在抽取层。"""
    assert "definite_np_unknown" in _checks("那只猫跳上窗台。", MULTI)


def test_single_char_noun_not_reported_when_established():
    """前文已建立时仍不报（修复不能把检查改废）。"""
    prior = [{"chapter": 1, "text": "周宁养了一只猫，毛色很杂。"}]
    r = run_coherence(
        "那只猫跳上窗台。", plot_bible=MULTI, outline=[], chapter=3,
        prior_chapters=prior,
    )
    assert "definite_np_unknown" not in [f["check"] for f in r["findings"]]


def test_generic_single_char_is_not_reported():
    """泛称单字（人/事/话）不报——报出来只是噪声。"""
    for text in ("那个人走了过来。", "那件事没人提起。", "那句话很难听。"):
        assert "definite_np_unknown" not in _checks(text, MULTI), text
