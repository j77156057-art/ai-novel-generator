import copy
import json

import pytest
from app.agents import story_plan_pipeline as pipeline
from app.generation import story_plan


PLAN = {
    "overview": {"premise": "夜渡", "synopsis": "寻找失踪的摆渡人", "ending": "主角留下守渡口"},
    "volumes": [{"title": "渡口", "start": 1, "end": 6, "goal": "找到摆渡人", "turn": "发现渡船载着旧事"}],
    "timeline": [
        {"chapter": 1, "time": "雨夜", "cause": "收到旧船票", "event": "来到渡口", "tension": 2},
        {"chapter": 6, "time": "黎明", "cause": "船票指向旧约", "event": "决定留下", "tension": 4},
    ],
    "characters": [{"name": "阿澄", "debut": 1, "desire": "找人", "motive": "不愿失约",
                     "flaw": "回避告别", "change": "主动承担离别"}],
    "relationships": [],
    "threads": [{"question": "谁留下船票", "plant": 1, "clue": "褪色印章", "echo": 3,
                  "escalation": "印章对应旧渡口", "resolve": 6, "answer": "姐姐留下船票",
                  "evidence": ["褪色印章"]}],
}


def _artifacts(plan=None):
    plan = copy.deepcopy(plan or PLAN)
    return {
        "architecture": {key: plan[key] for key in ("overview", "volumes", "timeline")},
        "characters": {"characters": plan["characters"]},
        "relationships": {"relationships": plan["relationships"]},
        "threads": {"threads": plan["threads"]},
    }


def _reviews():
    return {role: {"findings": []} for role in pipeline._REVIEWERS}


def test_integrator_is_fixed_before_chapter_expansion_and_reviews_do_not_anchor(monkeypatch):
    integrated_plan = copy.deepcopy(PLAN)
    integrated_plan["overview"]["synopsis"] = "阿澄追查旧船票，决定留下承担离别"
    parsed_contexts = {}
    expanded_plans = []
    checkpoints = []

    def phase(_provider, context, role):
        parsed_contexts[role] = context
        return {"findings": []}

    monkeypatch.setattr(pipeline, "_phase", phase)

    def model_json(_provider, _system, _user, parser, **_kwargs):
        if _system.startswith(pipeline._BLUEPRINT_REVIEW):
            return parser('{"findings": []}'), []
        raw = json.dumps({"answer": "理清动机", "memo": "保留未定问题",
                          "patch": {"overview.synopsis": integrated_plan["overview"]["synopsis"]}},
                         ensure_ascii=False)
        return parser(raw), []

    monkeypatch.setattr(pipeline, "model_json", model_json)

    def expand(_provider, _project, plan, _artifacts, _checkpoint, _existing):
        expanded_plans.append(copy.deepcopy(plan))
        return ["第1章《旧船票》：阿澄来到渡口"]

    monkeypatch.setattr(pipeline, "_expand_chapters", expand)
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))

    result, artifacts = pipeline.run(
        object(), {"作品": "夜渡", "project": object(), "existing_outline": []},
        _artifacts(), lambda stage, saved: checkpoints.append(stage),
    )

    assert result["plan"]["overview"]["synopsis"] == integrated_plan["overview"]["synopsis"]
    assert expanded_plans[0]["overview"]["synopsis"] == integrated_plan["overview"]["synopsis"]
    assert checkpoints.index("整合候选已保存") < checkpoints.index("分章 Agent 正在逐段展开已整合总纲")
    assert all("其他 Agent 已发现的问题" not in context for context in parsed_contexts.values())
    assert result["chapter_outline"] == artifacts["chapter_outline"]
    normalized = story_plan.Plan.model_validate(integrated_plan).model_dump()
    assert artifacts["chapter_outline_plan_fingerprint"] == pipeline._plan_fingerprint(normalized)


def test_resume_discards_chapter_outline_from_an_unknown_plan_revision(monkeypatch):
    artifacts = _artifacts()
    artifacts.update(_reviews())
    # upgrade2：`time` 阶段也是一个 artifact；此处只为跳过该阶段（直接续跑 integrated）。
    artifacts["time"] = {"time_model": None}
    artifacts["integrated"] = {"answer": "已整合", "memo": "", "plan": copy.deepcopy(PLAN)}
    artifacts["chapter_outline"] = ["旧版计划生成的章纲"]
    regenerated = ["第1章《渡口》：按整合版总纲重建"]
    expanded_plans = []

    def expand(_provider, _project, plan, _artifacts, _checkpoint, _existing):
        expanded_plans.append(copy.deepcopy(plan))
        return regenerated

    monkeypatch.setattr(pipeline, "_expand_chapters", expand)
    monkeypatch.setattr(pipeline, "_review_blueprint", lambda *_: [])
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))
    result, saved = pipeline.run(
        object(), {"project": object(), "existing_outline": []}, artifacts,
        lambda _stage, _saved: None,
    )

    assert expanded_plans == [story_plan.Plan.model_validate(PLAN).model_dump()]
    assert result["chapter_outline"] == regenerated
    assert saved["chapter_outline"] == regenerated


def test_thread_agent_retries_invalid_windows_and_derives_legacy_fields():
    from unittest.mock import Mock

    provider = Mock()
    base = {key: PLAN[key] for key in ("overview", "volumes", "timeline")}
    thread = copy.deepcopy(PLAN["threads"][0])
    first = {"chapter": thread.pop("echo"), "escalation": thread.pop("escalation")}
    bad = dict(thread, echo_points=[first, {"chapter": 6, "escalation": "太迟"}])
    valid = dict(thread, echo_points=[{"chapter": 4, "escalation": "才发现票根也有印章"}, first])
    provider.chat.side_effect = [json.dumps({"threads": [item]}) for item in (bad, valid)]
    result = pipeline._phase(provider, {"全书骨架": base, "人物卡": {"characters": PLAN["characters"]}}, "threads")
    result_thread = result["threads"][0]
    assert result_thread["echo"] == 3
    assert result_thread["escalation"] == first["escalation"]
    assert [item["chapter"] for item in result_thread["echo_points"]] == [3, 4]
    assert "回响[3, 6]" in provider.chat.call_args.args[1]


def test_resume_reuses_only_saved_chapter_blocks_and_preserves_author_outlines(monkeypatch):
    from app.agents import outline_state_generator as generator

    plan = copy.deepcopy(PLAN)
    plan["volumes"] = [dict(PLAN["volumes"][0], end=3), dict(PLAN["volumes"][0], start=4)]
    saved = {}
    calls = []

    def generate(_project, _provider, *, start, end, continuity, guidance, **kwargs):
        calls.append((start, end, continuity))
        if start == 4 and len(calls) == 2:
            return {"status": "blocked", "reason": "模拟暂时中断"}
        if start == 6:
            assert "姐姐留下船票" in guidance
        else:
            assert "姐姐留下船票" not in guidance
        return {"status": "generated", "continuity": {"through": end},
                "events": [{"chapter": n, "title": f"标题{n}", "summary": f"概要{n}"} for n in range(start, end+1)]}

    monkeypatch.setattr(generator, "generate_state_first_outline", generate)

    def checkpoint(_stage, artifacts):
        saved.clear()
        saved.update(json.loads(json.dumps(artifacts)))

    existing = ["第1章《作者确认》：保留原文"]
    with pytest.raises(pipeline.PlanningError, match="第 4–5 章分章规划未通过"):
        pipeline._expand_chapters(object(), object(), plan, {}, checkpoint, existing)
    assert saved["chapter_expansion"]["last_failed_block"]["reason"] == "模拟暂时中断"
    result = pipeline._expand_chapters(object(), object(), plan, copy.deepcopy(saved), checkpoint, existing)
    assert calls == [(2, 3, None), (4, 5, {"through": 3}), (4, 5, {"through": 3}), (6, 6, {"through": 5})]
    assert result[0] == existing[0]
    assert len(result) == 6


def test_chapter_cast_keeps_relation_key_and_supports_natural_address():
    card = pipeline._chapter_cast_card(
        {"name": "师父（本岛钟房老钟师）", "debut": 4, "desire": "守约", "motive": "误时有代价"})
    assert card["name"] == "师父（本岛钟房老钟师）"
    assert card["aliases"] == ["师父"]
    assert card["debut"] == 4


def test_all_specialists_run_from_empty_checkpoint(monkeypatch):
    from unittest.mock import Mock

    provider = Mock()
    thread = dict(PLAN["threads"][0])
    thread["echo_points"] = [{"chapter": thread.pop("echo"), "escalation": thread.pop("escalation")}]
    provider.chat.side_effect = list(map(json.dumps, [
        _artifacts()["architecture"], {"characters": PLAN["characters"]},
        {"relationships": []}, {"threads": [thread]},
        {"time_model": None},
        *[{"findings": []} for _ in range(4)],
        {"answer": "保留骨架", "memo": "保留未决选项", "patch": {}},
        {"findings": []},
    ]))
    monkeypatch.setattr(pipeline, "_expand_chapters", lambda *_: ["待审蓝图"] * 6)
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))
    result, checkpoint = pipeline.run(provider, {"project": object()}, {}, lambda *_: None)
    assert provider.chat.call_count == 11
    assert result["plan"]["threads"][0]["echo"] == 3
    assert result["chapter_outline"] == ["待审蓝图"] * 6
    assert set(pipeline._REVIEWERS) <= checkpoint.keys()


def test_large_outline_keeps_windows_bounded_and_preserves_distant_callbacks(monkeypatch):
    from app.agents import outline_state_generator as generator

    plan = copy.deepcopy(PLAN)
    plan["volumes"] = [
        {"title": f"第{i}卷", "start": (i-1)*100+1, "end": i*100, "goal": "调查失落记录", "turn": "卷末承担代价"}
        for i in range(1, 11)
    ]
    plan["timeline"] = [
        PLAN["timeline"][0],
        dict(PLAN["timeline"][-1], chapter=997, event="后续承重节点"),
        dict(PLAN["timeline"][-1], chapter=1000),
    ]
    thread = plan["threads"][0]
    thread.update(echo=304, escalation="保管记录第一次回响", resolve=997, answer="最后的独占答案")
    thread["echo_points"] = [
        {"chapter": 304, "escalation": thread["escalation"]},
        {"chapter": 823, "escalation": "目击者改口后的第二次回响"},
    ]
    windows = {}

    def generate(_project, _provider, *, chapters, start, end, continuity, guidance, **kwargs):
        assert chapters == 1000 and end-start < 10
        assert (start-1)//100 == (end-1)//100
        assert continuity is None if start == 1 else continuity == {"chapter": start-1}
        windows[start, end] = guidance
        return {"status": "generated", "continuity": {"chapter": end},
                "events": [{"chapter": n, "title": f"标题{n}", "summary": "她获得了一份档案。"}
                           for n in range(start, end+1)]}

    monkeypatch.setattr(generator, "generate_state_first_outline", generate)
    plan = story_plan.Plan.model_validate(plan).model_dump()
    result = pipeline._expand_chapters(object(), object(), plan, {}, lambda *_: None, [])
    assert len(result) == 1000
    assert sum("第一次回响" in notes for notes in windows.values()) == 1
    assert sum("第二次回响" in notes for notes in windows.values()) == 1
    assert "最后的独占答案" in windows[997, 1000]
    assert all("最后的独占答案" not in notes and "后续承重节点" not in notes
               for (start, _end), notes in windows.items() if start < 997)


def test_short_reveal_window_does_not_require_a_new_twist_but_checks_core_changes():
    from app.agents.outline_state_generator import _validate_events

    summary = (
        "林桥决定把旧渡口的账簿公开，确认母亲曾替人签字。"
        "她把抄件递给周川，请他留下署名，自己在见证栏里补写当晚所见。"
        "周川问她还回不回家。林桥在门边停了许久，决定等母亲回来，当面解释这笔签字的后果。"
        "她原先打算把账簿交给别人，如今准备亲自接受村里的问询。"
        "临走前她把账簿摊在桌上，给每一页编了号，又把家门钥匙放回窗台上的瓦碟里。"
    )
    plans = [{"chapter": 12, "title": "潮落", "states": {"goal": "准备接受问询", "knowledge": "公示责任"}}]

    def check(value, quotas):
        return _validate_events(
            {"events": [{"chapter": 12, "summary": value}]}, plans=plans,
            characters=[{"name": "林桥"}, {"name": "周川"}],
            used_titles=set(), forbidden_terms=None, enforce_block_quotas=quotas,
        )[1]

    assert any("反转" in reason for reason in check(summary, True))
    assert check(summary, False) == []
    assert any("核心状态" in reason for reason in check("林桥与周川一路走到门口。" * 12, False))


def test_blueprint_review_requires_verbatim_quote_and_resumes_without_extra_call():
    from unittest.mock import Mock

    provider = Mock()
    outline = ["阿澄进城寻找信件。", "阿澄亲眼看见姐姐留下船票。"] + ["尚未完成追查。"] * 4
    item = {"chapter": 2, "thread": 1, "issue": "early_reveal", "quote": "阿澄亲眼看见姐姐留下船票",
            "reason": "已经证实是谁留下船票", "suggestion": "只让阿澄发现旧印章"}
    provider.chat.side_effect = [
        json.dumps({"findings": [dict(item, quote="并未出现在本章的引文")]}),
        json.dumps({"findings": [item]}),
    ]
    saved = {}
    report = pipeline._review_blueprint(provider, PLAN, outline, saved, lambda *_: None)
    assert report == [dict(item, question=PLAN["threads"][0]["question"], due=6)]
    assert provider.chat.call_count == 2
    provider.chat.reset_mock()
    assert pipeline._review_blueprint(provider, PLAN, outline, saved, lambda *_: None) == report
    provider.chat.assert_not_called()


def test_blueprint_review_scopes_echo_permissions_and_expires_old_review():
    from unittest.mock import Mock

    provider = Mock()
    provider.chat.return_value = '{"findings":[]}'
    plan = copy.deepcopy(PLAN)
    thread = plan["threads"][0]
    thread["resolve"] = 30
    thread["echo_points"] = [
        {"chapter": 4, "escalation": "初次回响"},
        {"chapter": 8, "escalation": "察觉模式", "reader_knows": "信号有规律"},
        {"chapter": 15, "escalation": "证实信号", "character_knows": "看守知道有船发回信号"},
        {"chapter": 25, "escalation": "最后一次回响"},
    ]
    outline = ["章纲内容"] * 30
    old_revision = pipeline._plan_fingerprint({"plan": plan, "outline": outline})
    saved = {"blueprint_review": {"revision": old_revision, "blocks": {"1": [], "11": [], "21": []}}}
    assert pipeline._review_blueprint(provider, plan, outline, saved, lambda *_: None) == []
    assert provider.chat.call_count == 3
    window = json.loads(provider.chat.call_args_list[1].args[1])
    scoped = window["伏笔表"][0]
    assert scoped["clue"] == thread["clue"]
    assert scoped["previous_echo"]["reader_knows"] == "信号有规律"
    assert scoped["current_echoes"] == [thread["echo_points"][2]]
    assert "最后一次回响" not in json.dumps(window, ensure_ascii=False)


def test_independent_review_needs_exact_plan_citation_and_skips_completed_windows():
    from unittest.mock import Mock

    plan = copy.deepcopy(PLAN)
    plan["threads"][0]["echo_points"] = [{
        "chapter": 4, "escalation": "见到原件片段", "character_knows": "阿澄尚未得知是谁签字",
    }]
    plan["threads"].append(dict(plan["threads"][0], question="为什么要藏票根"))
    outline = ["第1章《渡口》：交代旧邮戳", "第2章《见证》：阿澄已看到姐姐签字"] + ["后续章纲"] * 4
    item = {"chapter": 2, "thread": 1, "issue": "early_reveal", "quote": "阿澄已看到姐姐签字",
            "reason": "先于允许获知", "suggestion": "只看到票根",
            "basis_chapter": 4, "basis_quote": "阿澄尚未得知是谁签字"}
    provider = Mock()
    provider.chat.side_effect = [
        json.dumps({"findings": [dict(item, basis_quote="另一个故事的引用")]}),
        json.dumps({"findings": [item]}),
        '{"findings":[]}',
    ]
    artifacts = {}
    findings, unchecked = pipeline._review_thread_boundaries(
        provider, plan, outline, [], artifacts, lambda *_: None)
    assert not unchecked
    assert findings[0]["basis_quote"] == item["basis_quote"]
    assert provider.chat.call_count == 3
    provider.reset_mock()
    assert pipeline._review_thread_boundaries(provider, plan, outline, [], artifacts, lambda *_: None) == (findings, 0)
    provider.chat.assert_not_called()


def test_automatic_repair_requires_plan_citation_and_keeps_planned_echo_chapter():
    plan = copy.deepcopy(PLAN)
    focused = [
        dict(chapter=2, thread=1, issue="early_reveal", basis_quote="总纲原句"),
        dict(chapter=3, thread=1, issue="early_reveal", basis_quote="总纲原句"),
    ]
    broad = [dict(chapter=5, thread=1, issue="early_reveal")]
    actual, advisory = pipeline._partition_repairs(plan, broad, focused)
    assert [item["chapter"] for item in actual] == [2]
    assert [item["chapter"] for item in advisory] == [3, 5]


def test_partition_preserves_distinct_quotes_but_deduplicates_same_evidence():
    plan = copy.deepcopy(PLAN)
    first = {"chapter": 2, "thread": 1, "issue": "early_reveal", "quote": "她说出了名字",
             "basis_quote": "第六章才揭晓身份"}
    second = {"chapter": 2, "thread": 1, "issue": "early_reveal", "quote": "他也认出了寄信人",
              "basis_quote": "第六章才揭晓身份"}
    broad = [{key: value for key, value in item.items() if key != "basis_quote"} for item in (first, second)]
    actual, advisory = pipeline._partition_repairs(plan, broad, [dict(first), dict(second)])
    assert len(actual) == 2
    assert {item["quote"] for item in actual} == {first["quote"], second["quote"]}
    assert not advisory


def _long_callback_plan():
    plan = copy.deepcopy(PLAN)
    plan["volumes"][0]["end"] = 27
    plan["timeline"][-1]["chapter"] = 27
    thread = plan["threads"][0]
    thread.update(echo=5, escalation="辨认褪色印章", resolve=26, answer="姐姐在第廿六章公开承认留下船票，再把票根交给阿澄")
    thread["echo_points"] = [
        {"chapter": 5, "escalation": "辨认褪色印章", "reader_knows": "印章能与邮局记录相印证"},
        {"chapter": 12, "escalation": "邮局文书在雨夜受潮"},
        {"chapter": 18, "escalation": "重新核对邮局证言", "character_knows": "阿澄仍未得知是谁寄出船票"},
    ]
    plan["threads"].append(dict(thread, question="哪一班渡轮可以夜航"))
    return story_plan.Plan.model_validate(plan).model_dump()


def _broad_hit(chapter, *, thread=1, quote="阿澄看到姐姐把船票寄出", issue="early_reveal"):
    return {"chapter": chapter, "thread": thread, "issue": issue, "quote": quote,
            "reason": "这是广域审校的判断", "suggestion": "这是广域审校的建议"}


def test_run_routes_wide_finding_from_chapter_ten_to_thread_evidence(monkeypatch):
    from unittest.mock import Mock

    plan = _long_callback_plan()
    assert all(10 not in window for window in pipeline._knowledge_windows(plan["threads"][0], 27))
    hit = _broad_hit(10)
    confirmed = dict(hit, basis_chapter=18, basis_quote="阿澄仍未得知是谁寄出船票",
                     reason="后续回响说阿澄仍不知信件来源", suggestion="只让阿澄看到空邮袋")
    outline = [f"第{chapter}章《渡口》：阿澄翻查雨夜的邮局登记册" for chapter in range(1, 28)]
    outline[9] += "。" + hit["quote"]
    artifacts = _artifacts(plan) | _reviews() | {
        "integrated": {"answer": "保留大纲", "memo": "保留作者决定", "plan": plan},
        "chapter_outline": outline,
        "chapter_outline_plan_fingerprint": pipeline._plan_fingerprint(plan),
        "chapter_outline_version": pipeline._CHAPTER_EXPANSION_VERSION,
    }
    calls = []

    def chat(system, user):
        data = json.loads(user)
        calls.append(data)
        if "核查问题类型" in data:
            assert data["核查章"] == 10
            assert hit["reason"] not in user and confirmed["reason"] not in user
            return json.dumps({"scene_id": "C10E2", "plan_id": "P18E1", "observation": "confirmed_fact",
                               "verdict": "confirmed", "reason": confirmed["reason"],
                               "required_element": "姐姐寄船票的身份", "suggestion": confirmed["suggestion"]})
        if system.startswith(pipeline._BLUEPRINT_REVIEW) and "10" in data["章纲"]:
            return json.dumps({"findings": [hit]})
        if "优先核查章" in data:
            assert data["优先核查章"] == list(range(6, 11))
            assert len(data["待审章纲"]) <= 9
            assert set(data["可引用的计划节点"]) == {"18", "26"}
            assert hit["reason"] not in user and hit["suggestion"] not in user
            return json.dumps({"findings": [confirmed]})
        return '{"findings":[]}'

    monkeypatch.setattr(pipeline, "_registry", lambda *_: {"facts": []})
    continuity_finding = {
        "chapter": 10, "related_chapter": 18, "category": "event_continuity",
        "finding_type": "duplicate_event",
        "quote": "阿澄翻查雨夜的邮局登记册", "related_quote": "阿澄仍未得知是谁寄出船票",
        "plan_reference": "阿澄", "reason": "核对人物获知顺序", "suggestion": "复核信息来源。",
    }
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([continuity_finding], 0))
    repairs = Mock(return_value=(outline, [], []))
    monkeypatch.setattr(pipeline.blueprint_repair, "run", repairs)
    result, artifacts = pipeline.run(Mock(chat=chat), {}, artifacts, lambda *_: None)

    assert repairs.call_args.args[3] == [dict(confirmed, question=plan["threads"][0]["question"], due=26)]
    assert sum("优先核查章" in data for data in calls) == 1  # both broad passes returned the same hit
    assert result["blueprint_author_review"] == []
    assert result["chapter_consistency_findings"] == [continuity_finding]
    assert result["blueprint_review_unchecked"] == 0
    assert len(artifacts["blueprint_boundary_review"]["routed_windows"]) == 1


def test_chapter_consistency_review_requires_verbatim_chapter_and_plan_evidence(monkeypatch):
    from unittest.mock import Mock

    assert "硬性矛盾、重复剧情推进、身份未对齐" in pipeline._CHAPTER_CONSISTENCY_AUDIT

    outline = ["第1章《旧船票》：阿澄在渡口遇见周屿，周屿说拆除只剩三天。"]
    finding = {
        "chapter": 1, "related_chapter": None, "category": "character_name",
        "finding_type": "identity_mismatch",
        "quote": "阿澄在渡口遇见周屿", "related_quote": "",
        "plan_reference": "阿澄", "reason": "登记人物表没有周屿，可能与周叙混名。",
        "suggestion": "确认周屿是否为周叙的笔误或已批准别名。",
    }
    provider = Mock()
    provider.chat.return_value = json.dumps({"findings": [finding]}, ensure_ascii=False)
    plan = copy.deepcopy(PLAN)
    plan["characters"].append({"name": "周叙"})
    captured = {}
    monkeypatch.setattr(
        pipeline, "model_json",
        lambda _provider, _system, user, parse, **_kwargs: (
            captured.setdefault("user", user) and parse(provider.chat.return_value), []),
    )
    saved = {}

    findings, unchecked = pipeline._review_chapter_consistency(
        provider, plan, outline, saved, lambda *_: None)

    assert findings == [finding]
    assert unchecked == 0
    context = json.loads(captured["user"])
    assert context["登记人物姓名"] == ["阿澄", "周叙"]
    assert context["本次审查章节"] == {"1": outline[0]}
    assert "周叙" in context["可引用的计划依据片段"]
    assert any(item["candidate"] == "周屿" for item in context["需核实的疑似姓名写法（候选，不代表错误）"])
    provider.chat.reset_mock()
    assert pipeline._review_chapter_consistency(
        provider, plan, outline, saved, lambda *_: None) == ([finding], 0)
    provider.chat.assert_not_called()


def test_chapter_consistency_review_does_not_keep_unverifiable_hits(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    provider = Mock()
    provider.chat.return_value = json.dumps({"findings": [{
        "chapter": 1, "related_chapter": None, "category": "character_name",
        "finding_type": "hard_conflict",
        "quote": "这句并不存在于章纲", "related_quote": "",
        "plan_reference": "阿澄", "reason": "未核实的问题", "suggestion": "复核。",
    }]}, ensure_ascii=False)
    saved = {}

    findings, unchecked = pipeline._review_chapter_consistency(
        provider, PLAN, ["第1章《旧船票》：阿澄来到渡口。"], saved, lambda *_: None)

    assert findings == []
    assert unchecked == 1
    assert saved["chapter_consistency_review"]["blocks"]["1"] is None
    assert "一致性审查必须引用当前窗口章纲中的原文" in saved["chapter_consistency_review"]["errors"]["1"]


def test_chapter_consistency_discards_model_claims_that_explicitly_say_no_conflict(monkeypatch):
    from unittest.mock import Mock

    provider = Mock()
    provider.chat.return_value = json.dumps({"findings": [{
        "chapter": 1, "related_chapter": None, "category": "character_name",
        "finding_type": "needs_author_context",
        "quote": "阿澄在渡口遇见周屿", "related_quote": "",
        "plan_reference": "阿澄", "reason": "登记名与章纲写法一致，未发现姓名冲突。",
        "suggestion": "无需修改。",
    }]}, ensure_ascii=False)
    monkeypatch.setattr(
        pipeline, "model_json",
        lambda _provider, _system, _user, parse, **_kwargs: (parse(provider.chat.return_value), []),
    )

    findings, unchecked = pipeline._review_chapter_consistency(
        provider, PLAN, ["第1章《旧船票》：阿澄在渡口遇见周屿。"], {}, lambda *_: None)

    assert findings == []
    assert unchecked == 0


def test_routed_review_resumes_failed_basis_then_keeps_rejected_hits_as_advice(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    plan = _long_callback_plan()
    plan["threads"] = plan["threads"][:1]  # routing also works for a single thread
    hits = [_broad_hit(9), _broad_hit(10), _broad_hit(10), _broad_hit(11, quote="原章没有这句引文")]
    outline = ["阿澄看到姐姐把船票寄出"] * 27
    invalid = dict(hits[1], basis_chapter=18, basis_quote="其他故事里的计划句子")
    provider = Mock()
    provider.chat.return_value = json.dumps({"findings": [invalid]})
    artifacts = {}
    snapshots = []

    def checkpoint(_stage, state):
        snapshots.append(json.loads(json.dumps(state)))

    findings, unchecked = pipeline._review_thread_boundaries(
        provider, plan, outline, [], artifacts, checkpoint, broad_findings=hits)
    assert findings == [] and unchecked == 1
    assert provider.chat.call_count == 3  # same bucket is retried as one unit
    assert snapshots[-1]["blueprint_boundary_review"]["routed_windows"] == {"1/6": None}
    broad = hits[:2]
    assert pipeline._partition_repairs(plan, broad, findings) == ([], broad)

    provider.reset_mock()
    provider.chat.return_value = '{"findings":[]}'
    artifacts = snapshots[-1]
    findings, unchecked = pipeline._review_thread_boundaries(
        provider, plan, outline, [], artifacts, checkpoint, broad_findings=hits)
    assert findings == [] and unchecked == 0  # disagreement has no resumable failure
    assert provider.chat.call_count == 1
    assert pipeline._partition_repairs(plan, broad, findings) == ([], broad)

    provider.reset_mock()
    later_hits = hits + [_broad_hit(8)]  # an additional broad result in the audited bucket
    assert pipeline._review_thread_boundaries(
        provider, plan, outline, [], snapshots[-1], checkpoint, broad_findings=later_hits) == ([], 0)
    provider.chat.assert_not_called()


def test_failed_boundary_window_persists_reason_and_resume_reports_and_clears_it(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    plan = _long_callback_plan()
    plan["threads"] = plan["threads"][:1]
    hits = [_broad_hit(9), _broad_hit(10)]
    outline = ["阿澄看到姐姐把船票寄出"] * 27
    invalid = dict(_broad_hit(10), basis_chapter=18, basis_quote="其他故事里的计划句子")
    provider = Mock()
    provider.chat.return_value = json.dumps({"findings": [invalid]}, ensure_ascii=False)
    artifacts = {}
    noop = lambda *_: None

    findings, unchecked = pipeline._review_thread_boundaries(
        provider, plan, outline, [], artifacts, noop, broad_findings=hits)

    assert findings == [] and unchecked == 1
    assert provider.chat.call_count == 3
    saved = artifacts["blueprint_boundary_review"]
    assert saved["routed_windows"] == {"1/6": None}
    error = saved["errors"]["1/6"]
    assert error["attempts"] == 3
    assert "计划依据" in error["error"] or "逐字引用" in error["error"]
    assert "补充逐线核查伏笔 1" in error["phase"]
    pending = pipeline._unchecked_boundary_windows(artifacts)
    assert [item["key"] for item in pending] == ["1/6"]
    assert pending[0]["thread"] == 1 and pending[0]["window_start"] == 6
    assert pending[0]["error"] == error["error"]
    assert pending[0]["attempts"] == 3

    # Resume with the saved artifact: only the failed window is retried, and
    # a successful empty result clears the persisted error.
    provider.reset_mock()
    provider.chat.return_value = '{"findings":[]}'
    findings, unchecked = pipeline._review_thread_boundaries(
        provider, plan, outline, [], artifacts, noop, broad_findings=hits)
    assert findings == [] and unchecked == 0
    assert provider.chat.call_count == 1
    assert artifacts["blueprint_boundary_review"]["errors"] == {}
    assert pipeline._unchecked_boundary_windows(artifacts) == []


def test_evidence_quote_normalizes_whitespace_and_quote_style_but_not_paraphrase():
    text = "第2章《渡口》：阿澄说：“我昨晚看见姐姐把船票寄出。”"
    assert pipeline._evidence_quote_in_text("阿澄说：“我昨晚看见姐姐把船票寄出。”", text)
    assert pipeline._evidence_quote_in_text('阿澄说:"我昨晚看见姐姐把船票寄出"', text)
    assert not pipeline._evidence_quote_in_text("姐姐昨夜把船票寄出", text)
    assert not pipeline._evidence_quote_in_text("短句", text)


@pytest.mark.parametrize("chapter", [17, 25])
def test_routing_rechecks_unconfirmed_hit_even_when_a_primary_window_read_it(chapter):
    from unittest.mock import Mock

    plan = _long_callback_plan()
    outline = ["阿澄看到姐姐把船票寄出"] * 27
    provider = Mock()
    provider.chat.return_value = '{"findings":[]}'
    artifacts = {}
    pipeline._review_thread_boundaries(provider, plan, outline, [], artifacts, lambda *_: None)
    assert "routed_windows" not in artifacts["blueprint_boundary_review"]
    provider.reset_mock()
    assert pipeline._review_thread_boundaries(provider, plan, outline, [], artifacts, lambda *_: None,
                                               broad_findings=[_broad_hit(chapter)]) == ([], 0)
    assert provider.chat.call_count == 1
    data = json.loads(provider.chat.call_args.args[1])
    assert chapter in data["优先核查章"]
    assert ("18" if chapter == 17 else "26") in data["可引用的计划节点"]


def test_routing_does_not_repeat_a_hit_already_confirmed_with_exact_evidence():
    from unittest.mock import Mock

    plan = _long_callback_plan()
    hit = _broad_hit(25)
    confirmed = dict(hit, basis_chapter=26, basis_quote=plan["threads"][0]["answer"])
    outline = ["阿澄看到姐姐把船票寄出"] * 27

    def chat(_, user):
        data = json.loads(user)
        return json.dumps({"findings": [confirmed] if data["线号"] == 1 and "25" in data["待审章纲"] else []})

    provider = Mock(chat=Mock(side_effect=chat))
    artifacts = {}
    no_op = lambda *_: None
    first = pipeline._review_thread_boundaries(provider, plan, outline, [], artifacts, no_op)
    provider.chat.reset_mock()
    assert pipeline._review_thread_boundaries(
        provider, plan, outline, [], artifacts, no_op, broad_findings=[hit],
    ) == first
    provider.chat.assert_not_called()


def test_broad_data_cannot_supply_its_own_plan_evidence_for_repair():
    broad = [dict(_broad_hit(2), basis_chapter=6, basis_quote=PLAN["threads"][0]["answer"])]
    assert pipeline._partition_repairs(PLAN, broad, []) == ([], broad)


# ── upgrade2（T6.8）：`time` 阶段 + `time_review` ──────────────────────────
TIME_STRUCTURE = {
    "time_model": {
        "kind": "fixed_loop",
        "rules": [{"id": "r1", "kind": "reset", "text": "每次回到雨夜只留知识与记忆不留物件"}],
        "rewinds": [{
            "id": "w1", "name": "渡口回摆", "reach": "same_line_any",
            "cost": "忘掉一个人的名字", "precondition": "手里握着旧船票",
        }],
    },
    "loop_layers": [
        {"depth": 0, "span_start": 1, "span_end": 6, "rounds": 3,
         "entry": "trigger", "exit": "resolve", "carry": "knowledge",
         "reset": ["item"], "exclusive": ["渡口只在雨夜出现"]},
        {"depth": 1, "span_start": 2, "span_end": 6, "rounds": 2,
         "entry": "voluntary", "exit": "resolve", "carry": "memory",
         "reset": [], "exclusive": []},
    ],
    "time_events": [
        {"id": "t1", "chapter": 1, "layer": 0, "pass_no": 1,
         "time_label": "雨夜·第一轮", "kind": "loop_enter", "anchored": False,
         "failed_attempt": False, "cause": [], "effect": ["t2"]},
        {"id": "t2", "chapter": 6, "layer": 0, "pass_no": 3,
         "time_label": "黎明·第三轮", "kind": "anchor", "anchored": True,
         "failed_attempt": False, "cause": ["t1"], "effect": []},
    ],
    "trick_points": [
        {"id": "k1", "kind": "double_loop", "plant": 1, "reveal": 6,
         "fair_clues": ["褪色印章", "旧船票"], "reader_believed": "阿澄第一次来到渡口",
         "truth": "阿澄已经在同一天来过三次", "layer": 0},
    ],
}


def test_time_stage_artifact_is_merged_into_plan_and_not_rerun_on_resume(monkeypatch):
    from unittest.mock import Mock

    provider = Mock()
    provider.chat.side_effect = list(map(json.dumps, [
        *[{"findings": []} for _ in range(4)],
        {"answer": "保留骨架", "memo": "保留未决选项", "patch": {}},
        {"findings": []},
    ]))
    monkeypatch.setattr(pipeline, "_expand_chapters", lambda *_: ["待审蓝图"] * 6)
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))
    artifacts = {**_artifacts(), "time": copy.deepcopy(TIME_STRUCTURE)}
    result, saved = pipeline.run(provider, {"project": object()}, artifacts, lambda *_: None)

    plan = result["plan"]
    assert plan["time_model"]["kind"] == "fixed_loop"
    assert [layer["rounds"] for layer in plan["loop_layers"]] == [3, 2]
    assert [event["id"] for event in plan["time_events"]] == ["t1", "t2"]
    assert plan["trick_points"][0]["id"] == "k1"
    # 4 个审查（含 time_review）+ 1 次整合 + 1 次章纲审读；`time` 阶段因 artifact 已存在不再调用。
    assert provider.chat.call_count == 6
    assert all(not call.args[0].startswith(pipeline._TIME)
               for call in provider.chat.call_args_list)
    assert any(call.args[0].startswith(pipeline._REVIEWERS["time_review"])
               for call in provider.chat.call_args_list)
    assert "time_review" in saved and saved["time_review"] == {"findings": []}


def test_non_time_time_artifact_is_discarded_and_the_stage_reruns(monkeypatch):
    from unittest.mock import Mock

    provider = Mock()
    provider.chat.side_effect = list(map(json.dumps, [
        copy.deepcopy(TIME_STRUCTURE),
        {"answer": "保留骨架", "memo": "保留未决选项", "patch": {}},
        {"findings": []},
    ]))
    monkeypatch.setattr(pipeline, "_expand_chapters", lambda *_: ["待审蓝图"] * 6)
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))
    artifacts = {**_artifacts(), **_reviews(), "time": {"findings": []}}
    result, saved = pipeline.run(provider, {"project": object()}, artifacts, lambda *_: None)

    assert result["plan"]["time_model"]["kind"] == "fixed_loop"
    assert saved["time"]["loop_layers"][0]["depth"] == 0
    assert provider.chat.call_count == 3
    assert provider.chat.call_args_list[0].args[0].startswith(pipeline._TIME)
