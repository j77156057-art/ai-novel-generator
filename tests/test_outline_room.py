"""逐轮讨论、章节隔离、读者信息边界与显式写入。"""
import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.assistant_store import list_messages
from app.db import Base, get_db
from app.generation.prompts import build_user_prompt, chapter_outline_entry
from app.models import Project
from app.routers import outline_room as room

URL = "/api/projects/1/outline-room"
A = {"chapter": 1, "entry": "第1章《来信》：林秋在旧邮局收到一封信。", "hook": "邮戳竟在停业三年后。"}
B = {"chapter": 2, "entry": "第2章《换班》：林秋查值班表。", "payoff_from": 1, "payoff": "老周私刻了邮戳，林秋放弃报警。"}
C = {"chapter": 3, "entry": "第3章《风波》：林秋递交辞呈。"}


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([Project(id=1, title="邮局", outline=["旧开头", "旧结尾", "第三章", "保留"]),
                    Project(id=2, title="另一部书"), Project(id=3, title="短篇", work_type="short")])
    app = FastAPI()
    app.include_router(room.router)
    def dep():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = dep
    provider = Mock()
    monkeypatch.setattr(room, "get_assistant_provider", lambda: provider)
    with TestClient(app) as http:
        yield http, factory, provider
    engine.dispose()


def request(http, **kw):
    return {"request_id": uuid4().hex, "base":http.get(URL).json()["base"], "start":1,
            "count":3, "message":"讨论结尾", "mode":"manual", "entries":[A,B,C], **kw}


def post(http, **kw):
    r = http.post(URL, json=request(http, **kw))
    assert r.is_success, r.text
    return r.json()["turn"]


def apply(http, turn, confirm=True):
    return http.post(f"{URL}/{turn['id']}/apply", json={"confirm":confirm})


def generate(*entries):
    return json.dumps({"arc":"主角必须在亲情和职责之间选择。", "answer":"两种走向。", "entries":entries})


def test_discussion_branches_and_focus(env):
    http, factory, provider = env
    provider.chat.side_effect = [generate(), generate(A,B,C), generate(dict(B, entry="只修改了第二章。")),
                                 generate(dict(A, entry="越权改动", hook="柜台下多了一把钥匙。"))]
    a = post(http, mode="discuss", entries=None)
    assert not a["preview"]["changed"] and apply(http,a).status_code == 409
    b = post(http, mode="refine", parent_id=a["id"], entries=None)
    c = post(http, mode="refine", parent_id=b["id"], entries=None, focus=2, message="只改中间")
    d = post(http, mode="hooks", parent_id=b["id"], entries=None, focus=1, message="换钩子")
    ctx = json.loads(provider.chat.call_args.args[1])
    assert ctx["全书构思"] == a["arc"] and ctx["指定章节"] == [1]
    assert len(ctx["最近讨论"]) == 2 and "只改中间" not in str(ctx)
    assert c["entries"][1]["entry"] == "只修改了第二章。"
    assert d["entries"][1] == b["entries"][1]
    assert d["entries"][0]["entry"] == A["entry"] and d["entries"][0]["hook"] != A["hook"]
    assert http.get(f"{URL}/{b['id']}").json()["turn"] == b
    with factory() as db:
        assert db.get(Project,1).outline[0] == "旧开头" and not list_messages(db,1)


def test_discussion_accepts_missing_arc_and_preserves_parent_arc(env):
    http, _, provider = env
    parent = post(http, arc="保留主角救人的代价与身世线索。")
    provider.chat.side_effect = [
        json.dumps({"answer":"可以分成主动追查或被迫逃亡两条路。", "entries":[]},
                   ensure_ascii=False),
        json.dumps({"answer":"追查路线代价是失去庇护。", "arc":{"main":"不应覆盖旧备忘"},
                    "entries":[A,B,C]}, ensure_ascii=False),
    ]

    turn = post(http, mode="discuss", entries=None, parent_id=parent["id"],
                message="继续讨论两条方向的代价")
    next_turn = post(http, mode="discuss", entries=None, parent_id=turn["id"],
                     message="继续推敲第一条路线")

    assert turn["mode"] == "discuss"
    assert turn["arc"] == parent["arc"]
    assert [entry["entry"] for entry in turn["entries"]] == [A["entry"], B["entry"], C["entry"]]
    assert next_turn["arc"] == parent["arc"]
    assert [entry["entry"] for entry in next_turn["entries"]] == [A["entry"], B["entry"], C["entry"]]


def test_discussion_accepts_plain_text_without_changing_draft(env):
    http, _, provider = env
    parent = post(http, arc="保留现有主线备忘。")
    provider.chat.return_value = "方向一让主角主动追查，代价是失去师门庇护。方向二让他被迫逃亡，代价是连累救下的人。"

    turn = post(http, mode="discuss", entries=None, parent_id=parent["id"],
                message="给我两个方向，先聊，不改章纲")

    assert "方向一" in turn["answer"]
    assert turn["arc"] == parent["arc"]
    assert [entry["entry"] for entry in turn["entries"]] == [A["entry"], B["entry"], C["entry"]]


def test_apply_and_writer_boundary(env):
    http, factory, _ = env
    turn = post(http)
    assert not turn["preview"]["errors"], turn
    assert apply(http,turn,False).status_code == 409
    assert apply(http,turn).is_success
    assert apply(http,turn).json()["applied_at"]
    with factory() as db:
        outline = db.get(Project,1).outline
        assert outline[3] == "保留"
        for node in (None, "节点约束"):
            prompts = [build_user_prompt([], [], outline, 2000, node_prompt=node,
                       chapter_outline=chapter_outline_entry(outline,n)) for n in (1,2)]
            assert A["hook"] in prompts[0] and B["payoff"] not in prompts[0]
            assert B["payoff"] in prompts[1] and "旧悬念" in prompts[1]
    assert http.get(URL).json()["entries"] == turn["entries"]
    changed = post(http, count=1, entries=[dict(A,hook="")])
    assert changed["preview"]["errors"] and apply(http,changed).status_code == 422


def test_stale_and_restart(env):
    http, factory, provider = env
    a = post(http, arc="必须保留兄妹关系")
    with factory.begin() as db:
        db.get(Project,1).outline = ["第三方改过"]
    assert apply(http,a).status_code == 409
    assert http.post(URL,json=request(http,parent_id=a["id"])).status_code == 409
    provider.chat.return_value = generate()
    turn = post(http, mode="discuss", entries=None, parent_id=a["id"], restart=True)
    assert turn["entries"][0]["entry"] == "第三方改过"
    assert "必须保留兄妹关系" in provider.chat.call_args.args[1]


def test_isolation_and_replay(env):
    http, factory, _ = env
    body = request(http)
    r = http.post(URL,json=body)
    assert r.is_success and r.json() == http.post(URL,json=body).json()
    assert http.post(URL,json={**body,"message":"别的"}).status_code == 409
    tid = r.json()["turn"]["id"]
    other = URL.replace("/1/", "/2/")
    assert http.get(f"{other}/{tid}").status_code == 404
    assert http.post(f"{other}/{tid}/apply",json={"confirm":True}).status_code == 404
    assert http.get(URL.replace("/1/","/3/")).status_code == 409
    assert http.get(URL+"?count=9").status_code == 422
    assert http.post(URL,json=request(http,entries=[A,A,C])).status_code == 422


def test_invalid_hook_and_empty_candidate(env):
    http, _, _ = env
    assert http.post(URL,json=request(http,entries=[A,dict(B,payoff_from=2),C])).status_code == 422
    turn = post(http, entries=[dict(A,hook=""),B,C])
    assert turn["preview"]["errors"] and apply(http,turn).status_code == 422
    turn = post(http, entries=[A,dict(B,entry=""),C])
    assert apply(http,turn).status_code == 422
    turn = post(http, entries=[A,dict(B,payoff="",payoff_from=None),C])
    assert any("尚未安排" in w for w in turn["preview"]["warnings"])


def test_bad_model_and_offline(env,monkeypatch):
    http, _, provider = env
    assert http.post(URL,json=request(http,mode="refine",entries=None,message="只讨论，先别改正文")).status_code == 422
    provider.chat.assert_not_called()
    provider.chat.return_value = generate(A,B)
    assert http.post(URL,json=request(http,mode="refine",entries=None,focus=1)).status_code == 502
    assert http.get(URL).json()["history"] == []
    monkeypatch.setattr(room,"get_assistant_provider",lambda:None)
    assert http.post(URL,json=request(http,mode="discuss",entries=None)).status_code == 503
    assert post(http)["mode"] == "manual"
