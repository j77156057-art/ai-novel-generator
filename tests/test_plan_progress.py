"""总纲阶段核对。仅使用隔离库和本地替身。"""
import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai_detection import plan_progress as audit
from app.ai_detection import replanning
from app.config import settings
from app.generation import plan_progress, story_plan
from app.llm.provider import OpenAICompatibleChatProvider
from app.models import AssistantMessage, Generation, Project
from app.routers.assistant_generation import _segment_out
from app.routers.generation import PlanChoiceBody, choose_plan, list_generations


def plan():
    return story_plan.Plan.model_validate({
        "overview": dict(premise="渡口", synopsis="等待夜船", ending="秘密结局"),
        "volumes": [dict(title="卷一", start=1, end=7, goal="登船", turn="渡口被封"),
                    dict(title="卷二", start=8, end=15, goal="返航", turn="秘密卷末")],
        "timeline": [dict(chapter=n, time="晚上", cause="寻人", event=t, tension=3)
                     for n, t in [(1, "丢失信件"), (5, "带信离港"), (15, "秘密事件")]],
        "characters": [dict(name="阿云", debut=1, desire="登船", motive="找人",
                            flaw="心急", change="学会等待")],
        "threads": [dict(question="谁来过", plant=2, clue="鞋印", echo=4,
                         escalation="脚印消失", resolve=11, answer="秘密答案", evidence=["鞋印"])]
    })


class Provider(OpenAICompatibleChatProvider):
    def __init__(self):
        self.calls = []

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        data = json.loads(user)
        self.calls.append(data)
        items = []
        for g in data["targets"]:
            item = dict(id=g["id"], reason="不要把模型理由写入下一章", status="uncertain")
            if g["goal"] == "带信离港":
                item.update(status="blocked", chapter=5, quote="她仍被拦在岸上")
            if g["goal"] == "丢失信件":
                item.update(status="met", chapter=2, quote="信件从手里滑落")
            items.append(item)
        return json.dumps({"items": items})


def test_windows_exclude_future_events_and_include_volume_end():
    p = plan()
    assert not audit.targets(p, 3)
    assert audit.targets(p, 7)[0]["goal"] == "渡口被封"
    assert "秘密" not in str(audit.targets(p, 10))
    goals = audit.targets(p, 15)
    assert min(g["due"] for g in goals) >= 6
    assert {"秘密结局", "秘密答案", "秘密卷末", "秘密事件"} <= {g["goal"] for g in goals}
    assert not audit.targets(p, 20)


@pytest.mark.parametrize("patch", [
    {"quote": "不存在的原文证据"}, {"quote": "原"}, {"id": 2}, {"chapter": 9},
    {"status": "blocked"}, {"status": "uncertain"}, {"id": True},
    {"status": "invented"}, {"reason": ""}, {"chapter": "1"},
])
def test_validate_only_supported_evidence(patch):
    item = dict(id=1, status="met", quote="已经带信离开了", reason="有证据", chapter=1)
    texts = {1: "已经带信离开了。"}
    targets = [{"id": 1, "due": 2}]
    assert audit.validate([item], targets, texts) == [item]
    with pytest.raises(ValueError):
        audit.validate([{**item, **patch}], targets, texts)


def test_incomplete_and_excess_coverage():
    goals = [dict(id=n, due=1, goal="目标", kind="时间线") for n in range(1, 20)]
    p = Provider()
    texts = {1: "足够长的测试正文"}
    report = audit.review(1, goals, texts, p)
    assert len(p.calls[0]["targets"]) == audit.LIMIT
    assert audit.present(report, 1, goals, texts)["omitted"] == 3
    report["items"].pop()
    assert audit.present(report, 1, goals, texts) == {"status": "stale"}
    assert audit.review(1, goals, {1: "字"*60001}, p)["status"] == "too_long"
    assert len(p.calls) == 1
    p.chat = lambda *args, **kwargs: '{"items":[]}'
    assert audit.review(1, goals, texts, p)["status"] == "invalid_evidence"
    p.chat = lambda *args, **kwargs: 1 / 0
    assert audit.review(1, goals, texts, p)["status"] == "unavailable"


def test_isolate_invalid_obstruction_without_losing_other_goals():
    goals = [{"id": 1, "due": 2}, {"id": 2, "due": 1}]
    texts = {1: "她仍被拦在岸上。信件从手里滑落。", 2: "她走远了。"}
    items = [
        dict(id=1, status="blocked", chapter=1, quote="她仍被拦在岸上", reason="早于到期"),
        dict(id=2, status="met", chapter=1, quote="信件从手里滑落", reason="丢了信"),
    ]
    checked = audit.checked_response(items, goals, texts)
    assert checked[0]["status"] == "uncertain" and "quote" not in checked[0]
    assert checked[1] == items[1]
    assert audit.validate(checked, goals, texts) == checked
    for broken in (items[::-1], items[:1], [items[0]] * 2):
        with pytest.raises(ValueError):
            audit.checked_response(broken, goals, texts)


@pytest.fixture
def book(tmp_path, monkeypatch):
    for key in ("plan_progress_enabled", "plot_progress_enabled", "progress_ledger_enabled"):
        monkeypatch.setattr(settings, key, True)
    engine = create_engine(f"sqlite:///{tmp_path / 'stages.db'}")
    for model in (Project, AssistantMessage, Generation):
        model.__table__.create(engine)
    with Session(engine) as db:
        project = Project(id=1, title="码头", target_length=30000, mode="quick", status="created")
        active = AssistantMessage(project_id=1, role="assistant", kind=story_plan.ACTIVE,
                                  payload={"turn": 2, "plan": plan().model_dump()})
        rows = [Generation(project_id=1, segment_no=i, chapter_range=f"第{i}章", text=t)
                for i, t in enumerate(["渡口", "信件从手里滑落", "码头", "封港", "旧稿", "未来正文"], 1)]
        db.add_all([project, active, *rows])
        db.commit()
        yield db, project, active, rows
    engine.dispose()


@pytest.mark.parametrize("change", ["text", "turn", "duplicate", "label", "plan"])
def test_review_and_invalidate(book, change):
    db, project, active, rows = book
    p = Provider()
    quality = {"repetition": {"verdict": "ok"}}
    gen = rows[4]
    draft = "她仍被拦在岸上，打算明天再走。"
    plan_progress.attach(db, project, p, draft, quality, gen.chapter_range, 5)
    prompt = str(p.calls[0])
    assert not any(t in prompt for t in ("旧稿", "未来正文", "秘密"))
    assert draft in prompt
    gen.text, gen.quality_json = draft, json.dumps(quality)
    db.commit()
    check = _segment_out(gen)["quality"]["plan_progress"]
    assert check["items"][0]["status"] == "blocked"
    assert check["items"][-1]["chapter"] == 2
    assert list_generations(1, 1, db)[4]["quality"]["plan_progress"] == check
    hint = plan_progress.next_hint(db, project, 6, 6)
    assert "带信离港" in hint and "模型理由" not in hint and "丢失信件" not in hint
    assert not plan_progress.next_hint(db, project, 7, 7)
    if change == "text":
        rows[0].text += "她已离开。"
    elif change == "turn":
        active.payload = {**active.payload, "turn": 3}
    elif change == "plan":
        changed = plan()
        changed.timeline[1].event = "改道进城"
        active.payload = {**active.payload, "plan": changed.model_dump()}
    elif change == "duplicate":
        db.add(Generation(project_id=1, segment_no=7, chapter_range="第2章", text="重叠稿"))
    else:
        rows[2].chapter_range = "第3–4章"
    db.commit()
    assert _segment_out(gen)["quality"]["plan_progress"] == {"status": "stale"}
    assert list_generations(1, 1, db)[4]["quality"]["plan_progress"] == {"status": "stale"}
    assert not plan_progress.next_hint(db, project, 6, 6)


def test_skip_and_missing_history(book, monkeypatch):
    db, project, active, rows = book
    p = Provider()
    q = {}
    plan_progress.attach(db, project, p, "正文", q, "第5章", 5, fast_mode=True)
    plan_progress.attach(db, project, p, "正文", q, "第4章", 4)
    for key in ("plan_progress_enabled", "plot_progress_enabled", "progress_ledger_enabled"):
        with monkeypatch.context() as patch:
            patch.setattr(settings, key, False)
            plan_progress.attach(db, project, p, "正文", q, "第5章", 5)
    assert not q
    db.delete(rows[0])
    db.commit()
    plan_progress.attach(db, project, p, "正文", q, "第5章", 5)
    assert q["plan_progress"]["status"] == "insufficient_history"
    db.delete(active)
    db.commit()
    q = {}
    plan_progress.attach(db, project, p, "正文", q, "第5章", 5)
    assert not p.calls and not q


class Planner(Provider):
    def chat(self, system, user, **kwargs):
        if system != replanning.SYSTEM:
            return super().chat(system, user, **kwargs)
        self.calls.append(json.loads(user))
        return json.dumps({"decisions": [{
            "id": 1, "recommend": "keep", "why": "保留人物的主动性",
            "revise": dict(action="在离岸前安排换票", cost="须回修", tactic="deadline"),
            "bridge": dict(action="请老船夫借出备用船", cost="欠下人情", tactic="resource"),
            "keep": dict(action="留在岸上查明拦截者", cost="错过航期", tactic="clue"),
        }]})


def staged(book):
    db, project, active, rows = book
    provider = Planner()
    quality = {"repetition": {"verdict": "ok"}, "unrelated": 42}
    gen = rows[4]
    gen.text = "她仍被拦在岸上，打算明天再走。"
    plan_progress.attach(db, project, provider, gen.text, quality, gen.chapter_range, 5)
    gen.quality_json = json.dumps(quality)
    db.commit()
    return provider, gen


def test_author_controls_and_version_conflict(book, monkeypatch):
    monkeypatch.setattr(settings, "plan_replanning_enabled", True)
    db, project, active, rows = book
    provider, gen = staged(book)
    assert len(provider.calls) == 2
    assert [i["id"] for i in provider.calls[1]["blocked"]] == [1]
    recent = provider.calls[1]["blocked"][0]["recent_chapters"]
    assert [item["chapter"] for item in recent] == [3, 4]
    assert [item["text"] for item in recent] == ["码头", "封港"]
    assert "未来正文" not in str(recent)
    assert all(s not in str(provider.calls[1]) for s in ("秘密", "未来正文", "丢失信件"))
    checked = list_generations(1, None, db)[4]["quality"]["plan_progress"]
    proposal = checked["items"][0]["proposal"]
    assert checked["items"][0]["source_id"] == gen.id
    assert proposal["recommend"] == "keep" and proposal["choice"] == "auto"
    assert all("proposal" not in i for i in checked["items"][1:])
    hint = plan_progress.next_hint(db, project, 6, 6)
    assert "保留偏离" in hint and "留在岸上查明" not in hint and "线索" in hint

    def choose(choice, revision):
        body = PlanChoiceBody(choice=choice, target_id=1, revision=revision)
        out = choose_plan(1, gen.id, body, db)
        return out["quality"]["plan_progress"]["items"][0]["proposal"]

    with pytest.raises(HTTPException) as exc:
        choose("bridge", proposal["revision"])
    assert exc.value.status_code == 409 and "历史方案" in exc.value.detail
    db.rollback()
    db.delete(rows[-1])
    db.commit()
    selected = choose("bridge", proposal["revision"])
    assert selected["choice"] == "bridge"
    assert "备用船" in plan_progress.next_hint(db, project, 6, 6)
    with pytest.raises(HTTPException) as exc:
        choose("keep", proposal["revision"])
    assert exc.value.status_code == 409
    db.rollback()
    paused = choose("pause", selected["revision"])
    assert not plan_progress.next_hint(db, project, 6, 6)
    revise = choose("revise", paused["revision"])
    assert "原章待回修" in plan_progress.next_hint(db, project, 6, 6)
    restored = choose("auto", revise["revision"])
    assert restored["revision"] != proposal["revision"]
    assert plan_progress.next_hint(db, project, 6, 6) == hint
    assert json.loads(gen.quality_json)["unrelated"] == 42
    assert gen.text == "她仍被拦在岸上，打算明天再走。"
    assert active.payload["plan"] == plan().model_dump()
    rows[1].text += "局面变了。"
    db.commit()
    with pytest.raises(HTTPException) as exc:
        choose("keep", restored["revision"])
    assert exc.value.status_code == 409
    assert not plan_progress.next_hint(db, project, 6, 6)


def test_skip_replanning_and_invalid_decision(book, monkeypatch):
    monkeypatch.setattr(settings, "plan_replanning_enabled", False)
    provider, gen = staged(book)
    assert len(provider.calls) == 1
    assert "replanning" not in json.loads(gen.quality_json)["plan_progress"]
    assert replanning.propose({"items": [{"status": "uncertain"}]}, {}, provider) is None
    assert len(provider.calls) == 1
    monkeypatch.setattr(settings, "plan_replanning_enabled", True)
    provider, gen = staged(book)
    raw = json.loads(gen.quality_json)
    raw["plan_progress"]["replanning"]["decisions"]["1"]["keep"]["tactic"] = "非法指令"
    gen.quality_json = json.dumps(raw)
    book[0].commit()
    item = _segment_out(gen)["quality"]["plan_progress"]["items"][0]
    assert "proposal" not in item and item["proposal_error"] == "invalid"
    assert item["status"] == "blocked"
    hint = plan_progress.next_hint(book[0], book[1], 6, 6)
    assert "非法指令" not in hint and "带信离港" in hint


def test_invalid_proposal_retries_once_and_never_uses_unverified_rows():
    p = Planner()
    checked = {"items": [{"id": 1, "status": "blocked", "chapter": 5, "quote": "她仍被拦在岸上"}]}
    texts = {5: "她仍被拦在岸上。"}
    valid = p.chat(replanning.SYSTEM, "{}")
    attempts = []
    def chat(*args, **kwargs):
        attempts.append(1)
        return "坏结果" if len(attempts) == 1 else valid
    p.chat = chat
    assert replanning.propose(checked, texts, p)["status"] == "ready"
    assert len(attempts) == 2
    attempts.clear()
    p.chat = lambda *a, **k: attempts.append(1) or "{}"
    assert replanning.propose(checked, texts, p)["status"] == "invalid"
    assert len(attempts) == 2
    assert replanning._parse(valid, [{"id": 2}])["status"] == "invalid"
