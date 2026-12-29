"""跨章状态写入、重放、证据与隔离。全部使用独立 SQLite。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import settings
from app.creative_feedback import text_version
from app.db import Base
from app.generation import chapter_state as state, engine
from app.llm import provider
from app.models import Generation, Project
from app.routers import generation as api, assistant_generation

SECRET = "车票是假的"
TEXTS = [
    "林榆带着铜钥匙抵达榆关。\n季云亲眼发现车票是假的。",
    "林榆把铜钥匙交给季云，季云接过铜钥匙。\n季云低声告诉阿诺车票是假的。",
    "阿诺只好退掉座位。\n季云把铜钥匙扔进炉子，铜钥匙彻底熔化了。",
]
EVENTS = [
    [("持有", "林榆", "铜钥匙", None, 1), ("到达", "林榆", "榆关", None, 1),
     ("获知", "季云", SECRET, None, 2)],
    [("交给", "林榆", "铜钥匙", "季云", 1), ("告知", "季云", SECRET, "阿诺", 2)],
    [("后果", "阿诺", "退掉座位", None, 1, "#2.2"), ("耗尽", "季云", "铜钥匙", None, 2)],
]


def entry(kind, actor, value, other, number, cause=None):
    return dict(kind=kind, actor=actor, value=value, other=other, paragraphs=[number], cause=cause)


class Model(provider.OpenAICompatibleChatProvider):
    def __init__(self, events, check=None):
        super().__init__("fixture", "https://writer.invalid", "fiction")
        self.calls = []
        self.events = events
        self.check = check

    def chat(self, system, user, **kwargs):
        self.calls.append((system, json.loads(user)))
        if system == state.EXTRACT:
            return json.dumps(dict(events=self.events))
        assert system == state.VERIFY
        return json.dumps(self.check or dict(checks=["成立"] * len(self.events), missing=[]))


@pytest.fixture()
def book(monkeypatch):
    for k in ("world_state_enabled", "continuity_guard_enabled", "continuity_guard_prompt_enabled"):
        monkeypatch.setattr(settings, k, True)
    sql = create_engine("sqlite://")
    Base.metadata.create_all(sql)
    with Session(sql, expire_on_commit=False) as db:
        db.add(Project(id=1, title="榆关", reference_novel_ids=[]))
        db.commit()
        yield db, db.get(Project, 1)
    sql.dispose()


def add(book, n, text=None, entries=None, label=None):
    db, project = book
    text = TEXTS[n-1] if text is None else text
    events = [entry(*v) for v in EVENTS[n-1]] if entries is None else entries
    quality = dict(other="原有审阅", repetition={"verdict": "ok"})
    label = label or f"第{n}章"
    model = Model(events)
    state.attach(db, project, model, text, quality, label, n)
    gen = Generation(project_id=project.id, text=text, chapter_range=label,
                     segment_no=n, quality_json=json.dumps(quality))
    db.add(gen)
    db.commit()
    return gen


def test_attach_is_idempotent_for_same_text_version(book):
    """同一版本重复 attach 不再重复调用 extract/verify。"""
    db, project = book
    quality = {}
    model = Model([entry(*v) for v in EVENTS[0]])
    state.attach(db, project, model, TEXTS[0], quality, "第1章", 1)
    assert len(model.calls) == 2
    first = dict(quality[state.KEY])
    state.attach(db, project, model, TEXTS[0], quality, "第1章", 1)
    assert len(model.calls) == 2
    assert quality[state.KEY] == first


def test_versions_reload_and_knowledge_isolation(book):
    db, _ = book
    for n in range(1, 4):
        add(book, n)
    db.expunge_all()
    prior = state.replay(db, 1, before=3, segment=3)
    assert prior.personal("季云")["holding"] == ["铜钥匙"]
    assert prior.personal("阿诺")["knows"] == [SECRET]
    assert SECRET not in str(prior.personal("林榆"))
    assert "退掉座位" not in prior.hint()
    now = state.replay(db, 1)
    assert now.items["铜钥匙"]["parent"] == "#2.1"
    assert not now.personal("季云")["holding"]
    assert now.history["#3.1"]["parent"] == "#2.2"
    assert now.history["#2.2"]["parent"] == "#1.3"
    assert "铜钥匙" in engine._scene_memory(db, book[1], 4, 4, "林榆", "", {})
    assert state.replay(db, 2).history == {}
    listed = api.list_generations(1, db=db)
    for row in listed:
        s = row["quality"]["chapter_state"]
        assert s["status"] == "recorded"
        for event in s["events"]:
            for src in event["sources"]:
                assert row["text"][src["start"]:src["end"]] == src["quote"]
        assert assistant_generation._segment_out(db.get(Generation, row["id"]))["quality"]["chapter_state"] == s


def test_forms_of_address_follow_the_pair_and_not_the_audience(book):
    db, _ = book
    add(book, 1, "季云对林榆说：“小榆，等我一下。”", [entry("称呼", "季云", "小榆", "林榆", 1)])
    add(book, 2, "阿诺在一旁等着。季云改口叫了林榆一声“林医生”。",
        [entry("称呼", "季云", "林医生", "林榆", 1)])
    db.expunge_all()
    ledger = state.replay(db, 1)
    change = ledger.personal("季云")["addresses"]
    assert change == ledger.personal("林榆")["addresses"] == [
        dict(id="#2.1", kind="称呼", actor="季云", other="林榆", value="林医生", parent="#1.1", previous="小榆")]
    assert ledger.personal("阿诺")["addresses"] == []
    assert "等我一下" not in str(change)
    assert ledger.recall("林榆和季云见面", limit=1) == change
    assert "林医生" in ledger.hint("林榆和季云见面")
    assert api.list_generations(1, db=db)[1]["quality"]["chapter_state"]["events"][0]["previous"] == "小榆"


def test_relationship_memories_are_directional_replayable_and_authored_as_context(book):
    db, _ = book
    first = [
        dict(kind="欲求", actor="林榆", other="季云", value="林榆仍想听季云亲口说一次道歉",
             state="active", topic="道歉", paragraphs=[1]),
        dict(kind="欲求", actor="林榆", other="季云", value="林榆还希望季云以后不要一声不响地离开",
             state="active", topic="继续同行", paragraphs=[2]),
        dict(kind="隐瞒", actor="林榆", other="季云", value="林榆没有告诉季云，那封信是她寄的",
             state="active", topic="信件来源", paragraphs=[3]),
        dict(kind="误解", actor="季云", other="林榆", value="季云认定林榆只是可怜他",
             state="active", topic="资助动机", paragraphs=[4]),
    ]
    add(book, 1, "林榆仍想听季云亲口说一次道歉。\n林榆还希望季云以后不要一声不响地离开。\n林榆没有告诉季云，那封信是她寄的。\n季云认定林榆只是可怜他。", first)
    second = [
        dict(kind="欲求", actor="林榆", other="季云", value="林榆不再等季云道歉",
             state="resolved", topic="道歉", paragraphs=[1]),
        dict(kind="隐瞒", actor="林榆", other="季云", value="林榆亲口说了“那封信是我寄的”",
             state="resolved", topic="信件来源", paragraphs=[2]),
        dict(kind="误解", actor="季云", other="林榆", value="季云终于知道信是林榆寄的",
             state="resolved", topic="资助动机", paragraphs=[3]),
    ]
    add(book, 2, "林榆不再等季云道歉。\n林榆亲口说了“那封信是我寄的”。\n季云终于知道信是林榆寄的。", second)
    db.expunge_all()
    ledger = state.replay(db, 1)

    lin = ledger.personal("林榆")["relationship_memory"]
    ji = ledger.personal("季云")["relationship_memory"]
    assert {(r["kind"], r.get("topic"), r.get("state")) for r in lin} == {
        ("欲求", "道歉", "resolved"), ("欲求", "继续同行", "active"), ("隐瞒", "信件来源", "resolved")}
    assert [(r["kind"], r["state"]) for r in ji] == [("误解", "resolved")]
    assert ledger.history["#2.1"]["parent"] == "#1.1"
    assert ledger.history["#2.1"]["previous_state"] == "active"
    assert {row["topic"] for row in ledger.relationship_context("林榆在车站等候")} == {
        "道歉", "继续同行", "信件来源", "资助动机"}
    assert "季云认定林榆只是可怜他" not in str(ledger.personal("林榆"))
    assert "林榆没有告诉季云" not in str(ledger.personal("季云"))
    assert not any(r["kind"] in state.RELATION_MEMORY for r in ledger.recall("林榆和季云"))

    from app.generation import ensemble
    lin_actor = ensemble._memory(ledger, {}, "林榆", ("林榆", "季云"), scene="林榆回去")
    ji_actor = ensemble._memory(ledger, {}, "季云", ("林榆", "季云"), scene="季云回去")
    assert any(r["kind"] == "隐瞒" for r in lin_actor["relationship_memory"])
    assert not any(r["kind"] == "隐瞒" for r in ji_actor["relationship_memory"])

    lin_context = ledger.hint("林榆一个人回去")
    ji_context = ledger.hint("季云一个人回到屋里")
    assert "【人物关系与内在驱动】" in lin_context and "欲求" in lin_context
    assert '"kind":"误解"' not in lin_context
    assert '"kind":"误解"' in ji_context and '"kind":"欲求"' not in ji_context
    shared_context = ledger.hint("林榆和季云在车站")
    shared_rows = json.loads(shared_context.splitlines()[-1])
    assert shared_context == ledger.hint("林榆和季云在车站")
    assert [row["id"] for row in shared_rows] == sorted(
        (row["id"] for row in shared_rows), key=lambda ref: tuple(map(int, ref[1:].split("."))))
    assert ledger.relationship_context("林榆和季云", limit=0) == []
    extractor = Model([])
    state.extract(extractor, ledger, "林榆坐在候车室里等季云。", 3, 3)
    supplied = extractor.calls[0][1]["relationship_prior"]
    assert {row["topic"] for row in supplied} == {"道歉", "继续同行", "信件来源", "资助动机"}


def test_relation_state_requires_explicit_target_and_status():
    text = "林榆仍想听季云亲口说一次道歉。"
    missing_status = dict(kind="欲求", actor="林榆", other="季云",
                          value="林榆仍想听季云亲口说一次道歉", topic="道歉", paragraphs=[1])
    report = state.extract(Model([missing_status]), state.Ledger(1), text, 1, 1)
    assert report["status"] == "invalid_evidence"


def test_relationship_context_uses_numeric_event_order_and_keeps_scene_relevant_state():
    ledger = state.Ledger(1)
    rows = []
    for number in range(1, 13):
        topic = "眼前的约定" if number == 2 else f"旧线{number}"
        text = f"林榆记得季云的第{number}件事。"
        event = state.Event(kind="欲求", actor="林榆", other="季云", value=text,
                            state="active", topic=topic, paragraphs=[1])
        row = ledger._apply(event, f"#1.{number}",
                            [dict(chapter=1, paragraph=number, start=0, end=len(text), quote=text)])
        rows.append(row)
    assert [row["id"] for row in ledger._relationship_events(limit=None)] == [f"#1.{n}" for n in range(1, 13)]
    selected = ledger.relationship_context("季云和林榆谈眼前的约定", limit=3)
    assert {row["topic"] for row in selected} == {"眼前的约定", "旧线11", "旧线12"}
    assert [row["id"] for row in selected] == sorted(
        (row["id"] for row in selected), key=lambda ref: tuple(map(int, ref[1:].split("."))))


def test_resolved_relationship_state_requires_new_chapter_evidence_and_keeps_its_parent():
    old_text = "周谦没有告诉叶棠，他拿到外地工作了。"
    old_event = state.Event(kind="隐瞒", actor="周谦", other="叶棠", value=old_text,
                            state="active", topic="外地工作", paragraphs=[1])
    ledger = state.Ledger(9)
    ledger.apply(state.Changes(events=[old_event]), old_text, 1)
    new_text = "周谦把录取通知推到叶棠面前：“我已经拿到了。”"
    resolved = dict(kind="隐瞒", actor="周谦", other="叶棠", value="我已经拿到了",
                    state="resolved", topic="外地工作", paragraphs=[1])
    stale_quote = dict(resolved, value=old_text)
    assert state.extract(Model([stale_quote]), ledger, new_text, 2, 2)["status"] == "invalid_evidence"
    report = state.extract(Model([resolved]), ledger, new_text, 2, 2)
    assert report["status"] == "recorded"
    generation = SimpleNamespace(id=2, project_id=9, segment_no=2, chapter_range="第2章",
                                 text=new_text, quality_json=json.dumps({"chapter_state": report}))
    ledger.advance(2, generation)
    applied = ledger.reports[2]["events"][0]
    assert applied["parent"] == "#1.1"
    assert applied["previous_state"] == "active"
    assert "不得把 relationship_prior 中的旧 value 复制成新证据" in state.EXTRACT


@pytest.mark.parametrize("text", [
    "林榆对季云说：“小榆，等我。”",
    "季云碰见林榆。“小榆，等我。”",
    "季云对林榆说：“我以前都叫她小榆。”",
    "季云没有对林榆说：“小榆，等我。”",
    "季云对阿诺说：“小榆，等我。”林榆没听见。",
])
def test_an_adjacent_name_is_not_proof_of_an_address(text):
    model = Model([entry("称呼", "季云", "小榆", "林榆", 1)])
    assert state.extract(model, state.Ledger(1), text, 1, 1)["status"] == "invalid_evidence"


@pytest.mark.parametrize("time", ["七点。", "明早七点半", "7:30", "今晚八点整！"])
def test_clock_reading_does_not_create_an_obligation(time):
    model = Model([entry("约定", "季云", time, None, 1), entry("持有", "季云", "铜钥匙", None, 1)])
    report = state.extract(model, state.Ledger(1), f"季云说：“{time}”季云手里攥着铜钥匙。", 1, 1)
    assert report["status"] == "recorded" and report["omitted"] == 1
    assert [event["kind"] for event in report["events"]] == ["持有"]


@pytest.mark.parametrize("change", ["text", "clear", "deleted", "duplicate", "range", "altered", "moved"])
def test_ambiguous_edited_or_removed_prior_invalidates_descendants(book, change):
    db, _ = book
    one, two, three = [add(book, n) for n in range(1, 4)]
    if change == "text":
        one.text += "！"
    elif change == "clear":
        two.quality_json = None
    elif change == "deleted":
        db.delete(two)
    elif change in ("duplicate", "range"):
        db.add(Generation(project_id=1, segment_no=5, chapter_range="第2章" if change == "duplicate" else "第1-2章", text="重稿"))
    elif change == "altered":
        q = json.loads(two.quality_json)
        q["chapter_state"]["events"][0]["other"] = "阿诺"
        two.quality_json = json.dumps(q)
    else:
        one.segment_no = 5
    db.commit()
    assert not state.replay(db, 1).history
    assert api._to_generation_out(three)["quality"]["chapter_state"] == {"status": "stale"}
    assert not state.hint(db, 1, 4, 4)


def test_fifty_chapters_survive_restart_and_do_not_revive_spent_item(book):
    db, _ = book
    for n in range(1, 4):
        add(book, n)
    for n in range(4, 51):
        add(book, n, f"雨停了。又过了一天。第{n}章。", [])
    db.expunge_all()
    at_end = state.replay(db, 1)
    assert at_end.through == 50 and at_end.last_gap == 0
    assert at_end.personal("阿诺")["knows"] == [SECRET]
    assert "铜钥匙" not in at_end.personal("林榆")["holding"]
    assert at_end.items["铜钥匙"]["kind"] == "耗尽"
    broken = add(book, 51, TEXTS[1], [entry(*EVENTS[1][0])])
    assert api._to_generation_out(broken)["quality"]["chapter_state"] == {
        "status": "conflict", "reason": "铜钥匙已在第3章耗尽或毁坏", "previous_event": "#3.2"}
    assert not state.replay(db, 1).items


def test_relationship_state_survives_physical_sqlite_reopen(tmp_path):
    database = tmp_path / "chapter-state.sqlite"
    url = f"sqlite:///{database.as_posix()}"
    first_engine = create_engine(url)
    Base.metadata.create_all(first_engine)
    text = "林榆把写着道歉的信放在季云面前，说这次不再等他开口。"
    event = state.Event(kind="欲求", actor="林榆", other="季云",
                        value="这次不再等他开口", state="resolved", topic="道歉", paragraphs=[1])
    ledger = state.Ledger(1)
    changes = state.Changes(events=[event])
    ledger.apply(changes, text, 1)
    quality = {"chapter_state": ledger.pack(changes, state.digest(text), 1, 1)}
    with Session(first_engine) as db:
        db.add(Project(id=1, title="重启测试", reference_novel_ids=[]))
        db.add(Generation(project_id=1, text=text, chapter_range="第1章", segment_no=1,
                          quality_json=json.dumps(quality, ensure_ascii=False)))
        db.commit()
    first_engine.dispose()

    second_engine = create_engine(url)
    with Session(second_engine) as db:
        restored = state.replay(db, 1)
        memory = restored.personal("林榆")["relationship_memory"]
        assert [(row["topic"], row["state"]) for row in memory] == [("道歉", "resolved")]
    second_engine.dispose()


@pytest.mark.parametrize("value,owner,receiver,kind,text", [
    ("铜钥匙", "阿诺", "季云", "交给", "阿诺把铜钥匙交给季云。"),
    (SECRET, "林榆", "阿诺", "告知", "林榆告诉阿诺车票是假的。"),
    ("退掉座位", "阿诺", None, "后果", "阿诺退掉座位。"),
])
def test_no_forged_parent_or_teleportation(book, value, owner, receiver, kind, text):
    db, _ = book
    add(book, 1)
    model = Model([entry(kind, owner, value, receiver, 1, "#900.1" if kind == "后果" else None)])
    ledger = state.replay(db, 1)
    assert state.extract(model, ledger, text, 2, 2)["status"] == "conflict"
    assert ledger.items["铜钥匙"]["holder"] == "林榆"


def test_verify_even_an_empty_ledger_and_fail_closed():
    model = Model([], dict(checks=[], missing=["漏记了钥匙"]))
    assert state.extract(model, state.Ledger(1), TEXTS[0], 1, 1)["status"] == "invalid_evidence"
    assert len(model.calls) == 4
    model = Model([entry(*EVENTS[0][0])], dict(checks=["未发生"], missing=[]))
    assert state.extract(model, state.Ledger(1), "林榆根本没有铜钥匙。", 1, 1)["events"] == []
    model = Model([entry("持有", "林榆", "虚构道具", None, 1)])
    assert state.extract(model, state.Ledger(1), TEXTS[0], 1, 1)["status"] == "invalid_evidence"


def test_split_promise_not_completed_and_no_join_across_replies():
    model = Model([entry("约定", "林榆", "明早九点，我开门", None, 1)])
    text = "“明早九点，”林榆说，“我开门。”"
    assert state.extract(model, state.Ledger(1), text, 1, 1)["events"][0]["kind"] == "约定"
    for other in ("“明早九点，”林榆说。季云打断他，“我开门。”", "“明早九点，”林榆说。\n“我开门。”"):
        assert state.extract(model, state.Ledger(1), other, 1, 1)["status"] == "invalid_evidence"


def test_attach_does_not_spend_when_audit_failed_or_fast(book):
    model = Model([])
    for quality, fast in [({"continuity_guard": {"final_high": 1}}, False),
                          ({"world_state": {"conflicts": [1]}}, False), ({}, True),
                          ({"world_state": {"rehearsal": {"check": "issue"}}}, False)]:
        state.attach(*book, model, TEXTS[0], quality, "第1章", 1, fast_mode=fast)
        assert quality["chapter_state"]["status"] == ("skipped" if fast else "conflict")
    assert not model.calls


def test_backfill_cas_preserves_quality_and_does_not_rewrite_text(book, monkeypatch):
    db, _ = book
    first = add(book, 1)
    raw = {"manual_review": {"confirmed": True}}
    first.quality_json = json.dumps(raw)
    db.commit()
    monkeypatch.setattr(api, "_begin_generation", lambda *a: None)
    monkeypatch.setattr(api, "_end_generation", lambda *a: None)
    monkeypatch.setattr(provider, "get_llm_provider", lambda: Model([entry(*EVENTS[0][0])]))
    body = api.StateRebuildBody(expected_text_version=text_version(first.text))
    with pytest.raises(HTTPException) as error:
        api.rebuild_chapter_state(1, first.id, api.StateRebuildBody(expected_text_version="0" * 64), db)
    assert error.value.status_code == 409
    assert api.rebuild_chapter_state(1, first.id, body, db)["events"][0]["holder"] == "林榆"
    assert first.text == TEXTS[0] and json.loads(first.quality_json)["manual_review"] == raw["manual_review"]


def test_conflicting_backfill_links_to_the_prior_event_and_keeps_old_record(book, monkeypatch):
    db, _ = book
    for n in range(1, 4):
        add(book, n)
    current = add(book, 4, TEXTS[1], [])
    current.quality_json = original = '{"repetition":{"verdict":"ok"}}'
    db.commit()
    model = Model([entry(*EVENTS[1][0])])
    monkeypatch.setattr(provider, "get_llm_provider", lambda: model)
    with pytest.raises(HTTPException) as conflict:
        api.rebuild_chapter_state(1, current.id, api.StateRebuildBody(
            expected_text_version=text_version(current.text), connected_chapter=4), db)
    assert conflict.value.status_code == 409
    assert conflict.value.detail == {"message": "铜钥匙已在第3章耗尽或毁坏。原记录保持不变。", "previous_event": "#3.2"}
    db.refresh(current)
    assert current.quality_json == original and current.text == TEXTS[1]


def test_project_and_segment_identities_bound():
    model = Model([entry(*EVENTS[0][0])])
    report = state.extract(model, state.Ledger(1), TEXTS[0], 1, 1)
    for project, segment in [(2, 1), (1, 2)]:
        ledger = state.Ledger(project)
        ledger.advance(1, SimpleNamespace(id=1, project_id=project, segment_no=segment, chapter_range="第1章",
                                        text=TEXTS[0], quality_json=json.dumps({"chapter_state":report})))
        assert ledger.history == {} and ledger.reports[1]["status"] == "stale"


def test_dialogue_follows_the_listener_and_disappears_when_edited(book, monkeypatch):
    db, _ = book
    monkeypatch.setattr(settings, "character_memory_enabled", True)
    first = add(book, 1, "林榆对季云说：“您来早啦。”\n林榆对阿诺说：“咱俩回家吧。”", [])
    add(book, 2, "林榆朝季云问：“您能送我一程吗？”\n“咱们改天再去吧。”林榆对阿诺说。", [])
    names = ["林榆", "季云", "阿诺"]
    trace = {"narrative_runtime": {"characters": [{"name": n} for n in names]}}
    old = state.hint(db, 1, 3, 3, "林榆与季云", trace=trace)
    assert "林榆对季云" in old and "用「您」" in old
    assert "咱们" not in old and "送我一程" not in old and "来早" not in old
    assert "句尾用过「吧」" in state.hint(db, 1, 3, 3, "林榆找到阿诺", trace=trace)
    assert not state.hint(db, 1, 2, 2, "林榆与季云", trace=trace)
    first.text = "有人走了。"
    db.commit()
    assert not state.hint(db, 1, 3, 3, "林榆与季云", trace=trace)


def test_no_echo_ambiguous_speaker_or_split_line_as_habit():
    from app.generation.dialogue_memory import DialogueMemory

    book = DialogueMemory(["阿诺", "林榆", "季云"])
    book.observe("“您先坐，”阿诺对季云说，“您喝水。”\n阿诺对季云说：“您先坐，您喝水！”\n"
                 "阿诺对林榆说：“您早点回。”季云说。\n“您来了。”\n阿诺和季云愣住了。", 1, {}, set())
    assert not book.recall("阿诺", ["季云"])
    book.observe("“您先坐，您喝水。”阿诺对季云说。", 2, {}, set())
    assert not book.hint("阿诺和季云")
    book.observe("阿诺对季云说：“您拿好。”", 3, {}, set())
    assert book.recall("阿诺", ["季云"])[0]["count"] == 2
    assert not book.recall("季云", ["阿诺"])
    assert not book.recall("阿诺", ["林榆"])


def test_connected_rebuild_stops_at_gap_and_skips_revalidated_chapters(book, monkeypatch):
    db, _ = book
    first, second, third = [add(book, n) for n in range(1, 4)]
    first.quality_json = None
    db.commit()
    monkeypatch.setattr(api, "_begin_generation", lambda *a: None)
    monkeypatch.setattr(api, "_end_generation", lambda *a: None)
    model = Model([entry(*e) for e in EVENTS[0]])
    monkeypatch.setattr(provider, "get_llm_provider", lambda: model)

    def rebuild(row, n):
        return api.rebuild_chapter_state(1, row.id, api.StateRebuildBody(
            expected_text_version=text_version(row.text), connected_chapter=n), db)

    with pytest.raises(HTTPException, match="第1章仍未核实"):
        rebuild(second, 2)
    with pytest.raises(HTTPException) as mismatch:
        rebuild(first, 2)
    assert mismatch.value.status_code == 409 and not model.calls
    assert rebuild(first, 1)["status"] == "recorded" and len(model.calls) == 2
    assert rebuild(second, 2)["events"][-1]["parent"] == "#1.3"
    assert rebuild(third, 3)["events"][-1]["parent"] == "#2.1"
    assert len(model.calls) == 2


def test_rebuilding_stale_entry_does_not_clear_previous_ownership(book, monkeypatch):
    db, _ = book
    first, second = add(book, 1), add(book, 2)
    first.text += "林榆没有改变主意。"
    db.commit()
    monkeypatch.setattr(api, "_begin_generation", lambda *a: None)
    monkeypatch.setattr(api, "_end_generation", lambda *a: None)
    model = Model([entry(*e) for e in EVENTS[0]])
    monkeypatch.setattr(provider, "get_llm_provider", lambda: model)
    for row, events in ((first, EVENTS[0]), (second, EVENTS[1])):
        model.events = [entry(*e) for e in events]
        api.rebuild_chapter_state(1, row.id, api.StateRebuildBody(
            expected_text_version=text_version(row.text), connected_chapter=row.segment_no), db)
    assert model.calls[2][1]["prior"][0]["holder"] == "林榆"
    assert state.replay(db, 1).personal("季云")["holding"] == ["铜钥匙"]


def test_knowledge_updates_only_the_listener_from_the_right_chapter(book):
    from app.generation.narrative_runtime import build_narrative_runtime_context

    db, _ = book
    add(book, 1)
    second = add(book, 2)
    cards = [dict(name=n, forbidden_knowledge=[SECRET, "末班车已停"]) for n in ("阿诺", "林榆")]

    def prepare(chapter):
        runtime = build_narrative_runtime_context(character_cards=cards)
        text = state.hint(db, 1, chapter, chapter, "林榆劝阿诺退票", trace={"narrative_runtime": runtime})
        return text, runtime["characters"]

    assert "【知情变化】" not in prepare(2)[0]
    text, (a, b) = prepare(3)
    assert "【知情变化】" in text and a["disclosed"] == [dict(fact=SECRET, source="#2.2")]
    assert a["forbidden_knowledge"] == ["末班车已停"] and a["known_facts"] == [SECRET]
    assert b["forbidden_knowledge"] == [SECRET, "末班车已停"] and not b["known_facts"]
    assert cards[0]["forbidden_knowledge"] == [SECRET, "末班车已停"]
    second.text = "季云没有说出实情。"
    db.commit()
    assert "【知情变化】" not in prepare(3)[0]
    assert not prepare(3)[1][0]["known_facts"]
