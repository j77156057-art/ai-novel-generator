# -*- coding: utf-8 -*-
"""五模式 additive 协议（跑团/酒馆/模拟/冒险）的回归与安全边界。"""
from __future__ import annotations

import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.dialog.snapshot import text_hash
from app.db import Base, get_db
from app.generation import play_world
from app.generation import theatre as stage
from app.generation.rulesets import tabletop as rules
from app.models import AssistantMessage, Project, StoryCard
from app.routers import theatre as theatre_router

URL = "/api/projects/1/theatre"
ACT = {"action": "推开门", "speech": "等一下。", "leave": False}
RULE_FIELDS = {"dc": "潜行:15,说服:10", "属性": "体魄,心智,社交", "技能": "潜行"}


def _actor_reply(mark="应声", **extra):
    return json.dumps({**ACT, "belief": mark, "intent": "试探" + mark, **extra})


def _host_reply(*changes, **extra):
    return json.dumps({
        "consequence": "风吹灭了灯", "hook": "灯芯是谁换的",
        "end": False, "changes": list(changes), **extra,
    })


class _Provider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def chat(self, system, user, **kwargs):
        self.calls.append({"system": system, "user": user})
        return self.replies.pop(0) if self.replies else ""


def _public(call) -> dict:
    data = json.loads(call["user"])
    return data.get("public", data)


def _seat(name, secret="", **profile):
    return {"name": name, "key": f"k-{name}", "version": "v", "goal": "",
            "secret": secret, "boundary": "", "profile": profile}


def _scene(mode, cast=None, cards=None, difficulty=None):
    data = {"chapter": 1, "place": "北港", "conflict": "最后一班船", "mode": mode,
            "cast": cast or [_seat("秋", 体魄=12), _seat("宋")],
            "engine_cards": list(cards or [])}
    if difficulty:
        data["difficulty"] = difficulty
    return data


def _move():
    return stage.Action(**ACT)


def _rule_card(fields=None):
    return {"id": 3, "kind": "rule", "title": "宵禁", "fields": dict(fields or RULE_FIELDS)}


@pytest.fixture
def env(monkeypatch):
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="海港"),
            StoryCard(id=1, project_id=1, kind="character", title="秋",
                      fields={"体魄": 12, "心智": 8, "技能": "潜行:2,说服:1"}),
            StoryCard(id=2, project_id=1, kind="character", title="宋",
                      fields={"体魄": 10}),
            StoryCard(id=3, project_id=1, kind="rule", title="宵禁", fields=RULE_FIELDS),
        ])
    app = FastAPI()
    app.include_router(theatre_router.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep
    provider = Mock()
    monkeypatch.setattr(theatre_router, "get_assistant_provider", lambda: provider)
    with TestClient(app) as http:
        yield http, factory, provider
    engine.dispose()


def _opening(http, *, mode="tabletop", player=None, difficulty=None, declare=None):
    cards = http.get(URL).json()["cards"][:2]
    opening = {
        "chapter": 1, "place": "北港", "conflict": "最后一班船",
        "seats": [{"key": c["key"], "version": c["version"], "goal": "",
                   "secret": "", "boundary": ""} for c in cards],
        "mode": mode,
    }
    if difficulty is not None:
        opening["difficulty"] = difficulty
    body = {"request_id": uuid4().hex, "opening": opening, "event": ""}
    if player:
        body.update(player=player, move=dict(ACT))
    if declare is not None:
        body["declare"] = declare
    return body


# ── 跑团：规则数据、选项、校验 ───────────────────────────────────────────


def test_load_rules_collects_all_skills_and_keeps_default_semantics():
    loaded = rules.load_rules([_rule_card()])
    assert loaded.skills == ("潜行", "说服")
    assert loaded.default_skill == "潜行"
    assert loaded.attributes == ("体魄", "心智", "社交")
    assert loaded.dc_table == {"潜行": 15, "说服": 10}

    declared = rules.load_rules([_rule_card({"dc": "撬锁:13,潜行:15", "技能": "潜行,说服"})])
    assert declared.skills == ("潜行", "说服", "撬锁")
    assert declared.default_skill == "潜行"

    dc_only = rules.load_rules([_rule_card({"dc": "潜行:15"})])
    assert dc_only.skills == ("潜行",)
    assert dc_only.default_skill == ""  # 旧语义：没写技能字段时仍无默认技能

    assert rules.load_rules([]).skills == ()


def test_load_actor_state_reads_initial_skills_from_profile_and_character_cards():
    # profile 的 技能/ skills 都可以作为初始值；角色卡只补缺，不覆盖 profile。
    seat = {"name": "秋", "profile": {"体魄": 12, "技能": "潜行:2,说服:1"}}
    cards = [
        {"kind": "character", "title": "秋", "fields": {"skills": {"说服": 3, "调查": 2}}},
        # 规则卡里的 skills/dc 是难度表，绝不能当角色初始等级。
        {"kind": "rule", "title": "宵禁", "fields": {"skills": {"调查": 18}}},
    ]
    state = rules.load_actor_state(seat, cards)
    assert state.attributes["体魄"] == 12
    assert state.skills == {"潜行": 2, "说服": 1, "调查": 2}

    prior = play_world.aggregate(
        [{"id": 1, "changes": [{
            "kind": "character", "target": "秋", "before": "",
            "after": {"name": "秋", "attributes": {"体魄": 12}, "skills": {"潜行": 4}},
            "reason": "检定成长", "origin": "engine",
        }]}],
        scene={"cast": [{"name": "秋"}], "engine_cards": []},
    )
    grown = rules.load_actor_state(seat, cards, prior=prior)
    assert grown.skills["潜行"] == 4  # 既有 world_state 成长优先
    assert grown.skills["说服"] == 1

    via_dict = rules.load_actor_state(
        {"name": "秋", "profile": {"skills": {"调查": 1}}}, [])
    assert via_dict.skills == {"调查": 1}


def test_check_options_and_validation_share_the_resolve_math():
    table = rules.load_rules([_rule_card()])
    state = rules.ActorState(
        name="秋", attributes={"体魄": 12, "心智": 8},
        skills={"潜行": 2, "说服": 1, "调查": 3})
    options = rules.check_options(
        actor="秋", actor_state=state, rules=table, dc_offset=3)
    assert set(options) == {
        "actor", "rules_source", "default_attribute", "default_skill",
        "difficulty_offset", "attributes", "skills",
    }
    assert options["actor"] == "秋"
    assert options["rules_source"] == "card"
    assert options["default_attribute"] == "体魄" and options["default_skill"] == "潜行"
    assert options["difficulty_offset"] == 3

    attrs = {item["name"]: item for item in options["attributes"]}
    assert list(attrs) == ["体魄", "心智", "社交"]
    assert attrs["体魄"] == {"name": "体魄", "value": 12, "modifier": 1, "missing": False}
    assert attrs["心智"] == {"name": "心智", "value": 8, "modifier": -1, "missing": False}
    assert attrs["社交"] == {"name": "社交", "value": 10, "modifier": 0, "missing": True}

    skills = {item["name"]: item for item in options["skills"]}
    # Rules.skills 在前，角色已学技能补进来；default 已在 rules.skills 内不重复。
    assert list(skills) == ["潜行", "说服", "调查"]
    assert skills["潜行"] == {"name": "潜行", "rank": 2, "modifier": 2, "difficulty": 18}
    assert skills["说服"] == {"name": "说服", "rank": 1, "modifier": 1, "difficulty": 13}
    assert skills["调查"] == {"name": "调查", "rank": 3, "modifier": 3, "difficulty": 15}

    for attr in ("体魄", "心智", "社交"):
        for skill in ("潜行", "说服", "调查"):
            preview = rules.preview_check(
                actor="秋", actor_state=state, rules=table,
                attribute=attr, skill=skill, dc_offset=3)
            resolved = rules.resolve_check(
                roll=10, actor="秋", actor_state=state, rules=table,
                attribute=attr, skill=skill, dc_offset=3)
            assert preview["modifier"] == resolved.modifier
            assert preview["difficulty"] == resolved.difficulty
            assert preview["difficulty"] == skills[skill]["difficulty"]
            assert resolved.success == (10 >= preview["need"])

    rules.validate_check_choice(
        rules=table, actor_state=state, attribute="心智", skill="调查")
    rules.validate_check_choice(
        rules=table, actor_state=state, attribute=None, skill=None)
    rules.validate_check_choice(
        rules=rules.Rules(default_skill="独门"),
        actor_state=rules.ActorState(name="秋", skills={"独门": 2}),
        attribute=None, skill="独门")
    for attr, skill in (("不存在", None), (None, "不存在"), ("", None), (None, "")):
        with pytest.raises(ValueError):
            rules.validate_check_choice(
                rules=table, actor_state=state, attribute=attr, skill=skill)


# ── 跑团：回合协议、成长、选项预览 ───────────────────────────────────────


def test_tabletop_explicit_choice_flips_verdict_and_persists_check_detail(monkeypatch):
    scene = _scene("tabletop", cast=[
        _seat("秋", 体魄=12, 心智=8, 技能="潜行:2,说服:1"),
        _seat("宋", 体魄=10),
    ], cards=[_rule_card()])
    monkeypatch.setattr(stage.secrets, "randbelow", lambda n: 9)  # roll = 10

    legacy_provider = _Provider([_actor_reply("宋"), _host_reply()])
    default = stage.advance(
        legacy_provider, scene, [], "", "秋", _move())
    assert default["check"] == {"roll": 10, "difficulty": 15, "success": False}
    assert set(default["check"]) == {"roll", "difficulty", "success"}
    assert default["check_detail"] == {
        "modifier": 3, "attribute": "体魄", "skill": "潜行", "total": 13,
        "dc_source": "dc_table", "rules_source": "card",
        "breakdown": {
            "attr_mod": 1, "skill_mod": 2, "total": 13,
            "dc_source": "dc_table", "rules_source": "card",
        },
    }
    assert "growth" not in default["check_detail"]
    assert "check_detail" not in default["memories"][0]
    # 参与角色与主持拿到的公开 check 仍精确三键。
    assert all(_public(call)["check"] == default["check"] for call in legacy_provider.calls)

    declared_provider = _Provider([_actor_reply("宋"), _host_reply()])
    explicit = stage.advance(
        declared_provider, scene, [], "", "秋", _move(),
        declare=stage.ModeDeclaration(
            tabletop=stage.TabletopDeclaration(attribute="心智", skill="说服")))
    assert explicit["check"] == {"roll": 10, "difficulty": 10, "success": True}
    assert set(explicit["check"]) == {"roll", "difficulty", "success"}
    assert explicit["check_detail"] == {
        "modifier": 0, "attribute": "心智", "skill": "说服", "total": 10,
        "dc_source": "dc_table", "rules_source": "card",
        "breakdown": {
            "attr_mod": -1, "skill_mod": 1, "total": 10,
            "dc_source": "dc_table", "rules_source": "card",
        },
        "growth": {"skill": "说服", "from": 1, "to": 2},
    }
    growth = explicit["changes"][0]
    assert growth["origin"] == "engine"
    assert growth["after"]["skills"] == {"潜行": 2, "说服": 2}
    assert all(_public(call)["check"] == explicit["check"] for call in declared_provider.calls)

    no_rules = stage.advance(
        _Provider([_actor_reply("宋"), _host_reply()]),
        _scene("tabletop"), [], "", "秋", _move())
    assert no_rules["check"] == {"roll": 10, "difficulty": 12, "success": False}
    assert no_rules["check_detail"]["attribute"] == "体魄"
    assert no_rules["check_detail"]["skill"] == ""
    assert no_rules["check_detail"]["dc_source"] == "default"
    assert no_rules["check_detail"]["rules_source"] == "default"


def test_tabletop_advance_rejects_unlisted_choice_without_calling_models(monkeypatch):
    scene = _scene("tabletop", cards=[_rule_card()])
    provider = _Provider([])
    roll_calls = []
    monkeypatch.setattr(stage.secrets, "randbelow", lambda n: roll_calls.append(n) or 9)
    with pytest.raises(ValueError, match="技能"):
        stage.advance(
            provider, scene, [], "", "秋", _move(),
            declare={"tabletop": {"skill": "不存在"}})
    assert provider.calls == []
    assert roll_calls == []
    with pytest.raises(ValueError, match="属性"):
        stage.advance(
            provider, scene, [], "", "秋", _move(),
            declare={"tabletop": {"attribute": "不存在"}})
    assert roll_calls == []
    # 非跑团模式带 declare 直接拒绝（路由同样 422）。
    with pytest.raises(HTTPException) as exc:
        stage.advance(
            _Provider([_actor_reply("宋"), _host_reply()]),
            _scene("tavern"), [], "", "秋", _move(),
            declare={"tabletop": {"attribute": "体魄"}})
    assert exc.value.status_code == 422


def test_http_tabletop_declare_check_options_and_preview_are_consistent(env, monkeypatch):
    http, factory, provider = env
    monkeypatch.setattr(stage.secrets, "randbelow", lambda n: 9)  # roll = 10
    provider.chat.side_effect = [_actor_reply("宋"), _host_reply()]
    body = _opening(
        http, player="秋",
        declare={"tabletop": {"attribute": "心智", "skill": "说服"}},
    )
    response = http.post(URL, json=body)
    assert response.is_success, response.text
    data = response.json()
    last = data["rounds"][-1]
    assert last["check"] == {"roll": 10, "difficulty": 10, "success": True}
    assert set(last["check"]) == {"roll", "difficulty", "success"}
    assert last["check_detail"]["growth"] == {"skill": "说服", "from": 1, "to": 2}
    assert "choice_details" not in last and "tavern" not in last and "simulation" not in last
    tid = data["summary"]["id"]
    calls_before = provider.chat.call_count

    options_resp = http.get(f"{URL}/{tid}/check-options", params={"actor": "秋"})
    assert options_resp.is_success, options_resp.text
    options = options_resp.json()
    assert set(options) == {
        "actor", "known_actor", "rules_source", "default_attribute", "default_skill",
        "difficulty_tier", "difficulty_offset", "attributes", "skills",
    }
    assert options["actor"] == "秋" and options["known_actor"] is True
    assert options["rules_source"] == "card"
    assert options["default_attribute"] == "体魄" and options["default_skill"] == "潜行"
    assert options["difficulty_tier"] == "default" and options["difficulty_offset"] == 0
    attrs = {item["name"]: item for item in options["attributes"]}
    assert attrs["体魄"] == {"name": "体魄", "value": 12, "modifier": 1, "missing": False}
    assert attrs["心智"] == {"name": "心智", "value": 8, "modifier": -1, "missing": False}
    assert attrs["社交"]["missing"] is True and attrs["社交"]["value"] == 10
    skills = {item["name"]: item for item in options["skills"]}
    # 上一轮成功成长已落到 world_state：说服 1→2，重新取选项应读到 2。
    assert skills["说服"] == {"name": "说服", "rank": 2, "modifier": 2, "difficulty": 10}
    assert skills["潜行"] == {"name": "潜行", "rank": 2, "modifier": 2, "difficulty": 15}
    assert provider.chat.call_count == calls_before  # 只读，不触发模型

    before = http.get(URL).json()["history"]
    preview = http.post(f"{URL}/{tid}/preview-check",
                        json={"actor": "秋", "attribute": "心智", "skill": "说服"})
    assert preview.is_success, preview.text
    assert set(preview.json()) == {"difficulty", "modifier", "need", "probability", "risk"}
    assert preview.json()["difficulty"] == skills["说服"]["difficulty"]
    assert http.get(URL).json()["history"] == before

    unknown = http.get(f"{URL}/{tid}/check-options", params={"actor": "查无此人"})
    assert unknown.is_success, unknown.text
    unknown_body = unknown.json()
    assert unknown_body["known_actor"] is False
    assert all(item["missing"] for item in unknown_body["attributes"])
    assert all(item["rank"] == 0 for item in unknown_body["skills"])
    assert http.get(URL).json()["history"] == before


def test_http_check_options_uses_scene_difficulty_tier(env, monkeypatch):
    http, _, provider = env
    monkeypatch.setattr(stage.secrets, "randbelow", lambda n: 9)
    provider.chat.side_effect = [_actor_reply("宋"), _host_reply()]
    body = _opening(http, player="秋", difficulty="hard")
    response = http.post(URL, json=body)
    assert response.is_success, response.text
    tid = response.json()["summary"]["id"]
    options = http.get(f"{URL}/{tid}/check-options", params={"actor": "秋"}).json()
    assert options["difficulty_tier"] == "hard"
    assert options["difficulty_offset"] == 3
    skills = {item["name"]: item for item in options["skills"]}
    assert skills["潜行"]["difficulty"] == 18
    assert skills["说服"]["difficulty"] == 13
    preview = http.post(f"{URL}/{tid}/preview-check",
                        json={"actor": "秋", "attribute": "体魄", "skill": "潜行"}).json()
    assert preview["difficulty"] == skills["潜行"]["difficulty"]


def test_http_invalid_declaration_is_422_before_models(env):
    http, _, provider = env
    provider.chat.side_effect = AssertionError("invalid declare must not call model")
    invalid_skill = http.post(URL, json=_opening(
        http, player="秋", declare={"tabletop": {"skill": "不存在"}}))
    assert invalid_skill.status_code == 422
    invalid_attr = http.post(URL, json=_opening(
        http, player="秋", declare={"tabletop": {"attribute": "不存在"}}))
    assert invalid_attr.status_code == 422
    non_tabletop = http.post(URL, json=_opening(
        http, mode="tavern", player="秋",
        declare={"tabletop": {"attribute": "体魄"}}))
    assert non_tabletop.status_code == 422
    # Pydantic 层就拒绝空串/未知顶层键，不触发模型。
    blank = http.post(URL, json=_opening(
        http, player="秋", declare={"tabletop": {"skill": ""}}))
    assert blank.status_code == 422
    provider.chat.assert_not_called()


def test_http_old_body_without_declare_keeps_signature_and_result(env, monkeypatch):
    http, factory, provider = env
    monkeypatch.setattr(stage.secrets, "randbelow", lambda n: 9)
    provider.chat.side_effect = [_actor_reply("宋"), _host_reply()]
    body = _opening(http, player="秋")
    first = http.post(URL, json=body)
    assert first.is_success, first.text
    second = http.post(URL, json=body)
    assert second.is_success, second.text
    assert first.json() == second.json()
    assert provider.chat.call_count == 2

    round_data = first.json()["rounds"][-1]
    assert round_data["check"] == {"roll": 10, "difficulty": 15, "success": False}
    assert round_data["check_detail"]["attribute"] == "体魄"
    assert round_data["check_detail"]["skill"] == "潜行"
    assert round_data["check_detail"]["modifier"] == 3
    assert "tavern" not in round_data and "simulation" not in round_data
    # 旧客户端没有 declare 时，服务端签名必须与升级前逐字节一致。
    parsed = theatre_router.Turn(**body)
    expected = text_hash(parsed.model_dump_json(exclude={
        "declare": True,
        "opening": {"difficulty": True, "continuity": True},
    }))
    with factory() as db:
        row = db.scalar(select(AssistantMessage).where(
            AssistantMessage.kind == stage.KIND,
            AssistantMessage.project_id == 1,
        ))
        assert row.payload["signature"] == expected


def test_http_check_options_and_detail_work_on_legacy_round_without_new_fields(env, monkeypatch):
    http, factory, provider = env
    monkeypatch.setattr(stage.secrets, "randbelow", lambda n: 9)
    provider.chat.side_effect = [_actor_reply("宋"), _host_reply()]
    response = http.post(URL, json=_opening(
        http, player="秋",
        declare={"tabletop": {"attribute": "心智", "skill": "说服"}},
    ))
    assert response.is_success, response.text
    tid = response.json()["summary"]["id"]
    # 模拟升级前的旧行：没有 check_detail/world_state，只保留旧 check 与 changes。
    with factory() as db:
        row = db.get(AssistantMessage, tid)
        payload = dict(row.payload)
        payload.pop("world_state", None)
        payload["round"] = {
            key: value for key, value in payload["round"].items()
            if key not in {"check_detail", "simulation", "tavern"}
        }
        row.payload = payload
        db.commit()

    detail = http.get(f"{URL}/{tid}")
    assert detail.is_success, detail.text
    legacy_round = detail.json()["rounds"][0]
    assert "check_detail" not in legacy_round
    assert legacy_round["check"] == {"roll": 10, "difficulty": 10, "success": True}

    options = http.get(f"{URL}/{tid}/check-options", params={"actor": "秋"})
    assert options.is_success, options.text
    body = options.json()
    assert body["known_actor"] is True
    assert body["default_skill"] == "潜行"
    # 旧行没有 world_state 时按同一分支重算，不因缺新字段报错；旧 check 仍三键。
    skills = {item["name"]: item for item in body["skills"]}
    assert skills["说服"]["rank"] == 2  # 成功成长仍在 changes 里，重算后可见
    assert skills["潜行"]["rank"] == 2


# ── writer_snapshot：旧 hash、新 check_detail、choices 不进正文 ──────────


LEGACY_SNAPSHOT_HASH = "783a208c78b2c95d760eede9ef17cea3ec9bd865e620efc58e54dd9334d4ab89"


@pytest.fixture
def snapshot_db():
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(engine)
    with session_factory() as db:
        yield db
    engine.dispose()


def _snapshot_scene(secret="TOP SECRET"):
    return {
        "chapter": 3, "place": "Lower deck", "conflict": "Stop the courier",
        "mode": "tabletop",
        "cast": [{
            "name": "Lin", "goal": "Retrieve the letter", "secret": secret,
            "boundary": "Avoid bystanders",
            "profile": {"speech": "Short lines", "personality": "Guarded"},
        }],
    }


def _legacy_round(**extra):
    data = {
        "event": "The bell rings",
        "moves": [{"name": "Lin", "action": "Blocks the gangway", "speech": "Wait.", "leave": False}],
        "memories": [{"name": "Lin", "belief": "PRIVATE BELIEF", "intent": "PRIVATE INTENT"}],
        "consequence": "The courier drops the letter",
        "hook": "BACKSTAGE HOOK", "end": False,
        "check": {"roll": 19, "difficulty": 12, "success": True},
        "choices": ["UNCHOSEN OPTION"],
    }
    data.update(extra)
    return data


def test_writer_snapshot_legacy_hash_is_byte_stable_and_undetailed(snapshot_db):
    db = snapshot_db
    db.add_all([
        Project(id=1, title="Harbor"),
        AssistantMessage(
            id=1, project_id=1, role="assistant", kind=stage.KIND, text="Harbor",
            payload={"path": [], "mode": "tabletop",
                     "scene": _snapshot_scene(), "round": _legacy_round()},
        ),
    ])
    db.commit()
    snap = stage.writer_snapshot(db, 1, 1)
    event = snap["events"][0]
    assert event["check"] == {"roll": 19, "difficulty": 12, "success": True}
    assert set(event["check"]) == {"roll", "difficulty", "success"}
    assert "check_detail" not in event  # 旧行绝不从 check 反推明细
    assert "choices" not in event
    assert "choice_details" not in event
    assert snap["content_hash"] == LEGACY_SNAPSHOT_HASH
    serialized = json.dumps(snap, ensure_ascii=False)
    for private in ("TOP SECRET", "PRIVATE BELIEF", "PRIVATE INTENT",
                    "BACKSTAGE HOOK", "UNCHOSEN OPTION"):
        assert private not in serialized


def test_writer_snapshot_copies_new_check_detail_whitelist_without_choices(snapshot_db):
    db = snapshot_db
    detailed = {
        "modifier": 2, "attribute": "体魄", "skill": "潜行", "total": 18,
        "dc_source": "dc_table", "rules_source": "card",
        "breakdown": {"attr_mod": 1, "skill_mod": 1, "total": 18,
                      "dc_source": "dc_table", "rules_source": "card"},
        "growth": {"skill": "潜行", "from": 1, "to": 2},
        "leak": "TOP SECRET",  # 非白名单，且不得出现在快照
    }
    round_data = _legacy_round(
        check_detail=detailed,
        choice_details=[{"approach": "direct", "risk": "low", "stakes": "UNCHOSEN OPTION"}],
    )
    db.add_all([
        Project(id=1, title="Harbor"),
        AssistantMessage(
            id=2, project_id=1, role="assistant", kind=stage.KIND, text="Harbor",
            payload={"path": [], "mode": "tabletop",
                     "scene": _snapshot_scene(), "round": round_data},
        ),
    ])
    db.commit()
    snap = stage.writer_snapshot(db, 1, 2)
    event = snap["events"][0]
    assert event["check"] == {"roll": 19, "difficulty": 12, "success": True}
    assert event["check_detail"] == {
        "modifier": 2, "attribute": "体魄", "skill": "潜行", "total": 18,
        "dc_source": "dc_table", "rules_source": "card",
        "breakdown": {"attr_mod": 1, "skill_mod": 1, "total": 18,
                      "dc_source": "dc_table", "rules_source": "card"},
        "growth": {"skill": "潜行", "from": 1, "to": 2},
    }
    assert "choices" not in event
    assert "choice_details" not in event
    assert "leak" not in event["check_detail"]
    serialized = json.dumps(snap, ensure_ascii=False)
    assert "TOP SECRET" not in serialized
    assert "UNCHOSEN OPTION" not in serialized
    assert "PRIVATE BELIEF" not in serialized
    assert snap["content_hash"] != LEGACY_SNAPSHOT_HASH


def test_writer_snapshot_redacts_secret_in_detail_fields(snapshot_db):
    db = snapshot_db
    secret = "TOP SECRET"
    db.add_all([
        Project(id=1, title="Harbor"),
        AssistantMessage(
            id=3, project_id=1, role="assistant", kind=stage.KIND, text="Harbor",
            payload={
                "path": [], "mode": "tabletop", "scene": _snapshot_scene(secret),
                "round": _legacy_round(check_detail={
                    "modifier": 1, "attribute": secret, "skill": "潜行",
                    "total": 13, "dc_source": "dc_table", "rules_source": "card",
                    "growth": {"skill": secret, "from": 0, "to": 1},
                }),
            },
        ),
    ])
    db.commit()
    snap = stage.writer_snapshot(db, 1, 3)
    detail = snap["events"][0]["check_detail"]
    assert "attribute" not in detail
    assert "growth" not in detail
    assert detail["skill"] == "潜行"
    assert secret not in json.dumps(snap, ensure_ascii=False)


# ── 酒馆：可选话题/氛围与秘密边界 ────────────────────────────────────────


def test_tavern_topic_and_atmosphere_are_optional_and_host_prompt_kept():
    scene = _scene("tavern", cast=[_seat("秋", secret="未寄出的信", 体魄=12), _seat("宋")])
    provider = _Provider([
        _actor_reply("宋"),
        _host_reply(topic="那封退回的信", atmosphere="炉火将熄，雨声压低了说话声"),
    ])
    result = stage.advance(provider, scene, [], "", "秋", _move())
    assert result["tavern"] == {
        "topic": "那封退回的信", "atmosphere": "炉火将熄，雨声压低了说话声"}
    assert "check" not in result
    assert "check_detail" not in result
    # host 规则保留旧“交谈”/观察细节字面，同时告知可选字段。
    host_system = provider.calls[-1]["system"]
    assert "交谈" in host_system
    assert "topic" in host_system and "atmosphere" in host_system
    assert "不追加突发事件" in host_system

    empty = stage.advance(
        _Provider([_actor_reply("宋"), _host_reply(topic="", atmosphere="   ")]),
        scene, [], "", "秋", _move())
    assert "tavern" not in empty

    legacy = stage.advance(
        _Provider([_actor_reply("宋"), _host_reply()]),
        scene, [], "", "秋", _move())
    assert "tavern" not in legacy
    assert stage.TavernResult.model_validate(json.loads(_host_reply())).topic == ""


def test_tavern_secret_fields_are_dropped_never_public():
    secret = "未寄出的信"
    scene = _scene("tavern", cast=[_seat("秋", secret=secret, 体魄=12), _seat("宋")])
    leaked_topic = stage.advance(
        _Provider([_actor_reply("宋"),
                   _host_reply(topic=f"桌上那封{secret}", atmosphere="炉火将熄")]),
        scene, [], "", "秋", _move())
    assert leaked_topic["tavern"] == {"atmosphere": "炉火将熄"}
    assert secret not in json.dumps(leaked_topic, ensure_ascii=False)

    leaked_atmosphere = stage.advance(
        _Provider([_actor_reply("宋"),
                   _host_reply(topic="桌上那封信", atmosphere=f"有人低声提到{secret}")]),
        scene, [], "", "秋", _move())
    assert leaked_atmosphere["tavern"] == {"topic": "桌上那封信"}
    assert secret not in json.dumps(leaked_atmosphere, ensure_ascii=False)

    both_leaked = stage.advance(
        _Provider([_actor_reply("宋"),
                   _host_reply(topic=secret, atmosphere=f"关于{secret}的耳语")]),
        scene, [], "", "秋", _move())
    assert "tavern" not in both_leaked
    assert secret not in json.dumps(both_leaked, ensure_ascii=False)


# ── 模拟：权威时段、六时段终止、公共上下文兼容 ──────────────────────────


def test_simulation_periods_state_and_public_context_through_six_rounds():
    scene = _scene("simulation", cast=[_seat("秋", 体魄=12), _seat("宋")])
    replies = []
    states = [f"余粮{5 - i}" for i in range(6)]
    for index in range(6):
        replies.extend([_actor_reply("甲"), _actor_reply("乙"),
                        _host_reply(state=states[index])])
    provider = _Provider(replies)
    rounds = []
    for index, expected_state in enumerate(states):
        result = stage.advance(provider, scene, rounds, "", None, None)
        previous = "" if index == 0 else states[index - 1]
        assert result["simulation"] == {
            "period": index + 1, "total_periods": stage.SIMULATION_PERIODS,
            "previous_state": previous,
        }
        assert stage.SIMULATION_PERIODS == 6
        assert result["state"] == expected_state
        assert "check" not in result and "check_detail" not in result
        assert result["end"] is (index == 5)
        if index == 5:
            assert "六个时段" in result["reason"]
        # 新一回合的每个模型调用都应看到 public.period / previous_state。
        for call in provider.calls[-3:]:
            public = _public(call)
            assert public["period"] == index + 1
            assert public["previous_state"] == previous
        rounds.append({"id": index + 1, **result})

    stopped_provider = _Provider([])
    with pytest.raises(HTTPException) as exc:
        stage.advance(stopped_provider, scene, rounds, "", None, None)
    assert exc.value.status_code == 409
    assert stopped_provider.calls == []


# ── 冒险：choice_details 仅在完整 3 条时输出、choices 不变 ──────────────


def test_adventure_choice_details_only_with_three_items_and_choices_unchanged():
    scene = _scene("adventure", cast=[_seat("秋", 体魄=12), _seat("宋")])
    choices = ["直接问他", "先找线索", "绕到后巷"]
    details = [
        {"approach": "direct", "risk": "mid", "stakes": "可能惊动守卫"},
        {"approach": "probe", "risk": "low"},
        {"approach": "detour", "risk": "high", "stakes": "信可能被搜出"},
    ]
    provider = _Provider([
        _actor_reply("宋"),
        _host_reply(choices=choices, choice_details=details),
    ])
    result = stage.advance(provider, scene, [], "", "秋", _move())
    assert result["choices"] == choices
    assert result["choice_details"] == [
        {"approach": "direct", "risk": "mid", "stakes": "可能惊动守卫"},
        {"approach": "probe", "risk": "low", "stakes": ""},
        {"approach": "detour", "risk": "high", "stakes": "信可能被搜出"},
    ]
    assert "check" not in result and "check_detail" not in result
    host_prompt = provider.calls[-1]["system"]
    assert "一种直接争取，一种试探，一种另辟蹊径" in host_prompt
    assert "choice_details" in host_prompt

    missing = stage.advance(
        _Provider([_actor_reply("宋"), _host_reply(choices=choices)]),
        scene, [], "", "秋", _move())
    assert missing["choices"] == choices
    assert "choice_details" not in missing

    for partial in (details[:1], details[:2], []):
        partial_result = stage.advance(
            _Provider([_actor_reply("宋"),
                       _host_reply(choices=choices, choice_details=partial)]),
            scene, [], "", "秋", _move())
        assert partial_result["choices"] == choices
        assert "choice_details" not in partial_result
