import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai_detection.plot_progress import digest
from app.config import settings
from app.db import Base
from app.generation import character_memory as cm, character_agency as agency
from app.models import Generation

PROMISE = "余舟答应明早八点半交还相册。"
BELIEF = "叶岚猜测余舟要卖相册。"
TEXT = PROMISE + "\n" + BELIEF


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(settings, "character_memory_enabled", True)
    monkeypatch.setattr(settings, "character_agency_enabled", True)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def save(db, chapter=1, segment=1, project=1, status="passed"):
    report = dict(version=digest(TEXT), status=status)
    entries = [
        dict(owner="余舟", kind="promise", quote=PROMISE),
        dict(owner="叶岚", kind="belief", quote=BELIEF),
        dict(owner="余舟", kind="belief", quote=BELIEF),
        dict(owner="余舟", kind="experience", quote="余舟到了别的城市。"),
        dict(owner="叶岚", kind="experience", quote="叶岚猜测余舟要卖"),
    ]
    handoff = dict(context=dict(intentions=[dict(actor=dict(name=n)) for n in ("余舟", "叶岚")]))
    def extract(_, system, data, schema):
        if system == cm.EXTRACT:
            for item in entries:
                item["state"] = next(iter(cm.STATES[item["kind"]]))
            return schema.model_validate(dict(entries=entries))
        return schema.model_validate(dict(checks=[
            dict(id=p["id"], proof=p["after"]["quote"], ok=True) for p in data["pairs"]]))

    cm.capture(None, TEXT, handoff, report, extract)
    assert len(report["personal"]["entries"]) == 2 and PROMISE not in str(report)
    # 模拟旧版质量记录，读取时不能擅自推断历史状态。
    for entry in report["personal"]["entries"]:
        del entry["state"]
    gen = Generation(project_id=project, chapter_range=f"第{chapter}章", segment_no=segment,
                     text=TEXT, quality_json=json.dumps(dict(plot_fulfillment=report)))
    db.add(gen)
    db.commit()
    return gen


def test_long_range_scoped_and_invalidated(db):
    row = save(db)
    save(db, 2, 2, status="reported")
    save(db, 4, 3)
    save(db, 3, 4)
    save(db, 1, 1, project=2)
    records = cm.recall(db, 1, 4, 4, {"余舟"})
    assert records == {"余舟": [dict(chapter=1, kind="promise", quote=PROMISE)]}
    context = dict(recalled=records, chapter=4)
    assert cm.current(db, 1, context, 4)
    row.text += "风停了。"
    db.commit()
    assert not cm.current(db, 1, context, 4)
    assert not cm.recall(db, 1, 4, 4, {"余舟", "叶岚"})


def test_recall_ledger_keeps_exact_generation_provenance(db):
    row = save(db, 1, 1)
    ledger = cm.recall_ledger(db, 1, 4, 4, {"余舟"})
    assert ledger["余舟"] == [{
        "chapter": 1, "kind": "promise", "quote": PROMISE,
        "source": {
            "generation_id": row.id, "segment": 1, "chapter": 1,
            "version": digest(TEXT), "start": 0, "end": len(PROMISE),
            "status": "passed",
        },
    }]
    row.text += "风停了。"
    db.commit()
    assert cm.recall_ledger(db, 1, 4, 4, {"余舟"}) == {}


def test_verified_information_transfer_is_owner_scoped_and_traceable(db):
    text = "余舟把钥匙放到柜台上。顾遥听余舟说，备用柜密码是0427。"
    quote = "顾遥听余舟说，备用柜密码是0427。"
    handoff = dict(context=dict(intentions=[
        dict(actor=dict(name="余舟")), dict(actor=dict(name="顾遥")),
    ]))
    report = {"version": digest(text), "status": "passed"}
    transfer = dict(owner="顾遥", source="余舟", fact="备用柜密码是0427", channel="heard", quote=quote)

    def ask(_, system, data, schema):
        if system == cm.EXTRACT:
            return schema.model_validate({"entries": []})
        if system == cm.TRANSFER:
            assert data["names"] == ["余舟", "顾遥"]
            return schema.model_validate({"transfers": [transfer]})
        assert system == cm.TRANSFER_VERIFY
        assert data["transfers"][0]["transfer"]["owner"] == transfer["owner"]
        assert data["transfers"][0]["before"] is None
        return schema.model_validate({"checks": [dict(id=1, proof=quote, ok=True)]})

    cm.capture(None, text, handoff, report, ask)
    assert report["personal"]["transfers"] == [{
        "owner": "顾遥", "source": "余舟", "fact": "备用柜密码是0427", "channel": "heard",
        "start": text.index(quote), "end": len(text),
    }]
    assert report["personal"]["transfer_check"] == {"proposed": 1, "accepted": 1}
    row = Generation(project_id=1, chapter_range="第2章", segment_no=2, text=text,
                     quality_json=json.dumps({"plot_fulfillment": report}, ensure_ascii=False))
    db.add(row)
    db.commit()
    recalled = cm.recall_ledger(db, 1, 3, 3, {"顾遥"})
    assert recalled["顾遥"] == [{
        "kind": "knowledge", "state": "heard", "source_character": "余舟",
        "fact": "备用柜密码是0427", "quote": quote,
        "ref": digest(json.dumps([row.id, digest(text), text.index(quote), len(text), "顾遥"],
                                 ensure_ascii=False, separators=(",", ":")))[:24],
        "source": {"generation_id": row.id, "segment": 2, "chapter": 2,
                   "version": digest(text), "start": text.index(quote), "end": len(text),
                   "status": "passed"},
    }]
    assert cm.recall_ledger(db, 1, 3, 3, {"余舟"}) == {}
    row.text += "她没有转述。"
    db.commit()
    assert cm.recall_ledger(db, 1, 3, 3, {"顾遥"}) == {}


@pytest.mark.parametrize("proof,ok", [("别的段落", True), ("顾遥听余舟说", False)])
def test_information_transfer_requires_exact_independent_review(db, proof, ok):
    text = "余舟说备用柜密码是0427。顾遥听余舟说，密码是0427。"
    quote = "顾遥听余舟说，密码是0427。"
    handoff = dict(context=dict(intentions=[dict(actor=dict(name="余舟")), dict(actor=dict(name="顾遥"))]))
    report = {"version": digest(text), "status": "passed"}

    def ask(_, system, data, schema):
        if system == cm.EXTRACT:
            return schema.model_validate({"entries": []})
        if system == cm.TRANSFER:
            return schema.model_validate({"transfers": [dict(
                owner="顾遥", source="余舟", fact="备用柜密码是0427", channel="heard", quote=quote,
            )]})
        assert system == cm.TRANSFER_VERIFY
        return schema.model_validate({"checks": [dict(id=1, proof=proof, ok=ok)]})

    cm.capture(None, text, handoff, report, ask)
    assert report["personal"]["transfers"] == []
    assert report["personal"]["transfer_check"] == {"proposed": 1, "accepted": 0}


def test_information_transfer_empty_result_is_a_valid_empty_audit():
    text = "顾遥把伞靠在门边，没有听见屋里的谈话。"

    def ask(_, system, data, schema):
        assert system == cm.TRANSFER
        return schema.model_validate({"transfers": []})

    transfers, audit = cm._capture_transfers(None, ask, text, ["顾遥", "余舟"])
    assert transfers == []
    assert audit == {"proposed": 0, "accepted": 0}


def test_information_transfer_quote_can_start_with_the_speaker():
    text = "余舟对闻青说，备用柜密码是0427。闻青把数字记下来。"
    quote = "余舟对闻青说，备用柜密码是0427。"

    def ask(_, system, data, schema):
        if system == cm.TRANSFER:
            return schema.model_validate({"transfers": [dict(
                owner="闻青", source="余舟", fact="备用柜密码是0427",
                channel="heard", quote=quote,
            )]})
        assert system == cm.TRANSFER_VERIFY
        return schema.model_validate({"checks": [dict(id=1, proof="备用柜密码是0427", ok=True)]})

    transfers, audit = cm._capture_transfers(None, ask, text, ["闻青", "余舟"])
    assert len(transfers) == 1
    assert transfers[0]["owner"] == "闻青"
    assert transfers[0]["start"] == 0
    assert audit == {"proposed": 1, "accepted": 1}


def test_verified_correction_replaces_owner_memory_and_keeps_provenance(db):
    first = "闻青听余舟说，备用柜密码是0427。"
    first_quote = first
    first_transfer = dict(owner="闻青", source="余舟", fact="密码是0427（转述，未核实）",
                          channel="heard", quote=first_quote)

    def first_ask(_, system, data, schema):
        if system == cm.EXTRACT:
            return schema.model_validate({"entries": []})
        if system == cm.TRANSFER:
            return schema.model_validate({"transfers": [first_transfer]})
        assert system == cm.TRANSFER_VERIFY
        return schema.model_validate({"checks": [dict(id=1, proof="闻青听余舟说", ok=True)]})

    first_report = {"status": "passed", "version": digest(first)}
    handoff = dict(context=dict(intentions=[dict(actor=dict(name="闻青")), dict(actor=dict(name="余舟"))]))
    cm.capture(None, first, handoff, first_report, first_ask)
    source = Generation(project_id=1, chapter_range="第1章", segment_no=1, text=first,
                        quality_json=json.dumps({"plot_fulfillment": first_report}, ensure_ascii=False))
    db.add(source)
    db.commit()
    prior = cm.recall_ledger(db, 1, 2, 2, {"闻青"})["闻青"][0]

    second = "余舟对闻青说：“我刚才说错了，密码不是0427，是0247。”"
    second_transfer = dict(owner="闻青", source="余舟", fact="闻青纠正先前记录，密码其实是0247",
                           channel="heard", quote=second, prior=1)

    def second_ask(_, system, data, schema):
        if system == cm.EXTRACT:
            return schema.model_validate({"entries": []})
        if system == cm.TRANSFER:
            assert data["history"][0]["ref"] == prior["ref"]
            return schema.model_validate({"transfers": [second_transfer]})
        assert system == cm.TRANSFER_VERIFY
        assert data["transfers"][0]["before"]["ref"] == prior["ref"]
        return schema.model_validate({"checks": [dict(id=1, proof="我刚才说错了", ok=True)]})

    second_report = {"status": "passed", "version": digest(second)}
    handoff = dict(context=dict(
        intentions=[dict(actor=dict(name="闻青")), dict(actor=dict(name="余舟"))],
        recalled={"闻青": [prior]},
    ))
    cm.capture(None, second, handoff, second_report, second_ask)
    assert second_report["personal"]["status"] == "indexed"
    corrected = Generation(project_id=1, chapter_range="第2章", segment_no=2, text=second,
                           quality_json=json.dumps({"plot_fulfillment": second_report}, ensure_ascii=False))
    db.add(corrected)
    db.commit()

    recalled = cm.recall_ledger(db, 1, 3, 3, {"闻青"})["闻青"]
    assert len(recalled) == 1
    assert recalled[0]["fact"] == "闻青纠正先前记录，密码其实是0247"
    assert recalled[0]["previous"]["fact"] == "密码是0427（转述，未核实）"
    assert recalled[0]["previous"]["source"]["chapter"] == 1
    assert recalled[0]["source"]["chapter"] == 2


def test_ambiguous_and_disabled(db, monkeypatch):
    save(db)
    monkeypatch.setattr(settings, "character_memory_enabled", False)
    assert not cm.recall(db, 1, 4, 4, {"余舟"})
    monkeypatch.setattr(settings, "character_memory_enabled", True)
    save(db, 1, 2)
    assert not cm.recall(db, 1, 4, 4, {"余舟"})


def test_only_own_memories_reach_actor_with_bounded_history(db):
    for n in range(1, 8):
        save(db, n, n)
    calls = {}
    def chat(_, system, actor):
        calls[actor["name"]] = actor
        return json.dumps(dict(anchor=actor["goal"], move=actor["name"]+"要回柜台", risk="错过开门时间",
                               fallback="另约交还时间"))
    runtime = dict(characters=[dict(name=n, current_goal="赶去旧书店") for n in ("余舟", "叶岚")])
    report = {}
    agency.propose(None, chat, runtime, dict(chapter=8, author="余舟和叶岚见面"), None, report,
                   source=(db, 1, 8))
    assert [i["chapter"] for i in calls["余舟"]["memory"]] == [6, 7]
    assert all(i["kind"] == "belief" for i in calls["叶岚"]["memory"])
    assert PROMISE not in str(calls["叶岚"]) and BELIEF not in str(calls["余舟"])
    assert report["recalled"] == 4 and "相册" not in str(report)


def event(db, n, kind, state, text, *, prior=0, verdict="pass"):
    history = cm.recall(db, 1, n, n, {"余舟", "叶岚"})
    ctx = dict(recalled=history, intentions=[dict(actor=dict(name=name)) for name in ("余舟", "叶岚")])
    report = dict(version=digest(text), status="passed")

    def ask(_, system, data, schema):
        if system == cm.EXTRACT:
            return schema.model_validate(dict(entries=[dict(owner=text[:2], kind=kind, quote=text,
                                                          state=state, prior=prior)]))
        if verdict == "timeout":
            raise TimeoutError
        check = dict(id=1, proof="没有出现的证据" if verdict == "wrong" else text[:6], ok=verdict != "reject")
        return schema.model_validate(dict(checks=[check, check] if verdict == "duplicate" else [check]))

    cm.capture(None, text, dict(context=ctx), report, ask)
    row = Generation(project_id=1, chapter_range=f"第{n}章", segment_no=n, text=text,
                     quality_json=json.dumps(dict(plot_fulfillment=report)))
    db.add(row)
    db.commit()
    return row


@pytest.mark.parametrize("kind,start,end,quote", [
    ("promise", "pending", "fulfilled", "余舟把相册还到柜台。"),
    ("promise", "pending", "broken", "余舟错过了归还的日期。"),
    ("belief", "suspected", "cleared", "余舟明白是自己错怪了叶岚。"),
    ("belief", "suspected", "confirmed", "余舟亲眼证实了自己的猜测。"),
    ("relationship", "distant", "closer", "余舟重新把钥匙交给叶岚保管。"),
])
def test_transition_replaces_only_its_source(db, kind, start, end, quote):
    source = event(db, 1, kind, start, PROMISE)
    result = event(db, 3, kind, end, quote, prior=1)
    read = lambda: cm.recall(db, 1, 4, 4, {"余舟"})
    assert len(read()["余舟"]) == 1
    item = read()["余舟"][0]
    assert item["state"] == end and item["previous"] == dict(chapter=1, quote=PROMISE)
    result.text += "雨停了。"
    db.commit()
    assert read()["余舟"][0]["state"] == start
    result.text = quote
    source.text += "约定改期。"
    db.commit()
    assert read() == {}


@pytest.mark.parametrize("verdict", ["reject", "timeout", "wrong", "duplicate"])
def test_unverified_update_keeps_open_promise(db, verdict):
    event(db, 1, "promise", "pending", PROMISE)
    event(db, 2, "promise", "fulfilled", "余舟打算明天还书。", prior=1, verdict=verdict)
    assert [e["state"] for e in cm.recall(db, 1, 3, 3, {"余舟"})["余舟"]] == ["pending"]


def test_wrong_person_kind_and_reclosing_are_ignored(db):
    event(db, 1, "promise", "pending", PROMISE)
    event(db, 2, "promise", "fulfilled", "叶岚把相册还到柜台。", prior=1)
    event(db, 3, "belief", "confirmed", "余舟证实了自己的猜测。", prior=1)
    event(db, 4, "promise", "fulfilled", "余舟交还了相册。", prior=1)
    event(db, 5, "promise", "broken", "余舟自认没有守约。", prior=1)
    result = cm.recall(db, 1, 6, 6, {"余舟", "叶岚"})
    assert list(result) == ["余舟"]
    assert [e["state"] for e in result["余舟"]] == ["fulfilled"]


def test_unresolved_promise_outlasts_recent_closed_promises(db):
    event(db, 1, "promise", "pending", PROMISE)
    for n in (2, 4, 6):
        event(db, n, "promise", "pending", f"余舟答应归还第{n}本书。")
        event(db, n+1, "promise", "fulfilled", f"余舟归还了第{n}本书。", prior=2)
    result = cm.recall(db, 1, 8, 8, {"余舟"})["余舟"]
    assert [e["chapter"] for e in result] == [1, 5, 7]


def test_graph_follows_only_valid_links_across_revisions(db):
    from app.models import Project
    from app.routers.story_graph import get_story_graph

    db.add(Project(id=1, title="旧书店", reference_novel_ids=[]))
    db.commit()
    first = event(db, 1, "relationship", "distant", "叶岚不再信任余舟。")
    middle = event(db, 3, "relationship", "closer", "叶岚重新把钥匙给了余舟。", prior=1)
    event(db, 5, "relationship", "distant", "叶岚收回了钥匙。", prior=1)
    def graph(limit=20):
        return get_story_graph(1, event_limit=10, generation_limit=limit, db=db)
    result = graph()
    chain, = result["decision_chains"]
    assert [s["chapter"] for s in chain["steps"]] == [1, 3, 5]
    assert chain["steps"][1]["quote"] == middle.text
    assert len([e for e in result["edges"] if e["type"] == "character_transition"]) == 2
    assert graph(1)["meta"]["generation_truncated"]
    middle.text += "她改变了主意。"
    db.commit()
    assert len(graph()["decision_chains"][0]["steps"]) == 1
    save(db, 1, 6)
    assert graph(1)["decision_chains"] == []


def test_invalid_state_cannot_bypass_verification_or_break_recall(db):
    event(db, 1, "promise", None, PROMISE)
    row = event(db, 2, "promise", "pending", PROMISE)
    data = json.loads(row.quality_json)
    data["plot_fulfillment"]["personal"]["entries"][0]["state"] = []
    row.quality_json = json.dumps(data)
    db.commit()
    assert cm.recall(db, 1, 3, 3, {"余舟"}) == {}


def test_extract_retries_once_after_transient_model_format_failure(db):
    calls = {"count": 0}

    def ask(_, system, data, schema):
        if system == cm.VERIFY:
            return schema.model_validate(dict(checks=[
                dict(id=item["id"], proof=item["after"]["quote"], ok=True)
                for item in data["pairs"]
            ]))
        assert system == cm.EXTRACT
        calls["count"] += 1
        if calls["count"] == 1:
            raise ValueError("truncated json")
        return schema.model_validate(dict(entries=[
            dict(owner="余舟", kind="promise", quote=PROMISE, state="pending", prior=0),
        ]))

    report = dict(version=digest(TEXT), status="passed")
    cm.capture(None, TEXT, dict(context=dict(
        intentions=[dict(actor=dict(name="余舟"))])), report, ask)
    assert calls["count"] == 2
    assert report["personal_attempts"] == 2
    assert report["personal"]["entries"]


@pytest.mark.parametrize("text, match", [
    ("余舟反悔了。", "changed"), ("天亮了。" + PROMISE, "retained"), (PROMISE * 2, "ambiguous"),
])
def test_edit_preview_is_read_only_and_follows_full_chain(db, text, match):
    from app.models import Project, ForeshadowLedger
    from app.routers.generation import preview_generation_impact, UpdateGenerationTextBody

    db.add(Project(id=1, title="橱窗", reference_novel_ids=[]))
    db.commit()
    source = event(db, 1, "promise", "pending", PROMISE)
    db.add_all(Generation(project_id=1, segment_no=n, chapter_range=f"第{n}章", text="过渡")
               for n in range(2, 242))
    db.commit()
    event(db, 242, "promise", "fulfilled", "余舟交还相册。", prior=1)
    db.add_all([
        ForeshadowLedger(project_id=1, title="落款", planted_chapter=1, resolved_chapter=242,
                         status="resolved", truth="隐藏的身份"),
        ForeshadowLedger(project_id=1, title="钥匙", planted_chapter=1, planned_chapter=300),
        ForeshadowLedger(project_id=1, title="旧稿", planted_chapter=1, planned_chapter=12, status="dropped"),
    ])
    db.commit()
    before = source.quality_json
    result = preview_generation_impact(1, source.id, UpdateGenerationTextBody(
        text=text, expected_text_version=digest(PROMISE)), db)
    chain, = result["chains"]
    assert chain["match"] == match and chain["affected"][0]["state"] == "fulfilled"
    assert result["affected_count"] == 1 and result["affected_segments"] == [242]
    assert [(h["chapter"], h["segment"]) for h in result["foreshadows"]] == [(242, 242), (300, None)]
    assert "隐藏的身份" not in str(result)
    assert source.text == PROMISE and source.quality_json == before and not db.dirty
    save(db, 1, 245)
    ambiguous = preview_generation_impact(1, source.id, UpdateGenerationTextBody(text=text), db)
    assert ambiguous["coverage"] == "ambiguous" and not ambiguous["chains"] and not ambiguous["foreshadows"]


def test_twenty_chapters_preserve_an_open_promise_and_invalidate_descendants(db):
    event(db, 1, "promise", "pending", PROMISE)
    origin = event(db, 2, "relationship", "distant", "叶岚不再信任余舟。")
    for n in range(3, 18):
        event(db, n, "experience", "observed", f"余舟数了第{n}次钟声。")
    event(db, 18, "relationship", "closer", "叶岚重新信任余舟。", prior=2)
    event(db, 19, "relationship", "distant", "叶岚又开始疏远余舟。", prior=2)
    event(db, 20, "promise", "fulfilled", "余舟按时还了相册。", prior=1)
    records = cm.recall(db, 1, 21, 21, {"余舟", "叶岚"})
    assert records["叶岚"][0]["previous"]["chapter"] == 18
    assert [e["chapter"] for e in records["余舟"]] == [16, 17, 20]
    assert records["余舟"][-1]["previous"]["chapter"] == 1
    origin.text += "次日又变了卦。"
    db.commit()
    assert cm.recall(db, 1, 21, 21, {"余舟", "叶岚"}) == {"余舟": records["余舟"]}
