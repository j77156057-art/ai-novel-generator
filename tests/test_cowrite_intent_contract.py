"""共创讨论边界、方案引用及多张写操作提案的独立契约测试。"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import creative_intent
from app.agents.pending_actions import collect_operation_cards, propose_invoke_generation
from app.db import Base
from app.models import AssistantMessage, Project
from app.routers import assistant as assistant_router


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def project(db):
    row = Project(title="共创契约", target_length=5000, mode="quick")
    db.add(row)
    db.commit()
    return row


@pytest.mark.parametrize("query", [
    "只讨论一下怎么修改第2段，先别动原文。",
    "这段别动，一个字都别改。",
    "先别写进文档，我们只是推演一下：如果主角这时反悔会怎样？",
    "假如设定改成双视角，你只讲影响，不要改稿。",
    "这一章先讨论几种可能，等你确认方向再写。",
    "先不生成，只分析第二个方案的问题。",
    "如何修改第2段？",
    "别动正文，我们就聊聊这个角色的动机到底立不立得住。",
    "这段我只想聊思路，一个字都别写进稿子里。",
    "先说说这段怎么改比较好，等我点头你再动笔。",
    "我在纠结要不要让配角退场，你先帮我分析利弊，别写。",
    "别给我生成正文，我只要看结构大纲。",
])
def test_discussion_does_not_authorize_story_write(query):
    assert creative_intent.discussion_only(query)
    assert propose_invoke_generation(
        project_id=1, query=query, has_segment=lambda _: True,
    ) is None


@pytest.mark.parametrize("query", [
    "顺着这版往下写，写到主角离开客栈为止。",
    "旧开头保留，删改一个字都不行，但可以在它后面接。",
    "续写的时候别提那个配角，他的名字先不用出现。",
    "不要走复仇线，按第二个方案继续写。",
    "把上一章的悬念接上，继续写。",
    "如果主角在这里失忆会怎样？想清楚了就接着往下写第十二章。",
    "接着写，但别煽情，不要内心独白，也别加新角色。",
    "只在我停住的那段后面追加，前面已经写好的一个字都不许改。",
    "往下写，但对话别超过三句，也别出现回忆杀。",
])
def test_content_restriction_does_not_veto_explicit_continuation(query):
    assert not creative_intent.discussion_only(query)


def _message(db, project_id, text, session="current", role="assistant", kind="plain"):
    row = AssistantMessage(
        project_id=project_id, role=role, kind=kind, text=text,
        payload={"chat_session_id": session},
    )
    db.add(row)
    db.commit()
    return row


def _generation_card():
    return {"kind": "invoke_generation", "body": {"action": "generate_next"}, "detail": {}}


def test_reference_extracts_selected_plan_from_long_previous_answer(db, project):
    plan = "第一个方案\n" + "前情讨论。" * 80 + "\n第二个方案\n主角保留铜镜，先去见师父。"
    _message(db, project.id, plan)
    query = "按第二个方案续写，不要揭晓铜镜来历。"
    instruction = creative_intent.execution_instruction(db, project.id, query, "current")
    assert query in instruction
    assert "主角保留铜镜，先去见师父" in instruction
    assert "第一个方案" not in instruction
    assert "前情讨论" not in instruction
    assert "其余备选与假设不生效" in instruction
    card = _generation_card()
    cards = assistant_router._prepare_creative_cards(db, project.id, query, "current", [card])
    assert cards[0]["body"]["instruction"] == instruction
    assert cards[0]["detail"]["instruction"] == instruction


def test_reference_skips_follow_up_reply_and_finds_numbered_plan(db, project):
    """作者追问后再选择方案，不能把最近的非方案答复当成来源。"""
    _message(
        db, project.id,
        "方案一：让主角留在客栈查镜面刻痕。\n方案二：连夜去找失主。",
    )
    _message(db, project.id, "这个选择的代价是会错过城门关闭时间。")
    instruction = creative_intent.execution_instruction(
        db, project.id, "按第二个方案续写，先写到城门口", "current",
    )
    assert "连夜去找失主" in instruction
    assert "查镜面刻痕" not in instruction
    assert "城门关闭时间" not in instruction


def test_reference_extracts_chinese_prefixed_option_headings(db, project):
    plan = (
        "方案一：林遥把信交给站长，通过广播寻找寄信人。\n"
        "方案二：林遥先核查值班表并请同事验证邮戳，暂不公开信件来源。"
    )
    _message(db, project.id, plan)
    instruction = creative_intent.execution_instruction(
        db, project.id, "按第二个方案续写第二章", "current",
    )
    assert "先核查值班表并请同事验证邮戳" in instruction
    assert "广播寻找寄信人" not in instruction


def test_unlabeled_choice_is_still_ambiguous_with_chinese_option_headings(db, project):
    _message(db, project.id, "方案一：主角北上。\n方案二：主角留在客栈。")
    with pytest.raises(creative_intent.UnresolvedCreativeReference):
        creative_intent.execution_instruction(
            db, project.id, "按刚才的方案续写", "current",
        )


def test_reference_reads_only_matching_project_session_role_and_kind(db, project):
    other = Project(title="别的项目", target_length=5000, mode="quick")
    db.add(other)
    db.commit()
    _message(db, project.id, "第一方案\n主角北上。\n第二个方案\n第二个保留铜镜。")
    _message(db, project.id, "其他会话方案不能混入", session="other")
    _message(db, other.id, "其他项目方案不能混入")
    _message(db, project.id, "用户原话不能当作上条方案", role="user")
    _message(db, project.id, "系统通知不能当作上条方案", kind="notice")
    instruction = creative_intent.execution_instruction(db, project.id, "按第二个方案续写", "current")
    assert "第二个保留铜镜" in instruction
    assert "不能混入" not in instruction
    assert "不能当作" not in instruction


def test_explicit_query_without_reference_does_not_require_history(db, project):
    query = "把上一章的悬念接上，继续写主角去见师父。"
    assert creative_intent.execution_instruction(db, project.id, query, "current") == query


@pytest.mark.parametrize("seed", [None, "其他会话方案"])
def test_missing_reference_fails_closed(db, project, seed):
    if seed:
        _message(db, project.id, seed, session="other")
    with pytest.raises(creative_intent.UnresolvedCreativeReference):
        creative_intent.execution_instruction(db, project.id, "按第二个方案续写", "current")
    cards = assistant_router._prepare_creative_cards(
        db, project.id, "按第二个方案续写", "current", [_generation_card()],
    )
    assert not any(c.get("kind") == "invoke_generation" for c in cards)


def test_oversized_reference_is_not_silently_truncated(db, project):
    _message(db, project.id, "方案讨论" * 3100)
    with pytest.raises(creative_intent.UnresolvedCreativeReference):
        creative_intent.execution_instruction(db, project.id, "按第二个方案续写", "current")
    cards = assistant_router._prepare_creative_cards(
        db, project.id, "按第二个方案续写", "current", [_generation_card()],
    )
    assert not any(c.get("kind") == "invoke_generation" for c in cards)


def test_discussion_final_card_filter_blocks_both_model_and_keyword_cards(db, project):
    cards = [_generation_card(), {"kind": "chapter_outline_put", "body": {}, "detail": {}}]
    assert assistant_router._prepare_creative_cards(
        db, project.id, "只讨论怎么改第2章，先别写入", "current", cards,
    ) == []


def test_duplicate_running_assistant_request_is_rejected(db, project):
    from fastapi import HTTPException
    from app.models import AgentRun

    db.add(AgentRun(
        project_id=project.id, role="assistant", status="running",
        request_hash="d" * 64,
    ))
    db.commit()
    with pytest.raises(HTTPException) as error:
        assistant_router._reject_duplicate_running_request(db, project.id, "d" * 64)
    assert error.value.status_code == 409


class _Provider:
    def __init__(self, script):
        self.script = iter(script)

    def complete_message(self, messages, **kwargs):
        return next(self.script)


def _call(name, chapter, seq):
    return {"content": "", "tool_calls": [{
        "id": f"call-{seq}", "type": "function", "function": {
            "name": name, "arguments": json.dumps({"chapter": chapter}),
        },
    }], "model": "scripted", "finish_reason": "tool_calls"}


def _loop(monkeypatch, db, project, query, script, invoked):
    from app.agents import registry, subagent_history

    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider", lambda: _Provider(script))
    monkeypatch.setattr(assistant_router, "_qa_gate_block", lambda *_: "")
    monkeypatch.setattr(registry, "describe_tools", lambda **_: [
        {"type": "function", "function": {"name": name, "parameters": {}}}
        for name in ["propose_operation", "read_chapter_outline"]
    ])
    monkeypatch.setattr(subagent_history, "record_invocation", lambda *_, **__: None)

    def invoke(name, session, **kwargs):
        invoked.append((name, kwargs))
        chapter = kwargs["chapter"]
        if name == "read_chapter_outline":
            return {"chapter": chapter, "entry": "只读章纲"}
        return {"ok": True, "pending_action": {
            "kind": "chapter_outline_put", "title": f"修改第{chapter}章章纲",
            "body": {"project_id": project.id, "chapter": chapter},
            "detail": {"chapter": chapter},
        }}

    monkeypatch.setattr(assistant_router, "invoke_tool", invoke)
    events = list(assistant_router._qa_answer_with_tools_iter(
        db=db, project=project, run_id=1, query=query, action_block="", trace_ctx={},
        gather_only=True,
    ))
    return next(payload for kind, payload in reversed(events) if kind == "result")


def test_two_same_name_proposals_remain_two_cards(monkeypatch, db, project):
    invoked = []
    result = _loop(monkeypatch, db, project, "修改第1和第2章章纲", [
        _call("propose_operation", 1, 1), _call("propose_operation", 2, 2),
        {"content": "", "tool_calls": [], "model": "scripted"},
    ], invoked)
    assert len(invoked) == 2
    assert all(entry["status"] == "ok" for entry in result["tool_trace"])
    cards = collect_operation_cards(result["tool_results"], project.id)
    assert [card["body"]["chapter"] for card in cards] == [1, 2]


def test_discussion_blocks_proposal_tools_but_allows_reads(monkeypatch, db, project):
    invoked = []
    result = _loop(monkeypatch, db, project, "只讨论怎么修改章纲，不要写入", [
        _call("propose_operation", 1, 1), _call("read_chapter_outline", 1, 2),
        {"content": "", "tool_calls": [], "model": "scripted"},
    ], invoked)
    assert [name for name, _ in invoked] == ["read_chapter_outline"]
    assert [entry["status"] for entry in result["tool_trace"]] == ["denied", "ok"]
    assert collect_operation_cards(result["tool_results"], project.id) == []


@pytest.mark.parametrize("body_name", ["GenerateBody", "RegenerateBody"])
def test_generation_request_accepts_bounded_instruction(body_name):
    from pydantic import ValidationError
    from app.routers import generation

    body_type = getattr(generation, body_name)
    required = {"project_id": 1}
    if body_name == "RegenerateBody":
        required["segment_no"] = 2
    assert body_type(**required).instruction is None
    instruction = "按第二个方案写，保留主角与师父的争执。"
    assert body_type(**required, instruction=instruction).instruction == instruction
    assert body_type(**required, instruction="字" * 16000).instruction == "字" * 16000
    with pytest.raises(ValidationError):
        body_type(**required, instruction="字" * 16001)


@pytest.mark.parametrize("short", [False, True])
def test_assistant_chapter_helper_passes_instruction_for_all_work_types(monkeypatch, short):
    from types import SimpleNamespace
    from app.generation import engine
    from app.routers import assistant_generation

    calls = []
    monkeypatch.setattr(engine, "is_short_project", lambda _: short)
    monkeypatch.setattr(assistant_generation.chapter_labels, "resolve", lambda *_: {"label": "3"})
    monkeypatch.setattr(assistant_generation, "generate_next_segment", lambda *args, **kwargs: (
        calls.append((args, kwargs)) or {"segment_no": 3}
    ))
    instruction = "只采用第二个方案，写到离开客栈。"
    result = assistant_generation._generate_next_with_chapter(
        object(), SimpleNamespace(), 1800, "雨夜开场", instruction,
    )
    assert result["segment_no"] == 3
    assert calls[0][1]["instruction"] == instruction
    assert calls[0][1]["max_chars"] == 1800
    if not short:
        assert calls[0][1]["chapter_range"] == "3"
        assert calls[0][1]["chapter_opening"] == "雨夜开场"
    else:
        assert "chapter_range" not in calls[0][1]


@pytest.mark.parametrize("short", [False, True])
@pytest.mark.parametrize("stream", [False, True])
def test_continuation_wrapper_preserves_instruction_in_every_part(monkeypatch, short, stream):
    from types import SimpleNamespace
    from app.generation import engine

    instruction = "采用第二个方案。保留铜镜，不提前揭晓师父身份。"
    calls = []
    monkeypatch.setattr(engine, "is_short_project", lambda _: short)
    monkeypatch.setattr(engine, "short_part_sizes", lambda _: [1000, 1200, 800])

    def once(*args, **kwargs):
        calls.append((args, kwargs))
        return {"segment_no": len(calls), "text": f"正文{len(calls)}", "warnings": []}

    def once_stream(*args, **kwargs):
        calls.append((args, kwargs))
        yield {"type": "chunk", "text": "正文"}
        yield {"type": "done", "segment_no": len(calls), "chars": 2}

    project = SimpleNamespace(generation_length=1000)
    if stream:
        monkeypatch.setattr(engine, "_generate_next_segment_stream_once", once_stream)
        events = list(engine.generate_next_segment_stream(None, project, instruction=instruction))
        assert len([e for e in events if e["type"] == "done"]) == 1
    else:
        monkeypatch.setattr(engine, "_generate_next_segment_once", once)
        result = engine.generate_next_segment(None, project, instruction=instruction)
        assert result["segment_no"] == (3 if short else 1)
    assert len(calls) == (3 if short else 1)
    assert all(kwargs["instruction"] == instruction for _, kwargs in calls)
    if short:
        assert [kwargs["short_part"] for _, kwargs in calls] == [(1, 3), (2, 3), (3, 3)]


@pytest.mark.parametrize("stream", [False, True])
def test_continuation_once_passes_instruction_to_shared_prompt_preparation(monkeypatch, stream):
    from app.generation import engine

    calls = []

    class StopAfterPreparation(Exception):
        pass

    def prepare(*args, **kwargs):
        calls.append(kwargs)
        raise StopAfterPreparation

    monkeypatch.setattr(engine, "_prepare_generation", prepare)
    instruction = "保留开放式结尾，不揭晓真凶。"
    with pytest.raises(StopAfterPreparation):
        if stream:
            list(engine._generate_next_segment_stream_once(None, None, instruction=instruction))
        else:
            engine._generate_next_segment_once(None, None, instruction=instruction)
    assert calls[0]["instruction"] == instruction


@pytest.mark.parametrize("empty", [None, "", " \n "])
def test_empty_continuation_instruction_keeps_prompt_bytes(empty):
    from app.generation.prompts import build_user_prompt

    args = (["主角在客栈发现铜镜。"], [], ["第二章，去见师父。"], 2000)
    original = build_user_prompt(*args)
    with_empty = build_user_prompt(*args, continuation_instruction=empty)
    assert with_empty.encode("utf-8") == original.encode("utf-8")


def test_confirmed_continuation_instruction_is_distinct_from_rewrite_and_before_output():
    from app.generation.prompts import build_user_prompt

    instruction = "按第二个方案续写，写到主角离开客栈为止，禁止揭晓铜镜来历。"
    prompt = build_user_prompt(
        ["主角捡到铜镜。"], [], ["去见师父。"], 2000,
        continuation_instruction=instruction,
    )
    assert prompt.count(instruction) == 1
    assert "本次续写要求" in prompt
    assert "本次重写要求" not in prompt
    assert prompt.index(instruction) < prompt.index("—— 现在直接输出正文")


@pytest.mark.parametrize("work_type", ["serial", "short"])
def test_shared_preparation_delivers_instruction_to_real_prompt(db, project, work_type):
    from app.generation import engine

    class NoModel:
        def chat(self, *args, **kwargs):
            raise AssertionError("提示词装配不应调用真实模型")

    project.work_type = work_type
    project.reference_novel_ids = []
    db.commit()
    instruction = "第二个方案已经确认。保留铜镜，写到客栈外的雨停。"
    prep = engine._prepare_generation(db, project, provider=NoModel(), instruction=instruction)
    assert instruction in prep.user
    assert "本次续写要求" in prep.user
    assert "本次重写要求" not in prep.user


def test_reference_requires_disambiguation_and_extractable_option(db, project):
    _message(db, project.id, "第一个方案：主角北上。\n第二个方案：主角留在客栈。")
    with pytest.raises(creative_intent.UnresolvedCreativeReference):
        creative_intent.execution_instruction(db, project.id, "按刚才的方案续写", "current")
    instruction = creative_intent.execution_instruction(
        db, project.id, "按第二个方案续写", "current",
    )
    assert "主角留在客栈" in instruction
    assert "主角北上" not in instruction


def test_never_resolve_against_an_older_set_of_options(db, project):
    _message(db, project.id, "方向A：北上。\n方向B：南下。\n方向C：登山。")
    _message(db, project.id, "方向A：渡河。\n方向B：等雨停。")
    instruction = creative_intent.execution_instruction(db, project.id, "按方向B续写", "current")
    assert "等雨停" in instruction and "南下" not in instruction and "渡河" not in instruction
    for query in ("按方向C续写", "按方向A和方向B续写", "选A或B续写", "按刚才的方向续写"):
        with pytest.raises(creative_intent.UnresolvedCreativeReference):
            creative_intent.execution_instruction(db, project.id, query, "current")


def test_reference_rejects_inline_unlabeled_option(db, project):
    _message(db, project.id, "可以北上，也可以留在客栈。")
    with pytest.raises(creative_intent.UnresolvedCreativeReference):
        creative_intent.execution_instruction(db, project.id, "按第二个方案续写", "current")


def test_save_creative_agreement_is_confirmation_card_only(db, project):
    from app.agents.creative_intent import creative_decision_card

    content = "主角不能提前获知铜镜来历，除非作者另行确认。"
    card = creative_decision_card(project.id, "保存创作约定：" + content)
    quoted = creative_decision_card(project.id, f"把“{content}”这条记进创作约定里。")
    assert quoted is not None and quoted["body"]["fields"]["约定内容"] == content
    assert card is not None
    prepared = assistant_router._prepare_creative_cards(
        db, project.id, "保存创作约定：" + content,
        "current", [_generation_card()],
    )
    assert len(prepared) == 1 and prepared[0]["kind"] == "story_card_add"
    assert prepared[0]["body"]["fields"]["约定内容"] == content
    assert card["kind"] == "story_card_add"
    assert card["body"]["fields"]["约定内容"] == content
    assert card["detail"]["生效范围"].startswith("本项目")
    assert creative_decision_card(project.id, "只讨论创作约定：" + content) is None
    assert creative_intent.requests_creative_agreement(
        "把刚才敲定的三条设定存成创作约定，下次自动带上。"
    )
    notices = []
    assert assistant_router._prepare_creative_cards(
        db, project.id,
        "把刚才敲定的三条设定存成创作约定，下次自动带上。",
        "current", [_generation_card()], notices,
    ) == []
    assert notices and "约定原文" in notices[0]
    with pytest.raises(creative_intent.UnresolvedCreativeReference):
        creative_decision_card(project.id, "保存创作约定：" + "太长" * 600)


def test_selected_middle_plan_stops_at_next_option(db, project):
    _message(db, project.id, "**方案A**：坐船\n**方案B**：等雨停\n保留铜镜\n**方案C**：登山")
    instruction = creative_intent.execution_instruction(db, project.id, "按方案B续写", "current")
    assert "保留铜镜" in instruction and "等雨停" in instruction
    assert "坐船" not in instruction and "登山" not in instruction
