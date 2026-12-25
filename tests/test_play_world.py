# -*- coding: utf-8 -*-
"""世界状态引擎内核（`play_world`）：聚合 / 校验 / 数量运算 / 继承 / 投影。

跑法：pytest tests/test_play_world.py -q
"""
from __future__ import annotations

import json

import pytest

from app.generation import play_world as pw

SCENE = {
    "chapter": 3,
    "place": "北港",
    "cast": [
        {"name": "秋", "secret": "秋的私密"},
        {"name": "宋", "secret": "宋的私密"},
    ],
    "engine_cards": [
        {"id": 7, "kind": "item", "title": "旧船票", "fields": {}},
        {"id": 8, "kind": "rule", "title": "宵禁", "fields": {}},
        {"id": 9, "kind": "faction", "title": "船帮", "fields": {}},
        {"id": 10, "kind": "custom", "title": "潮汐", "fields": {}},
    ],
}


def turn(tid: int, *changes: dict) -> dict:
    return {"id": tid, "changes": list(changes)}


def change(kind: str, target: str, after: str = "新状态", reason: str = "本轮行动", **extra) -> dict:
    return {"kind": kind, "target": target, "before": "", "after": after,
            "reason": reason, **extra}


# ── 聚合 ──────────────────────────────────────────────────────────────────


def test_empty_state_has_no_objects():
    state = pw.empty_state()
    assert state.objects == {}
    assert state.ledger == ()
    assert state.turn_count == 0
    assert state.version == pw.WORLD_STATE_VERSION


def test_missing_changes_key_yields_empty_state():
    """老 payload 的回合可能根本没有 `changes` 键。"""
    state = pw.aggregate([{"id": 1}, {"id": 2, "changes": None}])
    assert state.objects == {}
    assert state.turn_count == 2


def test_latest_write_wins_per_kind_and_target():
    state = pw.aggregate([
        turn(1, change("scene", "北港", "夜色已深")),
        turn(2, change("scene", "北港", "天亮了")),
    ], scene=SCENE)
    assert state.objects["scene"]["北港"].after == "天亮了"
    assert state.objects["scene"]["北港"].turn_id == 2
    assert state.objects["scene"]["北港"].seq == 2


def test_object_survives_twenty_rounds():
    """V2：第 1 轮获得的道具，第 20 轮仍在快照里。"""
    turns = [turn(1, change("item", "旧船票", "两张"))]
    turns += [turn(i, change("scene", f"地点{i}", "变化")) for i in range(2, 21)]
    state = pw.aggregate(turns, scene=SCENE)
    assert state.objects["item"]["旧船票"].after == "两张"
    assert state.objects["item"]["旧船票"].turn_id == 1
    assert state.turn_count == 20


def test_aggregate_is_idempotent_byte_for_byte():
    turns = [turn(1, change("item", "旧船票", "两张")),
             turn(2, change("scene", "北港", "夜色已深"))]
    payloads = [json.dumps(pw.to_payload(pw.aggregate(turns, scene=SCENE)),
                           sort_keys=True, ensure_ascii=False) for _ in range(3)]
    assert payloads[0] == payloads[1] == payloads[2]


def test_ledger_is_capped_at_fifty():
    turns = [turn(i, change("scene", f"地点{i}", "变化")) for i in range(1, 81)]
    state = pw.aggregate(turns, scene=SCENE)
    assert len(state.ledger) == pw.LEDGER_LIMIT
    assert state.ledger[-1].target == "地点80"
    # objects 不封顶
    assert len(state.objects["scene"]) == 80


def test_sibling_branches_do_not_bleed():
    """`aggregate` 只折叠传入的回合，兄弟分支天然隔离。"""
    shared = [turn(1, change("scene", "北港", "开场"))]
    branch_a = pw.aggregate(shared + [turn(2, change("scene", "分支甲", "甲"))], scene=SCENE)
    branch_b = pw.aggregate(shared + [turn(3, change("scene", "分支乙", "乙"))], scene=SCENE)
    assert "分支甲" not in str(pw.to_payload(branch_b))
    assert "分支乙" not in str(pw.to_payload(branch_a))


# ── 校验 R1–R12 ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("bad", [
    "不是对象",
    {"kind": "weather", "target": "风", "after": "大"},
    {"kind": "scene", "target": "  ", "after": "夜"},
    {"kind": "scene", "target": "北港", "after": 12},
])
def test_r1_malformed_is_dropped(bad):
    accepted, dropped = pw.validate_changes([bad], pw.known_objects(SCENE, pw.empty_state()))
    assert accepted == []
    assert dropped[0].reject_reason.startswith("malformed")


def test_r2_unknown_character():
    _, dropped = pw.validate_changes(
        [change("character", "陌生人")], pw.known_objects(SCENE, pw.empty_state()))
    assert dropped[0].reject_reason.startswith("unknown_character")


def test_r3_unknown_relationship():
    _, dropped = pw.validate_changes(
        [change("relationship", "秋与海")], pw.known_objects(SCENE, pw.empty_state()))
    assert dropped[0].reject_reason.startswith("unknown_relationship")


def test_r4_unknown_item_is_rejected_even_with_card_whitelist():
    known = pw.known_objects(SCENE, pw.empty_state())
    accepted, _ = pw.validate_changes([change("item", "旧船票")], known)
    assert len(accepted) == 1
    _, dropped = pw.validate_changes([change("item", "万能钥匙")], known)
    assert dropped[0].reject_reason.startswith("unknown_item")


def test_r5_unknown_resource_accepts_faction_and_custom_cards():
    known = pw.known_objects(SCENE, pw.empty_state())
    for target in ("船帮", "潮汐", "旧船票"):
        accepted, _ = pw.validate_changes([change("resource", target)], known)
        assert len(accepted) == 1, target
    _, dropped = pw.validate_changes([change("resource", "金条")], known)
    assert dropped[0].reject_reason.startswith("unknown_resource")


def test_r6_unknown_rule():
    known = pw.known_objects(SCENE, pw.empty_state())
    accepted, _ = pw.validate_changes([change("rule", "宵禁")], known)
    assert len(accepted) == 1
    _, dropped = pw.validate_changes([change("rule", "魔法")], known)
    assert dropped[0].reject_reason.startswith("unknown_rule")


def test_scene_kind_is_never_whitelisted():
    accepted, dropped = pw.validate_changes(
        [change("scene", "任意新地点")], pw.known_objects(SCENE, pw.empty_state()))
    assert dropped == []
    assert len(accepted) == 1


def test_r7_secret_is_filtered_out():
    known = pw.known_objects(SCENE, pw.empty_state())
    for payload in (
        change("character", "秋", "秋的私密"),
        change("character", "秋", "正常", reason="因为秋的私密"),
    ):
        _, dropped = pw.validate_changes([payload], known, secrets=["秋的私密"])
        assert dropped[0].reject_reason.startswith("contains_secret")


def test_r7_ignores_secrets_shorter_than_three_chars():
    known = pw.known_objects(SCENE, pw.empty_state())
    accepted, dropped = pw.validate_changes(
        [change("character", "秋", "他的猫")], known, secrets=["猫"])
    assert dropped == [] and len(accepted) == 1


def test_r8_op_only_for_item_resource():
    known = pw.known_objects(SCENE, pw.empty_state())
    _, dropped = pw.validate_changes(
        [change("character", "秋", "强", op="gain", qty=1)], known)
    assert dropped[0].reject_reason.startswith("op_only_for_item_resource")


def test_r9_model_cannot_set_balance():
    known = pw.known_objects(SCENE, pw.empty_state())
    _, dropped = pw.validate_changes(
        [change("item", "旧船票", "三张", op="set", qty=3)], known)
    assert dropped[0].reject_reason.startswith("model_cannot_set_balance")
    accepted, dropped = pw.validate_changes(
        [change("item", "旧船票", "三张", op="set", qty=3, origin="engine")], known)
    assert dropped == [] and len(accepted) == 1


def test_r12_too_many_changes():
    known = pw.known_objects(SCENE, pw.empty_state())
    changes = [change("scene", f"地点{i}") for i in range(10)]
    accepted, dropped = pw.validate_changes(changes, known)
    assert len(accepted) == pw.MAX_CHANGES_PER_TURN
    assert len(dropped) == 2
    assert dropped[0].reject_reason.startswith("too_many")


def test_dropped_entries_never_pollute_objects():
    state = pw.aggregate(
        [turn(1, change("item", "万能钥匙", "一把"), change("scene", "北港", "夜"))],
        scene=SCENE)
    assert "万能钥匙" not in state.objects.get("item", {})
    assert state.objects["scene"]["北港"].after == "夜"
    assert [e.accepted for e in state.ledger] == [True, False]
    assert state.dropped[0].reject_reason.startswith("unknown_item")


# ── 数量运算（B11） ───────────────────────────────────────────────────────


def test_gain_accumulates_and_lose_decrements():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "两张", op="gain", qty=2, unit="张", owner="秋")),
        turn(2, change("item", "旧船票", "一张", op="lose", qty=1, unit="张")),
    ], scene=SCENE)
    entry = state.objects["item"]["旧船票"]
    assert entry.after == {"name": "旧船票", "qty": 1, "unit": "张", "owner": "秋"}
    assert entry.depleted is False


def test_r10_insufficient_is_rejected_and_balance_unchanged():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
        turn(2, change("item", "旧船票", "三张", op="lose", qty=3, unit="张")),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after["qty"] == 2
    rejected = [e for e in state.ledger if not e.accepted]
    assert rejected and rejected[0].reject_reason.startswith("insufficient")
    assert state.dropped[0].reject_reason.startswith("insufficient")


def test_r11_no_prior_balance_for_lose_and_set():
    state = pw.aggregate(
        [turn(1, change("item", "旧船票", "一张", op="lose", qty=1))], scene=SCENE)
    assert state.objects == {}
    assert state.dropped[0].reject_reason.startswith("no_prior_balance")


def test_r11_unit_mismatch_is_rejected():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
        turn(2, change("item", "旧船票", "一份", op="gain", qty=1, unit="份")),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after["qty"] == 2
    assert state.dropped[0].reject_reason.startswith("unit_mismatch")


def test_r11_name_mismatch_is_rejected():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
        turn(2, change("item", "旧船票", "两张", op="gain", qty=1, unit="张", name="新船票")),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after["qty"] == 2
    assert state.dropped[0].reject_reason.startswith("name_mismatch")


def test_r11_balance_overflow_is_rejected():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "很多", op="gain", qty=9000, unit="张")),
        turn(2, change("item", "旧船票", "更多", op="gain", qty=2000, unit="张")),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after["qty"] == 9000
    assert state.dropped[0].reject_reason.startswith("balance_overflow")


def test_zero_balance_keeps_entry_and_marks_depleted():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "一张", op="gain", qty=1, unit="张")),
        turn(2, change("item", "旧船票", "用掉", op="lose", qty=1, unit="张")),
    ], scene=SCENE)
    entry = state.objects["item"]["旧船票"]
    assert entry.after["qty"] == 0
    assert entry.depleted is True


def test_owner_handover_is_allowed():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "一张", op="gain", qty=1, unit="张", owner="秋")),
        turn(2, change("item", "旧船票", "一张", op="gain", qty=1, unit="张", owner="宋")),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after["owner"] == "宋"


def test_structured_wins_over_later_legacy_and_marks_mixed():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
        turn(2, change("item", "旧船票", "好像还剩两张")),
    ], scene=SCENE)
    entry = state.objects["item"]["旧船票"]
    assert entry.after["qty"] == 2
    assert entry.mixed is True


def test_legacy_then_structured_starts_from_no_balance():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "两张")),
        turn(2, change("item", "旧船票", "两张", op="lose", qty=1)),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after == "两张"
    assert state.dropped[0].reject_reason.startswith("no_prior_balance")


# ── 序列化 / 反序列化 ─────────────────────────────────────────────────────


def test_payload_roundtrip_preserves_state():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "两张", op="gain", qty=2, unit="张", owner="秋")),
        turn(2, change("scene", "北港", "夜色已深")),
    ], scene=SCENE)
    payload = pw.to_payload(state)
    restored = pw.from_payload(payload)
    assert pw.to_payload(restored) == payload


def test_from_payload_falls_back_when_missing_or_wrong_version():
    turns = [turn(1, change("scene", "北港", "夜色已深"))]
    for payload in (None, {}, {"version": "play-world-v0", "objects": {}},
                    {"version": pw.WORLD_STATE_VERSION, "objects": "坏数据"}):
        state = pw.from_payload(payload, fallback_turns=turns)
        assert state.objects["scene"]["北港"].after == "夜色已深"
    assert pw.from_payload(None).objects == {}


def test_to_payload_is_json_serializable():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
    ], scene=SCENE)
    assert json.loads(json.dumps(pw.to_payload(state), ensure_ascii=False))["version"] \
        == pw.WORLD_STATE_VERSION


# ── 注入 / 投影 ───────────────────────────────────────────────────────────


def test_render_for_prompt_shape_and_truncation():
    turns = [turn(i, change("scene", f"地点{i}", "变化")) for i in range(1, 6)]
    state = pw.aggregate(turns, scene=SCENE)
    rendered = pw.render_for_prompt(state)
    assert set(rendered) == set(pw.OBJECT_KINDS) | {"truncated"}
    assert rendered["truncated"] == 0
    assert rendered["scene"]["地点1"] == {"after": "变化", "reason": "本轮行动", "since_turn": 1}
    truncated = pw.render_for_prompt(state, limit=2)
    assert truncated["truncated"] == 3
    assert sum(len(v) for k, v in truncated.items() if k != "truncated") == 2


def test_render_for_prompt_has_no_private_or_backstage_keys():
    state = pw.aggregate([turn(1, change("scene", "北港", "夜"))], scene=SCENE)
    rendered = pw.render_for_prompt(state)
    assert not {"hook", "memories", "plans", "secret"} & set(rendered)


def test_project_public_returns_none_for_empty_state():
    assert pw.project_public(pw.empty_state(), []) is None
    assert pw.project_public(pw.aggregate([{"id": 1}]), ["秘密"]) is None


def test_project_public_filters_private_strings():
    state = pw.aggregate([
        turn(1, change("character", "秋", "秋的私密已写进状态", reason="正常")),
        turn(2, change("scene", "北港", "夜色已深")),
    ], scene=SCENE)
    projected = pw.project_public(state, ["秋的私密"])
    serialized = json.dumps(projected, ensure_ascii=False)
    assert "秋的私密" not in serialized
    assert projected["objects"]["scene"]["北港"]["after"] == "夜色已深"
    assert "ledger" not in projected


def test_project_public_drops_object_when_every_field_is_private():
    state = pw.aggregate(
        [turn(1, change("character", "秋的私密", "秋的私密", reason="秋的私密"))],
        scene=SCENE)
    assert pw.project_public(state, ["秋的私密"]) is None


def test_project_public_is_deterministic():
    state = pw.aggregate([
        turn(1, change("scene", "北港", "夜")),
        turn(2, change("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
    ], scene=SCENE)
    first = json.dumps(pw.project_public(state, []), sort_keys=True, ensure_ascii=False)
    second = json.dumps(pw.project_public(state, []), sort_keys=True, ensure_ascii=False)
    assert first == second


# ── 跨场继承（B3） ────────────────────────────────────────────────────────


def test_seed_for_inherit_carries_snapshot_without_ledger():
    state = pw.aggregate([
        turn(1, change("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
    ], scene=SCENE)
    seed = pw.seed_for_inherit(state, from_turn_id=12, chapter=4, from_chapter=3)
    assert seed["version"] == pw.WORLD_STATE_VERSION
    assert seed["from_turn_id"] == 12
    assert seed["inherited_at_chapter"] == 4
    assert "ledger" not in seed
    entry = seed["objects"]["item"]["旧船票"]
    assert entry["origin"] == "inherited"
    assert entry["reason"].startswith("继承自第 3 场：")
    assert entry["turn_id"] == 1


def test_seed_for_inherit_reruns_secret_filter():
    state = pw.aggregate(
        [turn(1, change("character", "秋", "正常", reason="秋的私密"))], scene=SCENE)
    seed = pw.seed_for_inherit(state, from_turn_id=1, chapter=4, secrets=["秋的私密"])
    assert "秋" not in seed["objects"].get("character", {})


def test_seed_can_be_used_as_prior_for_next_scene():
    previous = pw.aggregate(
        [turn(1, change("item", "旧船票", "两张", op="gain", qty=2, unit="张"))], scene=SCENE)
    seed = pw.seed_for_inherit(previous, from_turn_id=1, chapter=4, from_chapter=3)
    inherited = pw.from_payload(seed)
    nxt = pw.apply_turn(
        inherited, turn(2, change("item", "旧船票", "一张", op="lose", qty=1, unit="张")),
        scene=SCENE)
    assert nxt.objects["item"]["旧船票"].after["qty"] == 1
    assert nxt.turn_count == 1


# ── apply_turn 与 aggregate 同源 ──────────────────────────────────────────


def test_apply_turn_matches_aggregate():
    turns = [
        turn(1, change("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
        turn(2, change("scene", "北港", "夜色已深")),
    ]
    stepped = pw.apply_turn(pw.empty_state(), turns[0], scene=SCENE)
    stepped = pw.apply_turn(stepped, turns[1], scene=SCENE)
    folded = pw.aggregate(turns, scene=SCENE)
    assert pw.to_payload(stepped)["objects"] == pw.to_payload(folded)["objects"]
    assert stepped.turn_count == folded.turn_count


def test_r7_also_covers_owner_unit_and_before():
    """QA-F1：R7 与 `theatre._leaks_private` 同口径，扫 7 个字段。

    `owner` / `unit` 会被引擎写进结构化 `after`，漏扫等于给秘密留一条进
    `public["world_state"]`（全体座位共用的 HOST 提示词）的路。
    """
    secret = "秋的女儿在城南"
    base = dict(op="gain", qty=1, unit="张")
    for extra in ({"owner": secret}, {"unit": secret}, {"before": secret}):
        state = pw.aggregate(
            [turn(1, change("item", "旧船票", "一张", "捡到", **{**base, **extra}))],
            scene=SCENE, secrets=[secret])
        assert state.objects.get("item", {}) == {}, extra
        assert state.dropped[0].reject_reason.startswith("contains_secret"), extra
        assert secret not in json.dumps(pw.render_for_prompt(state), ensure_ascii=False)


def test_r7_redacts_the_leaking_field_only():
    secret = "秋的女儿在城南"
    state = pw.aggregate(
        [turn(1, change("character", "秋", secret, "正常原因"))],
        scene=SCENE, secrets=[secret])
    entry = state.dropped[0]
    assert entry.after == ""
    assert entry.target == "秋" and entry.reason == "正常原因"


# ── B12：物品来源白名单就是 `runtime_cards()` ─────────────────────────────


def test_b12_item_whitelist_comes_from_engine_cards_only():
    """B12：`runtime_cards()` 之外的物品一律丢弃（模型不能凭空造物）。"""
    known = pw.known_objects(SCENE, pw.empty_state())
    assert known["item"] == {"旧船票"}
    accepted, dropped = pw.validate_changes(
        [change("item", "旧船票", "两张"), change("item", "万能钥匙", "一把")], known)
    assert [c["target"] for c in accepted] == ["旧船票"]
    assert dropped[0].reject_reason.startswith("unknown_item")


def test_b12_non_item_cards_do_not_whitelist_items():
    """规则卡 / 势力卡 / 自定义卡都不算物品来源。"""
    scene = {"cast": [{"name": "秋"}], "engine_cards": [
        {"id": 1, "kind": "rule", "title": "宵禁", "fields": {}},
        {"id": 2, "kind": "faction", "title": "船帮", "fields": {}},
        {"id": 3, "kind": "custom", "title": "潮汐", "fields": {}},
    ]}
    known = pw.known_objects(scene, pw.empty_state())
    assert known["item"] == set()
    _, dropped = pw.validate_changes([change("item", "宵禁", "生效")], known)
    assert dropped[0].reject_reason.startswith("unknown_item")


def test_b12_previously_seen_item_stays_usable():
    """已经进过状态的对象不再受卡片白名单限制（否则换场就断）。"""
    prior = pw.aggregate([turn(1, change("item", "旧船票", "两张"))], scene=SCENE)
    known = pw.known_objects({"cast": [], "engine_cards": []}, prior)
    assert known["item"] == {"旧船票"}


# ── B8：与前端同一份输入、同一张映射表 ───────────────────────────────────


def test_frontend_and_backend_agree_on_the_same_input():
    """口径一致性：后端 `aggregate()` 的映射 == 前端 `worldState.test.ts` 的期望。

    前端**不再自己折叠**（`latestChanges` 已删），只读后端投影；这条测试把
    「同一份输入 → 同一张 `(kind, target) → 展示文本` 映射」钉在两边。
    """
    changes = [
        {"kind": "item", "target": "旧船票", "before": "", "after": "两张",
         "reason": "捡到", "op": "gain", "qty": 2, "unit": "张", "owner": "秋"},
        {"kind": "scene", "target": "北港", "before": "", "after": "夜色已深",
         "reason": "船离岸"},
        {"kind": "item", "target": "旧船票", "before": "两张", "after": "一张",
         "reason": "用掉", "op": "lose", "qty": 1, "unit": "张"},
    ]
    state = pw.aggregate([turn(1, changes[0]), turn(2, changes[1], changes[2])],
                         scene=SCENE)
    payload = pw.to_payload(state)

    def text_of(kind: str, target: str) -> str:
        after = payload["objects"][kind][target]["after"]
        if isinstance(after, dict):
            unit = after.get("unit") or ""
            owner = after.get("owner") or ""
            return " · ".join(x for x in (f"{after['qty']}{unit}", owner) if x)
        return str(after)

    mapping = {
        f"{kind}/{target}": text_of(kind, target)
        for kind, bucket in payload["objects"].items()
        for target in bucket
    }
    assert mapping == {"scene/北港": "夜色已深", "item/旧船票": "1张 · 秋"}
    assert payload["turn_count"] == 2


# ── B16 地图与场景移动 ────────────────────────────────────────────────────

MAP_SCENE = {
    "chapter": 1, "place": "北港码头",
    "cast": [{"name": "秋", "secret": "秋的私密"}, {"name": "宋", "secret": ""}],
    "engine_cards": [{"id": 1, "kind": "item", "title": "旧船票", "fields": {}}],
    "place_nodes": [
        {"name": "北港码头", "card_id": 4, "neighbors": "旧仓库", "location": "渡口",
         "time": "深夜", "atmosphere": "潮气", "senses": "浪声"},
        {"name": "旧仓库", "card_id": 7, "neighbors": ""},
    ],
}


def moved(tid: int, to: str, cost: int = 1, reason: str = "绕到后巷") -> dict:
    return {"id": tid, "changes": [], "move": {"to": to, "cost": cost, "reason": reason}}


def test_build_places_adds_reverse_edges():
    places = pw.build_places(MAP_SCENE)
    assert set(places.nodes) == {"北港码头", "旧仓库"}
    assert places.nodes["北港码头"].neighbors == ("旧仓库",)
    # 反向边补齐（无向图）
    assert places.nodes["旧仓库"].neighbors == ("北港码头",)
    assert places.adjacency == "declared"
    assert places.current == "北港码头"
    node = places.nodes["北港码头"]
    assert (node.location, node.time, node.atmosphere, node.senses) == (
        "渡口", "深夜", "潮气", "浪声")
    assert node.card_id == 4


def test_build_places_falls_back_to_fully_connected():
    scene = copy.deepcopy(MAP_SCENE) if False else {
        **MAP_SCENE,
        "place_nodes": [
            {"name": "北港码头", "card_id": 4, "neighbors": ""},
            {"name": "旧仓库", "card_id": 7, "neighbors": ""},
        ],
    }
    places = pw.build_places(scene)
    assert places.adjacency == "fallback_fully_connected"
    state = pw.aggregate([moved(1, "旧仓库")], scene=scene, prior=pw.from_payload(None))
    assert state.places.current == "旧仓库"


def test_build_places_synthesizes_the_opening_place():
    scene = {**MAP_SCENE, "place": "渡口亭"}
    places = pw.build_places(scene)
    assert places.nodes["渡口亭"].origin == "opening"
    assert places.current == "渡口亭"


def test_no_places_key_when_the_scene_has_no_place_nodes():
    """空则不出键（Z5）：三者都不含 `places`，与改造前逐字节相同。"""
    state = pw.aggregate([turn(1, change("scene", "北港", "夜"))], scene=SCENE)
    assert "places" not in pw.to_payload(state)
    assert "places" not in pw.render_for_prompt(state)
    assert "places" not in pw.project_public(state, [])


def test_places_key_appears_once_the_map_is_enabled():
    state = pw.aggregate([turn(1, change("scene", "北港", "夜"))], scene=MAP_SCENE)
    assert pw.to_payload(state)["places"]["current"] == "北港码头"
    assert pw.render_for_prompt(state)["places"]["current"] == "北港码头"
    assert pw.project_public(state, [])["places"]["nodes"]
    assert pw.to_payload(state)["places"]["adjacency"] == "declared"


def test_legacy_payload_without_places_is_read_as_empty():
    state = pw.from_payload({"version": "play-world-v1",
                             "objects": {"scene": {"北港": {
                                 "after": "夜", "reason": "", "turn_id": 1, "seq": 1}}}})
    assert state.places.nodes == {}
    assert pw.from_payload({"version": pw.WORLD_STATE_VERSION, "objects": {},
                            "places": "不是字典"}).places.nodes == {}


def test_valid_move_updates_current_and_logs():
    state = pw.aggregate([moved(1, "旧仓库", cost=2)], scene=MAP_SCENE)
    assert state.places.current == "旧仓库"
    assert state.places.spent == 2
    log = state.places.moves[-1]
    assert (log.to, log.origin_from, log.cost, log.accepted) == (
        "旧仓库", "北港码头", 2, True)
    assert log.reject_reason == ""


def test_r13_unknown_place_is_rejected():
    state = pw.aggregate([moved(1, "不存在的地方")], scene=MAP_SCENE)
    assert state.places.current == "北港码头"
    assert state.places.moves[-1].reject_reason.startswith("unknown_place")


def test_r14_not_adjacent_is_rejected():
    scene = {**MAP_SCENE, "place_nodes": [
        {"name": "北港码头", "card_id": 4, "neighbors": "旧仓库"},
        {"name": "旧仓库", "card_id": 7, "neighbors": ""},
        {"name": "灯塔", "card_id": 9, "neighbors": ""},
    ]}
    state = pw.aggregate([moved(1, "灯塔")], scene=scene)
    assert state.places.current == "北港码头"
    assert state.places.moves[-1].reject_reason.startswith("not_adjacent")


def test_r15_move_budget_exhausted():
    scene = {**MAP_SCENE, "engine_cards": [
        {"id": 1, "kind": "rule", "title": "宵禁", "fields": {"移动预算": 2}}]}
    state = pw.aggregate([moved(1, "旧仓库", cost=2),
                          moved(2, "北港码头", cost=1)], scene=scene)
    assert state.places.budget == 2
    assert state.places.spent == 2
    assert state.places.current == "旧仓库"
    assert state.places.moves[-1].reject_reason.startswith("move_budget_exhausted")


def test_r16_move_contains_secret():
    state = pw.aggregate([moved(1, "旧仓库", reason="因为秋的私密")],
                         scene=MAP_SCENE, secrets=["秋的私密"])
    assert state.places.current == "北港码头"
    assert state.places.moves[-1].reject_reason.startswith("move_contains_secret")
    assert "秋的私密" not in json.dumps(pw.render_for_prompt(state), ensure_ascii=False)


@pytest.mark.parametrize("bad", [
    {"to": "", "cost": 1, "reason": ""},
    {"to": "旧仓库", "cost": 0, "reason": ""},
    {"to": "旧仓库", "cost": 9, "reason": ""},
    {"to": "旧仓库", "cost": "x", "reason": ""},
])
def test_r17_malformed_move(bad):
    state = pw.aggregate([{"id": 1, "changes": [], "move": bad}], scene=MAP_SCENE)
    assert state.places.current == "北港码头"
    assert state.places.moves[-1].reject_reason.startswith("malformed_move")


def test_sibling_branches_do_not_share_the_current_place():
    root = turned = [turn(1, change("scene", "北港", "开场"))]
    moved_branch = pw.aggregate(root + [moved(2, "旧仓库")], scene=MAP_SCENE)
    still_branch = pw.aggregate(root + [turn(2, change("scene", "北港", "另一分支"))],
                                scene=MAP_SCENE)
    assert moved_branch.places.current == "旧仓库"
    assert still_branch.places.current == "北港码头"
    assert "旧仓库" not in json.dumps(still_branch.places.moves, ensure_ascii=False)


def test_seed_for_inherit_carries_the_map_without_moves():
    state = pw.aggregate([moved(1, "旧仓库", cost=2)], scene=MAP_SCENE)
    seed = pw.seed_for_inherit(state, from_turn_id=9, chapter=4, from_chapter=3)
    places = seed["places"]
    assert places["current"] == "旧仓库"
    assert places["moves"] == []
    assert places["spent"] == 2
    assert places["origin"] == "inherited"
    assert all(node["origin"] == "inherited" for node in places["nodes"].values())


def test_places_roundtrip_through_payload():
    state = pw.aggregate([moved(1, "旧仓库", cost=2)], scene=MAP_SCENE)
    payload = pw.to_payload(state)
    restored = pw.from_payload(payload)
    assert restored.places.current == "旧仓库"
    assert restored.places.spent == 2
    assert pw.to_payload(restored) == payload


def test_project_public_filters_secrets_out_of_places():
    scene = {**MAP_SCENE, "place_nodes": [
        {"name": "秋的私密", "card_id": 1, "neighbors": "北港码头"},
        {"name": "北港码头", "card_id": 4, "neighbors": "秋的私密"},
    ]}
    state = pw.aggregate([turn(1, change("scene", "北港", "夜"))],
                         scene=scene, secrets=["秋的私密"])
    projected = pw.project_public(state, ["秋的私密"])
    assert "秋的私密" not in json.dumps(projected, ensure_ascii=False)
    assert "北港码头" in projected["places"]["nodes"]


# ── B5-O1：move_contains_secret 被拒时留痕也要脱敏 ────────────────────────


def test_move_secret_in_reason_is_redacted_from_the_log():
    secret = "秋的女儿在城南"
    state = pw.aggregate([moved(1, "旧仓库", reason=f"因为{secret}")],
                         scene=MAP_SCENE, secrets=[secret])
    log = state.places.moves[-1]
    assert log.accepted is False
    assert log.reject_reason.startswith("move_contains_secret")
    # `to` / `reason` 都抹掉；`origin_from` / `cost` 留着可审计
    assert log.reason == ""
    assert log.to == "" or secret not in log.to
    assert log.origin_from == "北港码头"
    assert log.cost == 1
    assert secret not in json.dumps(pw.to_payload(state), ensure_ascii=False)


def test_move_secret_in_target_is_redacted_from_the_log():
    secret = "秋的女儿在城南"
    state = pw.aggregate([moved(1, secret, reason="跟过去")],
                         scene=MAP_SCENE, secrets=[secret])
    log = state.places.moves[-1]
    assert log.reject_reason.startswith("move_contains_secret")
    assert log.to == "" and log.reason == ""
    assert secret not in json.dumps(pw.to_payload(state), ensure_ascii=False)
    # 也不能从 reject_reason 里漏出来
    assert secret not in log.reject_reason


def test_other_move_rejections_keep_their_audit_fields():
    """非 `move_contains_secret` 的拒绝，留痕字段照旧（别被脱敏顺手抹掉）。"""
    state = pw.aggregate([moved(1, "不存在地点", cost=2, reason="走错了")],
                         scene=MAP_SCENE)
    log = state.places.moves[-1]
    assert log.reject_reason.startswith("unknown_place")
    assert log.to == "不存在地点"
    assert log.reason == "走错了"
    assert log.origin_from == "北港码头"
    assert log.cost == 2
