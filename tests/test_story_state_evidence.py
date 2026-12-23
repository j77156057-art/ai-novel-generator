from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from app.agents import story_state_evidence as review


def fixture():
    plan = {"threads": [{
        "plant": 1, "resolve": 5, "clue": "罐子上有标记", "question": "罐子是谁寄来的",
        "echo_points": [
            {"chapter": 2, "reader_knows": "台账不显示寄件人", "character_knows": "主角尚未知是谁寄来"},
            {"chapter": 4, "reader_knows": "管理员手里的证明尚未发出"},
        ],
        "answer": "站长交出原台账并签了交接书，把保管权移交给展室",
    }]}
    outline = [
        "第1章《开端》：玻璃罐底下贴着几片纸。",
        "第2章《台账》：台账好几天没有送到。",
        "第3章《登记》：乔末确认坛子的寄件人是巫妈。站长独自接起电话。",
        "第4章《回声》：管理员看到没来得及发掉的证明。",
        "第5章《交接》：站长已当面交出原台账并签字，展室成了正式保管人。",
    ]
    hit = {"thread": 1, "chapter": 3, "issue": "early_reveal", "quote": "乔末确认坛子的寄件人是巫妈",
           "basis_chapter": 4, "basis_quote": "管理员手里的证明尚未发出",
           "reason": "本线旧审校理由", "suggestion": "本线旧改稿建议", "due": 5}
    return plan, outline, hit


def verdict(**changes):
    return json.dumps({"verdict": "confirmed", "observation": "confirmed_fact", "required_element": "寄件人的身份",
                       "scene_id": "C3E1", "plan_id": "P4E1", "reason": "当前章已确认", **changes})


def test_state_review_verified_quote_dedup_and_replay():
    plan, outline, hit = fixture()
    duplicate = {**hit, "quote": hit["quote"] + "。"}
    other = {**hit, "quote": "站长独自接起电话"}
    provider = Mock()
    provider.chat.return_value = verdict()
    artifacts = {}
    accepted, advisory, failed = review.verify(
        provider, plan, outline, [hit, duplicate, other], artifacts, lambda *_: None)
    assert len(accepted) == 1 and accepted[0]["quote"] == hit["quote"]
    assert advisory == [other]
    assert failed == 0
    payload = json.loads(provider.chat.call_args.args[1])
    assert set(payload["可引用的计划证据"]) == {"P4E1", "P5E1"}
    assert hit["reason"] not in provider.chat.call_args.args[1]
    assert hit["suggestion"] not in provider.chat.call_args.args[1]
    provider.chat.reset_mock()
    clone = json.loads(json.dumps(artifacts))
    assert review.verify(provider, plan, outline, [hit, duplicate, other], clone, lambda *_: None) == (
        accepted, advisory, failed)
    provider.chat.assert_not_called()


@pytest.mark.parametrize(("chapter", "issue", "scene", "anchor", "state"), [
    (3, "early_reveal", "C3E1", "P4E1", "preparation"),
    (5, "missing_payoff", "C5E1", "P5E1", "completed_action"),
])
def test_incoherent_state_cannot_reach_auto_repair(chapter, issue, scene, anchor, state):
    plan, outline, hit = fixture()
    item = dict(hit, chapter=chapter, issue=issue)
    provider = Mock()
    provider.chat.return_value = verdict(scene_id=scene, plan_id=anchor, observation=state)
    accepted, advisory, failed = review.verify(provider, plan, outline, [item], {}, lambda *_: None)
    assert not accepted and not failed
    assert "状态与核验结论不一致" in advisory[0]["reason"]


def test_invalid_anchor_can_resume_without_reusing_a_failed_verdict(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    plan, outline, hit = fixture()
    provider = Mock()
    provider.chat.return_value = verdict(plan_id="P2E1")
    state = {}
    assert review.verify(provider, plan, outline, [hit], state, lambda *_: None) == ([], [hit], 1)
    assert provider.chat.call_count == 3
    provider.chat.return_value = verdict()
    provider.chat.reset_mock()
    assert len(review.verify(provider, plan, outline, [hit], state, lambda *_: None)[0]) == 1
    assert provider.chat.call_count == 1
    changed = deepcopy(outline)
    changed[2] = changed[2].replace("确认", "怀疑")
    provider.chat.return_value = verdict(verdict="dismissed", observation="speculation", plan_id=None)
    revised_hit = dict(hit, quote=hit["quote"].replace("确认", "怀疑"))
    accepted, advisory, failed = review.verify(provider, plan, changed, [revised_hit], state, lambda *_: None)
    assert not accepted and not failed
    assert len(advisory) == 1 and "状态复核未确认" in advisory[0]["reason"]
    assert provider.chat.call_count == 2


def test_distinct_unproven_quote_does_not_become_a_repair():
    plan, outline, hit = fixture()
    provider = Mock()
    provider.chat.return_value = verdict(scene_id="C3E2")
    assert review.verify(provider, plan, outline, [hit], {}, lambda *_: None) == ([], [hit], 0)


def test_dismissal_based_on_unrelated_scene_keeps_the_original_advice():
    plan, outline, hit = fixture()
    provider = Mock()
    provider.chat.return_value = verdict(verdict="dismissed", scene_id="C3E2")
    assert review.verify(provider, plan, outline, [hit], {}, lambda *_: None) == ([], [hit], 0)


def test_partly_overlapping_quotes_only_authorize_the_common_passage():
    plan, outline, hit = fixture()
    outline[2] = "第3章《登记》：查完账，乔末确认坛子的寄件人是巫妈。站长独自接起电话。"
    hit["quote"] = "乔末确认坛子的寄件人是巫妈。站长独自接起电话"
    provider = Mock()
    provider.chat.return_value = verdict()
    accepted, advisory, failed = review.verify(provider, plan, outline, [hit], {}, lambda *_: None)
    assert [row["quote"] for row in accepted] == ["乔末确认坛子的寄件人是巫妈。"]
    assert not advisory and not failed


def test_trivial_overlap_and_ambiguous_passage_are_not_editable():
    phrase = "乔末确认坛子的寄件人是巫妈"
    assert not review._shared_quote("上午" + phrase + "。下午又写道：" + phrase, phrase, phrase)
    assert not review._shared_quote("他抵达岸上。别的人继续争吵。", "他抵达岸上。别", "上。别的人继续争吵。")
