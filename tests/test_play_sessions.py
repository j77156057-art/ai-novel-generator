# -*- coding: utf-8 -*-
"""文游分区（B5）：session 存储 + 6 个 `/play/*` 端点。

跑法：pytest tests/test_play_sessions.py -q
"""
from __future__ import annotations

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
from app.generation import theatre as stage
from app.models import AssistantMessage, Project, StoryCard
from app.routers import play, theatre

PLAY = "/api/projects/1/play/sessions"
THEATRE = "/api/projects/1/theatre"
ACT = dict(action="推开门", speech="等一下。", leave=False)


def actor(mark, **extra):
    return json.dumps({**ACT, "belief": mark, "intent": "试探" + mark, **extra})


def host(*changes, **extra):
    return json.dumps(dict(consequence="风吹灭了灯", hook="灯芯是谁换的",
                           end=False, changes=list(changes), **extra))


def change(kind, target, after, reason="本轮行动"):
    return dict(kind=kind, target=target, before="", after=after, reason=reason)


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="海港", plot_bible={"characters": [
                dict(name="秋", card={"声纹": {"口头禅": ["快哉"]}}),
                dict(name="宋", card={"声纹": {"口头禅": ["行"]}}),
            ]}),
            Project(id=2, title="别的书", plot_bible={"characters": [
                dict(name="甲", card={}), dict(name="乙", card={})]}),
            StoryCard(id=1, project_id=1, kind="item", title="旧船票", fields={}),
        ])
    app = FastAPI()
    app.include_router(play.router)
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


# ── 目录与建局 ────────────────────────────────────────────────────────────


def test_partition_lists_four_games(env):
    """V1：分区首页可见 4 款游戏；没开过局时 sessions 为空。"""
    http, _, _ = env
    body = http.get(PLAY).json()
    assert [g["genre"] for g in body["genres"]] == [
        "adventure", "tabletop", "simulation", "theatre"]
    assert [g["label"] for g in body["genres"]] == [
        "文字冒险", "跑团", "模拟经营", "角色剧场"]
    assert all(g["description"] and g["modes"] for g in body["genres"])
    assert body["sessions"] == []


def test_create_session_returns_contract_shape(env):
    http, factory, _ = env
    response = http.post(PLAY, json={
        "request_id": uuid4().hex, "genre": "adventure", "title": "暴雨中的车站"})
    assert response.status_code == 201, response.text
    session = response.json()["session"]
    assert set(session) == {
        "id", "genre", "mode", "title", "root_id", "status", "turn_count",
        "last_turn_id", "checkpoints", "created_at", "sealed_at"}
    assert session["genre"] == "adventure"
    assert session["mode"] == "adventure"
    assert session["title"] == "暴雨中的车站"
    assert session["root_id"] is None
    assert session["status"] == "active"
    assert session["turn_count"] == 0 and session["last_turn_id"] is None
    assert session["checkpoints"] == [] and session["sealed_at"] is None
    with factory() as db:
        row = db.get(AssistantMessage, session["id"])
        assert row.kind == "play_session"
        assert row.dedupe_key.startswith("play-session:")


def test_create_session_defaults_title_to_genre_label(env):
    http, _, _ = env
    body = http.post(PLAY, json={"request_id": uuid4().hex, "genre": "tabletop"})
    assert body.status_code == 201
    assert body.json()["session"]["title"] == "跑团"
    assert body.json()["session"]["mode"] == "tabletop"


def test_create_session_is_idempotent_and_signature_checked(env):
    http, factory, _ = env
    payload = {"request_id": uuid4().hex, "genre": "theatre", "mode": "tavern"}
    first = http.post(PLAY, json=payload)
    again = http.post(PLAY, json=payload)
    # B2-O2（U1 已批准）：首次 201（创建）、幂等重放 200（不是「又创建了一次」）
    assert first.status_code == 201 and again.status_code == 200
    assert first.json() == again.json()
    conflict = http.post(PLAY, json={**payload, "mode": "scene"})
    assert conflict.status_code == 409
    assert "请求编号" in conflict.json()["detail"]
    with factory() as db:
        assert len(db.scalars(select(AssistantMessage).where(
            AssistantMessage.kind == "play_session")).all()) == 1


@pytest.mark.parametrize("genre,mode", [
    ("adventure", "tabletop"), ("tabletop", "scene"), ("simulation", "adventure"),
])
def test_genre_rejects_foreign_mode(env, genre, mode):
    http, _, _ = env
    response = http.post(PLAY, json={
        "request_id": uuid4().hex, "genre": genre, "mode": mode})
    assert response.status_code == 422
    assert "只能用" in response.json()["detail"]


def test_theatre_genre_allows_both_scene_and_tavern(env):
    http, _, _ = env
    for mode in ("scene", "tavern"):
        response = http.post(PLAY, json={
            "request_id": uuid4().hex, "genre": "theatre", "mode": mode})
        assert response.status_code == 201, response.text
        assert response.json()["session"]["mode"] == mode


def test_unknown_genre_is_rejected(env):
    http, _, _ = env
    response = http.post(PLAY, json={"request_id": uuid4().hex, "genre": "shooter"})
    assert response.status_code == 422
    assert "不在分区里" in response.json()["detail"]


def test_create_session_requires_known_project(env):
    http, _, _ = env
    assert http.post("/api/projects/9/play/sessions",
                     json={"request_id": uuid4().hex, "genre": "adventure"}
                     ).status_code == 404
    assert http.get("/api/projects/9/play/sessions").status_code == 404


# ── 开一局 + 绑定根行 ────────────────────────────────────────────────────


def start_theatre(http, chapter=1, mode="scene"):
    cards = http.get(THEATRE).json()["cards"]
    seats = [dict(key=cards[i]["key"], version=cards[i]["version"],
                  secret=f"secret{i}", boundary=f"b{i}", goal=f"g{i}")
             for i in (0, 1)]
    return dict(request_id=uuid4().hex,
                opening=dict(chapter=chapter, place="北港", conflict="最后一班船",
                             seats=seats, mode=mode))


def open_scene(http, provider, *changes, mode="scene", player=None, move=None):
    data = start_theatre(http, mode=mode)
    replies = []
    if player:
        replies.append(actor("配合"))
    else:
        replies += [actor("甲"), actor("乙")]
    replies.append(host(*changes))
    provider.chat.side_effect = replies
    payload = {**data, "request_id": data["request_id"]}
    if player:
        payload.update(player=player, move=move or ACT)
    return http.post(THEATRE, json=payload)


def test_open_and_bind_root(env):
    http, factory, provider = env
    session = http.post(PLAY, json={"request_id": uuid4().hex,
                                    "genre": "theatre", "mode": "scene"}
                        ).json()["session"]
    root = open_scene(http, provider, change("scene", "北港", "夜色已深"))
    assert root.is_success, root.text
    root_id = root.json()["summary"]["id"]

    bound = http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root_id})
    assert bound.status_code == 200, bound.text
    assert bound.json()["session"]["root_id"] == root_id
    assert bound.json()["session"]["turn_count"] == 1
    assert bound.json()["session"]["last_turn_id"] == root_id
    # 再绑一次同一根行：幂等。
    assert http.post(f"{PLAY}/{session['id']}/bind",
                     json={"root_id": root_id}).status_code == 200


def test_bind_rejects_non_root_and_foreign_and_missing(env):
    http, _, provider = env
    session = http.post(PLAY, json={"request_id": uuid4().hex,
                                    "genre": "theatre"}).json()["session"]
    root = open_scene(http, provider).json()["summary"]["id"]
    provider.chat.side_effect = [actor("甲"), actor("乙"), host()]
    child = http.post(THEATRE, json={"request_id": uuid4().hex,
                                     "parent_id": root}).json()["summary"]["id"]
    # 中间某一轮不是根行
    assert http.post(f"{PLAY}/{session['id']}/bind",
                     json={"root_id": child}).status_code == 409
    # 别的书
    assert http.post("/api/projects/2/play/sessions",
                     json={"request_id": uuid4().hex, "genre": "theatre"}
                     ).json() 
    assert http.post(f"{PLAY}/{session['id']}/bind",
                     json={"root_id": 999999}).status_code == 404
    # 不是 theatre_turn（这里用 session 自己的 id）
    assert http.post(f"{PLAY}/{session['id']}/bind",
                     json={"root_id": session["id"]}).status_code == 404


def test_session_detail_returns_performance_with_world_state(env):
    http, _, provider = env
    session = http.post(PLAY, json={"request_id": uuid4().hex,
                                    "genre": "theatre"}).json()["session"]
    root = open_scene(http, provider, change("scene", "北港", "夜色已深"))
    root_id = root.json()["summary"]["id"]
    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root_id})

    body = http.get(f"{PLAY}/{session['id']}").json()
    assert body["session"]["root_id"] == root_id
    performance = body["performance"]
    assert set(performance) >= {"scene", "summary", "rounds", "recollections",
                                "plans", "world_state"}
    assert performance["world_state"]["objects"]["scene"]["北港"]["after"] == "夜色已深"
    assert performance["summary"]["id"] == root_id


def test_unbound_session_has_no_performance(env):
    http, _, _ = env
    session = http.post(PLAY, json={"request_id": uuid4().hex,
                                    "genre": "adventure"}).json()["session"]
    body = http.get(f"{PLAY}/{session['id']}").json()
    assert body["performance"] is None
    assert body["session"]["root_id"] is None
    assert http.get(f"{PLAY}/999999").status_code == 404


# ── V1：多款游戏、多个存档互不串状态 ────────────────────────────────────


def test_two_games_two_saves_never_share_state(env):
    """V1：同一项目 ≥2 款游戏 ≥2 个存档，各自 `root_id` 的聚合格互不相交。"""
    http, _, provider = env
    scene_session = http.post(PLAY, json={"request_id": uuid4().hex,
                                          "genre": "theatre", "mode": "scene"}
                              ).json()["session"]
    scene_root = open_scene(
        http, provider, change("scene", "北港", "甲场夜色已深")).json()["summary"]["id"]
    http.post(f"{PLAY}/{scene_session['id']}/bind", json={"root_id": scene_root})

    table_session = http.post(PLAY, json={"request_id": uuid4().hex,
                                          "genre": "tabletop", "mode": "tabletop"}
                              ).json()["session"]
    table_root = open_scene(
        http, provider, change("item", "旧船票", "乙场捡到两张"),
        mode="tabletop", player="秋").json()["summary"]["id"]
    http.post(f"{PLAY}/{table_session['id']}/bind", json={"root_id": table_root})

    assert scene_root != table_root
    first = http.get(f"{PLAY}/{scene_session['id']}").json()
    second = http.get(f"{PLAY}/{table_session['id']}").json()

    def targets_of(performance):
        return {
            (kind, target)
            for kind, bucket in performance["world_state"]["objects"].items()
            if kind != "truncated"
            for target in bucket
        }

    first_keys, second_keys = targets_of(first["performance"]), targets_of(second["performance"])
    assert first_keys and second_keys
    assert first_keys.isdisjoint(second_keys), (first_keys, second_keys)
    assert first["session"]["root_id"] != second["session"]["root_id"]
    assert first["performance"]["summary"]["id"] == scene_root
    assert second["performance"]["summary"]["id"] == table_root


def test_second_save_in_same_session_is_a_separate_root(env):
    """同一款游戏也可以开多个存档：各自一个 root_id，互不影响。"""
    http, _, provider = env
    roots = []
    for index in range(2):
        session = http.post(PLAY, json={"request_id": uuid4().hex,
                                        "genre": "theatre"}).json()["session"]
        root = open_scene(http, provider,
                          change("scene", f"地点{index}", f"状态{index}")
                          ).json()["summary"]["id"]
        http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root})
        roots.append((session["id"], root))
    assert roots[0][1] != roots[1][1]
    for index, (sid, root) in enumerate(roots):
        world = http.get(f"{PLAY}/{sid}").json()["performance"]["world_state"]
        assert world["objects"]["scene"] == {
            f"地点{index}": {**world["objects"]["scene"][f"地点{index}"]}}
        assert f"地点{1 - index}" not in json.dumps(world, ensure_ascii=False)


# ── 存档点 / 封存 ────────────────────────────────────────────────────────


def test_checkpoints_are_listed_and_ordered(env):
    http, _, provider = env
    session = http.post(PLAY, json={"request_id": uuid4().hex,
                                    "genre": "theatre"}).json()["session"]
    root = open_scene(http, provider).json()["summary"]["id"]
    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root})
    provider.chat.side_effect = [actor("甲"), actor("乙"), host()]
    child = http.post(THEATRE, json={"request_id": uuid4().hex,
                                     "parent_id": root}).json()["summary"]["id"]

    for turn_id, label in ((child, "拿到船票"), (root, "开场")):
        response = http.post(f"{PLAY}/{session['id']}/checkpoints",
                             json={"turn_id": turn_id, "label": label})
        assert response.status_code == 200, response.text
    marks = response.json()["session"]["checkpoints"]
    assert [m["turn_id"] for m in marks] == [root, child]
    assert [m["label"] for m in marks] == ["开场", "拿到船票"]
    assert all(m["created_at"] for m in marks)


def test_checkpoint_rejects_turn_outside_the_branch(env):
    http, _, provider = env
    session = http.post(PLAY, json={"request_id": uuid4().hex,
                                    "genre": "theatre"}).json()["session"]
    # 没绑定 → 409
    assert http.post(f"{PLAY}/{session['id']}/checkpoints",
                     json={"turn_id": 1, "label": "x"}).status_code == 409
    root = open_scene(http, provider).json()["summary"]["id"]
    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root})
    other = open_scene(http, provider).json()["summary"]["id"]
    assert other != root
    assert http.post(f"{PLAY}/{session['id']}/checkpoints",
                     json={"turn_id": other, "label": "越界"}).status_code == 409


def test_seal_is_idempotent_and_blocks_writes(env):
    http, _, provider = env
    session = http.post(PLAY, json={"request_id": uuid4().hex,
                                    "genre": "theatre"}).json()["session"]
    root = open_scene(http, provider).json()["summary"]["id"]
    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root})

    first = http.post(f"{PLAY}/{session['id']}/seal")
    assert first.status_code == 200
    sealed = first.json()["session"]
    assert sealed["status"] == "sealed" and sealed["sealed_at"]
    again = http.post(f"{PLAY}/{session['id']}/seal").json()["session"]
    assert again["sealed_at"] == sealed["sealed_at"]

    assert http.post(f"{PLAY}/{session['id']}/checkpoints",
                     json={"turn_id": root, "label": "x"}).status_code == 409

    fresh = http.post(PLAY, json={"request_id": uuid4().hex,
                                  "genre": "theatre"}).json()["session"]
    http.post(f"{PLAY}/{fresh['id']}/seal")
    assert http.post(f"{PLAY}/{fresh['id']}/bind",
                     json={"root_id": root}).status_code == 409


def test_sessions_list_is_per_project(env):
    http, _, _ = env
    mine = http.post(PLAY, json={"request_id": uuid4().hex,
                                 "genre": "theatre"}).json()["session"]
    http.post("/api/projects/2/play/sessions",
              json={"request_id": uuid4().hex, "genre": "adventure"})
    listed = http.get(PLAY).json()["sessions"]
    assert [item["id"] for item in listed] == [mine["id"]]
    assert http.get("/api/projects/2/play/sessions").json()["sessions"]


# ── U1：session 行不得被 `list_messages` 误读 ─────────────────────────────


def test_play_session_rows_are_not_chat_history(env):
    http, factory, provider = env
    session = http.post(PLAY, json={"request_id": uuid4().hex,
                                    "genre": "theatre"}).json()["session"]
    root = open_scene(http, provider).json()["summary"]["id"]
    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root})
    with factory() as db:
        assert not list_messages(db, 1)
        assert db.scalar(select(AssistantMessage).where(
            AssistantMessage.kind == "play_session")) is not None
        # `/theatre` 绝不自动建 session：局数只能等于显式建的那几个。
        assert len(db.scalars(select(AssistantMessage).where(
            AssistantMessage.kind == "play_session")).all()) == 1


def test_theatre_never_creates_sessions_on_its_own(env):
    http, factory, provider = env
    open_scene(http, provider)
    with factory() as db:
        assert db.scalars(select(AssistantMessage).where(
            AssistantMessage.kind == "play_session")).all() == []


# ── B2-O1：一个根只能被一局占用 ──────────────────────────────────────────


def test_a_root_can_only_be_bound_by_one_session(env):
    """B2-O1：两个 session 绑同一个根 → 第二次 409（否则两局其实是同一场戏）。"""
    http, _, provider = env
    root = open_scene(http, provider).json()["summary"]["id"]
    first = http.post(PLAY, json={"request_id": uuid4().hex,
                                  "genre": "theatre", "mode": "scene"}
                      ).json()["session"]
    second = http.post(PLAY, json={"request_id": uuid4().hex,
                                   "genre": "adventure", "mode": "adventure"}
                       ).json()["session"]
    assert http.post(f"{PLAY}/{first['id']}/bind",
                     json={"root_id": root}).status_code == 200
    conflict = http.post(f"{PLAY}/{second['id']}/bind", json={"root_id": root})
    assert conflict.status_code == 409
    assert "另一局" in conflict.json()["detail"]
    # 被拒的那一局仍然是未绑定状态，没有半途写入。
    assert http.get(f"{PLAY}/{second['id']}").json()["session"]["root_id"] is None
    # 自己重复绑同一个根仍然幂等 200。
    assert http.post(f"{PLAY}/{first['id']}/bind",
                     json={"root_id": root}).status_code == 200


# ── B7：从存档点继续不继承存档点之后的变更 ────────────────────────────────


def test_continue_from_checkpoint_does_not_inherit_later_changes(env):
    """V4：从存档点继续 → 新分支的 `world_state` 不含存档点之后的变更。"""
    http, _, provider = env
    session = http.post(PLAY, json={"request_id": uuid4().hex,
                                    "genre": "theatre"}).json()["session"]
    root = open_scene(http, provider, change("scene", "北港", "开场")).json()["summary"]["id"]
    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root})

    provider.chat.side_effect = [actor("甲"), actor("乙"),
                                 host(change("scene", "北港", "第二轮"))]
    child = http.post(THEATRE, json={"request_id": uuid4().hex,
                                     "parent_id": root}).json()["summary"]["id"]

    marked = http.post(f"{PLAY}/{session['id']}/checkpoints",
                       json={"turn_id": root, "label": "开场"})
    assert marked.status_code == 200

    # 从存档点（根）继续：新分支只继承根及之前的状态
    provider.chat.side_effect = [actor("甲"), actor("乙"),
                                 host(change("scene", "北港", "分支"))]
    branch = http.post(THEATRE, json={"request_id": uuid4().hex,
                                      "parent_id": root}).json()
    assert branch["world_state"]["objects"]["scene"]["北港"]["after"] == "分支"
    assert "第二轮" not in json.dumps(branch["world_state"], ensure_ascii=False)

    # 存档点之后的那条分支仍然看得到自己的变更（互不影响）
    detail = http.get(f"{THEATRE}/{child}").json()
    assert detail["world_state"]["objects"]["scene"]["北港"]["after"] == "第二轮"

    # 会话详情把 `world_state.checkpoint` 覆盖成本分支上最近的存档点
    performance = http.get(f"{PLAY}/{session['id']}").json()["performance"]
    assert performance["world_state"]["checkpoint"] == root
