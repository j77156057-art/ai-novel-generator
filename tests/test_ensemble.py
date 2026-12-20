"""高消耗合演的模型推荐、一次性授权和各角色信息边界。"""
from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from urllib.error import URLError

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import settings
from app.db import Base
from app.generation import chapter_state, ensemble as team, ensemble_consent as consent, engine
from app.generation import narrative_runtime, opening_seeds, story_cards
from app.llm import provider
from app.models import AgentRun, Generation, Project, StoryCard
from app.routers import generation as api

CAST = ("沈郁", "裴宜", "林未")
SCENE = "沈郁、裴宜和林未在旧剧院门口。沈郁想叫裴宜留下，却不能让林未听懂。"
PLAN = dict(chapter=1, chapter_end=1, label="第1章")
CUES = [dict(name=n, want=f"办好{n}自己的小事") for n in CAST]


class Model(provider.OpenAICompatibleChatProvider):
    def __init__(self):
        super().__init__("fixture", "https://writer.invalid", "flash", models=["other"])
        self.seen = []
        self.fail_at = ""
        self.whisper = True
        self.choice = dict(recommend=True, reason="挽留必须避开第三人。", actors=list(CAST))

    def chat(self, system, user, **kwargs):
        assert self._model_chain() == ["flash"]
        assert self.last_usage is None
        data = json.loads(user)
        self.seen.append((system, data))
        if self.fail_at and system.startswith(self.fail_at):
            raise RuntimeError("不应出现在日志或写手输入里的敏感异常")
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 8}
        if system == team.SELECT:
            result = self.choice
        elif system.startswith(team.DIRECT):
            result = dict(pressure="剧院即将清场", pivot="留不留", wants=CUES)
        elif system.startswith(team.WORLD):
            result = dict(limits=["旧剧院门口", "虚构的罚金"], texture="风吹动旧海报")
        elif system.startswith(team.COORDINATE):
            result = dict(visible="剧院门口的屋檐下", order=CUES)
        elif system.startswith(team.PERFORM):
            me = data["self"]["name"]
            result = dict(to=CAST[(CAST.index(me) + 1) % len(CAST)],
                          line="低声暗号" if me == CAST[0] else "等等。",
                          private=f"{me}的私念", action="扶门", whisper=self.whisper and me == CAST[0])
        elif system.startswith(team.RECORD):
            result = dict(keep=[1, 3], cut=[4], change="她回头了")
        elif system.startswith(tuple(team.NOTES.values())):
            result = dict(notes=[dict(turn=2, detail="风把票吹进门缝")])
        elif system == opening_seeds.SYSTEM:
            result = {key: [f"旧剧院{key}素材{n}" for n in range(3)] for key in ("business", "snag", "price")}
        else:
            raise AssertionError(system)
        return json.dumps(result, ensure_ascii=False)


@pytest.fixture
def book(monkeypatch):
    sql = create_engine("sqlite://")
    Base.metadata.create_all(sql)
    model = Model()
    monkeypatch.setattr(provider, "get_llm_provider", lambda: model)
    with Session(sql, expire_on_commit=False) as db:
        project = Project(id=11, title="散场", plot_bible={"characters": [{"name": name} for name in CAST]},
                          premise=SCENE, status="planned", reference_novel_ids=[])
        db.add(project)
        db.commit()
        yield db, project, model
    sql.dispose()


def body(**kwargs):
    return api.WritingRequest(project_id=11, instruction="不要直接告白。", **kwargs)


def offer(book):
    db, project, model = book
    out = consent.propose(db, project, body(), PLAN, None, model)
    assert out["status"] == "offered"
    return out


def approve(offer, choice="approve_once", **kwargs):
    decision = dict(token=offer["token"], offer_id=offer["offer_id"], choice=choice)
    return api.GenerateBody(**{**body().model_dump(), **kwargs}, ensemble_decision=decision)


def finish(iterator):
    stages = []
    try:
        while True:
            stages.append(next(iterator))
    except StopIteration as done:
        return stages, done.value


def test_once_only_does_not_store_token_or_autoapprove(book):
    db, project, model = book
    out = offer(book)
    assert len(model.seen) == 1 and model.seen[0][0] == team.SELECT
    run = db.get(AgentRun, out["offer_id"])
    assert out["token"] not in str(vars(run)) and SCENE not in str(vars(run))
    assert out["budget"] == dict(calls=19, max_output_tokens=18240, max_input_chars=228000,
                                  actors=3, follow_up_calls=9)
    assert api._authorize(db, project, api.GenerateBody(project_id=11, instruction="确认授权"), PLAN, None) == {}
    granted = api._authorize(db, project, approve(out), PLAN, None)["ensemble_permit"]
    assert granted.actors == CAST and granted.model == "flash"
    db.expire_all()
    assert run.status == "approved"
    with pytest.raises(HTTPException) as failure:
        api._authorize(db, project, approve(out), PLAN, None)
    assert failure.value.status_code == 409
    assert len(model.seen) == 1


@pytest.mark.parametrize("choice", ["standard", "cancel"])
def test_decline_consumes_offer_without_cost(book, choice):
    db, project, model = book
    out = offer(book)
    assert consent.consume(db, project, approve(out, choice), PLAN, None, model) is None
    assert db.get(AgentRun, out["offer_id"]).status == "declined"
    with pytest.raises(ValueError):
        consent.consume(db, project, approve(out), PLAN, None, model)
    assert len(model.seen) == 1


@pytest.mark.parametrize("tamper", ["token", "instruction", "max_chars", "model", "chapter", "cards", "cast",
                                    "project", "history", "ttl", "stored", "theatre", "cancel", "fast"])
def test_binding(book, tamper):
    db, project, model = book
    out = offer(book)
    req = approve(out)
    run = db.get(AgentRun, out["offer_id"])
    plan = PLAN.copy()
    theatre = None
    if tamper == "token":
        req.ensemble_decision.token = "b" * 64
    if tamper == "instruction":
        req.instruction += "换个结尾。"
    if tamper == "max_chars":
        req.max_chars = 4001
    if tamper == "model":
        model.model = "other"
    if tamper == "chapter":
        plan.update(chapter=2, chapter_end=2)
    if tamper == "cards":
        db.add(StoryCard(project_id=11, kind="character", title="沈郁", fields={"speech":"哎"}))
    if tamper == "cast":
        project.plot_bible = {"characters":[]}
    if tamper == "project":
        project = Project(id=12, title="另一本书", premise=SCENE)
        db.add(project)
    if tamper == "history":
        db.add(Generation(project_id=11, segment_no=1, chapter_range="第1章", text="前一版"))
    if tamper == "ttl":
        run.started_at -= timedelta(hours=1)
    if tamper == "stored":
        run.payload_json = json.dumps({"actors":["沈郁", "越权的人"]})
    if tamper == "theatre":
        theatre = {"scene":{"conflict":"已经离开"}}
    if tamper == "cancel":
        run.cancel_requested = True
    if tamper == "fast":
        req.fast = True
    db.commit()
    with pytest.raises(ValueError, match="失效"):
        consent.consume(db, project, req, plan, theatre, model)
    assert len(model.seen) == 1


@pytest.mark.parametrize("payload", [{"ensemble": True}, {"actors": CAST}, {"ensemble_decision": True},
                                     {"ensemble_decision": {"choice":"approve_once"}}, {"approve_once": True}])
def test_no_switch_or_chat_command(payload):
    with pytest.raises(ValidationError):
        api.GenerateBody(project_id=11, **payload)
    with pytest.raises(ValidationError):
        api.WritingRequest(project_id=11, **payload)


def test_model_must_recommend_and_obey_roster(book):
    db, project, model = book
    for actors in [["沈郁"], ["沈郁", "沈郁"], ["沈郁", "路人"], ["裴宜", "无据的人"]]:
        model.choice["actors"] = actors
        assert consent.propose(db, project, body(), PLAN, None, model)["status"] == "standard"
    model.choice["actors"] = CAST
    model.choice["recommend"] = False
    assert consent.propose(db, project, body(), PLAN, None, model)["status"] == "standard"
    model.choice["recommend"] = True
    project.plot_bible = {"characters": [{"name":n, "first_chapter":5} for n in CAST]}
    assert consent.propose(db, project, body(), PLAN, None, model)["status"] == "standard"
    project.plot_bible = {"characters":[]}
    assert consent.propose(db, project, body(), PLAN, None, model)["status"] == "standard"
    project.plot_bible = {}
    assert consent.propose(db, project, body(fast=True), PLAN, None, model)["status"] == "standard"
    assert consent.propose(db, project, body(), dict(PLAN, chapter_end=2), None, model)["status"] == "standard"
    assert db.query(AgentRun).count() == 0
    assert offer(book)["actors"] == list(CAST)


def test_model_failure_is_not_permission(book):
    db, project, model = book
    model.fail_at = team.SELECT
    assert consent.propose(db, project, body(), PLAN, None, model)["status"] == "unavailable"
    assert not db.query(AgentRun).count()


def test_each_character_has_an_isolated_actor_and_writer_boundary(book):
    db, project, model = book
    out = offer(book)
    permit = consent.consume(db, project, approve(out), PLAN, None, model)
    actors = [dict(name=n, voice={"style":n+"的声口", "hidden":"不传"}, personality=n+"的性格",
                   known_facts=[n+"的过去"], forbidden_knowledge=["旁白谜底"]) for n in CAST]
    runtime = dict(characters=actors, character_memory={"沈郁":[{"state":"observed", "quote":"沈郁的午餐"}]})
    prep = SimpleNamespace(chapter=1, written=0, provider=model,
                           ctx={"narrative_runtime":runtime, "constraints":{"characters":list(CAST)}})
    stages, block = finish(team.prepare(db, project, prep, permit))
    report = prep.ctx["ensemble"]
    assert report["status"] == "completed"
    assert len(report["calls"]) == 19 and report["turns"] == 12
    assert {c["task"] for c in report["calls"]} == {"角色", *team.CREW}
    assert all(c["input_tokens"] == 10 and c["output_tokens"] == 8 for c in report["calls"])
    assert all(c.get("stage") for c in report["calls"])
    assert any("现场回应" in c["stage"] for c in report["calls"])
    payloads = [d for s, d in model.seen if s.startswith(team.PERFORM)]
    assert len(payloads) == 12
    for i, data in enumerate(payloads):
        name = data["self"]["name"]
        for n in set(CAST) - {name}:
            assert n+"的声口" not in str(data) and n+"的过去" not in str(data) and n+"的私念" not in str(data)
        assert (name+"的私念" in str(data)) == (sum(p["self"]["name"] == name for p in payloads[:i]) > 0)
        assert name+"的性格" in str(data)
        assert ("沈郁的午餐" in str(data)) == (name == "沈郁")
        assert "不传" not in str(data) and "旁白谜底" not in str(data) and SCENE not in str(data)
        assert len(data["heard"]) == min(i, 8)
    assert payloads[1]["heard"][0]["line"] == "低声暗号"
    assert payloads[1]["heard"][0]["action"] == "扶门"
    assert payloads[2]["heard"][0]["line"] == ""
    assert payloads[2]["heard"][0]["action"] == "两人低声交谈，听不清内容"
    assert "低声暗号" not in str(payloads[2])
    assert "低声暗号" in block and "虚构的罚金" not in block
    assert "低声暗号" not in str(stages) + str(report)
    assert "私念" not in str(stages) + str(report) + block
    assert '"id":4,' not in block
    assert all("token" not in s for s in stages)
    assert model._model_chain() == ["flash","other"]


def test_actor_intent_does_not_force_artificial_variation_and_roster_has_no_product_cap():
    assert "MAX_CAST" not in vars(team)
    assert team.selection_output_limit(1000) > team.selection_output_limit(100)
    roster = [f"角色{i}" for i in range(2500)]
    assert len(team.Selection(recommend=True, actors=roster, reason="群像相互影响，必须按反应组织行动。").actors) == 2500
    assert team.budget(2500)["calls"] == 10007
    assert "超过八人" not in team.SELECT
    actor = team.Actor("沈郁", {"voice": "短句"}, {}, "问清楚",)
    model = Model()
    dispatch = team.Team(model, ("沈郁", "裴宜"))
    first = actor.respond(dispatch, "裴宜把门打开，问沈郁要不要进去。")
    assert first["intent"] == "回答"
    assert actor.intent_history == ["回答"]
    second = actor.respond(dispatch, "裴宜等着沈郁回答，没有催。")
    assert second["intent"] == "回答"
    assert actor.intent_history == ["回答", "回答"]
    payloads = [data for system, data in model.seen if system.startswith(team.PERFORM)]
    assert "recent_intents" not in payloads[1]["self"]
    assert "回答" not in str(payloads[1]["self"])


def test_unlisted_model_intent_is_normalized_without_falling_back():
    assert team._normalize_intent("质疑") == "追问"
    assert team._normalize_intent("等待", mode="observe") == "沉默"
    assert team._normalize_intent("奇怪标签", line="我先听听") == "回答"
    assert team._normalize_intent("奇怪标签", action="把门关上") == "行动"


def test_silent_observer_is_not_forced_into_a_second_round():
    class Quiet(Model):
        def chat(self, system, user, **kwargs):
            data = json.loads(user)
            self.seen.append((system, data))
            self.last_usage = {"prompt_tokens": 10, "completion_tokens": 8}
            if system.startswith(team.DIRECT):
                return json.dumps(dict(pressure="雨要停了", pivot="谁先走", wants=CUES), ensure_ascii=False)
            if system.startswith(team.WORLD):
                return json.dumps(dict(limits=[], texture="雨声"), ensure_ascii=False)
            if system.startswith(team.COORDINATE):
                return json.dumps(dict(visible="门檐下", order=CUES), ensure_ascii=False)
            if system.startswith(team.PERFORM):
                me = data["self"]["name"]
                return json.dumps(dict(to="", line="", action="", private="先听着", intent="沉默",
                                      mode="observe", object="", handoff_to="", whisper=False), ensure_ascii=False)
            if system.startswith(team.RECORD):
                return json.dumps(dict(keep=[], cut=[], change="没有人先走"), ensure_ascii=False)
            if system.startswith(tuple(team.NOTES.values())):
                return json.dumps(dict(notes=[]), ensure_ascii=False)
            raise AssertionError(system)

    model = Quiet()
    stages, (block, report) = finish(team.perform(team.Team(model, CAST), SCENE, {}, chapter_state.Ledger(1)))
    assert report["status"] == "completed"
    assert report["turns"] == len(CAST)
    assert sum(1 for system, _ in model.seen if system.startswith(team.PERFORM)) == len(CAST)


def test_object_ledger_rejects_unfounded_retake_without_failing_the_chapter():
    class Objects(Model):
        def chat(self, system, user, **kwargs):
            data = json.loads(user)
            self.seen.append((system, data))
            self.last_usage = {"prompt_tokens": 10, "completion_tokens": 8}
            if system.startswith(team.DIRECT):
                return json.dumps(dict(pressure="关门", pivot="谁拿走钥匙", wants=CUES), ensure_ascii=False)
            if system.startswith(team.WORLD):
                return json.dumps(dict(limits=[], texture="钥匙碰到门板"), ensure_ascii=False)
            if system.startswith(team.COORDINATE):
                return json.dumps(dict(visible="门口", order=CUES), ensure_ascii=False)
            if system.startswith(team.PERFORM):
                me = data["self"]["name"]
                if me == CAST[0]:
                    answer = dict(to=CAST[1], line="拿着。", action="把钥匙递给她", private="试探", intent="行动",
                                  mode="speak", object="钥匙", object_action="offer",
                                  handoff_to=CAST[1], whisper=False)
                elif me == CAST[1]:
                    answer = dict(to="", line="不接。", action="手没有伸出来", private="不伸手", intent="拒绝",
                                  mode="speak", object="钥匙", object_action="refuse",
                                  handoff_to="", whisper=False)
                else:
                    answer = dict(to="", line="我先走。", action="转身", private="离开", intent="行动",
                                  mode="speak", object="", object_action="none", handoff_to="", whisper=False)
                return json.dumps(answer, ensure_ascii=False)
            if system.startswith(team.RECORD):
                return json.dumps(dict(keep=[1], cut=[], change="钥匙仍在对方手里"), ensure_ascii=False)
            if system.startswith(tuple(team.NOTES.values())):
                return json.dumps(dict(notes=[]), ensure_ascii=False)
            raise AssertionError(system)

    model = Objects()
    _, (block, report) = finish(team.perform(team.Team(model, CAST), SCENE, {}, chapter_state.Ledger(1)))
    assert report["status"] == "completed"
    assert '"objects":{"钥匙":"沈郁"}' in block
    assert '"pending_objects":{}' in block


@pytest.mark.parametrize("task,status", [(team.PERFORM,"fallback"),(team.RECORD,"fallback"),
                                           (team.NOTES["动作"],"partial")])
def test_no_stealth_retries_or_exception_spill(task, status):
    model = Model()
    model.fail_at = task
    stages, (block, report) = finish(team.perform(team.Team(model, CAST), SCENE, {}, chapter_state.Ledger(1)))
    assert report["status"] == status and bool(block) == (status == "partial")
    assert sum(1 for s, _ in model.seen if s.startswith(task)) == 1
    assert "敏感异常" not in str(report) + block + str(stages)
    assert any(c["status"] == "failed" and c["input_tokens"] is None for c in report["calls"])


@pytest.mark.parametrize("size,limit", [(2, 15), (8, 39)])
def test_dispatch_stops_before_an_extra_request_or_oversized_input(size, limit):
    model = Model()
    dispatch = team.Team(model, tuple(f"演员{i}" for i in range(size)))
    with pytest.raises(ValueError, match="输入长度"):
        dispatch.ask("世界", team.WORLD, {"scene": "雨" * team.INPUT_CHARS}, team.World)
    assert not model.seen and not dispatch.calls
    for _ in range(limit):
        dispatch.ask("世界", team.WORLD, {}, team.World)
    with pytest.raises(ValueError, match="授权上限"):
        dispatch.ask("世界", team.WORLD, {}, team.World)
    assert len(model.seen) == len(dispatch.calls) == limit


def test_large_roster_expands_stage_context_and_output_envelopes():
    assert team.input_limit(100) > team.input_limit(8)
    assert team.output_limit("协调", 100) > team.output_limit("协调", 8)
    assert team.output_limit("角色", 100) == team.OUTPUT_LIMIT
    assert team.budget(100)["max_output_tokens"] > team.budget(8)["max_output_tokens"]
    assert team.budget(100)["max_input_chars"] > team.budget(8)["max_input_chars"]


def test_twelve_character_scene_runs_one_actor_per_character_without_eight_person_ceiling():
    cast = tuple(f"角色{i:02}" for i in range(12))

    class LargeScene(Model):
        def chat(self, system, user, **kwargs):
            data = json.loads(user)
            self.seen.append((system, data))
            self.last_usage = {"prompt_tokens": 20, "completion_tokens": 12}
            cues = [dict(name=name, want="完成眼前的小事", manner="") for name in cast]
            if system.startswith(team.DIRECT):
                result = dict(pressure="末班车进站", pivot="谁先做决定", wants=cues)
            elif system.startswith(team.WORLD):
                result = dict(limits=[], texture="站台风声",)
            elif system.startswith(team.COORDINATE):
                result = dict(visible="昏暗站台", order=cues)
            elif system.startswith(team.PERFORM):
                me = data["self"]["name"]
                target = cast[(cast.index(me) + 1) % len(cast)]
                result = dict(to=target, line=f"{me}叫住{target}。", action="侧身让路", private="",
                              intent="回答", mode="speak", object="", handoff_to="", whisper=False)
            elif system.startswith(team.RECORD):
                result = dict(keep=list(range(1, 25)), cut=[], change="众人开始回应彼此", unfinished="")
            elif system.startswith(tuple(team.NOTES.values())):
                result = dict(notes=[])
            else:
                raise AssertionError(system)
            return json.dumps(result, ensure_ascii=False)

    model = LargeScene()
    runtime = {"characters": [{"name": name, "voice": name + "的声线"} for name in cast]}
    _, (block, report) = finish(team.perform(
        team.Team(model, cast), "十二名旅客挤在末班车站台，每个人都等着别人先开口。",
        runtime, chapter_state.Ledger(17)))
    assert report["status"] == "completed"
    assert report["actors"] == list(cast)
    assert report["turns"] == 48 and len(report["calls"]) == 55
    actor_calls = [data["self"]["name"] for system, data in model.seen if system.startswith(team.PERFORM)]
    assert len(actor_calls) == len(set(actor_calls)) * 4
    assert set(actor_calls) == set(cast)
    assert all(actor_calls.count(name) == 4 for name in cast)
    assert '"turns"' in block


def test_follow_up_budget_is_isolated_per_character():
    cast = ("甲", "乙", "丙")

    class SameTarget(Model):
        def chat(self, system, user, **kwargs):
            data = json.loads(user)
            self.seen.append((system, data))
            self.last_usage = {"prompt_tokens": 10, "completion_tokens": 8}
            if system.startswith(team.DIRECT):
                return json.dumps(dict(pressure="门要关了", pivot="谁先开口",
                                       wants=[dict(name=name, want="等一个答复", manner="") for name in cast]), ensure_ascii=False)
            if system.startswith(team.WORLD):
                return json.dumps(dict(limits=[], texture="门轴声"), ensure_ascii=False)
            if system.startswith(team.COORDINATE):
                return json.dumps(dict(visible="门边", order=[dict(name=name, want="等一个答复", manner="") for name in cast]), ensure_ascii=False)
            if system.startswith(team.PERFORM):
                name = data["self"]["name"]
                target = "甲" if name != "甲" else "乙"
                return json.dumps(dict(to=target, line=f"{name}再说一次。", action="看着对方",
                                      private="", intent="追问", mode="speak", whisper=False), ensure_ascii=False)
            if system.startswith(team.RECORD):
                return json.dumps(dict(keep=list(range(1, 10)), cut=[], change="有人持续追问", unfinished=""), ensure_ascii=False)
            if system.startswith(tuple(team.NOTES.values())):
                return json.dumps(dict(notes=[]), ensure_ascii=False)
            raise AssertionError(system)

    model = SameTarget()
    _, (_, report) = finish(team.perform(
        team.Team(model, cast), SCENE, {}, chapter_state.Ledger(1)))
    calls = [data["self"]["name"] for system, data in model.seen if system.startswith(team.PERFORM)]
    assert report["status"] == "completed"
    assert all(calls.count(name) <= 1 + team.FOLLOW_UPS_PER_ACTOR for name in cast)
    assert set(calls) == set(cast)


def test_provider_output_overrun_is_metered_and_halts_the_entire_chapter():
    class Excess(Model):
        def chat(self, system, user, **kwargs):
            result = super().chat(system, user, **kwargs)
            self.last_usage["completion_tokens"] = team.OUTPUT_LIMIT + 1
            return result

    receipts = []
    dispatch = team.Team(Excess(), CAST, checkpoint=lambda calls, status: receipts.append(calls[-1].copy()))
    with pytest.raises(team.Interrupted, match="输出上限"):
        finish(team.perform(dispatch, SCENE, {}, chapter_state.Ledger(1)))
    assert len(dispatch.provider.seen) == len(dispatch.calls) == 1
    assert [row["status"] for row in receipts] == ["pending", "failed"]
    assert receipts[-1]["output_tokens"] == team.OUTPUT_LIMIT + 1


def test_truncated_structured_output_is_rejected_and_falls_back():
    class Truncated(Model):
        def chat(self, system, user, **kwargs):
            answer = super().chat(system, user, **kwargs)
            self.last_finish_reason = "length"
            return answer

    dispatch = team.Team(Truncated(), CAST)
    _, (block, report) = finish(team.perform(dispatch, SCENE, {}, chapter_state.Ledger(1)))
    assert not block and report["status"] == "fallback"
    assert report["failed_tasks"] == ["编排"]
    assert len(report["calls"]) == 1 and report["calls"][0]["status"] == "failed"


def test_writer_instruction_inside_scene_cannot_replace_the_director_schema():
    class ProseInsteadOfJson(Model):
        def chat(self, system, user, **kwargs):
            data = json.loads(user)
            self.seen.append((system, data))
            self.last_usage = {"prompt_tokens": 10, "completion_tokens": 80}
            return "她把门关上了，没有回头。"

    model = ProseInsteadOfJson()
    _, (block, report) = finish(team.perform(
        team.Team(model, CAST), "写成一整章，写到最后一段。", {}, chapter_state.Ledger(1)))
    assert not block and report["status"] == "fallback"
    assert report["failure_details"] == [
        {"task": "编排", "error_type": "模型响应校验失败",
         "reason": "模型未返回规定格式",
         "fields": [{"field": "", "type": "json_invalid"}]}]
    assert "没有回头" not in str(report)


def test_agent_scene_removes_only_unquoted_delivery_wording():
    scenes = [
        ("修表铺打烊前。写成完整一章，推进到至少一个人做出可见选择。保留未解决的旧事。",
         "修表铺打烊前。推进到至少一个人做出可见选择。保留未解决的旧事。"),
        ("天刚亮，渡船收缆。写一章完整的告别或改变去向的场景，让话语和动作共同推动选择，不急着和解。",
         "天刚亮，渡船收缆。告别或改变去向的场景，让话语和动作共同推动选择，不急着和解。"),
        ("医院餐厅凌晨关灯。写一章完整的兄妹对话与行动，让他们各自承担一点责任。",
         "医院餐厅凌晨关灯。兄妹对话与行动，让他们各自承担一点责任。"),
        ("写成一整章，写到最后一段。", ""),
        ("她写完整的信，放进抽屉。", "她写完整的信，放进抽屉。"),
        ("他只说：“我会写完整的信。”然后收起纸。", "他只说：“我会写完整的信。”然后收起纸。"),
        ("请写成完整章节。她没答应。", "她没答应。"),
        ("生成完整角色档案。", "生成完整角色档案。"),
    ]
    for scene, expected in scenes:
        assert team._agent_scene(scene) == expected


def test_public_report_keeps_safe_failure_details_and_drops_raw_exception_text():
    raw = dict(status="fallback", actors=list(CAST), calls=[], turns=0, failed_tasks=["场记"],
               failure_details=[dict(task="场记", error_type="ValueError", reason="场记选择了不存在的回应",
                                     exception="包含虚构正文和密钥")],
               draft_source="standard")
    visible = team.public_report(raw)
    assert visible["failure_details"] == [
        dict(task="场记", error_type="阶段输入校验失败", reason="场记选择了不存在的回应")]
    assert "exception" not in str(visible) and "密钥" not in str(visible)


def test_public_report_exposes_actual_actor_participation_and_silence_safely():
    raw = dict(status="completed", actors=list(CAST), calls=[
        dict(task="角色", actor=CAST[0], status="ok", model="flash", ms=20,
             input_tokens=10, output_tokens=8),
        dict(task="角色", actor=CAST[1], status="ok", model="flash", ms=30,
             input_tokens=10, output_tokens=8),
    ], turns=2, called_actors=[CAST[0], CAST[1]], responded_actors=[CAST[0], CAST[1]],
       speaking_actors=[CAST[0]], retained_actors=[CAST[0], CAST[1]], silent_turns=1,
       directed_replies=1, object_actions=0, failed_tasks=[], draft_source="ensemble")
    visible = team.public_report(raw)
    assert visible["called_actors"] == [CAST[0], CAST[1]]
    assert visible["responded_actors"] == [CAST[0], CAST[1]]
    assert visible["speaking_actors"] == [CAST[0]]
    assert visible["silent_turns"] == visible["directed_replies"] == 1
    raw["responded_actors"] = [{"private": "不应出现在报告里"}]
    with pytest.raises(ValueError, match="统计"):
        team.public_report(raw)


def test_resume_snapshot_keeps_only_public_stage_result():
    snapshot = team._resume_value({
        "line": "等等。", "action": "按住门把", "private": "我其实想逃走",
        "prompt": "不应保存", "nested": {"secret": "不应保存", "mode": "speak"},
    })
    assert snapshot == {
        "line": "等等。", "action": "按住门把", "nested": {"mode": "speak"}
    }
    raw = dict(status="partial", actors=list(CAST), calls=[
        dict(task="角色", actor=CAST[0], stage="甲 · 现场回应1", status="ok", model="flash", ms=20,
             input_tokens=10, output_tokens=8),
    ], turns=1, failed_tasks=["角色"], draft_source="ensemble", resume=[
        dict(call=1, task="角色", actor=CAST[0], stage="甲 · 现场回应1",
             result={"line": "等等。", "action": "按住门把"}),
    ])
    visible = team.public_report(raw)
    assert visible["resume"][0]["stage"] == "甲 · 现场回应1"
    assert "private" not in str(visible) and "prompt" not in str(visible)


def test_team_replays_verified_calls_without_requesting_provider():
    model = Model()
    payload = {
        "calls": [{"task": "编排", "actor": None, "stage": "编排本章冲突", "status": "ok"}],
        "resume": [{"call": 1, "task": "编排", "actor": None, "stage": "编排本章冲突",
                    "result": {"pressure": "门要关了", "pivot": "谁先走", "wants": [
                        {"name": name, "want": "等答复"} for name in CAST]}}],
    }
    team_instance = team.Team.from_checkpoint(model, CAST, payload)
    team_instance.stage = "编排本章冲突"
    result = team_instance.ask("编排", team.DIRECT, {}, team.Direction)
    assert result.pressure == "门要关了"
    assert model.seen == []
    assert team_instance.resume_cursor == 1


def test_team_rejects_pending_or_misaligned_resume_calls():
    payload = {"calls": [{"task": "编排", "actor": None, "status": "pending"}],
               "resume": [{"call": 1, "task": "编排", "actor": None, "stage": "编排",
                            "result": {}}]}
    with pytest.raises(ValueError, match="未完成"):
        team.Team.from_checkpoint(Model(), CAST, payload)


def test_team_replays_a_verified_prefix_then_continues_with_one_new_call():
    model = Model()
    first = {"task": "编排", "actor": None, "stage": "编排本章冲突", "status": "ok"}
    second = {"task": "世界", "actor": None, "stage": "核对现场和世界规则", "status": "ok"}
    payload = {
        "calls": [first, second],
        "resume": [
            {"call": 1, "task": "编排", "actor": None, "stage": first["stage"],
             "result": {"pressure": "门要关了", "pivot": "谁先走", "wants": [{"name": n, "want": "等答复"} for n in CAST]}},
            {"call": 2, "task": "世界", "actor": None, "stage": second["stage"],
             "result": {"limits": [], "texture": "风吹动旧海报"}},
        ],
    }
    replayed = team.Team.from_checkpoint(model, CAST, payload)
    replayed.stage = first["stage"]
    replayed.ask("编排", team.DIRECT, {}, team.Direction)
    replayed.stage = second["stage"]
    replayed.ask("世界", team.WORLD, {}, team.World)
    assert model.seen == []
    replayed.stage = "协调"
    replayed.ask("协调", team.COORDINATE, {}, team.Coordination)
    assert len(model.seen) == 1
    assert replayed.resume_cursor == 2


def test_public_report_rejects_unknown_failure_type_and_validation_detail():
    raw = dict(status="fallback", actors=list(CAST), calls=[], turns=0, failed_tasks=["场记"],
               failure_details=[dict(task="场记", error_type="SecretProviderError")],
               draft_source="standard")
    with pytest.raises(ValueError, match="失败记录"):
        team.public_report(raw)

    raw["failure_details"] = [dict(task="场记", error_type="ValidationError",
                                   fields=[{"field": "turns", "type": "secret_exception"}])]
    visible = team.public_report(raw)
    assert visible["failure_details"] == [{"task": "场记", "error_type": "模型响应校验失败", "fields": []}]

    raw["failed_tasks"] = ["SecretInternalStage"]
    with pytest.raises(ValueError, match="合演回执"):
        team.public_report(raw)


def test_pinned_client_no_transport_retry(monkeypatch):
    model = provider.OpenAICompatibleChatProvider("fixture", "https://writer.invalid", "flash", models=["other"])
    model.last_usage = {"total_tokens": 300}
    requests = []
    def offline(request, **kwargs):
        requests.append(json.loads(request.data))
        raise URLError(TimeoutError())
    monkeypatch.setattr(provider.urllib.request, "urlopen", offline)
    child = model.single_request(max_tokens=960)
    with pytest.raises(RuntimeError):
        child.chat("fixture", "fixture", budget_seconds=10)
    assert len(requests) == 1 and requests[0]["model"] == "flash" and requests[0]["max_tokens"] == 960
    assert child.last_usage is None and model.last_usage == {"total_tokens":300}


def test_nested_persona_and_story_card_fields():
    card = dict(name="沈郁", persona={"说话方式":"叫熟人绰号", "行为倾向":"紧张时插话", "性格底线":"不卖朋友"},
                voice={"private":"不传"}, relationships={"裴宜":{"secret":"不传","public":"同事"}})
    public = narrative_runtime._public_character(card)
    assert public["personality"] == "紧张时插话" and public["voice"]["style"] == "叫熟人绰号"
    assert "不传" not in str(public)
    snapshot = story_cards.runtime_snapshot([StoryCard(id=1, kind="character", title="沈郁", enabled=True,
        fields={"personality":"爱打岔", "speech":{"style":"犹豫","hidden":"不传"}})])
    assert snapshot["characters"][0]["personality"] == "爱打岔" and "不传" not in str(snapshot)


def test_ordinary_and_ensemble_paths_share_only_the_current_cast(book):
    db, project, _ = book
    project.plot_bible = {"characters": [
        {"name":"沈郁", "persona":{"说话方式":"对长辈特别客气", "行为倾向":"紧张时插话"}},
        {"name":"裴宜", "aliases":["售票员"], "alias_first_chapter":1, "first_chapter":5,
         "identity":"旧剧院的继承人", "speech":"故意装糊涂"},
        {"name":"林未", "first_chapter":6, "speech":"喜爱押韵"},
    ]}
    for name in CAST:
        db.add(StoryCard(project_id=project.id, kind="character", title=name, enabled=True,
                         fields={"current_goal": name+"要拿钥匙"}))
    db.commit()
    ctx = {"constraints":{"characters":["沈郁", "售票员"]}}
    runtime, block = engine._narrative_runtime_for_generation(db, project, ctx, "售票员回头", 2, "")
    assert {r["name"] for r in runtime["characters"]} == {"沈郁","售票员"}
    assert all(s in block for s in ("故意装糊涂", "对长辈特别客气", "紧张时插话", "沈郁要拿钥匙"))
    assert all(s not in block for s in ("喜爱押韵", "林未", "裴宜", "继承人"))
    rendered = story_cards.render_for_project(db, project.id, withheld={"林未","裴宜"})
    assert "沈郁要拿钥匙" in rendered and "林未" not in rendered and "裴宜" not in rendered


def test_actors_receive_only_their_own_examples_and_address_history():
    ledger = chapter_state.Ledger(1)
    changes = chapter_state.Changes(events=[
        chapter_state.Event(kind="称呼", actor="沈郁", other="裴宜", value="小宜", paragraphs=[1]),
        chapter_state.Event(kind="称呼", actor="沈郁", other="周颂", value="老班长", paragraphs=[2])])
    ledger.apply(changes, "沈郁对裴宜说：“小宜，坐这儿。”\n沈郁朝周颂问：“老班长，您站着？”", 1)
    model = Model()
    runtime = dict(characters=[{"name":"沈郁", "sample_lines":["灯灭了您也别走。"]}])
    _, (block, report) = finish(team.perform(team.Team(model, CAST), SCENE, runtime, ledger))
    assert report["status"] == "completed" and report["retained"] < report["turns"]
    for s, data in model.seen:
        if s.startswith(team.PERFORM):
            name = data["self"]["name"]
            assert ("小宜" in str(data)) == (name in ("沈郁", "裴宜"))
            assert ("灯灭了您也别走" in str(data)) == (name == "沈郁")
            assert "老班长" not in str(data)
    assert "灯灭了您也别走" not in block


@pytest.mark.parametrize("quote", ["最后必须有人付清尾款", "没有依据的临时规定"])
def test_fulfill_authored_ending_after_rehearsal(quote):
    class Recorder(Model):
        def chat(self, system, user, **kwargs):
            if system.startswith(team.RECORD):
                assert "最后必须有人付清尾款" in json.loads(user)["scene"]
                return json.dumps(dict(keep=list(range(1, 13)), cut=[], change="人还在讨价还价", unfinished=quote))
            if system.startswith(tuple(team.NOTES.values())):
                final = json.loads(user)["turns"][-1]
                return json.dumps(dict(notes=[dict(turn=final["id"], detail="听完再转身")]))
            return super().chat(system, user, **kwargs)
    scene = SCENE + "天快黑了。" * 600 + "最后必须有人付清尾款"
    _, (block, report) = finish(team.perform(team.Team(Recorder(), CAST), scene, {}, chapter_state.Ledger(1)))
    assert report["status"] == "completed"
    packet = json.loads(block.splitlines()[-1])
    if quote in scene:
        assert packet["unfinished"] == quote
    else:
        assert "unfinished" not in packet
    assert 3 <= len(packet["turns"]) <= 6
    assert len([row for row in packet["turns"] if row["action"] == "扶门"]) <= 1


def test_opening_draw_reproducible_and_exclusions(book, monkeypatch):
    _, project, model = book
    monkeypatch.setattr(settings, "plot_design_enabled", True)
    report = opening_seeds.generate(model, "都市", SCENE, seed=72)
    assert report["picked"] == opening_seeds.draw(72, opening_seeds.Pack.model_validate(report["pack"]))
    assert len({json.dumps(opening_seeds.draw(k, opening_seeds.Pack.model_validate(report["pack"])))
                for k in range(20)}) >= 4
    prompt = opening_seeds.prompt(report)
    for key, options in report["pack"].items():
        assert sum(v in prompt for v in options) == 1
    for args in [dict(goal="",opening="第一句话是你好"), dict(goal="不要新增人物",opening=None),
                 dict(goal="以关门声开场",opening="")]:
        assert not opening_seeds.prepare(model, project, {}, outline=SCENE, **args)
    project.continuation_novel_id = 1
    assert not opening_seeds.prepare(model, project, {}, outline=SCENE, goal="", opening="")
    assert len(model.seen) == 1


def test_project_cards_keep_separate_examples_and_unheard_information(book):
    db, project, model = book
    unknown = ["戏票是假的", "剧院已经易主"]
    db.add(StoryCard(project_id=project.id, kind="character", title="沈郁", enabled=True, fields={
        "sample_lines": "散场啦，您慢着点儿。\n灯灭了您也别走。", "forbidden_knowledge": "\n".join(unknown),
    }))
    db.commit()
    runtime, block = engine._narrative_runtime_for_generation(db, project, {}, SCENE, 1, "")
    card = next(c for c in runtime["characters"] if c["name"] == "沈郁")
    assert card["forbidden_knowledge"] == unknown
    assert card["sample_lines"] == ["散场啦，您慢着点儿。", "灯灭了您也别走。"]
    assert "灯灭了您也别走" in block
    _, (_, report) = finish(team.perform(team.Team(model, CAST), SCENE, runtime, chapter_state.Ledger(1)))
    assert report["status"] == "completed"
    for system, data in model.seen:
        if system.startswith(team.PERFORM):
            assert all(f not in str(data) for f in unknown)
            assert ("灯灭了您也别走" in str(data)) == (data["self"]["name"] == "沈郁")


@pytest.mark.parametrize("text,expected", [
    ("沈郁说：“戏票是假的。”", "repair"),
    ("“戏票是假的。”沈郁对林未说。", "repair"),
    ("沈郁在打盹。林未说：“戏票是假的。”", "pass"),
    ("戏票是假的。沈郁什么也没听到。", "pass"),
    ("沈郁问：“戏票是假的？”", "pass"),
    ("沈郁不知道戏票是假的。", "pass"),
    ("林未对沈郁说：“戏票是假的。”沈郁对裴宜说：“戏票是假的。”", "pass"),
    ("林未对裴宜说：“戏票是假的。”沈郁对林未说：“戏票是假的。”", "repair"),
])
def test_information_boundary_depends_on_speaker_and_disclosure(text, expected):
    cards = [dict(name=n, forbidden_knowledge=["戏票是假的"] if n == CAST[0] else []) for n in CAST]
    assert narrative_runtime._knowledge_check(text, cards)["status"] == expected


def test_knowledge_card_final_stop_does_not_hide_an_unearned_disclosure():
    cards = [dict(name="沈郁", known_facts=["戏票是假的", "未知：戏票是假的。"])]
    assert narrative_runtime.knowledge(cards[0]["known_facts"], None) == ([], ["戏票是假的。"])
    report = narrative_runtime._knowledge_check("沈郁说：“戏票是假的，你别进去了。”", cards)
    assert report["status"] == "repair"
    assert narrative_runtime._knowledge_check("沈郁问：“戏票是假的？”", cards)["status"] == "pass"


def test_voice_history_is_private_to_actor_and_depends_on_who_is_present():
    from app.generation.dialogue_memory import DialogueMemory

    ledger = chapter_state.Ledger(1, dialogue=DialogueMemory(CAST))
    ledger.dialogue.observe("沈郁对裴宜说：“您怎么来了？”\n沈郁对裴宜说：“您留下好吗？”", 1, {}, set())
    model = Model()
    _, (_, report) = finish(team.perform(team.Team(model, CAST), SCENE, {}, ledger))
    assert report["status"] == "completed"
    for system, data in model.seen:
        if system.startswith(team.PERFORM):
            assert ("用「您」" in str(data)) == (data["self"]["name"] == "沈郁")
            assert "您怎么来了" not in str(data)
    assert "speech" not in team._memory(ledger, {}, "沈郁", ["沈郁", "林未"])


def test_sparse_cast_without_scene_does_not_require_a_conversation(book):
    db, project, _ = book
    for scene, expected in (("沈郁独自离开", False), ("沈郁与林未都想留下裴宜", True)):
        _, block = engine._narrative_runtime_for_generation(db, project, {}, scene, 1, "")
        assert ("对白从彼此" in block) == expected


def test_only_receiver_of_whisper_can_use_the_information_in_the_next_turn():
    fact = "戏票是假的"
    members = {name: team.Actor(name, {}, {}, "取票", restricted={fact}) for name in CAST}
    turn = dict(id=1, actor=CAST[0], to=CAST[1], line=fact, action="给她看背面的涂痕",
                object="信封", object_action="offer", object_location="夹层", handoff_to="裴宜", whisper=True)
    for actor in members.values():
        actor.hear(turn)
    assert members[CAST[1]].restricted == set()
    assert members[CAST[2]].restricted == {fact}
    assert fact not in str(members[CAST[2]].heard)
    assert "涂痕" not in str(members[CAST[2]].heard)
    assert "信封" not in str(members[CAST[2]].heard)
    assert members[CAST[2]].heard[0]["object_action"] == "none"
    members[CAST[2]].hear(dict(turn, whisper=False))
    assert members[CAST[2]].restricted == set()


def test_actor_hearing_never_receives_private_or_intent_metadata():
    members = {name: team.Actor(name, {}, {}, "观察") for name in CAST}
    turn = dict(id=1, actor=CAST[0], to=CAST[1], line="先等等", action="按住门把",
                private="我其实想逃走", intent="回避", whisper=False)
    for actor in members.values():
        actor.hear(turn)
    for actor in members.values():
        assert actor.heard == [{"id": 1, "actor": CAST[0], "to": CAST[1],
                                "line": "先等等", "action": "按住门把", "whisper": False}]
        assert "我其实想逃走" not in str(actor.heard)
        assert "回避" not in str(actor.heard)


def test_actor_only_receives_objects_referenced_in_their_visible_scene():
    model = Model()
    dispatch = team.Team(model, CAST, action_ledger=team.ActionLedger(
        holders={"封起来的药盒": "林未", "录音机": "沈郁"}))
    actor = team.Actor("沈郁", {}, {}, "观察")
    actor.respond(dispatch, "沈郁把录音机放在桌上。")
    data = next(data for system, data in model.seen if system.startswith(team.PERFORM))
    assert data["visible_objects"] == {"录音机": "沈郁"}
    assert "封起来的药盒" not in str(data)


def test_action_ledger_requires_receiver_to_confirm_handoff():
    ledger = team.ActionLedger(holders={"录音机": "沈郁"})
    ledger.apply(dict(actor="沈郁", object="录音机", object_action="offer", action="把录音机递给裴宜",
                      handoff_to="裴宜"))
    assert ledger.holders["录音机"] == "沈郁"
    assert ledger.pending["录音机"] == {"from": "沈郁", "to": "裴宜"}
    with pytest.raises(ValueError, match="交接"):
        ledger.apply(dict(actor="林未", object="录音机", object_action="accept", action="接过录音机"))
    ledger.apply(dict(actor="裴宜", object="录音机", object_action="accept", action="接过录音机"))
    assert ledger.holders["录音机"] == "裴宜" and "录音机" not in ledger.pending


def test_object_ledger_refusal_and_retraction_keep_the_source_holder():
    for response in (
        dict(actor="裴宜", object="票夹", object_action="refuse"),
        dict(actor="沈郁", object="票夹", object_action="retract"),
    ):
        ledger = team.ActionLedger(holders={"票夹": "沈郁"})
        ledger.apply(dict(actor="沈郁", object="票夹", object_action="offer", handoff_to="裴宜"))
        ledger.apply(response)
        assert ledger.holders["票夹"] == "沈郁"
        assert not ledger.pending


def test_object_ledger_tracks_place_take_and_consumption_without_keyword_guessing():
    ledger = team.ActionLedger(holders={"车票": "沈郁"})
    ledger.apply(dict(actor="沈郁", object="车票", object_action="place", object_location="柜台"))
    assert "车票" not in ledger.holders and ledger.locations["车票"] == "柜台"
    with pytest.raises(ValueError, match="前提"):
        ledger.apply(dict(actor="裴宜", object="车票", object_action="take", object_location="门边"))
    ledger.apply(dict(actor="裴宜", object="车票", object_action="take", object_location="柜台"))
    assert ledger.holders["车票"] == "裴宜" and "车票" not in ledger.locations
    ledger.apply(dict(actor="裴宜", object="车票", object_action="consume"))
    assert "车票" in ledger.consumed and "车票" not in ledger.holders


def test_action_ledger_does_not_treat_a_place_as_a_personal_holder():
    history = SimpleNamespace(items={"钥匙": {"kind": "放置", "other": "后窗台", "actor": "沈郁"}})
    ledger = team.ActionLedger.from_history(history)
    assert ledger.locations == {"钥匙": "后窗台"}
    assert not ledger.holders


def test_scene_explicit_holder_is_loaded_before_actor_actions():
    assert team._initial_scene_holders("录音机目前在顾遥手里，工具包在程野手中。", ("顾遥", "程野")) == {
        "录音机": "顾遥", "工具包": "程野"
    }


def test_silent_actor_turn_is_retained_for_writer_choice():
    turns = [
        dict(id=1, actor="沈郁", line="", action="", mode="silent", intent="沉默", whisper=False),
        dict(id=2, actor="裴宜", line="你不说也行。", action="", mode="speak", intent="让步", whisper=False),
    ]
    record = team.SelectionNotes(keep=[1, 2], cut=[], change="她等了一会儿", unfinished="")
    usable = team._moments(turns, record)
    assert [row["id"] for row in usable] == [1, 2]


def test_scene_ledger_does_not_force_an_unselected_bystander_into_the_chapter():
    turns = [
        dict(id=1, actor="沈郁", to="裴宜", reply_to_id=None, line="你还要等吗？", action="", whisper=False),
        dict(id=2, actor="裴宜", to="沈郁", reply_to_id=1, line="我没说要走。", action="", whisper=False),
        dict(id=3, actor="林未", to="", line="我去外面。", action="拿起伞", whisper=False),
    ]
    record = team.SelectionNotes(keep=[1, 2], cut=[], change="两人继续留下", unfinished="")
    usable = team._moments(turns, record)
    assert [row["id"] for row in usable] == [1, 2]


def test_dynamic_actor_scheduler_follows_the_addressed_person_and_allows_replies():
    class Routed(Model):
        def chat(self, system, user, **kwargs):
            data = json.loads(user)
            self.seen.append((system, data))
            self.last_usage = {"prompt_tokens": 10, "completion_tokens": 8}
            if system.startswith(team.DIRECT):
                return json.dumps(dict(pressure="关门", pivot="留下还是走", wants=CUES), ensure_ascii=False)
            if system.startswith(team.WORLD):
                return json.dumps(dict(limits=[], texture="雨声"), ensure_ascii=False)
            if system.startswith(team.COORDINATE):
                return json.dumps(dict(visible="屋檐下", order=CUES), ensure_ascii=False)
            if system.startswith(team.PERFORM):
                me = data["self"]["name"]
                target = CAST[1] if me == CAST[0] else CAST[0] if me == CAST[1] and not data["heard"][-1].get("reply_to_id") else ""
                return json.dumps(dict(to=target, line=f"我听见{me}了。", action="", private="",
                                       intent="回答", mode="speak", whisper=False), ensure_ascii=False)
            if system.startswith(team.RECORD):
                return json.dumps(dict(keep=[1, 2, 3, 4], cut=[], change="有人接住了话", unfinished=""), ensure_ascii=False)
            if system.startswith(tuple(team.NOTES.values())):
                return json.dumps(dict(notes=[]), ensure_ascii=False)
            raise AssertionError(system)

    model = Routed()
    _, (block, report) = finish(team.perform(team.Team(model, CAST), SCENE, {}, chapter_state.Ledger(1)))
    actors = [data["self"]["name"] for system, data in model.seen if system.startswith(team.PERFORM)]
    assert actors[:2] == [CAST[0], CAST[1]]
    assert CAST[0] in actors[2:]
    assert CAST[2] in actors
    assert report["turns"] > len(CAST)
    assert report["turns"] <= team.budget(len(CAST))["actors"] + team.budget(len(CAST))["follow_up_calls"]
    assert report["directed_replies"] >= 1
    assert report["responded_actors"] == list(CAST)
    assert report["speaking_actors"] == list(CAST)
    assert '"reply_to_id":' in block


def test_secret_in_public_stage_does_not_reach_an_actor_or_writer():
    class Careless(Model):
        def chat(self, system, user, **kwargs):
            if system.startswith(team.COORDINATE):
                return json.dumps(dict(visible="新通知上写着戏票是假的", order=CUES))
            return super().chat(system, user, **kwargs)
    model = Careless()
    runtime = {"characters": [{"name": "沈郁", "known_facts": ["戏票是假的"]}]}
    _, (block, report) = finish(team.perform(team.Team(model, CAST), SCENE, runtime, chapter_state.Ledger(1)))
    assert not block and report["status"] == "fallback" and report["failed_tasks"] == ["协调"]
    assert not any(system.startswith(team.PERFORM) for system, _ in model.seen)


def test_actor_recalls_old_prop_and_promise_among_fifty_chapters_of_other_news():
    ledger = chapter_state.Ledger(1)
    old = "沈郁拿着铜钥匙。\n沈郁答应裴宜留最后一排座位。\n沈郁看见后门已封死。"
    ledger.apply(chapter_state.Changes(events=[
        chapter_state.Event(kind="持有", actor="沈郁", value="铜钥匙", paragraphs=[1]),
        chapter_state.Event(kind="约定", actor="沈郁", other="裴宜", value="留最后一排座位", paragraphs=[2]),
        chapter_state.Event(kind="获知", actor="沈郁", value="后门已封死", paragraphs=[3]),
    ]), old, 1)
    for n in range(2, 51):
        ledger.apply(chapter_state.Changes(events=[
            chapter_state.Event(kind="持有", actor="沈郁", value=f"发票{n}号", paragraphs=[1]),
            chapter_state.Event(kind="获知", actor="沈郁", value=f"第{n}场取消", paragraphs=[2]),
        ]), f"沈郁收好发票{n}号。\n沈郁听到第{n}场取消。", n)
    scene = "沈郁用铜钥匙开门，裴宜问起留最后一排座位的事。后门已封死。林未打算趁机离开。"
    person = team._memory(ledger, {}, "沈郁", CAST, scene)
    assert "铜钥匙" in person["holding"] and "后门已封死" in person["knows"]
    assert len(person["holding"]) == len(person["knows"]) == 5
    assert {r["id"] for r in person["experiences"]} >= {"#1.1", "#1.2", "#1.3"}
    assert "林未打算" not in str(person)
    assert not team._memory(ledger, {}, "林未", CAST, scene)
    assert "后门已封死" not in str(team._memory(ledger, {}, "裴宜", CAST, scene))


def test_long_ensemble_payloads_preserve_the_actors_reply_without_mutating_history():
    model = Model()
    agent = team.Actor("沈郁", {k: "卡" * 180 for k in ("recent_actions", "state", "identity", "relationships")},
                       {"earlier": ["早" * 140] * 4, "experiences": ["事" * 120] * 5,
                        "addresses": ["称" * 90] * 5, "knows": ["知" * 72] * 5, "speech": ["声" * 170] * 3,
                        "holding": ["物" * 72] * 5}, "问一句话")
    for i in range(15):
        agent.hear(dict(id=i + 1, actor="裴宜" if i else "沈郁", line="等" * 90, action="转" * 64, to="", whisper=False))
    for k in ("voice", "sample_lines", "current_goal", "boundary", "motivation", "personality", "known_facts"):
        agent.card[k] = "别" * 180
    agent.respond(team.Team(model, CAST), "旧剧院")
    system, data = model.seen[0]
    assert len(system) + len(team._json(data)) <= team.INPUT_CHARS
    assert data["heard"][0]["id"] == 1 and data["heard"][-1]["id"] == 15
    assert len(agent.heard) == 15 and "earlier" in agent.memory and "recent_actions" in agent.card
    assert "voice" in data["card"] and "speech" in data["memory"] and data["last_chance"] is True
