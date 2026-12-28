# -*- coding: utf-8 -*-
"""QA 独立验证（批次 1 · 去 AI 味引擎化 A1–A7）。

与实现者自测**互不引用**，只照 `docs/ARCH-core3.md` §2 的判据写：
LOCATE-COUNT-INVARIANT、parity、`flagged_sentences()` 不看阈值、多轮收敛、
原稿还原、透传三键。

跑法：pytest backend/tests/test_qa_core3_deslop.py -q
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.creative_feedback import text_version
from app.db import Base, get_db
from app.generation import ai_flavor_catalog as catalog
from app.generation import deslop_guard
from app.generation import engine
from app.generation.repetition import parse_quality
from app.models import Generation, Project
from app.routers import deslop as deslop_router

# 一段刻意堆满 36 条可定位规则命中的正文（每条规则至少 1 处）。
# 注意：`p_opening_repeat` 要「前 4 字相同」的两个段首，`o_sequence` 要「首先，」
# 这种带标点的形式，`t_yuqi` 的「与其说…不如说」不含逗号。
MEGA = "\n".join([
    "暮色四合，空气仿佛凝固。时间仿佛静止，他瞳孔骤缩，眼底闪过一丝慌乱。",
    "不是他不想走而是走不了——像在等谁。",
    "他心里五味杂陈，如坠冰窟，嘴角泛起一丝苦笑，意味深长地看了她一眼，不易察觉地叹了口气，不轻不重地放下杯子。这就够了。何尝不是呢？",
    "说到底，这不过是命。赋能、闭环、抓手都是底层逻辑。与其说他在生气不如说他在害怕。",
    "陈默把手插进兜里。陈默把手抽出来。",
    "时间：三点整。他看了一眼手机：三点整。",
    "他非常生气地攥紧了拳头。",
    "“我这样做就是因为不想走。”",
    "“规矩不能坏。”",
    "小票背面写着日期。",
    "桌上一张纸，两把刀，三枚铜钱。",
    "“你好”“再见”",
    "我记得那天的雨。",
    "我记得那天的风。",
    "我记得那天的雪。",
    "我记得那天的灯。",
    "既快又稳还省。",
    "首先，他走了。其次，她来了。最后，灯灭了。",
    "第一，别开灯。",
    "总之，事情就是这样了。",
    "——夜色真正沉下来了——他这才明白，这才是代价。这才是结局。",
    "夜色真正沉下来了，这才是代价。",
    "夜色沉下来了，这才是代价。",
    "夜色很沉，这才是代价。",
])

PLAIN = (
    "陈默把手机扣在桌上，屏幕朝下。\n"
    "他起身去关门，锁舌咬合的声音很轻。\n"
    "走廊尽头有人在搬东西，纸箱擦过墙面，发出闷响。\n"
    "他站了一会儿，回到桌边，把水杯往里推了推。\n"
)


# ── A1：定位契约与不变量 ─────────────────────────────────────────────────


#: upgrade2（T6.1）：**不可定位**的 metric（全局统计量，原理上没有「命中处」）。
#: `p_syllable_rhythm`（最长等长连段）与 `p_low_freq`（单现 bigram 比例）与
#: `p_para_cv` 同类 —— 用 metric 名代理可定位性，不再逐个枚举 rule id。
NON_LOCATABLE_METRICS = frozenset({"paragraph_cv", "clause_length_run", "hapax_ratio"})


def test_every_locatable_rule_can_be_located_on_a_saturated_text():
    """V1：37 条可定位规则在样例文本上都要产出非空 `locate()`（Round14 +p_dialogue_maxim）。"""
    missing = [rule.id for rule in catalog.RULES
               if rule.metric not in NON_LOCATABLE_METRICS
               and not catalog.locate(MEGA, rule.id)]
    assert missing == []
    assert len(catalog.RULES) == 40
    assert len([r for r in catalog.RULES
                if r.metric not in NON_LOCATABLE_METRICS]) == 37


def test_paragraph_cv_is_never_locatable_and_says_why():
    cv = next(r for r in catalog.RULES if r.id == "p_para_cv")
    assert cv.metric == "paragraph_cv"
    assert catalog.locate(MEGA, "p_para_cv") == []
    assert catalog.locate(PLAIN, "p_para_cv") == []
    assert all(span.rule_id != "p_para_cv" for span in catalog.locate_all(MEGA))


def test_locate_raises_on_unknown_rule_id():
    with pytest.raises(KeyError):
        catalog.locate(PLAIN, "p_not_a_rule")


@pytest.mark.parametrize("text", [MEGA, PLAIN])
def test_locate_count_invariant(text):
    """LOCATE-COUNT-INVARIANT（ARCH §2.1.4 的例外见下）。"""
    report = catalog.scan(text)
    by_id = {rule["id"]: rule for rule in report["rules"]}
    for rule in catalog.RULES:
        spans = catalog.locate(text, rule.id)
        count = by_id[rule.id]["count"]
        if rule.metric in NON_LOCATABLE_METRICS:
            assert spans == []                      # 恒空，count 是全局统计量
        elif rule.metric == "simile_word_concentration":
            # count 是「比喻词总数」，locate 只标出前 2 个词的命中处。
            assert len(spans) <= count
        elif rule.metric == "sequence_markers":
            assert len(spans) >= count               # count 是「不同标记数」
        elif rule.metric == "opening_repeat":
            # 单次出现不构成「重复」：count==1 时 locate 为 []
            assert spans == [] if count == 1 else len(spans) == count
        else:
            assert len(spans) == count, rule.id


def test_locate_count_invariant_holds_beyond_threshold():
    """不变量与阈值无关：count < threshold 时同样成立（扫描不看 `exceeded`）。"""
    text = "时间：三点整。\n地点：码头。\n他看了一眼手机。\n"
    report = catalog.scan(text)
    by_id = {rule["id"]: rule for rule in report["rules"]}
    colon = by_id["p_colon_reveal"]
    assert colon["count"] == 2 and colon["exceeded"] is False   # 阈值 3，没超标
    assert len(catalog.locate(text, "p_colon_reveal")) == 2
    # 密度类规则的 count 是次数、判定看密度：1 次凝视在极短文本里也会超标，
    # 但 count 仍是 1，`locate` 也只有 1 条 —— 两边口径一致。
    gaze = by_id["p_gaze"]
    assert gaze["count"] == 1
    assert len(catalog.locate(text, "p_gaze")) == 1


def test_locate_spans_point_at_real_text_and_are_sorted():
    spans = catalog.locate(MEGA, "p_gaze")
    assert spans == sorted(spans, key=lambda s: (s.span[0], s.span[1]))
    for span in spans:
        start, end = span.span
        assert 0 <= start < end <= len(MEGA)
        assert MEGA[start:end] == "盯着" or MEGA[start:end] in (
            "看着", "盯着", "看了一眼", "看了眼", "望了", "瞥了")
        # 命中句必须能在原文里找到（`sentence` 是整句，不是切片）
        assert span.sentence in MEGA
        assert len(span.sentence) <= 160


def test_locate_all_covers_every_locatable_rule_and_sorts_by_severity():
    spans = catalog.locate_all(MEGA)
    assert {span.rule_id for span in spans} == {
        rule.id for rule in catalog.RULES
        if rule.metric not in NON_LOCATABLE_METRICS}
    ranks = [catalog._SEVERITY_RANK.get(span.severity, 9) for span in spans]
    assert ranks == sorted(ranks)


def test_short_labels_keep_the_historic_four_and_fall_back_to_rule_label():
    assert catalog.flag_label("p_gaze") == "凝视动作"
    assert catalog.flag_label("p_colon_reveal") == "冒号揭示"
    assert catalog.flag_label("p_emotion_gesture") == "情绪配动作"
    assert catalog.flag_label("p_dialogue_explain") == "对白解释"
    assert catalog.flag_label("p_para_cv") == "段落长度过于整齐"


# ── 切句 parity（定位与标记句的口径不能漂移） ────────────────────────────


@pytest.mark.parametrize("sample", [
    "他笑了。“你来了。”她说。",
    "第一段。\n第二段！\n\n第三段？",
    "他停下来……然后转身。",
    "没有句末标点的结尾",
    "短句。 ”残引号在下一句。”",
    "“引号里的话。”他没说完。",
    "",
    "   ",
    "连续两个句号。。还有感叹号！",
    "甲。乙。丙。",
])
def test_sentence_spans_matches_deslop_guard_sentences(sample):
    """Deviation 3 的后果验证：两边是**两套实现**，所以 parity 才有证明力。"""
    rebuilt = [sample[start:end].strip() for start, end in catalog.sentence_spans(sample)]
    if " ”" in sample:
        # 已知边界（IMPLEMENTATION §1.4）：闭合引号前有空白时，拼出的句子不是
        # 连续切片，逐字复现不成立——只要求「没有句子丢失」。
        assert len(rebuilt) == len(deslop_guard._sentences(sample))
        return
    assert rebuilt == deslop_guard._sentences(sample)


def test_paragraph_spans_matches_paragraph_helper():
    for sample in (MEGA, PLAIN, "只有一段", "a\n\n\nb\n", ""):
        rebuilt = [sample[s:e].strip() for s, e in catalog.paragraph_spans(sample)]
        assert rebuilt == catalog._paragraphs(sample)


# ── A2：flagged_sentences 不看阈值，且向后兼容 ───────────────────────────


def test_flagged_sentences_ignores_thresholds():
    """`p_colon_reveal` 阈值 3，但 1 处冒号就必须被指认。"""
    text = "他看了一眼手机：三点整。"
    report = catalog.scan(text)
    colon = next(r for r in report["rules"] if r["id"] == "p_colon_reveal")
    assert colon["count"] == 1 and colon["exceeded"] is False
    flagged = deslop_guard.flagged_sentences(text)
    hit = next(item for item in flagged if item["rule_id"] == "p_colon_reveal")
    assert hit["label"] == "冒号揭示"
    assert hit["sentence"] == "他看了一眼手机：三点整。"
    # 阈值 3 没达到，但这句仍然被指认（`flagged_sentences` 不看阈值）
    assert report["rules"] and not any(
        r["exceeded"] for r in report["rules"] if r["id"] == "p_colon_reveal")


def test_flagged_sentences_keep_backward_compatible_keys():
    flagged = deslop_guard.flagged_sentences(MEGA)
    assert flagged
    assert len(flagged) <= 12
    for item in flagged:
        assert {"label", "sentence"} <= set(item)          # 既有键
        assert {"rule_id", "severity", "span", "paragraph"} <= set(item)  # 只增
        assert item["sentence"] in MEGA
        assert len(item["span"]) == 2 and item["span"][0] < item["span"][1]


def test_flagged_sentences_are_deduped_and_ordered_by_position():
    flagged = deslop_guard.flagged_sentences(MEGA, limit=50)
    keys = [(item["sentence"], item["rule_id"]) for item in flagged]
    assert len(keys) == len(set(keys))
    starts = [item["span"][0] for item in flagged]
    assert starts == sorted(starts)


def test_flagged_sentences_respects_limit_and_empty_input():
    assert deslop_guard.flagged_sentences("", limit=12) == []
    assert deslop_guard.flagged_sentences("   \n  ") == []
    assert len(deslop_guard.flagged_sentences(MEGA, limit=3)) == 3


# ── V2：判据只有一处实现 ─────────────────────────────────────────────────


def test_deslop_guard_no_longer_carries_its_own_rule_regexes():
    import pathlib

    source = pathlib.Path(deslop_guard.__file__).read_text(encoding="utf-8")
    for symbol in ("_GAZE_RE", "_BARE_COLON_RE", "_EMOTION_GESTURE_RE",
                   "_DIALOGUE_EXPLAIN_RE"):
        assert symbol not in source, symbol
    # 旧的四条硬编码正则删除后，`_label()` 也必须消失（`flag_label` 是另一回事）
    assert not re.search(r"^def _label\b", source, re.MULTILINE)
    # 护栏要用的对白切分正则与 strict 规则集必须保留
    assert "_DIALOGUE_RE" in source and "_STRICT_RULE_IDS" in source


def test_build_report_numbers_are_reproducible_from_scan():
    report = deslop_guard.build_report(MEGA)
    scan = catalog.scan(MEGA)
    exceeded = [r for r in scan["rules"] if r["exceeded"]]
    assert report["hits"] == len(exceeded)
    assert report["score"] == sum(r["count"] for r in exceeded)
    assert report["gaze_count"] == next(
        r["count"] for r in scan["rules"] if r["id"] == "p_gaze")
    assert {r["id"] for r in report["rules"]} == {r["id"] for r in exceeded}


# ── A3：parse_quality 透传 ───────────────────────────────────────────────


def test_parse_quality_passes_the_three_keys_through():
    raw = json.dumps({
        "repetition": {"verdict": "ok"},
        "deslop": {"mode": "rewrite", "rounds": 2, "stop_reason": "marginal_gain"},
        "ai_flavor_catalog": {"hits": [], "enforced": []},
        "implicit_ai_detection": {"calibration": {"status": "ok"}},
    }, ensure_ascii=False)
    quality = parse_quality(raw)
    assert quality["deslop"]["rounds"] == 2
    assert quality["ai_flavor_catalog"] == {"hits": [], "enforced": []}
    assert quality["implicit_ai_detection"]["calibration"]["status"] == "ok"


@pytest.mark.parametrize("raw", [None, "", "{}", "not json",
                                 json.dumps({"repetition": {"verdict": "ok"}}),
                                 json.dumps({"deslop": None, "ai_flavor_catalog": [],
                                             "implicit_ai_detection": "x"})])
def test_parse_quality_omits_the_keys_entirely_for_old_rows(raw):
    """「没测过」不能被读成「零问题」：键必须**整体缺席**。"""
    quality = parse_quality(raw)
    for key in ("deslop", "ai_flavor_catalog", "implicit_ai_detection"):
        assert key not in quality


# ── A4 / A7：多轮收敛与双向护栏 ──────────────────────────────────────────


class _Provider:
    """按顺序吐回复；用完返回空串（等同模型没输出）。"""

    def __init__(self, replies=()):
        self.replies = list(replies)
        self.calls = 0

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.replies.pop(0) if self.replies else ""


GAZE_LINES = ["他盯着门口。", "她盯着窗户。", "他盯着地板。",
              "她盯着水面。", "他盯着钟表。", "她盯着天花板。"]
GAZE_TEXT = "\n".join(GAZE_LINES)


def _drop_one_gaze(count: int) -> str:
    """把前 `count` 处「盯着」换成等长的「看向」（字数、段数、对白都不变）。"""
    lines = list(GAZE_LINES)
    for index in range(count):
        lines[index] = lines[index].replace("盯着", "看向")
    return "\n".join(lines)


def _project(plot_bible=None):
    return SimpleNamespace(id=1, plot_bible=plot_bible or {}, reference_novel_ids=None)


@pytest.fixture
def rewrite_mode(monkeypatch):
    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "rewrite")
    monkeypatch.setattr(settings, "deslop_min_hits", 1)
    monkeypatch.setattr(settings, "deslop_gaze_max", 99)
    monkeypatch.setattr(settings, "deslop_max_rounds", 3)
    monkeypatch.setattr(settings, "deslop_max_tokens_per_segment", 131072)
    monkeypatch.setattr(settings, "deslop_min_gain_ratio", 0.10)
    return settings


def test_adopts_improved_text_and_records_rounds(rewrite_mode):
    provider = _Provider([_drop_one_gaze(1), _drop_one_gaze(2), _drop_one_gaze(3)])
    text, info = engine._deslop_guard(None, _project(), provider, GAZE_TEXT,
                                      max_chars=None, chapter=None, summary="原摘要")
    assert text == _drop_one_gaze(3)
    assert info["rounds"] == 3
    assert info["stop_reason"] == "max_rounds"
    assert info["rewrite"]["applied"] is True
    assert info["before_score"] == 6 and info["after_score"] == 3
    assert [d["round"] for d in info["rounds_detail"]] == [1, 2, 3]
    assert all(d["applied"] for d in info["rounds_detail"])
    # 原稿留底（还原的载体）
    assert info["original_text"] == GAZE_TEXT
    assert info["original_summary"] == "原摘要"
    assert info["restored"] is False


def test_rejected_rewrite_keeps_the_original_and_stops_after_one_round(rewrite_mode):
    """V4：护栏拒绝 → 不改正文，且**不进入第 2 轮**。"""
    provider = _Provider([GAZE_TEXT, GAZE_TEXT, _drop_one_gaze(1)])
    text, info = engine._deslop_guard(None, _project(), provider, GAZE_TEXT,
                                      max_chars=None, chapter=None)
    assert text == GAZE_TEXT
    assert info["rounds"] == 0
    assert info["stop_reason"].startswith("guard_rejected:")
    assert info["rewrite"]["applied"] is False
    assert info["rounds_detail"] == [{
        "round": 1, "before_score": 6, "after_score": 6, "applied": False,
        "reason": info["rewrite"]["reason"], "attempt": info["rewrite"]["attempt"]}]
    assert provider.calls == 2          # 单轮内的 2 次尝试，仅此而已
    # 没改过正文 → 没有原稿可还原（还原端点会 409）
    assert "original_text" not in info


def test_marginal_gain_stops_the_loop(rewrite_mode, monkeypatch):
    monkeypatch.setattr(settings, "deslop_min_gain_ratio", 0.5)
    provider = _Provider([_drop_one_gaze(1), _drop_one_gaze(2)])
    text, info = engine._deslop_guard(None, _project(), provider, GAZE_TEXT,
                                      max_chars=None, chapter=None)
    assert text == _drop_one_gaze(1)     # 第 1 轮采纳（6→5），收益 1/6 < 0.5 → 停手
    assert info["rounds"] == 1
    assert info["stop_reason"] == "marginal_gain"
    assert info["original_text"] == GAZE_TEXT


def test_below_threshold_never_calls_the_model(rewrite_mode, monkeypatch):
    monkeypatch.setattr(settings, "deslop_min_hits", 50)
    provider = _Provider([_drop_one_gaze(1)])
    text, info = engine._deslop_guard(None, _project(), provider, GAZE_TEXT,
                                      max_chars=None, chapter=None)
    assert text == GAZE_TEXT and provider.calls == 0
    assert info["stop_reason"] == "below_threshold"
    assert info["rounds"] == 0 and info["rewrite"] is None
    assert info["skipped"].startswith("hits ")


def test_token_cap_stops_before_calling_the_model(rewrite_mode, monkeypatch):
    monkeypatch.setattr(settings, "deslop_max_tokens_per_segment", 4096)
    long_text = "\n".join(GAZE_LINES * 120)         # 720 段，token 估算远越 4096
    provider = _Provider([_drop_one_gaze(1)])
    text, info = engine._deslop_guard(None, _project(), provider, long_text,
                                      max_chars=None, chapter=None)
    assert text == long_text and provider.calls == 0
    assert info["stop_reason"] == "token_cap"


def test_report_mode_records_but_never_rewrites(rewrite_mode, monkeypatch):
    monkeypatch.setattr(settings, "deslop_mode", "report")
    provider = _Provider([_drop_one_gaze(1)])
    text, info = engine._deslop_guard(None, _project(), provider, GAZE_TEXT,
                                      max_chars=None, chapter=None)
    assert text == GAZE_TEXT and provider.calls == 0
    assert info["stop_reason"] == "report_only" and info["mode"] == "report"
    assert "original_text" not in info


def test_project_switch_overrides_the_global_setting(rewrite_mode, monkeypatch):
    monkeypatch.setattr(settings, "deslop_mode", "rewrite")
    text, info = engine._deslop_guard(
        None, _project({"deslop_mode": "off"}), _Provider([_drop_one_gaze(1)]),
        GAZE_TEXT, max_chars=None, chapter=None)
    assert (text, info) == (GAZE_TEXT, None)

    text, info = engine._deslop_guard(
        None, _project({"deslop_mode": "report"}), _Provider(),
        GAZE_TEXT, max_chars=None, chapter=None)
    assert info["mode"] == "report" and info["stop_reason"] == "report_only"


def test_disabled_engine_returns_none_info(rewrite_mode, monkeypatch):
    monkeypatch.setattr(settings, "deslop_enabled", False)
    text, info = engine._deslop_guard(None, _project(), _Provider(), GAZE_TEXT,
                                      max_chars=None, chapter=None)
    assert (text, info) == (GAZE_TEXT, None)


def test_deslop_info_is_json_serializable(rewrite_mode):
    provider = _Provider([_drop_one_gaze(1), _drop_one_gaze(2), _drop_one_gaze(3)])
    _, info = engine._deslop_guard(None, _project(), provider, GAZE_TEXT,
                                   max_chars=None, chapter=None)
    dumped = json.dumps(info, ensure_ascii=False)
    restored = json.loads(dumped)
    assert restored["rounds"] == 3 and restored["rewrite"]["applied"] is True


def test_last_round_rejection_after_adopted_rounds_keeps_rewrite_applied_false(rewrite_mode):
    """**已知口径（ARCH §2.4.3）**：`rewrite` 是「最后一轮」的单轮 info。

    前几轮已采纳、最后一轮被护栏拒绝时：`rounds > 0`、`original_text` 在、
    但 `rewrite.applied is False`。前端若用 `rewrite.applied` 判断「有没有改过
    正文」就会显示错（见 docs/QA-core3-batch1.md 的 QA-F2）。
    """
    provider = _Provider([_drop_one_gaze(1), _drop_one_gaze(2)])
    text, info = engine._deslop_guard(None, _project(), provider, GAZE_TEXT,
                                      max_chars=None, chapter=None)
    assert text == _drop_one_gaze(2)          # 正文确实被改过
    assert info["rounds"] == 2
    assert info["stop_reason"].startswith("guard_rejected:")
    assert info["rewrite"]["applied"] is False
    assert info["original_text"] == GAZE_TEXT  # 有原稿可还原


def test_n_rounds_without_convergence_keeps_the_original(rewrite_mode, monkeypatch):
    """A7 的「N 轮不收敛」分支：单轮内始终被护栏拒绝。"""
    monkeypatch.setattr(settings, "deslop_max_rounds", 1)
    provider = _Provider(["完全不相干的输出", GAZE_TEXT])
    text, info = engine._deslop_guard(None, _project(), provider, GAZE_TEXT,
                                      max_chars=None, chapter=None)
    assert text == GAZE_TEXT
    assert info["rounds"] == 0
    assert info["stop_reason"].startswith("guard_rejected:")
    assert len(info["rounds_detail"]) == 1


# ── A6：还原这一段 ───────────────────────────────────────────────────────

REWRITTEN = "陈默扣下手机。"
ORIGINAL = "陈默把手机扣在桌上，屏幕朝下。"
SUMMARY_NEW = "陈默收起了手机。"
SUMMARY_OLD = "陈默把手机扣在桌上。"


def _quality(**extra):
    deslop = {
        "mode": "rewrite", "rounds": 2, "stop_reason": "max_rounds",
        "rewrite": {"applied": True},
        "original_text": ORIGINAL, "original_summary": SUMMARY_OLD,
        "restored": False,
    }
    deslop.update(extra)
    return json.dumps({"repetition": {"verdict": "ok"}, "deslop": deslop},
                      ensure_ascii=False)


@pytest.fixture
def restore_env(monkeypatch):
    engine_ = create_engine("sqlite://", poolclass=StaticPool,
                            connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine_)
    factory = sessionmaker(engine_)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="海港", plot_bible={}),
            Project(id=2, title="别的书", plot_bible={}),
            Generation(id=1, project_id=1, segment_no=1, chapter_range="第1章",
                       text=REWRITTEN, summary=SUMMARY_NEW, quality_json=_quality()),
            Generation(id=2, project_id=1, segment_no=2, chapter_range="第2章",
                       text=REWRITTEN, summary=SUMMARY_NEW,
                       quality_json=_quality(original_summary=None)),
            Generation(id=3, project_id=1, segment_no=3, chapter_range="第3章",
                       text=REWRITTEN, summary=SUMMARY_NEW,
                       quality_json=json.dumps({"repetition": {"verdict": "ok"}})),
            Generation(id=4, project_id=2, segment_no=1, chapter_range="第1章",
                       text=REWRITTEN, summary=SUMMARY_NEW, quality_json=_quality()),
        ])
    app = FastAPI()
    app.include_router(deslop_router.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep
    calls: list[int] = []

    def fake_rebuild(db, project, provider):
        calls.append(project.id)
        return {"l2_created": [], "spine_updated": True}

    monkeypatch.setattr(engine, "rebuild_summary_tree", fake_rebuild)
    with TestClient(app) as http:
        yield http, factory, calls
    engine_.dispose()


def _post(http, gid=1, version=text_version(REWRITTEN)):
    return http.post(f"/api/projects/1/generations/{gid}/deslop-restore",
                     json={"expected_text_version": version})


def test_restore_reverts_text_and_summary_together_and_rebuilds(restore_env):
    http, factory, calls = restore_env
    response = _post(http)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["restored"] is True and body["generation_id"] == 1
    with factory() as db:
        gen = db.get(Generation, 1)
        assert gen.text == ORIGINAL
        assert gen.summary == SUMMARY_OLD
        quality = json.loads(gen.quality_json)
        assert quality["deslop"]["restored"] is True
        assert quality["deslop"]["restored_at"]
        assert quality["repetition"] == {"verdict": "ok"}       # 其它键不动
    assert body["text_version"] == text_version(ORIGINAL)
    assert calls == [1]


def test_restore_cannot_be_repeated(restore_env):
    http, factory, calls = restore_env
    assert _post(http).status_code == 200
    # 刷新后拿到新的 text_version 再点一次：这时才该撞「已经还原过」
    second = _post(http, version=text_version(ORIGINAL))
    assert second.status_code == 409
    assert "已经还原过" in second.json()["detail"]
    assert calls == [1]          # 第二次不再重建摘要树


def test_restore_rejects_a_stale_text_version(restore_env):
    http, factory, calls = restore_env
    response = _post(http, version=text_version("别的正文"))
    assert response.status_code == 409
    assert "正文已更新" in response.json()["detail"]
    with factory() as db:
        assert db.get(Generation, 1).text == REWRITTEN      # 一个字都没动
    assert calls == []


def test_restore_keeps_summary_when_original_summary_is_null(restore_env):
    http, factory, calls = restore_env
    assert _post(http, gid=2).status_code == 200
    with factory() as db:
        gen = db.get(Generation, 2)
        assert gen.text == ORIGINAL
        assert gen.summary == SUMMARY_NEW      # 原摘要为 NULL → 不动 summary
    assert calls == [1]


def test_restore_409_when_there_is_no_original_text(restore_env):
    http, factory, calls = restore_env
    response = _post(http, gid=3)
    assert response.status_code == 409
    assert "没有可还原" in response.json()["detail"]
    assert calls == []


def test_restore_rejects_cross_project_and_unknown_ids(restore_env):
    http, factory, calls = restore_env
    assert _post(http, gid=4).status_code == 404          # 别的书
    assert _post(http, gid=999).status_code == 404
    assert calls == []


def test_restore_validates_the_body(restore_env):
    http, factory, _ = restore_env
    bad = http.post("/api/projects/1/generations/1/deslop-restore",
                    json={"expected_text_version": "short"})
    assert bad.status_code == 422
    missing = http.post("/api/projects/1/generations/1/deslop-restore", json={})
    assert missing.status_code == 422


def test_deslop_mode_switch_round_trips_through_plot_bible(restore_env):
    http, factory, _ = restore_env
    default = http.get("/api/projects/1/deslop-mode").json()
    assert set(default["options"]) == {"off", "report", "rewrite"}
    assert default["mode"] in ("report", "rewrite")     # 未设过 → 回落全局配置
    for mode in ("off", "report", "rewrite"):
        response = http.put("/api/projects/1/deslop-mode", json={"mode": mode})
        assert response.status_code == 200, response.text
        assert response.json()["mode"] == mode
        assert http.get("/api/projects/1/deslop-mode").json()["mode"] == mode
        with factory() as db:
            assert db.get(Project, 1).plot_bible["deslop_mode"] == mode
    bad = http.put("/api/projects/1/deslop-mode", json={"mode": "always"})
    assert bad.status_code == 422
