# -*- coding: utf-8 -*-
"""QA 独立验证（批次 3 · 分支树存档点 / 物品栏 / 数值检定 + 三笔挂账）。

与 `tests/test_rulesets_tabletop.py`（实现者自测）互不引用：数值、属性、规则卡
都换成我自己的一组，只照 `docs/ARCH-core3.md` §3.8（B13–B15）、§3.2.2、§3.5.3 写。

跑法：pytest tests/test_qa_core3_batch3.py -q
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.generation import play_world as pw
from app.generation import theatre
from app.generation.rulesets import tabletop as rules
from app.models import Project, StoryCard
from app.routers import play as play_router
from app.routers import theatre as theatre_router

ACT = dict(action="推开门", speech="等一下。", leave=False)
PLAY = "/api/projects/1/play/sessions"
THEATRE = "/api/projects/1/theatre"


def actor(mark="试探"):
    return json.dumps({**ACT, "belief": mark, "intent": "试探" + mark})


def host(*changes):
    return json.dumps(dict(consequence="风吹灭了灯", hook="灯芯是谁换的", end=False,
                           changes=list(changes)))


class _Provider:
    """记录每次 ask 的上下文，按顺序吐回复。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.contexts = []
        self.calls = 0

    def chat(self, system, user, **kwargs):
        self.calls += 1
        self.contexts.append(json.loads(user))
        return self.replies.pop(0) if self.replies else ""


# ── 1. 数值检定纯函数（B13）───────────────────────────────────────────────


@pytest.mark.parametrize("value,expected", [
    (26, 5), (22, 5), (20, 5), (18, 4), (14, 2), (13, 1), (12, 1),
    (11, 0), (10, 0), (9, -1), (7, -2), (5, -3), (3, -4), (1, -5), (0, -5),
    (-8, -5),
])
def test_attribute_modifier_formula_and_clamp(value, expected):
    state = rules.ActorState(name="秋", attributes={"体魄": value}, skills={})
    result = rules.resolve_check(roll=10, actor="秋", actor_state=state)
    assert result.breakdown["attr_mod"] == expected


@pytest.mark.parametrize("rank,expected", [(-3, 0), (0, 0), (1, 1), (3, 3), (5, 5),
                                           (6, 5), (99, 5)])
def test_skill_modifier_is_clamped_to_zero_through_five(rank, expected):
    state = rules.ActorState(name="秋", attributes={}, skills={"潜行": rank})
    result = rules.resolve_check(roll=10, actor="秋", actor_state=state,
                                 rules=rules.Rules(default_skill="潜行"))
    assert result.breakdown["skill_mod"] == expected


def test_missing_attribute_and_skill_add_no_modifier():
    state = rules.load_actor_state({"name": "秋", "profile": {}})
    assert state.attributes_missing is True
    result = rules.resolve_check(roll=12, actor="秋", actor_state=state)
    assert result.modifier == 0
    assert result.difficulty == 12           # 缺省 DC 仍是 12
    assert (result.success, result.roll) == (True, 12)


@pytest.mark.parametrize("declared,expected_source", [(1, "declared"), (100, "declared")])
def test_declared_dc_wins_and_is_clamped(declared, expected_source):
    result = rules.resolve_check(roll=10, declared_dc=declared, rules=rules.Rules())
    assert result.difficulty == declared
    assert result.breakdown["dc_source"] == expected_source


def test_dc_clamped_into_one_to_hundred():
    assert rules.resolve_check(roll=1, declared_dc=0).difficulty == 1
    assert rules.resolve_check(roll=1, declared_dc=999).difficulty == 100


def test_dc_table_is_used_only_when_the_skill_matches():
    table = rules.Rules(dc_table={"撬锁": 20}, default_dc=12, default_skill="撬锁")
    hit = rules.resolve_check(roll=1, rules=table, skill="撬锁")
    assert hit.difficulty == 20 and hit.breakdown["dc_source"] == "dc_table"
    # 技能名不在表里 → 回落 default_dc
    miss = rules.resolve_check(roll=1, rules=table, skill="说服")
    assert miss.difficulty == 12 and miss.breakdown["dc_source"] == "default"


@pytest.mark.parametrize("roll", [0, 21, -1, 12.0, "12", None])
def test_resolve_check_refuses_an_impossible_roll(roll):
    with pytest.raises(ValueError):
        rules.resolve_check(roll=roll)


def test_ruleset_never_rolls_the_dice_itself():
    """`resolve_check` 只接收 roll —— 模块里不许出现掷骰依赖（ARCH §3.8.1）。"""
    import inspect

    source = inspect.getsource(rules)
    assert "import secrets" not in source and "import random" not in source
    assert not hasattr(rules, "secrets") and not hasattr(rules, "random")


# ── 2. 成长（B13 写回）─────────────────────────────────────────────────


def _result(roll=15, success=True, skill="潜行", rank=0):
    state = rules.ActorState(name="秋", attributes={"体魄": 12}, skills=({"潜行": rank} if skill else {}))
    table = rules.Rules(default_skill=skill or "")
    return state, rules.resolve_check(roll=roll, actor="秋", actor_state=state, rules=table)


def test_growth_only_on_success_and_only_with_a_skill():
    state, ok = _result(roll=18, success=True, skill="潜行")
    assert ok.success is True
    grown = rules.apply_growth(state, ok)
    assert grown.skills["潜行"] == 1
    assert state.skills["潜行"] == 0            # 原对象不变（纯函数）

    _state, failed = _result(roll=1, skill="潜行")
    assert failed.success is False
    assert rules.apply_growth(_state, failed) is _state          # 失败不长

    plain, no_skill = _result(roll=18, skill="")
    assert no_skill.success is True
    assert rules.apply_growth(plain, no_skill) is plain          # 无技能不长


def test_growth_is_capped_at_five():
    state = rules.ActorState(name="秋", attributes={}, skills={"潜行": 5})
    table = rules.Rules(default_skill="潜行")
    result = rules.resolve_check(roll=20, actor="秋", actor_state=state, rules=table)
    assert rules.apply_growth(state, result) is state            # 到顶不再加


def test_growth_change_is_an_engine_origin_structured_patch():
    state, result = _result(roll=18, skill="潜行")
    grown = rules.apply_growth(state, result)
    patch = rules.growth_change(grown, result, turn_id=7)
    assert patch["kind"] == "character" and patch["target"] == "秋"
    assert patch["origin"] == "engine" and patch["origin_ref"] == "check:7"
    assert isinstance(patch["after"], dict)
    assert patch["after"]["skills"] == {"潜行": 1}


def test_a_failed_check_produces_no_growth_patch():
    state, failed = _result(roll=1, skill="潜行")
    assert failed.success is False
    assert rules.growth_change(state, failed, turn_id=7) is None


# ── 3. 规则来源（B15）与属性来源（B14）───────────────────────────────────


@pytest.mark.parametrize("field_value", [
    "撬锁:15,说服:10",
    "撬锁：15；说服：10",
    {"撬锁": 15, "说服": 10},
    '{"撬锁": 15, "说服": 10}',
    ["撬锁:15", "说服:10"],
])
def test_rule_card_dc_table_parses_four_shapes(field_value):
    parsed = rules.load_rules([{"kind": "rule", "title": "宵禁",
                                "fields": {"dc": field_value}}])
    assert parsed.source == "card"
    assert parsed.dc_table == {"撬锁": 15, "说服": 10}


def test_rule_card_only_declaring_a_skill_still_yields_a_default_skill():
    parsed = rules.load_rules([{"kind": "rule", "title": "宵禁",
                                "fields": {"技能": "潜行"}}])
    assert parsed.source == "card" and parsed.default_skill == "潜行"
    assert parsed.default_dc == 12               # 没写难度 → 12，不是 0
    assert parsed.attributes == rules.DEFAULT_ATTRIBUTES


def test_unparsable_rule_card_falls_back_to_default_rules():
    for card in (
        {"kind": "rule", "title": "空", "fields": {}},
        {"kind": "rule", "title": "乱写", "fields": {"备注": "随便"}},
        {"kind": "rule", "title": "坏 JSON", "fields": {"dc": "{不是 JSON"}},
    ):
        parsed = rules.load_rules([card])
        assert parsed.source == "default", card
        assert parsed.default_dc == 12 and parsed.dc_table == {}


def test_only_rule_kind_cards_are_read_as_rules():
    parsed = rules.load_rules([
        {"kind": "item", "title": "旧船票", "fields": {"dc": "撬锁:3"}},
        {"kind": "faction", "title": "船帮", "fields": {"dc": "撬锁:4"}},
    ])
    assert parsed.source == "default" and parsed.dc_table == {}


def test_first_parsable_rule_card_wins():
    parsed = rules.load_rules([
        {"kind": "rule", "title": "空卡", "fields": {"备注": "无"}},
        {"kind": "rule", "title": "第一张有效", "fields": {"dc": "撬锁:18"}},
        {"kind": "rule", "title": "第二张", "fields": {"dc": "撬锁:9"}},
    ])
    assert parsed.dc_table == {"撬锁": 18}


def test_actor_state_prefers_persisted_growth_over_the_card():
    prior = pw.aggregate([{
        "id": 1,
        "changes": [{
            "kind": "character", "target": "秋", "before": "",
            "after": {"name": "秋", "attributes": {"体魄": 16}, "skills": {"潜行": 2}},
            "reason": "检定成长", "origin": "engine",
        }],
    }], scene={"cast": [{"name": "秋"}], "engine_cards": []})
    seat = {"name": "秋", "profile": {"体魄": 8, "attributes": "潜行:0"}}
    state = rules.load_actor_state(seat, [], prior=prior)
    assert state.attributes["体魄"] == 16        # 落库的成长压过 profile
    assert state.skills["潜行"] == 2
    assert state.attributes_missing is False


def test_actor_state_reads_profile_then_attributes_string_then_cards():
    direct = rules.load_actor_state({"name": "秋", "profile": {"体魄": 14, "心智": 6}})
    assert direct.attributes == {"体魄": 14, "心智": 6}

    from_string = rules.load_actor_state(
        {"name": "秋", "profile": {"attributes": "体魄:7,心智:9"}})
    assert from_string.attributes == {"体魄": 7, "心智": 9}

    from_card = rules.load_actor_state(
        {"name": "秋", "profile": {}},
        [{"kind": "character", "fields": {"体魄": 11, "attributes": "社交:5"}}])
    assert from_card.attributes == {"体魄": 11, "社交": 5}

    missing = rules.load_actor_state({"name": "秋", "profile": {}})
    assert missing.attributes == {} and missing.attributes_missing is True
    # 属性值 0 是合法整数，不能被 `or` 兜底成 10
    zero = rules.load_actor_state({"name": "秋", "profile": {"体魄": 0}})
    assert zero.attributes["体魄"] == 0
    checked = rules.resolve_check(roll=10, actor="秋", actor_state=zero)
    assert checked.breakdown["attr_mod"] == -5


# ── 4. engine origin 的结构化 after（偏离 4） ────────────────────────────

SCENE = {"chapter": 1, "place": "北港",
         "cast": [{"name": "秋", "secret": "秋的女儿在城南"}, {"name": "宋", "secret": ""}],
         "engine_cards": [{"id": 1, "kind": "item", "title": "旧船票"},
                          {"id": 2, "kind": "rule", "title": "宵禁"}]}
SECRET = "秋的女儿在城南"


def _one(change, scene=SCENE, secrets=()):
    return pw.aggregate([{"id": 3, "changes": [change]}], scene=scene,
                        secrets=list(secrets))


def test_model_supplied_structured_after_is_rejected():
    """模型侧必须仍是文本：`after` 是 dict 且没有 engine origin → malformed。"""
    for extra in ({}, {"origin": "model"}, {"origin": "author"}, {"origin": "card"}):
        state = _one({"kind": "character", "target": "秋", "before": "",
                      "after": {"attributes": {"体魄": 18}}, "reason": "自己加属性",
                      **extra})
        assert state.objects == {}, extra
        assert state.dropped[0].reject_reason.startswith("malformed"), extra


def test_engine_origin_may_write_a_structured_after():
    state = _one({"kind": "character", "target": "秋", "before": "",
                  "after": {"name": "秋", "attributes": {"体魄": 16},
                            "skills": {"潜行": 1}},
                  "reason": "检定成长：潜行 +1", "origin": "engine",
                  "origin_ref": "check:4"})
    entry = state.objects["character"]["秋"]
    assert entry.after == {"name": "秋", "attributes": {"体魄": 16},
                           "skills": {"潜行": 1}}
    assert entry.origin == "engine" and entry.origin_ref == "check:4"
    assert entry.depleted is False


def test_engine_structured_after_is_still_secret_checked():
    state = _one({"kind": "character", "target": "秋", "before": "",
                  "after": {"name": "秋", "attributes": {SECRET: 1}, "skills": {}},
                  "reason": "检定成长", "origin": "engine"}, secrets=[SECRET])
    assert state.objects == {}
    assert state.dropped[0].reject_reason.startswith("contains_secret")
    assert SECRET not in json.dumps(pw.to_payload(state), ensure_ascii=False)


def test_render_for_prompt_lifts_attributes_and_skills_for_characters():
    state = _one({"kind": "character", "target": "秋", "before": "",
                  "after": {"name": "秋", "attributes": {"体魄": 16},
                            "skills": {"潜行": 2}},
                  "reason": "检定成长", "origin": "engine"})
    block = pw.render_for_prompt(state)
    entry = block["character"]["秋"]
    assert entry["attributes"] == {"体魄": 16}
    assert entry["skills"] == {"潜行": 2}
    assert entry["after"]["skills"] == {"潜行": 2}      # after 本身仍在
    # 非 character 的结构化 after 不被提层（也不报错）
    other = _one({"kind": "item", "target": "旧船票", "before": "", "after": "两张",
                  "reason": "捡到", "op": "gain", "qty": 2, "unit": "张"})
    assert "attributes" not in json.dumps(pw.render_for_prompt(other))


def test_legacy_text_character_change_still_works():
    state = _one({"kind": "character", "target": "秋", "before": "",
                  "after": "手里攥着船票", "reason": "本轮行动"})
    assert state.objects["character"]["秋"].after == "手里攥着船票"
    assert state.objects["character"]["秋"].origin == "legacy_text"


# ── 5. advance() 端到端：骰子一次 / 成败翻转 / 成长写回 ──────────────────


def _seat(name, **profile):
    return {"name": name, "key": f"k-{name}", "version": "v", "goal": "",
            "secret": "", "boundary": "", "profile": profile}


def _scene(cast=None, cards=None, mode="tabletop"):
    return {"chapter": 1, "place": "北港", "conflict": "最后一班船", "mode": mode,
            "cast": cast or [_seat("秋", 体魄=12), _seat("宋")],
            "engine_cards": cards if cards is not None else []}


def _move():
    return theatre.Action(**ACT)


def test_dice_is_rolled_exactly_once_with_twenty(monkeypatch):
    roll = Mock(return_value=11)
    monkeypatch.setattr(theatre.secrets, "randbelow", roll)
    result = theatre.advance(_Provider([actor(), host()]), _scene(), [], "开场", "秋", _move())
    roll.assert_called_once_with(20)
    assert set(result["check"]) == {"roll", "difficulty", "success"}
    assert result["check"] == {"roll": 12, "difficulty": 12, "success": True}


def test_v6_same_roll_different_attribute_flips_the_verdict(monkeypatch):
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)     # roll = 12
    cards = [{"id": 2, "kind": "rule", "title": "宵禁",
              "fields": {"dc": "撬锁:15", "技能": "撬锁"}}]
    weak = _scene(cast=[_seat("秋", 体魄=6), _seat("宋")], cards=cards)
    strong = _scene(cast=[_seat("秋", 体魄=18), _seat("宋")], cards=cards)
    low = theatre.advance(_Provider([actor(), host()]), weak, [], "开场", "秋", _move())
    high = theatre.advance(_Provider([actor(), host()]), strong, [], "开场", "秋", _move())
    assert low["check"] == {"roll": 12, "difficulty": 15, "success": False}
    assert high["check"] == {"roll": 12, "difficulty": 15, "success": True}


def test_growth_is_written_back_and_read_on_the_next_round(monkeypatch):
    # 固定 roll=11（即 12 点）；属性 12 → +1；技能 0 → 总 13
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)
    cards = [{"id": 2, "kind": "rule", "title": "宵禁",
              "fields": {"dc": "撬锁:13", "技能": "撬锁"}}]
    scene = _scene(cards=cards)
    first = theatre.advance(_Provider([actor(), host()]), scene, [], "开场", "秋", _move())
    assert first["check"]["success"] is True
    # 成长变更排在最前，且是 engine origin 的结构化 after
    growth = first["changes"][0]
    assert growth["origin"] == "engine" and growth["origin_ref"] == "check:1"
    assert growth["kind"] == "character" and growth["target"] == "秋"
    assert growth["after"]["skills"] == {"撬锁": 1}

    # 第 2 轮：把第 1 轮当成已落库的回合喂回去 → 技能 1（+1）让原本过不了的 roll 过关
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 10)     # roll = 11
    second = theatre.advance(_Provider([actor(), host()]), scene, [first],
                             "继续", "秋", _move())
    # 11 + 1（体魄）+ 1（技能）= 13 >= 13 → 成功；没有落库成长时是 12 < 13
    assert second["check"]["success"] is True
    assert second["changes"][0]["after"]["skills"] == {"撬锁": 2}


def test_capped_character_produces_no_growth_change(monkeypatch):
    """技能到顶（5 级）→ 不产生 engine 变更（调用点的 `grown.skills != state.skills` 守着）。"""
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 19)      # roll = 20
    cards = [{"id": 2, "kind": "rule", "title": "宵禁",
              "fields": {"dc": "撬锁:13", "技能": "撬锁"}}]
    capped = pw.aggregate([{
        "id": 1,
        "changes": [{"kind": "character", "target": "秋", "before": "",
                     "after": {"name": "秋", "attributes": {"体魄": 12},
                               "skills": {"撬锁": 5}},
                     "reason": "检定成长", "origin": "engine"}],
    }], scene={"cast": [{"name": "秋"}], "engine_cards": []})
    scene = _scene(cards=cards)
    scene["world_state_seed"] = pw.to_payload(capped)
    result = theatre.advance(_Provider([actor(), host()]), scene, [], "开场", "秋",
                             _move())
    assert result["check"]["success"] is True
    assert all(change.get("origin") != "engine" for change in result["changes"])


def test_growth_is_not_dropped_when_the_model_uses_all_eight_changes(monkeypatch):
    """R12：单回合 8 条上限 —— 成长排在最前，被丢的是模型多写的那条。"""
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)
    cards = [{"id": 2, "kind": "rule", "title": "宵禁",
              "fields": {"dc": "撬锁:13", "技能": "撬锁"}}]
    strong = _scene(cast=[_seat("秋", 体魄=12), _seat("宋")], cards=cards)
    changes = [{"kind": "scene", "target": f"地点{i}", "before": "", "after": "变化",
                "reason": "本轮行动"} for i in range(8)]
    result = theatre.advance(_Provider([actor(), host(*changes)]), strong, [],
                             "开场", "秋", _move())
    assert result["changes"][0]["origin"] == "engine"
    assert len(result["changes"]) == 9
    state = pw.aggregate([{"id": 1, "changes": result["changes"]}], scene=strong)
    assert state.objects["character"]["秋"].after["skills"] == {"撬锁": 1}
    assert state.dropped and state.dropped[0].reject_reason.startswith("too_many")


def test_world_state_carries_the_character_sheet_into_the_next_prompt(monkeypatch):
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)
    cards = [{"id": 2, "kind": "rule", "title": "宵禁",
              "fields": {"dc": "撬锁:13", "技能": "撬锁"}}]
    scene = _scene(cards=cards)
    first = theatre.advance(_Provider([actor(), host()]), scene, [], "开场", "秋", _move())
    provider = _Provider([actor(), host()])
    theatre.advance(provider, scene, [first], "继续", "秋", _move())
    world = provider.contexts[-1]["world_state"]
    assert world["character"]["秋"]["skills"] == {"撬锁": 1}
    assert world["character"]["秋"]["attributes"]["体魄"] == 12


def test_only_tabletop_gets_a_check(monkeypatch):
    """PRD §3.9：只改 tabletop 的检定，其余 4 个 mode 的裁决一行未动。"""
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)
    # scene：无 player
    scene_mode = _scene(mode="scene", cast=[_seat("秋"), _seat("宋")])
    plain = theatre.advance(_Provider([actor(), actor(), host()]), scene_mode, [],
                            "开场", None, None)
    assert "check" not in plain
    # tavern：有 player
    tavern = _scene(mode="tavern", cast=[_seat("秋"), _seat("宋")])
    got = theatre.advance(_Provider([actor(), host()]), tavern, [], "开场", "秋", _move())
    assert "check" not in got
    # adventure：host 要给 choices
    adventure = _scene(mode="adventure", cast=[_seat("秋"), _seat("宋")])
    choices = json.dumps({**json.loads(host()), "choices": ["甲", "乙", "丙"]})
    got = theatre.advance(_Provider([actor(), choices]), adventure, [], "开场", "秋",
                          _move())
    assert "check" not in got and got["choices"] == ["甲", "乙", "丙"]
    # simulation：不能有 player，host 要 state
    sim = _scene(mode="simulation", cast=[_seat("秋"), _seat("宋")])
    state = json.dumps({**json.loads(host()), "state": "灯灭了一半"})
    got = theatre.advance(_Provider([actor(), actor(), state]), sim, [], "开场", None,
                          None)
    assert "check" not in got and got["state"] == "灯灭了一半"


def test_tabletop_without_a_rule_card_keeps_the_old_default(monkeypatch):
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)
    scene = _scene(cards=[])
    result = theatre.advance(_Provider([actor(), host()]), scene, [], "开场", "秋", _move())
    assert result["check"] == {"roll": 12, "difficulty": 12, "success": True}
    # 无规则卡 → 没有技能 → 不产生成长变更
    assert all(change.get("origin") != "engine" for change in result["changes"])


# ── 6. QA-F3：world_state_warning 双向 ───────────────────────────────────


def _bad(i):
    return {"kind": "item", "target": f"凭空{i}", "before": "", "after": "有",
            "reason": "模型凭空给出"}


def _prior(changes, dropped):
    return {"id": 1, "player": "秋", "event": "开场", "moves": [], "memories": [],
            "consequence": "灯灭了", "hook": "灯芯是谁换的", "end": False,
            "changes": changes, "dropped": dropped}


def test_warning_fires_when_more_than_half_of_four_changes_are_dropped():
    rounds = [_prior([_bad(i) for i in range(4)],
                     [{"reject_reason": "unknown_item：没有「凭空0」"},
                      {"reject_reason": "unknown_item：没有「凭空1」"},
                      {"reject_reason": "unknown_item：没有「凭空2」"}])]
    warning = theatre.world_state_warning(rounds)
    assert "3 条状态变化未通过校验" in warning
    assert "unknown_item" in warning                 # 前 3 条原因带进去
    assert "world_state 里已经出现的对象" in warning  # 收敛指令


def test_warning_stays_silent_when_only_half_are_dropped():
    rounds = [_prior([_bad(0), _bad(1)],
                     [{"reject_reason": "unknown_item：x"},
                      {"reject_reason": "unknown_item：y"}])]
    assert theatre.world_state_warning(rounds) == ""      # 2/2 → 恰好 50%，不触发


def test_warning_stays_silent_below_four_changes():
    rounds = [_prior([_bad(0), _bad(1), _bad(2)],
                     [{"reject_reason": "unknown_item：x"}] * 3)]
    assert theatre.world_state_warning(rounds) == ""      # 3 条不到门槛
    assert theatre.world_state_warning([]) == ""
    assert theatre.world_state_warning(None) == ""
    assert theatre.world_state_warning([{"changes": None, "dropped": None}]) == ""


def test_warning_tolerates_dropped_entries_without_reasons():
    rounds = [_prior([_bad(i) for i in range(4)], [{}, {}, {}, {}])]
    warning = theatre.world_state_warning(rounds)
    assert warning.startswith("上一轮有 4 条状态变化未通过校验")
    assert "world_state 里已经出现的对象" in warning
    # 记录（B3-O2）：没有 reject_reason 时会留下 "：；；" 这种空分隔符。
    # 生产路径上 `_rejected` 必写 reject_reason，故不可达；仅记录，不作断言。


def test_warning_reaches_the_next_round_prompt(monkeypatch):
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)
    scene = _scene(cards=[])
    prior = _prior([_bad(i) for i in range(4)],
                   [{"reject_reason": "unknown_item：没有"}, {"reject_reason": "x"},
                    {"reject_reason": "y"}])
    prior["id"] = 1
    provider = _Provider([actor(), host()])
    theatre.advance(provider, scene, [prior], "继续", "秋", _move())
    assert "world_state_warning" in provider.contexts[-1]
    assert "未通过校验" in provider.contexts[-1]["world_state_warning"]


# ── 7. B2-O1：一个根只能被一局占用 ──────────────────────────────────────


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="海港", plot_bible={"characters": [
                dict(name="秋", card={}), dict(name="宋", card={})]}),
            StoryCard(id=1, project_id=1, kind="item", title="旧船票", fields={}),
        ])
    app = FastAPI()
    app.include_router(play_router.router)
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


def _opening(http):
    cards = http.get(THEATRE).json()["cards"]
    seats = [dict(key=cards[i]["key"], version=cards[i]["version"], secret=f"s{i}",
                  boundary="b", goal="g") for i in (0, 1)]
    return dict(chapter=1, place="北港", conflict="最后一班船", seats=seats)


def _play(http, **body):
    response = http.post(THEATRE, json={"request_id": uuid4().hex, **body})
    assert response.is_success, response.text
    return response.json()


def _session(http):
    response = http.post(PLAY, json={"request_id": uuid4().hex, "genre": "theatre"})
    assert response.status_code == 201, response.text
    return response.json()["session"]


def test_a_root_can_only_belong_to_one_session(env):
    http, _, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"),
                                 host({"kind": "scene", "target": "北港", "before": "",
                                       "after": "入夜", "reason": "本轮行动"})]
    root_id = _play(http, opening=_opening(http))["summary"]["id"]

    first = _session(http)
    second = _session(http)
    assert http.post(f"{PLAY}/{first['id']}/bind",
                     json={"root_id": root_id}).status_code == 200
    taken = http.post(f"{PLAY}/{second['id']}/bind", json={"root_id": root_id})
    assert taken.status_code == 409
    assert "另一局" in taken.json()["detail"]
    # 被拒的那一局保持未绑定（不留半途写入）
    assert http.get(f"{PLAY}/{second['id']}").json()["session"]["root_id"] is None
    # 自己重复绑同一个根仍幂等 200
    again = http.post(f"{PLAY}/{first['id']}/bind", json={"root_id": root_id})
    assert again.status_code == 200
    assert again.json()["session"]["root_id"] == root_id


def test_rejected_bind_leaves_the_session_usable(env):
    """占用冲突是 409，但那一局还能另开一场并正常绑定。"""
    http, _, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"), host()]
    root_a = _play(http, opening=_opening(http))["summary"]["id"]
    first = _session(http)
    http.post(f"{PLAY}/{first['id']}/bind", json={"root_id": root_a})

    second = _session(http)
    assert http.post(f"{PLAY}/{second['id']}/bind",
                     json={"root_id": root_a}).status_code == 409
    provider.chat.side_effect = [actor("丙"), actor("丁"), host()]
    root_b = _play(http, opening=_opening(http))["summary"]["id"]
    ok = http.post(f"{PLAY}/{second['id']}/bind", json={"root_id": root_b})
    assert ok.status_code == 200 and ok.json()["session"]["root_id"] == root_b


# ── 8. 从存档点继续：不继承存档点之后的变更 ─────────────────────────────


def test_resuming_from_a_checkpoint_does_not_inherit_later_changes(env):
    http, _, provider = env
    change = lambda kind, target, after: {"kind": kind, "target": target,  # noqa: E731
                                          "before": "", "after": after,
                                          "reason": "本轮行动"}
    provider.chat.side_effect = [actor("甲"), actor("乙"),
                                 host(change("scene", "北港", "根回合的状态"))]
    root = _play(http, opening=_opening(http))
    root_id = root["summary"]["id"]
    session = _session(http)
    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root_id})
    # 在根打点
    assert http.post(f"{PLAY}/{session['id']}/checkpoints",
                     json={"turn_id": root_id, "label": "起点"}).status_code == 200

    # 根之后演一轮（带一个根回合里没有的变更）
    provider.chat.side_effect = [actor("丙"), actor("丁"),
                                 host(change("item", "旧船票", "两张"))]
    later = _play(http, parent_id=root_id)
    later_id = later["summary"]["id"]
    assert later["world_state"]["objects"]["item"]["旧船票"]["after"] == "两张"

    # 从存档点（根）继续 → 新分支不该看到「存档点之后」的旧船票变更
    provider.chat.side_effect = [actor("戊"), actor("己"),
                                 host(change("scene", "码头", "新分支"))]
    resumed = _play(http, parent_id=root_id)
    assert resumed["summary"]["id"] != later_id
    assert "旧船票" not in resumed["world_state"]["objects"].get("item", {})
    assert resumed["world_state"]["objects"]["scene"]["北港"]["after"] == "根回合的状态"
    assert "码头" in resumed["world_state"]["objects"]["scene"]
    # 原分支仍在（互不影响）
    detail = http.get(f"{PLAY}/{session['id']}").json()
    assert detail["session"]["turn_count"] == 3          # 根 + 两条子分支
    # checkpoint 覆盖：当前分支（最新那条）上没有存档点 → 不生效
    assert detail["performance"]["world_state"]["checkpoint"] != later_id
