# -*- coding: utf-8 -*-
"""去 AI 味守卫：检测标记句 + 定向改写验收。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation.deslop_guard import (  # noqa: E402
    build_report,
    deslop_rewrite_once,
)


class _FakeProvider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.replies.pop(0) if self.replies else ""


ORIGINAL = "陈默盯着屏幕，没说话。\n他掏出手机：三点整。"
CLEANER = "陈默看了一眼屏幕。\n手机亮着，上面显示三点整。"


def test_report_flags_gaze_and_colon():
    report = build_report(ORIGINAL)
    assert report["hits"] > 0
    labels = {item["label"] for item in report["flagged"]}
    assert "凝视动作" in labels
    assert "冒号揭示" in labels


def test_rewrite_accepts_cleaner_text():
    report = build_report(ORIGINAL)
    provider = _FakeProvider([CLEANER])
    got, info = deslop_rewrite_once(
        provider, ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is True
    assert info["after_score"] < info["before_score"]
    assert got == CLEANER


def test_report_includes_gaze_count_and_clue_dump():
    text = "小票上写着03:00，背面还有日期，时间也是03:00。\n陈默盯着屏幕。"
    report = build_report(text)
    assert report["gaze_count"] >= 1
    assert any(r["id"] == "p_clue_dump" for r in report["rules"])


def test_forced_gaze_rewrite_requires_drop():
    original = "陈默盯着屏幕，没说话。\n他看了一眼手机：三点整。\n顾长生看着他。"
    cleaner = "陈默把屏幕扣在桌上。\n手机亮着，三点整。\n顾长生没抬头，也没说话。"
    report = build_report(original)
    provider = _FakeProvider([cleaner])
    got, info = deslop_rewrite_once(
        provider, original, report["flagged"], max_chars=3000,
        force_gaze=True, gaze_max=1)
    assert info["applied"] is True
    assert info["after_gaze"] < info["before_gaze"]
    assert got == cleaner


def test_rewrite_rejects_shrunk_text():
    report = build_report(ORIGINAL)
    provider = _FakeProvider(["陈默看了一眼屏幕。", "陈默看了一眼屏幕。"])
    got, info = deslop_rewrite_once(
        provider, ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is False
    assert got == ORIGINAL
    assert "字数越界" in info["reason"]


def test_rewrite_rejects_no_improvement():
    report = build_report(ORIGINAL)
    provider = _FakeProvider([ORIGINAL, ORIGINAL])
    got, info = deslop_rewrite_once(
        provider, ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is False
    assert got == ORIGINAL
    assert "未下降" in info["reason"]


_STRICT_ORIGINAL = "\n".join([
    "他掏出手机：三点整。",
    "备注栏：黑伞。",
    "接单人：林甜甜。",
    "“因为我不想看见你。”",
    "“就是字面意思。”",
    "“也就是说，这单废了。”",
    "陈默盯着屏幕，没说话。他盯着，盯着，盯着。",
])

# 只把凝视句换掉、冒号与解释原样：总分降了，但核心两类没降。
_STRICT_ONLY_GAZE_FIXED = "\n".join([
    "他掏出手机：三点整。",
    "备注栏：黑伞。",
    "接单人：林甜甜。",
    "“因为我不想看见你。”",
    "“就是字面意思。”",
    "“也就是说，这单废了。”",
    "陈默把手机扣在桌上，屏幕朝下，没抬头。",
])

# 把冒号拆成句号、凝视句也换掉：冒号揭示真正下降。
_STRICT_COLON_FIXED = "\n".join([
    "他掏出手机，三点整。",
    "备注栏写着黑伞。",
    "接单人是林甜甜。",
    "“因为我不想看见你。”",
    "“就是字面意思。”",
    "“也就是说，这单废了。”",
    "陈默把手机扣在桌上，屏幕朝下，没抬头。",
])


def test_rewrite_rejects_when_colon_and_explain_unchanged():
    report = build_report(_STRICT_ORIGINAL)
    assert "p_colon_reveal" in {r["id"] for r in report["rules"]}
    provider = _FakeProvider([_STRICT_ONLY_GAZE_FIXED, _STRICT_ONLY_GAZE_FIXED])
    got, info = deslop_rewrite_once(
        provider, _STRICT_ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is False
    assert got == _STRICT_ORIGINAL
    assert "冒号揭示/对白解释未下降" in info["reason"]


def test_rewrite_accepts_when_colon_reveal_drops():
    report = build_report(_STRICT_ORIGINAL)
    assert "p_colon_reveal" in {r["id"] for r in report["rules"]}
    provider = _FakeProvider([_STRICT_COLON_FIXED])
    got, info = deslop_rewrite_once(
        provider, _STRICT_ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is True
    assert "p_colon_reveal" in info["dropped_rules"]
    assert got == _STRICT_COLON_FIXED


# ── 统一判定（A2）：判定走 catalog.locate()，不再有独立正则 ───────────────

from app.generation import ai_flavor_catalog as _catalog  # noqa: E402
from app.generation import deslop_guard as _guard  # noqa: E402
from app.generation.deslop_guard import flagged_sentences  # noqa: E402


def test_hardcoded_regexes_and_label_helper_are_gone():
    """V2：源码级断言——`deslop_guard` 里不再有独立于 catalog 的规则判定。"""
    source = pathlib.Path(_guard.__file__).read_text(encoding="utf-8")
    for name in ("_GAZE_RE", "_BARE_COLON_RE", "_EMOTION_GESTURE_RE",
                 "_DIALOGUE_EXPLAIN_RE"):
        assert name not in source, name
    assert "def _label(" not in source
    # 护栏仍要用的对白占比正则必须保留。
    assert "_DIALOGUE_RE" in source
    assert "_STRICT_RULE_IDS" in source


def test_sentence_spans_match_the_guard_splitter():
    """Parity：切句口径漂移会让标记句整体消失，而护栏测试用 fake provider 测不出来。"""
    samples = [
        "他说：“谁改的？”她没答。",
        "陈默盯着屏幕，没说话。\n他掏出手机：三点整。",
        "第一行\n第二行\n\n第三行",
        "省略号……然后呢……",
        "结尾没有标点",
        "",
        "「走。」「嗯。」“因为我不想看见你。”",
    ]
    for text in samples:
        assert [text[s:e].strip() for s, e in _catalog.sentence_spans(text)] \
            == _guard._sentences(text), text


def test_sentence_spans_still_cover_a_stray_quote_after_whitespace():
    """已知边界：闭合引号前有空白时，`_sentences()` 拼出的字符串不是连续切片。

    `text[s:e].strip()` 只能去两端空白，中间那个空白去不掉，所以两者在这一
    种输入上不可逐字相等。中文正文里闭合引号紧贴文字，这种输入几乎不出现；
    这里只断言**定位没有丢**（span 仍然覆盖到那个引号）。
    """
    text = "他笑了。 ”她又笑了。 ”"
    spans = _catalog.sentence_spans(text)
    assert [text[s:e].strip() for s, e in spans] == ["他笑了。 ”", "她又笑了。 ”"]
    assert spans[0][1] == text.index("”") + 1


def test_flagged_sentences_come_from_the_catalog_and_ignore_thresholds():
    """X4：`p_colon_reveal` 阈值 3，但 1 处冒号也必须被指认（不看阈值）。"""
    flagged = flagged_sentences(ORIGINAL)
    labels = {item["label"] for item in flagged}
    assert {"凝视动作", "冒号揭示"} <= labels
    for item in flagged:
        assert set(item) == {"label", "rule_id", "severity", "sentence",
                             "span", "paragraph"}
        assert item["sentence"]
        assert 0 <= item["span"][0] < item["span"][1] <= len(ORIGINAL)
        assert item["label"] == _catalog.flag_label(item["rule_id"])


def test_flagged_sentences_cover_more_than_the_historic_four():
    """G1：从「4 类可重写」扩到「34 条可定位规则全部可进定向重写」。"""
    text = "\n".join([
        "暮色四合，空气仿佛凝固。他掏出手机：三点整。",
        "一张桌子，两把椅子，一台录音笔；桌上还有一截钢管。",
        "首先，他没有钱。其次，他没人。",
    ])
    rule_ids = {item["rule_id"] for item in flagged_sentences(text)}
    assert {"t_muse", "t_air_freeze", "p_colon_reveal", "p_inventory",
            "p_punct", "o_sequence"} <= rule_ids
    # 不可定位的全局统计量不产生标记句。
    assert "p_para_cv" not in rule_ids


def test_flagged_sentences_accept_a_precomputed_report():
    report = _catalog.scan(ORIGINAL)
    assert flagged_sentences(ORIGINAL, report=report) == flagged_sentences(ORIGINAL)


def test_build_report_shape_is_unchanged():
    """回归基线：`hits` / `score` / `rules` / `gaze_count` 仍全部来自 `scan()`。"""
    for text in (ORIGINAL, CLEANER, _STRICT_ORIGINAL, _STRICT_COLON_FIXED):
        scanned = _catalog.scan(text)
        exceeded = [r for r in scanned["rules"] if r["exceeded"]]
        report = build_report(text)
        assert report["hits"] == len(exceeded)
        assert report["score"] == sum(int(r.get("count") or 0) for r in exceeded)
        assert report["gaze_count"] == next(
            int(r.get("count") or 0) for r in scanned["rules"] if r["id"] == "p_gaze")
        assert report["rules"] == [
            {"id": r["id"], "label": r["label"], "count": r["count"],
             "severity": r["severity"], "hint": r["hint"]}
            for r in exceeded
        ]


def test_flagged_sentences_empty_for_blank_text():
    assert flagged_sentences("") == []
    assert flagged_sentences("   \n  ") == []


def test_guardrail_is_bidirectional():
    """双向：达标采纳 + 不达标保留原稿。"""
    report = build_report(_STRICT_ORIGINAL)
    good = _FakeProvider([_STRICT_COLON_FIXED])
    got, info = deslop_rewrite_once(
        good, _STRICT_ORIGINAL, report["flagged"], max_chars=3000)
    assert info["applied"] is True and got == _STRICT_COLON_FIXED

    bad = _FakeProvider([_STRICT_ONLY_GAZE_FIXED, _STRICT_ONLY_GAZE_FIXED])
    kept, rejected = deslop_rewrite_once(
        bad, _STRICT_ORIGINAL, report["flagged"], max_chars=3000)
    assert rejected["applied"] is False and kept == _STRICT_ORIGINAL
