# -*- coding: utf-8 -*-
"""QA 独立验证（批次 1 · 文游链路上的世界状态）：落库 / 注入 / 投影 / 继承。

重点核三件实现者自测容易「测不到」的事：

1. **落库真的发生**：`branch()` 在缺 `world_state` 时会用 `rounds` 重算，
   所以只断言 HTTP 返回值**证明不了** UPDATE 发出去过。这里用**全新 Session
   直接读库**，才能抓住 SQLAlchemy「JSON 列按值相等判脏」的坑。
2. **R7 逐字段脱敏**：`ledger` / `dropped` 会随 `world_state` 回给前端。
3. **`writer_snapshot()` 的 `events[].changes`**：形状不变、秘密被剔掉。

跑法：pytest tests/test_qa_core3_theatre.py -q
"""
from __future__ import annotations

import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.generation.theatre import KIND, writer_snapshot
from app.models import AssistantMessage, Project, StoryCard
from app.routers import theatre

URL = "/api/projects/1/theatre"
ACT = dict(action="推开门", speech="等一下。", leave=False)
HOST = json.dumps(dict(consequence="风吹灭了灯", hook="灯芯是谁换的", end=False))


def actor(mark, **kwargs):
    return json.dumps({**ACT, "belief": mark, "intent": "试探" + mark, **kwargs})


def host(*changes):
    return json.dumps(dict(consequence="风吹灭了灯", hook="灯芯是谁换的", end=False,
                           changes=list(changes)))


def change(kind, target, after, reason="本轮行动"):
    return dict(kind=kind, target=target, before="", after=after, reason=reason)


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add(Project(id=1, title="海港", plot_bible={"characters": [
            dict(name="秋", card={"声纹": {"口头禅": ["快哉"]}})]}))
        db.add(StoryCard(id=1, project_id=1, kind="character", title="宋",
                         fields={"speech": "极短"}))
        db.add(StoryCard(id=50, project_id=1, kind="item", title="旧船票", fields={}))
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


def opening(http, indices=(0, 1)):
    cards = http.get(URL).json()["cards"]
    seats = [dict(key=cards[i]["key"], version=cards[i]["version"], secret=f"secret{i}",
                  boundary=f"boundary{i}", goal=f"goal{i}") for i in indices]
    return dict(request_id=uuid4().hex,
                opening=dict(chapter=1, place="北港", conflict="最后一班船", seats=seats))


def play(http, **data):
    response = http.post(URL, json={"request_id": uuid4().hex, **data})
    assert response.is_success, response.text
    return response.json()


# ── 1. 落库（P1：SQLAlchemy JSON 列按值相等判脏） ────────────────────────


def test_world_state_is_really_persisted_not_just_returned(env):
    http, factory, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"),
                                 host(change("item", "旧船票", "两张", "捡到"))]
    tip = play(http, **opening(http))
    round_id = tip["summary"]["id"]

    # 全新 Session 读库：绕过 branch() 的「缺 world_state 就重算」兜底。
    with factory() as db:
        row = db.scalar(select(AssistantMessage).where(AssistantMessage.id == round_id))
        stored = row.payload["world_state"]

    assert stored["version"] == "play-world-v1"
    entry = stored["objects"]["item"]["旧船票"]
    assert entry["after"] == "两张"
    assert entry["turn_id"] == round_id          # 自增主键落进了世界状态
    assert stored["turn_count"] == 1
    # 落库形状（跨批次契约）
    assert set(stored) == {"version", "objects", "ledger", "checkpoint",
                           "turn_count", "dropped"}
    # round.dropped 也一起落库
    assert row.payload["round"]["dropped"] == []
    # 下一轮的父子关系照旧
    assert row.payload["path"] == []


def test_dropped_changes_are_persisted_with_a_readable_reason(env):
    http, factory, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        host(change("item", "万能钥匙", "一把", "模型凭空给出"),
             change("scene", "北港", "夜色已深", "船离岸")),
    ]
    tip = play(http, **opening(http))
    with factory() as db:
        row = db.scalar(select(AssistantMessage).where(
            AssistantMessage.id == tip["summary"]["id"]))
        dropped = row.payload["round"]["dropped"]
        objects = row.payload["world_state"]["objects"]
    assert len(dropped) == 1
    assert dropped[0]["accepted"] is False
    assert dropped[0]["reject_reason"].startswith("unknown_item")
    assert dropped[0]["target"] == "万能钥匙"
    # 被拒条目只进 ledger，绝不进 objects
    assert "万能钥匙" not in objects.get("item", {})
    assert objects["scene"]["北港"]["after"] == "夜色已深"


def test_sibling_branch_does_not_inherit_the_other_branch_state(env):
    http, factory, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"),
                                 host(change("scene", "北港", "甲分支"))]
    root = play(http, **opening(http))
    provider.chat.side_effect = [actor("丙"), actor("丁"),
                                 host(change("scene", "码头", "乙分支"))]
    left = play(http, parent_id=root["summary"]["id"])
    provider.chat.side_effect = [actor("戊"), actor("己"),
                                 host(change("scene", "仓库", "丙分支"))]
    right = play(http, parent_id=root["summary"]["id"])
    assert "码头" in left["world_state"]["objects"]["scene"]
    assert "仓库" in right["world_state"]["objects"]["scene"]
    assert "仓库" not in left["world_state"]["objects"]["scene"]
    assert "码头" not in right["world_state"]["objects"]["scene"]


# ── 2. 注入（B2）与 R7 ───────────────────────────────────────────────────


def test_world_state_is_injected_into_the_host_prompt_and_has_no_secret(env):
    http, factory, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"), host(change("item", "旧船票", "两张", "捡到")),
        actor("丙"), actor("丁"), HOST,
    ]
    first = play(http, **opening(http))
    play(http, parent_id=first["summary"]["id"])
    context = json.loads(provider.chat.call_args_list[-1].args[1])
    assert context["world_state"]["item"]["旧船票"]["after"] == "两张"
    assert context["world_state"]["truncated"] == 0
    assert set(context["world_state"]) == {
        "scene", "character", "relationship", "resource", "rule", "item", "truncated"}
    assert "secret0" not in json.dumps(context, ensure_ascii=False)
    assert "secret1" not in json.dumps(context, ensure_ascii=False)


def test_r7_redacts_ledger_field_by_field_end_to_end(env):
    http, factory, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        host(change("character", "秋", "secret0 已经写进状态", "说漏嘴"),
             change("character", "宋", "站在门口", "走进来")),
    ]
    tip = play(http, **opening(http))
    dropped = tip["rounds"][-1]["dropped"]
    assert len(dropped) == 1
    assert dropped[0]["reject_reason"].startswith("contains_secret")
    # 不含秘密的字段保留（可审计），含秘密的字段抹空
    assert dropped[0]["target"] == "秋"
    assert dropped[0]["after"] == ""
    assert dropped[0]["reason"] == "说漏嘴"
    assert "secret0" not in json.dumps(dropped, ensure_ascii=False)
    # 同一份 ledger 不能换个地方再泄漏一次
    world = tip["world_state"]
    assert "secret0" not in json.dumps(world, ensure_ascii=False)
    assert world["objects"]["character"]["宋"]["after"] == "站在门口"


def test_secret_is_not_echoed_through_the_reject_reason(env):
    """`reject_reason` 里不能带 target：target 本身可能就是秘密。"""
    http, factory, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        host(change("character", "秋", "secret1 被念出来", "说漏嘴")),
    ]
    tip = play(http, **opening(http))
    dropped = tip["rounds"][-1]["dropped"][0]
    assert "secret1" not in dropped["reject_reason"]
    assert dropped["reject_reason"].startswith("contains_secret")


def test_structured_quantity_survives_the_round_trip_through_the_router(env):
    http, factory, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        host(dict(kind="item", target="旧船票", before="", after="两张", reason="买到",
                  op="gain", qty=2, unit="张", owner="秋")),
    ]
    tip = play(http, **opening(http))
    entry = tip["world_state"]["objects"]["item"]["旧船票"]
    assert entry["after"] == {"name": "旧船票", "qty": 2, "unit": "张", "owner": "秋"}
    assert entry["depleted"] is False and entry["mixed"] is False
    # 模型自报余额的 set 被 R9 挡掉
    provider.chat.side_effect = [
        actor("丙"), actor("丁"),
        host(dict(kind="item", target="旧船票", before="", after="九张", reason="报数",
                  op="set", qty=9)),
    ]
    second = play(http, parent_id=tip["summary"]["id"])
    assert second["world_state"]["objects"]["item"]["旧船票"]["after"]["qty"] == 2
    assert second["rounds"][-1]["dropped"][0]["reject_reason"].startswith(
        "model_cannot_set_balance")


def test_legacy_free_text_changes_keep_working_through_the_router(env):
    """老回合（无 op/qty）必须原样可用，after 仍是自由文本。"""
    http, factory, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"),
                                 host(change("character", "秋", "手里攥着船票"))]
    tip = play(http, **opening(http))
    entry = tip["world_state"]["objects"]["character"]["秋"]
    assert entry["after"] == "手里攥着船票"
    assert entry["origin"] == "legacy_text"
    assert isinstance(entry["after"], str)


# ── 3. 跨场继承（B3） ────────────────────────────────────────────────────


def test_next_scene_carries_the_seed_and_can_spend_inherited_balance(env):
    http, factory, provider = env
    provider.chat.side_effect = [
        actor("甲"), actor("乙"),
        host(dict(kind="item", target="旧船票", before="", after="两张", reason="买到",
                  op="gain", qty=2, unit="张", owner="秋")),
    ]
    data = opening(http)
    data["opening"]["chapter"] = 3
    first = play(http, **data)
    keep = [item["id"] for item in first["recollections"]
            if item["kind"] in ("belief", "shift")]
    nxt = opening(http)
    nxt["opening"].update(place="邮局", chapter=4,
                          continuity=dict(source=first["summary"]["id"], keep=keep))
    provider.chat.side_effect = [
        actor("丙"), actor("丁"),
        host(dict(kind="item", target="旧船票", before="", after="用掉一张", reason="送人",
                  op="lose", qty=1)),
    ]
    second = play(http, **nxt)
    seed = second["scene"]["world_state_seed"]
    assert seed["version"] == "play-world-v1" and "ledger" not in seed
    assert seed["from_turn_id"] == first["summary"]["id"]
    assert seed["inherited_at_chapter"] == 4
    assert seed["objects"]["item"]["旧船票"]["origin"] == "inherited"
    assert seed["objects"]["item"]["旧船票"]["reason"].startswith("继承自第 3 场：")
    # 继承的余额在下一场可以继续花（R10 用 seed 的余额判透支）
    assert second["world_state"]["objects"]["item"]["旧船票"]["after"]["qty"] == 1
    assert second["rounds"][-1]["dropped"] == []


def test_earlier_chapter_is_still_refused(env):
    http, factory, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"), host()]
    data = opening(http)
    data["opening"]["chapter"] = 3
    first = play(http, **data)
    keep = [item["id"] for item in first["recollections"]]
    nxt = opening(http)
    nxt["opening"].update(chapter=2, continuity=dict(source=first["summary"]["id"], keep=keep))
    assert http.post(URL, json=nxt).status_code == 409


def test_inherited_seed_object_is_visible_to_the_host_prompt(env):
    http, factory, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"),
                                 host(change("scene", "北港", "入夜"))]
    data = opening(http)
    data["opening"]["chapter"] = 3
    first = play(http, **data)
    keep = [item["id"] for item in first["recollections"]]
    nxt = opening(http)
    nxt["opening"].update(chapter=4, continuity=dict(source=first["summary"]["id"], keep=keep))
    provider.chat.side_effect = [actor("丙"), actor("丁"), HOST]
    play(http, **nxt)
    context = json.loads(provider.chat.call_args_list[-1].args[1])
    assert context["world_state"]["scene"]["北港"]["after"] == "入夜"
    assert context["world_state"]["scene"]["北港"]["reason"].startswith("继承自第 3 场：")


# ── 4. writer_snapshot（B4 + 偏离 4：events[].changes） ──────────────────


SECRET = "林是内应"


@pytest.fixture
def snapshot_db():
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Project(id=1, title="海港"))
        db.add(AssistantMessage(
            id=1, project_id=1, role="assistant", kind=KIND, text="甲板",
            payload={
                "path": [], "mode": "scene",
                "scene": {
                    "chapter": 3, "place": "甲板", "conflict": "拦住信使",
                    "cast": [{"name": "林", "secret": SECRET, "goal": "", "boundary": ""},
                             {"name": "莫", "secret": "", "goal": "", "boundary": ""}],
                    "engine_cards": [{"id": 7, "kind": "item", "title": "船票",
                                      "fields": {}}],
                },
                "round": {
                    "event": "钟响了", "moves": [], "memories": [],
                    "consequence": "信使掉了信", "hook": "灯芯是谁换的", "end": False,
                    "changes": [
                        {"kind": "item", "target": "船票", "before": "", "after": "两张",
                         "reason": "捡到"},
                        {"kind": "character", "target": "林", "before": "",
                         "after": f"{SECRET}已经暴露", "reason": "说漏嘴"},
                    ],
                },
            }))
        db.add(AssistantMessage(
            id=2, project_id=1, role="assistant", kind=KIND, text="甲板",
            payload={
                "path": [1], "mode": "scene",
                "round": {
                    "event": "涨潮", "moves": [], "memories": [],
                    "consequence": "进了水", "hook": "第二个悬念", "end": False,
                    "changes": [{"kind": "scene", "target": "甲板", "before": "",
                                 "after": "进水", "reason": "潮水"}],
                },
            }))
        db.commit()
        yield db
    engine.dispose()


def test_snapshot_changes_shape_is_unchanged_and_leaks_are_removed(snapshot_db):
    snapshot = writer_snapshot(snapshot_db, 1, 2)
    event = snapshot["events"][0]
    # ① 形状不变：仍是同名键 + 同构的 changes 列表
    assert set(event) == {"round_id", "event", "moves", "consequence", "state",
                          "check", "changes"}
    assert isinstance(event["changes"], list)
    # ② 不合秘密的条目逐字保留（不是被改写成别的形状）
    assert event["changes"] == [
        {"kind": "item", "target": "船票", "before": "", "after": "两张", "reason": "捡到"}]
    # ③ 含秘密的条目整条剔除，秘密不在快照的任何一处
    assert len(event["changes"]) == 1
    assert SECRET not in json.dumps(snapshot, ensure_ascii=False)
    # ④ 其它回合不受影响
    assert snapshot["events"][1]["changes"] == [
        {"kind": "scene", "target": "甲板", "before": "", "after": "进水", "reason": "潮水"}]


def test_snapshot_still_carries_the_world_state_projection(snapshot_db):
    snapshot = writer_snapshot(snapshot_db, 1, 2)
    world = snapshot["world_state"]
    assert world["version"] == "play-world-v1"
    assert "ledger" not in world
    assert set(world) == {"version", "objects", "checkpoint", "turn_count"}
    assert world["objects"]["item"]["船票"]["after"] == "两张"
    assert world["objects"]["scene"]["甲板"]["after"] == "进水"
    # 含秘密的对象不投影
    assert "林" not in world["objects"].get("character", {})
    assert world["turn_count"] == 2


def test_snapshot_is_deterministic_and_hash_stable(snapshot_db):
    first = writer_snapshot(snapshot_db, 1, 2)
    second = writer_snapshot(snapshot_db, 1, 2)
    assert first == second
    assert first["content_hash"] == second["content_hash"]


def test_snapshot_world_state_carries_ancestor_state_when_last_round_is_empty(snapshot_db):
    snapshot_db.add(AssistantMessage(
        id=3, project_id=1, role="assistant", kind=KIND, text="甲板",
        payload={"path": [1, 2], "mode": "scene",
                 "round": {"event": "静场", "moves": [], "memories": [],
                           "consequence": "无事", "hook": "", "end": False,
                           "changes": []}}))
    snapshot_db.commit()
    # 分支上的历史回合仍有状态 → 不是 None
    assert writer_snapshot(snapshot_db, 1, 3)["world_state"] is not None
