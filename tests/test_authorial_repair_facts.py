# -*- coding: utf-8 -*-
"""Round 13：自动返修闭环、证据定位修复、账本降噪、事实账本、卷权重与母题上限。"""
from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402

from app.authoriality import acceptance as A  # noqa: E402
from app.authoriality import contract as C  # noqa: E402
from app.authoriality.context import (  # noqa: E402
    build_soft_selection,
    prepare_authorial_context,
    render_authorial_block,
    resolve_current_volume,
)
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.generation import engine as E  # noqa: E402
from app.models import Project  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _project(db, title="r13") -> Project:
    project = Project(
        title=f"authorial-round13-test-{title}",
        target_length=5000, generation_length=1800, mode="quick", status="created",
        genre="悬疑", premise="雨夜渡口，两个人都不肯先开口。", reference_novel_ids=[],
        plot_bible={"characters": [
            {"name": "老周"}, {"name": "阿宁"}, {"name": "陈伯"}, {"name": "陈屿"}, {"name": "老陈"},
        ]},
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _policy(**over):
    data = {
        "chapter": 6, "chapter_role": "finale", "closure_level": "high",
        "linger_budget": 0.7, "focus_count": 2,
        "required_change": "老周把修好的收音机交给阿宁，两人并肩坐在门槛上听雨。",
        "must_not": ["不得重新出现已烧毁的船票", "不得追加新的悬念"],
        "ending_action": "老周把修好的收音机交给阿宁，两人并肩坐在门槛上听雨。",
        "expected_revision": 0,
    }
    data.update(over)
    return A.normalize_policy(data)


def _normal_policy(**over):
    return _policy(
        chapter_role="normal", closure_level="medium", required_change=None,
        must_not=[], ending_action=None, **over,
    )


FINALE_TEXT = "两人并肩坐在门槛上听雨，谁也没有再提明天。"
REPAIRED_TEXT = (
    "雨停之前，老周把修好的收音机交给阿宁，说：“修不好也听。”阿宁接过，坐到门槛上，"
    "把线头理好，又把桌上的搪瓷杯挪开。\n"
    "两人并肩坐在门槛上听雨，谁也没有再提明天，雨声把船屋的旧铁皮顶敲得很轻。"
)


class ScriptedProvider:
    def __init__(self, *, audits: list[str | Exception] | None = None,
                 repairs: list[str | Exception] | None = None,
                 evidence: list[str | Exception] | None = None) -> None:
        self.audits = list(audits or [])
        self.repairs = list(repairs or [])
        self.evidence = list(evidence or [])
        self.calls: list[tuple[str, str, dict]] = []
        self.summaries: list[str] = []

    def chat(self, system: str, user: str, constraints: dict | None = None, **kwargs) -> str:
        self.calls.append((system, user, kwargs))
        queue = self.audits
        if "定向返修编辑" in system:
            queue = self.repairs
        elif "证据定位修复回合" in system:
            queue = self.evidence
        if not queue:
            raise RuntimeError("scripted queue exhausted")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def summarize(self, text: str) -> str:
        self.summaries.append(text)
        return "返修摘要"


def _raw(**over):
    data = {
        "must_not_results": [], "required_change_check": None,
        "state_events": [], "prior_state_checks": [],
        "focus_usage": [], "fact_events": [], "prior_fact_checks": [],
        "finale_gate": None,
    }
    data.update(over)
    return data


def _passing_raw_for(text: str = FINALE_TEXT, policy: dict | None = None, quote: str | None = None) -> dict:
    policy = policy or _policy()
    last = A.last_paragraph(text)
    q = quote or (last if len(last) <= 120 else last[:80])
    if q not in text:
        q = text[-30:]
    must_not = [
        {"id": f"must_not_{i:03d}", "status": "satisfied", "evidence": q}
        for i in range(1, len(policy.get("must_not") or []) + 1)
    ]
    finale = None
    if policy.get("finale"):
        finale = {
            key: {"status": "passed", "evidence": last if key == "ending_action" else q, "reason": ""}
            for key in A.FINALE_KEYS
        }
    return _raw(
        must_not_results=must_not,
        required_change_check=(
            {"status": "satisfied", "evidence": q} if policy.get("required_change") else None
        ),
        finale_gate=finale,
    )


# ---------------------------------------------------------------------------
# 1) 账本降噪
# ---------------------------------------------------------------------------


def test_state_noise_filter_drops_people_everyday_actions_and_noisy_states():
    text = (
        "陈屿把一碗鱼丸汤端给老陈。老周把收音机插头拔了，船屋门关着。"
        "阿宁手腕上的旧伤已经结痂。陈伯把旧怀表交给老周。旧信被拆开。上弦记录本烧成了灰。"
    )
    raw = _raw(state_events=[
        {"subject": "陈屿", "category": "object", "action": "handed_over", "resulting_state": "端汤",
         "evidence": "陈屿把一碗鱼丸汤端给老陈"},
        {"subject": "鱼丸汤", "category": "object", "action": "handed_over", "resulting_state": "递给老陈",
         "evidence": "陈屿把一碗鱼丸汤端给老陈"},
        {"subject": "收音机插头", "category": "object", "action": "power_off", "resulting_state": "拔下",
         "evidence": "老周把收音机插头拔了"},
        {"subject": "船屋门", "category": "place", "action": "closed", "resulting_state": "关着",
         "evidence": "船屋门关着"},
        {"subject": "阿宁手腕旧伤", "category": "body", "action": "healed", "resulting_state": "结痂",
         "evidence": "阿宁手腕上的旧伤已经结痂"},
        {"subject": "旧怀表", "category": "object", "action": "handed_over", "resulting_state": "交给老周",
         "evidence": "陈伯把旧怀表交给老周"},
        {"subject": "旧信", "category": "object", "action": "opened", "resulting_state": "已拆开",
         "evidence": "旧信被拆开"},
        {"subject": "上弦记录本", "category": "object", "action": "burned", "resulting_state": "已烧毁",
         "evidence": "上弦记录本烧成了灰"},
    ])
    report = A.normalize_report(
        raw, text=text, chapter=6, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
        known_people=["陈屿", "老陈", "老周", "阿宁", "陈伯"],
        contract_texts=["旧怀表", "旧信", "上弦记录本"],
    )
    actions = {row["subject"]: row["action"] for row in report["state_events"]}
    assert actions["陈屿"] == "other"
    assert actions["鱼丸汤"] == "other"
    assert actions["收音机插头"] == "other"
    assert actions["船屋门"] == "other"
    assert actions["阿宁手腕旧伤"] == "healed"
    assert actions["旧怀表"] == "handed_over"
    assert actions["旧信"] == "opened"
    assert actions["上弦记录本"] == "burned"
    ledger_subjects = {row["subject"] for row in report["ledger_after"]}
    assert ledger_subjects == {"阿宁手腕旧伤", "旧怀表", "旧信", "上弦记录本"}
    assert report["continuity_passed"] is True


# ---------------------------------------------------------------------------
# 2) 事实账本
# ---------------------------------------------------------------------------


PRIOR_FACTS = [
    {"entry_id": "fact_5_01", "category": "time", "subject": "试镜日期", "value": "明天下午",
     "holder": "", "speaker": "", "chapter": 5, "evidence": "试镜定在明天下午。"},
    {"entry_id": "fact_5_02", "category": "number", "subject": "改记录时长", "value": "20分钟",
     "holder": "", "speaker": "", "chapter": 5, "evidence": "改记录只花了二十分钟。"},
    {"entry_id": "fact_5_03", "category": "testimony", "subject": "那晚是否在船上", "value": "不在",
     "holder": "", "speaker": "老周", "chapter": 5, "evidence": "老周说那晚他不在船上。"},
    {"entry_id": "fact_5_04", "category": "location", "subject": "老周", "value": "船屋",
     "holder": "", "speaker": "", "chapter": 5, "evidence": "老周一直待在船屋。"},
    {"entry_id": "fact_5_05", "category": "custody", "subject": "旧表", "value": "老周", "holder": "老周",
     "speaker": "", "chapter": 5, "evidence": "旧表由老周收着。"},
]


def test_fact_ledger_detects_time_number_testimony_location_drift_and_custody_transfer():
    text = (
        "阿宁说试镜改到后天。老周说改记录花了三十分钟。老周说那晚他在船上。"
        "老周去了码头。老周把旧表交给阿宁，阿宁把旧表收进布包。"
    )
    raw = _raw(
        state_events=[{
            "subject": "旧表", "category": "object", "action": "handed_over",
            "resulting_state": "交给阿宁", "evidence": "老周把旧表交给阿宁",
        }],
        fact_events=[
            {"category": "time", "subject": "试镜日期", "value": "后天", "evidence": "阿宁说试镜改到后天"},
            {"category": "number", "subject": "改记录时长", "value": "30分钟", "evidence": "老周说改记录花了三十分钟"},
            {"category": "testimony", "subject": "那晚是否在船上", "speaker": "老周", "value": "在船上",
             "evidence": "老周说那晚他在船上"},
            {"category": "location", "subject": "老周", "value": "码头", "evidence": "老周去了码头"},
            {"category": "custody", "subject": "旧表", "holder": "阿宁", "value": "阿宁",
             "evidence": "老周把旧表交给阿宁"},
        ],
        prior_fact_checks=[
            {"entry_id": "fact_5_01", "status": "consistent", "evidence": "阿宁说试镜改到后天"},
            {"entry_id": "fact_5_02", "status": "updated", "evidence": "老周说改记录花了三十分钟"},
            {"entry_id": "fact_5_03", "status": "contradicted", "evidence": "老周说那晚他在船上"},
            {"entry_id": "fact_5_04", "status": "consistent", "evidence": "老周去了码头"},
            {"entry_id": "fact_5_05", "status": "consistent", "evidence": "老周把旧表交给阿宁"},
        ],
    )
    report = A.normalize_report(
        raw, text=text, chapter=6, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=PRIOR_FACTS, focus_entries=[], audits=[],
        known_people=["老周", "阿宁"],
    )
    checks = {c["entry_id"]: c for c in report["prior_fact_checks"]}
    # 时间/数字在无明确 updated 时不能静默改账；即使 LLM 写 consistent 也降为 uncertain。
    # Round 18：位置事件带已验证的人物移动原文（“老周去了码头”）时允许确定性 updated。
    assert checks["fact_5_01"]["status"] == "uncertain"
    assert checks["fact_5_02"]["status"] == "updated"
    assert checks["fact_5_03"]["status"] == "contradicted"
    assert checks["fact_5_04"]["status"] == "updated"
    assert checks["fact_5_04"]["source"] == "deterministic_fact_update"
    # 交出物有明确 handed_over 证据 + 新持有人 → 自动 updated。
    assert checks["fact_5_05"]["status"] == "updated"
    ledger = {row["entry_id"]: row for row in report["fact_ledger_after"]}
    assert ledger["fact_5_01"]["value"] == "明天下午"  # 未确认更新，保留旧账
    assert ledger["fact_5_02"]["value"] == "30分钟"
    assert ledger["fact_5_03"]["value"] == "不在"
    assert ledger["fact_5_04"]["value"] == "码头"
    assert ledger["fact_5_05"]["holder"] == "阿宁"
    assert report["fact_continuity_passed"] is False
    assert report["continuity_passed"] is False
    codes = {b["code"] for b in report["blocking"]}
    assert {"fact_contradicted", "fact_uncertain"} <= codes
    delivery = A.build_delivery(True, report)
    assert delivery["continuity_passed"] is False
    assert delivery["final_delivery_passed"] is False
    # 状态账本也记录了旧表交出
    assert any(row["subject"] == "旧表" and row["action"] == "handed_over" for row in report["ledger_after"])


def test_fact_ledger_all_consistent_or_updated_passes_and_invalid_evidence_blocks():
    text = "阿宁说试镜改到明天下午。老周说改记录花了二十分钟。老周说那晚他不在船上。老周留在船屋。旧表由老周收着。"
    raw = _raw(
        fact_events=[
            {"category": "time", "subject": "试镜日期", "value": "明天下午", "evidence": "阿宁说试镜改到明天下午"},
            {"category": "number", "subject": "改记录时长", "value": "20分钟", "evidence": "老周说改记录花了二十分钟"},
            {"category": "testimony", "subject": "那晚是否在船上", "speaker": "老周", "value": "不在",
             "evidence": "老周说那晚他不在船上"},
            {"category": "location", "subject": "老周", "value": "船屋", "evidence": "老周留在船屋"},
            {"category": "custody", "subject": "旧表", "holder": "老周", "evidence": "旧表由老周收着"},
        ],
        prior_fact_checks=[
            {"entry_id": f"fact_5_{i:02d}", "status": "consistent", "evidence": ev}
            for i, ev in enumerate([
                "阿宁说试镜改到明天下午", "老周说改记录花了二十分钟", "老周说那晚他不在船上",
                "老周留在船屋", "旧表由老周收着",
            ], 1)
        ],
    )
    report = A.normalize_report(
        raw, text=text, chapter=6, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=PRIOR_FACTS, focus_entries=[], audits=[],
    )
    assert report["fact_continuity_passed"] is True
    assert report["continuity_passed"] is True
    assert not any(b["code"].startswith("fact_") for b in report["blocking"])

    bad = _raw(fact_events=[{
        "category": "time", "subject": "试镜日期", "value": "后天", "evidence": "这句话不存在于正文",
    }])
    report_bad = A.normalize_report(
        bad, text=text, chapter=6, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert report_bad["fact_continuity_passed"] is False
    assert any(b["code"] == "fact_event_evidence_invalid" for b in report_bad["blocking"])
    assert report_bad["fact_ledger_after"] == []


def test_fact_not_referenced_stays_non_blocking_even_when_character_appears():
    # 主角/说话人名字在段落里出现，不等于前序某条具体事实被提及；
    # 多章链里不能因此把每条旧事实都判 uncertain 阻断（默认链路实测 52/53 误杀）。
    text = "老周又提起旧表，说试镜日期改到后天。"
    raw = _raw(prior_fact_checks=[
        {"entry_id": "fact_5_05", "status": "not_referenced"},
        {"entry_id": "fact_5_02", "status": "uncertain", "evidence": "",
         "reason": "本章未提及改记录时长，无法核对。"},
    ])
    report = A.normalize_report(
        raw, text=text, chapter=6, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[PRIOR_FACTS[4], PRIOR_FACTS[1]],
        focus_entries=[], audits=[],
    )
    checks = {c["entry_id"]: c for c in report["prior_fact_checks"]}
    assert checks["fact_5_05"]["status"] == "not_referenced"
    assert checks["fact_5_02"]["status"] == "not_referenced"
    assert report["fact_continuity_passed"] is True
    assert not any(b["code"].startswith("fact_") for b in report["blocking"])


def test_fact_updated_without_quote_is_downgraded_to_uncertain_and_blocks():
    text = "老周又提起旧表，说试镜日期改到后天。"
    raw = _raw(prior_fact_checks=[
        {"entry_id": "fact_5_01", "status": "updated", "evidence": "不存在的证据"},
    ])
    report = A.normalize_report(
        raw, text=text, chapter=6, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[PRIOR_FACTS[0]],
        focus_entries=[], audits=[],
    )
    checks = {c["entry_id"]: c for c in report["prior_fact_checks"]}
    assert checks["fact_5_01"]["status"] == "uncertain"
    assert report["fact_continuity_passed"] is False
    assert any(b["code"] in ("fact_uncertain", "fact_evidence_invalid") for b in report["blocking"])


def test_fact_materiality_tolerates_paraphrase_and_extension_but_catches_day_and_number_changes():
    assert not A._fact_changed_materially(
        "time", {"value": "明天下午潮退之前全部洗出来"}, {"value": "明天下午潮退之前能弄完"}
    )
    assert not A._fact_changed_materially(
        "time", {"value": "明早七点的车"}, {"value": "明早七点的车，后天回来"}
    )
    assert A._fact_changed_materially(
        "time", {"value": "明天下午"}, {"value": "后天"}
    )
    assert A._fact_changed_materially(
        "number", {"value": "20分钟"}, {"value": "三十分钟"}
    )
    assert not A._fact_changed_materially(
        "number", {"value": "20分钟"}, {"value": "二十分钟"}
    )
    # 口供长句由 LLM 判是否改口，不做字符串级确定性覆盖。
    assert not A._fact_changed_materially(
        "testimony", {"value": "阿菱说胶卷是陈母七年前交给她保管"},
        {"value": "阿菱承认七年前收下胶卷一直收着"},
    )


# ---------------------------------------------------------------------------
# 3) 母题上限、冷却与窗口上限
# ---------------------------------------------------------------------------


def test_motif_overuse_blocks_authorial_and_extends_cooldown():
    text = "旧收音机的沙沙声又响了。老周修旧收音机，旧收音机却只有沙沙声；他拍旧收音机，旧收音机没反应。"
    raw = _raw(focus_usage=[{
        "entry_id": "ae_a", "used": True, "changed_since_last": True,
        "mention_count": 5, "overused": False, "evidence": "旧收音机",
        "change_note": "同上章一样只是沙沙声",
    }])
    report = A.normalize_report(
        raw, text=text, chapter=6, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[],
        focus_entries=[{"entry_id": "ae_a", "kind": "obsession", "text": "旧收音机的沙沙声"}],
        audits=[], motif_cap=3,
    )
    usage = report["focus_usage"][0]
    assert usage["used"] is True
    assert usage["mention_count"] == 5
    assert usage["overused"] is True
    assert usage["repeat_only"] is True
    assert report["authorial_passed"] is False
    assert any(b["code"] == "motif_cap_exceeded" for b in report["blocking"])
    delivery = A.build_delivery(True, report)
    assert delivery["authorial_passed"] is False
    assert delivery["final_delivery_passed"] is False
    cooldown = A.focus_cooldown_state([report])
    assert cooldown["ae_a"]["overused"] is True
    assert cooldown["ae_a"]["cooldown_until_chapter"] == 8  # 第 6 章使用；复读/超限冷却到第 8 章


def test_motif_overuse_uses_deterministic_count_when_mention_count_known():
    """Round14：计数已知时 overused 只由 > motif_cap 决定，不信模型自相矛盾的标记。"""
    entries = [{"entry_id": "ae_a", "kind": "obsession", "text": "旧收音机"}]
    text = "旧收音机响了一下，又旧收音机。"

    def usage(count, raw_overused):
        return A._normalize_focus_usage(
            entries,
            [{"entry_id": "ae_a", "used": True, "changed_since_last": True,
              "mention_count": count, "overused": raw_overused,
              "evidence": "旧收音机", "change_note": "同上章一样只是沙沙声"}],
            text, {}, motif_cap=4,
        )[0]

    # 4 次、上限 4：模型误标 overused=True 也不能阻断（Round13 belltower ch2 实际误杀）。
    assert usage(4, True)["overused"] is False
    # 5 次：模型漏标 overused=False 仍按确定性计数判超限。
    assert usage(5, False)["overused"] is True
    # 计数缺失时才回退模型原始标记。
    assert usage(None, True)["overused"] is True
    assert usage(None, False)["overused"] is False

    raw = _raw(focus_usage=[{
        "entry_id": "ae_a", "used": True, "changed_since_last": True,
        "mention_count": 4, "overused": True, "evidence": "旧收音机", "change_note": "复读",
    }])
    report = A.normalize_report(
        raw, text=text, chapter=2, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=entries, audits=[],
    )
    assert report["authorial_passed"] is True
    assert not any(b["code"] == "motif_cap_exceeded" for b in report["blocking"])


def test_focus_window_cap_blocks_repeated_use_after_cooldown_until_window_passes():
    entries = [
        {"id": "ae_a", "kind": "obsession", "text": "旧收音机", "scope": "book",
         "status": "pinned", "source": "author"},
        {"id": "ae_b", "kind": "obsession", "text": "旧纱布", "scope": "book",
         "status": "confirmed", "source": "author"},
    ]
    policies = {"5": {"chapter": 5, "chapter_role": "normal", "closure_level": "medium",
                      "linger_budget": 0.3, "focus_count": 1, "source": "author"},
                "6": {"chapter": 6, "chapter_role": "normal", "closure_level": "medium",
                      "linger_budget": 0.3, "focus_count": 1, "source": "author"}}
    history = [
        {"chapter": 1, "status": "reviewed",
         "focus_usage": [{"entry_id": "ae_a", "used": True, "changed_since_last": True,
                          "mention_count": 1, "overused": False}]},
        {"chapter": 3, "status": "reviewed",
         "focus_usage": [{"entry_id": "ae_a", "used": True, "changed_since_last": True,
                          "mention_count": 1, "overused": False}]},
    ]
    ch5 = build_soft_selection(entries, policies, 5, focus_history=history)
    assert [i["id"] for i in ch5["soft_layer"]] == ["ae_b"]
    omitted = {i["id"]: i for i in ch5["omitted_entries"]}
    assert omitted["ae_a"]["reason"] == "authorial_focus_window_cap"
    assert omitted["ae_a"]["recent_use_chapters"] == [1, 3]
    assert ch5["focus_window_caps"][0]["id"] == "ae_a"
    # 第 6 章窗口 [2,3,4,5] 只剩第 3 章一次 → 解禁，置顶 ae_a 回来。
    ch6 = build_soft_selection(entries, policies, 6, focus_history=history)
    assert [i["id"] for i in ch6["soft_layer"]] == ["ae_a"]


# ---------------------------------------------------------------------------
# 4) 卷权重与卷作用域解析
# ---------------------------------------------------------------------------


def test_volume_scope_weight_overrides_book_but_chapter_trigger_overrides_volume():
    entries = [
        {"id": "book_pin", "kind": "obsession", "text": "全书偏爱", "scope": "book",
         "status": "pinned", "source": "author"},
        {"id": "book_scene", "kind": "scene_priority", "text": "全书场景", "scope": "book",
         "status": "confirmed", "source": "author"},
        {"id": "vol_focus", "kind": "obsession", "text": "本卷重点", "scope": "volume",
         "scope_ref": "第一卷", "status": "confirmed", "source": "author"},
        {"id": "ch_focus", "kind": "obsession", "text": "本章触发", "scope": "chapter",
         "scope_ref": "6", "status": "confirmed", "source": "author"},
        {"id": "vol_mismatch", "kind": "obsession", "text": "别卷重点", "scope": "volume",
         "scope_ref": "第二卷", "status": "confirmed", "source": "author"},
    ]
    policies = {"6": {"chapter": 6, "chapter_role": "normal", "closure_level": "medium",
                      "linger_budget": 0.3, "focus_count": 2, "source": "author"}}
    volume = {"index": 1, "title": "第一卷 雨夜", "start": 1, "end": 6}
    selection = build_soft_selection(entries, policies, 6, current_volume=volume)
    selected = {i["id"] for i in selection["soft_layer"] if i["kind"] in ("obsession", "scene_priority")}
    # 章触发 3.0 > 卷确认 2.0 > 书级置顶 1.75 > 书级场景 1.25
    assert selected == {"ch_focus", "vol_focus"}
    omitted = {i["id"]: i for i in selection["omitted_entries"]}
    assert omitted["book_pin"]["reason"] == "focus_budget_exceeded"
    assert omitted["book_scene"]["reason"] == "focus_budget_exceeded"
    assert omitted["vol_mismatch"]["reason"] == "volume_not_current"
    assert selection["current_volume"]["index"] == 1
    block = render_authorial_block(6, selection)
    assert "本卷重点" in block and "本章触发" in block

    no_volume = build_soft_selection(entries, policies, 6)
    selected_no_vol = {i["id"] for i in no_volume["soft_layer"] if i["kind"] in ("obsession", "scene_priority")}
    assert selected_no_vol == {"ch_focus", "book_pin"}
    omitted_no_vol = {i["id"]: i for i in no_volume["omitted_entries"]}
    assert omitted_no_vol["vol_focus"]["reason"] == "volume_scope_not_resolved"

    wrong_volume = {"index": 2, "title": "第二卷 潮声", "start": 7, "end": 12}
    mismatch = build_soft_selection(entries, policies, 6, current_volume=wrong_volume)
    omitted_mis = {i["id"]: i for i in mismatch["omitted_entries"]}
    assert omitted_mis["vol_focus"]["reason"] == "volume_not_current"


def test_resolve_current_volume_from_active_story_plan(monkeypatch):
    from app.generation import story_plan

    fake_row = SimpleNamespace(payload={"plan": {"volumes": [
        {"title": "第一卷 雨夜", "start": 1, "end": 6},
        {"title": "第二卷 潮声", "start": 7, "end": 12},
    ]}})
    monkeypatch.setattr(story_plan, "active_row", lambda db, pid: fake_row)
    assert resolve_current_volume(object(), 1, 5) == {
        "index": 1, "title": "第一卷 雨夜", "start": 1, "end": 6,
    }
    assert resolve_current_volume(object(), 1, 9)["index"] == 2
    monkeypatch.setattr(story_plan, "active_row", lambda db, pid: None)
    assert resolve_current_volume(object(), 1, 5) is None


# ---------------------------------------------------------------------------
# 5) 审计重试、证据定位修复、自动返修
# ---------------------------------------------------------------------------


def test_transport_retry_retries_network_errors_then_succeeds():
    policy = _normal_policy()
    raw = _raw()
    provider = ScriptedProvider(audits=[
        RuntimeError("connection reset"), RuntimeError("ssl eof"), json.dumps(raw, ensure_ascii=False),
    ])
    report = A.run_audit(
        provider, text="普通正文。", chapter=1, policy=policy, history=[],
        max_attempts=3, retry_backoff_seconds=0.0,
    )
    assert report["status"] == "reviewed"
    assert report["attempts"] == 3
    assert len(provider.calls) == 3


def test_evidence_repair_reasks_only_bad_evidence_and_can_pass():
    policy = _policy()
    bad = _passing_raw_for(FINALE_TEXT, policy)
    bad["must_not_results"][0]["evidence"] = "一句被润色过的假引文"
    good = _passing_raw_for(FINALE_TEXT, policy)
    provider = ScriptedProvider(
        audits=[json.dumps(bad, ensure_ascii=False)],
        evidence=[json.dumps(good, ensure_ascii=False)],
    )
    report = A.run_audit(
        provider, text=FINALE_TEXT, chapter=6, policy=policy, history=[],
        max_attempts=1, retry_backoff_seconds=0.0, evidence_repair=True,
    )
    assert report["status"] == "reviewed"
    assert report["must_not_passed"] is True
    assert report["blocking"] == []
    assert report["evidence_repair"]["attempted"] is True
    assert report["evidence_repair"]["applied"] is True
    assert len(provider.calls) == 2
    assert "证据定位修复回合" in provider.calls[1][0]
    payload = json.loads(provider.calls[1][1])
    assert payload["evidence_repair_feedback"]["issues"]
    assert any(item["field"] == "must_not_results" for item in payload["evidence_repair_feedback"]["issues"])


def test_enforce_contract_repairs_failing_text_and_keeps_best_candidate():
    policy = _policy()
    failing = _passing_raw_for(FINALE_TEXT, policy)
    failing["must_not_results"][0] = {
        "id": "must_not_001", "status": "violated", "evidence": "两人并肩坐在门槛上听雨",
    }
    repaired_raw = _passing_raw_for(REPAIRED_TEXT, policy)
    provider = ScriptedProvider(
        audits=[json.dumps(failing, ensure_ascii=False), json.dumps(repaired_raw, ensure_ascii=False)],
        repairs=[REPAIRED_TEXT],
    )
    focus_entries = [{"entry_id": "ae_focus", "kind": "obsession", "text": "旧收音机"}]
    result = A.enforce_contract_acceptance(
        provider, text=FINALE_TEXT, chapter=6, policy=policy, history=[],
        audit_attempts=1, evidence_repair=False, repair_enabled=True, repair_rounds=2,
        max_chars=1800, focus_entries=focus_entries,
    )
    assert result["changed"] is True
    assert result["text"] == REPAIRED_TEXT
    report = result["report"]
    assert report["status"] == "reviewed"
    assert report["blocking"] == []
    assert report["repair"]["outcome"] == "passed"
    assert report["repair"]["rounds"] == 1
    assert report["repair"]["history"][0]["accepted"] is True
    assert report["repair"]["initial_blocking"] >= 1
    assert len(provider.calls) == 3
    assert "定向返修编辑" in provider.calls[1][0]
    repair_payload = json.loads(provider.calls[1][1])
    assert repair_payload["blocking"] and repair_payload["must_not"]
    assert repair_payload["focus_entries"][0]["entry_id"] == "ae_focus"
    assert repair_payload["focus_entries"][0]["text"] == "旧收音机"


def test_enforce_keeps_original_when_repair_is_not_better_and_disabled_makes_no_call():
    policy = _policy()
    failing = _passing_raw_for(FINALE_TEXT, policy)
    failing["must_not_results"][0] = {
        "id": "must_not_001", "status": "violated", "evidence": "两人并肩坐在门槛上听雨",
    }
    worse = _passing_raw_for(REPAIRED_TEXT, policy)
    worse["must_not_results"][0] = {
        "id": "must_not_001", "status": "violated", "evidence": "两人并肩坐在门槛上听雨",
    }
    worse["required_change_check"] = {
        "status": "violated", "evidence": "两人并肩坐在门槛上听雨",
    }
    provider = ScriptedProvider(
        audits=[json.dumps(failing, ensure_ascii=False), json.dumps(worse, ensure_ascii=False)],
        repairs=[REPAIRED_TEXT],
    )
    result = A.enforce_contract_acceptance(
        provider, text=FINALE_TEXT, chapter=6, policy=policy, history=[],
        audit_attempts=1, evidence_repair=False, repair_enabled=True, repair_rounds=2,
    )
    assert result["changed"] is False
    assert result["text"] == FINALE_TEXT
    assert result["report"]["repair"]["outcome"] == "failed"
    assert result["report"]["repair"]["history"][0]["accepted"] is False

    disabled_provider = ScriptedProvider(audits=[json.dumps(failing, ensure_ascii=False)])
    disabled = A.enforce_contract_acceptance(
        disabled_provider, text=FINALE_TEXT, chapter=6, policy=policy, history=[],
        audit_attempts=1, evidence_repair=False, repair_enabled=False, repair_rounds=2,
    )
    assert disabled["changed"] is False
    assert disabled["report"]["repair"]["outcome"] == "disabled"
    assert len(disabled_provider.calls) == 1


def test_evidence_repair_accepts_grounded_finale_failure_with_last_paragraph_evidence():
    """终章证据修复：把「passed 但引倒数第二段」纠正为「failed 且引最后一段」应被采纳。"""
    policy = _policy()
    text = (
        "雨停之前，老周把修好的收音机用油布包好交给阿宁。\n"
        "两人并肩坐在门槛上听雨，谁也没有再提明天，雨声把旧铁皮顶敲得很轻。"
    )
    raw = _passing_raw_for(text, policy)
    raw["finale_gate"]["ending_action"] = {
        "status": "passed",
        "evidence": "雨停之前，老周把修好的收音机用油布包好交给阿宁。",
        "reason": "以为停在交收音机",
    }
    fixed = _passing_raw_for(text, policy)
    fixed["finale_gate"]["ending_action"] = {
        "status": "failed",
        "evidence": A.last_paragraph(text),
        "reason": "交出收音机后又追加听雨画面，未停在合同最后动作",
    }
    provider = ScriptedProvider(
        audits=[json.dumps(raw, ensure_ascii=False)],
        evidence=[json.dumps(fixed, ensure_ascii=False)],
    )
    report = A.run_audit(
        provider, text=text, chapter=6, policy=policy, history=[],
        max_attempts=1, retry_backoff_seconds=0.0, evidence_repair=True,
    )
    ending = next(row for row in report["finale_gate"]["checks"] if row["key"] == "ending_action")
    assert ending["status"] == "failed"
    assert ending["evidence_verified"] is True
    assert report["evidence_repair"]["attempted"] is True
    assert report["evidence_repair"]["applied"] is True
    assert report["evidence_repair"]["after_issues_found"] == 0
    assert report["finale_passed"] is False


def test_finale_repair_retries_after_no_improvement_and_rewrites_tail():
    """终章返修：首轮候选更差时不停手，第二轮带针对性提示重写结尾并采用。"""
    policy = _policy()
    original = (
        "天还没亮，雨丝落在铁皮顶上。老周把修好的收音机用油布包好，试了试声音，交给阿宁。"
        "阿宁抱着收音机站了一会儿，又把旧信和存根收进帆布袋。\n"
        "两人并肩坐在门槛上听雨，谁也没有再提明天。\n"
        "老周起身拎起马灯，往渡口去，阿宁跟在他身后。"
    )
    last = A.last_paragraph(original)
    failing = _passing_raw_for(original, policy)
    failing["finale_gate"]["ending_action"] = {
        "status": "failed", "evidence": last, "reason": "交收音机后又追加往渡口去",
    }
    candidate = original.replace("谁也没有再提明天", "谁也没有提明天的事")
    worse = _passing_raw_for(candidate, policy)
    worse["finale_gate"]["ending_action"] = {
        "status": "failed", "evidence": A.last_paragraph(candidate), "reason": "结尾仍延伸",
    }
    worse["must_not_results"][0] = {
        "id": "must_not_001", "status": "violated", "evidence": A.last_paragraph(candidate),
    }
    fixed = (
        "天还没亮，雨丝落在铁皮顶上。老周把修好的收音机用油布包好，试了试声音，交给阿宁。"
        "阿宁抱着收音机站了一会儿，又把旧信和存根收进帆布袋。\n"
        "两人并肩坐在门槛上听雨，谁也没有再提明天，雨声把旧铁皮顶敲得很轻。"
    )
    provider = ScriptedProvider(
        audits=[
            json.dumps(failing, ensure_ascii=False),
            json.dumps(worse, ensure_ascii=False),
            json.dumps(_passing_raw_for(fixed, policy), ensure_ascii=False),
        ],
        repairs=[candidate, fixed],
    )
    result = A.enforce_contract_acceptance(
        provider, text=original, chapter=6, policy=policy, history=[],
        audit_attempts=1, evidence_repair=False, repair_enabled=True, repair_rounds=2,
        max_chars=1800,
    )
    assert result["changed"] is True
    assert result["text"] == fixed
    rep = result["report"]["repair"]
    assert rep["outcome"] == "passed"
    assert rep["rounds"] == 2
    assert rep["text_changed"] is True
    hist = rep["history"]
    assert hist[0]["accepted"] is False and hist[0]["retry_finale"] is True
    assert hist[1]["accepted"] is True
    assert len(provider.calls) == 5
    payload1 = json.loads(provider.calls[1][1])
    payload2 = json.loads(provider.calls[3][1])
    assert "repair_attempt_note" not in payload1
    assert "最后" in payload2["repair_attempt_note"]
    assert payload2["finale_checks"][0]["key"] == "ending_action"
    assert payload2["last_paragraph"] == last


def test_round14_prompts_ban_aphoristic_dialogue_and_require_complete_ending_tail():
    assert "完整覆盖" in A.SYSTEM and "最后一段" in A.SYSTEM
    assert "格言" in A.REPAIR_SYSTEM and "去人机感" in A.REPAIR_SYSTEM
    from app.generation.prompts import build_user_prompt

    user = build_user_prompt([], [], None, 1800)
    assert "去人机感/去规矩体" in user and "格言" in user
    from app.generation.ai_flavor_catalog import prompt_block, scan

    block = prompt_block()
    assert "格言体" in block and "规矩体" in block and "网络热梗" in block
    report = scan("“规矩不能坏。”“先把规矩立住，路才能越走越宽。”")
    rule = next(r for r in report["rules"] if r["id"] == "p_dialogue_maxim")
    assert rule["count"] == 2 and rule["exceeded"] is True


def test_engine_enforce_helper_updates_text_and_summary_after_repair(db):
    project = _project(db, "engine-enforce")
    C.set_chapter_policy(
        db, project.id, 6,
        C.ChapterPolicyRequest(
            chapter_role="finale", closure_level="high", linger_budget=0.7, focus_count=2,
            required_change="老周把修好的收音机交给阿宁，两人并肩坐在门槛上听雨。",
            must_not=["不得重新出现已烧毁的船票", "不得追加新的悬念"],
            ending_action="老周把收音机交给阿宁，两人并肩坐在门槛上听雨。",
            expected_revision=0,
        ),
    )
    policy = A.chapter_policy(db, project.id, 6)
    failing = _passing_raw_for(FINALE_TEXT, policy)
    failing["must_not_results"][0] = {
        "id": "must_not_001", "status": "violated", "evidence": "两人并肩坐在门槛上听雨",
    }
    repaired_raw = _passing_raw_for(REPAIRED_TEXT, policy)
    provider = ScriptedProvider(
        audits=[json.dumps(failing, ensure_ascii=False), json.dumps(repaired_raw, ensure_ascii=False)],
        repairs=[REPAIRED_TEXT],
    )
    text, summary, report = E._enforce_authorial_contract_acceptance(
        db, project, provider, FINALE_TEXT, "旧摘要",
        chapter=6, chapter_label="第6章", before_segment=1,
        authorial_trace={"soft_layer": []}, max_chars=1800,
    )
    assert text == REPAIRED_TEXT
    assert summary == "返修摘要"
    assert report is not None and report["repair"]["outcome"] == "passed"
    assert provider.summaries == [REPAIRED_TEXT]

    # 预计算报告接入 _attach 时不再重复调用审计，并写入 delivery/最终交付。
    quality: dict = {}
    warnings: list[str] = []
    attached = E._attach_authorial_contract_acceptance(
        db, project, provider, text, quality, warnings,
        chapter=6, chapter_label="第6章", before_segment=1,
        authorial_trace={"soft_layer": []}, structure_passed=True,
        precomputed_report=report,
    )
    assert attached is report
    assert quality["delivery"]["final_delivery_passed"] is True
    assert quality["passed"] is True
    assert any("章节合同自动返修" in item for item in warnings)
    assert len(provider.calls) == 3  # 无额外审计调用


def test_clean_revised_text_rejects_too_short_or_unfinished():
    assert A._clean_revised_text("太短。", FINALE_TEXT, 1800) is None
    assert A._clean_revised_text(REPAIRED_TEXT[:-1], FINALE_TEXT, 1800) is None
    assert A._clean_revised_text("```text\n" + REPAIRED_TEXT + "\n```", FINALE_TEXT, 1800) == REPAIRED_TEXT


# ---------------------------------------------------------------------------
# 6) 助手质量摘要包含返修与事实信息
# ---------------------------------------------------------------------------


def test_quality_brief_exposes_repair_and_fact_summary():
    from app.agents.author import _quality_brief

    quality = {
        "passed": True, "style_gate": {"passed": True},
        "delivery": {
            "final_delivery_passed": False, "structure_passed": True,
            "continuity_passed": False, "authorial_passed": True,
            "finale_passed": None, "fact_continuity_passed": False,
            "blocking": [{"layer": "continuity", "code": "fact_contradicted",
                          "message": "事实冲突：试镜日期"}],
        },
        "authorial_contract_audit": {
            "repair": {"enabled": True, "rounds": 2, "text_changed": True,
                       "outcome": "improved", "initial_blocking": 3, "final_blocking": 1},
            "summary": {"fact_events": 4, "fact_ledger_after": 5, "prior_fact_checks": 3,
                        "fact_contradicted": 1, "fact_uncertain": 0, "motif_overused": 1},
        },
    }
    brief = _quality_brief(quality)
    assert brief["final_delivery_passed"] is False
    assert brief["contract_repair"]["rounds"] == 2
    assert brief["contract_fact_summary"]["fact_contradicted"] == 1
    assert brief["delivery"]["fact_continuity_passed"] is False


def test_motif_prompt_has_cap_and_volume_trace_fields(db, monkeypatch):
    from app.generation import story_plan

    project = _project(db, "prompt-volume")
    entries = [
        {"kind": "obsession", "text": "全卷的潮声", "scope": "volume", "scope_ref": "第一卷",
         "evidence": ["第1章：潮声"]},
        {"kind": "obsession", "text": "旧收音机", "scope": "book", "evidence": ["第1章：收音机"]},
    ]
    rev = 0
    for item in entries:
        out = C.add_author_entry(
            db, project.id,
            C.AuthorEntryCreate(kind=item["kind"], text=item["text"], scope=item["scope"],
                                scope_ref=item.get("scope_ref"), evidence=item["evidence"],
                                expected_revision=rev),
        )
        rev = out["revision"]
    C.set_chapter_policy(
        db, project.id, 2,
        C.ChapterPolicyRequest(
            chapter_role="build_up", closure_level="medium", linger_budget=0.3,
            focus_count=1, expected_revision=rev,
        ),
    )
    monkeypatch.setattr(story_plan, "active_row", lambda db_, pid: SimpleNamespace(
        payload={"plan": {"volumes": [{"title": "第一卷 潮声", "start": 1, "end": 6}]}}
    ))
    block, trace = prepare_authorial_context(db, project, chapter=2, hard_channels={})
    assert block and trace
    assert "全卷的潮声" in block
    assert "旧收音机" not in block
    assert trace["current_volume"]["index"] == 1
    assert trace["motif_cap"] == 4
    assert "母题上限" in block and "不超过 4 次" in block


def test_writer_prompt_injects_prior_irreversible_states_and_fact_ledger():
    history = [{
        "chapter": 1, "status": "reviewed",
        "ledger_after": [{
            "entry_id": "st_1_01", "subject": "旧船票", "action": "burned",
            "state": "已烧毁", "chapter": 1, "evidence": "票烧成灰。",
            "restriction_class": "unrecoverable",
        }],
        "fact_ledger_after": [
            {"entry_id": "fact_1_01", "category": "time", "subject": "试镜日期",
             "value": "明天下午", "holder": "", "speaker": "", "chapter": 1, "evidence": "明天下午试镜。"},
            {"entry_id": "fact_1_02", "category": "custody", "subject": "旧表",
             "value": "老周", "holder": "老周", "speaker": "", "chapter": 1, "evidence": "表由老周收着。"},
            {"entry_id": "fact_1_03", "category": "testimony", "subject": "那晚是否在船上",
             "value": "不在", "holder": "", "speaker": "老周", "chapter": 1, "evidence": "老周说不在。"},
        ],
        "focus_usage": [],
    }]
    selection = build_soft_selection([], {}, 2, focus_history=history)
    assert selection["prior_irreversible_states"][0]["subject"] == "旧船票"
    assert len(selection["prior_facts"]) == 3
    block = render_authorial_block(2, selection)
    assert "前序不可逆状态" in block and "旧船票" in block and "已烧毁" in block
    assert "前序关键事实" in block and "试镜日期=明天下午" in block
    assert "旧表 持有人=老周" in block
    assert "老周 的说法" in block and "不在" in block
    # 无历史时不出现这两块（旧合约提示词零变化）。
    fresh = build_soft_selection([], {}, 2)
    fresh_block = render_authorial_block(2, fresh)
    assert "前序不可逆状态" not in fresh_block and "前序关键事实" not in fresh_block


# ---------------------------------------------------------------------------
# Round 15：关键物件五项状态账 + 重复动作；对白自然度审计；终章核心行动兑现
# ---------------------------------------------------------------------------


def test_object_ledger_five_fields_duplicate_actions_and_state_conflict():
    text = (
        "天亮了。陈伯把旧表交给老周。老周把旧表收进衣兜。\n"
        "阿宁把搪瓷杯里的剩茶泼进雨里。\n"
        "过了一会儿，阿宁又把搪瓷杯里的剩茶泼进雨里。"
    )
    raw = _raw(object_events=[
        {"object": "旧表", "action": "handed_over", "actor": "陈伯", "recipient": "老周",
         "holder_after": "老周", "state_after": "老周收下", "evidence": "陈伯把旧表交给老周"},
        {"object": "旧表", "action": "used", "actor": "老周", "holder_after": "老周",
         "state_after": "随身穿戴", "evidence": "老周把旧表收进衣兜"},
        {"object": "搪瓷杯", "action": "poured", "actor": "阿宁", "holder_after": "阿宁",
         "state_after": "剩茶已泼", "evidence": "阿宁把搪瓷杯里的剩茶泼进雨里"},
        {"object": "搪瓷杯", "action": "poured", "actor": "阿宁", "holder_after": "阿宁",
         "state_after": "剩茶再次泼掉", "evidence": "阿宁又把搪瓷杯里的剩茶泼进雨里"},
    ])
    report = A.normalize_report(
        raw, text=text, chapter=2, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    ledger = {e["object"]: e for e in report["object_ledger_after"]}
    watch = ledger["旧表"]
    assert watch["first_seen_chapter"] == 2 and watch["last_seen_chapter"] == 2
    assert watch["holder"] == "老周" and watch["state"] == "随身穿戴"
    assert watch["irreversible_action"] == "handed_over"
    assert any(c["code"] == "object_repeat_action" and c["object"] == "搪瓷杯" for c in report["object_conflicts"])
    assert report["object_continuity_passed"] is False
    assert report["continuity_passed"] is False
    assert any(b["code"] == "object_repeat_action" for b in report["blocking"])

    # 前一章已交出，本章无归还又再次交出 → 状态冲突。
    text1 = "陈伯把旧表交给老周。"
    r1 = A.normalize_report(
        _raw(object_events=[{
            "object": "旧表", "action": "handed_over", "actor": "陈伯",
            "recipient": "老周", "holder_after": "老周", "state_after": "老周保管",
            "evidence": "陈伯把旧表交给老周",
        }]),
        text=text1, chapter=4, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert r1["object_continuity_passed"] is True and r1["object_ledger_after"]
    r2 = A.normalize_report(
        _raw(object_events=[{
            "object": "旧表", "action": "handed_over", "actor": "陈伯",
            "recipient": "老周", "holder_after": "老周", "state_after": "再次交给老周",
            "evidence": "陈伯把旧表交给老周",
        }]),
        text=text1, chapter=5, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], prior_object_ledger=r1["object_ledger_after"],
        focus_entries=[], audits=[],
    )
    assert any(c["code"] == "object_state_conflict" for c in r2["object_conflicts"])
    assert any(b["code"] == "object_state_conflict" for b in r2["blocking"])
    assert r2["object_continuity_passed"] is False

    # 事件引文不在正文 → 证据无效阻断。
    bad = A.normalize_report(
        _raw(object_events=[{
            "object": "旧表", "action": "burned", "evidence": "正文里根本没有这句",
        }]),
        text="陈伯把旧表交给老周。", chapter=2, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert any(b["code"] == "object_event_evidence_invalid" for b in bad["blocking"])
    assert bad["object_continuity_passed"] is False


def test_writer_prompt_injects_prior_five_field_object_ledger():
    history = [{
        "chapter": 4, "status": "reviewed", "focus_usage": [],
        "object_ledger_after": [{
            "object": "旧表", "first_seen_chapter": 4, "holder": "老周",
            "state": "老周保管", "last_seen_chapter": 5,
            "irreversible_action": "handed_over", "evidence": "陈伯把旧表交给老周",
        }],
    }]
    selection = build_soft_selection([], {}, 6, focus_history=history)
    assert selection["prior_objects"][0]["object"] == "旧表"
    block = render_authorial_block(6, selection)
    assert "前序关键物件状态" in block
    assert "旧表" in block and "持有人=老周" in block and "首次第 4 章" in block
    assert "不可逆动作=交出" in block


def test_dialogue_style_high_issue_blocks_dialogue_and_repair_payload_carries_it():
    text = "陆守拙说：“锈是它的年头，不是毛病。”\n小满说：“拆坏了算我的。”"
    raw = _raw(dialogue_style={
        "naturalness": 2,
        "issues": [
            {"type": "theme_spokesperson", "severity": "high",
             "quote": "锈是它的年头，不是毛病", "reason": "借钟锤铜绿替作者讲传承主题"},
            {"type": "maxim", "severity": "medium",
             "quote": "拆坏了算我的", "reason": "略像金句但可接受"},
            {"type": "maxim", "severity": "high",
             "quote": "并不存在于正文的假引文", "reason": "不存在的引文"},
        ],
        "summary": "主题代言",
    })
    report = A.normalize_report(
        raw, text=text, chapter=2, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert report["dialogue_quality_passed"] is False
    assert report["authorial_passed"] is False
    assert report["dialogue_style"]["high_count"] == 1
    assert report["dialogue_style"]["medium_count"] == 1
    assert any(b["code"] == "dialogue_theme_spokesperson" for b in report["blocking"])
    payload = json.loads(A._repair_prompt(
        text=text, report=report, policy=_normal_policy(), audits=[],
        motif_cap=4, max_chars=1800, known_people=["陆守拙", "小满"],
    ))
    assert payload["dialogue_naturalness"] == 2
    assert payload["dialogue_issues"][0]["type"] == "theme_spokesperson"
    assert "对白" in A.REPAIR_SYSTEM

    # 旧 raw 无 dialogue_style → 向后兼容通过；引文不在正文 → 不阻断。
    compat = A.normalize_report(
        _raw(), text=text, chapter=2, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert compat["authorial_passed"] is True
    unverified = A.normalize_report(
        _raw(dialogue_style={"naturalness": 2, "issues": [
            {"type": "maxim", "severity": "high", "quote": "正文没有的句子", "reason": "x"},
        ]}),
        text=text, chapter=2, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert unverified["dialogue_style"]["high_count"] == 0
    assert unverified["authorial_passed"] is True


def test_finale_core_action_fulfilled_blocks_deferral_even_when_llm_passed():
    policy = _policy()
    deferred_text = (
        "天还没亮，老周把修好的收音机交给阿宁。\n"
        "两人并肩坐在门槛上听雨，谁也没有再提明天。\n"
        "等雨停了，我去见陈伯。\n"
        "老周拎起马灯，往渡口那头走，阿宁跟在他身后。"
    )
    report = A.normalize_report(
        _passing_raw_for(deferred_text, policy), text=deferred_text, chapter=6,
        policy=policy, prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    core = next(c for c in report["finale_gate"]["checks"] if c["key"] == "core_action_fulfilled")
    assert core["status"] == "uncertain"
    assert "延期/待办" in core["reason"]
    assert report["finale_passed"] is False
    assert any(b["code"] == "finale_core_action_fulfilled_uncertain" for b in report["blocking"])

    clean_text = (
        "天还没亮，老周把修好的收音机交给阿宁。\n"
        "两人并肩坐在门槛上听雨，谁也没有再提明天，雨声把旧铁皮顶敲得很轻。"
    )
    clean = A.normalize_report(
        _passing_raw_for(clean_text, policy), text=clean_text, chapter=6,
        policy=policy, prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    core_clean = next(c for c in clean["finale_gate"]["checks"] if c["key"] == "core_action_fulfilled")
    assert core_clean["status"] == "passed"
    assert clean["finale_passed"] is True


# ---------------------------------------------------------------------------
# Round 16：确定性修复（回忆句误杀、JSON 容错、缺字段口径、持有人一致性、
#             延期正则收紧、结尾收束块复写）
# ---------------------------------------------------------------------------


def _prior_burned_photo_audit():
    return {
        "chapter": 5, "status": "reviewed",
        "ledger_after": [{
            "entry_id": "st_5_03", "subject": "合影底片", "category": "object",
            "action": "burned", "state": "底片被烛火烧毁，只剩灰烬被抹去",
            "restriction_class": "unrecoverable", "irreversible": True, "chapter": 5,
            "evidence": "陈屿把底片凑到烛火上。胶片卷起来，边缘发黑。",
        }],
        "focus_usage": [],
    }


def test_state_reference_mention_of_burned_object_is_not_conflict_but_reburn_is():
    prior = _prior_burned_photo_audit()
    memory_quote = "他知道父亲说的是哪卷，烧掉的那张合影底片，灰都让他抹干净了。"
    policy = _normal_policy(chapter=6)
    memory_raw = _raw(
        state_events=[{
            "subject": "合影底片", "category": "object", "action": "burned",
            "resulting_state": "已烧毁", "evidence": memory_quote,
        }],
        prior_state_checks=[{
            "entry_id": "st_5_03", "status": "violated", "evidence": memory_quote,
            "reason": "本章又出现烧毁动作",
        }],
    )
    report = A.normalize_report(
        memory_raw, text=memory_quote, chapter=6, policy=policy,
        prior_ledger=prior["ledger_after"], prior_fact_ledger=[],
        focus_entries=[], audits=[prior],
    )
    check = report["prior_state_checks"][0]
    assert check["status"] == "consistent"
    assert "reference_guard" in check["source"]
    assert report["continuity_passed"] is True
    assert not any(b["code"] == "irreversible_state_violated" for b in report["blocking"])
    assert report["ledger_after"][0]["action"] == "burned"
    assert report["state_events"][0].get("reference_only") is True

    reburn_quote = "老周把那张烧掉的合影底片又烧了一次。"
    reburn_raw = _raw(
        state_events=[{
            "subject": "合影底片", "category": "object", "action": "burned",
            "resulting_state": "再次烧毁", "evidence": reburn_quote,
        }],
        prior_state_checks=[{
            "entry_id": "st_5_03", "status": "consistent", "evidence": reburn_quote,
            "reason": "只是回忆",
        }],
    )
    reburn = A.normalize_report(
        reburn_raw, text=reburn_quote, chapter=6, policy=policy,
        prior_ledger=prior["ledger_after"], prior_fact_ledger=[],
        focus_entries=[], audits=[prior],
    )
    assert reburn["prior_state_checks"][0]["status"] == "violated"
    assert reburn["continuity_passed"] is False
    assert any(b["code"] == "irreversible_state_violated" for b in reburn["blocking"])
    assert reburn["ledger_after"][0]["action"] == "burned"


def test_audit_extract_json_handles_fences_trailing_commas_multiple_objects_and_retries():
    valid = _raw(
        object_events=[],
        dialogue_style={"naturalness": 4, "issues": [], "summary": ""},
    )
    wrapped = (
        "先检查一下 {\"note\":\"这不是审计\"}\n```json\n"
        + json.dumps(valid, ensure_ascii=False)
        + "\n```\n尾注 {x}"
    )
    parsed = A._extract_json(wrapped)
    assert parsed is not None and parsed["must_not_results"] == []
    trailing = A._extract_json(
        '{"must_not_results": [], "state_events": [], "prior_state_checks": [],}'
    )
    assert trailing is not None and trailing["state_events"] == []
    multi = A._extract_json(
        '{"thought": "先想一下"}\n{"must_not_results": [], "state_events": [], "finale_gate": null}'
    )
    assert multi is not None and multi.get("finale_gate") is None and "must_not_results" in multi

    provider = ScriptedProvider(audits=["不是 JSON", json.dumps(valid, ensure_ascii=False)])
    report = A.run_audit(
        provider, text="天亮了，街上还是没电。", chapter=2, policy=_normal_policy(),
        history=[], max_attempts=2, retry_backoff_seconds=0,
    )
    assert report["status"] == "reviewed"
    assert report["attempts"] == 2
    assert len(provider.calls) == 2
    assert "JSON 输出重试" not in provider.calls[0][0]
    assert "JSON 输出重试" in provider.calls[1][0]
    assert provider.calls[1][2].get("temperature") == 0.2


def test_missing_new_schema_fields_are_unavailable_for_legacy_but_fail_closed_when_expected():
    text = "天亮了，街上还是没电。"
    prior = {
        "chapter": 1, "status": "reviewed", "ledger_after": [], "object_events": [],
        "object_ledger_after": [], "fact_ledger_after": [],
        "dialogue_style": {
            "available": True, "naturalness": 4, "issues": [], "high_issues": [],
            "high_count": 0, "medium_count": 0, "passed": True,
        },
        "focus_usage": [],
    }
    expected_report = A.normalize_report(
        _raw(), text=text, chapter=2, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[prior],
    )
    codes = {b["code"] for b in expected_report["blocking"]}
    assert "object_events_missing" in codes and "dialogue_style_missing" in codes
    assert expected_report["object_continuity_passed"] is False
    assert expected_report["object_ledger_available"] is False
    assert expected_report["dialogue_quality_passed"] is False
    assert expected_report["continuity_passed"] is False
    assert expected_report["authorial_passed"] is False
    assert A.build_delivery(True, expected_report)["final_delivery_passed"] is False

    legacy = A.normalize_report(
        _raw(), text=text, chapter=2, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert legacy["object_continuity_passed"] is None
    assert legacy["dialogue_quality_passed"] is None
    assert legacy["continuity_passed"] is True
    assert legacy["authorial_passed"] is True
    assert not any(
        b["code"] in ("object_events_missing", "dialogue_style_missing")
        for b in legacy["blocking"]
    )

    partial = A.normalize_report(
        _raw(object_events=[]), text=text, chapter=2, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert partial["object_continuity_passed"] is True
    assert partial["dialogue_quality_passed"] is False
    assert any(b["code"] == "dialogue_style_missing" for b in partial["blocking"])

    clean = A.normalize_report(
        _raw(object_events=[], dialogue_style={"naturalness": 4, "issues": []}),
        text=text, chapter=2, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert clean["object_continuity_passed"] is True
    assert clean["dialogue_quality_passed"] is True
    assert clean["continuity_passed"] is True and clean["authorial_passed"] is True


def test_object_holder_conflict_for_repeated_takeover_and_alias_safety():
    known = ["老周", "陈伯", "阿宁", "陈屿", "阿菱"]
    prior_watch = [{
        "object": "旧表", "first_seen_chapter": 4, "holder": "老周",
        "state": "老周收下", "last_seen_chapter": 5,
        "irreversible_action": "handed_over", "evidence": "陈伯把旧表交给老周。",
        "history": [],
    }]
    quote = "老周往前半步，把陈伯手边那只旧表拿了起来，揣进上衣口袋。"
    raw = _raw(
        object_events=[{
            "object": "旧表", "action": "used", "actor": "老周",
            "holder_after": "老周", "state_after": "老周拿在手里", "evidence": quote,
        }],
        dialogue_style={"naturalness": 4, "issues": []},
    )
    report = A.normalize_report(
        raw, text=quote, chapter=6, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], prior_object_ledger=prior_watch,
        focus_entries=[], audits=[], known_people=known,
    )
    assert report["object_events"][0]["from_holder"] == "陈伯"
    assert any(c["code"] == "object_holder_conflict" for c in report["object_conflicts"])
    assert report["object_continuity_passed"] is False
    assert any(b["code"] == "object_holder_conflict" for b in report["blocking"])
    watch = next(e for e in report["object_ledger_after"] if e["object"] == "旧表")
    assert watch["holder"] == "老周" and watch["irreversible_action"] == "handed_over"

    # 放在柜台/公共处被他人取用、from_holder 只填本人：不按持有人漂移误杀。
    self_quote = "阿宁把取片单从内兜里掏出来看了一眼，又塞回去。"
    prior_slip = [{
        "object": "取片单", "first_seen_chapter": 1, "holder": "陈屿",
        "state": "陈屿收进侧兜", "last_seen_chapter": 3, "irreversible_action": None,
        "evidence": "陈屿把取片单折起来，塞进自己工装裤的侧兜里。", "history": [],
    }]
    self_raw = _raw(
        object_events=[{
            "object": "取片单", "action": "used", "actor": "阿宁", "from_holder": "阿宁",
            "holder_after": "阿宁", "state_after": "阿宁放回内兜", "evidence": self_quote,
        }],
        dialogue_style={"naturalness": 4, "issues": []},
    )
    self_use = A.normalize_report(
        self_raw, text=self_quote, chapter=4, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], prior_object_ledger=prior_slip,
        focus_entries=[], audits=[], known_people=["陈屿", "阿宁", "陈伯"],
    )
    assert self_use["object_conflicts"] == []
    assert self_use["object_ledger_after"][0]["holder"] == "阿宁"

    # 合法转交：陈伯→老周 → 老周使用 → 老周→阿宁，不应误报持有人冲突。
    valid_quote = "陈伯把旧表交给老周。"
    valid_raw = _raw(
        object_events=[{
            "object": "旧表", "action": "handed_over", "actor": "陈伯",
            "recipient": "老周", "from_holder": "陈伯", "holder_after": "老周",
            "state_after": "老周收下", "evidence": valid_quote,
        }],
        dialogue_style={"naturalness": 4, "issues": []},
    )
    first = A.normalize_report(
        valid_raw, text=valid_quote, chapter=4, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[], known_people=known,
    )
    assert first["object_conflicts"] == []
    use_quote = "老周从自己口袋里摸出旧表看了看。"
    use_raw = _raw(
        object_events=[{
            "object": "旧表", "action": "used", "actor": "老周", "from_holder": "老周",
            "holder_after": "老周", "state_after": "老周查看", "evidence": use_quote,
        }],
        dialogue_style={"naturalness": 4, "issues": []},
    )
    second = A.normalize_report(
        use_raw, text=use_quote, chapter=5, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], prior_object_ledger=first["object_ledger_after"],
        focus_entries=[], audits=[first], known_people=known,
    )
    assert second["object_conflicts"] == []

    # 账本现持有人继续把物件转交给下一人：合法转交，不是重复交物。
    prior_key = [{
        "object": "暗房钥匙", "first_seen_chapter": 4, "holder": "陈屿",
        "state": "陈屿收下", "last_seen_chapter": 4, "irreversible_action": "handed_over",
        "evidence": "老陈把暗房钥匙交给陈屿。", "history": [],
    }]
    onward_quote = "陈屿把暗房钥匙交给老陈，老陈攥住后搁回抽屉。"
    onward_raw = _raw(
        object_events=[{
            "object": "暗房钥匙", "action": "handed_over", "actor": "陈屿",
            "recipient": "老陈", "from_holder": "陈屿", "holder_after": "老陈",
            "state_after": "老陈搁回抽屉", "evidence": onward_quote,
        }],
        dialogue_style={"naturalness": 4, "issues": []},
    )
    onward = A.normalize_report(
        onward_raw, text=onward_quote, chapter=5, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], prior_object_ledger=prior_key,
        focus_entries=[], audits=[], known_people=["陈屿", "老陈", "阿菱"],
    )
    assert onward["object_conflicts"] == []
    onward_key = next(e for e in onward["object_ledger_after"] if e["object"] == "暗房钥匙")
    assert onward_key["holder"] == "老陈"

    # 同章重复抽取同一持有人迁移（other 改持有人 + handed_over 再描述一次）不误报。
    prior_watch_small = [{
        "object": "旧怀表", "first_seen_chapter": 1, "holder": "小满",
        "state": "拆开练手", "last_seen_chapter": 2, "irreversible_action": "opened",
        "evidence": "小满拆开怀表后盖。", "history": [],
    }]
    chain_quote_1 = "她把摆轮装回去，轻轻一拨。"
    chain_quote_2 = "陆守拙把怀表拿起来听了听，又放回修表台。"
    chain_text = chain_quote_1 + "\n" + chain_quote_2
    chain_raw = _raw(
        object_events=[
            {"object": "旧怀表", "action": "other", "actor": "小满", "from_holder": "小满",
             "holder_after": "陆守拙", "state_after": "摆在修表台上", "evidence": chain_quote_1},
            {"object": "旧怀表", "action": "handed_over", "actor": "小满", "recipient": "陆守拙",
             "from_holder": "小满", "holder_after": "陆守拙", "state_after": "陆守拙收下",
             "evidence": chain_quote_2},
        ],
        dialogue_style={"naturalness": 4, "issues": []},
    )
    chain = A.normalize_report(
        chain_raw, text=chain_text, chapter=3, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], prior_object_ledger=prior_watch_small,
        focus_entries=[], audits=[], known_people=["小满", "陆守拙", "老秦"],
    )
    assert chain["object_conflicts"] == []
    chain_watch = next(e for e in chain["object_ledger_after"] if e["object"] == "旧怀表")
    assert chain_watch["holder"] == "陆守拙"

    # 跨章再交出：上一章账本已在小满处，下一章陆守拙又从抽屉取出交出 → 仍判持有人漂移。
    prior_watch_held = [{
        "object": "旧怀表", "first_seen_chapter": 2, "holder": "小满",
        "state": "小满收下", "last_seen_chapter": 5, "irreversible_action": "handed_over",
        "evidence": "陆守拙把旧怀表塞进小满手里。", "history": [],
    }]
    retake_quote = "陆守拙从抽屉里摸出旧怀表，递到小满手里。"
    retake_raw = _raw(
        object_events=[{
            "object": "旧怀表", "action": "handed_over", "actor": "陆守拙",
            "recipient": "小满", "from_holder": "陆守拙", "holder_after": "小满",
            "state_after": "小满收下", "evidence": retake_quote,
        }],
        dialogue_style={"naturalness": 4, "issues": []},
    )
    retake = A.normalize_report(
        retake_raw, text=retake_quote, chapter=6, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], prior_object_ledger=prior_watch_held,
        focus_entries=[], audits=[], known_people=["小满", "陆守拙", "老秦"],
    )
    assert any(c["code"] == "object_holder_conflict" for c in retake["object_conflicts"])

    assert A._object_same("旧怀表", "怀表") is True
    assert A._object_same("旧表", "旧怀表") is False
    assert A._object_same("第二卷旧胶卷", "旧胶卷") is False

    prior_roll = [{
        "object": "旧胶卷", "first_seen_chapter": 1, "holder": "陈屿",
        "state": "已冲洗", "last_seen_chapter": 2, "irreversible_action": "processed",
        "evidence": "陈屿把旧胶卷冲洗了。", "history": [],
    }]
    roll_quote = "阿菱把第二卷旧胶卷递给陈屿，陈屿把它放进铁皮盒。"
    roll_raw = _raw(
        object_events=[{
            "object": "第二卷旧胶卷", "action": "handed_over", "actor": "阿菱",
            "recipient": "陈屿", "holder_after": "陈屿", "state_after": "放进铁皮盒",
            "evidence": "阿菱把第二卷旧胶卷递给陈屿",
        }],
        dialogue_style={"naturalness": 4, "issues": []},
    )
    roll = A.normalize_report(
        roll_raw, text=roll_quote, chapter=4, policy=_normal_policy(),
        prior_ledger=[], prior_fact_ledger=[], prior_object_ledger=prior_roll,
        focus_entries=[], audits=[], known_people=known,
    )
    assert roll["object_conflicts"] == []
    assert {e["object"] for e in roll["object_ledger_after"]} >= {"旧胶卷", "第二卷旧胶卷"}


def test_finale_deferral_regex_ignores_look_back_and_catches_true_deferral():
    assert A._finale_deferral_hints("她回头看了一眼老周。\n老周拎起马灯往渡口走。") == []
    assert A._finale_deferral_hints("她回头望了望雨。\n老周拎起马灯往渡口走。") == []
    assert A._finale_deferral_hints("电线还在头顶呜呜地响，街上一个人也没有。") == []
    assert A._finale_deferral_hints("他什么也没有说。\n老周拎起马灯往渡口走。") == []
    assert A._finale_deferral_hints("话还没说完，他就走了。\n老周拎起马灯往渡口走。") == []
    assert A._finale_deferral_hints("明天去报到，周末回来。") == []
    assert A._finale_deferral_hints("等人们都走了，他才关灯。") == []
    assert A._finale_deferral_hints("明天再说吧。\n老周拎起马灯往渡口走。")
    assert A._finale_deferral_hints("他回头再取也行。\n老周拎起马灯往渡口走。")
    assert A._finale_deferral_hints("等雨停了，我去见陈伯。\n老周拎起马灯往渡口走。")


def test_finale_repeated_closure_block_is_deterministic_failure():
    policy = _policy(
        chapter_role="finale",
        required_change="陈屿拉下卷帘门并挂纸牌，老陈按着照片，阿菱提布包，三人往码头走。",
        must_not=[],
        ending_action="陈屿拉下卷帘门并挂纸牌；老陈把照片按在胸口，阿菱提起布包，三人往码头走。",
    )
    block = (
        "陈屿把卷帘门拉下来，铁皮哗啦啦响了一阵，到底了，他蹲下去把锁扣上，"
        "从兜里摸出一张硬纸牌，上面用记号笔写着“暂停营业”，拿细绳系在门把手上。"
        "老陈把那张照片按在胸口，手掌压着。阿菱提起装蓝格子抹布的布包，三个人一前一后，往码头走去。"
    )
    repeated_text = "天亮了，街上还是没电。\n" + block + "\n街上静得很，远处有狗叫。\n" + block
    repeated = A.normalize_report(
        _passing_raw_for(repeated_text, policy), text=repeated_text, chapter=6,
        policy=policy, prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    repeat_info = repeated["finale_gate"]["closure_repeat"]
    assert repeat_info["repeated"] is True
    assert repeat_info["longest"] >= 20
    assert any(
        c["key"] == "no_closure_repeat" and c["status"] == "failed"
        for c in repeated["finale_gate"]["checks"]
    )
    assert any(b["code"] == "finale_no_closure_repeat_failed" for b in repeated["blocking"])
    assert repeated["finale_passed"] is False
    payload = json.loads(A._repair_prompt(
        text=repeated_text, report=repeated, policy=policy, audits=[],
        motif_cap=4, max_chars=1800, known_people=[],
    ))
    assert any(c.get("key") == "no_closure_repeat" for c in payload["finale_checks"])

    clean_text = "天亮了，街上还是没电。\n" + block
    clean = A.normalize_report(
        _passing_raw_for(clean_text, policy), text=clean_text, chapter=6,
        policy=policy, prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert clean["finale_gate"]["closure_repeat"]["repeated"] is False
    assert clean["finale_passed"] is True


# ---------------------------------------------------------------------------
# Round 17：审计 JSON 漏闭合括号无损修复；同段/相邻段表单完成声明与空栏矛盾
# ---------------------------------------------------------------------------


def test_audit_extract_json_auto_closes_missing_root_brace_and_records_repair():
    valid = _raw(
        object_events=[],
        dialogue_style={"naturalness": 4, "issues": [], "summary": ""},
    )
    strict = json.dumps(valid, ensure_ascii=False)
    malformed = strict[:-1]  # 与真实 ferry ch6 探针同类：字段完整，仅漏最外层一个 }
    data, meta = A._extract_json_detailed(malformed)
    assert data is not None and data["must_not_results"] == []
    assert meta["repaired"] is True and meta["method"] == "auto_close_braces"
    assert A._extract_json(malformed) is not None

    # 截断在字符串中间不能凭空补全。
    truncated_mid_string, meta_bad = A._extract_json_detailed('{"must_not_results": ["没写完')
    assert truncated_mid_string is None and meta_bad["repaired"] is False
    truncated_after_comma, meta_comma = A._extract_json_detailed('{"must_not_results": [],')
    assert truncated_after_comma is None and meta_comma["repaired"] is False

    provider = ScriptedProvider(audits=[malformed])
    report = A.run_audit(
        provider, text="天亮了，街上还是没电。", chapter=2, policy=_normal_policy(),
        history=[], max_attempts=2, retry_backoff_seconds=0,
    )
    assert report["status"] == "reviewed"
    assert report["attempts"] == 1 and len(provider.calls) == 1
    assert report["audit_json_repairs"][0]["repaired"] is True
    assert report["audit_json_repairs"][0]["method"] == "auto_close_braces"


def test_explicit_form_completion_contradiction_detected_and_carried_to_repair():
    target_text = (
        "小满蹲下去看。玻璃板底下压着通知、信封，还有一张折了两折的表格。她伸手抽出来，"
        "是省城文保所的报名表，姓名那栏空着，照片也没贴。\n"
        "“我填完了。”她说。\n"
        "陆守拙手上停了一下，改锥尖抵在木框上。"
    )
    found = A._explicit_state_contradictions(target_text)
    assert len(found) == 1
    assert found[0]["claim"] == "填完了" and found[0]["document"] == "报名表"
    assert {item["field"] for item in found[0]["empty_fields"]} == {"姓名", "照片"}

    raw = _raw(
        object_events=[],
        dialogue_style={"naturalness": 4, "issues": [], "summary": ""},
        required_change_check=None,
    )
    policy = _normal_policy(chapter=6)
    report = A.normalize_report(
        raw, text=target_text, chapter=6, policy=policy,
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert report["explicit_contradictions"] and report["continuity_passed"] is False
    blocking = [b for b in report["blocking"] if b["code"] == "explicit_state_contradiction"]
    assert blocking and "报名表" in blocking[0]["reason"]
    assert A.build_delivery(True, report)["final_delivery_passed"] is False
    payload = json.loads(A._repair_prompt(
        text=target_text, report=report, policy=policy, audits=[],
        motif_cap=4, max_chars=1800, known_people=[],
    ))
    assert payload["explicit_contradictions"][0]["document"] == "报名表"
    assert "显性状态矛盾" in A.REPAIR_SYSTEM

    # 合法不同字段/先否后补写不得误报。
    clean_sign = "转租同意书，底下老陈的签名已经签好了，日期空着。"
    assert A._explicit_state_contradictions(clean_sign) == []
    clean_refill = (
        "回到铺面，报名表还压在镇纸底下。她坐下来，把没填完的几栏补上，字比刚才稳了些。"
        "填完对着灯看了一遍，折好，塞进信封，拿浆糊封了口。"
    )
    assert A._explicit_state_contradictions(clean_refill) == []
    assert A._explicit_state_contradictions("报名表姓名空着，照片没贴。\n他没把表填完，只填了前两栏。") == []
    clean_report = A.normalize_report(
        _raw(object_events=[], dialogue_style={"naturalness": 4, "issues": []}),
        text=clean_refill, chapter=2, policy=_normal_policy(chapter=2),
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    assert clean_report["explicit_contradictions"] == []
    assert clean_report["continuity_passed"] is True


# ---------------------------------------------------------------------------
# Round 18：旧事实门降噪、显性矛盾扩展（材料/口供/时间线/转手）、终章余韵边界
# ---------------------------------------------------------------------------


def test_r18_ending_allows_short_afterglow_but_blocks_long_epilogue():
    action = (
        "小满把怀表揣进棉袄内兜，背起装着铜钟锤的帆布包走下台阶，朝街口公交站走去。"
        "陆守拙站在修表铺门口，把“陆记修表”的旧木牌挂正，退后半步看了看。"
    )
    policy = _policy(chapter_role="finale", required_change=action, ending_action=action, must_not=[])
    base_para = action
    short_text = base_para + "\n车门开了，她抬脚上去。"
    long_tail = "船离了岸，码头的灯一盏盏往后退，陈屿坐在舱边，问她取片单上写的谁的名字，她说是我妈。"
    long_text = base_para + "\n" + long_tail

    def _raw_finale(text: str, ending_evidence: str) -> dict:
        last = A.last_paragraph(text)
        checks = {
            key: {
                "status": "passed",
                "evidence": ending_evidence if key == "ending_action" else last,
                "reason": "",
            }
            for key in A.FINALE_KEYS
        }
        return _raw(
            must_not_results=[],
            required_change_check={"status": "satisfied", "evidence": ending_evidence},
            finale_gate=checks,
        )

    short_tail = A._ending_evidence_tail_chars(base_para, short_text)
    assert short_tail is not None and short_tail <= 30
    short_rep = A.normalize_report(
        _raw_finale(short_text, base_para), text=short_text, chapter=6, policy=policy,
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    short_ending = next(c for c in short_rep["finale_gate"]["checks"] if c["key"] == "ending_action")
    assert short_ending["status"] == "passed"
    assert short_rep["finale_passed"] is True

    long_tail_chars = A._ending_evidence_tail_chars(base_para, long_text)
    assert long_tail_chars is not None and long_tail_chars > 30
    long_rep = A.normalize_report(
        _raw_finale(long_text, base_para), text=long_text, chapter=6, policy=policy,
        prior_ledger=[], prior_fact_ledger=[], focus_entries=[], audits=[],
    )
    long_ending = next(c for c in long_rep["finale_gate"]["checks"] if c["key"] == "ending_action")
    assert long_ending["status"] == "uncertain"
    assert "最后一段" in long_ending["reason"] and "上限 30" in long_ending["reason"]
    assert long_rep["finale_passed"] is False
    assert any(b["code"] == "finale_ending_action_uncertain" for b in long_rep["blocking"])


def test_r18_fact_evidence_quote_normalization_and_reason_not_referenced():
    quote_text = (
        "“那晚我出来看的时候，船是没开灯，可船绳是解开的。我以为是风刮的，就重新系上了。”\n"
        "老周把信封放进帆布袋。"
    )
    # 模型把句号放在后引号外/引文末尾缺后引号：实质引文一致，不应误判 fact_event_evidence_invalid。
    evidence = "“那晚我出来看的时候，船是没开灯，可船绳是解开的。我以为是风刮的，就重新系上了。"
    assert A.evidence_in_text(evidence, quote_text)
    assert A.evidence_in_text("那晚我出来看的时候，船是没开灯", quote_text)
    assert not A.evidence_in_text("“那晚我出来看的时候，船是开了灯的", quote_text)

    prior = [{
        "entry_id": "fact_1_02", "category": "time", "subject": "取片单日期",
        "value": "九月十四", "holder": "", "speaker": "", "chapter": 1,
        "evidence": "取片单上压着九月十四。",
    }]
    raw = _raw(
        object_events=[],
        dialogue_style={"naturalness": 4, "issues": [], "summary": ""},
        fact_events=[{
            "category": "testimony", "subject": "十年前那晚渡口", "speaker": "陈伯",
            "value": "陈伯称那晚船没开灯、船绳解开后重新系上", "evidence": evidence,
        }],
        prior_fact_checks=[{
            "entry_id": "fact_1_02", "status": "uncertain", "evidence": "",
            "reason": "本章未再提取片单日期，无原文可定位。",
        }],
    )
    report = A.normalize_report(
        raw, text=quote_text, chapter=2, policy=_normal_policy(chapter=2),
        prior_ledger=[], prior_fact_ledger=prior, prior_object_ledger=[],
        focus_entries=[], audits=[], known_people=["老周", "陈伯"],
    )
    assert all(e["evidence_verified"] for e in report["fact_events"])
    assert not any(b["code"] == "fact_event_evidence_invalid" for b in report["blocking"])
    assert report["prior_fact_checks"][0]["status"] == "not_referenced"
    assert report["fact_continuity_passed"] is True


def test_r18_fact_alias_transfer_destruction_location_updates_but_no_silent_drift():
    text = (
        "陈屿把底片夹进晾片夹。\n"
        "老周把存根搁进布袋。\n"
        "阿宁跟上，往渡口方向走。\n"
        "烧到一半他松了手，灰烬落在搪瓷盘里。\n"
        "旧信封在阿宁手里。"
    )
    prior = [
        {"entry_id": "fact_1_01", "category": "custody", "subject": "旧胶卷", "value": "陈屿",
         "holder": "陈屿", "speaker": "", "chapter": 1, "evidence": "陈屿把底片夹进晾片夹。"},
        {"entry_id": "fact_1_02", "category": "custody", "subject": "出诊记录存根", "value": "老周",
         "holder": "老周", "speaker": "", "chapter": 2, "evidence": "存根夹在班次本里。"},
        {"entry_id": "fact_1_03", "category": "location", "subject": "阿宁", "value": "船棚内桌边矮凳上",
         "holder": "", "speaker": "", "chapter": 4, "evidence": "人又退回来，在桌边那把矮凳上坐下了。"},
        {"entry_id": "fact_1_04", "category": "custody", "subject": "合影底片", "value": "陈屿",
         "holder": "陈屿", "speaker": "", "chapter": 1, "evidence": "合影底片在抽屉里。"},
        {"entry_id": "fact_1_05", "category": "custody", "subject": "旧信封", "value": "老周",
         "holder": "老周", "speaker": "", "chapter": 1, "evidence": "信封收进抽屉。"},
    ]
    raw = _raw(
        object_events=[],
        dialogue_style={"naturalness": 4, "issues": [], "summary": ""},
        fact_events=[
            {"category": "custody", "subject": "旧胶卷底片", "value": "陈屿", "holder": "陈屿",
             "speaker": "", "evidence": "陈屿把底片夹进晾片夹。"},
            {"category": "custody", "subject": "出诊记录存根", "value": "阿宁", "holder": "阿宁",
             "speaker": "", "evidence": "老周把存根搁进布袋。"},
            {"category": "location", "subject": "阿宁", "value": "往渡口方向走", "holder": "",
             "speaker": "", "evidence": "阿宁跟上，往渡口方向走。"},
            {"category": "custody", "subject": "合影底片", "value": "已烧毁", "holder": "已烧毁",
             "speaker": "", "evidence": "烧到一半他松了手，灰烬落在搪瓷盘里。"},
            {"category": "custody", "subject": "旧信封", "value": "阿宁", "holder": "阿宁",
             "speaker": "", "evidence": "旧信封在阿宁手里。"},
        ],
        prior_fact_checks=[
            {"entry_id": "fact_1_01", "status": "consistent",
             "evidence": "陈屿把旧胶卷夹进晾片夹。", "reason": ""},
            {"entry_id": "fact_1_02", "status": "uncertain",
             "evidence": "老周把存根搁进布袋。", "reason": "事实与前章记录不同，但验收未确认是明确更新/更正；按未通过处理"},
            {"entry_id": "fact_1_03", "status": "consistent",
             "evidence": "阿宁跟上，往渡口方向走。", "reason": ""},
            {"entry_id": "fact_1_04", "status": "uncertain",
             "evidence": "烧到一半他松了手，灰烬落在搪瓷盘里。", "reason": "事实与前章记录不同，但验收未确认是明确更新/更正；按未通过处理"},
            {"entry_id": "fact_1_05", "status": "consistent",
             "evidence": "旧信封在阿宁手里。", "reason": ""},
        ],
    )
    report = A.normalize_report(
        raw, text=text, chapter=5, policy=_normal_policy(chapter=5),
        prior_ledger=[], prior_fact_ledger=prior, prior_object_ledger=[],
        focus_entries=[], audits=[], known_people=["陈屿", "老周", "阿宁"],
    )
    checks = {c["entry_id"]: c for c in report["prior_fact_checks"]}
    assert checks["fact_1_01"]["status"] == "consistent"
    assert checks["fact_1_01"]["source"] == "deterministic_fact_event"
    assert checks["fact_1_02"]["status"] == "updated"
    assert checks["fact_1_02"]["source"] == "deterministic_transfer"
    assert checks["fact_1_03"]["status"] == "updated"
    assert checks["fact_1_03"]["source"] == "deterministic_fact_update"
    assert checks["fact_1_04"]["status"] == "updated"
    assert checks["fact_1_04"]["source"] == "deterministic_transfer"
    # 无转交/收置/销毁线索的持有人变化仍保留 uncertain，不静默放过。
    assert checks["fact_1_05"]["status"] == "uncertain"
    assert any(
        b["code"] == "fact_uncertain" and b.get("ref") == "fact_1_05"
        for b in report["blocking"]
    )
    ledger = {row["entry_id"]: row for row in report["fact_ledger_after"]}
    assert ledger["fact_1_01"]["holder"] == "陈屿"
    assert ledger["fact_1_02"]["holder"] == "阿宁"
    assert ledger["fact_1_03"]["value"] == "往渡口方向走"
    assert ledger["fact_1_04"]["holder"] == "已烧毁"
    assert ledger["fact_1_05"]["holder"] == "老周"
    assert report["fact_continuity_passed"] is False


def test_r18_explicit_material_state_conflict_detected_and_clean_progression_allowed():
    bad = (
        "陈屿站在柜台后面，手边是那瓶没拆封的显影液，标签上的日期是七年前的。"
        "他其实已经配好了，底片就挂在里头，红灯底下晾着。"
    )
    hits = A._explicit_state_contradictions(bad, chapter=3)
    assert len(hits) == 1
    assert hits[0]["kind"] == "material_state_conflict"
    assert hits[0]["document"] == "显影液" and hits[0]["claim"] == "已经配好"

    clean = (
        "暗房抽屉里那瓶显影液没拆封，标签上的日期是七年前的。他拧开盖子闻了一下，"
        "把药水倒进量杯，先开灯配药。"
    )
    assert not any(
        item.get("kind") == "material_state_conflict"
        for item in A._explicit_state_contradictions(clean, chapter=2)
    )
    policy = _normal_policy(chapter=3)
    report = A.normalize_report(
        _raw(object_events=[], dialogue_style={"naturalness": 4, "issues": []}),
        text=bad, chapter=3, policy=policy, prior_ledger=[], prior_fact_ledger=[],
        prior_object_ledger=[], focus_entries=[], audits=[], known_people=["陈屿", "老陈"],
    )
    assert report["explicit_contradictions"][0]["kind"] == "material_state_conflict"
    assert report["continuity_passed"] is False
    assert A.build_delivery(True, report)["final_delivery_passed"] is False
    payload = json.loads(A._repair_prompt(
        text=bad, report=report, policy=policy, audits=[],
        motif_cap=4, max_chars=1800, known_people=["陈屿", "老陈"],
    ))
    assert payload["explicit_contradictions"][0]["kind"] == "material_state_conflict"
    assert "material_state_conflict" in A.REPAIR_SYSTEM


def test_r18_explicit_testimony_reversal_catches_denial_but_skips_reveal_and_questions():
    prior = [{
        "entry_id": "fact_1_03", "category": "testimony",
        "subject": "七年前那晚母亲离开时老陈所在位置",
        "value": "老陈在暗房给渔队赶照片，没去送", "speaker": "老陈", "chapter": 1,
        "evidence": "“后来你妈走了。”老陈说，“我弄完那批照片，去医院，晚了。”",
    }]
    text = (
        "老陈往前迈了一步，鞋底踩在水渍上。\n"
        "“那天晚上，”他开口，声音哑得厉害，“我没去医院。你妈让我去，我说照片赶完就去。"
        "其实照片早赶完了，我坐在暗房里没动。”"
    )
    hits = A._explicit_state_contradictions(
        text, prior_fact_ledger=prior, chapter=5, known_people=["老陈", "陈屿"],
    )
    assert [h["kind"] for h in hits] == ["testimony_reversal_conflict"]
    assert hits[0]["claim"] == "去医院" and hits[0]["prior_evidence"]

    # “根本没值夜班”属明示改口/承认先前说法不实，不报；问句/假设/为什么也不报。
    reveal_prior = [{
        "entry_id": "fact_1_04", "category": "testimony", "subject": "九月十四值夜班",
        "value": "阿宁称自己值夜班，记录上写着", "speaker": "阿宁", "chapter": 1,
        "evidence": "那天晚上我值夜班，记录上写着呢。",
    }]
    reveal_text = (
        "阿宁站起来。\n"
        "“那天晚上我根本没值夜班。我去了渡口，看见她上了船，陈伯替我签的字。”"
    )
    assert not any(
        h["kind"] == "testimony_reversal_conflict"
        for h in A._explicit_state_contradictions(
            reveal_text, prior_fact_ledger=reveal_prior, chapter=5, known_people=["阿宁", "陈伯"],
        )
    )
    question_text = "陈屿看着阿菱。\n“你当年为什么没把胶卷送来？”"
    assert not any(
        h["kind"] == "testimony_reversal_conflict"
        for h in A._explicit_state_contradictions(
            question_text, prior_fact_ledger=prior, chapter=1, known_people=["陈屿", "阿菱"],
        )
    )
    hypothetical = "老陈坐在灯下。\n“如果我没去医院，你妈会不会多等一会儿？”"
    assert not any(
        h["kind"] == "testimony_reversal_conflict"
        for h in A._explicit_state_contradictions(
            hypothetical, prior_fact_ledger=prior, chapter=5, known_people=["老陈"],
        )
    )
    # 未来计划/一时气话改变主意：本章明说“那话是气头上撂的/第二天照常来了”，不报口供矛盾。
    plan_prior = [{
        "entry_id": "fact_1_03", "category": "testimony", "subject": "小满明天去省城面试",
        "value": "小满声称明天就去省城面试，不来了", "speaker": "小满", "chapter": 1,
        "evidence": "“我明天就去省城面试，不来了。”",
    }]
    plan_text = (
        "第二天一早，小满没去省城。她昨晚跟陆守拙说的是“明天就去省城面试，不来了”，"
        "可那话是气头上撂的。她回去想了一夜，第二天还是照常来了，只是没提这茬。"
    )
    assert not any(
        h["kind"] == "testimony_reversal_conflict"
        for h in A._explicit_state_contradictions(
            plan_text, prior_fact_ledger=plan_prior, chapter=2, known_people=["小满", "陆守拙"],
        )
    )


def test_r18_explicit_timeline_countdown_and_clock_conflict_calibrated():
    countdown_prior = [{
        "entry_id": "fact_1_02", "category": "time", "subject": "省城报名截止",
        "value": "还有四天", "speaker": "小满", "chapter": 1,
        "evidence": "报名截止还有四天，我材料还没交。",
    }]
    text = (
        "天刚亮透，小满就踩着雪过来了。\n"
        "“报了。四天截止，我材料还没交齐。”\n"
        "“报名截止是四天后，材料还差一份街道的证明。”"
    )
    hits = A._explicit_state_contradictions(
        text, prior_fact_ledger=countdown_prior, chapter=2, known_people=["小满"],
    )
    assert [h["kind"] for h in hits] == ["timeline_countdown_conflict"]
    assert hits[0]["document"] == "省城报名截止"

    # 无跨日标记，或倒计时已正确递减/改期，不报。
    same_day = "小满把报名表收好。\n“报名截止是四天后，材料还差证明。”"
    assert not any(
        h["kind"] == "timeline_countdown_conflict"
        for h in A._explicit_state_contradictions(
            same_day, prior_fact_ledger=countdown_prior, chapter=2, known_people=["小满"],
        )
    )
    next_day_ok = "天刚亮透，小满就踩着雪过来了。\n“报名截止还有三天，材料还差证明。”"
    assert not any(
        h["kind"] == "timeline_countdown_conflict"
        for h in A._explicit_state_contradictions(
            next_day_ok, prior_fact_ledger=countdown_prior, chapter=2, known_people=["小满"],
        )
    )
    # 跨章不紧邻（前章不是上一章）也不报。
    assert not any(
        h["kind"] == "timeline_countdown_conflict"
        for h in A._explicit_state_contradictions(
            text, prior_fact_ledger=countdown_prior, chapter=3, known_people=["小满"],
        )
    )

    clock_prior = [{
        "entry_id": "fact_3_02", "category": "testimony", "subject": "姐姐上船那晚",
        "value": "阿宁称那晚她在渡口候船棚，看见姐姐一个人上了船，时间十点过了不到十点半",
        "speaker": "阿宁", "chapter": 3,
        "evidence": "“十点过了，不到十点半。”",
    }]
    clock_text = "“他给了我这个。”老周指了指表，“我姐的。她说那晚她上了船，九点半那班。”"
    clock_hits = A._explicit_state_contradictions(
        clock_text, prior_fact_ledger=clock_prior, chapter=4, known_people=["老周", "阿宁"],
    )
    assert [h["kind"] for h in clock_hits] == ["timeline_clock_conflict"]
    assert clock_hits[0]["claim"] == "09:30"
    # 前章账本已记录新钟点（分歧已发生）不重复追责。
    clock_prior_latest = clock_prior + [{
        "entry_id": "fact_4_01", "category": "testimony", "subject": "姐姐上船那晚",
        "value": "陈伯称姐姐那晚问末班船，说九点半", "speaker": "陈伯", "chapter": 4,
        "evidence": "“我说九点半。她说赶得上。”",
    }]
    assert not any(
        h["kind"] == "timeline_clock_conflict"
        for h in A._explicit_state_contradictions(
            clock_text, prior_fact_ledger=clock_prior_latest, chapter=5,
            known_people=["老周", "阿宁", "陈伯"],
        )
    )
    # 不同地点/日期限定（南岸 vs 九月十四）不硬判为同一事件。
    other_prior = [{
        "entry_id": "fact_3_05", "category": "testimony", "subject": "南岸末班船",
        "value": "陈伯称姐姐曾问南岸末班船几点收，他答九点二十", "speaker": "陈伯", "chapter": 3,
        "evidence": "“有一回她问我，南岸那边的船，末班几点收。我说九点二十。”",
    }]
    other_text = "“九月十四……末班，九点四十收的船。”陈伯把簿子摊在摊板上。"
    assert not any(
        h["kind"] == "timeline_clock_conflict"
        for h in A._explicit_state_contradictions(
            other_text, prior_fact_ledger=other_prior, chapter=4, known_people=["陈伯"],
        )
    )


def test_r18_explicit_object_handoff_conflict_requires_no_transfer_or_alternate_item():
    prior = [{
        "entry_id": "fact_4_04", "category": "custody", "subject": "姐姐的旧表",
        "value": "老周", "holder": "老周", "speaker": "", "chapter": 4,
        "evidence": "老周把表接过来。",
    }]
    gap = "陈伯把布包往桌上一放，解开，里头是只旧表，表带磨得发亮。"
    hits = A._explicit_state_contradictions(
        gap, prior_fact_ledger=prior, chapter=5, known_people=["老周", "陈伯", "阿宁"],
    )
    assert [h["kind"] for h in hits] == ["object_handoff_conflict"]
    assert hits[0]["document"] == "姐姐的旧表"
    assert hits[0]["prior_holder"] == "老周" and hits[0]["claim"] == "陈伯持有"

    transferred = "老周把旧表递给陈伯，陈伯把布包往桌上一放，解开，里头是只旧表。"
    assert not any(
        h["kind"] == "object_handoff_conflict"
        for h in A._explicit_state_contradictions(
            transferred, prior_fact_ledger=prior, chapter=5, known_people=["老周", "陈伯"],
        )
    )
    alternate = "陈伯把布包往桌上一放，解开，里头是另一块旧表。"
    assert not any(
        h["kind"] == "object_handoff_conflict"
        for h in A._explicit_state_contradictions(
            alternate, prior_fact_ledger=prior, chapter=5, known_people=["老周", "陈伯"],
        )
    )
    same_holder = "老周把布包往桌上一放，解开，里头是只旧表。"
    assert not any(
        h["kind"] == "object_handoff_conflict"
        for h in A._explicit_state_contradictions(
            same_holder, prior_fact_ledger=prior, chapter=5, known_people=["老周", "陈伯"],
        )
    )
    prior_obj = [{"object": "旧表", "holder": "老周", "last_seen_chapter": 4}]
    events = [{
        "object": "旧表", "action": "handed_over", "actor": "老周", "recipient": "陈伯",
        "from_holder": "老周", "holder_after": "陈伯", "evidence": "老周把旧表递给陈伯。",
    }]
    assert not any(
        h["kind"] == "object_handoff_conflict"
        for h in A._explicit_state_contradictions(
            gap, prior_object_ledger=prior_obj, object_events=events, chapter=5,
            known_people=["老周", "陈伯"],
        )
    )


# ---------------------------------------------------------------------------
# Round 19：R18 暴露的三个旧门残余误报收窄（时间粒度、烧毁物未出现、链式转手）
# ---------------------------------------------------------------------------


def test_r19_time_granularity_treats_extra_departure_time_as_extension_not_change():
    # R18 belltower ch3 型：旧事实“明天九点”，本章“九点面试，七点半去车站”。
    assert not A._fact_changed_materially(
        "time", {"value": "明天九点"}, {"value": "九点面试，七点半去车站"}
    )
    # 同一天但钟点互斥仍是改期；不同日期仍是改期；原测试的扩展/转述保持。
    assert A._fact_changed_materially(
        "time", {"value": "明天九点"}, {"value": "明天十点"}
    )
    assert A._fact_changed_materially(
        "time", {"value": "明天下午"}, {"value": "后天"}
    )
    assert not A._fact_changed_materially(
        "time", {"value": "明早七点的车"}, {"value": "明早七点的车，后天回来"}
    )

    prior = [{
        "entry_id": "fact_1_02", "category": "time", "subject": "小满省城面试",
        "value": "明天九点", "speaker": "小满", "chapter": 1,
        "evidence": "我明天就去省城面试……九点。",
    }]
    text = "九点面试，我七点半就得去车站。"
    raw = _raw(
        object_events=[], dialogue_style={"naturalness": 4, "issues": []},
        fact_events=[{
            "category": "time", "subject": "小满省城面试", "speaker": "小满",
            "value": "九点面试，七点半去车站", "evidence": "九点面试，我七点半就得去车站。",
        }],
        prior_fact_checks=[{
            "entry_id": "fact_1_02", "status": "uncertain",
            "evidence": "九点面试，我七点半就得去车站。",
            "reason": "事实与前章记录不同，但验收未确认是明确更新/更正；按未通过处理",
        }],
    )
    report = A.normalize_report(
        raw, text=text, chapter=3, policy=_normal_policy(chapter=3),
        prior_ledger=[], prior_fact_ledger=prior, prior_object_ledger=[],
        focus_entries=[], audits=[], known_people=["小满"],
    )
    check = report["prior_fact_checks"][0]
    assert check["status"] == "consistent"
    assert report["fact_continuity_passed"] is True
    assert not any(b["code"] == "fact_uncertain" for b in report["blocking"])


def test_r19_state_absent_with_empty_consistent_becomes_not_referenced_but_mention_still_blocks():
    prior = [{
        "entry_id": "st_5_02", "subject": "上弦记录本", "category": "object",
        "action": "burned", "state": "已投入炉膛烧透，只剩纸灰",
        "restriction_class": "unrecoverable", "irreversible": True, "chapter": 5,
        "evidence": "他把记录本丢进炉子。",
    }]
    raw = _raw(
        object_events=[], dialogue_style={"naturalness": 4, "issues": []},
        prior_state_checks=[{
            "entry_id": "st_5_02", "status": "consistent", "evidence": "",
            "reason": "上弦记录本在本章完全未出现，无相反状态。",
        }],
    )
    absent_text = "小满把帆布包提起来，往肩上一甩。她走下台阶，雪在脚底下响。"
    absent = A.normalize_report(
        raw, text=absent_text, chapter=6, policy=_normal_policy(chapter=6),
        prior_ledger=prior, prior_fact_ledger=[], prior_object_ledger=[],
        focus_entries=[], audits=[], known_people=["小满", "陆守拙"],
    )
    check = absent["prior_state_checks"][0]
    assert check["status"] == "not_referenced"
    assert "absent_guard" in check["source"]
    assert absent["continuity_passed"] is True
    assert not any(b["code"] == "irreversible_state_uncertain" for b in absent["blocking"])

    # 只要正文出现主体/核心指代，空证据 consistent 仍必须降 uncertain（不能静默放过）。
    mentioned_text = "她把上弦记录本摊开，纸页已经发脆。"
    mentioned = A.normalize_report(
        raw, text=mentioned_text, chapter=6, policy=_normal_policy(chapter=6),
        prior_ledger=prior, prior_fact_ledger=[], prior_object_ledger=[],
        focus_entries=[], audits=[], known_people=["小满", "陆守拙"],
    )
    assert mentioned["prior_state_checks"][0]["status"] == "uncertain"
    assert mentioned["continuity_passed"] is False
    assert any(b["code"] == "irreversible_state_uncertain" for b in mentioned["blocking"])


def test_r19_object_handed_over_chain_allowed_but_unrelated_repeat_still_blocks():
    chain_text = "陈伯把旧表交给老周。老周把旧表交给陈屿。"
    chain_raw = _raw(
        object_events=[
            {"object": "旧表", "action": "handed_over", "actor": "陈伯", "recipient": "老周",
             "from_holder": "陈伯", "holder_after": "老周", "evidence": "陈伯把旧表交给老周。"},
            {"object": "旧表", "action": "handed_over", "actor": "老周", "recipient": "陈屿",
             "from_holder": "老周", "holder_after": "陈屿", "evidence": "老周把旧表交给陈屿。"},
        ],
        dialogue_style={"naturalness": 4, "issues": []},
    )
    chain = A.normalize_report(
        chain_raw, text=chain_text, chapter=4, policy=_normal_policy(chapter=4),
        prior_ledger=[], prior_fact_ledger=[], prior_object_ledger=[],
        focus_entries=[], audits=[], known_people=["陈伯", "老周", "陈屿"],
    )
    assert not any(c["code"] == "object_repeat_action" for c in chain["object_conflicts"])
    watch = next(e for e in chain["object_ledger_after"] if e["object"] == "旧表")
    assert watch["holder"] == "陈屿"

    repeat_text = "陈伯把旧表交给老周。陈伯又把旧表交给阿宁。"
    repeat_raw = _raw(
        object_events=[
            {"object": "旧表", "action": "handed_over", "actor": "陈伯", "recipient": "老周",
             "from_holder": "陈伯", "holder_after": "老周", "evidence": "陈伯把旧表交给老周。"},
            {"object": "旧表", "action": "handed_over", "actor": "陈伯", "recipient": "阿宁",
             "from_holder": "陈伯", "holder_after": "阿宁", "evidence": "陈伯又把旧表交给阿宁。"},
        ],
        dialogue_style={"naturalness": 4, "issues": []},
    )
    repeated = A.normalize_report(
        repeat_raw, text=repeat_text, chapter=4, policy=_normal_policy(chapter=4),
        prior_ledger=[], prior_fact_ledger=[], prior_object_ledger=[],
        focus_entries=[], audits=[], known_people=["陈伯", "老周", "阿宁"],
    )
    assert any(c["code"] == "object_repeat_action" for c in repeated["object_conflicts"])
    assert repeated["object_continuity_passed"] is False


def test_r19_generalization_hard_negatives_cross_material_implicit_transfer_place_qualifier():
    # 同段两种材料：显影液没拆封 + 定影液已配好，不是同一材料状态矛盾。
    cross_material = "操作台上那瓶显影液还没拆封，定影液已经配好了。"
    assert not any(
        h["kind"] == "material_state_conflict"
        for h in A._explicit_state_contradictions(cross_material, chapter=3)
    )
    # 真同材料仍命中。
    same_material = "操作台上那瓶显影液还没拆封。十分钟后，他已经配好了药液，底片挂在里头。"
    assert any(
        h["kind"] == "material_state_conflict"
        for h in A._explicit_state_contradictions(same_material, chapter=3)
    )

    # 隐式交接：“推到沈墨面前”后沈墨持有，不应按无转手误报。
    prior = [{
        "entry_id": "fact_3_01", "category": "custody", "subject": "档案室钥匙",
        "value": "顾言", "holder": "顾言", "speaker": "", "chapter": 3,
        "evidence": "顾言收好钥匙。",
    }]
    implicit = "顾言把档案室钥匙推到沈墨面前。沈墨把档案室钥匙放进抽屉。"
    assert not any(
        h["kind"] == "object_handoff_conflict"
        for h in A._explicit_state_contradictions(
            implicit, prior_fact_ledger=prior, chapter=4, known_people=["顾言", "沈墨"],
        )
    )
    gap = "沈墨从抽屉里拿出档案室钥匙，掂了掂。"
    assert any(
        h["kind"] == "object_handoff_conflict"
        for h in A._explicit_state_contradictions(
            gap, prior_fact_ledger=prior, chapter=4, known_people=["顾言", "沈墨"],
        )
    )

    # 东站 vs 西站是不同地点限定，不硬判同一末班车钟点矛盾。
    east_west_prior = [{
        "entry_id": "fact_3_02", "category": "testimony", "subject": "东站末班车时间",
        "value": "老秦称东站末班车是十点十分", "speaker": "老秦", "chapter": 3,
        "evidence": "“东站末班车十点十分。”",
    }]
    east_west_text = "“西站末班车九点四十。”调度员把登记簿推过来。"
    assert not any(
        h["kind"] == "timeline_clock_conflict"
        for h in A._explicit_state_contradictions(
            east_west_text, prior_fact_ledger=east_west_prior, chapter=4,
            known_people=["老秦", "调度员"],
        )
    )
