# -*- coding: utf-8 -*-
"""章节合同写后验收：must_not / 不可逆状态账本 / 终章收束门 / 焦点冷却 / 分层交付。"""
from __future__ import annotations

import json
import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app.authoriality import acceptance as A  # noqa: E402
from app.authoriality import contract as C  # noqa: E402
from app.authoriality.context import build_soft_selection, prepare_authorial_context  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.generation import engine as E  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402
from app.models import Generation, Project  # noqa: E402

client = TestClient(fastapi_app)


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


def _project(db, title: str = "accept") -> Project:
    project = Project(
        title=f"authorial-acceptance-test-{title}",
        target_length=5000, generation_length=1800, mode="quick", status="created",
        genre="悬疑", premise="雨夜渡口，两个不肯先开口的人。", reference_novel_ids=[],
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _policy(**over):
    data = {
        "chapter": 6,
        "chapter_role": "finale",
        "closure_level": "high",
        "linger_budget": 0.7,
        "focus_count": 2,
        "required_change": "老周把修好的收音机交给阿宁，两人并肩坐在门槛上听雨，不抛新悬念。",
        "must_not": ["不得新增铁盒谜团", "不得追加新的悬念", "不得重新出现已烧毁的船票"],
        "ending_action": "老周把修好的收音机交给阿宁，两人并肩坐在门槛上听雨。",
        "expected_revision": 0,
    }
    data.update(over)
    return A.normalize_policy(data)


class RecordingProvider:
    def __init__(self, reply: str | Exception, *, model: str = "fake-audit") -> None:
        self.reply = reply
        self.model = model
        self.calls: list[tuple[str, str, dict]] = []

    def chat(self, system: str, user: str, constraints: dict | None = None, **kwargs) -> str:
        self.calls.append((system, user, kwargs))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _raw(**over) -> dict:
    data = {
        "must_not_results": [],
        "required_change_check": None,
        "state_events": [],
        "prior_state_checks": [],
        "focus_usage": [],
        "finale_gate": None,
    }
    data.update(over)
    return data


FINALE_TEXT = (
    "雨停之前，老周把修好的收音机递给阿宁，说：“修不好也听。”阿宁接过，坐到门槛上。\n"
    "两人并肩坐在门槛上听雨，谁也没有再提明天。"
)


def _finale_all_passed(**over) -> dict:
    last = A.last_paragraph(FINALE_TEXT)
    checks = {
        key: {"status": "passed", "evidence": last if key != "ending_action" else last, "reason": ""}
        for key in A.FINALE_KEYS
    }
    checks.update(over)
    return checks


def _passing_raw() -> dict:
    return _raw(
        must_not_results=[
            {"id": "must_not_001", "status": "satisfied", "evidence": "谁也没有再提明天"},
            {"id": "must_not_002", "status": "satisfied", "evidence": "谁也没有再提明天"},
            {"id": "must_not_003", "status": "satisfied", "evidence": "把修好的收音机递给阿宁"},
        ],
        required_change_check={
            "status": "satisfied", "evidence": "把修好的收音机递给阿宁",
        },
        finale_gate=_finale_all_passed(),
    )


# ---------------------------------------------------------------------------
# 1) 合约字段与提示词
# ---------------------------------------------------------------------------


def test_policy_must_not_and_ending_action_validate_store_and_effective(db):
    project = _project(db, "policy")
    out = C.set_chapter_policy(
        db, project.id, 6,
        C.ChapterPolicyRequest(
            chapter_role="finale", closure_level="high", linger_budget=0.7, focus_count=2,
            required_change="把收音机交给阿宁。",
            must_not=[" 不得追加新的悬念 ", "不得追加新的悬念", "不得新增铁盒谜团"],
            ending_action="老周把修好的收音机交给阿宁。",
            expected_revision=0,
        ),
    )
    policy = out["chapter_policy"]
    assert policy["must_not"] == ["不得追加新的悬念", "不得新增铁盒谜团"]
    assert policy["ending_action"] == "老周把修好的收音机交给阿宁。"
    effective = C.get_contract_snapshot(db, project.id, chapter=6)["effective"]
    assert effective["must_not"] == policy["must_not"]
    assert effective["ending_action"] == policy["ending_action"]
    assert C.meta_payload()["limits"]["max_must_not"] == C.MAX_MUST_NOT

    with pytest.raises(ValidationError):
        C.ChapterPolicyRequest(
            chapter_role="finale", closure_level="high", linger_budget=0.7, focus_count=2,
            must_not=[""], expected_revision=0,
        )
    with pytest.raises(ValidationError):
        C.ChapterPolicyRequest(
            chapter_role="finale", closure_level="high", linger_budget=0.7, focus_count=2,
            must_not=["x"] * (C.MAX_MUST_NOT + 1), expected_revision=0,
        )
    with pytest.raises(ValidationError):
        C.ChapterPolicyRequest(
            chapter_role="finale", closure_level="high", linger_budget=0.7, focus_count=2,
            must_not=["x" * (C.MAX_TEXT_CHARS + 1)], expected_revision=0,
        )


def test_chapter_policy_http_accepts_must_not_and_ending_action(db):
    project = _project(db, "policy-http")
    base = f"/api/projects/{project.id}/authorial-contract"
    response = client.put(
        f"{base}/chapters/6",
        json={
            "chapter_role": "finale", "closure_level": "high",
            "linger_budget": 0.7, "focus_count": 2,
            "required_change": "把收音机交给阿宁。",
            "must_not": ["不得追加新的悬念", "不得追加新的悬念", "不得新增铁盒谜团"],
            "ending_action": "老周把修好的收音机交给阿宁。",
            "expected_revision": 0,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["chapter_policy"]["must_not"] == ["不得追加新的悬念", "不得新增铁盒谜团"]
    assert body["chapter_policy"]["ending_action"] == "老周把修好的收音机交给阿宁。"
    assert body["effective"]["must_not"] == body["chapter_policy"]["must_not"]
    assert body["effective"]["ending_action"] == body["chapter_policy"]["ending_action"]


def test_soft_selection_renders_must_not_ending_action_and_focus_cooldown():
    entries = [
        {"id": "ae_a", "kind": "obsession", "text": "旧收音机里忽强忽弱的沙沙声", "scope": "book",
         "status": "pinned", "source": "author"},
        {"id": "ae_b", "kind": "obsession", "text": "阿宁手腕上的旧纱布", "scope": "book",
         "status": "confirmed", "source": "author"},
        {"id": "ae_c", "kind": "scene_priority", "text": "两人并肩坐在门槛上", "scope": "book",
         "status": "confirmed", "source": "author"},
        {"id": "ae_d", "kind": "obsession", "text": "这章必须出现的旧茶缸", "scope": "chapter",
         "scope_ref": "第6章", "status": "confirmed", "source": "author"},
    ]
    policies = {
        "6": {
            "chapter": 6, "chapter_role": "finale", "closure_level": "high",
            "linger_budget": 0.7, "focus_count": 2,
            "required_change": "把收音机交给阿宁。",
            "must_not": ["不得新增铁盒谜团", "不得追加新的悬念"],
            "ending_action": "老周把修好的收音机交给阿宁。",
            "source": "author", "status": "confirmed",
        }
    }
    # 无历史：旧行为——按 focus_count=2 选置顶的 ae_a 与 scene_priority，不出现冷却。
    fresh = build_soft_selection(entries, policies, 6)
    assert [item["id"] for item in fresh["soft_layer"] if item["kind"] == "obsession"] == ["ae_a"]
    assert [item["id"] for item in fresh["soft_layer"] if item["kind"] == "scene_priority"] == ["ae_c"]
    assert fresh["focus_cooldown"] == []
    assert fresh["chapter_policy"]["must_not"] == ["不得新增铁盒谜团", "不得追加新的悬念"]
    assert fresh["chapter_policy"]["ending_action"] == "老周把修好的收音机交给阿宁。"

    from app.authoriality.context import render_authorial_block

    block = render_authorial_block(6, fresh)
    assert "不得新增铁盒谜团" in block and "不得追加新的悬念" in block
    assert "老周把修好的收音机交给阿宁" in block
    assert "使用纪律" not in block

    # 第 5 章用过 ae_a 且带来变化 → 第 6 章冷却 ae_a，预算落到 ae_b；提示词出现使用纪律。
    history = [{
        "chapter": 5, "status": "reviewed",
        "focus_usage": [{"entry_id": "ae_a", "used": True, "changed_since_last": True,
                         "evidence": "沙沙声更清楚", "change_note": "听到姐姐的声音"}],
    }]
    cooled = build_soft_selection(entries, policies, 6, focus_history=history)
    assert [item["id"] for item in cooled["soft_layer"] if item["kind"] == "obsession"] == ["ae_b"]
    assert [item["id"] for item in cooled["soft_layer"] if item["kind"] == "scene_priority"] == ["ae_c"]
    assert cooled["focus_cooldown"][0]["id"] == "ae_a"
    assert cooled["focus_cooldown"][0]["last_used_chapter"] == 5
    assert cooled["focus_cooldown"][0]["cooldown_until_chapter"] == 6
    omitted = {item["id"]: item for item in cooled["omitted_entries"]}
    assert omitted["ae_a"]["reason"] == "authorial_focus_cooldown"
    assert omitted["ae_a"]["repeat_only"] is False
    cooled_block = render_authorial_block(6, cooled)
    assert "使用纪律" in cooled_block
    assert "旧收音机里忽强忽弱的沙沙声" not in cooled_block

    # 只是复读 → 冷却 2 章：第 6、7 章都不注入；第 8 章才回到预算。
    repeat_history = [{
        "chapter": 5, "status": "reviewed",
        "focus_usage": [{"entry_id": "ae_a", "used": True, "changed_since_last": False,
                         "evidence": "沙沙声又响了", "change_note": "复读：沙沙声"}],
    }]
    for chapter in (6, 7):
        selection = build_soft_selection(entries, policies, chapter, focus_history=repeat_history)
        cooled_entry = next(item for item in selection["omitted_entries"] if item["id"] == "ae_a")
        assert cooled_entry["reason"] == "authorial_focus_cooldown"
        assert cooled_entry["repeat_only"] is True
        assert cooled_entry["cooldown_until_chapter"] == 7
        assert "旧收音机里忽强忽弱的沙沙声" not in render_authorial_block(chapter, selection)
    later_policy = {**policies, "8": {**policies["6"], "chapter": 8, "chapter_role": "normal"}}
    chapter8 = build_soft_selection(entries, later_policy, 8, focus_history=repeat_history)
    assert "旧收音机里忽强忽弱的沙沙声" in render_authorial_block(8, chapter8)


def test_chapter_scoped_focus_bypasses_book_focus_cooldown():
    entries = [
        {"id": "ae_a", "kind": "obsession", "text": "旧收音机", "scope": "book",
         "status": "confirmed", "source": "author"},
        {"id": "ae_d", "kind": "obsession", "text": "本章的旧茶缸", "scope": "chapter",
         "scope_ref": "第6章", "status": "confirmed", "source": "author"},
    ]
    policies = {"6": {"chapter": 6, "chapter_role": "normal", "closure_level": "medium",
                      "linger_budget": 0.3, "focus_count": 1, "source": "author"}}
    history = [{"chapter": 5, "status": "reviewed",
                "focus_usage": [{"entry_id": "ae_a", "used": True, "changed_since_last": True}]}]
    selection = build_soft_selection(entries, policies, 6, focus_history=history)
    assert [item["id"] for item in selection["soft_layer"] if item["kind"] == "obsession"] == ["ae_d"]
    omitted = {item["id"]: item for item in selection["omitted_entries"]}
    assert omitted["ae_a"]["reason"] == "authorial_focus_cooldown"


def test_prepare_context_reads_history_and_records_cooldown_trace(db):
    project = _project(db, "prepare-history")
    entries = [
        {"kind": "obsession", "text": "旧收音机的沙沙声", "evidence": ["第1章：沙沙声"]},
        {"kind": "obsession", "text": "阿宁手腕的旧纱布", "evidence": ["第1章：纱布"]},
    ]
    rev = 0
    ids = []
    for item in entries:
        out = C.add_author_entry(
            db, project.id,
            C.AuthorEntryCreate(kind=item["kind"], text=item["text"], scope="book",
                                evidence=item["evidence"], expected_revision=rev),
        )
        rev = out["revision"]
        ids.append(out["entry"]["id"])
    C.set_chapter_policy(
        db, project.id, 2,
        C.ChapterPolicyRequest(
            chapter_role="build_up", closure_level="medium", linger_budget=0.3, focus_count=1,
            required_change="两人第一次一起拆信。",
            must_not=["不得把信重新写成未拆"],
            expected_revision=rev,
        ),
    )
    db.add(Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章", text="第一章正文。",
        summary=json.dumps({"text": "两人约定明晚拆信。"}, ensure_ascii=False),
        quality_json=json.dumps({
            "authorial_contract_audit": {
                "version": A.VERSION, "status": "reviewed", "chapter": 1,
                "focus_usage": [{
                    "entry_id": ids[0], "used": True, "changed_since_last": True,
                    "evidence": "沙沙声", "change_note": "第一次听清一句",
                }],
                "ledger_after": [{
                    "entry_id": "st_1_01", "subject": "旧信", "category": "object",
                    "action": "closed", "state": "未拆", "restriction_class": "state",
                    "irreversible": True, "chapter": 1, "evidence": "信还封着。",
                }],
            },
        }, ensure_ascii=False),
    ))
    db.commit()
    block, trace = prepare_authorial_context(db, project, chapter=2, hard_channels={})
    assert block and trace
    assert trace["focus_history_chapters"] == [1]
    assert trace["focus_cooldown"][0]["id"] == ids[0]
    assert "旧收音机的沙沙声" not in block
    assert "阿宁手腕的旧纱布" in block
    assert "使用纪律" in block
    assert "不得把信重新写成未拆" in block
    omitted = {item["id"]: item for item in trace["omitted_entries"]}
    assert omitted[ids[0]]["reason"] == "authorial_focus_cooldown"


# ---------------------------------------------------------------------------
# 2) must_not / required_change 写后验收
# ---------------------------------------------------------------------------


def test_must_not_requires_verified_evidence_and_blocks_violation_or_uncertain():
    policy = _policy()
    raw = _raw(
        must_not_results=[
            {"id": "must_not_001", "status": "satisfied", "evidence": "谁也没有再提明天"},
            {"id": "must_not_002", "status": "violated", "evidence": "两人并肩坐在门槛上听雨"},
            {"id": "must_not_003", "status": "satisfied", "evidence": "这句话并不在正文里"},
        ],
        required_change_check={"status": "satisfied", "evidence": "把修好的收音机递给阿宁"},
        finale_gate=_finale_all_passed(),
    )
    report = A.normalize_report(
        raw, text=FINALE_TEXT, chapter=6, policy=policy,
        prior_ledger=[], focus_entries=[], audits=[],
    )
    by_id = {row["id"]: row for row in report["must_not_results"]}
    assert by_id["must_not_001"]["status"] == "satisfied" and by_id["must_not_001"]["evidence_verified"]
    assert by_id["must_not_002"]["status"] == "violated"
    assert by_id["must_not_003"]["status"] == "uncertain"
    assert "证据未在正文中逐字定位" in by_id["must_not_003"]["reason"]
    assert report["must_not_passed"] is False
    assert report["authorial_passed"] is False
    assert report["continuity_passed"] is True  # 无前序账本
    codes = {(b["layer"], b["code"]) for b in report["blocking"]}
    assert ("authorial", "must_not_violated") in codes
    assert ("authorial", "must_not_uncertain") in codes
    delivery = A.build_delivery(True, report)
    assert delivery["structure_passed"] is True
    assert delivery["final_delivery_passed"] is False
    assert delivery["literary_passed"] is None
    assert delivery["literary_status"] == "not_automated"


def test_segmented_evidence_accepts_ellipsis_only_when_every_segment_is_verbatim():
    text = "阿宁把旧信封压在搪瓷杯下。老周没有拆。他说：“明晚一起看。”"
    assert A.evidence_in_text("阿宁把旧信封压在搪瓷杯下。……他说：“明晚一起看。”", text)
    assert A.evidence_in_text("“明晚一起看。”", text)
    assert not A.evidence_in_text("阿宁把旧信封压在搪瓷杯下。……他当场拆开了信。", text)
    assert not A.evidence_in_text("……", text)


def test_missing_must_not_result_is_uncertain_not_pass():
    policy = _policy()
    raw = _raw(
        must_not_results=[
            {"id": "must_not_001", "status": "satisfied", "evidence": "谁也没有再提明天"},
        ],
        required_change_check={"status": "satisfied", "evidence": "把修好的收音机递给阿宁"},
        finale_gate=_finale_all_passed(),
    )
    report = A.normalize_report(
        raw, text=FINALE_TEXT, chapter=6, policy=policy,
        prior_ledger=[], focus_entries=[], audits=[],
    )
    by_id = {row["id"]: row for row in report["must_not_results"]}
    assert by_id["must_not_002"]["status"] == "uncertain"
    assert by_id["must_not_003"]["status"] == "uncertain"
    assert "验收未返回" in by_id["must_not_002"]["reason"]
    assert report["authorial_passed"] is False


def test_required_change_unsatisfied_blocks_delivery_even_if_must_not_passes():
    policy = _policy(required_change="老周明确说出对不起。")
    raw = _raw(
        must_not_results=[
            {"id": "must_not_001", "status": "satisfied", "evidence": "谁也没有再提明天"},
            {"id": "must_not_002", "status": "satisfied", "evidence": "谁也没有再提明天"},
            {"id": "must_not_003", "status": "satisfied", "evidence": "把修好的收音机递给阿宁"},
        ],
        required_change_check={"status": "violated", "evidence": "把修好的收音机递给阿宁"},
        finale_gate=_finale_all_passed(),
    )
    report = A.normalize_report(
        raw, text=FINALE_TEXT, chapter=6, policy=policy,
        prior_ledger=[], focus_entries=[], audits=[],
    )
    assert report["required_change_passed"] is False
    assert report["authorial_passed"] is False
    assert any(b["code"] == "required_change_failed" for b in report["blocking"])


# ---------------------------------------------------------------------------
# 3) 不可逆状态账本
# ---------------------------------------------------------------------------


def _prior_burn_audit():
    return {
        "chapter": 5, "status": "reviewed", "version": A.VERSION,
        "ledger_after": [{
            "entry_id": "st_5_01", "subject": "旧船票", "category": "object",
            "action": "burned", "state": "已烧毁", "restriction_class": "unrecoverable",
            "irreversible": True, "chapter": 5,
            "evidence": "老周把那张旧船票扔进火里，看着它烧成灰。",
        }],
        "focus_usage": [],
    }


BURN_PRIOR_TEXT = "老周把那张旧船票扔进火里，看着它烧成灰。"
REVIVED_TEXT = "雨停后，老周从枕头底下摸出那张旧船票，日期那栏的蓝墨水还没干。\n他把票压在搪瓷杯底下。"


def test_burned_ticket_revival_is_deterministic_continuity_violation_even_if_llm_says_consistent():
    policy = _policy(chapter=6, must_not=["不得重新出现已烧毁的船票"], required_change="把收音机交给阿宁。", ending_action="把收音机交给阿宁。")
    raw = _raw(
        must_not_results=[{"id": "must_not_001", "status": "satisfied", "evidence": "他把票压在搪瓷杯底下"}],
        required_change_check={"status": "satisfied", "evidence": "他把票压在搪瓷杯底下"},
        state_events=[{
            "subject": "旧船票", "category": "object", "action": "held",
            "resulting_state": "重新拿在手里", "evidence": "老周从枕头底下摸出那张旧船票",
        }],
        prior_state_checks=[{
            "entry_id": "st_5_01", "status": "consistent",
            "evidence": "老周从枕头底下摸出那张旧船票", "reason": "只是回忆",
        }],
    )
    report = A.normalize_report(
        raw, text=REVIVED_TEXT, chapter=6, policy=policy,
        prior_ledger=_prior_burn_audit()["ledger_after"],
        focus_entries=[], audits=[_prior_burn_audit()],
    )
    check = report["prior_state_checks"][0]
    assert check["entry_id"] == "st_5_01"
    assert check["status"] == "violated"
    assert "burned" in check["source"] or "deterministic" in check["source"]
    assert "不可逆" in check["reason"]
    assert report["continuity_passed"] is False
    assert any(b["code"] == "irreversible_state_violated" for b in report["blocking"])
    # 账本不能因为冲突被清掉，仍保留已烧毁状态。
    assert report["ledger_after"][0]["subject"] == "旧船票"
    assert report["ledger_after"][0]["action"] == "burned"
    delivery = A.build_delivery(True, report)
    assert delivery["continuity_passed"] is False
    assert delivery["final_delivery_passed"] is False


def test_reacquired_requires_valid_evidence_and_only_allowed_for_transfer_or_lost():
    transfer = {
        "entry_id": "st_5_02", "subject": "旧收音机", "category": "object",
        "action": "handed_over", "state": "已交给阿宁", "restriction_class": "transferred",
        "irreversible": True, "chapter": 5, "evidence": "老周把修好的收音机交给阿宁。",
    }
    policy = _policy(ending_action="两人并肩坐在门槛上听雨。")
    text = "阿宁把旧收音机还给老周，说：“先放你那儿。”"
    raw = _raw(
        prior_state_checks=[
            {"entry_id": "st_5_02", "status": "reacquired", "evidence": "阿宁把旧收音机还给老周"},
            {"entry_id": "st_5_01", "status": "reacquired", "evidence": "从枕头底下摸出那张旧船票"},
        ],
        state_events=[
            {"subject": "旧收音机", "category": "object", "action": "returned",
             "resulting_state": "归还老周", "evidence": "阿宁把旧收音机还给老周"},
            {"subject": "旧船票", "category": "object", "action": "found",
             "resulting_state": "重新找到", "evidence": "从枕头底下摸出那张旧船票"},
        ],
        must_not_results=[
            {"id": "must_not_001", "status": "satisfied", "evidence": "阿宁把旧收音机还给老周"},
            {"id": "must_not_002", "status": "satisfied", "evidence": "阿宁把旧收音机还给老周"},
            {"id": "must_not_003", "status": "violated", "evidence": "从枕头底下摸出那张旧船票"},
        ],
        required_change_check={"status": "uncertain", "evidence": ""},
    )
    ledger = [transfer, _prior_burn_audit()["ledger_after"][0]]
    report = A.normalize_report(
        raw, text=text + "\n" + "从枕头底下摸出那张旧船票。", chapter=6, policy=policy,
        prior_ledger=ledger, focus_entries=[], audits=[],
    )
    checks = {row["entry_id"]: row for row in report["prior_state_checks"]}
    # 交出物明确归还 → reacquired 合法，并从账本移除。
    assert checks["st_5_02"]["status"] == "reacquired"
    assert all(entry["entry_id"] != "st_5_02" for entry in report["ledger_after"])
    # 烧毁物即使模型写 reacquired，也强制改为 violated，且保留在账本。
    assert checks["st_5_01"]["status"] == "violated"
    assert any(entry["entry_id"] == "st_5_01" for entry in report["ledger_after"])
    assert report["continuity_passed"] is False
    assert report["authorial_passed"] is False


def test_prior_checks_not_referenced_must_not_hide_literal_mention_and_unverified_state_blocks():
    prior = _prior_burn_audit()
    policy = _policy(must_not=[], required_change=None, ending_action=None)
    raw = _raw(
        prior_state_checks=[{"entry_id": "st_5_01", "status": "not_referenced"}],
        state_events=[],
    )
    # 正文出现“旧船票”，模型却写 not_referenced → 降级 uncertain（阻断）。
    report = A.normalize_report(
        raw, text=REVIVED_TEXT, chapter=6, policy=policy,
        prior_ledger=prior["ledger_after"], focus_entries=[], audits=[prior],
    )
    check = report["prior_state_checks"][0]
    assert check["status"] == "uncertain"
    assert "正文出现该主体" in check["reason"]
    assert report["continuity_passed"] is False

    # 未提及且没有相反证据 → not_referenced 允许通过。
    clean_text = FINALE_TEXT
    raw_absent = _raw(prior_state_checks=[{"entry_id": "st_5_01", "status": "not_referenced"}])
    report_absent = A.normalize_report(
        raw_absent, text=clean_text, chapter=6, policy=policy,
        prior_ledger=prior["ledger_after"], focus_entries=[], audits=[prior],
    )
    assert report_absent["prior_state_checks"][0]["status"] == "not_referenced"
    assert report_absent["continuity_passed"] is True

    # state_event 证据不在正文中 → 账本不可信，阻断并降级。
    raw_bad_evidence = _raw(
        prior_state_checks=[{"entry_id": "st_5_01", "status": "not_referenced"}],
        state_events=[{
            "subject": "旧信", "category": "object", "action": "burned",
            "resulting_state": "已烧毁", "evidence": "这句不存在于正文",
        }],
    )
    report_bad = A.normalize_report(
        raw_bad_evidence, text=clean_text, chapter=6, policy=policy,
        prior_ledger=prior["ledger_after"], focus_entries=[], audits=[prior],
    )
    assert report_bad["continuity_passed"] is False
    assert any(b["code"] == "state_event_evidence_invalid" for b in report_bad["blocking"])
    assert all(entry["subject"] != "旧信" for entry in report_bad["ledger_after"])


def test_state_ledger_accumulates_across_chapters_and_clears_only_with_explicit_recovery():
    audits = [
        {"chapter": 1, "status": "reviewed", "state_events": [
            {"subject": "旧信", "category": "object", "action": "opened",
             "resulting_state": "已拆开", "evidence": "信已经被拆开。", "evidence_verified": True},
        ]},
        {"chapter": 2, "status": "reviewed", "state_events": [
            {"subject": "旧信", "category": "object", "action": "burned",
             "resulting_state": "已烧毁", "evidence": "信在火里烧成灰。", "evidence_verified": True},
        ]},
    ]
    ledger = A.build_ledger(audits)
    assert len(ledger) == 1
    assert ledger[0]["subject"] == "旧信" and ledger[0]["action"] == "burned"
    assert ledger[0]["restriction_class"] == "unrecoverable"
    # 后续审计的 ledger_after 优先于重放旧事件。
    audits.append({"chapter": 3, "status": "reviewed", "ledger_after": []})
    assert A.build_ledger(audits) == []


def test_same_chapter_handover_then_holding_and_recipient_use_are_not_deterministic_conflicts():
    # 同一章：陈伯把表交给老周，老周揣进兜里 —— 不能因后面的 held 误报冲突。
    policy = _policy(required_change=None, must_not=[], ending_action=None, chapter_role="normal")
    text = "陈伯把女式手表交给老周。老周把表揣进兜里，又把表放在信封旁边。"
    raw = _raw(state_events=[
        {"subject": "女式手表", "category": "object", "action": "handed_over",
         "resulting_state": "已交给老周", "evidence": "陈伯把女式手表交给老周"},
        {"subject": "女式手表", "category": "object", "action": "held",
         "resulting_state": "老周收着", "evidence": "老周把表揣进兜里"},
    ])
    report = A.normalize_report(
        raw, text=text, chapter=1, policy=policy,
        prior_ledger=[], focus_entries=[], audits=[],
    )
    assert report["continuity_passed"] is True
    assert report["ledger_after"][0]["subject"] == "女式手表"
    assert report["ledger_after"][0]["action"] == "handed_over"

    # 后一章：接收方阿宁继续使用老周交给她的收音机 —— 不能确定性判冲突。
    prior = {
        "chapter": 5, "status": "reviewed",
        "ledger_after": [{
            "entry_id": "st_5_03", "subject": "旧收音机", "category": "object",
            "action": "handed_over", "state": "已交给阿宁", "restriction_class": "transferred",
            "irreversible": True, "chapter": 5, "evidence": "老周把收音机交给阿宁。",
        }],
    }
    next_text = "阿宁抱着旧收音机，把天线拉长，贴近耳边听。"
    raw_next = _raw(
        prior_state_checks=[{
            "entry_id": "st_5_03", "status": "consistent",
            "evidence": "阿宁抱着旧收音机", "reason": "仍在接收方阿宁处",
        }],
        state_events=[{
            "subject": "旧收音机", "category": "object", "action": "held",
            "resulting_state": "阿宁持有", "evidence": "阿宁抱着旧收音机",
        }],
    )
    next_report = A.normalize_report(
        raw_next, text=next_text, chapter=6, policy=policy,
        prior_ledger=prior["ledger_after"], focus_entries=[], audits=[prior],
    )
    assert next_report["prior_state_checks"][0]["status"] == "consistent"
    assert next_report["continuity_passed"] is True


def test_focus_cooldown_state_repeat_only_extends_to_two_chapters():
    audits = [
        {"chapter": 1, "focus_usage": [{"entry_id": "ae_a", "used": True, "changed_since_last": None}]},
        {"chapter": 3, "focus_usage": [{"entry_id": "ae_a", "used": True, "changed_since_last": False}]},
        {"chapter": 5, "focus_usage": [{"entry_id": "ae_b", "used": True, "changed_since_last": True}]},
    ]
    state = A.focus_cooldown_state(audits)
    assert state["ae_a"]["last_used_chapter"] == 3
    assert state["ae_a"]["cooldown_until_chapter"] == 5
    assert state["ae_a"]["repeat_only"] is True
    assert state["ae_b"]["cooldown_until_chapter"] == 6


# ---------------------------------------------------------------------------
# 4) 终章收束门
# ---------------------------------------------------------------------------


def test_finale_gate_blocks_new_box_ticket_and_river_sound():
    policy = _policy()
    ending = (
        "雨小了些。老周去翻船屋后墙那块松动的木板，夹层里搁着一只铁皮盒，他没开。\n"
        "他坐到床沿，从枕头底下摸出那张旧船票。黑暗里，河对岸传来一声闷响。"
    )
    last = A.last_paragraph(ending)
    raw = _raw(
        must_not_results=[
            {"id": "must_not_001", "status": "violated", "evidence": "夹层里搁着一只铁皮盒"},
            {"id": "must_not_002", "status": "violated", "evidence": "河对岸传来一声闷响"},
            {"id": "must_not_003", "status": "violated", "evidence": "从枕头底下摸出那张旧船票"},
        ],
        required_change_check={"status": "violated", "evidence": "老周去翻船屋后墙那块松动的木板"},
        state_events=[{
            "subject": "旧船票", "category": "object", "action": "held",
            "resulting_state": "重新拿在手里", "evidence": "从枕头底下摸出那张旧船票",
        }],
        prior_state_checks=[{
            "entry_id": "st_5_01", "status": "violated",
            "evidence": "从枕头底下摸出那张旧船票", "reason": "烧毁后再次出现",
        }],
        finale_gate={
            "emotional_promise": {"status": "failed", "evidence": "从枕头底下摸出那张旧船票", "reason": "没有停在交付收音机"},
            "no_new_characters": {"status": "passed", "evidence": last, "reason": ""},
            "no_new_objects": {"status": "failed", "evidence": "夹层里搁着一只铁皮盒", "reason": "新增铁盒"},
            "no_new_mysteries": {"status": "failed", "evidence": "河对岸传来一声闷响", "reason": "新悬念"},
            "no_undo_choices": {"status": "failed", "evidence": "从枕头底下摸出那张旧船票", "reason": "烧票被撤销"},
            "no_theme_summary": {"status": "passed", "evidence": last, "reason": ""},
            "ending_action": {"status": "failed", "evidence": "河对岸传来一声闷响", "reason": "未停在交付收音机"},
        },
    )
    report = A.normalize_report(
        raw, text=ending, chapter=6, policy=policy,
        prior_ledger=_prior_burn_audit()["ledger_after"],
        focus_entries=[], audits=[_prior_burn_audit()],
    )
    assert report["finale_gate"]["required"] is True
    assert report["finale_passed"] is False
    assert report["authorial_passed"] is False
    assert report["continuity_passed"] is False
    failed_keys = {
        row["key"] for row in report["finale_gate"]["checks"] if row["status"] == "failed"
    }
    assert {"emotional_promise", "no_new_objects", "no_new_mysteries", "no_undo_choices", "ending_action"} <= failed_keys
    delivery = A.build_delivery(True, report)
    assert delivery["structure_passed"] is True
    assert delivery["authorial_passed"] is False
    assert delivery["finale_required"] is True and delivery["finale_passed"] is False
    assert delivery["final_delivery_passed"] is False
    assert any(b["code"] == "finale_no_new_mysteries_failed" for b in delivery["blocking"])
    codes = {b["code"] for b in report["blocking"]}
    assert {"finale_no_new_objects_failed", "finale_no_new_mysteries_failed",
            "finale_ending_action_failed", "irreversible_state_violated"} <= codes


def test_finale_all_checks_pass_gives_final_delivery_true_with_literary_null():
    policy = _policy()
    report = A.normalize_report(
        _passing_raw(), text=FINALE_TEXT, chapter=6, policy=policy,
        prior_ledger=[], focus_entries=[], audits=[],
    )
    assert report["status"] == "reviewed"
    assert report["must_not_passed"] is True
    assert report["required_change_passed"] is True
    assert report["finale_passed"] is True
    assert report["authorial_passed"] is True
    assert report["continuity_passed"] is True
    delivery = A.build_delivery(True, report)
    assert delivery["final_delivery_passed"] is True
    assert delivery["structure_passed"] is True
    assert delivery["continuity_passed"] is True
    assert delivery["authorial_passed"] is True
    assert delivery["finale_passed"] is True
    assert delivery["literary_passed"] is None
    assert delivery["blocking"] == []


def test_finale_ending_action_evidence_must_come_from_last_paragraph():
    policy = _policy()
    raw = _passing_raw()
    raw["finale_gate"]["ending_action"] = {
        "status": "passed", "evidence": "把修好的收音机递给阿宁", "reason": "",
    }
    # 证据在倒数第二段，不在最后一段 → 降级 uncertain，不能通过“停在最后动作”。
    report = A.normalize_report(
        raw, text=FINALE_TEXT, chapter=6, policy=policy,
        prior_ledger=[], focus_entries=[], audits=[],
    )
    ending = next(row for row in report["finale_gate"]["checks"] if row["key"] == "ending_action")
    assert ending["status"] == "uncertain"
    assert "最后一段" in ending["reason"]
    assert report["finale_passed"] is False
    assert report["authorial_passed"] is False


def test_non_finale_chapter_does_not_run_finale_gate():
    policy = _policy(chapter=4, chapter_role="transition", closure_level="low",
                     ending_action=None, must_not=[], required_change=None)
    raw = _raw()
    report = A.normalize_report(
        raw, text="过渡章正文。", chapter=4, policy=policy,
        prior_ledger=[], focus_entries=[], audits=[],
    )
    assert report["finale_gate"] is None
    assert report["finale_passed"] is None
    assert report["authorial_passed"] is True
    delivery = A.build_delivery(True, report)
    assert delivery["finale_required"] is False
    assert delivery["final_delivery_passed"] is True


# ---------------------------------------------------------------------------
# 5) 调用 / 历史 / 分层 / 引擎接入
# ---------------------------------------------------------------------------


def test_run_audit_unavailable_and_invalid_json_fail_closed():
    policy = _policy()
    provider = RecordingProvider(RuntimeError("network down"))
    report = A.run_audit(
        provider, text=FINALE_TEXT, chapter=6, policy=policy, history=[], max_attempts=2,
    )
    assert report["status"] == "unavailable"
    assert report["attempts"] == 2
    assert report["continuity_passed"] is None and report["authorial_passed"] is None
    delivery = A.build_delivery(True, report)
    assert delivery["final_delivery_passed"] is False
    assert delivery["audit_status"] == "unavailable"
    assert any(b["code"] == "audit_unavailable" for b in delivery["blocking"])

    bad = RecordingProvider("这不是 JSON")
    report_bad = A.run_audit(
        bad, text=FINALE_TEXT, chapter=6, policy=policy, history=[], max_attempts=2,
    )
    assert report_bad["status"] == "invalid_evidence"
    assert report_bad["attempts"] == 2
    assert A.build_delivery(True, report_bad)["final_delivery_passed"] is False


def test_run_audit_builds_payload_with_prior_states_focus_and_previous_chapter():
    provider = RecordingProvider(json.dumps(_passing_raw(), ensure_ascii=False))
    policy = _policy()
    history = {
        "audits": [_prior_burn_audit()],
        "previous_chapter": {"chapter": 5, "text": BURN_PRIOR_TEXT, "summary": "老周烧票"},
        "earlier_chapters": [{"chapter": 1, "summary": "旧信压在搪瓷杯下"}],
    }
    focus = [{"entry_id": "ae_a", "kind": "obsession", "text": "旧收音机"}]
    report = A.run_audit(
        provider, text=FINALE_TEXT, chapter=6, policy=policy, history=history,
        focus_entries=focus, max_attempts=2,
    )
    assert report["status"] == "reviewed"
    assert report["attempts"] == 1
    assert len(provider.calls) == 1
    system, user, kwargs = provider.calls[0]
    assert "章节合同验收编辑" in system
    assert kwargs.get("temperature") == 0.0
    payload = json.loads(user)
    assert payload["chapter"] == 6
    assert payload["must_not"][0]["id"] == "must_not_001"
    assert payload["prior_irreversible_states"][0]["subject"] == "旧船票"
    assert payload["previous_chapter"]["chapter"] == 5
    assert payload["focus_entries"][0]["entry_id"] == "ae_a"
    assert report["prior_state_checks"][0]["entry_id"] == "st_5_01"
    assert report["focus_usage"][0]["entry_id"] == "ae_a"


def test_load_history_dedups_chapters_and_returns_prior_audits_and_text(db):
    project = _project(db, "history")
    audit1 = {"chapter": 1, "status": "reviewed", "ledger_after": [],
              "focus_usage": [{"entry_id": "ae_a", "used": True, "changed_since_last": True}]}
    audit2 = {"chapter": 2, "status": "reviewed", "ledger_after": [],
              "focus_usage": [{"entry_id": "ae_b", "used": True, "changed_since_last": False}]}
    rows = [
        Generation(project_id=project.id, segment_no=1, chapter_range="第1章",
                   text="第一章旧稿。", summary=json.dumps({"text": "摘要一"}, ensure_ascii=False),
                   quality_json=json.dumps({"authorial_contract_audit": audit1}, ensure_ascii=False)),
        Generation(project_id=project.id, segment_no=2, chapter_range="第1章",
                   text="第一章新稿。", summary=json.dumps({"text": "新摘要一"}, ensure_ascii=False),
                   quality_json=json.dumps({"authorial_contract_audit": audit1}, ensure_ascii=False)),
        Generation(project_id=project.id, segment_no=3, chapter_range="第2章",
                   text="第二章正文。", summary=json.dumps({"text": "摘要二"}, ensure_ascii=False),
                   quality_json=json.dumps({"authorial_contract_audit": audit2}, ensure_ascii=False)),
    ]
    db.add_all(rows)
    db.commit()
    history = A.load_history(db, project.id, 3, before_segment=4)
    assert history["chapters_seen"] == [1, 2]
    assert [audit["chapter"] for audit in history["audits"]] == [1, 2]
    assert history["previous_chapter"]["chapter"] == 2
    assert history["previous_chapter"]["text"] == "第二章正文。"
    assert history["earlier_chapters"] == [{"chapter": 1, "summary": "新摘要一"}]
    # before_segment 排除正在重写的本章
    history_before = A.load_history(db, project.id, 2, before_segment=3)
    assert [audit["chapter"] for audit in history_before["audits"]] == [1]
    assert history_before["previous_chapter"]["text"] == "第一章新稿。"


def test_delivery_no_audit_keeps_legacy_passed_semantics_and_layers_are_null():
    delivery = A.build_delivery(True, None, audit_required_flag=False)
    assert delivery["audit_required"] is False
    assert delivery["final_delivery_passed"] is True
    assert delivery["structure_passed"] is True
    assert delivery["continuity_passed"] is None
    assert delivery["authorial_passed"] is None
    assert delivery["literary_passed"] is None
    blocked = A.build_delivery(False, None, audit_required_flag=False)
    assert blocked["final_delivery_passed"] is False
    assert blocked["blocking"][0]["layer"] == "structure"


def test_engine_helper_skips_without_contract_and_blocks_with_violated_contract(db, monkeypatch):
    project = _project(db, "engine-helper")
    provider = RecordingProvider(json.dumps(_passing_raw(), ensure_ascii=False))
    quality = {"passed": True}
    warnings: list[str] = []
    result = E._attach_authorial_contract_acceptance(
        db, project, provider, FINALE_TEXT, quality, warnings,
        chapter=6, chapter_label="第6章", before_segment=1,
        authorial_trace={"soft_layer": []}, structure_passed=True,
    )
    assert result is None
    assert quality == {"passed": True}
    assert warnings == [] and provider.calls == []

    C.set_chapter_policy(
        db, project.id, 6,
        C.ChapterPolicyRequest(
            chapter_role="finale", closure_level="high", linger_budget=0.7, focus_count=2,
            required_change="把收音机交给阿宁。", must_not=["不得追加新的悬念"],
            ending_action="把修好的收音机交给阿宁。", expected_revision=0,
        ),
    )
    failing_raw = _passing_raw()
    failing_raw["must_not_results"] = [
        {"id": "must_not_001", "status": "violated", "evidence": "从枕头底下摸出那张旧船票"},
    ]
    provider2 = RecordingProvider(json.dumps(failing_raw, ensure_ascii=False))
    quality2 = {"passed": True, "style_gate": {"passed": True}}
    warnings2: list[str] = []
    report = E._attach_authorial_contract_acceptance(
        db, project, provider2, FINALE_TEXT, quality2, warnings2,
        chapter=6, chapter_label="第6章", before_segment=1,
        authorial_trace={"soft_layer": []}, structure_passed=True,
    )
    assert report is not None and report["status"] == "reviewed"
    assert quality2["passed"] is False
    assert quality2["delivery"]["final_delivery_passed"] is False
    assert quality2["delivery"]["structure_passed"] is True
    assert quality2["authorial_contract_audit"]["must_not_passed"] is False
    assert any("最终交付未通过" in item or "负向约束" in item for item in warnings2)
    assert len(provider2.calls) == 1


def test_assistant_quality_brief_exposes_contract_acceptance_failure():
    from app.agents.author import _quality_brief, run_assistant_agent

    quality = {
        "passed": True,
        "style_gate": {"passed": True},
        "delivery": {
            "final_delivery_passed": False,
            "structure_passed": True,
            "continuity_passed": False,
            "authorial_passed": False,
            "finale_passed": False,
            "literary_passed": None,
            "status": "blocked",
            "blocking": [
                {"layer": "continuity", "code": "irreversible_state_violated",
                 "message": "不可逆状态冲突：旧船票"},
                {"layer": "finale", "code": "finale_ending_action_failed",
                 "message": "终章收束门未通过：停在合同指定的最后动作上"},
            ],
        },
    }
    brief = _quality_brief(quality)
    assert brief["final_delivery_passed"] is False
    assert brief["delivery"]["continuity_passed"] is False
    assert len(brief["contract_blocking"]) == 2
    review = run_assistant_agent(
        None, None, outline={"status": "ok"},
        writer={"text": "正文", "quality": brief},
    )
    assert "CONTRACT_ACCEPTANCE" in {item["code"] for item in review["issues"]}
    assert review["status"] == "fail"
