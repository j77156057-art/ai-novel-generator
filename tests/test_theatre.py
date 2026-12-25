"""多人排演契约，尤其验证真实传给各模型的输入。"""
import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.assistant_store import list_messages
from app.db import Base, get_db
from app.generation.theatre import KIND
from app.models import AssistantMessage, Generation, Project, StoryCard
from app.routers import theatre

URL = "/api/projects/1/theatre"
ACT = dict(action="推开门", speech="等一下。", leave=False)
HOST = json.dumps(dict(consequence="风吹灭了灯", hook="灯芯是谁换的", end=False))


def actor(mark, **kwargs):
    return json.dumps({**ACT, "belief": mark, "intent": "试探"+mark, **kwargs})


def plan(owner="秋", **kwargs):
    return json.dumps({**dict(objective="查清旧信" if owner == "秋" else "找回印章", next_action="去码头找寄件簿",
                              trigger="看见邮戳", risk="会暴露行踪", signal="夜里码头亮起一盏灯"), **kwargs})


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([Project(id=1, title="海港", plot_bible={"characters": [
            dict(name="秋", card={"声纹": {"口头禅": ["快哉"]}, "能力": {"能力上限": ["不识字"]}})]}),
            Project(id=2, title="短篇", work_type="short"),
            StoryCard(id=1, project_id=1, kind="character", title="宋", fields={"speech": "极短"}),
            StoryCard(id=2, project_id=1, kind="character", title="废卡", enabled=False),
            StoryCard(id=3, project_id=2, kind="character", title="别的书"),
            StoryCard(id=4, project_id=1, kind="scene", title="码头", fields={"notes": "谜底"}),
            AssistantMessage(project_id=1, role="assistant", kind="story_active", payload={"plan":{
                "characters": [dict(name="叶", debut=3, motive="思乡", desire="回家", flaw="胆怯", change="大结局"),
                               dict(name="秋", debut=1, motive="等待", desire="相聚", flaw="怕冷", change="大结局")]}})])
    app = FastAPI()
    app.include_router(theatre.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep
    provider = Mock()
    monkeypatch.setattr(theatre, "get_assistant_provider", lambda: provider)
    with TestClient(app) as http:
        yield http, factory, provider
    engine.dispose()


def start(http, indices=(0, 1)):
    cards = http.get(URL).json()["cards"]
    seats = [dict(key=cards[i]["key"], version=cards[i]["version"], secret=f"secret{i}",
                  boundary=f"boundary{i}", goal=f"goal{i}") for i in indices]
    return dict(request_id=uuid4().hex, opening=dict(chapter=1, place="北港", conflict="最后一班船", seats=seats))


def play(http, **data):
    r = http.post(URL, json={"request_id": uuid4().hex, **data})
    assert r.is_success, r.text
    return r.json()


def test_private_inputs_and_replay(env):
    http, factory, provider = env
    data = start(http)
    provider.chat.side_effect = [actor("A信念"), actor("B信念"), HOST, actor("再试"), HOST]
    first = play(http, **data)
    assert play(http, **data) == first
    assert http.post(URL, json=dict(data, event="换一个")).status_code == 409
    assert provider.chat.call_count == 3
    a, b, host = [c.args[1] for c in provider.chat.call_args_list]
    assert "快哉" in a and "不识字" in a and "极短" not in a
    assert "极短" in b and "快哉" not in b and "A信念" not in b and "推开门" in b
    for key in ("secret", "boundary", "goal"):
        assert key+"0" in a and key+"1" not in a and key+"1" in b and key+"0" not in b
        assert key not in host
    assert all(x not in host for x in ["信念", "极短", "快哉", "memory"])
    tid = first["summary"]["id"]
    more = play(http, parent_id=tid, player="宋", move=dict(ACT, action="抬头", speech=""))
    assert more["rounds"][1]["moves"][0]["speech"] == ""
    assert more["rounds"][1]["memories"][0]["name"] == "秋"
    prompt = provider.chat.call_args_list[3].args[1]
    assert "A信念" in prompt and "B信念" not in prompt and "抬头" in prompt
    assert "灯芯是谁换的" not in prompt
    assert http.get(f"/api/projects/2/theatre/{tid}").status_code == 404
    assert http.post("/api/projects/2/theatre", json=dict(parent_id=tid, request_id="crossbook")).status_code == 404
    with factory() as db:
        assert not list_messages(db, 1)
        assert db.scalar(select(Generation)) is None
        assert not db.get(Project, 1).outline


def test_plans_are_private_idempotent_and_selectable(env):
    http, factory, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"), HOST, plan("秋"), plan("宋")]
    first = play(http, **start(http))
    request = dict(request_id=uuid4().hex, source=first["summary"]["id"], horizon=5, focus="谁先找到寄件簿")
    result = http.post(URL + "/plans", json=request)
    assert result.is_success, result.text
    assert len(result.json()["plans"]) == 2
    assert provider.chat.call_count == 5
    one = result.json()["plans"][0]
    assert one["owner"] == "秋" and one["horizon"] == 5
    assert "secret" not in str(result.json())
    assert http.post(URL + "/plans", json=request).json() == result.json()
    assert provider.chat.call_count == 5
    assert http.post(URL + "/plans", json={**request, "focus":"另一件事"}).status_code == 409
    detail = http.get(f"{URL}/{first['summary']['id']}").json()
    assert detail["plans"] == result.json()["plans"]
    assert not detail["scene"].get("plans")
    assert "查清旧信" not in str(http.get(URL).json())
    scene = start(http)
    scene["opening"]["chapter"] = 4
    scene["opening"]["continuity"] = {"source":first["summary"]["id"], "keep":[],
                                      "plan_ids":[one["id"]]}
    provider.chat.side_effect = [actor("接续甲"), actor("接续乙"), HOST]
    next_scene = play(http, **scene)
    assert next_scene["scene"]["plans"] == [one]
    assert "查清旧信" in provider.chat.call_args_list[-3].args[1]
    projected = json.loads(provider.chat.call_args_list[-3].args[1])["plans"][0]
    assert projected["planned_at"] == "北港" and projected["planned_in_chapter"] == 1
    assert "signal" not in projected
    assert all("查清旧信" not in c.args[1] for c in provider.chat.call_args_list[-2:])
    assert all("找回印章" not in c.args[1] for c in provider.chat.call_args_list[-3:])
    assert "plans" not in json.loads(provider.chat.call_args_list[-1].args[1])
    with factory() as db:
        assert not list_messages(db, 1)


def test_plan_failure_does_not_write_partial_plans(env):
    http, factory, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"), HOST, plan("秋"), "坏 JSON", "坏 JSON"]
    first = play(http, **start(http))
    response = http.post(URL + "/plans", json=dict(request_id=uuid4().hex, source=first["summary"]["id"], horizon=4))
    assert response.status_code == 502
    assert provider.chat.call_count == 6
    with factory() as db:
        assert db.scalar(select(AssistantMessage).where(AssistantMessage.kind == "theatre_plan")) is None


def test_plan_only_sees_personal_experience_until_departure(env):
    http, _, provider = env
    data = start(http, (0, 1, 2))
    data["opening"]["chapter"] = 3
    provider.chat.side_effect = [
        actor("秋的误解", leave=True), actor("宋的判断", speech="钥匙在我手里"), actor("叶的判断"), HOST,
        actor("叶的意图"), actor("宋的意图"), HOST, plan(), plan("宋"), plan("叶")]
    root = play(http, **data, event="门铃响")
    last = play(http, parent_id=root["summary"]["id"], event="船离岸")
    request = dict(request_id=uuid4().hex, source=last["summary"]["id"], horizon=4, focus="船票")
    assert http.post(URL+"/plans", json=dict(request, horizon=2)).status_code == 422
    assert http.post(URL+"/plans", json=dict(request, focus="secret0")).status_code == 422
    assert http.post("/api/projects/2/theatre/plans", json=request).status_code == 404
    assert http.post(URL+"/plans", json=request).is_success
    a, b, c = [call.args[1] for call in provider.chat.call_args_list[7:]]
    assert all(x in a for x in ("门铃响", "秋的误解", "试探秋的误解", "船票", "secret0"))
    assert all(x not in a for x in ("钥匙", "船离岸", "风吹灭", "宋的判断", "secret1"))
    assert all(x in b for x in ("宋的判断", "船离岸", "钥匙", "宋的意图", "风吹灭"))
    assert all(x not in b+c for x in ("秋的误解", "secret0", "查清旧信"))
    assert "灯芯是谁换的" not in a+b+c


def test_restage_with_an_older_plan_and_reject_invalid_selections(env):
    http, _, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"), HOST, plan(), plan("宋"),
                                 plan(risk="错过末班船"), plan("宋"), actor("甲"), actor("乙"), HOST]
    first = play(http, **start(http))
    source = first["summary"]["id"]
    def generate():
        return http.post(URL+"/plans", json=dict(request_id=uuid4().hex, source=source, horizon=4)).json()["plans"][0]

    old, new = generate(), generate()
    assert old["id"] != new["id"]
    assert http.get(f"{URL}/{source}").json()["plans"][0] == new
    other = play(http, parent_id=source)
    for prior, ids, chapter, seats, status in [
        (other, [old["id"]], 3, (0, 1), 422),
        (first, ["0"*64], 3, (0, 1), 422),
        (first, [old["id"], old["id"]], 3, (0, 1), 422),
        (first, [old["id"], new["id"]], 3, (0, 1), 422),
        (first, [old["id"]], 5, (0, 1), 409),
        (first, [old["id"]], 3, (1, 2), 409),
        (first, [old["id"]], 3, (3, 1), 409),
    ]:
        data = transition(http, prior, [], chapter, seats)
        data["opening"]["continuity"]["plan_ids"] = ids
        assert http.post(URL, json=data).status_code == status
    assert provider.chat.call_count == 10
    data = transition(http, first, [first["recollections"][0]["id"]], 4)
    data["opening"]["continuity"]["plan_ids"] = [old["id"]]
    provider.chat.side_effect = [actor("接续"), actor("接续"), HOST]
    assert play(http, **data)["scene"]["plans"] == [old]
    assert play(http, **data)["scene"]["plans"] == [old]
    assert provider.chat.call_count == 13


@pytest.mark.parametrize("invalid", [plan(risk="会泄露secret0"), plan(card="card:1"), plan(signal="")])
def test_plan_requires_original_content_and_server_identity(env, invalid):
    http, _, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"), HOST, invalid, plan(), plan("宋")]
    first = play(http, **start(http))
    request = dict(request_id=uuid4().hex, source=first["summary"]["id"], horizon=1)
    result = http.post(URL+"/plans", json=request).json()
    assert provider.chat.call_count == 6
    assert "secret0" not in str(result)
    assert result["plans"][0]["card"] == "bible:0"


def test_sources_and_snapshot(env):
    http, factory, provider = env
    lobby = http.get(URL).json()
    assert [c["name"] for c in lobby["cards"]] == ["秋", "宋", "叶", "秋"]
    assert "大结局" not in str(lobby) and lobby["places"] == ["码头"]
    assert http.get("/api/projects/2/theatre").json()["short"]
    assert http.post(URL, json=start(http, (0, 3))).status_code == 422
    assert http.post(URL, json=start(http, (0, 2))).status_code == 409
    data = start(http)
    assert http.post("/api/projects/2/theatre", json=data).status_code == 409
    provider.chat.side_effect = [actor("秋"), actor("宋"), HOST, actor("宋"), HOST]
    old = play(http, **data)
    with factory.begin() as db:
        db.get(StoryCard, 1).fields = {"speech": "长篇大论"}
    assert http.post(URL, json=dict(data, request_id="newscene")).status_code == 409
    play(http, parent_id=old["summary"]["id"], player="秋", move=ACT)
    assert "极短" in provider.chat.call_args_list[3].args[1]


def test_bible_debut_also_applies_to_synced_card(env):
    http, factory, provider = env
    with factory.begin() as db:
        db.get(Project, 1).plot_bible = {"characters": [dict(name="宋", first_chapter="第三章")]}
    assert [c["debut"] for c in http.get(URL).json()["cards"][:2]] == [3, 3]
    assert http.post(URL, json=start(http, (1, 3))).status_code == 409
    provider.chat.assert_not_called()


def test_fork_and_leave(env):
    http, _, provider = env
    data = start(http, (0, 1, 2))
    data["opening"]["chapter"] = 3
    provider.chat.side_effect = [actor("宋"), actor("叶"), HOST, actor("宋", leave=True), actor("叶"), HOST,
                                 actor("宋"), actor("叶"), HOST]
    root = play(http, **data, player="秋", move=dict(ACT, leave=True))["summary"]["id"]
    child = dict(parent_id=root, request_id="longname")
    for invalid in (dict(player="宋"), dict(move=ACT), dict(player="秋", move=ACT), dict(opening=data["opening"])):
        assert http.post(URL, json={**child, **invalid}).status_code == 422
    end = play(http, parent_id=root, event="分支甲")
    assert end["summary"]["end"]
    assert http.post(URL, json=dict(child, parent_id=end["summary"]["id"])).status_code == 409
    branch = play(http, parent_id=root, event="分支乙")
    assert "分支甲" not in str(branch) and not branch["summary"]["end"]
    assert "分支甲" not in provider.chat.call_args_list[-2].args[1]
    assert [m["name"] for m in branch["rounds"][-1]["moves"]] == ["叶", "宋"]
    assert http.get(URL+"/"+str(end["summary"]["id"])).json() == end


@pytest.mark.parametrize("bad", ["bad", actor("记忆", speech="secret1"), actor("记忆", name="代演"),
                                 actor("记忆", action=" "), RuntimeError("private")])
def test_failure_keeps_no_partial_turn(env, bad):
    http, factory, provider = env
    provider.chat.side_effect = [actor("秋"), bad, bad]
    response = http.post(URL, json=start(http))
    assert response.status_code == 502
    assert "private" not in response.text and "secret" not in response.text
    with factory() as db:
        assert db.scalar(select(AssistantMessage).where(AssistantMessage.kind == KIND)) is None



SHIFT = dict(target="秋", direction="戒备", quote="推开门", reason="不再信他的承诺")


def transition(http, prior, keep, chapter=3, indices=(0, 1)):
    data = start(http, indices)
    data["opening"].update(place="邮局", chapter=chapter,
                           continuity=dict(source=prior["summary"]["id"], keep=keep))
    return data


def test_next_scene_only_transfers_selected_memories(env):
    http, factory, provider = env
    provider.chat.side_effect = [actor("私人误解甲"), actor("私人误解乙", shift=SHIFT), HOST,
                                 actor("新甲"), actor("新乙"), HOST, actor("再甲"), actor("再乙"), HOST]
    first = play(http, **start(http))
    items = first["recollections"]
    shift = next(x for x in items if x["kind"] == "shift")
    assert shift["evidence_turn"] == first["summary"]["id"]
    assert shift["target"] == "秋" and shift["owner"] == "宋"
    keep = [x["id"] for x in items if x["kind"] in ("belief", "shift")]
    data = transition(http, first, keep)
    second = play(http, **data)
    assert play(http, **data) == second and provider.chat.call_count == 6
    assert second["summary"]["parent_id"] is None and len(second["rounds"]) == 1
    assert second["scene"]["previous"]["id"] == second["summary"]["previous_id"] == first["summary"]["id"]
    a, b, host = [c.args[1] for c in provider.chat.call_args_list[3:6]]
    assert "私人误解甲" in a and "私人误解乙" not in a and "戒备" not in a
    assert "私人误解乙" in b and "私人误解甲" not in b and SHIFT["reason"] in b
    assert "试探私人" not in b and "风吹灭" not in b
    assert "私人" not in host and "戒备" not in host and "past" not in host
    third = play(http, **transition(http, second, [shift["id"]]))
    assert third["scene"]["retained"] == [shift]
    assert "私人误解" not in provider.chat.call_args_list[-2].args[1]
    assert "戒备" in provider.chat.call_args_list[-2].args[1]
    assert "私人误解" not in str(http.get(URL).json())
    with factory() as db:
        assert not list_messages(db, 1) and not db.get(Project, 1).outline


def test_memory_rejects_cross_branch_future_and_invalid_sources(env):
    http, _, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"), HOST]*3
    opening = start(http)
    opening["opening"]["chapter"] = 3
    root = play(http, **opening)
    a, b = [play(http, parent_id=root["summary"]["id"]) for _ in range(2)]
    item = a["recollections"][-1]["id"]
    for body, code in [
        (transition(http, b, [item]), 422), (transition(http, a, [item, item]), 422),
        (transition(http, a, [item], 2), 409), (transition(http, a, []), 422),
        (transition(http, {"summary": {"id": 9999}}, [item]), 404),
    ]:
        assert http.post(URL, json=body).status_code == code
    with_source = transition(http, a, [item])
    assert http.post("/api/projects/2/theatre", json=with_source).status_code == 409
    assert provider.chat.call_count == 9


def test_absent_character_returns_without_gaining_new_knowledge(env):
    http, _, provider = env
    provider.chat.side_effect = [actor("旧事", leave=True), actor("宋"), HOST,
                                 actor("中间"), actor("叶"), HOST, actor("秋"), actor("宋"), HOST]
    first = play(http, **start(http))
    private = [x for x in first["recollections"] if x["owner"] == "秋"]
    assert first["summary"]["end"] and "outcome" not in {x["kind"] for x in private}
    keep = [x["id"] for x in private]
    second = play(http, **transition(http, first, keep, indices=(1, 2)))
    assert all("旧事" not in c.args[1] for c in provider.chat.call_args_list[3:])
    play(http, **transition(http, second, keep))
    assert "旧事" in provider.chat.call_args_list[-3].args[1]
    assert "中间" not in provider.chat.call_args_list[-3].args[1]


def test_identity_change_does_not_grant_memories(env):
    http, factory, provider = env
    provider.chat.side_effect = [actor("秋"), actor("隐情"), HOST]*2
    first = play(http, **start(http))
    keep = [x["id"] for x in first["recollections"] if x["owner"] == "宋"]
    with factory.begin() as db:
        db.get(StoryCard, 1).fields = {"speech": "换人"}
    play(http, **transition(http, first, keep))
    assert json.loads(provider.chat.call_args_list[-2].args[1])["past"] == []


@pytest.mark.parametrize("wrong", [dict(quote="从未说过的话"), dict(target="宋"), dict(target="陌生人")])
def test_relationship_requires_observable_evidence(env, wrong):
    http, _, provider = env
    bad = actor("误解", shift={**SHIFT, **wrong})
    provider.chat.side_effect = [actor("秋"), bad, bad]
    assert http.post(URL, json=start(http)).status_code == 502
    assert not http.get(URL).json()["history"]


def test_previous_round_evidence_and_maximum(env):
    http, _, provider = env
    provider.chat.side_effect = [actor("秋"), actor("宋"), HOST, actor("宋", shift=SHIFT), actor("秋"), HOST,
                                 actor("秋"), actor("宋"), HOST, actor("宋"), actor("秋"), HOST]
    root = play(http, **start(http))
    tip = root
    for _ in range(3):
        tip = play(http, parent_id=tip["summary"]["id"])
    shift = next(x for x in tip["recollections"] if x["kind"] == "shift")
    assert shift["evidence_turn"] == root["summary"]["id"]
    keep = [x["id"] for x in tip["recollections"] if x["owner"] == "秋"]
    assert http.post(URL, json=transition(http, tip, keep)).status_code == 422



def test_private_note_never_transferred_verbatim(env):
    http, _, provider = env
    provider.chat.side_effect = [actor("secret0"), actor("宋", shift=dict(SHIFT, reason="记得secret1")), HOST]
    result = play(http, **start(http))
    assert "secret" not in str(result["recollections"])
    assert "secret0" in str(result["rounds"][0]["memories"])


@pytest.mark.parametrize("mode", ["tavern", "adventure", "tabletop"])
def test_player_modes_lock_identity_and_store_outcomes(env, mode, monkeypatch):
    http, _, provider = env
    data = start(http)
    data["opening"]["mode"] = mode
    assert http.post(URL, json=data).status_code == 422
    roll = Mock(return_value=11)
    monkeypatch.setattr(theatre.stage.secrets, "randbelow", roll)
    choices = ["问船期", "去窗口", "藏起信"]
    host = json.dumps({**json.loads(HOST), "choices":choices}) if mode=="adventure" else HOST
    provider.chat.side_effect = [actor("私人"), host]
    result = play(http, **data, player="秋", move=ACT)
    assert result == play(http, **data, player="秋", move=ACT)
    assert result["summary"]["mode"] == result["scene"]["mode"] == mode
    assert http.get(URL).json()["history"][0]["mode"] == mode
    tid = result["summary"]["id"]
    assert http.post(URL, json=dict(request_id=uuid4().hex, parent_id=tid, player="宋", move=ACT)).status_code == 422
    assert provider.chat.call_count == 2
    context = json.loads(provider.chat.call_args_list[-1].args[1])
    assert context["player"] == "秋" and "私人" not in str(context)
    if mode == "tabletop":
        roll.assert_called_once_with(20)
        assert result["rounds"][0]["check"] == context["check"] == dict(roll=12,difficulty=12,success=True)
    elif mode == "adventure":
        assert result["rounds"][0]["choices"] == choices
    else:
        assert "交谈" in provider.chat.call_args_list[-1].args[0]


def test_simulation_carries_public_state_until_deadline(env):
    http, _, provider = env
    data = start(http)
    data["opening"]["mode"] = "simulation"
    assert http.post(URL, json=dict(data, player="秋", move=ACT)).status_code == 422
    provider.chat.side_effect = [x for i in range(6) for x in
        (actor("甲"), actor("乙"), json.dumps({**json.loads(HOST), "state":f"余票{5-i}"}))]
    for i in range(6):
        result = play(http, **data)
        assert result["rounds"][-1]["state"] == f"余票{5-i}"
        for call in provider.chat.call_args_list[-3:]:
            context = json.loads(call.args[1])
            public = context.get("public", context)
            assert public["period"] == i+1 and public["previous_state"] == (f"余票{6-i}" if i else "")
        data = dict(parent_id=result["summary"]["id"])
    assert result["summary"]["end"] and "六个时段" in result["rounds"][-1]["reason"]
    assert http.post(URL, json=dict(data,request_id=uuid4().hex)).status_code == 409


# ── 世界状态引擎（B2 注入 + B9 校验 + B3 继承） ───────────────────────────


def _host(*changes, **extra):
    return json.dumps(dict(consequence="风吹灭了灯", hook="灯芯是谁换的",
                           end=False, changes=list(changes), **extra))


def _change(kind, target, after, reason="本轮行动"):
    return dict(kind=kind, target=target, before="", after=after, reason=reason)


def test_world_state_injected_and_item_survives_twenty_rounds(env):
    """V2：第 1 轮获得的道具，第 20 轮的 public['world_state'] 仍含它。"""
    http, factory, provider = env
    with factory.begin() as db:
        db.add(StoryCard(id=50, project_id=1, kind="item", title="旧船票", fields={}))
    data = start(http)
    replies = [actor("甲"), actor("乙"), _host(_change("item", "旧船票", "两张", "捡到"))]
    for i in range(2, 21):
        replies += [actor(f"甲{i}"), actor(f"乙{i}"),
                    _host(_change("scene", f"地点{i}", "变化"))]
    provider.chat.side_effect = replies
    tip = play(http, **data)
    for _ in range(19):
        tip = play(http, parent_id=tip["summary"]["id"])
    assert len(tip["rounds"]) == 20
    context = json.loads(provider.chat.call_args_list[-1].args[1])
    assert context["world_state"]["item"]["旧船票"] == {
        "after": "两张", "reason": "捡到", "since_turn": tip["rounds"][0]["id"]}
    assert tip["world_state"]["objects"]["item"]["旧船票"]["after"] == "两张"
    assert tip["world_state"]["turn_count"] == 20


def test_unknown_object_changes_are_dropped_with_readable_reason(env):
    """V3：未知对象被丢弃，回合照常落库，payload 里有可读原因。"""
    http, _, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        _host(_change("item", "万能钥匙", "一把", "模型凭空给出"),
              _change("scene", "北港", "夜色已深", "船离岸")),
    ]
    result = play(http, **start(http))
    dropped = result["rounds"][0]["dropped"]
    assert len(dropped) == 1
    assert dropped[0]["target"] == "万能钥匙"
    assert dropped[0]["accepted"] is False
    assert "unknown_item" in dropped[0]["reject_reason"]
    assert "万能钥匙" in dropped[0]["reject_reason"]
    # 被拒的条目只进 ledger（可审计），绝不污染权威快照 objects。
    assert "万能钥匙" not in json.dumps(result["world_state"]["objects"], ensure_ascii=False)
    assert result["world_state"]["objects"]["scene"]["北港"]["after"] == "夜色已深"


def test_changes_containing_a_seat_secret_are_dropped(env):
    """R7：世界状态是跨轮权威事实，混入秘密会持续泄漏。"""
    http, _, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        _host(_change("character", "秋", "secret0", "说漏嘴"),
              _change("character", "宋", "站在门口", "走进来")),
    ]
    result = play(http, **start(http))
    assert [d["target"] for d in result["rounds"][0]["dropped"]] == ["秋"]
    assert "contains_secret" in result["rounds"][0]["dropped"][0]["reject_reason"]
    # 秘密不能留在 world_state 的任何一处，包括 ledger / dropped 审计留痕。
    assert "secret0" not in json.dumps(result["world_state"], ensure_ascii=False)
    assert result["world_state"]["objects"]["character"]["宋"]["after"] == "站在门口"


def test_structured_quantity_is_computed_by_the_engine(env):
    """V5：模型只声明「获得 / 消耗几个」，余额由引擎算，透支被拒。"""
    http, factory, provider = env
    with factory.begin() as db:
        db.add(StoryCard(id=51, project_id=1, kind="item", title="旧船票", fields={}))
    data = start(http)
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        _host(dict(kind="item", target="旧船票", before="", after="两张", reason="买到",
                   op="gain", qty=2, unit="张", owner="秋")),
    ]
    root = play(http, **data)
    assert root["world_state"]["objects"]["item"]["旧船票"]["after"] == {
        "name": "旧船票", "qty": 2, "unit": "张", "owner": "秋"}
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        _host(dict(kind="item", target="旧船票", before="", after="三张", reason="送人",
                   op="lose", qty=3, unit="张")),
    ]
    second = play(http, parent_id=root["summary"]["id"])
    assert second["world_state"]["objects"]["item"]["旧船票"]["after"]["qty"] == 2
    assert "insufficient" in second["rounds"][-1]["dropped"][0]["reject_reason"]


def test_next_scene_inherits_world_state_seed(env):
    """B3：跨场继承快照 + 血缘，不带 ledger；章节约束沿用既有 409。"""
    http, factory, provider = env
    with factory.begin() as db:
        db.add(StoryCard(id=52, project_id=1, kind="item", title="旧船票", fields={}))
    opening = start(http)
    opening["opening"]["chapter"] = 3
    provider.chat.side_effect = [
        actor("甲"), actor("乙"), _host(_change("item", "旧船票", "两张", "捡到"))]
    first = play(http, **opening)
    keep = [x["id"] for x in first["recollections"] if x["kind"] in ("belief", "shift")]
    data = transition(http, first, keep, chapter=4)
    provider.chat.side_effect = [actor("接续甲"), actor("接续乙"), HOST]
    second = play(http, **data)
    seed = second["scene"]["world_state_seed"]
    assert seed["version"] == "play-world-v1"
    assert seed["from_turn_id"] == first["summary"]["id"]
    assert seed["inherited_at_chapter"] == 4
    assert "ledger" not in seed
    entry = seed["objects"]["item"]["旧船票"]
    assert entry["origin"] == "inherited"
    assert entry["reason"].startswith("继承自第 3 场：")
    assert second["world_state"]["objects"]["item"]["旧船票"]["after"] == "两张"
    # 既有章节约束一行未改：更早的章节仍然 409。
    earlier = transition(http, first, keep, chapter=2)
    assert http.post(URL, json=earlier).status_code == 409


def test_world_state_warning_is_injected_after_a_mass_rejection(env):
    """QA-F3（ARCH §3.5.3）：上一轮丢弃率 > 50% 且 changes ≥ 4 → 下一轮提示词带警告。"""
    http, _, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        _host(_change("item", "万能钥匙", "一把"), _change("item", "黑名单", "一张"),
              _change("item", "假船票", "三张"), _change("scene", "北港", "夜色已深")),
        actor("甲"), actor("乙"), HOST,
    ]
    root = play(http, **start(http))
    assert len(root["rounds"][0]["dropped"]) == 3
    play(http, parent_id=root["summary"]["id"])
    context = json.loads(provider.chat.call_args_list[-1].args[1])
    warning = context["world_state_warning"]
    assert "3 条状态变化未通过校验" in warning
    assert "unknown_item" in warning
    assert "不要凭空添加" in warning


def test_world_state_warning_is_absent_below_the_threshold(env):
    """双向：丢弃率没到 50%（或 changes < 4）时不注入警告。"""
    http, _, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        _host(_change("item", "万能钥匙", "一把"), _change("scene", "北港", "夜色已深")),
        actor("甲"), actor("乙"), HOST,
    ]
    root = play(http, **start(http))
    assert len(root["rounds"][0]["dropped"]) == 1
    play(http, parent_id=root["summary"]["id"])
    context = json.loads(provider.chat.call_args_list[-1].args[1])
    assert "world_state_warning" not in context


def test_b3_o2_warning_does_not_emit_empty_punctuation():
    """B3-O2：`reject_reason` 为空时不该拼出「：；；」这种不可读文案。"""
    from app.generation import theatre as stage

    rounds = [{"changes": [{} for _ in range(4)],
               "dropped": [{"reject_reason": ""} for _ in range(3)]}]
    warning = stage.world_state_warning(rounds)
    assert "：；" not in warning and "；；" not in warning
    assert warning.endswith("请只对 world_state 里已经出现的对象做变更，不要凭空添加人物、道具或规则。")

    with_reason = [{"changes": [{} for _ in range(4)],
                    "dropped": [{"reject_reason": "unknown_item：道具卡里没有「钥匙」"},
                                {"reject_reason": ""},
                                {"reject_reason": "   "}]}]
    readable = stage.world_state_warning(with_reason)
    assert "unknown_item" in readable
    assert "；；" not in readable and "：；" not in readable


# ── B16 / B17：地图与场景移动 ─────────────────────────────────────────────


def test_scene_cards_are_frozen_into_place_nodes_not_engine_cards(env):
    """B17：`place_nodes` 冻结在根行，**不进 `engine_cards`**（32 张上限不动）。"""
    http, _, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"), HOST]
    root = play(http, **start(http))
    scene = root["scene"]
    assert [node["name"] for node in scene["place_nodes"]] == ["码头"]
    assert scene["place_nodes"][0]["card_id"] == 4
    assert all(card["kind"] != "scene" for card in scene["engine_cards"])


def test_round_has_no_move_key_without_a_move_and_prompt_stays_unchanged(env):
    """无移动时 `round` 不出 `move` 键；地图未声明邻接 → HOST prompt 不加约束。"""
    http, _, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"), HOST]
    result = play(http, **start(http))
    assert "move" not in result["rounds"][0]
    host_prompt = provider.chat.call_args_list[-1].args[0]
    assert "场景地图" not in host_prompt
    # 地图仍然可用（2 个节点：场景卡「码头」+ 开场地点「北港」）
    places = result["world_state"]["places"]
    assert places["current"] == "北港"
    assert set(places["nodes"]) == {"码头", "北港"}
    assert places["adjacency"] == "fallback_fully_connected"


def test_move_is_persisted_and_moves_the_current_place(env):
    """带 `move` 时 `round.move` 落库，且 `world_state.places.current` 跟着走。"""
    http, _, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        json.dumps({**json.loads(HOST), "move": {"to": "码头", "cost": 2,
                                                 "reason": "跟到码头"}}),
    ]
    result = play(http, **start(http))
    assert result["rounds"][0]["move"] == {"to": "码头", "cost": 2, "reason": "跟到码头"}
    assert result["world_state"]["places"]["current"] == "码头"
    assert result["world_state"]["places"]["spent"] == 2
    assert result["world_state"]["places"]["moves"][-1]["accepted"] is True


def test_declared_neighbours_add_the_move_rule_to_the_host_prompt(env):
    """作者写了邻接表 → HOST prompt 追加 move 约束（无邻接表时不加）。"""
    http, factory, provider = env
    with factory.begin() as db:
        card = db.get(StoryCard, 4)
        card.fields = {"notes": "谜底", "neighbors": "北港"}
    data = start(http)
    provider.chat.side_effect = [actor("甲"), actor("乙"), HOST]
    result = play(http, **data)
    host_prompt = provider.chat.call_args_list[-1].args[0]
    assert "场景地图" in host_prompt and "move" in host_prompt
    assert result["world_state"]["places"]["adjacency"] == "declared"


# ── upgrade2（U-C / T6.6）：难度档 + preview-check ────────────────────────


def test_difficulty_level_shifts_dc_and_keeps_scene_text(env, monkeypatch):
    """VC4：default → hard 后 cast/place/conflict 文本不变，只有 check.difficulty 变。"""
    http, _, provider = env
    roll = Mock(return_value=11)
    monkeypatch.setattr(theatre.stage.secrets, "randbelow", roll)

    base = start(http)
    base["opening"]["mode"] = "tabletop"
    provider.chat.side_effect = [actor("A"), HOST]
    default_turn = play(http, **base, player="秋", move=ACT)
    assert default_turn["rounds"][0]["check"] == dict(roll=12, difficulty=12, success=True)
    assert roll.call_count == 1
    assert roll.call_args.args == (20,)

    hard = start(http)
    hard["opening"]["mode"] = "tabletop"
    hard["opening"]["difficulty"] = "hard"
    provider.chat.side_effect = [actor("A"), HOST]
    hard_turn = play(http, **hard, player="秋", move=ACT)
    assert hard_turn["rounds"][0]["check"]["difficulty"] == 15
    assert hard_turn["scene"]["cast"] == default_turn["scene"]["cast"]
    assert hard_turn["scene"]["place"] == default_turn["scene"]["place"]
    assert hard_turn["scene"]["conflict"] == default_turn["scene"]["conflict"]
    assert roll.call_count == 2          # 每次 advance 恰好一次 randbelow(20)


def test_default_difficulty_stays_out_of_the_idempotency_signature(env, monkeypatch):
    """Z11：`difficulty == "default"` 不进签名 → 老请求重放不 409。"""
    http, _, provider = env
    monkeypatch.setattr(theatre.stage.secrets, "randbelow", Mock(return_value=11))
    data = start(http)
    data["opening"]["mode"] = "tabletop"
    provider.chat.side_effect = [actor("A"), HOST]
    result = play(http, **data, player="秋", move=ACT)
    assert result["scene"]["difficulty"] == "default"
    # 老客户端不带 `difficulty` 字段、新客户端带默认值 → 同一份签名（不 409）。
    explicit = json.loads(json.dumps(data))
    explicit["opening"]["difficulty"] = "default"
    replay = http.post(URL, json={**explicit, "player": "秋", "move": ACT})
    assert replay.is_success, replay.text
    assert replay.json()["summary"]["id"] == result["summary"]["id"]
    assert provider.chat.call_count == 2
    # 换成 hard 就是另一份签名 → 409（同一 request_id 不能用于另一轮排演）
    other = json.loads(json.dumps(data))
    other["opening"]["difficulty"] = "hard"
    conflict = http.post(URL, json={**other, "player": "秋", "move": ACT})
    assert conflict.status_code == 409


def test_round_progress_and_preview_check_endpoint(env, monkeypatch):
    http, factory, provider = env
    monkeypatch.setattr(theatre.stage.secrets, "randbelow", Mock(return_value=8))
    data = start(http)
    data["opening"]["mode"] = "tabletop"
    provider.chat.side_effect = [actor("A"), HOST]
    result = play(http, **data, player="秋", move=ACT)
    progress = result["rounds"][0]["progress"]
    assert [item["key"] for item in progress] == [
        "read_cards", "actor_turns", "host_verdict", "apply_state"]
    assert all(isinstance(item["ms"], int) and item["ms"] >= 0 for item in progress)

    tid = result["summary"]["id"]
    before = http.get(URL).json()["history"]
    got = http.post(f"{URL}/{tid}/preview-check", json={"actor": "秋"})
    assert got.is_success, got.text
    body = got.json()
    assert set(body) == {"difficulty", "modifier", "need", "probability", "risk"}
    assert body["need"] == body["difficulty"] - body["modifier"]
    assert 0.0 <= body["probability"] <= 1.0
    assert body["risk"] in {"low", "mid", "high"}
    # 只读：历史条数与内容都不变
    assert http.get(URL).json()["history"] == before
    # 未知角色也不会 500
    bad = http.post(f"{URL}/{tid}/preview-check", json={"actor": "查无此人"})
    assert bad.is_success and bad.json()["difficulty"] == body["difficulty"]
