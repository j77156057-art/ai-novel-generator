from copy import deepcopy
from dataclasses import replace
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.generation import chapter_evidence as proof, engine, story_plan
from app.models import AssistantMessage, Generation, Project
from app.routers.generation import _to_generation_out
from test_story_plan import PLAN


ORIGINAL = "林秋把钥匙递过去，没等老周接稳又拿了回来。\r\n\r\n木窗上留着两枚错开的湿印。墙上的挂钟慢了半拍。"
FIXED = "林秋把钥匙塞进老周手里，等他扣紧了才松手。\r\n\r\n木窗上留着两枚错开的湿印。墙上的挂钟慢了半拍。"


@pytest.fixture
def scene(monkeypatch):
    monkeypatch.setattr(proof.settings, "plan_progress_enabled", True)
    monkeypatch.setattr(proof.settings, "continuity_guard_enabled", True)
    monkeypatch.setattr(proof.settings, "continuity_guard_mode", "rewrite")
    sql = create_engine("sqlite://")
    Base.metadata.create_all(sql)
    with Session(sql) as db:
        project = Project(id=1, title="邮局")
        plan = deepcopy(PLAN)
        plan["threads"][0]["echo_points"] = [
            dict(chapter=3, escalation="发现木窗盖过两次印", cost="把钥匙交给老周"),
            dict(chapter=5, escalation="索回回执", reader_knows="第五章才得知蓝柜失窃"),
        ]
        plan["threads"][0]["escalation"] = "发现木窗盖过两次印"
        active = AssistantMessage(project_id=1, kind="story_active", role="assistant",
                                  text="总纲", payload={"turn": 17, "plan": plan})
        db.add_all([project, active])
        db.commit()
        yield db, project, active
    sql.dispose()


class Script:
    def __init__(self, *, fail=None):
        self.calls = []
        self.fail = fail

    def summarize(self, text):
        assert text == FIXED
        return "老周拿到了钥匙。"

    def chat(self, system, user):
        user = user.split("\n\n——", 1)[0]
        stage = next(name for name in ("AUDIT", "READER", "KNOWLEDGE", "DISCLOSURE", "EDIT", "COMPARE")
                     if system.startswith(getattr(proof, name)))
        data = json.loads(user)
        self.calls.append((stage, data))
        if stage in {"AUDIT", "READER", "DISCLOSURE"}:
            assert "original" not in data and "missing" not in data
            edited = data["body"][0]["text"] == FIXED.splitlines()[0]
            if self.fail == "concurrent":
                self.advance_plan()
            if self.fail == "incomplete":
                return '{"checks":[]}'
            rows = []
            for item in data["plan"]:
                kind = item["kind"]
                state = "met" if edited or kind != "cost" else "missing"
                if self.fail == f"missing_{kind}" and not edited:
                    state = "missing"
                if self.fail == "regression" and edited and item["kind"] == "guard":
                    state = "violated"
                if self.fail == "guard" and not edited and item["kind"] == "guard":
                    state = "violated"
                paragraph = 1 if kind in {"cost", "chapter_goal"} else 2
                quote = (("钥匙塞进老周手里" if edited else "又拿了回来") if paragraph == 1
                         else "两枚错开的湿印")
                if self.fail == "invalid_quote":
                    quote = "这是另一章的引文"
                rows.append(dict(id=item["id"], state=state, reason="对应正文条件核验",
                                 sources=[dict(paragraph=paragraph, quote=quote)],
                                 **({"basis": "not_used" if state == "met" else "unsupported",
                                    "history_sources": []} if kind == "character" else {})))
            return proof._json(dict(checks=rows))
        if stage == "EDIT":
            assert "第五章才得知" not in user and "老周替父寄信" not in user
            return proof._json(dict(edits=[dict(
                paragraph=2 if self.fail == "scope" else 1, replacement=FIXED.splitlines()[0])]))
        assert data["changed"] == [1]
        assert data["before"][1] == data["after"][1]
        return proof._json(dict(ok=self.fail != "preservation", reason="核对原场景和局部改动"))


class Replanner:
    def variant(self, **_kwargs):
        return self

    def chat(self, system, user, **_kwargs):
        assert system == proof.replanning.SYSTEM
        data = json.loads(user)
        assert data["blocked"][0]["goal"].startswith("林秋必须把钥匙实际交给老周")
        assert data["blocked"][0]["chapter_context"] == ORIGINAL
        return json.dumps({"decisions": [{
            "id": 1, "recommend": "bridge", "why": "先解决交接条件，再推进调查",
            "revise": {"action": "回修第三章，让交接实际完成", "cost": "保留已写场景", "tactic": "relationship"},
            "bridge": {"action": "第四章先让两人约定交接地点并承担暴露风险", "cost": "调查延后", "tactic": "deadline"},
            "keep": {"action": "保留未交接状态并让老周独自调查", "cost": "关系出现裂痕", "tactic": "relationship"},
        }]}, ensure_ascii=False)


def test_missing_goal_replan_is_agent_proposed_author_approved_and_version_bound(scene, monkeypatch):
    db, project, _active = scene
    project.outline = ["", "", "林秋必须把钥匙实际交给老周，说明两人要一起查明寄信人的身份。"]
    db.flush()
    contract = proof.snapshot(db, project.id, "第3章")
    report = proof.review(
        db, project, Script(fail="missing_chapter_goal"), contract, "第3章", 1,
        ORIGINAL, "旧摘要", allow_repair=False,
    )[2]
    assert report["status"] == "review"
    proposal = proof.propose_replanning(Replanner(), report, ORIGINAL)
    assert proposal and proposal["status"] == "ready"
    assert proposal["choice"] == "auto" and proposal["decision"]["recommend"] == "bridge"

    gen = Generation(project_id=project.id, segment_no=1, chapter_range="第3章", text=ORIGINAL,
                     quality_json=json.dumps({"repetition": {"verdict": "ok"},
                                              "chapter_evidence": {**report, "replanning": proposal}},
                                             ensure_ascii=False))
    db.add(gen)
    db.flush()
    public = proof.public_report(gen, json.loads(gen.quality_json)["chapter_evidence"])
    shown = public["replanning"]["proposal"]
    assert shown["choice"] == "auto" and shown["revision"] == proposal["revision"]

    from app.agents import workflow
    from app.agents.action_proposals import apply_action_proposal, build_action_proposal
    from app.agents.registry import get_tool_registry
    monkeypatch.setattr(workflow, "evaluate", lambda *_args, **_kwargs: {"current_step": "review_body"})
    agent = get_tool_registry()
    observed = agent.invoke("read_generation_segments", db, project.id, segment_no=1)
    assert observed["segments"][0]["quality"]["chapter_evidence"]["replanning"]["proposal"]["revision"] == shown["revision"]
    staged = agent.invoke(
        "propose_action", db, project.id,
        kind="choose_chapter_replan", title="采用过渡方案",
        generation_id=gen.id, revision=shown["revision"], choice="bridge",
        detail={"reason": "作者明确选择先解决交接条件，再继续调查"},
    )
    assert staged["ok"] is True, staged
    card = staged["pending_action"]
    assert card["body"]["action_body"]["choice"] == "bridge"
    assert card["body"]["action_method"] == "PUT"
    assert card["body"]["action_endpoint"].endswith(f"/{gen.id}/chapter-replan-choice")
    # Agent staging creates a chat confirmation card only. No business choice is written yet.
    assert json.loads(gen.quality_json)["chapter_evidence"]["replanning"]["choice"] == "auto"
    action = card["body"]
    row = build_action_proposal(
        db, project, kind=action["kind"], title=action["title"], detail=action["detail"],
        endpoint=action["action_endpoint"], method=action["action_method"],
        body=action["action_body"], params=action["params"], risk_level=action["risk_level"],
    )
    assert row.status == "pending"
    row.status = "approved"
    db.commit()
    result = apply_action_proposal(db, row, actor="test:author-approved")
    selected = result["replanning"]["proposal"]
    assert selected["choice"] == "bridge"
    assert result["outline_revision"]["choice"] == "bridge"
    assert project.outline[3].startswith("第4章") or "章节重规划" in project.outline[3]
    active_payload = db.get(AssistantMessage, _active.id).payload
    assert active_payload["local_replans"][0]["parent_plan_id"]
    chapter_diff = active_payload["local_replans"][0]["canonical_change"]["counts"]["chapter"]
    assert chapter_diff["added"] + chapter_diff["changed"] == 1
    hint = proof.next_hint(db, project, 4, 2)
    assert "作者选择的处理方向为「bridge」" in hint
    assert "先让两人约定交接地点并承担暴露风险" in hint
    assert "不得宣称上一章目标已经完成" in hint
    assert "本章必须让具体行动和可观察代价实际发生" in hint
    assert "改变行动主导者或行动方式" in hint
    assert "每个已确认信息只解释一次" in hint
    assert "写前核对上一章关键物件的持有人、位置和用途" in hint
    assert "不能默认角色已取回、移动或使用正文未交代的物件" in hint
    assert "人物关系变化必须有本章可观察的因果依据" in hint
    assert "合作完成一件事不等于关系已经改善" in hint
    assert "保留原有疑虑、边界或矛盾" in hint

    gen.text += " 版本变化。"
    db.commit()
    assert proof.next_hint(db, project, 4, 2) == ""


@pytest.mark.parametrize("accepted", [True, False])
def test_revise_choice_reuses_writer_audit_and_rolls_back_failed_candidate(scene, monkeypatch, accepted):
    db, project, _active = scene
    project.outline = ["", "", "林秋必须把钥匙实际交给老周，说明两人要一起查明寄信人的身份。"]
    db.flush()
    contract = proof.snapshot(db, project.id, "第3章")
    report = proof.review(
        db, project, Script(fail="missing_chapter_goal"), contract, "第3章", 1,
        ORIGINAL, "旧摘要", allow_repair=False,
    )[2]
    repl = proof.propose_replanning(Replanner(), report, ORIGINAL)
    from app.agents import action_proposals
    from types import SimpleNamespace

    gen = Generation(project_id=project.id, segment_no=1, chapter_range="第3章", text=ORIGINAL,
                     summary={"short": "原摘要"},
                     quality_json=json.dumps({"repetition": {"verdict": "ok"},
                                              "chapter_evidence": {**report, "replanning": repl}},
                                             ensure_ascii=False))
    db.add(gen)
    db.flush()
    proof.set_replanning_choice(gen, "revise", repl["revision"])
    assert json.loads(gen.quality_json)["chapter_evidence"]["replanning"]["choice"] == "revise"

    calls = []
    candidate = "林秋把钥匙递过去，老周接稳后收进外套。\n\n木窗上留着两枚错开的湿印。墙上的挂钟慢了半拍。"
    goal = {"id": "CH3-goal", "kind": "chapter_goal", "thread": "本章目标", "goal": project.outline[2],
            "state": "met" if accepted else "missing", "reason": "核对交接动作",
            "sources": [{"paragraph": 1, "start": 0, "end": len("林秋把钥匙递过去"),
                         "quote": "林秋把钥匙递过去"}]}

    def rewrite(body, _db, *, hold_lease):
        calls.append((body, hold_lease))
        return {"snapshot_id": 42, "segment": {"id": gen.id, "quality": {
            "chapter_evidence": {"status": "repaired" if accepted else "review",
                                 "version": proof._version(candidate if accepted else ORIGINAL),
                                 "items": [goal]},
        }}}

    import app.routers.assistant_generation as assistant_generation
    monkeypatch.setattr(assistant_generation, "_invoke_generation_impl", rewrite)
    rolled = []
    monkeypatch.setattr("app.agents.dialog.rollback.rollback_snapshot",
                        lambda *_a, **kw: rolled.append(kw) or {"operation": "rollback"})
    action = SimpleNamespace(body_json={"generation_id": gen.id, "target_id": 1,
                                        "revision": repl["revision"], "choice": "revise"})
    if accepted:
        result = action_proposals._exec_choose_chapter_replan(db, project, action)
        assert result["rewritten"] is True
        assert result["chapter_evidence"]["status"] == "repaired"
        assert not rolled
    else:
        with pytest.raises(action_proposals.ActionProposalError, match="已按快照恢复原稿"):
            action_proposals._exec_choose_chapter_replan(db, project, action)
        assert len(rolled) == 1 and rolled[0]["mode"] == "text_only"
    assert len(calls) == 1 and calls[0][1] is True
    assert calls[0][0].action == "regenerate_segment" and calls[0][0].segment_no == gen.segment_no
    assert "当前章节目标与伏笔证据审校" in calls[0][0].instruction


def test_contract_uses_confirmed_chapter_only_including_legacy_and_resolution(scene):
    db, project, active = scene
    contract = proof.snapshot(db, project.id, "第3章")
    assert [row["kind"] for row in contract.checks] == ["echo", "cost", "guard"]
    assert "蓝柜失窃" in contract.checks[-1]["later_knowledge"][0]["reader"]
    assert proof.snapshot(db, project.id, "第3–5章") is None
    assert proof.snapshot(db, project.id, "第4章") is None
    assert [row["kind"] for row in proof.snapshot(db, project.id, "第6章").checks] == [
        "payoff", "chapter_goal",
    ]
    assert [row["kind"] for row in proof.compile_contract((1, story_plan.Plan.model_validate(PLAN)),
                                                          "第3章").checks] == ["echo", "guard"]


def test_snapshot_adds_the_current_chapter_outline_as_an_evidence_goal(scene):
    db, project, _active = scene
    project.outline = ["", "", "林秋必须把钥匙实际交给老周，说明两人要一起查明寄信人的身份。"]
    db.flush()
    contract = proof.snapshot(db, project.id, "第3章")
    goal = next(item for item in contract.checks if item["kind"] == "chapter_goal")
    assert goal["plan"] == project.outline[2]
    assert goal["thread"] == "本章目标"
    assert contract.version == proof.snapshot(db, project.id, "第3章").version


def test_missing_chapter_goal_uses_scoped_repair_then_rechecks_final_text(scene, monkeypatch):
    db, project, _active = scene
    project.outline = ["", "", "林秋必须把钥匙实际交给老周，说明两人要一起查明寄信人的身份。"]
    db.flush()
    contract = proof.snapshot(db, project.id, "第3章")
    assert any(item["kind"] == "chapter_goal" for item in contract.checks)
    model = Script(fail="missing_chapter_goal")
    monkeypatch.setattr(engine, "_run_continuity_check", lambda *a, **k: None)
    text, summary, report = engine._chapter_evidence_review(
        db, project, model, ORIGINAL, "旧摘要", contract=contract, label="第3章", segment_no=1,
        max_chars=200, gate_limits_meta={},
    )
    assert (text, summary) == (FIXED, "老周拿到了钥匙。")
    goal = next(row for row in report["items"] if row["kind"] == "chapter_goal")
    assert report["status"] == "repaired"
    assert goal["state"] == "met"
    assert report["paragraphs"] == [1]
    assert [stage for stage, _ in model.calls] == [
        "AUDIT", "DISCLOSURE", "EDIT", "AUDIT", "DISCLOSURE", "COMPARE",
    ]


def test_reader_confirmation_and_future_disclosure_use_separate_evidence_calls(scene):
    db, project, _ = scene
    contract = proof.snapshot(db, project.id, "第3章")
    reader_goal = dict(id="T1-reader", kind="reader", plan="读者必须看见两枚错开的湿印", thread="谁寄的信")
    contract = replace(contract, checks=(*contract.checks, reader_goal))
    prompts = []

    class Isolated:
        def chat(self, system, user):
            data = json.loads(user)
            kinds = {p["kind"] for p in data["plan"]}
            prompts.append(kinds)
            if kinds == {"reader"}:
                assert system.startswith(proof.READER) and "老周替父寄信" not in user
            if kinds == {"character"}:
                assert system.startswith(proof.KNOWLEDGE)
            if kinds == {"guard"}:
                assert system.startswith(proof.DISCLOSURE) and "老周替父寄信" in user
            return proof._json(dict(checks=[
                dict(id=item["id"], state="met", reason="正文中可以找到这项证据",
                     sources=[{"paragraph": 2, "quote": "两枚错开的湿印"}])
                for item in data["plan"]
            ]))

    items, error = proof.audit(Isolated(), contract, FIXED)
    assert error is None and len(items) == 4
    assert prompts == [{"echo", "cost"}, {"reader"}, {"guard"}]


def test_character_knowledge_audit_receives_previous_current_and_future_boundaries(scene):
    db, project, active = scene
    plan = deepcopy(active.payload["plan"])
    plan["threads"][0]["echo_points"] = [
        dict(chapter=2, escalation="收到旧票根", character_knows="林秋知道父亲曾寄过一封信"),
        dict(chapter=3, escalation="发现侧窗新印", reader_knows="读者可以怀疑侧窗有人改印",
             character_knows="林秋只知道侧窗有新印，不知道操作者身份"),
        dict(chapter=5, escalation="打开柜门", character_knows="林秋从登记本取得密码 0427"),
    ]
    plan["threads"][0]["echo"] = 2
    plan["threads"][0]["escalation"] = "收到旧票根"
    plan = story_plan.Plan.model_validate(plan)
    contract = proof.compile_contract((17, plan), "第3章")
    item = next(row for row in contract.checks if row["kind"] == "character")
    assert item["knowledge"] == {
        "allowed_before": [{"chapter": 2, "reader": "", "character": "林秋知道父亲曾寄过一封信"}],
        "current_limit": "林秋只知道侧窗有新印，不知道操作者身份",
        "next_change": {"chapter": 5, "reader": "", "character": "林秋从登记本取得密码 0427"},
        "full_reveal_due": 6,
    }
    observed = []

    class KnowledgeReview:
        def chat(self, system, user):
            data = json.loads(user)
            kinds = {row["kind"] for row in data["plan"]}
            if kinds == {"character"}:
                assert system.startswith(proof.KNOWLEDGE)
                observed.append(data["plan"][0]["knowledge"])
                state, reason = "violated", "人物输入了尚未取得的密码"
                quote = "密码 0427"
                paragraph = 1
            elif kinds == {"reader"}:
                state, reason, quote, paragraph = "met", "原件上可观察到侧窗新印", "两枚错开的湿印", 2
            elif kinds == {"guard"}:
                state, reason, quote, paragraph = "met", "尚未出现完整回收", "两枚错开的湿印", 2
            else:
                state, reason, quote, paragraph = "met", "当前回响已经写出", "两枚错开的湿印", 2
            return proof._json(dict(checks=[dict(
                id=row["id"], state=state, reason=reason,
                sources=[dict(paragraph=paragraph, quote=quote)],
                **({"basis": "unsupported", "history_sources": []} if "character" in kinds else {}),
            ) for row in data["plan"]]))

    draft = "她转出密码 0427，柜门弹开。\n\n木窗上留着两枚错开的湿印。"
    items, error = proof.audit(KnowledgeReview(), contract, draft)
    assert error is None
    character = next(row for row in items if row["kind"] == "character")
    assert character["state"] == "violated"
    assert observed == [item["knowledge"]]


def test_prior_character_knowledge_requires_a_versioned_single_chapter_quote(scene):
    db, project, active = scene
    plan = deepcopy(active.payload["plan"])
    plan["threads"][0]["echo_points"] = [
        dict(chapter=2, escalation="收到旧票根", character_knows="林秋知道父亲寄过一封信"),
        dict(chapter=3, escalation="发现侧窗新印", character_knows="林秋知道父亲寄过一封信"),
    ]
    plan["threads"][0]["echo"] = plan["threads"][0]["echo_points"][0]["chapter"]
    plan["threads"][0]["escalation"] = plan["threads"][0]["echo_points"][0]["escalation"]
    active.payload = {**active.payload, "plan": plan}
    db.flush()
    active_plan = proof.plan_progress.active_plan(db, project.id)
    contract = proof.compile_contract(active_plan, "第3章")
    prior_text = "陈绣把父亲留下的寄信票根交给林秋，指着收件人的名字让她看。"
    start = prior_text.index("把父亲留下")
    prior_contract = proof.compile_contract(active_plan, "第2章")
    prior_report = {
        "status": "passed", "plan_version": prior_contract.version,
        "version": proof._version(prior_text),
        "items": [{"kind": "character", "thread": "谁寄的信", "state": "met",
                   "basis": "acquired_here", "history_sources": [],
                   "sources": [{"paragraph": 1, "start": start, "end": start + len("把父亲留下的寄信票根交给林秋，指着收件人的名字让她看"),
                                "quote": "把父亲留下的寄信票根交给林秋，指着收件人的名字让她看"}]}],
    }
    prior = Generation(project_id=project.id, segment_no=2, chapter_range="第2章", text=prior_text,
                       quality_json=json.dumps({"chapter_evidence": prior_report}, ensure_ascii=False))
    current = Generation(project_id=project.id, segment_no=3, chapter_range="第3章", text=FIXED,
                         quality_json="{}")
    db.add_all([prior, current])
    db.flush()

    history, version = proof._knowledge_history(db, project.id, contract, current.segment_no)
    entry = history[("谁寄的信", 2)]
    assert entry["state"] == "met"
    assert entry["basis"] == "acquired_here"
    assert entry["sources"] == [{
        "quote": "把父亲留下的寄信票根交给林秋，指着收件人的名字让她看",
        "text": "把父亲留下的寄信票根交给林秋，指着收件人的名字让她看",
    }]
    enriched = proof._with_knowledge_history(contract, history)
    character = next(row for row in enriched.checks if row["kind"] == "character")
    assert character["knowledge"]["prior_sources"] == [entry]
    assert version == proof._knowledge_history(db, project.id, contract, current.segment_no)[1]

    current_evidence = {
        "status": "passed", "chapter": 3, "plan_version": contract.version,
        "version": proof._version(current.text), "knowledge_version": version,
        "items": [{"id": item["id"], "kind": item["kind"], "thread": item["thread"], "state": "met",
                   "reason": "正文证据符合本章边界",
                   "sources": [{"paragraph": 2, "start": FIXED.index("两枚错开的湿印"),
                                "end": FIXED.index("两枚错开的湿印") + len("两枚错开的湿印"),
                                "quote": "两枚错开的湿印"}]}
                  for item in contract.checks],
    }
    assert proof.public_report(current, current_evidence) is current_evidence

    prior.text = prior.text + "林秋从没拆过那封信。"
    changed, changed_version = proof._knowledge_history(db, project.id, contract, current.segment_no)
    assert changed_version != version
    assert changed[("谁寄的信", 2)]["state"] == "unverified"
    assert changed[("谁寄的信", 2)]["sources"] == []
    assert proof.public_report(current, current_evidence) == {"status": "stale"}

    duplicate = Generation(project_id=project.id, segment_no=4, chapter_range="第1–3章", text=prior_text,
                           quality_json="{}")
    db.add(duplicate)
    db.flush()
    ambiguous, ambiguous_version = proof._knowledge_history(db, project.id, contract, current.segment_no)
    assert ambiguous[("谁寄的信", 2)]["state"] == "ambiguous"
    assert ambiguous[("谁寄的信", 2)]["sources"] == []
    assert ambiguous_version != changed_version

    db.delete(duplicate)
    db.flush()
    prior.quality_json = json.dumps({"chapter_evidence": {
        **prior_report, "items": [{k: v for k, v in prior_report["items"][0].items()
                                    if k not in {"basis", "history_sources"}}],
    }}, ensure_ascii=False)
    db.flush()
    legacy, _ = proof._knowledge_history(db, project.id, contract, current.segment_no)
    assert legacy[("谁寄的信", 2)]["state"] == "unverified"
    assert legacy[("谁寄的信", 2)]["sources"] == []

    character_check = next(row for row in contract.checks if row["kind"] == "character")
    history_check = proof._with_knowledge_history(
        proof.Contract(contract.chapter, contract.version, (character_check,)), history,
    )
    quoted_source = entry["sources"][0]["quote"]

    class HistoryAudit:
        def __init__(self, wrong_quote=False):
            self.calls = 0
            self.wrong_quote = wrong_quote

        def chat(self, system, user):
            self.calls += 1
            data = json.loads(user)
            check = data["plan"][0]
            quote = "无效的另一段引文" if self.wrong_quote else quoted_source
            return proof._json({"checks": [{
                "id": check["id"], "state": "met", "reason": "沿用前章有效获知事件",
                "sources": [{"paragraph": 1, "quote": "林秋把它记在票根背面"}],
                "basis": "verified_prior", "history_sources": [{"chapter": 2, "quote": quote}],
            }]})

    valid_model = HistoryAudit()
    knowledge_items, knowledge_error = proof.audit(
        valid_model, history_check, "林秋把它记在票根背面。",
    )
    assert knowledge_error is None
    assert knowledge_items[0]["basis"] == "verified_prior"
    assert knowledge_items[0]["history_sources"] == [{"chapter": 2, "quote": quoted_source}]

    invalid_model = HistoryAudit(wrong_quote=True)
    knowledge_items, knowledge_error = proof.audit(
        invalid_model, history_check, "林秋把它记在票根背面。",
    )
    assert knowledge_items is None and knowledge_error in {"invalid_model_structure", "model_request_failed"}
    assert invalid_model.calls == 2


def test_repairs_one_paragraph_and_reattaches_evidence_to_final_version(scene, monkeypatch):
    db, project, active = scene
    contract = proof.snapshot(db, project.id, "第3章")
    model = Script()
    monkeypatch.setattr(engine, "_run_continuity_check", lambda *a, **k: None)
    text, summary, report = engine._chapter_evidence_review(
        db, project, model, ORIGINAL, "旧摘要", contract=contract, label="第3章", segment_no=1,
        max_chars=200, gate_limits_meta={},
    )
    assert (text, summary) == (FIXED, "老周拿到了钥匙。")
    assert report["status"] == "repaired" and report["paragraphs"] == [1]
    assert [stage for stage, _ in model.calls] == ["AUDIT", "DISCLOSURE", "EDIT", "AUDIT", "DISCLOSURE", "COMPARE"]
    for row in report["items"]:
        for source in row["sources"]:
            assert text[source["start"]:source["end"]] == source["quote"]
    row = Generation(project_id=1, segment_no=1, chapter_range="第3章", text=text,
                     quality_json=json.dumps({"repetition": {"verdict": "ok"},
                                              "chapter_evidence": report}, ensure_ascii=False))
    db.add(row)
    db.commit()
    assert _to_generation_out(row)["quality"]["chapter_evidence"]["status"] == "repaired"
    row.text += "她没再等。"
    assert _to_generation_out(row)["quality"]["chapter_evidence"] == {"status": "stale"}
    row.text = text
    active.payload = dict(active.payload, turn=18)
    db.flush()
    assert _to_generation_out(row)["quality"]["chapter_evidence"] == {"status": "stale"}


@pytest.mark.parametrize("fail,status,expected_calls", [
    ("invalid_quote", "unavailable", 2), ("incomplete", "unavailable", 2),
    ("scope", "review", 3), ("regression", "review", 5), ("guard", "review", 2),
    ("preservation", "review", 6), ("concurrent", "stale", 2),
])
def test_keeps_original_when_review_or_repair_is_unsafe(scene, fail, status, expected_calls):
    db, project, active = scene
    contract = proof.snapshot(db, project.id, "第3章")
    model = Script(fail=fail)

    def advance():
        active.payload = dict(active.payload, turn=18)
        db.flush()

    model.advance_plan = advance
    text, summary, report = proof.review(db, project, model, contract, "第3章", 1, ORIGINAL, "旧摘要")
    assert (text, summary, report["status"]) == (ORIGINAL, "旧摘要", status)
    assert len(model.calls) == expected_calls


@pytest.mark.parametrize("kind", ["clue", "echo", "reader"])
def test_missing_evidence_preserves_original_even_if_an_action_could_be_fixed(scene, kind):
    db, project, active = scene
    plan = deepcopy(active.payload["plan"])
    if kind == "clue":
        label = "第1章"
    else:
        label = "第3章"
        plan["threads"][0]["echo_points"][0]["reader_knows"] = "观察湿印"
    active.payload = {**active.payload, "plan": plan}
    db.flush()
    contract = proof.snapshot(db, project.id, label)
    model = Script(fail=f"missing_{kind}")
    text, summary, report = proof.review(db, project, model, contract, label, 1, ORIGINAL, "旧摘要")
    assert (text, summary, report["status"], report["repair"]) == (
        ORIGINAL, "旧摘要", "review", "evidence_review",
    )
    assert {item["kind"] for item in report["items"] if item["state"] == "missing"} == (
        {kind} if kind == "clue" else {kind, "cost"}
    )
    assert {stage for stage, _ in model.calls} <= {"AUDIT", "READER", "DISCLOSURE"}


def test_multiple_rows_in_same_chapter_do_not_turn_partial_draft_into_a_missing_clue(scene):
    db, project, _ = scene
    db.add(Generation(project_id=1, segment_no=1, chapter_range="第2–3章", text="另一段已经发生的事。"))
    db.commit()
    contract = proof.snapshot(db, project.id, "第3章")
    model = Script()
    text, _, report = proof.review(db, project, model, contract, "第3章", 2, ORIGINAL, "旧摘要")
    assert text == ORIGINAL and report["status"] == "ambiguous"
    assert model.calls == []


def test_cross_chapter_continuity_review_requires_exact_evidence_and_stales_with_prior_text(scene):
    db, project, _active = scene
    prior_text = "老周把钥匙放进柜台抽屉，又把绳子系在旧渠的凸砖上。"
    prior = Generation(project_id=project.id, segment_no=1, chapter_range="第2章",
                       text=prior_text, quality_json="{}")
    db.add(prior)
    db.flush()
    contract = proof.snapshot(db, project.id, "第3章")

    class ContinuityScript(Script):
        def chat(self, system, user):
            data = json.loads(user.split("\n\n——", 1)[0])
            if system.startswith(proof.CONTINUITY):
                assert data["prior_chapter"] == 2 and data["chapter"] == 3
                return proof._json({"checks": [{
                    "kind": "object_state", "severity": "medium",
                    "reason": "钥匙从抽屉出现到被林秋拿起之间没有交代取出动作",
                    "prior_sources": [{"paragraph": 1, "quote": "钥匙放进柜台抽屉"}],
                    "sources": [{"paragraph": 1, "quote": "林秋把钥匙递过去"}],
                }]})
            return super().chat(system, user)

    model = ContinuityScript()
    text, summary, report = proof.review(
        db, project, model, contract, "第3章", 2, ORIGINAL, "旧摘要", allow_repair=False,
    )
    continuity = report["continuity_review"]
    assert text == ORIGINAL and summary == "旧摘要"
    assert report["status"] == "review"
    assert continuity["status"] == "review" and continuity["prior_scope"] == "full"
    assert continuity["checks"][0]["prior_sources"] == [
        {"paragraph": 1, "quote": "钥匙放进柜台抽屉"},
    ]
    assert continuity["checks"][0]["sources"] == [
        {"paragraph": 1, "quote": "林秋把钥匙递过去"},
    ]

    row = Generation(project_id=project.id, segment_no=2, chapter_range="第3章", text=text,
                     quality_json=json.dumps({"chapter_evidence": report}, ensure_ascii=False))
    db.add(row)
    db.flush()
    assert proof.public_report(row, report)["continuity_review"]["status"] == "review"
    prior.text += " 老周随后亲手把钥匙递给林秋。"
    db.flush()
    assert proof.public_report(row, report) == {"status": "stale"}


def test_cross_chapter_continuity_review_discards_fabricated_quotes():
    class FabricatedQuote:
        def chat(self, system, user):
            assert system.startswith(proof.CONTINUITY)
            return proof._json({"checks": [{
                "kind": "space", "severity": "high", "reason": "出口位置前后冲突",
                "prior_sources": [{"paragraph": 1, "quote": "并不存在的出口证据"}],
                "sources": [{"paragraph": 1, "quote": "她推开了门"}],
            }]})

    result, error = proof.continuity_audit(
        FabricatedQuote(), "旧渠只有一条出口。", "她推开了门。", 2, 3,
    )
    assert error is None
    assert result["status"] == "unavailable" and result["checks"] == []


@pytest.mark.parametrize("flow", ["synchronous", "stream", "regenerate"])
def test_full_chapter_writer_calls_the_evidence_gate_before_saving(scene, monkeypatch, flow):
    db, project, _ = scene
    monkeypatch.setattr(engine.settings, "plot_design_enabled", False)
    monkeypatch.setattr(engine.settings, "literary_editor_enabled", False)
    monkeypatch.setattr("app.web_search.service.writer_research", lambda *a, **k: {})
    monkeypatch.setattr("app.materials.hook.collect", lambda *a, **k: [])

    class ReachedFinalReview(Exception):
        pass

    class Writer:
        def chat(self, *args, **kwargs):
            return ORIGINAL

        def stream_chat(self, *args, **kwargs):
            yield ORIGINAL

        def summarize(self, text):
            return "林秋仍拿着钥匙。"

    def reached(db, p, provider, contract, label, segment, text, summary, **kwargs):
        assert p is project and segment == 1 and contract.chapter == 3
        assert label == "第3章" and "林秋" in text and "钥匙" in text
        row = db.scalar(engine.select(Generation).where(Generation.project_id == p.id))
        if flow == "regenerate":
            assert row.text == "窗户关了。"
        else:
            assert row is None
        raise ReachedFinalReview

    monkeypatch.setattr(proof, "review", reached)
    writer = Writer()
    with pytest.raises(ReachedFinalReview):
        if flow == "synchronous":
            engine.generate_next_segment(db, project, chapter_range="第3章", provider=writer, max_chars=200)
        elif flow == "stream":
            list(engine.generate_next_segment_stream(
                db, project, chapter_range="第3章", provider=writer, max_chars=200,
            ))
        else:
            db.add(Generation(project_id=project.id, segment_no=1, chapter_range="第3章", text="窗户关了。"))
            db.commit()
            list(engine.regenerate_segment_stream(db, project, 1, provider=writer, max_chars=200))
