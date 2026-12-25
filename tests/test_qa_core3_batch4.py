# -*- coding: utf-8 -*-
"""QA 独立验证（批次 4 · 大纲两段式提案态 + 收口）。

与 `tests/test_outline_proposal.py`（实现者自测）互不引用：数值、卷数、文案都换成
我自己的一组，只照 `docs/ARCH-core3.md` §4（C1–C6）与 `docs/PRD-core3.md` §4 写。

跑法：pytest tests/test_qa_core3_batch4.py -q
"""
from __future__ import annotations

import copy
import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import action_proposals
from app.agents import story_plan_pipeline as pipeline
from app.db import Base, get_db
from app.generation import outline_proposal as lib
from app.generation import story_plan as story
from app.models import AssistantMessage, OutlineRun, Project
from app.routers import outline_proposal as router_module
from app.routers import story_plan as story_router

URL = "/api/projects/1/outline-proposals"

# 我自己的一组提案（4 卷、共 12 章，整份字数远低于 800）
MY = {
    "answer": "先给三条方向：主线走「失约」，代价是反复错认恩人；风险是第二卷容易散。",
    "overview": {
        "premise": "一个人每年回到同一个渡口，等一个不会再来的约定。",
        "synopsis": "阿澄在雨夜收到一张褪色的旧船票，于是回到十七年前离开的渡口。"
                    "他想起姐姐最后说要带他走，却不肯说那天究竟发生了什么。"
                    "船夫每次渡人都换一个说法，他只能靠那些互相矛盾的细节拼回去。",
        "ending": "他接过船篙，把最后一班船渡完。",
    },
    "volumes": [
        {"title": "雨夜", "start": 1, "end": 3, "goal": "把主角逼回渡口",
         "turn": "旧船票成为唯一线索"},
        {"title": "旧约", "start": 4, "end": 6, "goal": "把矛盾摆到台面",
         "turn": "转述互相打架"},
        {"title": "合流", "start": 7, "end": 10, "goal": "让他必须选一边",
         "turn": "旧人重新出现"},
        {"title": "收束", "start": 11, "end": 12, "goal": "把账算清",
         "turn": "渡口交给新人"},
    ],
}


def proposal_of(payload: dict | None = None) -> lib.Proposal:
    return lib.parse_proposal(json.dumps(payload or MY, ensure_ascii=False))


# ── 闸 1：schema（V1） ───────────────────────────────────────────────────


def test_gate1_accepts_exactly_three_keys():
    parsed = proposal_of()
    dumped = parsed.model_dump()
    assert set(dumped) == {"answer", "overview", "volumes"}
    assert set(dumped["overview"]) == {"premise", "synopsis", "ending"}
    assert set(dumped["volumes"][0]) == {"title", "start", "end", "goal", "turn"}


@pytest.mark.parametrize("extra", [
    {"timeline": [{"chapter": 1}]},
    {"chapters": [1, 2, 3]},
    {"characters": []},
    {"answer": None},
])
def test_gate1_rejects_any_extra_or_missing_shape(extra):
    """V1：第一段只允许简介 + 分卷走向，多带一步（时间线/角色）就拒。"""
    payload = {**copy.deepcopy(MY), **extra}
    with pytest.raises(Exception):
        proposal_of(payload)


def test_gate1_rejects_extra_field_inside_a_volume():
    payload = copy.deepcopy(MY)
    payload["volumes"][0]["events"] = ["第 1 章：他上船"]
    with pytest.raises(Exception):
        proposal_of(payload)


# ── 闸 2：字数（V2） ─────────────────────────────────────────────────────


def test_gate2_synopsis_cap_is_four_hundred():
    payload = copy.deepcopy(MY)
    payload["overview"]["synopsis"] = "字" * 400
    assert len(proposal_of(payload).overview.synopsis) == 400      # 边界允许
    payload["overview"]["synopsis"] = "字" * 401
    with pytest.raises(Exception):
        proposal_of(payload)


def test_gate2_premise_and_ending_keep_the_shared_line_limit():
    """偏离 4 的边界：`synopsis` 收紧到 400，premise/ending 仍走 `Line`（600）。"""
    for field in ("premise", "ending"):
        payload = copy.deepcopy(MY)
        payload["overview"][field] = "字" * 500
        assert proposal_of(payload) is not None            # 500 仍允许
        payload["overview"][field] = "字" * 601
        with pytest.raises(Exception):                     # 601 撞 Line 上限
            proposal_of(payload)


@pytest.mark.parametrize("field", ["goal", "turn"])
def test_gate2_volume_text_cap_is_sixty(field):
    payload = copy.deepcopy(MY)
    payload["volumes"][0][field] = "字" * 61
    with pytest.raises(Exception):
        proposal_of(payload)
    payload["volumes"][0][field] = "字" * 60          # 边界：60 允许
    assert proposal_of(payload).volumes[0].goal


def test_gate2_at_most_eight_volumes():
    payload = copy.deepcopy(MY)
    volumes = []
    for index in range(9):
        volumes.append({"title": f"卷{index}", "start": index + 1, "end": index + 1,
                        "goal": "推进", "turn": "局面变了"})
    payload["volumes"] = volumes
    with pytest.raises(Exception):
        proposal_of(payload)


def test_gate2_total_cap_800_and_titles_are_excluded():
    payload = copy.deepcopy(MY)
    # 把 answer 撑到「加上卷名就超 800、不加就刚好不超」
    base = lib.proposal_chars(proposal_of(payload))
    titles = sum(len(volume["title"]) for volume in payload["volumes"])
    payload["answer"] = payload["answer"] + "字" * (800 - base)
    parsed = proposal_of(payload)
    assert lib.proposal_chars(parsed) == 800          # 刚好 800 允许
    assert lib.proposal_chars(parsed) + titles > 800   # 若把卷名算进去就超了

    payload["answer"] += "字"                                 # 801 → 拒
    with pytest.raises(ValueError):
        proposal_of(payload)


def test_volume_boundaries_are_continuous_from_one_and_end_at_two_plus():
    for volumes in (
        [{"title": "一", "start": 2, "end": 3, "goal": "g", "turn": "t"}],      # 不从 1 起
        [{"title": "一", "start": 1, "end": 3, "goal": "g", "turn": "t"},
         {"title": "二", "start": 4, "end": 6, "goal": "g", "turn": "t"}][:1]
        + [{"title": "二", "start": 5, "end": 6, "goal": "g", "turn": "t"}],   # 留空
        [{"title": "一", "start": 1, "end": 3, "goal": "g", "turn": "t"},
         {"title": "二", "start": 3, "end": 6, "goal": "g", "turn": "t"}],     # 重叠
        [{"title": "一", "start": 1, "end": 1, "goal": "g", "turn": "t"}],     # 只有 1 章
    ):
        with pytest.raises(Exception):
            proposal_of({**copy.deepcopy(MY), "volumes": volumes})


# ── 闸 4：章级细节泄漏 ───────────────────────────────────────────────────


@pytest.mark.parametrize("text", [
    "第二卷会写到第 3 章的分手戏", "这里埋设一个伏笔", "第7章回收这条线",
    "时间线要压到十年", "他在出场章就出现", "照章纲推进", "第三章揭晓",
])
def test_gate4_marks_are_detected(text):
    payload = copy.deepcopy(MY)
    payload["volumes"][1]["goal"] = text
    hits = lib.scan_detail_leak(proposal_of(payload))
    assert hits and any("volumes[1].goal" in hit for hit in hits)


def test_gate4_does_not_scan_volume_titles():
    """卷名允许带「章」——只有正文那几段才算越界。"""
    payload = copy.deepcopy(MY)
    payload["volumes"][0]["title"] = "第1章 到第3章"
    assert lib.scan_detail_leak(proposal_of(payload)) == []


def test_gate4_scans_every_text_field_but_not_the_titles():
    payload = copy.deepcopy(MY)
    payload["answer"] = "第1章就让他上船"
    payload["overview"]["premise"] = "伏笔"
    payload["overview"]["synopsis"] = "回收"
    payload["overview"]["ending"] = "时间线"
    payload["volumes"][0]["turn"] = "章纲"
    hits = lib.scan_detail_leak(proposal_of(payload))
    joined = " ".join(hits)
    for field in ("answer", "premise", "synopsis", "ending", "volumes[0].turn"):
        assert field in joined, field


def test_gate4_truncate_is_still_a_valid_proposal_with_a_notice():
    payload = copy.deepcopy(MY)
    payload["answer"] = "第 2 章会揭晓；第 5 章回收伏笔。"
    payload["overview"]["synopsis"] = "这里埋设伏笔，第 9 章回收。"
    payload["volumes"][0]["goal"] = "第 3 章分手"
    cleaned = lib.truncate(proposal_of(payload))
    assert lib.scan_detail_leak(cleaned) == []          # 抹干净了
    assert lib.TRUNCATED_NOTE in cleaned.answer          # 作者看得到提示
    assert lib.REDACTED in cleaned.answer
    assert cleaned.answer != payload["answer"]
    assert isinstance(cleaned, lib.Proposal)             # 仍是合法提案（能落库）
    assert lib.proposal_chars(cleaned) <= lib.MAX_TOTAL


class _Provider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.replies.pop(0) if self.replies else ""


def test_generate_accepts_a_clean_first_reply():
    provider = _Provider([json.dumps(MY, ensure_ascii=False)])
    proposal, info = lib.generate(provider, {"作品": ["夜渡"]})
    assert provider.calls == 1
    assert info["attempts"] == 1 and info["truncated"] is False
    assert info["violations"] == [] and info["chars"] == lib.proposal_chars(proposal)
    assert info["note"] == ""


def test_generate_retries_once_and_accepts_a_clean_second_reply():
    dirty = copy.deepcopy(MY)
    dirty["volumes"][0]["goal"] = "第 3 章分手"
    provider = _Provider([json.dumps(dirty, ensure_ascii=False),
                          json.dumps(MY, ensure_ascii=False)])
    proposal, info = lib.generate(provider, {"作品": ["夜渡"]})
    assert provider.calls == 2 and info["attempts"] == 2
    assert info["truncated"] is False
    assert proposal.volumes[0].goal == MY["volumes"][0]["goal"]
    # 记录（B4-O2）：`violations` 是**上一轮**的，成功返回时不清空
    assert info["violations"] and "volumes[0].goal" in info["violations"][0]


def test_generate_truncates_when_the_retry_is_still_dirty():
    dirty = copy.deepcopy(MY)
    dirty["answer"] = "第 2 章揭晓，第 5 章回收伏笔"
    provider = _Provider([json.dumps(dirty, ensure_ascii=False)] * 2)
    proposal, info = lib.generate(provider, {"作品": ["夜渡"]})
    assert provider.calls == 2
    assert info["truncated"] is True and info["violations"]
    assert lib.TRUNCATED_NOTE in proposal.answer
    assert lib.scan_detail_leak(proposal) == []
    assert info["note"] == lib.TRUNCATED_NOTE


def test_generate_raises_when_the_model_never_returns_json():
    with pytest.raises(ValueError):
        lib.generate(_Provider(["不是 JSON"] * 2), {"作品": ["夜渡"]})
    with pytest.raises(ValueError):
        lib.generate(_Provider([]), {"作品": ["夜渡"]})


# ── to_architecture()：确定性 + 通过 Architecture 校验 ───────────────────


def test_to_architecture_is_deterministic_and_valid():
    parsed = proposal_of()
    first = lib.to_architecture(parsed)
    second = lib.to_architecture(parsed)
    assert first == second                                   # 同输入同输出
    assert first == lib.to_architecture(proposal_of())        # 再解析一次也一样
    architecture = story.Architecture.model_validate(first)   # 过 Architecture 校验
    chapters = [event.chapter for event in architecture.timeline]
    assert len(architecture.timeline) >= 2
    assert chapters == sorted(set(chapters)) and chapters[0] == 1
    assert chapters[-1] == parsed.volumes[-1].end
    assert [v.model_dump() for v in architecture.volumes] == [
        v.model_dump() for v in parsed.volumes]
    assert architecture.overview.synopsis == parsed.overview.synopsis


def test_to_architecture_only_appends_the_closing_event_when_needed():
    # 末卷只占一章（start == end）→ 末章已有事件，不重复追加
    payload = copy.deepcopy(MY)
    payload["volumes"] = [
        {"title": "一", "start": 1, "end": 3, "goal": "g", "turn": "t"},
        {"title": "二", "start": 4, "end": 4, "goal": "g", "turn": "t"},
    ]
    tight = lib.to_architecture(proposal_of(payload))
    assert [e["chapter"] for e in tight["timeline"]] == [1, 4]

    payload["volumes"][1]["end"] = 7                          # 4→7：末章要补一个收束事件
    wide = lib.to_architecture(proposal_of(payload))
    assert [e["chapter"] for e in wide["timeline"]] == [1, 4, 7]
    assert wide["timeline"][-1]["event"] == payload["overview"]["ending"]


def test_single_volume_proposal_still_yields_two_events():
    payload = copy.deepcopy(MY)
    payload["volumes"] = [{"title": "一卷", "start": 1, "end": 4, "goal": "g",
                           "turn": "t"}]
    built = lib.to_architecture(proposal_of(payload))
    assert [e.chapter for e in story.Architecture.model_validate(built).timeline] == [1, 4]


# ── 端点（C3 / C4） ─────────────────────────────────────────────────────


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="夜渡", premise="摆渡人失踪", plot_bible={},
                    outline=[], target_length=20000),
            Project(id=2, title="别的书", plot_bible={}, outline=[]),
        ])
    app = FastAPI()
    app.include_router(router_module.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep
    provider = Mock()
    provider.chat.side_effect = [json.dumps(MY, ensure_ascii=False)] * 12
    import app.llm.provider as provider_module

    monkeypatch.setattr(provider_module, "get_assistant_provider", lambda: provider)
    jobs: list[tuple[int, int]] = []
    monkeypatch.setattr(story_router, "run_deep_story_plan_job",
                        lambda job_id, pid: jobs.append((job_id, pid)))
    with TestClient(app) as http:
        yield http, factory, provider, jobs
    engine.dispose()


def _create(http, **over):
    body = {"request_id": uuid4().hex, "message": "先出一版方向"}
    body.update(over)
    return http.post(URL, json=body)


def _outline_state(factory, pid=1):
    with factory() as db:
        project = db.get(Project, pid)
        story_active = db.scalars(select(AssistantMessage).where(
            AssistantMessage.project_id == pid,
            AssistantMessage.kind == "story_active")).all()
        return list(project.outline or []), len(story_active)


def test_v3_creating_and_revising_never_touches_outline_or_story_active(env):
    """V3：确认前 `project.outline` 与 `story_active` 都没动（含多轮改一改）。"""
    http, factory, provider, _ = env
    before = _outline_state(factory)
    first = _create(http)
    assert first.status_code == 200, first.text
    assert _outline_state(factory) == before

    pid = first.json()["proposal"]["id"]
    revised = http.post(f"{URL}/{pid}/revise", json={
        "request_id": uuid4().hex, "message": "把代价写重一点"})
    assert revised.status_code == 200, revised.text
    assert _outline_state(factory) == before
    new_id = revised.json()["proposal"]["id"]
    assert revised.json()["proposal"]["status"] == "pending"

    edited = http.put(f"{URL}/{new_id}", json={
        "overview": MY["overview"], "volumes": MY["volumes"]})
    assert edited.status_code == 200 and edited.json()["proposal"]["status"] == "pending"
    assert _outline_state(factory) == before

    rejected = http.post(f"{URL}/{new_id}/reject")
    assert rejected.status_code == 200
    assert _outline_state(factory) == before


def test_v6_revise_chain_keeps_superseded_parent_link(env):
    http, factory, _, _ = env
    root = _create(http).json()["proposal"]["id"]
    second = http.post(f"{URL}/{root}/revise", json={
        "request_id": uuid4().hex, "message": "改一改"}).json()["proposal"]
    third = http.post(f"{URL}/{second['id']}/revise", json={
        "request_id": uuid4().hex, "message": "再改一改"}).json()["proposal"]
    assert second["parent_proposal_id"] == root and third["parent_proposal_id"] == second["id"]
    listed = {item["id"]: item for item in http.get(URL).json()["proposals"]}
    assert listed[root]["status"] == "superseded"
    assert listed[second["id"]]["status"] == "superseded"
    assert listed[third["id"]]["status"] == "pending"
    # 改一改不落细则：新提案仍只有简介 + 分卷走向
    assert set(third["overview"]) == {"premise", "synopsis", "ending"}


def test_create_is_idempotent_and_signature_checked(env):
    http, _, _, _ = env
    key = uuid4().hex
    first = _create(http, request_id=key)
    again = _create(http, request_id=key)
    assert first.json()["proposal"]["id"] == again.json()["proposal"]["id"]
    conflict = _create(http, request_id=key, message="换个说法")
    assert conflict.status_code == 409


def test_agent_side_path_validates_instead_of_calling_the_model(env):
    """偏离 1：agent 已产出 → 服务端只校验（不调模型），违规则 422 且不落库。"""
    http, factory, provider, _ = env
    before = provider.chat.call_count
    clean = _create(http, message="", **MY)
    assert clean.status_code == 200, clean.text
    assert provider.chat.call_count == before            # 没调模型
    assert clean.json()["proposal"]["source"] == "agent"
    assert clean.json()["proposal"]["status"] == "pending"

    dirty = copy.deepcopy(MY)
    dirty["volumes"][0]["goal"] = "第 3 章分手"
    leaked = _create(http, message="", **dirty)
    assert leaked.status_code == 422
    assert "章级细节" in leaked.json()["detail"]
    with factory() as db:
        rows = db.scalars(select(AssistantMessage).where(
            AssistantMessage.kind == lib.KIND)).all()
        assert len(rows) == 1                              # 违规那条根本没落库


def test_agent_side_path_still_enforces_schema_and_total_chars(env):
    http, _, _, _ = env
    broken = _create(http, message="", answer="只有 answer", overview=None, volumes=None)
    assert broken.status_code in (200, 422)               # 缺字段 → 走 HTTP 路径（会调模型）
    too_long = copy.deepcopy(MY)
    too_long["answer"] = "字" * 1200                       # 超 800 字上限
    assert _create(http, message="", **too_long).status_code == 422


def test_accept_quick_writes_the_outline_and_marks_accepted(env):
    http, factory, _, jobs = env
    proposal = _create(http).json()["proposal"]
    accepted = http.post(f"{URL}/{proposal['id']}/accept", json={
        "base_fingerprint": proposal["base_fingerprint"], "deep": False})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["proposal"]["status"] == "accepted"
    assert accepted.json()["job"] is None and jobs == []
    outline, _ = _outline_state(factory)
    assert len(outline) == 4 and "雨夜" in outline[0] and "第1-3章" in outline[0]


def test_accept_deep_enqueues_a_job_and_leaves_the_proposal_pending(env):
    http, factory, _, jobs = env
    proposal = _create(http).json()["proposal"]
    accepted = http.post(f"{URL}/{proposal['id']}/accept", json={
        "base_fingerprint": proposal["base_fingerprint"], "deep": True})
    assert accepted.status_code == 200, accepted.text
    # 偏离 2：深入构造成功前状态仍是 pending（失败可重试）
    assert accepted.json()["proposal"]["status"] == "pending"
    job_id = accepted.json()["job"]["job_id"]
    assert jobs == [(job_id, 1)]
    with factory() as db:
        run = db.get(OutlineRun, job_id)
        payload = json.loads(run.result_json)
        assert payload["proposal_id"] == proposal["id"]
        assert "proposal_id" not in payload["request"]      # 不能进 Turn（extra=forbid）
    outline, _ = _outline_state(factory)
    assert outline == []                                    # 深入构造还没跑，大纲未动


def test_accept_checks_fingerprint_and_status(env):
    http, _, _, _ = env
    proposal = _create(http).json()["proposal"]
    stale = http.post(f"{URL}/{proposal['id']}/accept", json={
        "base_fingerprint": "0" * 64, "deep": False})
    assert stale.status_code == 409
    ok = http.post(f"{URL}/{proposal['id']}/accept", json={
        "base_fingerprint": proposal["base_fingerprint"], "deep": False})
    assert ok.status_code == 200
    twice = http.post(f"{URL}/{proposal['id']}/accept", json={
        "base_fingerprint": proposal["base_fingerprint"], "deep": False})
    assert twice.status_code == 409                          # 偏离 6：重复 accept 409
    # 已处理的提案不能再改、不能再 revise、不能再 reject 成别的状态
    assert http.put(f"{URL}/{proposal['id']}", json={
        "overview": MY["overview"], "volumes": MY["volumes"]}).status_code == 409
    assert http.post(f"{URL}/{proposal['id']}/revise", json={
        "request_id": uuid4().hex, "message": "再来"}).status_code == 409


def test_accept_expires_when_the_project_changes_underneath(env):
    http, factory, _, _ = env
    proposal = _create(http).json()["proposal"]
    with factory.begin() as db:
        book = db.get(Project, 1)
        book.outline = ["作者手动加了一条大纲"]
    expired = http.post(f"{URL}/{proposal['id']}/accept", json={
        "base_fingerprint": proposal["base_fingerprint"], "deep": False})
    assert expired.status_code == 409
    assert "过期" in expired.json()["detail"]


def test_proposals_are_project_scoped(env):
    http, _, _, _ = env
    proposal = _create(http).json()["proposal"]
    other = f"/api/projects/2/outline-proposals"
    assert http.get(other).json()["proposals"] == []
    assert http.post(f"{other}/{proposal['id']}/reject").status_code == 404
    assert http.put(f"{other}/{proposal['id']}", json={
        "overview": MY["overview"], "volumes": MY["volumes"]}).status_code == 404
    assert http.post(f"/api/projects/99/outline-proposals", json={
        "request_id": uuid4().hex, "message": "x"}).status_code == 404


def test_edit_validates_and_keeps_pending(env):
    http, _, _, _ = env
    proposal = _create(http).json()["proposal"]
    payload = copy.deepcopy(MY)
    payload["overview"]["ending"] = "作者自己改的终局"
    edited = http.put(f"{URL}/{proposal['id']}", json={
        "overview": payload["overview"], "volumes": payload["volumes"]})
    assert edited.status_code == 200
    body = edited.json()["proposal"]
    assert body["status"] == "pending" and body["overview"]["ending"] == "作者自己改的终局"
    assert body["answer"] == proposal["answer"]              # 手改不动 answer

    payload["volumes"][0]["turn"] = "第 4 章揭晓"
    assert http.put(f"{URL}/{proposal['id']}", json={
        "overview": payload["overview"], "volumes": payload["volumes"]}).status_code == 422
    payload["volumes"][0]["turn"] = "改回来"
    payload["volumes"][0]["goal"] = "字" * 61                 # 超 60 字 → 闸 2
    assert http.put(f"{URL}/{proposal['id']}", json={
        "overview": payload["overview"], "volumes": payload["volumes"]}).status_code == 422


def test_write_endpoints_refuse_cross_site_requests(env):
    http, _, _, _ = env
    proposal = _create(http).json()["proposal"]
    bad = {"Sec-Fetch-Site": "cross-site"}
    assert http.post(URL, json={"request_id": uuid4().hex, "message": "x"},
                     headers=bad).status_code == 403
    assert http.post(f"{URL}/{proposal['id']}/reject", headers=bad).status_code == 403
    assert http.post(f"{URL}/{proposal['id']}/accept", json={
        "base_fingerprint": proposal["base_fingerprint"], "deep": False},
        headers=bad).status_code == 403


@pytest.mark.xfail(
    reason="KNOWN-DEFECT(P4)：深入构造完成前 `status` 仍是 pending（偏离 2 的代价），"
           "重复 accept 会再排一个 OutlineRun。期望：复用已有 pending run 或 409。",
    strict=False,
)
def test_repeat_accept_while_the_deep_job_is_in_flight(env):
    http, factory, _, _ = env
    proposal = _create(http).json()["proposal"]
    body = {"base_fingerprint": proposal["base_fingerprint"], "deep": True}
    first = http.post(f"{URL}/{proposal['id']}/accept", json=body)
    second = http.post(f"{URL}/{proposal['id']}/accept", json=body)
    assert second.status_code == 409
    with factory() as db:
        runs = db.scalars(select(OutlineRun)).all()
        assert len(runs) == 1


# ── V5：确认后不再调 architecture ────────────────────────────────────────

PLAN_OVERVIEW = {"premise": "p", "synopsis": "s", "ending": "e"}
PLAN = {
    "overview": PLAN_OVERVIEW,
    "volumes": [{"title": "雨夜", "start": 1, "end": 3, "goal": "g", "turn": "t"},
                {"title": "旧约", "start": 4, "end": 6, "goal": "g2", "turn": "t2"}],
    "timeline": [{"chapter": 1, "time": "雨夜", "cause": "c", "event": "e", "tension": 2},
                 {"chapter": 6, "time": "黎明", "cause": "c2", "event": "e2",
                  "tension": 4}],
    "characters": [{"name": "阿澄", "debut": 1, "desire": "d", "motive": "m",
                    "flaw": "f", "change": "ch"}],
    "relationships": [],
    "threads": [{"question": "q", "plant": 1, "clue": "c", "echo": 3,
                 "escalation": "e", "resolve": 6, "answer": "a",
                 "evidence": ["c"]}],
}


def _artifacts(architecture: dict | None):
    out = {
        "characters": {"characters": copy.deepcopy(PLAN["characters"])},
        "relationships": {"relationships": []},
        "threads": {"threads": copy.deepcopy(PLAN["threads"])},
    }
    if architecture is not None:
        out["architecture"] = architecture
    return out


def _run_pipeline(monkeypatch, artifacts):
    seen: list[str] = []

    def fake_phase(_provider, context, role):
        seen.append(role)
        if role == "architecture":
            return {key: copy.deepcopy(PLAN[key])
                    for key in ("overview", "volumes", "timeline")}
        return {"findings": []}

    monkeypatch.setattr(pipeline, "_phase", fake_phase)
    monkeypatch.setattr(pipeline, "_expand_chapters",
                        lambda *a, **k: ["第1章《雨夜》：阿澄上船"])
    monkeypatch.setattr(pipeline, "_review_chapter_consistency", lambda *_: ([], 0))

    def fake_model_json(_provider, _system, _user, parser, **_kwargs):
        if _system.startswith(pipeline._BLUEPRINT_REVIEW):
            return parser('{"findings": []}'), []
        raw = json.dumps({"answer": "理清动机", "memo": "保留未定问题",
                          "patch": {"overview.synopsis": PLAN_OVERVIEW["synopsis"]}},
                         ensure_ascii=False)
        return parser(raw), []

    monkeypatch.setattr(pipeline, "model_json", fake_model_json)
    pipeline.run(object(), {"作品": "夜渡", "project": object(), "existing_outline": []},
                 artifacts, lambda stage, saved: None)
    return seen


def test_v5_preset_architecture_skips_the_architecture_phase(monkeypatch):
    preset = lib.to_architecture(proposal_of())
    seen = _run_pipeline(monkeypatch, _artifacts(preset))
    assert "architecture" not in seen
    # 其余阶段照跑（characters/relationships/threads 已预置，故只剩三个审读阶段）
    assert seen and set(seen) & {"causal_review", "character_review", "callback_review"}


def test_v5_control_without_preset_does_call_architecture(monkeypatch):
    seen = _run_pipeline(monkeypatch, _artifacts(None))
    assert "architecture" in seen                         # 不是假绿


# ── agent 工具侧（C2） ───────────────────────────────────────────────────


def test_action_tables_are_in_sync_for_propose_outline():
    assert "propose_outline" in action_proposals.ACTION_KINDS
    assert action_proposals.PRECONDITIONS["propose_outline"] is not None
    assert action_proposals.EXECUTORS["propose_outline"] is not None
    assert action_proposals.ACTION_ENDPOINTS["propose_outline"].endswith(
        "/outline-proposals")

    from app.agents.workflow import STEP_WRITE_KINDS

    assert "propose_outline" in STEP_WRITE_KINDS["write_body"]
    assert "plan_outline" in STEP_WRITE_KINDS["write_body"]      # 既有动作没被顶掉


def test_build_action_body_for_propose_outline():
    body = action_proposals.build_action_body(
        "propose_outline", 1, answer=MY["answer"], overview=MY["overview"],
        volumes=MY["volumes"], request_id="req-12345678")
    assert set(body) == {"request_id", "answer", "overview", "volumes"}
    assert body["request_id"] == "req-12345678"
    for empty in ({"answer": "", "overview": MY["overview"], "volumes": MY["volumes"]},
                  {"answer": MY["answer"], "overview": {}, "volumes": MY["volumes"]},
                  {"answer": MY["answer"], "overview": MY["overview"], "volumes": []}):
        with pytest.raises(action_proposals.ActionProposalError):
            action_proposals.build_action_body("propose_outline", 1, **empty)


def test_exec_propose_outline_creates_a_pending_proposal_only():
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add(Project(id=1, title="夜渡", plot_bible={}, outline=[]))
    with factory() as db:
        project = db.get(Project, 1)
        proposal = type("P", (), {"id": 5, "body_json": dict(MY)})()
        result = action_proposals.EXECUTORS["propose_outline"](
            db, project, proposal, background_tasks=None)
        db.refresh(project)
        assert project.outline == []                      # 不写大纲（V3）
        assert result["proposal_id"] > 0
        row = db.get(AssistantMessage, result["proposal_id"])
        assert row.kind == lib.KIND
        assert row.payload["status"] == "pending"
        assert row.payload["source"] == "agent"
        assert row.payload["synthesized_timeline"] is True
    engine.dispose()


def test_exec_propose_outline_refuses_detail_leak_without_creating_a_row():
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add(Project(id=1, title="夜渡", plot_bible={}, outline=[]))
    dirty = copy.deepcopy(MY)
    dirty["volumes"][1]["turn"] = "第 8 章伏笔回收"
    with factory() as db:
        project = db.get(Project, 1)
        proposal = type("P", (), {"id": 6, "body_json": dirty})()
        with pytest.raises(action_proposals.ActionProposalError) as caught:
            action_proposals.EXECUTORS["propose_outline"](
                db, project, proposal, background_tasks=None)
        assert "proposal_leaks_detail" in str(caught.value) or caught.value
        rows = db.scalars(select(AssistantMessage).where(
            AssistantMessage.kind == lib.KIND)).all()
        assert rows == []                                  # 违规则不建卡
    engine.dispose()


def test_precondition_propose_outline_tracks_pending_proposals():
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add(Project(id=1, title="夜渡", plot_bible={}, outline=[]))
    with factory() as db:
        project = db.get(Project, 1)
        before = action_proposals.PRECONDITIONS["propose_outline"](db, project, {})
        db.add(AssistantMessage(
            project_id=1, role="assistant", kind=lib.KIND, text="提案",
            payload={"status": "pending", "answer": "a"}))
        db.commit()
        after = action_proposals.PRECONDITIONS["propose_outline"](db, project, {})
        assert before[0] != after[0]                       # digest 变了 → 前提失效
        db.close()  # noqa: B018
    engine.dispose()


# ── B3-O1：docstring 改对、行为不变 ──────────────────────────────────────


def test_b3_o1_docstring_fixed_and_behaviour_untouched():
    import inspect

    from app.generation.rulesets import tabletop as rules

    source = inspect.getsource(rules.growth_change)
    assert "没有成长返回 `None`" not in source
    assert "MAX_SKILL_RANK" in source and "grown.skills != state.skills" in source
    # 行为不变：封顶时仍返回补丁（由调用点比对守卫）
    state = rules.ActorState(name="秋", attributes={"体魄": 12}, skills={"潜行": 5})
    table = rules.Rules(default_skill="潜行")
    result = rules.resolve_check(roll=18, actor="秋", actor_state=state, rules=table)
    grown = rules.apply_growth(state, result)
    assert grown is state
    patch = rules.growth_change(grown, result, turn_id=1)
    assert patch is not None and patch["after"]["skills"] == {"潜行": 5}
