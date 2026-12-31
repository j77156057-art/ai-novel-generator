# -*- coding: utf-8 -*-
"""连续性守卫：人物关系 / 金额 / 物件 / 截止时间的跨章冲突检测。"""
from __future__ import annotations

import json
import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.generation.continuity_guard import (  # noqa: E402
    ContinuityBlocked,
    build_ledger,
    check_continuity,
    continuity_rewrite_once,
    render_ledger_block,
)

NAMES = ["陈默", "林甜甜", "周大勇", "顾长生", "周小雨", "周晓"]


def _ledger(*chapters: str) -> dict:
    return build_ledger(
        [{"chapter": i + 1, "text": text} for i, text in enumerate(chapters)],
        known_names=NAMES,
    )


def test_wife_alive_vs_dead_is_conflict():
    ledger = _ledger(
        "第九天上午，周大勇道：“她妈陪着闺女。”",
        "第十天上午，周大勇道：“她妈走得早，我一个人带。”",
    )
    assert any(c["kind"] == "relation" and "妻子" in c["subject"]
               for c in ledger["conflicts"])


def test_surgery_fee_short_vs_full_is_conflict():
    ledger = _ledger(
        "周大勇道：“手术费还差八千。”",
        "周大勇道：“他先给了钱，手术费，全款，打到我卡上的。”",
    )
    assert any(c["kind"] == "money" for c in ledger["conflicts"])


def test_key_holder_conflict():
    ledger = _ledger(
        "陈默把后门钥匙揣进兜里。",
        "后门钥匙在林甜甜围裙兜里。",
    )
    assert any(c["kind"] == "item" and c["subject"] == "后门钥匙"
               for c in ledger["conflicts"])


def test_chapter_clock_deadline_and_travel():
    ledger = _ledger(
        "顾长生道：“03:00之前必须送到六号楼。”",
    )
    text = "\n".join([
        "第八天凌晨，两点五十一。",
        "陈默看了一眼手机。两点五十七。",
        "两点五十九。陈默说：“三点到了。”",
        "陈默跨上车：“我现在还有时间。”",
        "从这儿骑到城西六号楼，不堵车的话二十分钟。",
        "陈默拧了电门。他看了一眼手机：三点零一分。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    subjects = [c["subject"] for c in check["conflicts"]]
    assert "截止后仍称还有时间" in subjects
    assert "出发后赶不上截止" in subjects


def test_route_times_are_reference_not_clock():
    ledger = _ledger("顾长生道：“03:00之前必须送到六号楼。”")
    text = "\n".join([
        "第七天一早，六点四十。陈默到了站点。",
        "陈默说：“第一单，城西六号楼，下午两点十七。"
        "第二单，金鼎大厦后巷，四点零六。第三单，步行街东口，五点四十。”",
        "周大勇道：“走外环，二十分钟。”",
        "小票背面写着，03:00，殡仪馆旁边那条巷子。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert not [c for c in check["conflicts"] if c["kind"] == "clock"]


def test_printed_schedule_not_clock():
    ledger = _ledger("周大勇道：“八点进手术室。”")
    text = "\n".join([
        "第七天上午九点四十。",
        "他盯着那行打印字：周小雨，心外科，下周三，08:00。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert not [c for c in check["conflicts"] if c["kind"] == "clock"]


def test_early_morning_departure_misses_deadline():
    ledger = _ledger("顾长生道：“03:00之前必须送到六号楼。”")
    text = "\n".join([
        "第八天凌晨，两点五十一。",
        "陈默看了一眼手机。两点五十七。",
        "从这儿骑到城西六号楼，不堵车的话二十分钟。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert "出发后赶不上截止" in [c["subject"] for c in check["conflicts"]]


def test_countdown_display_not_clock():
    ledger = _ledger("陈默道：“我头顶还剩七天。”")
    text = "\n".join([
        "07:00:00:00。",
        "数字还在跳，06:58。",
        "数字跳得很慢。00:02:47。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert not [c for c in check["conflicts"] if c["kind"] == "clock"]


def test_standalone_countdown_numbers_not_clock():
    ledger = _ledger("陈默道：“我头顶还剩七天。”")
    text = "\n".join([
        "第四天下午两点四十。",
        "他看清了那人头顶的数字。",
        "07:42。",
        "七分四十二秒。数字在跳，一秒一秒往下掉。",
        "05:31。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert not [c for c in check["conflicts"] if c["kind"] == "clock"]


def test_reported_clock_not_current():
    ledger = _ledger("陈默道：“今晚去六号楼。”")
    text = "\n".join([
        "第六天傍晚六点四十。",
        "周大勇回了一条语音：“刚看了，四点零六。”",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert not [c for c in check["conflicts"] if c["kind"] == "clock"]


def test_travel_misses_local_deadline():
    ledger = _ledger("第六天傍晚六点四十，陈默在步行街。")
    text = ("他看了一眼手机，十九点零六。"
            "从步行街到市三院，最快也要二十多分钟；赶在七点半之前到医院。")
    check = check_continuity(text, ledger, chapter=2)
    assert "车程赶不上自定截止" in [c["subject"] for c in check["conflicts"]]


def test_travel_meets_local_deadline():
    ledger = _ledger("第六天傍晚六点四十，陈默在步行街。")
    text = ("他看了一眼手机，十九点零六。"
            "从步行街到市三院，最快也要二十多分钟；赶在七点四十之前到医院。")
    check = check_continuity(text, ledger, chapter=2)
    assert "车程赶不上自定截止" not in [c["subject"] for c in check["conflicts"]]


def test_surgery_at_eight_not_current():
    ledger = _ledger(
        "周大勇道：“八点进手术室，七点半就得到。”",
    )
    text = "\n".join([
        "第八天凌晨，两点五十一。",
        "顾长生道：“去了也进不了手术室。”",
        "陈默攥着车把：“他闺女在里面做手术——”",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert any(c["kind"] == "schedule" for c in check["conflicts"])


def test_future_surgery_reference_is_not_current():
    """「八点才进手术室」「进不了手术室」是计划/静态事实，不是当前正在手术。"""
    ledger = _ledger("周大勇道：“八点进手术室，七点半就得到。”")
    text = "\n".join([
        "第八天凌晨，四点二十分。",
        "林甜甜道：“八点才进手术室，你先别急。”",
        "陈默道：“手术室门口有门禁，进不去。”",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert not any(c["kind"] == "schedule" for c in check["conflicts"])


def test_clock_with_before_marker_is_deadline_not_current():
    """「十点前处理掉」是截止/计划，不能读成先发生 10:00、再叙述 08:33 的倒退。"""
    ledger = _ledger("顾长生道：“03:00之前必须送到六号楼。”")
    text = "\n".join([
        "八点半，甜甜奶茶。",
        "周大勇说十点前回来。",
        "陈默把手机从耳边拿下来。通话结束，八点三十三。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert "章内时间倒退" not in [c["subject"] for c in check["conflicts"]]


def test_quoted_question_clock_is_reference_not_current():
    """引号内的疑问句「三点？」是质疑小票时间，不是叙事当前时间。

    真机（项目 50 第 33 章）：「陈默把手机换了个手，问：“三点？”」被读成
    11:00 → 03:00 的章内倒退，整章被拦下，重写轮也修不掉（问题本身不存在）。
    """
    ledger = _ledger("顾长生道：“03:00之前必须送到六号楼。”")
    text = "\n".join([
        "十一点整，陈默站在巷口。",
        "陈默把手机换了个手，问：“三点？”",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert "章内时间倒退" not in [c["subject"] for c in check["conflicts"]]


def test_quoted_statement_clock_still_counts():
    """引号内的**陈述**（「三点到了」）仍是当前时间，不能被疑问句规则一并放过。"""
    ledger = _ledger("顾长生道：“03:00之前必须送到六号楼。”")
    text = "\n".join([
        "十一点整，陈默站在巷口。",
        "陈默说：“三点到了。”",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert "章内时间倒退" in [c["subject"] for c in check["conflicts"]]


def test_quoted_future_appointment_clock_is_reference_not_current():
    """Round 29：下午两点已到公司，人物后来说「两点，我准时到」是约定，
    不能被当成叙事当前 02:00 而报 14:00→02:00 的章内倒退。"""
    ledger = _ledger("下午两点，陈默到了公司。")
    text = "\n".join([
        "下午两点，陈默到了公司。",
        "陈小北看了她一眼，又看了王胖子一眼，把包带子紧了紧："
        "“两点，我准时到。”",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert "章内时间倒退" not in [c["subject"] for c in check["conflicts"]]

    # 其它未来约定同样不参与；引号内陈述「三点到了」仍参与（上一条测试）。
    text2 = "\n".join([
        "下午两点，陈默到了公司。",
        "陈默道：“我三点到。”",
    ])
    check2 = check_continuity(text2, ledger, chapter=2)
    assert "章内时间倒退" not in [c["subject"] for c in check2["conflicts"]]


def test_ledger_block_renders_money_stages():
    ledger = build_ledger(
        [{"chapter": 2, "text": "周大勇道：“手术费还差两万三。”"}],
        known_names=NAMES,
        canon_overrides={
            "money": {"周大勇手术费": "short"},
            "money_stages": [
                "三个月前差八万",
                "第二天差两万三（押金八千＋手术费一万五）",
                "第七天神秘人打八千，押金够了，手术费还差一万五",
            ],
        },
    )
    block = render_ledger_block(ledger)
    assert "手术费分阶段" in block
    assert "差一万五" in block


def test_ledger_block_renders_canon_and_conflict_ruling():
    ledger = _ledger(
        "第十二天，周大勇道：“我闺女周小雨，下周三手术。”",
        "周大勇道：“手术费还差八千。”",
        "周大勇道：“手术费全款，打到我卡上了。”",
        "周大勇道：“手术费还差一截。”",
    )
    block = render_ledger_block(ledger)
    assert "周小雨是周大勇的女儿" in block
    assert "以「还差钱」为准" in block


def test_travel_after_deadline_is_not_racing_it():
    """截止已过后的新行程（04:20 去殡仪馆）不该再拿 03:00 的送单截止判。"""
    ledger = _ledger("顾长生道：“03:00之前必须送到六号楼。”")
    text = "四点二十分，陈默骑上车往殡仪馆去，骑手说四十分钟。"
    check = check_continuity(text, ledger, chapter=2)
    assert not any(c["subject"] == "出发后赶不上截止"
                   for c in check["conflicts"])


def test_past_travel_duration_is_not_departure():
    ledger = _ledger("顾长生道：“03:00之前必须送到六号楼。”")
    text = "\n".join([
        "两点五十五，陈默到了城西六号楼。",
        "从巷口骑过来不到十分钟，他把保温箱放下。",
        "三点整，跑单群弹出已送达。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert not any(c["subject"] == "出发后赶不上截止"
                   for c in check["conflicts"])


def test_negated_meilai_deji_is_not_time_claim():
    """「没来得及收的纸箱」是否定式，不是「还有时间」。"""
    ledger = _ledger("顾长生道：“03:00之前必须送到六号楼。”")
    text = "八点零五分，巷口堆着没来得及收的纸箱。"
    check = check_continuity(text, ledger, chapter=2)
    assert not any(c["subject"] == "截止后仍称还有时间"
                   for c in check["conflicts"])


def test_deadline_equality_allows_just_in_time_wording():
    ledger = _ledger("顾长生道：“03:00之前必须送到六号楼。”")
    text = "\n".join([
        "两点五十七，陈默到了楼下。",
        "正好赶得上，他把保温箱推进电梯。",
        "三点整，跑单群弹出已送达。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert not any(c["subject"] == "截止后仍称还有时间"
                   for c in check["conflicts"])


def test_deadline_equality_still_flags_remaining_time():
    ledger = _ledger("顾长生道：“03:00之前必须送到六号楼。”")
    text = "三点整，陈默看了一眼手机，还有时间。"
    check = check_continuity(text, ledger, chapter=2)
    assert any(c["subject"] == "截止后仍称还有时间"
               for c in check["conflicts"])


class _FakeProvider:
    """最小 provider：`variant` 返回自身，`chat` 按顺序吐预设稿。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.replies.pop(0) if self.replies else ""


def _key_conflict_case():
    ledger = _ledger("陈默把后门钥匙揣进兜里。")
    text = "夜里两点，后门钥匙在林甜甜围裙兜里，陈默站在门口等了很久。"
    check = check_continuity(text, ledger, chapter=2)
    assert any(c["kind"] == "item" and c["severity"] == "high"
               for c in check["conflicts"])
    return ledger, text, check


def test_continuity_rewrite_accepts_only_when_high_drops():
    ledger, text, check = _key_conflict_case()
    fixed = "夜里两点，后门钥匙在陈默兜里，陈默站在门口等了很久，没有走。"
    provider = _FakeProvider([fixed])
    got, info = continuity_rewrite_once(
        provider, text, check, ledger, max_chars=3000, chapter=2)
    assert info["applied"] is True
    assert info["after_high"] < info["before_high"]
    assert got == fixed


def test_continuity_rewrite_rejects_shrunk():
    ledger, text, check = _key_conflict_case()
    provider = _FakeProvider(["后门钥匙在陈默兜里。", "后门钥匙在陈默兜里。"])
    got, info = continuity_rewrite_once(
        provider, text, check, ledger, max_chars=3000, chapter=2)
    assert info["applied"] is False
    assert got == text
    assert "字数越界" in info["reason"]


def test_continuity_rewrite_rejects_no_improvement():
    ledger, text, check = _key_conflict_case()
    provider = _FakeProvider([text, text])
    got, info = continuity_rewrite_once(
        provider, text, check, ledger, max_chars=3000, chapter=2)
    assert info["applied"] is False
    assert got == text
    assert "high 未下降" in info["reason"]


def test_continuity_blocked_to_dict_shape():
    _, _, check = _key_conflict_case()
    exc = ContinuityBlocked(
        segment_no=2, label="第2章", check=check,
        rewrite={"applied": False, "reason": "high 未下降"},
    )
    payload = exc.to_dict()
    assert payload["status"] == "blocked"
    assert payload["blocked_by"] == "continuity_conflict"
    assert payload["segment_no"] == 2
    assert payload["chapter_label"] == "第2章"
    assert payload["high"] >= 1
    assert payload["conflicts"]
    assert "continuity" in str(exc) or "连续性" in str(exc)


def test_report_mode_does_not_rewrite_or_raise(monkeypatch):
    from types import SimpleNamespace

    from app.generation import engine

    ledger, text, _ = _key_conflict_case()
    monkeypatch.setattr(
        engine, "_continuity_ledger", lambda *a, **k: (ledger, None))
    monkeypatch.setattr(
        engine.settings, "continuity_guard_mode", "report", raising=False)
    provider = _FakeProvider([])
    project = SimpleNamespace(id=1, plot_bible={})
    got, info = engine._apply_continuity_guard(
        None, project, provider, text,
        chapter=2, max_chars=3000, segment_no=2, label="第2章")
    assert got == text
    assert info["mode"] == "report"
    assert info["enforced"] is False
    assert provider.calls == 0


def test_guard_info_rewrite_may_be_none(monkeypatch):
    """无 high 时不发起改写，`info["rewrite"]` 必须是 None 且调用方不能崩。"""
    from types import SimpleNamespace

    from app.generation import engine

    ledger = _ledger("陈默把后门钥匙揣进兜里。")
    monkeypatch.setattr(
        engine, "_continuity_ledger", lambda *a, **k: (ledger, None))
    monkeypatch.setattr(
        engine.settings, "continuity_guard_mode", "rewrite", raising=False)
    project = SimpleNamespace(id=1, plot_bible={})
    text = "夜里两点，陈默站在楼下等。"
    got, info = engine._apply_continuity_guard(
        None, project, _FakeProvider([]), text,
        chapter=2, max_chars=3000, segment_no=2, label="第2章")
    assert got == text
    assert info["rewrite"] is None
    assert ((info or {}).get("rewrite") or {}).get("applied") is None


def test_guard_downgrade_policy_saves_text_with_flag(monkeypatch):
    """Round69：硬冲突 policy=downgrade 时保存正文 + quality 标记，不丢整章。"""
    from types import SimpleNamespace

    from app.generation import engine

    ledger, text, _ = _key_conflict_case()
    monkeypatch.setattr(
        engine, "_continuity_ledger", lambda *a, **k: (ledger, None))
    monkeypatch.setattr(engine.settings, "continuity_guard_mode", "block",
                        raising=False)
    monkeypatch.setattr(engine.settings, "continuity_hard_conflict_policy",
                        "downgrade", raising=False)
    project = SimpleNamespace(id=1, plot_bible={})
    got, info = engine._apply_continuity_guard(
        None, project, _FakeProvider([]), text,
        chapter=2, max_chars=3000, segment_no=2, label="第2章",
        fast_mode=True,
    )
    assert got == text
    assert info["downgraded"] is True
    assert info["final_high"] >= 1
    assert info["hard_conflict_policy"] == "downgrade"


def test_guard_default_policy_still_blocks(monkeypatch):
    """默认 policy=block 行为不变：仍有 high → 抛 ContinuityBlocked。"""
    from types import SimpleNamespace

    from app.generation import engine

    ledger, text, _ = _key_conflict_case()
    monkeypatch.setattr(
        engine, "_continuity_ledger", lambda *a, **k: (ledger, None))
    monkeypatch.setattr(engine.settings, "continuity_guard_mode", "block",
                        raising=False)
    monkeypatch.setattr(engine.settings, "continuity_hard_conflict_policy",
                        "block", raising=False)
    project = SimpleNamespace(id=1, plot_bible={})
    with pytest.raises(ContinuityBlocked):
        engine._apply_continuity_guard(
            None, project, _FakeProvider([]), text,
            chapter=2, max_chars=3000, segment_no=2, label="第2章",
            fast_mode=True,
        )


def test_item_name_is_not_treated_as_person():
    """物品名（杯/黑伞/小票）不能被当成人名参与持有人解析。

    真机第 34 章：台账里「杯」的持有人是陈默，但 `check_continuity` 把物品名
    「黑伞」也塞进了 known 人名表，于是「杯在他怀里」的代词规则把 recent_names
    里的「黑伞」认成持有人，报出 high 冲突「杯（台账陈默，本章黑伞）」，
    整章重写被拦下、无法落库。
    """
    ledger = _ledger(
        "陈默把空杯揣进怀里，往福安巷赶。",
        "林甜甜从门缝里伸手，他把杯递过去。",
    )
    assert "杯" in (ledger.get("items") or {})
    text = (
        "陈默弯腰钻进去，膝盖咔了一声。\n"
        "巷口那把黑伞不见了，连个伞尖印子都没剩。\n"
        "陈默把怀里那只空杯掏出来，杯身还带着体温。\n"
    )
    res = check_continuity(text, ledger, chapter=3)
    item_high = [
        c for c in res["conflicts"]
        if c["kind"] == "item" and c["severity"] == "high"
    ]
    assert item_high == [], f"物品名被误当人名：{item_high}"


def test_quoted_deadline_zero_hour_is_reference():
    """引号内的「挂到零点」是截止时间，不是叙事当前时间。

    真机第 34 章：顾长生说「挂到零点，就不是记名的事了」，被读成章内
    11:30 → 00:00 的倒退，整章重写被拦下、无法落库。
    """
    ledger = _ledger("十一点半，陈默在甜甜奶茶后门被林甜甜放进后厨。")
    text = "\n".join([
        "十一点半，陈默把空杯扣在台面上。",
        "“不送，名就一直挂你头上。”顾长生说，“挂到零点，就不是记名的事了。”",
        "陈默没说话，把杯往怀里一塞。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    clock_high = [
        c for c in check["conflicts"]
        if c["kind"] == "clock" and c["severity"] == "high"
    ]
    assert clock_high == [], f"引号内截止时间被误判：{clock_high}"


def test_date_qualified_clock_is_reference():
    """带「X号」日期的钟点是绝对时间戳，不参与章内单调性比较。

    真机第 34 章：人物念杯底日期「十七号二十三点，十八号零点」，被读成
    章内 23:00 → 00:00 的倒退，整章重写被拦下、无法落库。
    """
    ledger = _ledger("十一点整，陈默把杯递过去。")
    text = "\n".join([
        "十一点半，陈默把空杯扣在台面上。",
        "“十七号二十三点，”他念，“十八号零点。”",
        "陈默没说话，把杯往怀里一塞。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    clock_high = [
        c for c in check["conflicts"]
        if c["kind"] == "clock" and c["severity"] == "high"
    ]
    assert clock_high == [], f"带日期的钟点被误判：{clock_high}"


def test_location_number_is_not_date_clock():
    """「三号厅 / 五号楼」是地点编号，不能被当成「X号 + 钟点」的日期前缀。"""
    ledger = _ledger("十一点整，陈默把杯递过去。")
    text = "\n".join([
        "十一点半，陈默进了三号厅。",
        "两点整，他又出来。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    clock_high = [
        c for c in check["conflicts"]
        if c["kind"] == "clock" and c["severity"] == "high"
    ]
    assert clock_high, "地点编号不该豁免真实的时间倒退"


def test_next_day_marker_resets_clock_monotonicity():
    """「下午两点 → 第二天/次日凌晨一点四十五」是跨天，不是章内倒退。"""
    ledger = _ledger("陈默在修车行算账。")
    for marker in ("第二天", "次日", "翌日"):
        text = "\n".join([
            "下午两点，陈默在店里算账。",
            f"{marker}凌晨一点四十五，陈默被电话吵醒。",
        ])
        check = check_continuity(text, ledger, chapter=2)
        assert "章内时间倒退" not in [c["subject"] for c in check["conflicts"]], (marker, check["conflicts"])


def test_absolute_day_marker_resets_clock_monotonicity():
    ledger = _ledger("陈默在修车行算账。")
    text = "\n".join([
        "第五天下午两点，陈默在店里算账。",
        "第六天凌晨一点四十五，陈默被电话吵醒。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert "章内时间倒退" not in [c["subject"] for c in check["conflicts"]]


def test_same_day_clock_regression_still_flags():
    ledger = _ledger("陈默在修车行算账。")
    text = "\n".join([
        "下午两点，陈默在店里算账。",
        "当天凌晨一点四十五，陈默被电话吵醒。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert "章内时间倒退" in [c["subject"] for c in check["conflicts"]]


def test_day_marker_survives_blank_paragraphs_and_still_flags_same_day():
    """空段不改变段落编号口径；跨天后同一 effective day 内的倒退仍要报。"""
    ledger = _ledger("陈默在修车行算账。")
    text = "\n\n".join([
        "下午两点，陈默在店里算账。",
        "第二天上午十点，陈默去医院送饭。",
        "凌晨一点四十五，陈默被电话吵醒。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    clocks = [c for c in check["conflicts"] if c["subject"] == "章内时间倒退"]
    assert [(c["canon"], c["got"]) for c in clocks] == [("10:00", "01:45")]


def test_clock_conflict_evidence_keeps_both_anchors_when_time_is_late_in_paragraph():
    """长段落后半段的钟点必须进入证据，且保留前一个时间锚点（R33 复核缺口）。"""
    ledger = _ledger("陈默在修车行算账。")
    prefix = "他沿着长街慢慢走，路灯一盏一盏往后退，脑子里反复盘算着店里的账。" * 4
    text = "\n".join([
        "下午两点，陈默在店里算账。",
        prefix + "01:01，陈默推门进来。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    clocks = [c for c in check["conflicts"] if c["subject"] == "章内时间倒退"]
    assert clocks, check["conflicts"]
    conflict = clocks[0]
    assert "01:01" in conflict["evidence"]
    assert "下午两点" in conflict["prev_evidence"]
    assert conflict["paragraph"] == 2
    assert conflict["prev_paragraph"] == 1


def test_continuity_blocked_keeps_candidate_for_diagnostics_but_not_api_payload():
    _, _, check = _key_conflict_case()
    exc = ContinuityBlocked(
        segment_no=2, label="第2章", check=check,
        candidate_text="这是失败候选正文，不应进入 422。",
        diagnostics={"plot_fulfillment": {"status": "reported"}},
    )
    assert exc.candidate_text == "这是失败候选正文，不应进入 422。"
    assert exc.diagnostics["plot_fulfillment"]["status"] == "reported"
    payload = json.dumps(exc.to_dict(), ensure_ascii=False)
    assert "失败候选正文" not in payload


def test_plan_hypothetical_and_chat_appointment_times_are_reference():
    """R34 真机误报：盘算/假设/约定里的钟点不是章内当前时间。"""
    ledger = _ledger("凌晨四点四十，陈默到了公司。")
    text = "\n".join([
        "凌晨四点四十，陈默到了公司。",
        "苏晴：我管你去死。老地方，七点，迟到一分钟我点最贵的菜。",
        "他脑子里开始盘算：搬一车瓷砖二百，干完差不多六点半，紧赶慢赶能赶上七点，要是活儿多，能不能多搬一车？",
        "“七点半，你干完这车歇会儿，七点半过来就行。”",
        "七点半。陈默心里咯噔一下，苏晴约的七点，他要是干到七点半，那顿饭就彻底泡汤了。"
        "他掏出手机看了一眼，五点五十，搬完这车差不多六点半，赶过去正好七点，但要是接了晚上那趟，就得放苏晴鸽子。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    assert "章内时间倒退" not in [c["subject"] for c in check["conflicts"]], check["conflicts"]


def test_actual_time_after_plan_clause_still_counts():
    """不能把计划句之后的真实当前时间一并放过。"""
    ledger = _ledger("下午两点，陈默到了公司。")
    text = "\n".join([
        "下午两点，陈默到了公司。",
        "他盘算着七点去吃饭，掏出手机看了一眼，五点五十。",
    ])
    check = check_continuity(text, ledger, chapter=2)
    clocks = [c for c in check["conflicts"] if c["subject"] == "章内时间倒退"]
    assert [(c["canon"], c["got"]) for c in clocks] == [("14:00", "05:50")]
