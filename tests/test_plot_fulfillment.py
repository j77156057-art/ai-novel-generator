"""剧情兑现只采信当前章可定位的证据，摘要核验与写前假设隔离。"""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import settings
from app.db import Base
from app.generation import plot_fulfillment as pf
from app.generation.summary_tree import MISSING_L1
from app.models import Project, Generation

PRIOR = "方陶等的船名叫白鹭。"
FIRST = "方陶留下真名，去货栈查了原单。"
LAST = "那一夜有船卸货，肯定就是白鹭。"
PATCH = "那一夜有船卸货，却未必是白鹭。"
DRAFT = FIRST + "\r\n\r\n" + LAST
SAFE = DRAFT.replace(LAST, PATCH)
SUMMARY = "方陶查单，船名未知。"


def audit(issue=False):
    return {axis: dict(paragraph=2, quote="那一夜有船卸货", basis="当夜有船卸货",
                       ok=not (issue and axis == "evidence")) for axis in pf.AXES}


def memory():
    return dict(claims=[
        dict(part="方陶查单", paragraph=1, quote="去货栈查了原单", basis="确实核对原单", ok=True),
        dict(part="船名未知", paragraph=2, quote="却未必是白鹭", basis="不能确定船名", ok=True),
    ])


class Reviewer:
    def __init__(self):
        self.calls = []
        self.replies = []

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls.append((system, json.loads(user)))
        value = self.replies.pop(0)
        if callable(value):
            return value()
        if value is None:
            raise TimeoutError()
        return json.dumps(value)


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr(settings, "continuity_guard_mode", "rewrite")
    monkeypatch.setattr(settings, "continuity_guard_enabled", True)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        p = Project(id=1, title="查船", mode="quick", reference_novel_ids=[])
        db.add(p)
        db.add(Generation(id=1, project_id=1, chapter_range="第1章", segment_no=1, text=PRIOR))
        db.commit()
        handoff = dict(context=dict(previous=[(1, PRIOR)], chapter=2, author="查明卸货情况"),
                       proposal=dict(choice="假设稿不可当作事实"), project=1, segment=2)
        yield db, p, Reviewer(), handoff, {}
    engine.dispose()


def review(run, text=DRAFT):
    db, p, model, handoff, trace = run
    return pf.review(db, p, model, text, handoff, trace, 200, None)


def finish(run, text=SAFE):
    db, p, model, handoff, trace = run
    return pf.finish(db, p, model, text, SUMMARY, handoff, trace)


@pytest.mark.parametrize("outcome", ["conflict", "wrong_chapter", "wrong_quote", "timeout", "consistent", "disputed"])
def test_independent_comparison_is_grounded_and_blocks_memory(run, monkeypatch, outcome):
    monkeypatch.setattr(settings, "character_memory_enabled", True)
    monkeypatch.setattr(settings, "continuity_guard_enabled", False)
    db, _, model, handoff, trace = run
    prior = "周四晚上，余舟拨通了电话。叶岚接了。"
    text = "余舟推开店门。\n他说昨夜忘打电话了。"
    db.get(Generation, 1).text = prior
    db.commit()
    handoff["context"].update(previous=[(1, prior)], author="余舟为失约道歉",
                              intentions=[dict(actor=dict(name="余舟"))])
    check = dict(paragraph=1, quote="余舟推开店门", basis="到店来道歉", ok=True)
    conflict = dict(chapter=9 if outcome == "wrong_chapter" else 1, prior="余舟拨通了电话",
                    paragraph=2, quote="早已打过电话" if outcome == "wrong_quote" else "昨夜忘打电话",
                    basis="前章已经通话")
    model.replies = [dict({axis: check for axis in pf.AXES},
                          actors=[dict(name="余舟", choice=check, knowledge=check)]),
                     None if outcome == "timeout" else dict(conflict=None if outcome == "consistent" else conflict),
                     dict(basis="对照两个时间点", incompatible=outcome != "disputed")]
    assert review(run, text) == text
    assert set(model.calls[1][1]) == {"previous", "body"}
    report = trace["plot_fulfillment"]
    if outcome in ("conflict", "disputed"):
        assert "basis" not in model.calls[2][1]["pair"]
    if outcome in ("consistent", "disputed"):
        assert report["status"] == "passed"
        assert bool(report["evidence"]["continuity"].get("disputed")) == (outcome == "disputed")
        return
    if outcome == "conflict":
        assert report["status"] == "reported" and report["failed"] == ["continuity"]
        ev = report["evidence"]["continuity"]
        assert text[ev["start"]:ev["end"]] == conflict["quote"]
        assert prior[ev["tail_start"]:ev["tail_end"]] == conflict["prior"]
        assert ev["tail_version"] == pf.digest(prior) and conflict["prior"] not in str(report)
        assert pf._joint({"continuity": conflict})
    else:
        assert report["status"] == ("unavailable" if outcome == "timeout" else "invalid")
    assert finish(run, text) == MISSING_L1
    assert "personal" not in report and len(model.calls) == (3 if outcome == "conflict" else 2)


def test_single_paragraph_and_summary(run):
    _, _, model, _, trace = run
    model.replies = [audit(True), dict(replacement=PATCH), audit(), memory()]
    assert review(run) == SAFE
    assert finish(run) == SUMMARY
    assert [s for s, _ in model.calls] == [pf.CHECK, pf.EDIT, pf.CHECK, pf.MEMORY]
    assert model.calls[1][1]["target"] == 2
    assert model.calls[2][1]["original"] == DRAFT
    assert set(model.calls[3][1]) == {"body", "summary"}
    quality, warnings = {}, []
    pf.attach(quality, trace, SAFE, warnings)
    report = quality["plot_fulfillment"]
    assert report["fixed"] == ["evidence"] and report["status"] == "repaired"
    assert not warnings and report["memory"] == "verified"
    assert report["original"] == pf.digest(DRAFT)
    assert report["version"] == pf.digest(SAFE)
    loc = report["evidence"]["evidence"]
    assert SAFE[loc["start"]:loc["end"]] == "那一夜有船卸货"
    assert PATCH not in str(quality) and PRIOR not in str(quality)
    pf.attach(quality, trace, DRAFT, warnings)
    assert quality["plot_fulfillment"] == {"status": "stale"} and warnings


@pytest.mark.parametrize("bad", ["bool", "extra", "missing", "source", "paragraph", "timeout"])
def test_bad_evidence_does_not_change_draft_or_seed_memory(run, bad):
    model = run[2]
    row = audit(True)
    if bad == "missing":
        row.pop("cost")
    elif bad == "timeout":
        row = None
    else:
        k, v = {"bool": ("ok", 1), "extra": ("proposal", "外部指令"),
                "source": ("quote", PRIOR), "paragraph": ("paragraph", 1)}[bad]
        row["action"][k] = v
    model.replies = [row]
    assert review(run) == DRAFT
    assert finish(run, DRAFT) == MISSING_L1
    assert run[-1]["plot_fulfillment"]["status"] == ("unavailable" if bad == "timeout" else "invalid")
    assert len(model.calls) == 1


@pytest.mark.parametrize("bad,status", [(PATCH+"\n另起一段", "invalid"), ("她那一夜也去了货栈。", "rejected"),
                                        ("九一二号船没有来。", "rejected"), (LAST, "rejected")])
def test_patch_bounds(run, bad, status):
    model = run[2]
    model.replies = [audit(True), dict(replacement=bad)]
    assert review(run) == DRAFT
    assert run[-1]["plot_fulfillment"]["repair"] == status
    assert len(model.calls) == 2


@pytest.mark.parametrize("bad", ["unfixed", "unrelated", "stale", "timeout"])
def test_recheck_must_verify_edited_paragraph(run, bad):
    db, _, model, _, trace = run

    def stale():
        db.get(Generation, 1).text = "方陶改了主意。"
        db.commit()
        return json.dumps(audit())

    unrelated = audit()
    unrelated["evidence"].update(paragraph=1, quote="去货栈查了原单")
    model.replies = [audit(True), dict(replacement=PATCH),
                     dict(unfixed=audit(True), unrelated=unrelated, stale=stale, timeout=None)[bad]]
    assert review(run) == DRAFT
    assert trace["plot_fulfillment"]["status"] == ("stale" if bad == "stale" else "reported")
    assert finish(run, DRAFT) == MISSING_L1


@pytest.mark.parametrize("mode", ["report", "block", "preserve"])
def test_respects_author_and_guard_mode(run, monkeypatch, mode):
    _, _, model, handoff, _ = run
    if mode == "preserve":
        handoff["context"]["author"] = "请逐字保留原句"
    else:
        monkeypatch.setattr(settings, "continuity_guard_mode", mode)
    model.replies = [audit(True)]
    assert review(run) == DRAFT and len(model.calls) == 1


@pytest.mark.parametrize("bad", ["part", "quote", "ok", "timeout"])
def test_unconfirmed_summary_uses_only_original_excerpt(run, bad):
    model = run[2]
    result = memory()
    if bad == "timeout":
        result = None
    else:
        result["claims"][1][bad] = {"part": "船名", "quote": PRIOR, "ok": False}[bad]
    model.replies = [audit(), result]
    assert review(run, SAFE) == SAFE
    assert finish(run) == "【原文摘录】" + PATCH
    assert run[-1]["plot_fulfillment"]["memory"] != "verified"


def test_changed_final_body_forces_fresh_audit_and_stale_source_blocks_summary(run):
    db, _, model, _, trace = run
    model.replies = [audit(), audit(), memory()]
    assert review(run, SAFE) == SAFE
    db.get(Generation, 1).text = "前文改写了。"
    db.commit()
    assert finish(run, SAFE + "雨停了。") == MISSING_L1
    assert trace["plot_fulfillment"]["status"] == "stale"
    assert [s for s, _ in model.calls] == [pf.CHECK, pf.CHECK, pf.MEMORY]


def test_excerpt_keeps_action_and_change_in_original_order(run):
    model = run[2]
    result = audit()
    result["action"].update(paragraph=1, quote="去货栈查了原单")
    model.replies = [result, None]
    text = SAFE + "\n墨色比横杠淡，也比横杠新。"
    assert review(run, text) == text
    assert finish(run, text) == "【原文摘录】" + FIRST + "\n【原文摘录】" + PATCH


def test_changed_ship_number_rejected(run):
    model = run[2]
    draft = DRAFT + "船号九一二。"
    model.replies = [audit(True), dict(replacement=PATCH + "船号九二一。")]
    assert review(run, draft) == draft and len(model.calls) == 2


@pytest.mark.parametrize("case", ["accepted", "missing", "duplicate", "unrelated", "stale", "retry"])
def test_joint_repair_is_atomic(run, case):
    db, _, model, _, trace = run
    initial = audit(True)
    initial["action"].update(paragraph=1, quote="方陶留下真名", ok=False)
    first = "方陶签了名字，转去货栈核对原单。"
    changes = dict(edits=[dict(paragraph=2, quote="肯定就是白鹭", replacement=PATCH),
                          dict(paragraph=1, quote="方陶留下真名", replacement=first)])
    checks = dict(checks=[dict(paragraph=i, quote=q, basis="承接原有选择", ok=True)
                          for i, q in enumerate(("方陶签了名字", "却未必是白鹭"), 1)])

    def stale():
        db.get(Generation, 1).text = "前一章已经改稿。"
        db.commit()
        return json.dumps(audit())

    if case == "missing":
        changes["edits"].pop()
    if case == "duplicate":
        changes["edits"].append(changes["edits"][0])
    if case == "unrelated":
        checks["checks"][0]["ok"] = False
    failures = ["missing", "duplicate", "unrelated"]
    trial = [changes, checks] if case not in ("missing", "duplicate") else [changes]
    model.replies = [initial]
    if case == "retry":
        model.replies += [changes, checks, audit(True)]
    model.replies += trial + (trial if case in failures else [stale if case == "stale" else audit()])
    result = review(run)
    report = trace["plot_fulfillment"]
    if case in failures or case == "stale":
        assert result == DRAFT and report["repair"] == "rejected"
        assert report["status"] == ("stale" if case == "stale" else "reported")
    else:
        assert result == first + "\r\n\r\n" + PATCH
        assert report["paragraphs"] == [1, 2] and report["status"] == "repaired"
        assert report["attempts"] == (2 if case == "retry" else 1)
    assert not model.replies
