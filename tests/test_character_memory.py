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
    cm.capture(None, TEXT, handoff, report, lambda *args: cm.Entries.model_validate(dict(entries=entries)))
    assert len(report["personal"]["entries"]) == 2 and PROMISE not in str(report)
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
