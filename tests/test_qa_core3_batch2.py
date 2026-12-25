# -*- coding: utf-8 -*-
"""QA 独立验证（批次 2 · 文游分区 = session 存储 + 6 端点 + 分区首页数据口径）。

与 `tests/test_play_sessions.py`（实现者自测）互不引用：本文件只照
`docs/ARCH-core3.md` §3.9.1–§3.9.3 的契约写，自己建库、自己起 FastAPI。

跑法：pytest tests/test_qa_core3_batch2.py -q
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
from app.generation import play_world as pw
from app.models import AssistantMessage, Project, StoryCard
from app.routers import play as play_router
from app.routers import theatre

PLAY = "/api/projects/1/play/sessions"
THEATRE = "/api/projects/1/theatre"
ACT = dict(action="推开门", speech="等一下。", leave=False)

SESSION_KEYS = {"id", "genre", "mode", "title", "root_id", "status", "turn_count",
                "last_turn_id", "checkpoints", "created_at", "sealed_at"}
PERFORMANCE_KEYS = {"scene", "summary", "rounds", "recollections", "plans", "world_state"}


def actor(mark, **extra):
    return json.dumps({**ACT, "belief": mark, "intent": "试探" + mark, **extra})


def host(*changes):
    return json.dumps(dict(consequence="风吹灭了灯", hook="灯芯是谁换的", end=False,
                           changes=list(changes)))


def change(kind, target, after, reason="本轮行动", **extra):
    return dict(kind=kind, target=target, before="", after=after, reason=reason, **extra)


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
            Project(id=2, title="别的书", plot_bible={"characters": [
                dict(name="甲", card={}), dict(name="乙", card={})]}),
            StoryCard(id=1, project_id=1, kind="item", title="旧船票", fields={}),
            StoryCard(id=2, project_id=1, kind="item", title="铜钥匙", fields={}),
        ])
    app = FastAPI()
    app.include_router(play_router.router)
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


# ── 工具 ─────────────────────────────────────────────────────────────────


def new_session(http, genre="theatre", mode=None, title=None, pid=1, **extra):
    body = {"request_id": uuid4().hex, "genre": genre}
    if mode:
        body["mode"] = mode
    if title:
        body["title"] = title
    body.update(extra)
    response = http.post(f"/api/projects/{pid}/play/sessions", json=body)
    assert response.status_code == 201, response.text
    return response.json()["session"]


def opening(http, pid=1, chapter=1):
    cards = http.get(f"/api/projects/{pid}/theatre").json()["cards"]
    seats = [dict(key=cards[i]["key"], version=cards[i]["version"], secret=f"sec{i}",
                  boundary=f"b{i}", goal=f"g{i}") for i in (0, 1)]
    return dict(request_id=uuid4().hex, opening=dict(
        chapter=chapter, place="北港", conflict="最后一班船", seats=seats))


def play(http, parent_id=None, opening_body=None, pid=1):
    body = dict(request_id=uuid4().hex)
    if opening_body:
        body["opening"] = opening_body["opening"]
    else:
        body["parent_id"] = parent_id
    response = http.post(f"/api/projects/{pid}/theatre", json=body)
    assert response.is_success, response.text
    return response.json()


def open_round(http, provider, *changes, pid=1):
    """开一局 + 演一轮，返回 (session, root_turn_id, tip)。"""
    session = new_session(http, pid=pid)
    provider.chat.side_effect = [actor("甲"), actor("乙"), host(*changes)]
    tip = play(http, opening_body=opening(http, pid=pid), pid=pid)
    return session, tip["summary"]["id"], tip


# ── 1. 六个端点与出参契约（偏离 1） ──────────────────────────────────────


def test_router_exposes_exactly_six_play_endpoints(env):
    """偏离 1：架构端点表只列 5 个，`bind` 在正文里 —— 实现是 6 个。"""
    http, _, _ = env
    paths = sorted(getattr(route, "path") for route in env[0].app.routes
                   if "/play/" in getattr(route, "path", ""))
    assert paths == sorted([
        "/api/projects/{pid}/play/sessions",
        "/api/projects/{pid}/play/sessions",
        "/api/projects/{pid}/play/sessions/{sid}",
        "/api/projects/{pid}/play/sessions/{sid}/bind",
        "/api/projects/{pid}/play/sessions/{sid}/checkpoints",
        "/api/projects/{pid}/play/sessions/{sid}/seal",
    ])


def test_partition_lists_four_games_with_mode_lists(env):
    """V1：4 款游戏；`theatre` 仍给两个 mode 入口（Q12 保留 5 个 mode 值）。"""
    http, _, _ = env
    data = http.get(PLAY).json()
    assert data["sessions"] == []
    genres = {item["genre"]: item for item in data["genres"]}
    assert list(genres) == ["adventure", "tabletop", "simulation", "theatre"]
    assert [genres[g]["modes"] for g in genres] == [
        ["adventure"], ["tabletop"], ["simulation"], ["scene", "tavern"]]
    for item in data["genres"]:
        assert set(item) == {"genre", "label", "modes", "description"}
        assert item["label"] and item["description"]


def test_session_contract_shape(env):
    http, _, _ = env
    session = new_session(http, genre="adventure")
    assert set(session) == SESSION_KEYS
    assert session["genre"] == "adventure" and session["mode"] == "adventure"
    assert session["root_id"] is None and session["status"] == "active"
    assert session["turn_count"] == 0 and session["last_turn_id"] is None
    assert session["checkpoints"] == [] and session["sealed_at"] is None
    assert session["title"] == "文字冒险"          # 缺省标题 = 游戏中文名


def test_create_session_requires_a_known_project_and_valid_body(env):
    http, _, _ = env
    missing = http.post("/api/projects/99/play/sessions",
                        json={"request_id": uuid4().hex, "genre": "adventure"})
    assert missing.status_code == 404
    short = http.post(PLAY, json={"request_id": "abc", "genre": "adventure"})
    assert short.status_code == 422
    extra = http.post(PLAY, json={"request_id": uuid4().hex, "genre": "adventure",
                                  "unknown": 1})
    assert extra.status_code == 422          # StrictRequest: extra=forbid


@pytest.mark.parametrize("genre,mode", [
    ("adventure", "tabletop"), ("tabletop", "scene"), ("simulation", "adventure"),
    ("theatre", "simulation"), ("theatre", "adventure"),
])
def test_cross_genre_mode_is_rejected(env, genre, mode):
    http, _, _ = env
    response = http.post(PLAY, json={"request_id": uuid4().hex,
                                     "genre": genre, "mode": mode})
    assert response.status_code == 422


def test_unknown_genre_is_rejected(env):
    http, _, _ = env
    response = http.post(PLAY, json={"request_id": uuid4().hex, "genre": "moba"})
    assert response.status_code == 422


def test_theatre_genre_accepts_both_modes(env):
    http, _, _ = env
    assert new_session(http, genre="theatre", mode="scene")["mode"] == "scene"
    assert new_session(http, genre="theatre", mode="tavern")["mode"] == "tavern"
    # 不给 mode → 取该 genre 的第一个 mode
    assert new_session(http, genre="theatre")["mode"] == "scene"


def test_create_is_idempotent_and_signature_mismatch_is_409(env):
    http, _, _ = env
    key = uuid4().hex
    body = {"request_id": key, "genre": "tabletop"}
    first = http.post(PLAY, json=body)
    again = http.post(PLAY, json=body)
    # B2-O2（U1 已批准）：首次 201（创建）、幂等重放 200（不是「又创建了一次」）
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["session"]["id"] == first.json()["session"]["id"]
    assert len(http.get(PLAY).json()["sessions"]) == 1
    changed = http.post(PLAY, json={**body, "title": "改了个标题"})
    assert changed.status_code == 409
    assert len(http.get(PLAY).json()["sessions"]) == 1


# ── 2. bind（偏离 5） ────────────────────────────────────────────────────


def test_bind_accepts_only_the_root_of_this_project(env):
    http, factory, provider = env
    session, root_id, _ = open_round(http, provider, change("scene", "北港", "入夜"))
    url = f"{PLAY}/{session['id']}/bind"

    # 中间回合不能当根绑
    provider.chat.side_effect = [actor("甲2"), actor("乙2"), host()]
    child = play(http, parent_id=root_id)
    assert http.post(url, json={"root_id": child["summary"]["id"]}).status_code == 409

    # 别的书的根 → 404
    assert http.post(url, json={"root_id": 99999}).status_code == 404

    # 本项目孤立的 theatre_turn（未过 bind 也不算根）→ 非根则 409
    assert http.post(url, json={"root_id": root_id}).status_code == 200
    bound = http.get(f"{PLAY}/{session['id']}").json()["session"]
    assert bound["root_id"] == root_id


def test_bind_is_idempotent_on_the_same_root_and_409_on_another(env):
    http, _, provider = env
    session, root_id, _ = open_round(http, provider)
    url = f"{PLAY}/{session['id']}/bind"
    first = http.post(url, json={"root_id": root_id})
    again = http.post(url, json={"root_id": root_id})
    assert first.status_code == again.status_code == 200

    provider.chat.side_effect = [actor("丙"), actor("丁"), host()]
    other_root = play(http, opening_body=opening(http))["summary"]["id"]
    conflict = http.post(url, json={"root_id": other_root})
    assert conflict.status_code == 409
    assert "另一场" in conflict.json()["detail"]
    assert http.get(f"{PLAY}/{session['id']}").json()["session"]["root_id"] == root_id


def test_bind_rejects_a_theatre_turn_from_another_project(env):
    http, factory, provider = env
    provider.chat.side_effect = [actor("甲"), actor("乙"), host()]
    foreign = play(http, opening_body=opening(http, pid=2), pid=2)
    session = new_session(http)
    response = http.post(f"{PLAY}/{session['id']}/bind",
                         json={"root_id": foreign["summary"]["id"]})
    assert response.status_code == 404


def test_bind_requires_a_positive_root_id(env):
    http, _, _ = env
    session = new_session(http)
    assert http.post(f"{PLAY}/{session['id']}/bind",
                     json={"root_id": 0}).status_code == 422
    assert http.post(f"{PLAY}/{session['id']}/bind",
                     json={"root_id": "1"}).status_code == 422


# ── 3. 后端算 turn_count / last_turn_id ──────────────────────────────────


def test_turn_count_and_last_turn_id_are_computed_from_the_tree(env):
    http, _, provider = env
    session, root_id, _ = open_round(http, provider)
    listed = http.get(PLAY).json()["sessions"][0]
    assert listed["root_id"] is None          # /theatre 不会自动回填
    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root_id})

    one = http.get(PLAY).json()["sessions"][0]
    assert one["turn_count"] == 1 and one["last_turn_id"] == root_id

    provider.chat.side_effect = [actor("甲2"), actor("乙2"), host()]
    child = play(http, parent_id=root_id)
    provider.chat.side_effect = [actor("甲3"), actor("乙3"), host()]
    grandchild = play(http, parent_id=child["summary"]["id"])
    stats = http.get(PLAY).json()["sessions"][0]
    assert stats["turn_count"] == 3
    assert stats["last_turn_id"] == grandchild["summary"]["id"]
    # 另一局（另一个 root）不把这三轮算进自己头上
    other = new_session(http)
    assert http.get(f"{PLAY}/{other['id']}").json()["session"]["turn_count"] == 0


# ── 4. V1：两个游戏两局互不串状态 ────────────────────────────────────────


def test_two_games_two_saves_never_share_state(env):
    http, _, provider = env
    first = new_session(http, genre="theatre", mode="scene", title="甲局")
    provider.chat.side_effect = [actor("甲"), actor("乙"),
                                 host(change("item", "旧船票", "两张", "捡到"))]
    tip_a = play(http, opening_body=opening(http))
    http.post(f"{PLAY}/{first['id']}/bind", json={"root_id": tip_a["summary"]["id"]})

    second = new_session(http, genre="adventure", title="乙局")
    provider.chat.side_effect = [actor("丙"), actor("丁"),
                                 host(change("item", "铜钥匙", "一把", "捡到"))]
    tip_b = play(http, opening_body=opening(http))
    http.post(f"{PLAY}/{second['id']}/bind", json={"root_id": tip_b["summary"]["id"]})

    a = http.get(f"{PLAY}/{first['id']}").json()
    b = http.get(f"{PLAY}/{second['id']}").json()
    assert a["session"]["genre"] == "theatre" and b["session"]["genre"] == "adventure"
    assert set(a["performance"]["world_state"]["objects"]["item"]) == {"旧船票"}
    assert set(b["performance"]["world_state"]["objects"]["item"]) == {"铜钥匙"}
    assert a["performance"]["summary"]["root"] == tip_a["summary"]["id"]
    assert b["performance"]["summary"]["root"] == tip_b["summary"]["id"]
    # 两局的回合链互不相交
    assert {r["id"] for r in a["performance"]["rounds"]}.isdisjoint(
        {r["id"] for r in b["performance"]["rounds"]})
    assert a["session"]["turn_count"] == b["session"]["turn_count"] == 1


def test_second_save_of_the_same_genre_is_an_independent_root(env):
    http, _, provider = env
    roots = []
    for index in range(2):
        session = new_session(http, genre="tabletop", title=f"第{index}局")
        provider.chat.side_effect = [actor("甲"), actor("乙"),
                                     host(change("scene", f"地点{index}", "入夜"))]
        tip = play(http, opening_body=opening(http))
        http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": tip["summary"]["id"]})
        roots.append(tip["summary"]["id"])
    assert len(set(roots)) == 2
    rows = http.get(PLAY).json()["sessions"]
    assert len(rows) == 2 and {row["root_id"] for row in rows} == set(roots)
    assert all(row["turn_count"] == 1 for row in rows)


# ── 5. performance 形状 + world_state.checkpoint 覆盖（偏离 2） ──────────


def test_performance_is_the_branch_shape_plus_world_state(env):
    http, _, provider = env
    session, root_id, _ = open_round(http, provider,
                                     change("item", "旧船票", "两张", "捡到"))
    detail = http.get(f"{PLAY}/{session['id']}").json()
    assert detail["session"]["root_id"] is None
    assert detail["performance"] is None            # 未绑定时没有排演可看

    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root_id})
    performance = http.get(f"{PLAY}/{session['id']}").json()["performance"]
    assert set(performance) == PERFORMANCE_KEYS
    assert set(performance["world_state"]) == {
        "version", "objects", "ledger", "checkpoint", "turn_count", "dropped"}
    assert performance["world_state"]["objects"]["item"]["旧船票"]["after"] == "两张"
    # 未打点时 checkpoint 为空
    assert performance["world_state"]["checkpoint"] is None


def test_checkpoint_is_overwritten_onto_world_state(env):
    http, _, provider = env
    session, root_id, _ = open_round(http, provider)
    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root_id})
    provider.chat.side_effect = [actor("甲2"), actor("乙2"), host()]
    second = play(http, parent_id=root_id)
    second_id = second["summary"]["id"]

    marked = http.post(f"{PLAY}/{session['id']}/checkpoints",
                       json={"turn_id": second_id, "label": "拿到船票"})
    assert marked.status_code == 200, marked.text
    assert [item["turn_id"] for item in marked.json()["session"]["checkpoints"]] == [
        second_id]
    assert marked.json()["session"]["checkpoints"][0]["label"] == "拿到船票"

    performance = http.get(f"{PLAY}/{session['id']}").json()["performance"]
    assert performance["world_state"]["checkpoint"] == second_id


def test_checkpoint_on_another_branch_is_not_applied(env):
    """`checkpoint` 只认「当前分支上」的存档点，兄弟分支的打点不能串过来。"""
    http, _, provider = env
    session, root_id, _ = open_round(http, provider)
    http.post(f"{PLAY}/{session['id']}/bind", json={"root_id": root_id})

    provider.chat.side_effect = [actor("甲2"), actor("乙2"), host()]
    left = play(http, parent_id=root_id)
    http.post(f"{PLAY}/{session['id']}/checkpoints",
              json={"turn_id": left["summary"]["id"], "label": "左支"})

    provider.chat.side_effect = [actor("丙"), actor("丁"), host()]
    right = play(http, parent_id=root_id)
    assert right["summary"]["id"] > left["summary"]["id"]

    performance = http.get(f"{PLAY}/{session['id']}").json()["performance"]
    assert performance["summary"]["id"] == right["summary"]["id"]
    # 左支的打点不在当前分支的 path 上 → 不生效
    assert performance["world_state"]["checkpoint"] is None
    # 但存档点本身仍留在 session 里（可回到那一支）
    assert [item["turn_id"] for item in
            http.get(f"{PLAY}/{session['id']}").json()["session"]["checkpoints"]] == [
        left["summary"]["id"]]


def test_checkpoints_are_sorted_deduped_and_branch_checked(env):
    http, _, provider = env
    session, root_id, _ = open_round(http, provider)
    url = f"{PLAY}/{session['id']}"
    # 还没绑定时不能打点
    assert http.post(f"{url}/checkpoints",
                     json={"turn_id": root_id, "label": "x"}).status_code == 409
    http.post(f"{url}/bind", json={"root_id": root_id})
    # 不在本局树上的回合 → 409
    assert http.post(f"{url}/checkpoints",
                     json={"turn_id": 987654, "label": "x"}).status_code == 409

    provider.chat.side_effect = [actor("甲2"), actor("乙2"), host()]
    second = play(http, parent_id=root_id)
    third_id = second["summary"]["id"]
    http.post(f"{url}/checkpoints", json={"turn_id": third_id, "label": "后"})
    http.post(f"{url}/checkpoints", json={"turn_id": root_id, "label": "先"})
    http.post(f"{url}/checkpoints", json={"turn_id": third_id, "label": "后-改"})
    marks = http.get(url).json()["session"]["checkpoints"]
    assert [item["turn_id"] for item in marks] == [root_id, third_id]
    assert marks[1]["label"] == "后-改"          # 同一 turn_id 覆盖不重复
    assert all(item["created_at"] for item in marks)


# ── 6. seal ──────────────────────────────────────────────────────────────


def test_seal_is_idempotent_and_blocks_writes(env):
    http, _, provider = env
    session, root_id, _ = open_round(http, provider)
    url = f"{PLAY}/{session['id']}"
    http.post(f"{url}/bind", json={"root_id": root_id})

    first = http.post(f"{url}/seal")
    assert first.status_code == 200
    body = first.json()["session"]
    assert body["status"] == "sealed" and body["sealed_at"]
    again = http.post(f"{url}/seal")
    assert again.status_code == 200
    assert again.json()["session"]["sealed_at"] == body["sealed_at"]

    assert http.post(f"{url}/checkpoints",
                     json={"turn_id": root_id, "label": "封存后"}).status_code == 409
    # 封存后 bind：已绑定过 → 幂等 200（不改状态）；未绑定 → 409
    assert http.post(f"{url}/bind", json={"root_id": root_id}).status_code == 200
    fresh = new_session(http)
    assert http.post(f"{PLAY}/{fresh['id']}/seal").status_code == 200
    assert http.post(f"{PLAY}/{fresh['id']}/bind",
                     json={"root_id": root_id}).status_code == 409


def test_sealed_session_cannot_be_bound_to_a_different_root(env):
    http, _, provider = env
    session, root_id, _ = open_round(http, provider)
    http.post(f"{PLAY}/{session['id']}/seal")
    provider.chat.side_effect = [actor("甲2"), actor("乙2"), host()]
    other = play(http, opening_body=opening(http))["summary"]["id"]
    assert http.post(f"{PLAY}/{session['id']}/bind",
                     json={"root_id": other}).status_code == 409


# ── 7. U1：play_session 不进助手对话历史 ─────────────────────────────────


def test_play_session_rows_are_not_chat_history(env):
    """U1：`list_messages` 是黑名单 —— 新 kind 必须被显式排除。"""
    http, factory, provider = env
    new_session(http, genre="simulation")
    with factory() as db:
        db.add_all([
            AssistantMessage(project_id=1, role="user", kind="plain", text="问"),
            AssistantMessage(project_id=1, role="assistant", kind="plain", text="答"),
            AssistantMessage(project_id=1, role="assistant", kind="theatre_turn",
                             text="排演"),
            AssistantMessage(project_id=1, role="assistant", kind="theatre_plan",
                             text="计划"),
            AssistantMessage(project_id=1, role="assistant", kind="story_turn",
                             text="总纲"),
        ])
        db.commit()
        rows = list_messages(db, 1, 50)
    kinds = [row.kind for row in rows]
    assert "play_session" not in kinds
    assert kinds.count("plain") == 2                  # 既有 kind 一条不少
    assert "theatre_turn" not in kinds and "theatre_plan" not in kinds
    assert "story_turn" not in kinds


def test_theatre_never_creates_sessions_on_its_own(env):
    http, factory, provider = env
    for index in range(2):
        provider.chat.side_effect = [actor("甲"), actor("乙"),
                                     host(change("scene", "北港", "入夜"))]
        play(http, opening_body=opening(http))
    with factory() as db:
        rows = db.scalars(select(AssistantMessage).where(
            AssistantMessage.kind == "play_session")).all()
        assert rows == []


# ── 8. 写操作的同源闸 ────────────────────────────────────────────────────


def test_write_endpoints_refuse_cross_site_requests(env):
    http, _, provider = env
    session, root_id, _ = open_round(http, provider)
    url = f"{PLAY}/{session['id']}"
    bad = {"Sec-Fetch-Site": "cross-site"}
    assert http.post(PLAY, json={"request_id": uuid4().hex, "genre": "adventure"},
                     headers=bad).status_code == 403
    assert http.post(f"{url}/bind", json={"root_id": root_id},
                     headers=bad).status_code == 403
    assert http.post(f"{url}/checkpoints", json={"turn_id": root_id, "label": "x"},
                     headers=bad).status_code == 403
    assert http.post(f"{url}/seal", headers=bad).status_code == 403
    # 跨源 origin 也拦
    assert http.post(f"{url}/seal",
                     headers={"Origin": "https://evil.example"}).status_code == 403


# ── 9. QA-F1 复核：R7 现在与 `_leaks_private` 同一份 7 字段 ───────────────

SCENE = {
    "chapter": 3, "place": "北港",
    "cast": [{"name": "秋", "secret": "秋的女儿在城南"}],
    "engine_cards": [{"id": 7, "kind": "item", "title": "旧船票"}],
}
SECRET = "秋的女儿在城南"


def _aggregate_one(change_dict, secrets=(SECRET,)):
    return pw.aggregate([{"id": 1, "changes": [change_dict]}], scene=SCENE,
                        secrets=list(secrets))


@pytest.mark.parametrize("field,value", [
    ("kind", None),                       # kind 只能是六类之一，单独验下面的通用字段
    ("target", SECRET),
    ("after", f"他说：{SECRET}"),
    ("reason", SECRET),
    ("before", SECRET),
    ("owner", SECRET),
    ("unit", SECRET),
])
def test_r7_covers_the_same_seven_fields_as_leaks_private(field, value):
    if field == "kind":
        # kind 必须在六类里，构造不出「kind 是秘密」的合法 change：
        # 只能验「用秘密当 kind」仍被 malformed 拦下，不进 objects。
        state = _aggregate_one({"kind": SECRET, "target": "旧船票", "after": "一张"})
        assert state.objects == {}
        assert state.ledger[0].reject_reason.startswith("malformed")
        return
    payload = {"kind": "item", "target": "旧船票", "after": "一张", "reason": "捡到"}
    payload[field] = value
    if field in ("owner", "unit"):
        payload.update(op="gain", qty=1)
    state = _aggregate_one(payload)
    assert state.objects == {}, field
    assert state.ledger[0].reject_reason.startswith("contains_secret"), field
    assert SECRET not in json.dumps(pw.to_payload(state), ensure_ascii=False)


def test_r7_owner_and_unit_are_kept_when_they_are_not_secrets():
    state = _aggregate_one({"kind": "item", "target": "旧船票", "after": "一张",
                            "reason": "捡到", "op": "gain", "qty": 1,
                            "unit": "张", "owner": "秋"})
    entry = state.objects["item"]["旧船票"]
    assert entry.after == {"name": "旧船票", "qty": 1, "unit": "张", "owner": "秋"}
    assert state.dropped == ()


def test_r7_redacts_only_the_field_that_leaks():
    state = _aggregate_one({"kind": "item", "target": "旧船票", "after": "一张",
                            "reason": "捡到", "op": "gain", "qty": 1,
                            "unit": "张", "owner": SECRET})
    entry = state.ledger[0]
    assert entry.accepted is False
    # 只抹命中秘密的字段：target / reason / after 都不含秘密 → 原样保留（可审计）
    assert entry.target == "旧船票" and entry.reason == "捡到"
    assert entry.after == "一张"
    assert SECRET not in entry.reject_reason
    assert SECRET not in json.dumps(pw.render_for_prompt(state), ensure_ascii=False)
