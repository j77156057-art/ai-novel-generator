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


@pytest.mark.parametrize("outcome", ["accepted", "unverified", "missing"])
def test_scene_repair_and_memory_require_same_version(run, outcome):
    _, _, model, handoff, trace = run
    handoff["scene_conditions"] = dict(initial=[["知道", "方陶", "白鹭", PRIOR]])
    issue = dict(paragraph=2, quote="肯定就是白鹭", basis="当事人尚未得知船名", ok=False)
    fixed = dict(paragraph=2, quote="却未必是白鹭", basis="保留船名疑问", ok=True)
    model.replies = [audit(), None if outcome == "missing" else issue,
                     dict(edits=[dict(paragraph=2, quote=issue["quote"], replacement=PATCH)]),
                     dict(checks=[fixed]), audit(), fixed if outcome == "accepted" else None, memory()]
    text = review(run)
    report = trace["plot_fulfillment"]
    if outcome != "missing":
        assert model.calls[2][0].startswith(pf.JOINT)
        assert model.calls[3][0].startswith(pf.RECHECK)
        assert model.calls[5][1]["original"] == DRAFT
    if outcome == "accepted":
        assert text == SAFE and report["fixed"] == ["scene"]
        assert report["evidence"]["scene"]["start"] == SAFE.index(fixed["quote"])
        assert finish(run, text) == SUMMARY
    else:
        assert text == DRAFT and finish(run, text) == MISSING_L1
        assert report["memory"] == "unconfirmed" and "personal" not in report
        assert len(model.calls) == (2 if outcome == "missing" else 6)


@pytest.mark.parametrize("trigger", ["改稿中没有的动作", "", "方陶查单"])
def test_scene_recheck_requires_new_dialogue_trigger(run, trigger):
    _, _, model, handoff, trace = run
    handoff["scene_conditions"] = dict(initial=[])
    body = DRAFT + "\n“真的是白鹭？”\n“我得再去问问。”"
    issue = dict(paragraph=2, quote="肯定就是白鹭", basis="船名还没确认", ok=False)
    edit = dict(edits=[dict(paragraph=2, quote=issue["quote"], replacement=PATCH)])
    reaction = dict(trigger=trigger, basis="追问应有来源", ok=bool(trigger))
    tail = dict(checks=[dict(id=i, quote=row, basis="前因没有改变", ok=True)
                        for i, row in enumerate(body.splitlines()[-2:], 3)])
    model.replies = [audit(), issue, edit, tail, reaction, edit, tail, reaction]
    assert review(run, body) == body
    assert model.calls[4] == (pf.REACTION, dict(lead=FIRST, before=PATCH, reply="“真的是白鹭？”", after="“我得再去问问。”"))
    assert "第3段追问" in model.calls[5][1]["rejected"]
    assert trace["plot_fulfillment"]["failed"] == ["scene"]


@pytest.mark.parametrize("broken", ["conflict", "quote", "missing", "order"])
def test_spent_item_cannot_survive_in_following_action(run, broken):
    _, _, model, handoff, trace = run
    handoff["scene_conditions"] = dict(initial=[])
    body = "她缠好手指，把余下的半卷递还。\n他接过来，扯开，往手上缠。\n她转身回去。"
    issue = dict(paragraph=1, quote="余下的半卷", basis="要求一卷用尽", ok=False)
    patch = "她把绷带全部用尽，递回空纸筒。"
    edit = dict(edits=[dict(paragraph=1, quote=issue["quote"], replacement=patch)])
    checks = [dict(id=2, quote="他接过来" if broken != "quote" else "抓起纸筒",
                   basis="没有余量可缠", ok=broken != "conflict"),
              dict(id=3, quote="她转身回去", basis="可自行回去", ok=True)]
    if broken == "order":
        checks.reverse()
    if broken == "missing":
        checks.pop()
    other = {axis: dict(issue, ok=True) for axis in pf.AXES}
    model.replies = [other, issue, edit, dict(checks=checks), edit, dict(checks=checks)]
    assert review(run, body) == body
    assert model.calls[3][1]["action"]["text"] == patch
    assert model.calls[3][1]["following"][0]["text"] == body.splitlines()[1]
    if broken == "conflict":
        assert "第2段" in model.calls[4][1]["rejected"]
    assert trace["plot_fulfillment"]["status"] == "reported"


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
    # Round47：引文定位失败会多一次重试（wrong_chapter 走该分支），其余保持原次数。
    expected_calls = 3 if outcome in ("conflict", "wrong_chapter") else 2
    assert "personal" not in report and len(model.calls) == expected_calls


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


@pytest.mark.parametrize("replacement", ["说再想想办法", "要叶岚自掏腰包买药水", "不再答应自掏腰包买药水"])
def test_repair_cannot_change_who_pays(run, replacement):
    _, _, model, handoff, _ = run
    cost = "余舟答应自掏腰包买药水。"
    text = "余舟为没打电话道歉。" + cost
    issues = dict(continuity=dict(paragraph=1, quote="没打电话道歉"))
    model.replies = [dict(edits=[dict(paragraph=1, quote="没打电话道歉",
                                      replacement="余舟说昨夜打过电话。余舟" + replacement + "。")])]
    with pytest.raises(pf.PatchRejected, match="人物选择"):
        pf._candidate(model, handoff, text, issues, 200, None, route=dict(targets=[1]))
    assert model.calls[0][1]["protected"] == {"1": [cost]}


def test_choice_that_is_the_conflict_is_editable():
    text = "余舟答应在午后还书。余舟拒绝让叶岚垫付车费。"
    protected = pf._commitments(pf._body(text), dict(continuity=dict(paragraph=1, quote="午后还书")))
    assert protected == {1: ["余舟拒绝让叶岚垫付车费。"]}
    assert pf._preserved(text, text.replace("午后", "早晨"), protected[1])


@pytest.mark.parametrize("shared,expected", [([2], [1, 2]), ([3], None)])
def test_shared_required_paragraphs_cannot_override_or_escape_body(run, shared, expected):
    _, _, model, handoff, _ = run
    routes = [dict(action=action, consequence="核对船只名称", targets=[1])
              for action in ("提出新的疑问", "检查旧的笔录")]
    model.replies = [dict(routes=routes, targets=shared), dict(order=[2], basis="对照原始记录")]
    result = pf._routes(model, handoff["context"], DRAFT, dict(paragraph=2, quote=LAST), {})
    assert (result[0]["targets"] if result else None) == expected


@pytest.mark.parametrize("recover", [True, False])
def test_comparison_format_retry_and_incomplete_guard(run, recover, monkeypatch):
    db, project, model, handoff, trace = run
    monkeypatch.setattr(settings, "character_memory_enabled", True)
    handoff["context"]["intentions"] = [dict(actor=dict(name="场外人物"))]
    bad = dict(conflict=dict(prior="字"*61, chapter=1, paragraph=1, quote="留下真名", basis="证据太长"))
    model.replies = [audit(), bad, dict(conflict=None) if recover else bad]
    assert review(run) == DRAFT and not model.replies
    report = trace["plot_fulfillment"]
    if recover:
        assert report["status"] == "passed" and "comparison_incomplete" not in report
        assert report["comparison_attempts"] == 2
        return
    assert report["comparison_incomplete"] and report["status"] == "invalid"
    assert report["comparison_attempts"] == 2
    assert report["comparison_error"] == {
        "category": "invalid_response", "exception": "ValidationError",
        "retryable": True, "attempts": 2,
    }
    # Round47 默认降级放行：审校未完成不等于已确认冲突，不丢整章。
    assert pf.enforce(db, project, report, DRAFT, 2, "第2章") is None
    assert report["continuity_unconfirmed"]["category"] == "invalid_response"
    monkeypatch.setattr(settings, "continuity_incomplete_degrade", False)
    with pytest.raises(pf.ComparisonIncomplete) as exc:
        pf.enforce(db, project, report, DRAFT, 2, "第2章")
    assert exc.value.to_dict()["high"] == 0 and exc.value.to_dict()["retryable"]
    assert exc.value.candidate_text == DRAFT
    assert exc.value.to_dict()["comparison_error"]["category"] == "invalid_response"


def test_comparison_timeout_is_classified_without_extra_retry(run, monkeypatch):
    """审校超时要留下分类/次数，供调用方判断是否整章重试；不在审校内部盲重试。"""
    db, project, model, handoff, trace = run
    monkeypatch.setattr(settings, "character_memory_enabled", True)
    prior = "周四晚上，余舟拨通了电话。叶岚接了。"
    db.get(Generation, 1).text = prior
    db.commit()
    handoff["context"].update(
        previous=[(1, prior)], author="余舟为失约道歉",
        intentions=[dict(actor=dict(name="余舟"))],
    )
    model.replies = [audit(), None]
    assert review(run) == DRAFT and not model.replies
    report = trace["plot_fulfillment"]
    assert report["comparison_incomplete"]
    assert report["comparison_attempts"] == 1
    assert report["comparison_error"] == {
        "category": "timeout", "exception": "TimeoutError",
        "retryable": True, "attempts": 1,
    }
    assert len(model.calls) == 2
    assert pf.enforce(db, project, report, DRAFT, 2, "第2章") is None
    assert report["continuity_unconfirmed"]["category"] == "timeout"
    monkeypatch.setattr(settings, "continuity_incomplete_degrade", False)
    with pytest.raises(pf.ComparisonIncomplete) as exc:
        pf.enforce(db, project, report, DRAFT, 2, "第2章")
    payload = exc.value.to_dict()
    assert payload["retryable"] is True
    assert payload["comparison_error"]["category"] == "timeout"
    assert "timeout" in str(exc.value)


def test_comparison_ambiguous_prior_retries_once(run, monkeypatch):
    """prior 定位失败也重试一次（旧实现直接 ValueError → attempts=1 → 丢整章）。"""
    db, project, model, handoff, trace = run
    monkeypatch.setattr(settings, "character_memory_enabled", True)
    handoff["context"]["intentions"] = [dict(actor=dict(name="场外人物"))]
    ambiguous = dict(conflict=dict(
        prior="这句话在前章正文里并不存在", chapter=1, paragraph=1,
        quote="留下真名", basis="定位失败"))
    model.replies = [audit(), ambiguous, dict(conflict=None)]
    assert review(run) == DRAFT and not model.replies
    report = trace["plot_fulfillment"]
    assert not report.get("comparison_incomplete")
    assert report["comparison_attempts"] == 2


def test_comparison_ambiguous_after_retry_degrades(run, monkeypatch):
    """两次都定位失败：分类为 invalid_response、attempts=2，并按默认降级放行。"""
    db, project, model, handoff, trace = run
    monkeypatch.setattr(settings, "character_memory_enabled", True)
    handoff["context"]["intentions"] = [dict(actor=dict(name="场外人物"))]
    ambiguous = dict(conflict=dict(
        prior="这句话在前章正文里并不存在", chapter=1, paragraph=1,
        quote="留下真名", basis="定位失败"))
    model.replies = [audit(), ambiguous, ambiguous]
    assert review(run) == DRAFT and not model.replies
    report = trace["plot_fulfillment"]
    assert report["comparison_incomplete"]
    assert report["comparison_attempts"] == 2
    assert report["comparison_error"]["category"] == "invalid_response"
    assert pf.enforce(db, project, report, DRAFT, 2, "第2章") is None
    assert report["continuity_unconfirmed"]


def test_comparison_error_classification_http():
    from urllib.error import HTTPError

    info = pf._comparison_error_info(
        HTTPError("http://example.invalid", 429, "Too Many Requests", {}, None),
        attempts=2,
    )
    assert info == {
        "category": "rate_limit", "exception": "HTTPError",
        "retryable": True, "attempts": 2, "http_status": 429,
    }


@pytest.mark.parametrize("case", [
    "accept", "retry", "stale", "changed", "disputed", "invalid_order", "no_route", "timeout",
    "block", "report", "keep", "disabled", "reaudit_timeout", "missing_link",
])
def test_conflict_recovery_and_commit_boundary(run, case, monkeypatch):
    from app.generation import engine

    db, project, model, handoff, trace = run
    monkeypatch.setattr(settings, "character_memory_enabled", True)
    if case in ("block", "report"):
        monkeypatch.setattr(settings, "continuity_guard_mode", case)
    if case == "disabled":
        monkeypatch.setattr(settings, "continuity_guard_enabled", False)
    prior = "昨夜方陶打通了电话。"
    db.get(Generation, 1).text = prior
    db.commit()
    handoff["context"].update(previous=[(1, prior)], author="原样保留" if case == "keep" else "到店说明进展",
                              intentions=[dict(actor=dict(name="方陶"))])
    draft = "方陶说昨夜没打电话。\n方陶为失约道歉。"
    fixed = "方陶说昨夜已打电话。\n方陶说明了进展。"
    def judge(text):
        check = dict(paragraph=1, quote=text.splitlines()[0], basis="逐句核实动作", ok=True)
        return dict({axis: check for axis in pf.AXES},
                    actors=[dict(name="方陶", choice=check, knowledge=check)])

    conflict = dict(chapter=1, prior="方陶打通了电话", paragraph=1, quote="昨夜没打电话", basis="当晚已经通话")
    model.replies = [judge(draft), dict(conflict=conflict), dict(basis="已经打通电话", incompatible=True)]
    if case not in ("block", "report", "keep", "disabled"):
        routes = [dict(action="确认昨晚通话", consequence="改为说明进展", targets=[1, 2]),
                  dict(action="提到昨夜电话", consequence="补充通话内容", targets=[1, 2])]
        order = {"no_route": [], "invalid_order": [2, 2], "disputed": [2], "missing_link": [2]}.get(case, [2, 1])
        model.replies += [dict(routes=routes), None if case == "timeout" else dict(basis="保留到店动机", order=order)]
        if case not in ("timeout", "invalid_order", "no_route"):
            if case == "retry":
                model.replies.append(dict(edits=[]))
            if case == "missing_link":
                model.replies.append(dict(edits=[dict(paragraph=1, quote="昨夜没打电话",
                                                       replacement=fixed.splitlines()[0])]))
            model.replies += [dict(edits=[dict(paragraph=i, quote=old, replacement=new)
                                         for i, (old, new) in enumerate(zip(draft.splitlines(), fixed.splitlines()), 1)]),
                              dict(checks=[dict(paragraph=i, quote=line, basis="因果连贯成立", ok=True)
                                           for i, line in enumerate(fixed.splitlines(), 1)]), judge(fixed)]
            if case == "disputed":
                model.replies += [dict(conflict=dict(conflict, quote="昨夜已打电话")),
                                  dict(basis="无法确定时段", incompatible=False)]
            else:
                model.replies.append(dict(conflict=None))
    result = review(run, draft)
    assert not model.replies
    report = trace["plot_fulfillment"]
    success = case in ("accept", "retry", "stale", "changed", "reaudit_timeout", "missing_link")
    assert result == (fixed if success else draft)
    if success:
        assert report["recovery"]["selected"] == (1 if case == "retry" else 2)
        assert report["paragraphs"] == [1, 2]
        assert model.calls[5][1]["route"] == routes[1]
        assert model.calls[5][1]["targets"] == [1, 2]
        if case == "missing_link":
            assert report["attempts"] == 2 and "targets" in model.calls[6][1]["rejected"]
        assert "昨夜" not in json.dumps(report, ensure_ascii=False)
    if case == "stale":
        db.get(Generation, 1).text += "前章变动。"
        db.commit()
    if case in ("changed", "reaudit_timeout"):
        result += "稿件变动。"
    if case == "reaudit_timeout":
        model.replies = [None]
        assert finish(run, result) == MISSING_L1
    quality = {}
    pf.attach(quality, trace, result, [])
    if case in ("accept", "retry", "report", "disabled", "missing_link"):
        pf.enforce(db, project, quality["plot_fulfillment"], result, 2, "第2章")
        return
    with pytest.raises(pf.ContinuityBlocked) as exc:
        engine._commit_segment(db, project, result, "不能进入摘要链", quality=quality, chapter_range="第2章")
    assert exc.value.to_dict()["conflicts"][0]["canon"] == "第1章"
    assert exc.value.candidate_text == result
    if case == "block":
        with pytest.raises(pf.ContinuityBlocked) as direct:
            pf.enforce(db, project, quality["plot_fulfillment"], result, 2, "第2章")
        assert direct.value.candidate_text == result
        assert direct.value.diagnostics["plot_fulfillment"]["recovery"]
        detail = direct.value.diagnostics["continuity_detail"]
        assert detail["current_quote"] == "昨夜没打电话"
        assert detail["prior_quote"] == "方陶打通了电话"
    assert db.query(Generation).count() == 1 and not project.summary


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
