"""旧章复用试改的版本约束、局部范围和三项验收。"""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai_detection import world_state as audit
from app.config import settings
from app.generation import recall_revision as rev, world_memory
from app.llm.provider import OpenAICompatibleChatProvider
from app.models import Generation, Project
from app.routers.assistant_generation import _segment_out
from app.routers.generation import list_generations

FIRST = "方陶顺着渡牌的木边数过去，九个缺口一个不少。"
SECOND = "第六个缺口嵌着绿松石，透着一点凉意。"
OLD = FIRST + SECOND
NEW = "方陶接过渡牌，举到灯下照了照。木边九个豁口，第六处嵌着绿松石，摸上去冰凉。"
PREVIOUS = "门外有人敲了两下。"
DRAFT = "苏琴应声开门。\n" + OLD + "\n最后一班船离岸了。"
CANDIDATE = DRAFT.replace(OLD, NEW)


class Editor(OpenAICompatibleChatProvider):
    def __init__(self):
        self.calls = []
        self.temperatures = []
        self.replacement = NEW
        self.review = dict(
            facts=dict(quote="第六处嵌着绿松石", basis="位置相同", ok=True),
            transition=dict(quote="苏琴应声开门", previous_quote="门外有人敲了两下", basis="回应敲门", ok=True),
            progress=dict(quote="最后一班船离岸了", basis="船已开走", ok=True),
        )

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls.append(json.loads(user))
        self.temperatures.append(kwargs["temperature"])
        if system == rev.EDIT:
            return self.replacement
        assert system == rev.VERIFY
        return json.dumps(self.review)


@pytest.fixture
def scene(monkeypatch):
    for key in ("world_memory_enabled", "world_state_enabled", "continuity_guard_enabled",
                "continuity_guard_prompt_enabled", "replay_guard_enabled", "recall_revision_enabled"):
        monkeypatch.setattr(settings, key, True)
    monkeypatch.setattr(settings, "continuity_guard_mode", "rewrite")
    engine = create_engine("sqlite://")
    for cls in (Project, Generation):
        cls.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as db:
        project = Project(id=1, title="渡口", target_length=60000, mode="quick")
        rows = {n: Generation(project_id=1, segment_no=n, chapter_range=f"第{n}章", text="风平浪静。")
                for n in range(1, 20)}
        rows[1].text = OLD
        rows[19].text = PREVIOUS
        facts = [dict(subject=name, kind="spec", source=dict(chapter=1, start=start, quote=q))
                 for name, start, q in [("渡牌", 0, FIRST), ("渡牌绿松石", len(FIRST), SECOND)]]
        report = dict(status="reviewed", version=audit.VERSION, start=1, end=1,
                      signature=audit.signature({1: OLD}), facts=facts, conflicts=[], rejected=0)
        rows[1].quality_json = json.dumps({"world_state": report})
        db.add(project)
        db.add_all(rows.values())
        db.commit()
        trace = {}
        world_memory.prompt(db, project, 20, 20, context="验渡牌", instruction=None, trace=trace)
        editor = Editor()

        def run(text=DRAFT, **kwargs):
            return rev.repair(db, project, editor, text, trace, "第20章", 20, **kwargs)

        yield run, editor, trace, rows, db
    engine.dispose()


def test_adjacent_sources_only_and_punctuation():
    items = [dict(source=dict(chapter=1, start=0, quote=FIRST)),
             dict(source=dict(chapter=1, start=len(FIRST), quote=SECOND))]
    assert rev._fragments(items) == [OLD]
    items[1]["source"]["chapter"] = 2
    assert rev._fragments(items) == [FIRST, SECOND]
    items[1]["source"].update(chapter=1, start=len(FIRST)+1)
    assert rev._fragments(items) == [FIRST, SECOND]
    assert rev._overlap(OLD.replace("，", "！\n"), [OLD])[0] == sum(c.isalnum() for c in OLD)


def test_local_acceptance_and_expiry(scene):
    run, editor, trace, rows, db = scene
    assert run() == CANDIDATE
    assert editor.temperatures == [0.7, 0]
    assert editor.calls[0]["target"] == OLD and editor.calls[1]["candidate"] == CANDIDATE
    assert editor.calls[1]["goal"] == "验渡牌" and editor.calls[1]["recalled"] == [OLD]
    quality = dict(repetition=dict(verdict="ok"), world_recall=trace["world_recall"])
    rev.attach(quality, trace, CANDIDATE)
    gen = Generation(project_id=1, segment_no=20, chapter_range="第20章", text=CANDIDATE,
                     quality_json=json.dumps(quality))
    db.add(gen)
    db.commit()

    def check(status):
        single = _segment_out(gen)["quality"]["recall_revision"]
        assert single["status"] == status and "version" not in single and "previous" not in single
        assert list_generations(1, 1, db)[-1]["quality"]["recall_revision"] == single

    check("accepted")
    rows[19].text += "转场"
    db.commit()
    check("stale")
    rows[19].text = PREVIOUS
    rows[1].text += "改稿"
    db.commit()
    check("stale")
    rev.attach(quality, trace, CANDIDATE + "变更")
    assert quality["recall_revision"] == {"status": "stale"}


@pytest.mark.parametrize("axis", rev.AXES)
def test_reject_any_failure(scene, axis):
    run, editor, trace, *_ = scene
    editor.review[axis]["ok"] = False
    assert run() == DRAFT
    assert trace["recall_revision"]["failed"] == [axis]


@pytest.mark.parametrize("change", ["missing", "invented", "wrong_previous", "nonbool", "no_ordinal"])
def test_invalid_evidence(scene, change):
    run, editor, trace, *_ = scene
    if change == "missing":
        del editor.review["progress"]
    elif change == "invented":
        editor.review["facts"]["quote"] = "第六处嵌着钻石"
    elif change == "wrong_previous":
        editor.review["transition"]["previous_quote"] = "他打电话过来"
    elif change == "nonbool":
        editor.review["facts"]["ok"] = 1
    else:
        editor.review["facts"]["quote"] = "方陶接过渡牌"
    assert run() == DRAFT
    assert trace["recall_revision"]["status"] == "invalid"


@pytest.mark.parametrize("reply,status", [
    (OLD, "repeated"), (OLD.replace("，", "。"), "repeated"), ("短", "format"),
    (NEW.replace("第六处", "第六处豁口旁"), "rejected"), (NEW.replace("第六", "第七"), "rejected"),
])
def test_local_guard_avoids_unnecessary_judge(scene, reply, status):
    run, editor, trace, *_ = scene
    editor.replacement = reply
    assert run() == DRAFT and len(editor.calls) == 1
    assert trace["recall_revision"]["status"] == status


def test_no_model_for_skip_short_or_stale(scene, monkeypatch):
    run, editor, trace, rows, db = scene
    assert run(fast_mode=True) == DRAFT
    assert run(FIRST) == FIRST
    with monkeypatch.context() as patch:
        patch.setattr(settings, "recall_revision_enabled", False)
        assert run() == DRAFT
    assert "recall_revision" not in trace
    with monkeypatch.context() as patch:
        patch.setattr(settings, "continuity_guard_mode", "report")
        assert run() == DRAFT
        assert trace["recall_revision"]["status"] == "reported"
    rows[1].text += "变化"
    db.commit()
    assert run() == DRAFT and not editor.calls


def test_deliberate_refrain_is_not_auto_rewritten(scene):
    run, editor, trace, *_ = scene
    trace["recall_goal"] = "保留第一章的原句作为回响。"
    assert run() == DRAFT and not editor.calls
    assert trace["recall_revision"]["status"] == "reported"


def test_source_changes_during_review(scene, monkeypatch):
    run, editor, trace, rows, db = scene
    original = editor.chat

    def change(*args, **kwargs):
        result = original(*args, **kwargs)
        if len(editor.calls) == 2:
            rows[19].text = "没人敲门。"
            db.commit()
        return result

    monkeypatch.setattr(editor, "chat", change)
    assert run() == DRAFT and trace["recall_revision"]["status"] == "stale"


def test_provider_error(scene, monkeypatch):
    run, editor, trace, *_ = scene
    monkeypatch.setattr(editor, "chat", lambda *args, **kwargs: 1 / 0)
    assert run() == DRAFT and trace["recall_revision"]["status"] == "unavailable"
