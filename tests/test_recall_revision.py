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
    monkeypatch.setattr(settings, "recall_revision_candidates", 1)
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


@pytest.fixture
def competition(scene, monkeypatch):
    run, editor, trace, rows, db = scene
    monkeypatch.setattr(settings, "recall_revision_candidates", 4)
    variants = [NEW.replace("举到灯下", word) for word in ["挪到灯下", "移到窗前", "举到窗前", "举到灯下"]]
    choice = {"id": 2, "quote": "移到窗前", "basis": "承接开门的动作，人物反应自然"}
    calls = []

    def respond(provider, system, data):
        calls.append((system, data))
        if system.startswith(rev.EDIT):
            index = next(i for i, hint in enumerate(rev.APPROACHES.values()) if hint in system)
            output = variants[index]
            if output is None:
                raise TimeoutError()
            return output
        if system == rev.VERIFY:
            return json.dumps(editor.review)
        assert system == rev.SELECT
        return json.dumps(choice)

    monkeypatch.setattr(rev, "_chat", respond)
    return run, trace, variants, calls, choice, db, rows


def test_choose_only_verified_version_and_expire(competition):
    run, trace, variants, calls, choice, db, rows = competition
    variants[2:] = [OLD, NEW.replace("第六", "第八")]
    result = run()
    assert result == DRAFT.replace(OLD, variants[1])
    assert len(calls) == 7 and calls[-1][0] == rev.SELECT
    assert calls[-1][1]["versions"] == [{"id": 1, "text": variants[0]}, {"id": 2, "text": variants[1]}]
    quality = dict(repetition=dict(verdict="ok"), world_recall=trace["world_recall"])
    rev.attach(quality, trace, result)
    assert not any(s in json.dumps(quality, ensure_ascii=False) for s in variants)
    gen = Generation(project_id=1, segment_no=20, chapter_range="第20章", text=result,
                     quality_json=json.dumps(quality))
    db.add(gen)
    db.commit()
    public = _segment_out(gen)["quality"]["recall_revision"]
    assert public["selected"] == "motive" and public["attempted"] == 4 and public["passed"] == 2
    assert "attempts" not in public
    assert list_generations(1, 1, db)[-1]["quality"]["recall_revision"] == public
    rows[19].text += "修改"
    db.commit()
    assert _segment_out(gen)["quality"]["recall_revision"] == {"status": "stale"}


def test_partial_failure_duplicate_and_only_one_winner(competition):
    run, trace, variants, calls, *_ = competition
    variants[:] = [None, NEW, NEW, "太短"]
    assert run() == CANDIDATE
    assert trace["recall_revision"]["selected"] == "motive"
    assert len(calls) == 5 and calls[-1][0] == rev.VERIFY
    assert [a["status"] for a in trace["recall_revision"]["attempts"]] == [
        "unavailable", "passed", "duplicate", "format"]


@pytest.mark.parametrize("bad,expected", [
    ({"id": 0}, "declined"), ({"id": True}, "invalid"), ({"id": 5}, "invalid"),
    ({"quote": "挪到灯下"}, "invalid"), ({"basis": ""}, "invalid"),
])
def test_invalid_selection_never_creates_new_prose(competition, bad, expected):
    run, trace, _, calls, choice, *_ = competition
    choice.update(bad)
    assert run() == DRAFT and len(calls) == 9
    assert trace["recall_revision"]["status"] == expected
    assert "selected" not in trace["recall_revision"]


def test_no_usable_candidate_skips_selection(competition):
    run, trace, variants, calls, *_ = competition
    variants[:] = [OLD, None, "短稿", NEW.replace("第六", "第五")]
    assert run() == DRAFT and len(calls) == 4
    assert trace["recall_revision"]["failed"] == ["facts"]


def test_semantic_failure_and_timeout_do_not_enter_finalists(competition, monkeypatch):
    run, trace, variants, calls, choice, *_ = competition
    original = rev._chat

    def respond(provider, system, data):
        if system == rev.VERIFY and data["replacement"] == variants[0]:
            raise TimeoutError()
        raw = original(provider, system, data)
        if system == rev.VERIFY and data["replacement"] == variants[1]:
            review = json.loads(raw)
            review["progress"]["ok"] = False
            return json.dumps(review)
        return raw

    monkeypatch.setattr(rev, "_chat", respond)
    choice.update(id=1, quote="举到窗前")
    assert run() == DRAFT.replace(OLD, variants[2])
    assert calls[-1][1]["versions"] == [{"id": 1, "text": variants[2]}, {"id": 2, "text": variants[3]}]
    assert trace["recall_revision"]["selected"] == "voice"


def test_final_selection_rechecks_source(competition, monkeypatch):
    run, trace, _, _, _, db, rows = competition
    original = rev._chat

    def respond(provider, system, data):
        if system == rev.SELECT:
            rows[1].text += "修正保管人"
            db.commit()
        return original(provider, system, data)

    monkeypatch.setattr(rev, "_chat", respond)
    assert run() == DRAFT and trace["recall_revision"]["status"] == "stale"


def test_two_candidates_honor_limit_and_reject_unavailable_selection(competition, monkeypatch):
    run, trace, _, calls, *_ = competition
    monkeypatch.setattr(settings, "recall_revision_candidates", 2)
    original = rev._chat

    def respond(provider, system, data):
        if system == rev.SELECT:
            raise TimeoutError()
        return original(provider, system, data)

    monkeypatch.setattr(rev, "_chat", respond)
    assert run() == DRAFT and len(calls) == 4
    assert trace["recall_revision"]["status"] == "unavailable"
