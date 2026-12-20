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
                          private=f"{me}的私念", action="扶门", whisper=me == CAST[0])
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
    assert out["budget"] == dict(calls=13, max_output_tokens=12480, max_input_chars=101400, rounds=2)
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


def test_actor_isolation_two_rounds_and_writer_boundary(book):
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
    assert len(report["calls"]) == 13 and report["turns"] == 6
    assert {c["task"] for c in report["calls"]} == {"角色", *team.CREW}
    assert all(c["input_tokens"] == 10 and c["output_tokens"] == 8 for c in report["calls"])
    payloads = [d for s, d in model.seen if s.startswith(team.PERFORM)]
    assert len(payloads) == 6
    for i, data in enumerate(payloads):
        name = data["self"]["name"]
        for n in set(CAST) - {name}:
            assert n+"的声口" not in str(data) and n+"的过去" not in str(data) and n+"的私念" not in str(data)
        assert (name+"的私念" in str(data)) == (i >= 3)
        assert name+"的性格" in str(data)
        assert ("沈郁的午餐" in str(data)) == (name == "沈郁")
        assert "不传" not in str(data) and "旁白谜底" not in str(data) and SCENE not in str(data)
        assert len(data["heard"]) == i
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


def test_each_actor_keeps_private_intent_history_and_dynamic_roster_is_not_eight_person_limited():
    assert team.MAX_CAST >= 64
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
    assert payloads[1]["self"]["recent_intents"] == ["回答"]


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


@pytest.mark.parametrize("size,limit", [(2, 11), (8, 23)])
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


def test_agent_scene_removes_delivery_wording_but_preserves_plot_requirements():
    scenes = [
        ("修表铺打烊前。写成完整一章，推进到至少一个人做出可见选择。保留未解决的旧事。",
         "修表铺打烊前。推进到至少一个人做出可见选择。保留未解决的旧事。"),
        ("天刚亮，渡船收缆。写一章完整的告别或改变去向的场景，让话语和动作共同推动选择，不急着和解。",
         "天刚亮，渡船收缆。告别或改变去向的场景，让话语和动作共同推动选择，不急着和解。"),
        ("医院餐厅凌晨关灯。写一章完整的兄妹对话与行动，让他们各自承担一点责任。",
         "医院餐厅凌晨关灯。兄妹对话与行动，让他们各自承担一点责任。"),
        ("写成一整章，写到最后一段。", ""),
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
                return json.dumps(dict(keep=[1, 2, 3, 4, 5, 6], cut=[], change="人还在讨价还价", unfinished=quote))
            if system.startswith(tuple(team.NOTES.values())):
                final = json.loads(user)["turns"][-1]
                assert final["id"] == 6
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
    assert 3 <= len(packet["turns"]) <= 4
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
    turn = dict(id=1, actor=CAST[0], to=CAST[1], line=fact, action="给她看背面的涂痕", whisper=True)
    for actor in members.values():
        actor.hear(turn)
    assert members[CAST[1]].restricted == set()
    assert members[CAST[2]].restricted == {fact}
    assert fact not in str(members[CAST[2]].heard)
    assert "涂痕" not in str(members[CAST[2]].heard)
    members[CAST[2]].hear(dict(turn, whisper=False))
    assert members[CAST[2]].restricted == set()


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
