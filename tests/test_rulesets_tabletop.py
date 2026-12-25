# -*- coding: utf-8 -*-
"""跑团检定规则集（B13–B15）：公式 / 属性来源 / 规则来源 / 成长写回。

跑法：pytest tests/test_rulesets_tabletop.py -q
"""
from __future__ import annotations

import json

import pytest

from app.generation import theatre
from app.generation.rulesets import tabletop as rules

ACT = dict(action="推开门", speech="等一下。", leave=False)


class _FakeProvider:
    """按顺序吐回复；用完返回空串。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.replies.pop(0) if self.replies else ""


def actor(mark="试探"):
    return json.dumps({**ACT, "belief": mark, "intent": "试探" + mark})


def host(*changes):
    return json.dumps(dict(consequence="风吹灭了灯", hook="灯芯是谁换的",
                           end=False, changes=list(changes)))


def seat(name, **profile):
    return {"name": name, "key": f"k-{name}", "version": "v", "goal": "",
            "secret": "", "boundary": "", "profile": profile}


def scene(*, cast=None, cards=None):
    return {
        "chapter": 1, "place": "北港", "conflict": "最后一班船", "mode": "tabletop",
        "cast": cast or [seat("秋", 体魄=14), seat("宋")],
        "engine_cards": cards if cards is not None else [],
    }


def move():
    return theatre.Action(**ACT)


# ── 缺省规则 ──────────────────────────────────────────────────────────────


def test_default_rules_keep_the_legacy_check_green():
    """③ 无规则配置 → difficulty 12、修正 0 → roll=12 时 success=True。"""
    result = rules.resolve_check(
        roll=12, actor="秋",
        actor_state=rules.ActorState(name="秋", attributes={}, skills={},
                                     attributes_missing=True),
        rules=rules.Rules())
    assert (result.roll, result.difficulty, result.success) == (12, 12, True)
    assert result.modifier == 0
    assert result.breakdown["dc_source"] == "default"
    assert result.breakdown["rules_source"] == "default"


def test_load_rules_without_cards_is_default():
    loaded = rules.load_rules([])
    assert loaded.source == "default"
    assert loaded.default_dc == rules.DEFAULT_DC == 12
    assert loaded.attributes == rules.DEFAULT_ATTRIBUTES
    assert loaded.dc_table == {}
    assert loaded.default_skill == ""


# ── 公式与边界 ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("value,expected", [
    (10, 0), (11, 0), (12, 1), (14, 2), (18, 4), (20, 5), (30, 5),
    (9, -1), (6, -2), (1, -5), (0, -5),
])
def test_attribute_modifier_formula_and_clamp(value, expected):
    result = rules.resolve_check(
        roll=10, actor="秋",
        actor_state=rules.ActorState(name="秋", attributes={"体魄": value}, skills={}),
        rules=rules.Rules())
    assert result.breakdown["attr_mod"] == expected
    assert result.modifier == expected


@pytest.mark.parametrize("rank,expected", [(0, 0), (1, 1), (3, 3), (5, 5), (9, 5)])
def test_skill_modifier_formula_and_clamp(rank, expected):
    result = rules.resolve_check(
        roll=10, actor="秋",
        actor_state=rules.ActorState(name="秋", attributes={}, skills={"潜行": rank}),
        rules=rules.Rules(default_skill="潜行"))
    assert result.breakdown["skill_mod"] == expected
    assert result.skill == "潜行"


def test_missing_attribute_falls_back_to_ten():
    state = rules.load_actor_state(seat("宋"), [])
    assert state.attributes_missing is True
    result = rules.resolve_check(roll=12, actor="宋", actor_state=state,
                                 rules=rules.Rules())
    assert result.breakdown["attr_mod"] == 0
    assert result.difficulty == 12 and result.success is True


def test_difficulty_priority_declared_then_table_then_default():
    table = rules.Rules(dc_table={"潜行": 15}, default_dc=12, default_skill="潜行")
    state = rules.ActorState(name="秋", attributes={}, skills={})
    assert rules.resolve_check(roll=10, actor_state=state, rules=table).difficulty == 15
    assert rules.resolve_check(roll=10, actor_state=state, rules=table,
                               declared_dc=18).difficulty == 18
    assert rules.resolve_check(roll=10, actor_state=state, rules=table,
                               skill="说服").difficulty == 12


def test_difficulty_is_clamped_to_one_and_hundred():
    state = rules.ActorState(name="秋", attributes={}, skills={})
    assert rules.resolve_check(roll=10, actor_state=state, rules=rules.Rules(),
                               declared_dc=999).difficulty == 100
    assert rules.resolve_check(roll=10, actor_state=state, rules=rules.Rules(),
                               declared_dc=0).difficulty == 1


@pytest.mark.parametrize("bad", [0, 21, -1, "12", None])
def test_roll_outside_one_to_twenty_raises(bad):
    with pytest.raises(ValueError):
        rules.resolve_check(roll=bad, actor_state=rules.ActorState(name="秋"),
                            rules=rules.Rules())


def test_success_uses_total_not_raw_roll():
    state = rules.ActorState(name="秋", attributes={"体魄": 18}, skills={})
    # roll 12 + 4 = 16 >= 15 → 成功；同样 roll 但属性 10 时 12 < 15 → 失败
    assert rules.resolve_check(roll=12, actor_state=state,
                               rules=rules.Rules(), declared_dc=15).success is True
    plain = rules.ActorState(name="秋", attributes={}, skills={})
    assert rules.resolve_check(roll=12, actor_state=plain,
                               rules=rules.Rules(), declared_dc=15).success is False


# ── 属性来源（B14） ───────────────────────────────────────────────────────


def test_attributes_read_from_profile_keys():
    state = rules.load_actor_state(seat("秋", 体魄=14, 心智=9, 社交="13"), [])
    assert state.attributes == {"体魄": 14, "心智": 9, "社交": 13}
    assert state.attributes_missing is False


def test_attributes_read_from_profile_string():
    state = rules.load_actor_state(seat("秋", attributes="体魄:12,心智:9"), [])
    assert state.attributes == {"体魄": 12, "心智": 9}


def test_attributes_fall_back_to_character_cards():
    cards = [{"kind": "character", "title": "秋", "fields": {"体魄": 16}}]
    state = rules.load_actor_state(seat("秋"), cards)
    assert state.attributes == {"体魄": 16}
    assert state.attributes_missing is False


def test_profile_wins_over_cards():
    cards = [{"kind": "character", "title": "秋", "fields": {"体魄": 16}}]
    state = rules.load_actor_state(seat("秋", 体魄=8), cards)
    assert state.attributes["体魄"] == 8


def test_persisted_growth_wins_over_profile():
    prior = _world_with_character("秋", {"体魄": 14}, {"潜行": 2})
    state = rules.load_actor_state(seat("秋", 体魄=14), [], prior=prior)
    assert state.skills == {"潜行": 2}


def _world_with_character(name, attributes, skills):
    from app.generation import play_world as pw

    return pw.aggregate(
        [{"id": 1, "changes": [{
            "kind": "character", "target": name, "before": "",
            "after": {"name": name, "attributes": attributes, "skills": skills},
            "reason": "检定成长", "origin": "engine",
        }]}],
        scene={"cast": [{"name": name}], "engine_cards": []})


# ── 规则来源（B15） ───────────────────────────────────────────────────────


def test_rule_card_is_read_and_parsed():
    cards = [{"id": 1, "kind": "rule", "title": "宵禁",
              "fields": {"dc": "潜行:15,说服:10", "属性": "体魄,心智", "技能": "潜行"}}]
    loaded = rules.load_rules(cards)
    assert loaded.source == "card"
    assert loaded.dc_table == {"潜行": 15, "说服": 10}
    assert loaded.attributes == ("体魄", "心智")
    assert loaded.default_skill == "潜行"


def test_rule_card_accepts_json_and_dict_forms():
    cards = [{"kind": "rule", "title": "宵禁",
              "fields": {"dc": '{"撬锁": 15}', "attributes": ["体魄"]}}]
    loaded = rules.load_rules(cards)
    assert loaded.dc_table == {"撬锁": 15}
    assert loaded.attributes == ("体魄",)


def test_unparsable_rule_card_falls_back_to_default():
    """⑤ 解析失败 → 回落缺省并记 source="default"（不静默当成「没规则」）。"""
    cards = [{"kind": "rule", "title": "坏卡", "fields": {"dc": "这不是数字"}}]
    loaded = rules.load_rules(cards)
    assert loaded.source == "default"
    assert loaded.default_dc == 12 and loaded.dc_table == {}


def test_non_rule_cards_are_ignored():
    cards = [{"kind": "item", "title": "旧船票", "fields": {"dc": "潜行:15"}}]
    assert rules.load_rules(cards).source == "default"


def test_first_parsable_rule_card_wins():
    cards = [
        {"kind": "rule", "title": "坏卡", "fields": {"dc": "???"}},
        {"kind": "rule", "title": "好卡", "fields": {"dc": "潜行:18"}},
    ]
    loaded = rules.load_rules(cards)
    assert loaded.source == "card" and loaded.dc_table == {"潜行": 18}


# ── 成长 ──────────────────────────────────────────────────────────────────


def test_growth_only_on_success_with_a_skill():
    state = rules.ActorState(name="秋", attributes={}, skills={"潜行": 1})
    ok = rules.CheckResult(roll=15, difficulty=12, success=True, modifier=0,
                           attribute=None, skill="潜行")
    failed = rules.CheckResult(roll=2, difficulty=12, success=False, modifier=0,
                               attribute=None, skill="潜行")
    no_skill = rules.CheckResult(roll=15, difficulty=12, success=True, modifier=0,
                                 attribute=None, skill=None)
    assert rules.apply_growth(state, ok, rules.Rules()).skills == {"潜行": 2}
    assert rules.apply_growth(state, failed, rules.Rules()).skills == {"潜行": 1}
    assert rules.apply_growth(state, no_skill, rules.Rules()).skills == {"潜行": 1}


def test_growth_is_capped_at_max_rank():
    state = rules.ActorState(name="秋", attributes={}, skills={"潜行": 5})
    ok = rules.CheckResult(roll=15, difficulty=12, success=True, modifier=0,
                           attribute=None, skill="潜行")
    assert rules.apply_growth(state, ok, rules.Rules()).skills == {"潜行": 5}


def test_growth_change_is_engine_origin_with_structured_after():
    state = rules.ActorState(name="秋", attributes={"体魄": 14}, skills={"潜行": 1})
    ok = rules.CheckResult(roll=15, difficulty=12, success=True, modifier=0,
                           attribute="体魄", skill="潜行")
    change = rules.growth_change(state, ok, turn_id=3)
    assert change["origin"] == "engine"
    assert change["kind"] == "character" and change["target"] == "秋"
    assert change["after"] == {"name": "秋", "attributes": {"体魄": 14},
                               "skills": {"潜行": 1}}
    assert change["origin_ref"] == "check:3"
    assert "潜行" in change["reason"]


def test_growth_change_is_none_without_growth():
    state = rules.ActorState(name="秋", attributes={}, skills={})
    failed = rules.CheckResult(roll=2, difficulty=12, success=False, modifier=0,
                               attribute=None, skill="潜行")
    assert rules.growth_change(state, failed, turn_id=1) is None


# ── 与 advance() 的接线（V6 / 三字段形状 / 成长生效） ────────────────────


def test_advance_rolls_once_and_keeps_the_three_field_shape(monkeypatch):
    """③ 骰子恰好掷一次、参数 20；`check` 仍是 roll/difficulty/success 三字段。"""
    roll = __import__("unittest.mock", fromlist=["Mock"]).Mock(return_value=11)
    monkeypatch.setattr(theatre.secrets, "randbelow", roll)
    provider = _FakeProvider([actor(), host()])
    result = theatre.advance(provider, scene(), [], "开场", "秋", move())
    roll.assert_called_once_with(20)
    assert result["check"] == {"roll": 12, "difficulty": 12, "success": True}
    assert set(result["check"]) == {"roll", "difficulty", "success"}


def test_advance_check_shape_passes_writer_snapshot_validation():
    """② `writer_snapshot` 的校验（roll 1..20 / difficulty 1..100 / success bool）。"""
    provider = _FakeProvider([actor(), host()])
    result = theatre.advance(provider, scene(), [], "开场", "秋", move())
    check = result["check"]
    assert type(check["roll"]) is int and 1 <= check["roll"] <= 20
    assert type(check["difficulty"]) is int and 1 <= check["difficulty"] <= 100
    assert type(check["success"]) is bool


def test_v6_attribute_modifier_changes_the_outcome(monkeypatch):
    """① V6：属性修正不同 → 同一个 roll 的 success 随之变化。"""
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)  # roll = 12
    cards = [{"id": 1, "kind": "rule", "title": "宵禁",
              "fields": {"dc": "潜行:15", "技能": "潜行"}}]

    weak = scene(cast=[seat("秋", 体魄=10), seat("宋")], cards=cards)
    strong = scene(cast=[seat("秋", 体魄=18), seat("宋")], cards=cards)
    low = theatre.advance(_FakeProvider([actor(), host()]), weak, [], "开场", "秋", move())
    high = theatre.advance(_FakeProvider([actor(), host()]), strong, [], "开场", "秋", move())
    assert low["check"] == {"roll": 12, "difficulty": 15, "success": False}
    assert high["check"] == {"roll": 12, "difficulty": 15, "success": True}


def test_v6_skill_modifier_changes_the_outcome(monkeypatch):
    """① V6：技能修正不同 → 同一个 roll 的 success 随之变化。"""
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)  # roll = 12
    cards = [{"id": 1, "kind": "rule", "title": "宵禁",
              "fields": {"dc": "潜行:15", "技能": "潜行"}}]
    prior = _world_with_character("秋", {"体魄": 10}, {"潜行": 3})
    plain = scene(cast=[seat("秋", 体魄=10), seat("宋")], cards=cards)
    plain["world_state_seed"] = __import__(
        "app.generation.play_world", fromlist=["to_payload"]).to_payload(prior)
    result = theatre.advance(_FakeProvider([actor(), host()]), plain, [], "开场", "秋", move())
    # roll 12 + 技能 3 = 15 >= 15
    assert result["check"] == {"roll": 12, "difficulty": 15, "success": True}


def test_growth_is_written_back_and_applies_next_round(monkeypatch):
    """④ 成长写回后下一轮修正值生效（第 2 轮成长到 2 级，说明读到了第 1 轮的写回）。"""
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)  # roll = 12
    cards = [{"id": 1, "kind": "rule", "title": "宵禁",
              "fields": {"dc": "潜行:12", "技能": "潜行"}}]
    base = scene(cast=[seat("秋", 体魄=10), seat("宋")], cards=cards)

    first = theatre.advance(_FakeProvider([actor(), host()]), base, [], "开场", "秋", move())
    growth = first["changes"][0]
    assert growth["origin"] == "engine"
    assert growth["after"]["skills"] == {"潜行": 1}
    assert first["check"]["success"] is True

    # 第 2 轮：把第 1 轮的 changes 折进世界状态（等价于落库后再读）
    from app.generation import play_world as pw

    world = pw.aggregate([{"id": 1, "changes": first["changes"]}], scene=base)
    second_scene = dict(base, world_state_seed=pw.to_payload(world))
    second = theatre.advance(
        _FakeProvider([actor(), host()]), second_scene,
        [{"id": 1, **first}], "继续", "秋", move())
    assert second["changes"][0]["after"]["skills"] == {"潜行": 2}


def test_other_modes_are_untouched_by_the_ruleset():
    """⑥ 只改 tabletop：其他 4 个 mode 的裁决里没有 `check`。"""
    for mode in ("scene", "tavern", "adventure", "simulation"):
        data = scene()
        data["mode"] = mode
        replies = [actor(), actor(), host()]
        if mode == "adventure":
            replies[-1] = json.dumps({**json.loads(host()), "choices": ["甲", "乙", "丙"]})
        if mode == "simulation":
            replies[-1] = json.dumps({**json.loads(host()), "state": "余票 5"})
        provider = _FakeProvider(replies)
        player = None if mode in ("scene", "simulation") else "秋"
        result = theatre.advance(provider, data, [], "开场", player,
                                 move() if player else None)
        assert "check" not in result, mode


# ── upgrade2（U-C / T6.6）：preview_check 与难度档 ────────────────────────


def test_preview_check_formula_and_risk_bands():
    """UC7：`need = difficulty - modifier`；`probability = clamp(21-need,0,20)/20`。"""
    base = rules.preview_check()
    assert base == {"difficulty": 12, "modifier": 0, "need": 12,
                    "probability": 0.45, "risk": "mid"}
    low = rules.preview_check(declared_dc=5)
    assert low["need"] == 5 and low["probability"] == 0.8 and low["risk"] == "low"
    high = rules.preview_check(declared_dc=20)
    assert high["need"] == 20 and high["probability"] == 0.05 and high["risk"] == "high"
    # 极难也永远落在 0..1（不是负数）
    assert rules.preview_check(declared_dc=99)["probability"] == 0.0


def test_preview_check_and_resolve_check_share_one_math():
    state = rules.ActorState(name="秋", attributes={"体魄": 14}, skills={"潜行": 3})
    table = rules.Rules(attributes=("体魄",), default_skill="潜行", default_dc=12)
    preview = rules.preview_check(actor_state=state, rules=table)
    result = rules.resolve_check(roll=10, actor_state=state, rules=table)
    assert preview["modifier"] == result.modifier
    assert preview["difficulty"] == result.difficulty
    assert result.success == (10 >= preview["need"])


def test_dc_offset_shifts_difficulty_only():
    base = rules.resolve_check(roll=11)
    light = rules.resolve_check(roll=11, dc_offset=-2)
    hard = rules.resolve_check(roll=11, dc_offset=3)
    brutal = rules.resolve_check(roll=11, dc_offset=5)
    assert base.difficulty == 12 and base.success is False       # Z12：default 不变
    assert light.difficulty == 10 and light.success is True
    assert hard.difficulty == 15 and brutal.difficulty == 17
    assert base.modifier == light.modifier == hard.modifier == 0
    # None / 0 与改造前逐字节相同
    assert rules.resolve_check(roll=11, dc_offset=None) == base
    assert rules.resolve_check(roll=11, dc_offset=0) == base


def test_difficulty_offsets_table():
    assert rules.DIFFICULTY_OFFSETS == {"default": 0, "light": -2, "hard": 3, "brutal": 5}
    assert rules.difficulty_offset(None) == 0
    assert rules.difficulty_offset("unknown-level") == 0
    assert rules.difficulty_offset("brutal") == 5


def test_round_progress_is_recorded_with_real_numbers():
    data = scene()
    data["mode"] = "tabletop"
    provider = _FakeProvider([actor(), host()])
    result = theatre.advance(provider, data, [], "开场", "秋", move())
    progress = result["progress"]
    assert [item["key"] for item in progress] == [
        "read_cards", "actor_turns", "host_verdict", "apply_state"]
    assert [item["step"] for item in progress] == [1, 2, 3, 4]
    for item in progress:
        assert isinstance(item["ms"], int) and item["ms"] >= 0
        assert item["ok"] is True and item["label"]
    assert progress[1]["count"] == 1


def test_opening_difficulty_reaches_the_check():
    data = scene()
    data["mode"] = "tabletop"
    data["difficulty"] = "hard"
    result = theatre.advance(_FakeProvider([actor(), host()]), data, [], "开场", "秋", move())
    assert result["check"]["difficulty"] == 15
