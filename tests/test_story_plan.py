"""全书共创契约，零章开书、修订范围、计划投影与原文证据。"""
import json
from copy import deepcopy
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
from app.generation.planning import source_fingerprint
from app.generation.story_plan import chapter_brief, screen_chapter
from app.models import AssistantMessage, Generation, Project
from app.routers import story_plan as room, outline_room

URL = "/api/projects/1/story-room"
CHAPTERS = "/api/projects/1/outline-room"
PLAN = dict(
    overview=dict(premise="等一封信", synopsis="寻找父亲，解开发件人之谜", ending="父亲赴约"),
    characters=[dict(name="林秋", debut=1, desire="等信", motive="思念", flaw="胆怯", change="主动赴约")],
    timeline=[dict(chapter=1, time="冬至", cause="失约", event="等信", tension=2),
              dict(chapter=6, time="除夕", cause="收信", event="拆信", tension=5)],
    volumes=[dict(title="等", start=1, end=3, goal="寻信", turn="失窃"),
             dict(title="读", start=4, end=6, goal="追查", turn="见父")],
    threads=[dict(question="谁寄的信", plant=1, clue="旧邮戳", echo=3, escalation="新墨水", resolve=6,
                  answer="老周替父寄信", evidence=["老周", "邮戳"])],
)


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([Project(id=1, title="邮局"), Project(id=2, title="另一部书"),
                    Project(id=3, title="短篇", work_type="short")])
    app = FastAPI()
    app.include_router(room.router)
    app.include_router(outline_room.router)

    def dep():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = dep
    provider = Mock()
    for module in (room, outline_room):
        monkeypatch.setattr(module, "get_assistant_provider", lambda: provider)
    with TestClient(app) as http:
        yield http, factory, provider
    engine.dispose()


def body(http, mode="manual", **kwargs):
    return dict(request_id=uuid4().hex, base=http.get(URL).json()["base"], message="完善结尾",
                mode=mode, plan=deepcopy(PLAN) if mode == "manual" else None, **kwargs)


def post(http, *args, **kwargs):
    r = http.post(URL, json=body(http, *args, **kwargs))
    assert r.is_success, r.text
    return r.json()["id"]


def apply(http, tid, confirm=True):
    return http.post(f"{URL}/{tid}/apply", json={"confirm": confirm})


def reply(patch):
    return json.dumps(dict(answer="保留两个方向", memo="未定", patch=patch))


def test_zero_to_book(env):
    http, factory, provider = env
    cast = [dict(PLAN["characters"][0], motive="愧疚")]
    provider.chat.side_effect = [reply({}), reply(PLAN), reply({"characters": cast}), reply({})]
    first = post(http, "discuss")
    assert apply(http, first).status_code == 409
    second = post(http, "draft", parent_id=first)
    third = post(http, "draft", parent_id=second, section="characters")
    turn = http.get(f"{URL}/{third}").json()
    assert turn["plan"] == {**PLAN, "characters": cast}
    assert turn["changed"] == ["characters"] and len(turn["conversation"]) == 3
    branch = post(http, "discuss", parent_id=second)
    assert http.get(f"{URL}/{branch}").json()["plan"] == PLAN
    assert not http.get(URL).json()["active"]
    assert apply(http, third, False).status_code == 409
    assert apply(http, third).json()["active"] == third
    assert apply(http, third).is_success and apply(http, second).status_code == 409
    assert http.get(f"/api/projects/2/story-room/{third}").status_code == 404
    assert http.get("/api/projects/3/story-room").status_code == 409
    with factory() as db:
        assert not list_messages(db, 1)
        assert not db.get(Project, 1).outline
        early = chapter_brief(db, 1, 1)
        assert "第1章埋设，第3章强化，第6章回收" in early
        assert "新墨水" not in early and "拆信" not in early
        assert "旧邮戳" in early and "愧疚" in early and "老周" not in early and "赴约" not in early
        assert "新墨水" in chapter_brief(db, 1, 3)
        assert "老周替父寄信" in chapter_brief(db, 1, 6)


@pytest.mark.parametrize(
    ("field", "value"),
    [("title", "新书名"), ("genre", "悬疑"), ("style", "冷峻"), ("target_length", 180000)],
)
def test_story_candidate_is_stale_when_creative_brief_changes(env, field, value):
    http, factory, provider = env
    provider.chat.return_value = reply(PLAN)
    turn_id = post(http, "draft")

    with factory.begin() as db:
        setattr(db.get(Project, 1), field, value)

    response = apply(http, turn_id)

    assert response.status_code == 409
    assert "当前底稿" in response.text
    with factory() as db:
        assert db.get(Project, 1).outline is None


def test_source_fingerprint_tracks_metadata_used_by_story_room(env):
    _, factory, _ = env
    with factory() as db:
        project = db.get(Project, 1)
        baseline = source_fingerprint(project)
        for field, value in (("title", "新书名"), ("genre", "悬疑"),
                             ("style", "冷峻"), ("target_length", 180000)):
            original = getattr(project, field)
            setattr(project, field, value)
            assert source_fingerprint(project) != baseline
            setattr(project, field, original)


def test_chapter_brief_keeps_primary_and_current_chapter_characters(env):
    _, factory, _ = env
    plan = deepcopy(PLAN)
    plan["characters"] = [
        dict(name="核心人物", debut=1, desire="守住邮局", motive="兑现承诺", flaw="不肯求助", change="学会信任"),
        *[
            dict(name=f"早期配角{i}", debut=2, desire="等待", motive="有牵挂", flaw="犹豫", change="作出选择")
            for i in range(12)
        ],
        dict(name="本章新角色", debut=6, desire="取信", motive="保护家人", flaw="冲动", change="学会克制"),
    ]
    plan["timeline"][1]["event"] = "林秋与本章新角色拆信"
    with factory.begin() as db:
        project = db.get(Project, 1)
        active = AssistantMessage(
            project_id=1, role="assistant", kind="story_active", text="启用的总纲",
            payload={"turn": 901, "plan": plan},
        )
        db.add(active)
        db.flush()

        brief = chapter_brief(db, 1, 6)

    assert "核心人物（" in brief
    assert "本章新角色（" in brief


def test_main_keeps_readonly_plan_and_cowriting_separate(env):
    from app.main import app
    _, factory, _ = env

    def dep():
        with factory() as db:
            yield db

    original = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = dep
    try:
        # 无需启动后台任务或执行真实库迁移。
        client = TestClient(app)
        assert client.get("/api/projects/1/story-plan").json()["outline_chapters"] == 0
        assert client.get(URL).json()["history"] == []
        client.close()
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def test_outline_drift_and_revision_scope(env):
    http, _, provider = env
    payload = dict(request_id=uuid4().hex, base=http.get(CHAPTERS).json()["base"], start=1,
                   count=1, message="写开篇", mode="manual", entries=[dict(chapter=1, entry="等信")])
    old = http.post(CHAPTERS, json=payload).json()["turn"]
    tid = post(http)
    assert apply(http, tid).is_success
    assert http.post(f"{CHAPTERS}/{old['id']}/apply", json={"confirm": True}).status_code == 409
    provider.chat.return_value = reply(PLAN)
    assert http.post(URL, json=body(http, "draft", section="timeline")).status_code == 502
    assert len(http.get(URL).json()["history"]) == 1
    provider.chat.return_value = json.dumps(dict(arc="只写来信", answer="保留", entries=[]))
    payload.update(request_id=uuid4().hex, base=http.get(CHAPTERS).json()["base"], mode="discuss", entries=None)
    assert http.post(CHAPTERS, json=payload).is_success
    ctx = json.loads(provider.chat.call_args.args[1])
    assert "旧邮戳" in str(ctx) and "老周替父寄信" not in str(ctx)


def test_dedupe_and_boundaries(env):
    http, _, _ = env
    payload = body(http)
    assert http.post(URL, json=payload).json() == http.post(URL, json=payload).json()
    assert http.post(URL, json={**payload, "message": "新要求"}).status_code == 409
    for key, change in [("volumes", {"end": 4}), ("timeline", {"chapter": 2}),
                        ("threads", {"echo": 7}), ("characters", {"debut": 7})]:
        invalid = body(http)
        invalid["plan"][key][0].update(change)
        assert http.post(URL, json=invalid).status_code == 422


def test_chapter_proof(env):
    http, factory, provider = env
    tid = post(http)
    assert apply(http, tid).json()["checks"][0]["state"] == "missing"
    path = f"{URL}/{tid}/review/0"
    with factory.begin() as db:
        db.add(Generation(id=1, project_id=1, segment_no=6, chapter_range="段6", text="旧邮戳"))
    assert http.post(path).status_code == 422
    with factory.begin() as db:
        db.get(Generation, 1).chapter_range = "第5–6章"
    assert http.get(URL).json()["checks"][0]["state"] == "ambiguous"
    with factory.begin() as db:
        db.get(Generation, 1).chapter_range = "第6章"
        db.get(Generation, 1).text = "老周终于承认了，"
        db.add(Generation(id=2, project_id=1, segment_no=7, chapter_range="第6章",
                          text="他替父亲寄信。"))
        assert screen_chapter(db, 1, "第6章", "老周") == [
            dict(question="谁寄的信", chapter=6, hits=["老周"], state="matched")]
        from app.generation.story_plan import manuscripts
        assert manuscripts(db, 1, [6])[6] == "老周终于承认了，\n\n他替父亲寄信。"
    report = dict(result="resolved", reason="他承认代寄",
                  quote="老周终于承认了，\n\n他替父亲寄信")
    provider.chat.return_value = json.dumps(dict(report, quote="根本不存在的原文"))
    assert http.post(path).status_code == 502
    provider.chat.return_value = json.dumps(report)
    assert http.post(path).json() == report
    assert http.get(URL).json()["checks"][0]["review"] == report
    with factory.begin() as db:
        db.get(Generation, 1).text = "他依然沉默。"
    check = http.get(URL).json()["checks"][0]
    assert check["state"] == "check" and check["review"] is None


def test_causal_edges_and_version_history(env):
    http, factory, _ = env
    tid = post(http)
    apply(http, tid)
    path = f"{URL}/{tid}/links"
    edge = dict(source=1, target=6, reason="挂号回执上的签名")
    for invalid in [[edge,edge], [dict(edge, target=2)], [dict(edge, source=6)]]:
        assert http.put(path, json=dict(links=invalid,revision=0)).status_code == 422
    assert http.put(path, json=dict(links=[edge],revision=0)).json()["links"] == [edge]
    assert http.put(path, json=dict(links=[],revision=0)).status_code == 409
    with factory() as db:
        assert "回执" not in chapter_brief(db,1,1)
        assert "回执" in chapter_brief(db,1,6)
    next_body = body(http)
    next_body["plan"]["overview"]["ending"] = "当面道歉"
    other = http.post(URL,json=next_body).json()["id"]
    info = apply(http,other).json()
    assert info["history"][0]["parent_id"] == tid
    assert info["history"][0]["changed"] == ["overview"] and info["links"] == [edge]
    assert http.put(path, json=dict(links=[],revision=1)).status_code == 409


def test_readers_count_only_verified_edition(env):
    http, factory, _ = env
    tid = post(http)
    apply(http, tid)
    with factory.begin() as db:
        db.add(Generation(id=1, project_id=1, segment_no=7, chapter_range="第6章", text="正文"))
    assert http.get(f"{URL}/{tid}/reading/7").status_code == 422
    version = http.get(f"{URL}/{tid}/reading/6").json()["version"]
    data = dict(chapter=6,version=version,reader="A",anticipation=2,pace="slow",note="等太久")
    path = f"{URL}/{tid}/readers"
    assert http.post(path,json=data).is_success
    assert http.post(path,json=dict(data,reader=" a ",pace="right")).json()["readers"][0]["count"] == 1
    stats = http.post(path,json=dict(data,reader="B",anticipation=5)).json()["readers"][0]
    assert (stats["anticipation"],stats["slow"],stats["right"]) == (3.5,1,1)
    with factory.begin() as db:
        assert not list_messages(db,1)
        db.get(Generation,1).text="第二版"
    assert http.get(URL).json()["readers"] == []
    assert http.post(path,json=data).status_code == 409


def test_recovery_and_review_without_keywords(env,monkeypatch):
    from app.generation import story_work as work
    http, factory, provider = env
    tid = post(http)
    apply(http, tid)
    path = f"{URL}/{tid}/automation"
    with factory.begin() as db:
        db.add(Generation(id=1, project_id=1, segment_no=8, chapter_range="第6章", text="是我替他寄出去的。"))
    assert not work.process(factory,1)
    assert http.put(path,json=dict(enabled=True,revision=0)).json()["checks"][0]["task"]=="pending"
    assert http.put(path,json=dict(enabled=False,revision=0)).status_code == 409
    with factory() as db:
        assert work.claim(db,1)
    assert not work.process(factory,1)
    now = work.time.time()
    monkeypatch.setattr(work, "time", Mock(time=lambda:now+work.LEASE+10))
    provider.chat.return_value = json.dumps(dict(result="partial",quote="替他寄出去的",reason="缺少后果"))
    assert work.process(factory,1)
    check = http.get(URL).json()["checks"][0]
    assert not check["hits"] and check["task"]=="done" and check["review"]["result"]=="partial"
    assert not work.process(factory,1)
    assert provider.chat.call_count == 1
    with factory.begin() as db:
        db.get(Generation,1).text = "老周走远了。"
    provider.chat.side_effect = TimeoutError()
    assert work.process(factory,1)
    assert http.get(URL).json()["checks"][0]["task"]=="waiting"
    assert not work.process(factory,1)
    assert http.put(path,json=dict(enabled=False,revision=1)).is_success
    assert not work.process(factory,1)
    assert http.get(URL).json()["automation"] == dict(enabled=False,revision=2)


def critique(quote="思念"):
    return json.dumps(dict(strength="以信串联父女", findings=[dict(
        category="动机", title="为何等信", why="读者难以理解她对这封信的执着",
        evidence=[dict(ref="characters.0.motive", quote=quote)], target="characters.0.motive",
        options=[dict(title="保留思念",cost="更内敛",replacement="思念父亲，怕自己忘记他的字迹"),
                 dict(title="改为内疚",cost="更沉重",replacement="为去年没去送别而内疚")])]))


def test_editor_citations_trial_and_recheck(env):
    http, factory, model = env
    tid = post(http)
    apply(http, tid)
    path = f"{URL}/{tid}"
    rev = http.get(path).json()["audit"]["revision"]
    model.chat.return_value = critique("不存在的动机")
    assert http.post(path+"/audit", json=dict(revision=rev)).status_code == 502
    assert not http.get(path).json()["audit"]["strength"]
    model.chat.return_value = critique()
    audit = http.post(path+"/audit", json=dict(revision=rev)).json()["audit"]
    assert audit["findings"][0]["original"]["text"] == "思念"
    assert http.post(path+"/audit", json=dict(revision=rev)).status_code == 409
    body = dict(revision=audit["revision"],finding=0,option=1)
    child = http.post(path+"/trial", json=body).json()
    assert http.post(path+"/trial", json=body).json()["id"] == child["id"]
    assert child["plan"] == dict(PLAN, characters=[dict(PLAN["characters"][0],motive="为去年没去送别而内疚")])
    assert not child["audit"]["strength"] and child["trial"]["before"] == "思念"
    assert http.get(URL).json()["active"] == tid and http.get(path).json()["plan"] == PLAN
    model.chat.return_value = json.dumps(dict(strength="具体的内疚", findings=[]))
    result = http.post(f"{URL}/{child['id']}/audit",json=dict(revision=child["audit"]["revision"]))
    assert result.json()["audit"]["strength"] == "具体的内疚"
    assert "上轮试改" in model.chat.call_args.args[1]
    with factory() as db:
        assert not list_messages(db,1)
        assert not db.get(Project,1).outline
    assert apply(http,child["id"]).is_success
    assert http.post(path+"/trial",json=body).status_code == 409


def test_editor_structural_preserve_and_model_boundary(env):
    http, _, model = env
    payload = body(http)
    payload["plan"]["characters"][0]["motive"] = "等信"
    t = http.post(URL,json=payload).json()
    assert t["audit"]["structural"][0]["category"] == "动机"
    assert not model.chat.called
    path = f"{URL}/{t['id']}"
    lock = dict(target="characters.0.motive",keep=True,revision=t["audit"]["revision"])
    assert http.put(path+"/preserve",json=dict(lock,target="timeline.0.chapter")).status_code == 422
    kept = http.put(path+"/preserve",json=lock).json()["audit"]
    assert kept["preserve"][lock["target"]]["text"] == "等信"
    assert http.put(path+"/preserve",json=lock).status_code == 409
    model.chat.return_value = critique("等信")
    assert http.post(path+"/audit",json=dict(revision=kept["revision"])).status_code == 502
    model.chat.return_value = reply({"characters":PLAN["characters"]})
    assert http.post(URL,json=body(http,"draft",parent_id=t["id"],section="characters")).status_code == 502
    model.chat.return_value = reply({"overview":dict(PLAN["overview"],ending="两人告别")})
    child = post(http,"draft",parent_id=t["id"],section="overview")
    assert http.get(f"{URL}/{child}").json()["audit"]["preserve"] == kept["preserve"]
    assert http.post(path.replace("/1/story","/2/story")+"/audit",
                     json=dict(revision=kept["revision"])).status_code == 404
