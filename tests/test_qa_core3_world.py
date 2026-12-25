# -*- coding: utf-8 -*-
"""QA 独立验证（批次 1 · 世界状态引擎内核 `play_world`）。

与 `tests/test_play_world.py`（实现者自测）**互不引用**：本文件只依赖
`docs/PRD-core3.md` / `docs/ARCH-core3.md` 写下的验收口径，用例一条条对着
R1–R12、数量运算边界、legacy 兼容、投影、继承、幂等来写。

跑法：pytest tests/test_qa_core3_world.py -q
"""
from __future__ import annotations

import json

import pytest

from app.generation import play_world as pw

SCENE = {
    "chapter": 3,
    "place": "北港",
    "cast": [
        {"name": "秋", "secret": "秋的女儿在城南"},
        {"name": "宋", "secret": ""},
    ],
    "engine_cards": [
        {"id": 7, "kind": "item", "title": "旧船票", "fields": {}},
        {"id": 8, "kind": "item", "title": "铜钥匙", "fields": {}},
        {"id": 9, "kind": "faction", "title": "船帮", "fields": {}},
        {"id": 10, "kind": "custom", "title": "潮汐", "fields": {}},
        {"id": 11, "kind": "rule", "title": "宵禁", "fields": {}},
    ],
}


def chg(kind, target, after="新状态", reason="本轮行动", **extra):
    return {"kind": kind, "target": target, "before": "", "after": after,
            "reason": reason, **extra}


def turn(tid, *changes):
    return {"id": tid, "changes": list(changes)}


def drop_reasons(state):
    return [e.reject_reason for e in state.ledger if not e.accepted]


# ── R1 脏数据 ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("bad", [
    "不是对象",
    {"kind": "mood", "target": "秋", "after": "晴"},          # kind 不在六类
    {"kind": "character", "target": "   ", "after": "站住"},   # target 空
    {"kind": "character", "target": 7, "after": "站住"},       # target 非文本
    {"kind": "character", "target": "秋", "after": {"qty": 1}},  # after 非文本
    {"kind": "character", "target": "秋", "after": "站住", "reason": ["x"]},
    {"kind": "item", "target": "旧船票", "after": "一张", "op": "gain"},  # 有 op 无 qty
])
def test_r1_malformed_entries_are_dropped(bad):
    state = pw.aggregate([turn(1, bad)], scene=SCENE)
    assert state.objects == {}
    assert state.ledger and all(not e.accepted for e in state.ledger)
    assert state.ledger[0].reject_reason.startswith("malformed")


def test_validate_changes_tolerates_non_list():
    assert pw.validate_changes(None, {}) == ([], [])
    assert pw.validate_changes({"kind": "scene"}, {}) == ([], [])


# ── R2–R6 未知对象白名单（B12 来源白名单） ───────────────────────────────


@pytest.mark.parametrize("kind,target,code", [
    ("character", "路人甲", "unknown_character"),      # R2
    ("relationship", "路人甲", "unknown_relationship"),  # R3
    ("item", "万能钥匙", "unknown_item"),               # R4
    ("resource", "银两", "unknown_resource"),           # R5
    ("rule", "海禁", "unknown_rule"),                   # R6
])
def test_r2_to_r6_unknown_targets_are_rejected(kind, target, code):
    state = pw.aggregate([turn(1, chg(kind, target, "凭空出现"))], scene=SCENE)
    assert state.objects.get(kind, {}) == {}
    assert drop_reasons(state)[0].startswith(code)


def test_r2_r3_accept_cast_members_and_prior_objects():
    state = pw.aggregate([
        turn(1, chg("character", "秋", "警觉"), chg("relationship", "秋", "与宋有旧")),
    ], scene=SCENE)
    assert state.objects["character"]["秋"].after == "警觉"
    assert state.objects["relationship"]["秋"].after == "与宋有旧"


def test_r4_r5_r6_accept_frozen_cards():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张"), chg("resource", "船帮", "三成抽成"),
             chg("resource", "潮汐", "涨"), chg("rule", "宵禁", "亥时封街")),
    ], scene=SCENE)
    assert set(state.objects["item"]) == {"旧船票"}
    assert set(state.objects["resource"]) == {"船帮", "潮汐"}
    assert set(state.objects["rule"]) == {"宵禁"}


def test_prior_objects_extend_the_whitelist_for_later_turns():
    """第 1 轮由自由场景产出的对象，第 2 轮起成为合法 target。"""
    state = pw.aggregate([
        turn(1, chg("scene", "北港", "入夜")),
        turn(2, chg("scene", "北港", "封港"), chg("item", "铜钥匙", "一把")),
    ], scene=SCENE)
    assert state.objects["scene"]["北港"].after == "封港"
    assert state.objects["item"]["铜钥匙"].after == "一把"


def test_scene_kind_is_never_whitelisted():
    state = pw.aggregate([turn(1, chg("scene", "随便哪个地名", "开场"))], scene=SCENE)
    assert state.objects["scene"]["随便哪个地名"].after == "开场"


def test_whitelist_is_recomputed_per_turn_not_per_call():
    """第 1 轮产出的对象不能给同一轮的其它条目背书——它必须来自 prior。"""
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张"), chg("item", "旧船票", "三张")),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after == "三张"


# ── R7 秘密隔离 ──────────────────────────────────────────────────────────


def test_r7_rejects_when_secret_is_in_target_after_or_reason():
    secret = "秋的女儿在城南"
    for payload in (
        chg("character", secret, "被念出来"),
        chg("character", "秋", f"他说：{secret}"),
        chg("character", "秋", "说漏嘴", reason=secret),
    ):
        state = pw.aggregate([turn(1, payload)], scene=SCENE, secrets=[secret])
        assert drop_reasons(state)[0].startswith("contains_secret")
        assert secret not in json.dumps(pw.to_payload(state), ensure_ascii=False)


def test_r7_ledger_entry_is_redacted_field_by_field():
    """R7 命中时 ledger / dropped 逐字段脱敏（会随 world_state 回给前端）。"""
    secret = "秋的女儿在城南"
    state = pw.aggregate([
        turn(1, chg("character", "秋", f"他说：{secret}", reason="说漏嘴")),
    ], scene=SCENE, secrets=[secret])
    entry = state.ledger[0]
    assert entry.accepted is False
    # 不含秘密的字段保留（否则连「哪个对象越界」都查不出来）。
    assert entry.kind == "character"
    assert entry.target == "秋"
    assert entry.reason == "说漏嘴"
    # 含秘密的字段被整体抹空。
    assert entry.after == ""
    assert secret not in json.dumps(pw.to_payload(state), ensure_ascii=False)


def test_r7_reject_reason_never_carries_the_target_or_the_secret():
    secret = "秋的女儿在城南"
    state = pw.aggregate([
        turn(1, chg("character", secret, "被念出来", reason="说漏嘴")),
    ], scene=SCENE, secrets=[secret])
    entry = state.ledger[0]
    assert entry.target == ""
    assert secret not in entry.reject_reason
    assert entry.reject_reason.startswith("contains_secret")


def test_r7_ignores_secrets_shorter_than_three_chars():
    state = pw.aggregate(
        [turn(1, chg("character", "秋", "怀里揣着猫"))], scene=SCENE, secrets=["猫"])
    assert state.objects["character"]["秋"].after == "怀里揣着猫"
    assert state.dropped == ()


def test_r7_secret_is_not_passed_by_via_writer_projection():
    secret = "秋的女儿在城南"
    state = pw.aggregate([turn(1, chg("character", "秋", f"{secret}已写进状态"))],
                         scene=SCENE, secrets=[secret])
    projected = pw.project_public(state, [secret])
    assert secret not in json.dumps(projected, ensure_ascii=False)


@pytest.mark.xfail(
    reason="KNOWN-DEFECT(P3)：R7 只扫 target/after/reason，不扫 owner/unit；"
           "而 theatre._leaks_private 扫 7 个字段——同一判据两套口径。"
           "秘密落在 owner 时会进 public['world_state'] 注入提示词。",
    strict=False,
)
def test_r7_should_also_cover_owner_and_unit():
    secret = "秋的女儿在城南"
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "一张", "捡到", op="gain", qty=1,
                    unit="张", owner=secret)),
    ], scene=SCENE, secrets=[secret])
    assert secret not in json.dumps(pw.render_for_prompt(state), ensure_ascii=False)


# ── R8–R9 来源与权限 ─────────────────────────────────────────────────────


def test_r8_op_only_for_item_and_resource():
    state = pw.aggregate(
        [turn(1, chg("character", "秋", "强壮", op="gain", qty=1))], scene=SCENE)
    assert drop_reasons(state)[0].startswith("op_only_for_item_resource")


def test_r9_model_cannot_set_balance_but_engine_can():
    state = pw.aggregate(
        [turn(1, chg("item", "旧船票", "三张", op="set", qty=3))], scene=SCENE)
    assert drop_reasons(state)[0].startswith("model_cannot_set_balance")
    assert state.objects.get("item", {}) == {}

    state = pw.aggregate(
        [turn(1, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
         turn(2, chg("item", "旧船票", "五张", op="set", qty=5, origin="engine"))],
        scene=SCENE)
    assert state.objects["item"]["旧船票"].after["qty"] == 5
    assert state.objects["item"]["旧船票"].origin == "engine"


def test_author_origin_is_trusted_for_set():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "一张", op="gain", qty=1, unit="张")),
        turn(2, chg("item", "旧船票", "九张", op="set", qty=9, origin="author")),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after["qty"] == 9


# ── R10–R11 数量运算边界 ─────────────────────────────────────────────────


def test_gain_lose_accumulate_and_zero_marks_depleted_without_deleting():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张", owner="秋")),
        turn(2, chg("item", "旧船票", "用掉一张", op="lose", qty=1)),
        turn(3, chg("item", "旧船票", "用完了", op="lose", qty=1)),
    ], scene=SCENE)
    entry = state.objects["item"]["旧船票"]
    assert entry.after == {"name": "旧船票", "qty": 0, "unit": "张", "owner": "秋"}
    assert entry.depleted is True   # 归零保留条目，不删除
    assert entry.seq == 3
    # ledger 记录了完整的前后余额
    last = [e for e in state.ledger if e.accepted][-1]
    assert last.before["qty"] == 1 and last.after["qty"] == 0


def test_r10_insufficient_keeps_balance_untouched():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
        turn(2, chg("item", "旧船票", "三张", op="lose", qty=3)),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after["qty"] == 2
    reason = [e for e in state.ledger if not e.accepted][0].reject_reason
    assert reason.startswith("insufficient")
    assert "现有 2" in reason and "尝试消耗 3" in reason


def test_r11_no_prior_balance_blocks_lose_and_set():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "一张", op="lose", qty=1)),
    ], scene=SCENE)
    assert drop_reasons(state)[0].startswith("no_prior_balance")
    # set 由 engine 发出也仍然需要既有余额（模型发起的 set 先被 R9 挡掉）
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "一张", op="set", qty=1, origin="engine")),
    ], scene=SCENE)
    assert drop_reasons(state)[0].startswith("no_prior_balance")
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "一张", op="set", qty=1)),
    ], scene=SCENE)
    assert drop_reasons(state)[0].startswith("model_cannot_set_balance")


def test_r11_unit_mismatch_is_rejected_without_conversion():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
        turn(2, chg("item", "旧船票", "一枚", op="lose", qty=1, unit="枚")),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after == {
        "name": "旧船票", "qty": 2, "unit": "张", "owner": ""}
    reason = [e for e in state.ledger if not e.accepted][0].reject_reason
    assert reason.startswith("unit_mismatch") and "张" in reason and "枚" in reason


def test_r11_name_mismatch_is_rejected():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
        turn(2, chg("item", "旧船票", "一张", op="lose", qty=1, name="新船票")),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after["qty"] == 2
    assert [e for e in state.ledger if not e.accepted][0].reject_reason.startswith(
        "name_mismatch")


def test_r11_balance_overflow_is_rejected_not_truncated():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "九千九百九十九张", op="gain", qty=9999, unit="张")),
        turn(2, chg("item", "旧船票", "再来一张", op="gain", qty=1)),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after["qty"] == 9999
    assert [e for e in state.ledger if not e.accepted][0].reject_reason.startswith(
        "balance_overflow")


def test_owner_handover_is_allowed_and_tracked():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张", owner="秋")),
        turn(2, chg("item", "旧船票", "交给宋", op="lose", qty=1, owner="宋")),
    ], scene=SCENE)
    entry = state.objects["item"]["旧船票"]
    assert entry.after["owner"] == "宋" and entry.after["qty"] == 1
    handover = [e for e in state.ledger if e.accepted][-1]
    assert handover.before["owner"] == "秋" and handover.after["owner"] == "宋"


# ── R12 单回合上限 ───────────────────────────────────────────────────────


def test_r12_more_than_eight_changes_drops_the_excess():
    changes = [chg("scene", f"地点{i}", "变化") for i in range(11)]
    state = pw.aggregate([turn(1, *changes)], scene=SCENE)
    assert len(state.objects["scene"]) == pw.MAX_CHANGES_PER_TURN == 8
    excess = [e for e in state.ledger if not e.accepted]
    assert len(excess) == 3
    assert all(e.reject_reason.startswith("too_many") for e in excess)


# ── 混合形态（结构化 vs legacy 自由文本） ────────────────────────────────


def test_legacy_free_text_changes_still_work_end_to_end():
    """老回合（没有 op / qty / unit / owner）必须原样可用。"""
    state = pw.aggregate([
        turn(1, chg("character", "秋", "手里攥着船票")),
        turn(2, chg("resource", "船帮", "抽成三成")),
    ], scene=SCENE)
    assert state.objects["character"]["秋"].after == "手里攥着船票"
    assert state.objects["character"]["秋"].origin == "legacy_text"
    assert state.objects["resource"]["船帮"].after == "抽成三成"
    assert state.objects["character"]["秋"].mixed is False


def test_structured_entry_wins_over_a_later_legacy_change():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张", owner="秋")),
        turn(2, chg("item", "旧船票", "纸发黄了", reason="放久了")),
    ], scene=SCENE)
    entry = state.objects["item"]["旧船票"]
    # 余额不动，只更新 reason / turn_id / seq，并标记 mixed
    assert entry.after == {"name": "旧船票", "qty": 2, "unit": "张", "owner": "秋"}
    assert entry.mixed is True
    assert entry.reason == "放久了" and entry.turn_id == 2 and entry.seq == 2


def test_legacy_then_structured_starts_from_zero_balance():
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张")),
        turn(2, chg("item", "旧船票", "捡到一张", op="gain", qty=1, unit="张")),
    ], scene=SCENE)
    entry = state.objects["item"]["旧船票"]
    assert entry.after["qty"] == 1        # 自由文本里的「两张」不可解析 → 从 0 起算
    assert entry.mixed is True
    # 反向（先 legacy 后结构化）不允许 lose
    state = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张")),
        turn(2, chg("item", "旧船票", "用掉一张", op="lose", qty=1)),
    ], scene=SCENE)
    assert state.objects["item"]["旧船票"].after == "两张"
    assert [e for e in state.ledger if not e.accepted][0].reject_reason.startswith(
        "no_prior_balance")


# ── 聚合口径 ─────────────────────────────────────────────────────────────


def test_latest_write_wins_and_seq_counts_per_object():
    state = pw.aggregate([
        turn(1, chg("scene", "北港", "入夜")),
        turn(2, chg("scene", "北港", "封港"), chg("scene", "码头", "空")),
        turn(3, chg("scene", "北港", "天亮了")),
    ], scene=SCENE)
    assert state.objects["scene"]["北港"].after == "天亮了"
    assert state.objects["scene"]["北港"].seq == 3
    assert state.objects["scene"]["码头"].seq == 1


def test_aggregate_is_pure_and_byte_for_byte_idempotent():
    rounds = [
        turn(1, chg("scene", "北港", "入夜")),
        turn(2, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张", owner="秋")),
        turn(3, chg("item", "万能钥匙", "一把")),
    ]
    a = pw.aggregate(rounds, scene=SCENE, secrets=["秋的女儿在城南"])
    b = pw.aggregate(rounds, scene=SCENE, secrets=["秋的女儿在城南"])
    assert pw.to_payload(a) == pw.to_payload(b)
    dumps = {json.dumps(pw.to_payload(pw.aggregate(rounds, scene=SCENE)),
                        ensure_ascii=False, sort_keys=True) for _ in range(3)}
    assert len(dumps) == 1
    # 输入不被就地改写
    assert rounds[1]["changes"][0]["op"] == "gain"


def test_aggregate_does_not_leak_mutations_back_into_prior_state():
    base = pw.aggregate([turn(1, chg("scene", "北港", "入夜"))], scene=SCENE)
    nxt = pw.apply_turn(base, turn(2, chg("scene", "北港", "封港")), scene=SCENE)
    assert base.objects["scene"]["北港"].after == "入夜"
    assert nxt.objects["scene"]["北港"].after == "封港"
    assert base.turn_count == 1 and nxt.turn_count == 2


def test_ledger_is_capped_but_objects_are_not():
    rounds = [turn(i, chg("scene", f"地点{i}", "变化")) for i in range(1, 61)]
    state = pw.aggregate(rounds, scene=SCENE)
    assert len(state.ledger) == pw.LEDGER_LIMIT == 50
    assert len(state.objects["scene"]) == 60


def test_dropped_reports_only_the_last_turn():
    state = pw.aggregate([
        turn(1, chg("item", "万能钥匙", "一把")),
        turn(2, chg("scene", "北港", "入夜")),
    ], scene=SCENE)
    assert state.dropped == ()
    assert [e.accepted for e in state.ledger] == [False, True]


def test_rejected_entries_never_reach_objects():
    state = pw.aggregate([
        turn(1, chg("item", "万能钥匙", "一把"), chg("character", "路人甲", "出现"),
             chg("item", "旧船票", "两张", op="set", qty=2),
             chg("scene", "北港", "入夜")),
    ], scene=SCENE)
    assert "万能钥匙" not in state.objects.get("item", {})
    assert "路人甲" not in state.objects.get("character", {})
    assert set(state.objects) == {"scene"}
    assert len([e for e in state.ledger if not e.accepted]) == 3


# ── 序列化 ───────────────────────────────────────────────────────────────


def test_payload_roundtrip_is_lossless():
    state = pw.aggregate([
        turn(1, chg("scene", "北港", "入夜")),
        turn(2, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张", owner="秋"),
             chg("item", "万能钥匙", "一把")),
    ], scene=SCENE)
    payload = pw.to_payload(state)
    assert payload["version"] == pw.WORLD_STATE_VERSION == "play-world-v1"
    assert payload["turn_count"] == 2
    again = pw.from_payload(payload)
    assert pw.to_payload(again) == payload
    # 落库形状的键（跨批次契约，§3.2.2）
    entry = payload["objects"]["item"]["旧船票"]
    assert set(entry) == {"after", "reason", "turn_id", "seq", "origin",
                          "origin_ref", "mixed", "depleted"}
    assert set(payload["ledger"][0]) == {"turn_id", "seq", "kind", "target", "before",
                                        "after", "reason", "accepted", "reject_reason"}
    assert set(payload) == {"version", "objects", "ledger", "checkpoint",
                            "turn_count", "dropped"}


def test_from_payload_falls_back_on_unknown_version_or_garbage():
    rounds = [turn(1, chg("scene", "北港", "入夜"))]
    for payload in (None, {}, {"version": "play-world-v0", "objects": {}},
                    {"version": pw.WORLD_STATE_VERSION, "objects": "坏数据"}):
        state = pw.from_payload(payload, fallback_turns=rounds)
        assert state.objects["scene"]["北港"].after == "入夜"
    assert pw.from_payload(None).objects == {}


# ── 投影 ─────────────────────────────────────────────────────────────────


def test_render_for_prompt_only_carries_objects_and_truncates():
    changes = [chg("scene", f"地点{i}", f"状态{i}") for i in range(45)]
    state = pw.aggregate([turn(1, *changes[:8])] +
                         [turn(i, chg("scene", f"地点{i}", f"状态{i}")) for i in range(8, 45)],
                         scene=SCENE)
    block = pw.render_for_prompt(state)
    assert block["truncated"] == 5           # 45 - 40
    total = sum(len(block[kind]) for kind in pw.OBJECT_KINDS)
    assert total == pw.MAX_OBJECTS_IN_PROMPT == 40
    assert set(block) == set(pw.OBJECT_KINDS) | {"truncated"}
    sample = next(iter(block["scene"].values()))
    assert set(sample) == {"after", "reason", "since_turn"}


def test_project_public_returns_none_for_empty_state():
    assert pw.project_public(pw.empty_state(), []) is None
    assert pw.project_public(pw.aggregate([turn(1, chg("item", "万能钥匙", "一把"))],
                                          scene=SCENE), []) is None


def test_project_public_hides_ledger_and_private_fields():
    secret = "秋的女儿在城南"
    state = pw.aggregate([
        turn(1, chg("character", "秋", "警觉", reason="船靠岸")),
        turn(2, chg("character", "宋", f"{secret}已经公开")),
    ], scene=SCENE, secrets=[secret])
    public = pw.project_public(state, [secret])
    assert "ledger" not in public and "objects" in public
    assert set(public) == {"version", "objects", "checkpoint", "turn_count"}
    assert secret not in json.dumps(public, ensure_ascii=False)
    # 三个字段全被抹空的对象整条丢弃
    assert "宋" not in public["objects"]["character"]
    assert public["objects"]["character"]["秋"]["reason"] == "船靠岸"


# ── 跨场继承（B3） ───────────────────────────────────────────────────────


def test_seed_for_inherit_drops_ledger_and_rewrites_origin():
    secret = "秋的女儿在城南"
    prev = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张", owner="秋")),
        turn(2, chg("character", "宋", f"{secret}）")),
    ], scene=SCENE, secrets=[secret])
    seed = pw.seed_for_inherit(prev, from_turn_id=12, chapter=4, from_chapter=3,
                               secrets=[secret])
    assert "ledger" not in seed
    assert seed["from_turn_id"] == 12 and seed["inherited_at_chapter"] == 4
    entry = seed["objects"]["item"]["旧船票"]
    assert entry["origin"] == "inherited"
    assert entry["reason"].startswith("继承自第 3 场：")
    assert entry["turn_id"] == 1
    assert secret not in json.dumps(seed, ensure_ascii=False)


def test_seed_without_from_chapter_falls_back_to_generic_reason():
    prev = pw.aggregate([turn(1, chg("scene", "北港", "入夜"))], scene=SCENE)
    seed = pw.seed_for_inherit(prev, from_turn_id=3, chapter=2)
    assert seed["objects"]["scene"]["北港"]["reason"].startswith("继承自上一场：")


def test_inherited_seed_survives_a_non_empty_round_list():
    """§3.10 示例 `aggregate(rounds) if rounds else world` 会在这里丢掉 seed。"""
    prev = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张")),
    ], scene=SCENE)
    seed = pw.seed_for_inherit(prev, from_turn_id=1, chapter=4, from_chapter=3)
    state = pw.aggregate([turn(2, chg("scene", "码头", "下雨"))],
                         scene=SCENE, prior=pw.from_payload(seed))
    assert state.objects["item"]["旧船票"].after["qty"] == 2
    assert state.objects["scene"]["码头"].after == "下雨"


def test_inherited_balance_can_be_spent_in_the_next_scene():
    prev = pw.aggregate([
        turn(1, chg("item", "旧船票", "两张", op="gain", qty=2, unit="张", owner="秋")),
    ], scene=SCENE)
    seed = pw.seed_for_inherit(prev, from_turn_id=1, chapter=4, from_chapter=3)
    state = pw.aggregate([turn(2, chg("item", "旧船票", "用掉一张", op="lose", qty=1))],
                         scene=SCENE, prior=pw.from_payload(seed))
    assert state.objects["item"]["旧船票"].after["qty"] == 1
    assert state.objects["item"]["旧船票"].depleted is False


def test_apply_turn_equals_single_step_aggregate():
    base = pw.aggregate([turn(1, chg("scene", "北港", "入夜"))], scene=SCENE)
    step = pw.apply_turn(base, turn(2, chg("item", "旧船票", "两张", op="gain", qty=2,
                                           unit="张")), scene=SCENE)
    folded = pw.aggregate([turn(1, chg("scene", "北港", "入夜")),
                           turn(2, chg("item", "旧船票", "两张", op="gain", qty=2,
                                       unit="张"))], scene=SCENE)
    assert pw.to_payload(step) == pw.to_payload(folded)
