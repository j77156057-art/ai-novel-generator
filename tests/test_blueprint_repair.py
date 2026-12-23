from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from app.agents import blueprint_repair as repair


FIRST = "阿汐当众交出了唯一的船讯原册"
LATE = "联络人继续保持沉默，没有出面"
NEW_FIRST = "阿汐只展示残页，原册仍由联络人保管"
NEW_LATE = "联络人当众交出原册，并请求各岛协助校准"


def _case():
    def chapter(n, sentence):
        return (f"第{n}章《潮汐》：{sentence}。"
                + "风声催促岸上的人作出回应。她决定先核对船铃和抄本的次序，再去请守夜人一同查看。" * 4)

    outline = [chapter(1, FIRST), chapter(2, "两人听见原有的海上信号"), chapter(3, LATE)]
    plan = {"threads": [{
        "question": "船讯原册是谁交出的", "plant": 1, "clue": "只见残页",
        "resolve": 3, "answer": "联络人当众交出原册", "echo_points": [{
            "chapter": 2, "escalation": "两人听见原有的海上信号",
        }],
    }]}
    findings = [{
        "chapter": n, "thread": 1, "issue": issue, "quote": quote,
        "due": 3, "reason": "待复核", "suggestion": "按图推进",
    } for n, issue, quote in [(1, "early_reveal", FIRST), (3, "missing_payoff", LATE)]]
    return plan, outline, findings


def test_repair_groups_pair_one_early_reveal_with_each_payoff():
    targets = [
        {"chapter": chapter, "thread": 4, "issue": "early_reveal", "quote": f"e{chapter}"}
        for chapter in (12, 14, 26)
    ] + [
        {"chapter": 28, "thread": 4, "issue": "missing_payoff", "quote": "payoff"},
    ]
    groups = repair._paired_groups(targets)
    assert [[item["chapter"] for item in group] for group in groups] == [[12], [14], [26, 28]]


def _proposal():
    return {
        "edits": [
            {"chapter": 1, "quote": FIRST, "replacement": NEW_FIRST},
            {"chapter": 3, "quote": LATE, "replacement": NEW_LATE},
        ],
        "summary": "把原册移交留到兑现章",
    }


def _verdict(**values):
    return {
        "checks": [
            {"target": 1, "verdict": "fixed", "evidence": NEW_FIRST, "reason": "只展示残页"},
            {"target": 2, "verdict": "fixed", "evidence": NEW_LATE, "reason": "联络人承担选择"},
        ],
        "preserved_echoes": [],
        "preserves_echoes": True, "continuity_ok": True, "payoffs_ok": True, "no_new_leak": True,
        **values,
    }


def _candidate_verdict(context, **values):
    return {
        "checks": [
            {"target": item["target"], "status": "satisfies_plan",
             "evidence_id": next(key for key in context["候选证据表"] if key.startswith(f"C{item['chapter']}E")),
             "reason": "按计划行动"}
            for item in context["核对范围"]
        ],
        "continuity_ok": True, "payoffs_ok": True, "no_new_leak": True,
        **values,
    }


def _provider(*values, candidate=_candidate_verdict):
    provider = Mock()
    queue = iter(values)

    def chat(system, user):
        value = candidate(json.JSONDecoder().raw_decode(user)[0]) if system.startswith(
            repair._CANDIDATE_REVIEW
        ) else next(queue)
        return json.dumps(value, ensure_ascii=False)

    provider.chat.side_effect = chat
    return provider


def test_moves_early_action_to_payoff_atomically_and_reuses_verified_result():
    plan, original, findings = _case()
    frozen = list(original)
    provider = _provider(_proposal(), _verdict())
    artifacts = {}
    final, rows, outstanding = repair.run(provider, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert provider.chat.call_count == 3
    assert NEW_FIRST in final[0] and NEW_LATE in final[2], (rows, outstanding)
    assert final[1] == original[1]
    assert original == frozen
    assert [row["status"] for row in rows] == ["applied", "applied"]
    assert not outstanding
    # Restore through the same JSON serialization used by the worker.
    replay = json.loads(json.dumps(artifacts))
    blocked_provider = _provider()
    assert repair.run(blocked_provider, plan, original, findings, [], [], replay, lambda *_: None) == (
        final, rows, outstanding)
    blocked_provider.chat.assert_not_called()


def test_checkpoint_after_proposal_resumes_at_candidate_review():
    plan, original, findings = _case()
    artifacts = {}
    captured = {}

    def interrupt(stage, data):
        if "返修候选已保存" in stage:
            captured.update(deepcopy(data))
            raise InterruptedError

    provider = _provider(_proposal())
    with pytest.raises(InterruptedError):
        repair.run(provider, plan, original, findings, [], [], artifacts, interrupt)
    assert provider.chat.call_count == 1
    provider = _provider(_verdict())
    _, rows, _ = repair.run(provider, plan, original, findings, [], [], captured, lambda *_: None)
    assert provider.chat.call_count == 2
    assert all(row["status"] == "applied" for row in rows)


def test_candidate_review_only_sees_candidate_plan_and_read_only_chapters():
    plan, original, findings = _case()
    findings[0].update(reason="广域审校私有理由", suggestion="广域审校建议",
                       basis_chapter=2, basis_quote="诊断证据摘要")
    provider = _provider(_proposal(), _verdict())
    final, _, outstanding = repair.run(
        provider, plan, original, findings, [], [], {}, lambda *_: None)
    _, candidate_call, comparison_call = provider.chat.call_args_list
    candidate_text = candidate_call.args[1]
    for hidden in (FIRST, LATE, "可改章纲", "每条替换的原位边界", "待核对疑点",
                   "广域审校私有理由", "广域审校建议", "诊断证据摘要"):
        assert hidden not in candidate_text
    payload = json.loads(candidate_text)
    assert payload["候选章纲"] == {"1": final[0], "3": final[2]}
    assert payload["只读邻章与兑现"] == {"2": original[1]}
    assert payload["关联伏笔"] == {"1": plan["threads"][0]}
    assert "issue" not in payload["核对范围"][0]
    assert FIRST in comparison_call.args[1] and "候选单审结论" in comparison_call.args[1]
    assert not outstanding


def test_restart_after_candidate_review_reuses_it_and_only_compares():
    plan, original, findings = _case()
    captured = {}

    def interrupt(stage, data):
        if "候选单审已保存" in stage:
            captured.update(json.loads(json.dumps(data)))
            raise InterruptedError

    first = _provider(_proposal())
    with pytest.raises(InterruptedError):
        repair.run(first, plan, original, findings, [], [], {}, interrupt)
    assert first.chat.call_count == 2
    resumed = _provider(_verdict())
    final, rows, outstanding = repair.run(resumed, plan, original, findings, [], [], captured, lambda *_: None)
    assert resumed.chat.call_count == 1
    assert resumed.chat.call_args.args[0].startswith(repair._VERIFY)
    assert final[0] != original[0] and all(row["status"] == "applied" for row in rows)
    assert not outstanding


def test_old_comparison_alone_cannot_bypass_candidate_review():
    plan, original, findings = _case()
    key = repair._fingerprint(repair._paired_groups(findings)[0])
    artifacts = {"blueprint_repair": {
        "revision": repair._fingerprint([repair._VERSION, plan, original, findings, [], []]),
        "groups": {key: {"proposal": _proposal(), "verification": _verdict()}},
    }}
    provider = _provider(_verdict())
    _, rows, _ = repair.run(provider, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert [call.args[0].split("\n输出结构：")[0] for call in provider.chat.call_args_list] == [
        repair._CANDIDATE_REVIEW, repair._VERIFY,
    ]
    assert all(row["status"] == "applied" for row in rows)


def test_missing_candidate_stage_invalidates_comparison_even_with_matching_revision():
    plan, original, findings = _case()
    artifacts = {}
    repair.run(_provider(_proposal(), _verdict()), plan, original, findings, [], [], artifacts, lambda *_: None)
    group = next(iter(artifacts["blueprint_repair"]["groups"].values()))
    del group["candidate_review"]

    def reject(context):
        verdict = _candidate_verdict(context)
        verdict["checks"][0]["status"] = "unresolved"
        return verdict

    provider = _provider(_verdict(), candidate=reject)
    final, rows, outstanding = repair.run(provider, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert provider.chat.call_count == 2
    assert final == original and outstanding == findings
    assert all(row["status"] == "kept" and row["retryable"] for row in rows)


def test_new_finding_after_resume_keeps_unchanged_verified_group():
    plan, original, findings = _case()
    plan["threads"].append({**plan["threads"][0], "question": "第二条伏笔"})
    quote = "两人听见原有的海上信号"
    new_target = {**findings[0], "thread": 2, "chapter": 2, "quote": quote}
    artifacts = {}
    first, _, _ = repair.run(
        _provider(_proposal(), _verdict()), plan, original, findings, [], [], artifacts, lambda *_: None)
    comparison = _verdict(checks=[{"target": 1, "verdict": "false_positive", "evidence": quote, "reason": "正常回响"}],
                          preserved_echoes=[{"thread": t, "chapter": 2, "original_quote": quote,
                                             "candidate_quote": quote, "reason": "回响保留"} for t in (1, 2)])
    provider = _provider({"edits": [], "summary": "保留回响"}, comparison)
    final, rows, outstanding = repair.run(
        provider, plan, original, findings + [new_target], [], [], artifacts, lambda *_: None)
    assert provider.chat.call_count == 3
    assert final == first and not outstanding
    assert [row["status"] for row in rows] == ["applied", "applied", "false_positive"]


@pytest.mark.parametrize("fail_gate", [False, True])
def test_comparison_cannot_override_candidate_rejection(fail_gate):
    plan, original, findings = _case()

    def reject(context):
        verdict = _candidate_verdict(context)
        if fail_gate:
            verdict["continuity_ok"] = False
        else:
            verdict["checks"][0].update(status="unresolved", reason="候选仍越过知情范围")
        return verdict

    provider = _provider(_proposal(), _verdict(), candidate=reject)
    artifacts = {}
    final, rows, outstanding = repair.run(provider, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert final == original
    assert all(row["status"] == "kept" and row["retryable"] for row in rows)
    assert outstanding == findings
    group = next(iter(artifacts["blueprint_repair"]["groups"].values()))
    rejected = group["rejected_verifications"][0]
    if fail_gate:
        assert not rejected["verification"]["continuity_ok"]
    else:
        assert rejected["verification"]["checks"][0]["verdict"] == "unresolved"
        assert "候选仍越过知情范围" in rows[0]["reason"]


def test_cross_chapter_candidate_evidence_fails_closed_and_can_resume(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    plan, original, findings = _case()

    def swap(context):
        verdict = _candidate_verdict(context)
        verdict["checks"][0]["evidence_id"] = verdict["checks"][1]["evidence_id"]
        return verdict

    provider = _provider(_proposal(), candidate=swap)
    artifacts = {}
    final, rows, outstanding = repair.run(provider, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert final == original and outstanding == findings
    assert all(row["retryable"] and "第 1 章已有的证据编号" in row["reason"] for row in rows)
    assert all(not call.args[0].startswith(repair._VERIFY) for call in provider.chat.call_args_list)
    resumed = _provider(_verdict())
    _, rows, outstanding = repair.run(resumed, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert resumed.chat.call_count == 2
    assert all(row["status"] == "applied" for row in rows) and not outstanding


def test_comparison_can_cite_candidate_number_without_copying_quote():
    plan, original, findings = _case()
    changed = repair._apply(original, findings, _proposal()["edits"])
    after = repair._candidate_after(findings, original, changed)
    evidence = repair._evidence_table(after)
    response = _verdict()
    for check in response["checks"]:
        text = check.pop("evidence")
        check["evidence_id"] = next(key for key, value in evidence.items() if value.startswith(text))
    result = repair._verify(_provider(response), repair._context(plan, [], original, findings),
                            findings, original, changed)
    assert result["checks"][0]["evidence"] in changed[1]
    assert result["checks"][0]["evidence"].startswith(NEW_FIRST)


@pytest.mark.parametrize("bad_verdict", ["false_positive", "wrong_edit"])
def test_comparison_cannot_clear_one_edited_target_using_another_targets_evidence(bad_verdict, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    plan, original, findings = _case()
    second_quote, second_replacement = "魏成看见房门上的学徒名册", "魏成只注意到走廊地板被踩湿"
    shared = "风声催促岸上的人作出回应"
    original[0] = original[0].replace(FIRST, f"{FIRST}。{second_quote}")
    group = [findings[0], {**findings[0], "quote": second_quote}]
    proposal = {"summary": "同时修改同章两项", "edits": [
        _proposal()["edits"][0], {"chapter": 1, "quote": second_quote, "replacement": second_replacement},
    ]}
    false_positive = bad_verdict == "false_positive"
    comparison = _verdict(checks=[
        {"target": 1, "verdict": "fixed", "evidence": NEW_FIRST, "reason": "已修复"},
        {"target": 2, "verdict": "false_positive" if false_positive else "fixed",
         "evidence": shared if false_positive else NEW_FIRST, "reason": "不应接受这个证据"},
    ])
    provider = _provider(proposal, comparison, comparison, comparison)
    final, rows, outstanding = repair.run(provider, plan, original, group, [], [], {}, lambda *_: None)
    assert final == original and outstanding == group
    assert all(row["status"] == "kept" and row["retryable"] for row in rows)
    assert all("false_positive" in row["reason"] if false_positive else "验收目标 2" in row["reason"] for row in rows)


def test_failed_proposal_is_retried_after_resume_and_keeps_error_history(monkeypatch):
    plan, original, findings = _case()
    artifacts = {}
    calls = {"proposal": 0, "verification": 0}

    def call(_provider, _prompt, context, schema, _parse):
        if schema is repair.Proposal:
            calls["proposal"] += 1
            if calls["proposal"] == 1:
                raise repair.InvalidPatch("候选结构无效")
            return _proposal()
        if schema is repair.CandidateReview:
            return _candidate_verdict(context)
        calls["verification"] += 1
        return _verdict()

    monkeypatch.setattr(repair, "_call", call)
    first, rows, outstanding = repair.run(
        object(), plan, original, findings, [], [], artifacts, lambda *_: None)
    assert first == original
    assert all(row["status"] == "kept" for row in rows)
    assert all(row["retryable"] is True for row in rows)
    assert outstanding == findings
    group = next(iter(artifacts["blueprint_repair"]["groups"].values()))
    assert group["proposal"] is None
    assert group["proposal_attempts"] == 1
    assert group["proposal_errors"] == ["候选结构无效"]

    resumed, rows, outstanding = repair.run(
        object(), plan, original, findings, [], [], artifacts, lambda *_: None)
    assert all(status in resumed[0] for status in (NEW_FIRST,))
    assert NEW_LATE in resumed[2]
    assert [row["status"] for row in rows] == ["applied", "applied"]
    assert not outstanding
    assert calls == {"proposal": 2, "verification": 1}

    replay, _, _ = repair.run(
        object(), plan, original, findings, [], [], json.loads(json.dumps(artifacts)), lambda *_: None)
    assert replay == resumed
    assert calls == {"proposal": 2, "verification": 1}


def test_failed_verification_is_retried_without_recreating_saved_proposal(monkeypatch):
    plan, original, findings = _case()
    artifacts = {}
    calls = {"proposal": 0, "verification": 0}

    def call(_provider, _prompt, context, schema, _parse):
        if schema is repair.Proposal:
            calls["proposal"] += 1
            return _proposal()
        if schema is repair.CandidateReview:
            return _candidate_verdict(context)
        calls["verification"] += 1
        if calls["verification"] == 1:
            raise repair.InvalidPatch("验收结构无效")
        return _verdict()

    monkeypatch.setattr(repair, "_call", call)
    first, rows, outstanding = repair.run(
        object(), plan, original, findings, [], [], artifacts, lambda *_: None)
    assert first == original
    assert all(row["status"] == "kept" for row in rows)
    assert outstanding == findings
    group = next(iter(artifacts["blueprint_repair"]["groups"].values()))
    assert group["proposal"] == _proposal()
    assert group["verification"] is None
    assert group["verification_attempts"] == 1
    assert group["verification_errors"] == ["验收结构无效"]

    resumed, rows, outstanding = repair.run(
        object(), plan, original, findings, [], [], artifacts, lambda *_: None)
    assert NEW_FIRST in resumed[0] and NEW_LATE in resumed[2]
    assert [row["status"] for row in rows] == ["applied", "applied"]
    assert not outstanding
    assert calls == {"proposal": 1, "verification": 2}

    replay, _, _ = repair.run(
        object(), plan, original, findings, [], [], json.loads(json.dumps(artifacts)), lambda *_: None)
    assert replay == resumed
    assert calls == {"proposal": 1, "verification": 2}


def test_repair_contract_preserves_known_participation_while_delaying_identity(monkeypatch):
    captured = []

    def call(_provider, prompt, context, schema, _parse):
        captured.append((prompt, schema))
        if schema is repair.CandidateReview:
            return _candidate_verdict(context)
        return _proposal() if schema is repair.Proposal else _verdict()

    monkeypatch.setattr(repair, "_call", call)
    plan, original, findings = _case()
    repair.run(object(), plan, original, findings, [], [], {}, lambda *_: None)
    edit_prompt = next(prompt for prompt, schema in captured if schema is repair.Proposal)
    verify_prompt = next(prompt for prompt, schema in captured if schema is repair.Comparison)
    assert "参与封存" in edit_prompt and "具体由谁签名" in edit_prompt
    assert "参与封存" in verify_prompt and "具体签名人" in verify_prompt
    assert "同章相邻句" in edit_prompt
    assert "语义重复" in verify_prompt
    assert "没有告诉联络人" in verify_prompt and "选择不把这一发现告诉联络人" in verify_prompt


def test_target_index_uses_canonical_quote_when_model_rewrites_long_quote():
    _, original, findings = _case()
    edit = {
        "target": 1,
        "chapter": None,
        "quote": "模型没有逐字复制的引文",
        "replacement": NEW_FIRST,
    }
    changed = repair._apply(original, findings, [edit])
    assert NEW_FIRST in changed[1]
    assert FIRST not in changed[1]


def test_target_can_edit_verifier_authorized_related_quote_in_same_chapter():
    _, original, findings = _case()
    related = "查明谁保管船讯原册"
    original[0] = original[0].replace(FIRST, f"{related}。{FIRST}")
    target = {**findings[0], "related_quotes": [related]}
    changed = repair._apply(original, [target], [
        {"target": 1, "chapter": 1, "replacement": NEW_FIRST},
        {"target": 1, "chapter": 1, "quote": related,
         "replacement": "确认船讯原册的查阅限制"},
    ])
    assert NEW_FIRST in changed[1]
    assert "确认船讯原册的查阅限制" in changed[1]
    assert FIRST not in changed[1]


def test_target_cannot_edit_unlisted_related_quote():
    _, original, findings = _case()
    with pytest.raises(repair.InvalidPatch, match="验收反馈授权的同章片段"):
        repair._apply(original, findings, [{
            "target": 1, "chapter": 1, "quote": "风声催促岸上的人作出回应",
            "replacement": "她决定改变主意",
        }])


def test_multiple_edits_in_one_chapter_cannot_repeat_the_same_fact():
    _, original, findings = _case()
    first = "阿汐决定查明旧档房钥匙由谁经手"
    second_quote = "她打算查明旧档房钥匙由谁经手"
    original[0] = (f"第1章《潮汐》：{FIRST}。海面突然起雾。{second_quote}。"
                   + "风声催促岸上的人作出回应。" * 7)
    targets = [findings[0], {**findings[0], "thread": 2, "quote": second_quote}]
    with pytest.raises(repair.InvalidPatch, match="同章多个替换片段重复") as caught:
        repair._apply(original, targets, [
            {"target": 1, "chapter": 1, "replacement": first},
            {"target": 2, "chapter": 1, "replacement": "她仍想查明旧档房钥匙由谁经手"},
        ])
    assert "旧档房钥匙由谁经手" in caught.value.retry_hint


def test_new_verifier_scope_invalidates_cached_proposal_and_reopens_same_chapter_quote():
    plan, original, findings = _case()
    related = "查明谁保管船讯原册"
    original[0] = original[0].replace(FIRST, f"{related}。{FIRST}")
    group = repair._paired_groups(findings)[0]
    key = repair._fingerprint(group)
    revision = repair._fingerprint([repair._VERSION, plan, original, findings, [], []])
    previous_proposal = _proposal()
    prior_verdict = _verdict(checks=[
        {"target": 1, "verdict": "unresolved", "evidence": related,
         "reason": "本章更早的同一动机与目标动作矛盾"},
        {"target": 2, "verdict": "fixed", "evidence": NEW_LATE, "reason": "保持兑现"},
    ], continuity_ok=False)
    artifacts = {"blueprint_repair": {
        "revision": revision,
        "groups": {key: {
            "proposal": previous_proposal,
            "verification": prior_verdict,
            "rejected_verifications": [{"proposal": previous_proposal,
                                        "verification": prior_verdict}],
        }},
    }}
    revised = {
        "edits": [
            {"target": 1, "chapter": 1, "quote": related,
             "replacement": "确认船讯原册的查阅限制"},
            {"target": 1, "chapter": 1, "replacement": NEW_FIRST},
            {"target": 2, "chapter": 3, "replacement": NEW_LATE},
        ],
        "summary": "同步修正同一伏笔的早期目标与提前行动，并保留到期章兑现。",
    }
    provider = _provider(revised, _verdict())
    final, rows, outstanding = repair.run(
        provider, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert provider.chat.call_count == 3, (rows, outstanding,
                                           provider.chat.call_args_list)
    assert "验收反馈允许扩展的原文引文" in provider.chat.call_args_list[0].args[1]
    assert "同一伏笔的早期目标与提前行动" in revised["summary"]
    assert "确认船讯原册的查阅限制" in final[0]
    assert NEW_FIRST in final[0] and NEW_LATE in final[2]
    assert [row["status"] for row in rows] == ["applied", "applied"]
    assert not outstanding


def test_candidate_rejects_long_verbatim_repeat_in_adjacent_sentence():
    _, original, findings = _case()
    repeated = "她决定先核对船铃和抄本的次序，再去请守夜人一同查看"
    original[0] = (f"第1章《潮汐》：{FIRST}。{repeated}。"
                   + "守夜人没有回应。潮水拍着石阶，钟楼上的灯仍亮着。她把湿掉的抄本收进衣袋，决定等天亮再问。" * 3)
    edit = {
        "chapter": 1,
        "quote": FIRST,
        "replacement": NEW_FIRST + "。" + repeated,
    }
    with pytest.raises(repair.InvalidPatch, match="相邻句重复了长段文字") as caught:
        repair._apply(original, findings, [edit])
    assert "replacement 会原位接回原摘要" in caught.value.retry_hint
    assert "删掉已由相邻句表达" in caught.value.retry_hint
    assert repair._compact_for_overlap(repeated) in repair._compact_for_overlap(caught.value.retry_hint)


def test_candidate_overlap_check_ignores_nonadjacent_sentence_context():
    _, original, findings = _case()
    repeated = "她决定先核对船铃和抄本的次序，再去请守夜人一同查看"
    original[0] = (
        f"第1章《潮汐》：{FIRST}。另一件事发生在远处。后文写过{repeated}。"
        + "她决定先核对工具。" * 12
    )
    changed = repair._apply(original, findings, [{
        "chapter": 1, "quote": FIRST,
        "replacement": NEW_FIRST + "。" + repeated,
    }])
    assert repeated in changed[1]


def test_repair_context_marks_the_exact_replacement_boundary():
    plan, outline, findings = _case()
    context = repair._context(plan, [], outline, [findings[0]])
    boundary = context["每条替换的原位边界"][0]
    assert boundary == {
        "target": 1,
        "chapter": 1,
        "before": "",
        "quote_to_replace": FIRST,
        "after": "风声催促岸上的人作出回应",
        "expanded_scope": False,
    }


def test_punctuation_boundary_error_has_actionable_retry_hint():
    _, original, findings = _case()
    with pytest.raises(repair.InvalidPatch, match="调整替换片段首尾标点") as caught:
        repair._apply(original, findings, [{
            "chapter": 1, "quote": FIRST, "replacement": NEW_FIRST + "，",
        }])
    assert "不要以逗号、顿号或分号开头或结尾" in caught.value.retry_hint


def test_summary_length_error_includes_exact_length_correction():
    _, original, findings = _case()
    replacement = "新的情节推进。" * 50
    with pytest.raises(repair.InvalidPatch, match="返修后摘要仍需") as caught:
        repair._apply(original, findings, [{
            "chapter": 1, "quote": FIRST, "replacement": replacement,
        }])
    assert "字，必须在 150 至 280 字范围内" in caught.value.retry_hint
    assert "请至少缩短" in caught.value.retry_hint


def test_adjacent_sentence_overlap_retry_can_accept_a_corrected_proposal():
    plan, original, findings = _case()
    repeated = "她决定先核对船铃和抄本的次序，再去请守夜人一同查看"
    original[0] = (f"第1章《潮汐》：{FIRST}。{repeated}。"
                   + "守夜人没有回应。潮水拍着石阶，钟楼上的灯仍亮着。她把湿掉的抄本收进衣袋，决定等天亮再问。" * 3)
    bad = _proposal()
    bad["edits"][0]["replacement"] = NEW_FIRST + "。" + repeated
    prompts = []
    responses = iter((bad, _proposal(), _verdict()))
    provider = Mock()

    def chat(system, user, *_args, **_kwargs):
        prompts.append(user)
        value = _candidate_verdict(json.loads(user)) if system.startswith(repair._CANDIDATE_REVIEW) else next(responses)
        return json.dumps(value, ensure_ascii=False)

    provider.chat.side_effect = chat
    final, rows, outstanding = repair.run(
        provider, plan, original, findings, [], [], {}, lambda *_: None)
    assert provider.chat.call_count == 4
    assert "replacement 会原位接回原摘要" in prompts[1]
    assert "删掉已由相邻句表达" in prompts[1]
    assert NEW_FIRST in final[0] and NEW_LATE in final[2], (rows, outstanding)
    assert [row["status"] for row in rows] == ["applied", "applied"]
    assert not outstanding


def test_optional_replacement_note_is_accepted_without_loosening_other_fields():
    plan, original, findings = _case()
    invalid = _proposal()
    invalid["edits"][0]["replacement_note"] = "说明"
    provider = _provider(invalid, _verdict())
    final, rows, outstanding = repair.run(
        provider, plan, original, findings, [], [], {}, lambda *_: None)
    assert provider.chat.call_count == 3
    assert NEW_FIRST in final[0] and NEW_LATE in final[2]
    assert [row["status"] for row in rows] == ["applied", "applied"]
    assert not outstanding

    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        repair.Proposal.model_validate({**_proposal(), "unexpected": "字段仍然禁止"})


def test_locked_chapter_holds_paired_repair_without_model():
    plan, original, findings = _case()
    provider = _provider()
    final, rows, outstanding = repair.run(
        provider, plan, original, findings, [], ["", "", original[2]], {}, lambda *_: None)
    provider.chat.assert_not_called()
    assert final == original
    assert [row["status"] for row in rows] == ["kept", "author_locked"]
    assert all(row["retryable"] is False for row in rows)
    assert outstanding == findings


def test_independent_verifier_can_keep_original_without_suppressing_findings():
    plan, original, findings = _case()
    provider = _provider(_proposal(), _verdict(preserves_echoes=False))
    artifacts = {}
    final, rows, outstanding = repair.run(provider, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert final == original
    assert all(row["status"] == "kept" for row in rows)
    assert outstanding == findings
    group = next(iter(artifacts["blueprint_repair"]["groups"].values()))
    assert group["proposal"] is None
    assert group["verification"] is None
    assert len(group["rejected_verifications"]) == 1


def test_resume_reproposes_after_semantic_rejection_with_verifier_feedback():
    plan, original, findings = _case()
    artifacts = {}
    first = _provider(_proposal(), _verdict(continuity_ok=False))
    _, rows, outstanding = repair.run(
        first, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert all(row["status"] == "kept" for row in rows)
    assert outstanding == findings

    resumed = _provider(_proposal(), _verdict())
    final, rows, outstanding = repair.run(
        resumed, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert resumed.chat.call_count == 3
    assert "上一版候选与未通过的验收反馈" in resumed.chat.call_args_list[0].args[1]
    assert "上一版候选与未通过的验收反馈" not in resumed.chat.call_args_list[1].args[1]
    assert NEW_FIRST in final[0] and NEW_LATE in final[2]
    assert [row["status"] for row in rows] == ["applied", "applied"]
    assert not outstanding


def test_saved_proposal_invalidated_by_new_chapter_state_is_reproposed(monkeypatch):
    plan, original, findings = _case()
    group = repair._paired_groups(findings)[0]
    key = repair._fingerprint(group)
    revision = repair._fingerprint([repair._VERSION, plan, original, findings, [], []])
    artifacts = {"blueprint_repair": {
        "revision": revision,
        "groups": {key: {"proposal": _proposal(), "verification": None}},
    }}
    actual_apply = repair._apply
    calls = {"count": 0}

    def reject_saved_once(outline, targets, edits, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise repair.InvalidPatch(
                "返修后摘要仍需 150 至 280 字", retry_hint="按完整章纲控制总长度",
            )
        return actual_apply(outline, targets, edits, **kwargs)

    monkeypatch.setattr(repair, "_apply", reject_saved_once)
    blocked = _provider()
    _, rows, outstanding = repair.run(
        blocked, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert blocked.chat.call_count == 0
    assert all(row["status"] == "kept" for row in rows)
    assert outstanding == findings
    saved = artifacts["blueprint_repair"]["groups"][key]
    assert saved["proposal"] is None
    assert saved["proposal_error"] == "返修后摘要仍需 150 至 280 字"

    monkeypatch.setattr(repair, "_apply", actual_apply)
    resumed = _provider(_proposal(), _verdict())
    final, rows, outstanding = repair.run(
        resumed, plan, original, findings, [], [], artifacts, lambda *_: None)
    assert resumed.chat.call_count == 3
    assert "上一版候选未通过结构校验" in resumed.chat.call_args_list[0].args[1]
    assert "按完整章纲控制总长度" in resumed.chat.call_args_list[0].args[1]
    assert NEW_FIRST in final[0] and NEW_LATE in final[2]
    assert [row["status"] for row in rows] == ["applied", "applied"]
    assert not outstanding


def test_false_positive_requires_evidence_in_original():
    plan, original, findings = _case()
    response = _verdict(checks=[
        {"target": 1, "verdict": "false_positive", "evidence": FIRST, "reason": "此例假设是允许的回响"},
    ])
    provider = _provider({"edits": [], "summary": "允许的回响"}, response)
    final, rows, outstanding = repair.run(provider, plan, original, findings[:1], [], [], {}, lambda *_: None)
    assert provider.chat.call_count == 3
    assert final == original
    assert rows[0]["status"] == "false_positive"
    assert not outstanding


def test_single_false_positive_is_accepted_without_creating_an_edit():
    plan, original, findings = _case()
    response = _verdict(checks=[
        {"target": 1, "verdict": "false_positive", "evidence": FIRST, "reason": "符合已安排回响"},
    ])
    provider = _provider({"edits": [], "summary": "符合回响"}, response)
    final, rows, outstanding = repair.run(provider, plan, original, findings[:1], [], [], {}, lambda *_: None)
    assert final == original
    assert rows[0]["status"] == "false_positive"
    assert not outstanding


def test_unsafe_verdict_cannot_clear_even_a_false_positive():
    plan, original, findings = _case()
    response = _verdict(no_new_leak=False, checks=[
        {"target": 1, "verdict": "false_positive", "evidence": FIRST, "reason": "符合已安排回响"},
    ])
    provider = _provider({"edits": [], "summary": "符合回响"}, response)
    final, rows, outstanding = repair.run(provider, plan, original, findings[:1], [], [], {}, lambda *_: None)
    assert final == original
    assert rows[0]["status"] == "kept" and rows[0]["retryable"]
    assert len(outstanding) == 1 and outstanding[0]["quote"] == FIRST


def test_applied_repair_requires_verbatim_before_and_after_for_each_plan_echo():
    plan, outline, _ = _case()
    plan["threads"][0]["echo_points"] = [{"chapter": 2, "escalation": "两人听见原有的海上信号"}]
    outline[1] = "第2章《潮汐》：两人听见原有的海上信号，也交出唯一原册。"
    target = {"chapter": 2, "thread": 1, "issue": "early_reveal",
              "quote": "交出唯一原册", "due": 3}
    context = repair._context(plan, [], outline, [target])
    after = outline[1].replace("交出唯一原册", "只展示了残页")
    changed = {2: after}
    response = {
        "checks": [{"target": 1, "verdict": "fixed", "evidence": "只展示了残页", "reason": "减弱了确认"}],
        "preserved_echoes": [{
            "thread": 1, "chapter": 2, "original_quote": "两人听见原有的海上信号",
            "candidate_quote": "两人听见原有的海上信号", "reason": "回响原句保留",
        }],
        "preserves_echoes": True, "continuity_ok": True, "payoffs_ok": True, "no_new_leak": True,
    }
    provider = _provider(response)
    verified = repair._verify(provider, context, [target], outline, changed)
    assert verified["preserves_echoes"] is True

    response["preserved_echoes"] = []
    provider = _provider(response, response, response)
    with pytest.raises(repair.InvalidPatch, match="所有受影响的回响"):
        repair._verify(provider, context, [target], outline, {})


def test_verifier_evidence_failure_includes_targeted_retry_guidance():
    plan, outline, findings = _case()
    target = findings[0]
    changed = {1: outline[0].replace(FIRST, NEW_FIRST)}
    response = _verdict(checks=[
        {"target": 1, "verdict": "fixed", "evidence": "模型自己概括的结论", "reason": "似乎已修"},
        {"target": 2, "verdict": "fixed", "evidence": NEW_LATE, "reason": "选择已完成"},
    ])
    provider = _provider(response, response, response)
    with pytest.raises(repair.InvalidPatch, match="验收目标 1") as caught:
        repair._verify(provider, repair._context(plan, [], outline, findings), findings, outline, changed)
    assert "从输入的“候选章纲”复制至少 6 个连续汉字" in caught.value.retry_hint


@pytest.mark.parametrize("mode", ["chapter", "heading", "ambiguous", "new_chapter", "overlapping", "punctuation", "repeat"])
def test_candidate_cannot_change_scope_or_ambiguous_text(mode):
    _, original, findings = _case()
    edits = _proposal()["edits"]
    if mode == "chapter":
        edits[0]["chapter"] = 2
    elif mode == "heading":
        edits[0]["quote"] = findings[0]["quote"] = "第1章《潮汐》"
    elif mode == "ambiguous":
        original[0] += FIRST
    elif mode == "new_chapter":
        edits[0]["replacement"] = "第2章《新的章节》"
    elif mode == "punctuation":
        edits[0]["replacement"] += "，"
    elif mode == "repeat":
        edits[0]["replacement"] = "她在同一天又一次确认错拍，原样保留。" * 2
    else:
        edits.append(dict(edits[0]))
    with pytest.raises(repair.InvalidPatch):
        repair._apply(original, findings, edits)
