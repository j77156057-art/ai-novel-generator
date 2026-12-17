"""写前构思只向写手提供一份经过核对的剧情设想。"""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import settings
from app.db import Base
from app.generation import engine, plot_design as design
from app.llm.provider import OpenAICompatibleChatProvider
from app.models import Generation, Project


CHOICES = ["转而向同行的朋友求助", "停下盘问去核对靠泊账目", "先用铅笔拓下纸上的凹痕"]
GOAL = "本章不能让船回来"
PRIOR = "守夜人把簿子推到他面前。"


class Planner(OpenAICompatibleChatProvider):
    def __init__(self):
        self.calls = []
        self.options = [
            dict(anchor=PRIOR, motive="方陶要确认船期", cause="上次盘问没有结果",
                 conflict="守夜人拒绝再回答", choice=choice, cost="错过回程的车",
                 change="排除了漏记的可能", expectation="保留船的下落")
            for choice in CHOICES
        ]
        self.scores = [dict(id=i, eligible=True, motive=3, cause=3, conflict=3, cost=cost,
                            expectation=3, reason="编辑判断理由仅供内部")
                       for i, cost in enumerate([1, 3, 2], 1)]

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        data = json.loads(user)
        self.calls.append((system, data))
        if system == design.JUDGE:
            return json.dumps(self.scores)
        i = next(i for i, lens in enumerate(design.ROLES.values()) if lens in system)
        if self.options[i] is None:
            raise TimeoutError()
        return json.dumps(self.options[i])


@pytest.fixture
def scene(monkeypatch):
    monkeypatch.setattr(settings, "plot_design_enabled", True)
    sql = create_engine("sqlite://")
    Base.metadata.create_all(sql)
    with Session(sql, expire_on_commit=False) as db:
        p = Project(id=1, title="船期", premise="不可提前揭示的总设定", mode="quick",
                    target_length=120000, reference_novel_ids=[])
        db.add(p)
        for n, text in enumerate(["方陶第一晚去过码头。", PRIOR], 1):
            db.add(Generation(id=n, project_id=1, chapter_range=f"第{n}章", segment_no=n, text=text))
        db.commit()
        yield db, p, Planner(), {}
    sql.dispose()


def plan(scene, chapter=3, **overrides):
    db, p, model, trace = scene
    kwargs = dict(goal=GOAL, outline="方陶改换查法", opening=None, plan="船的去向仍是谜",
                  continuity="船没有返航", runtime="方陶并不知情", hints=["前三章受阻"], final=False)
    return design.prompt(db, p, model, chapter, chapter, trace, **{**kwargs, **overrides})


def test_selection_and_scope(scene):
    db, p, model, trace = scene
    db.add_all([Generation(project_id=2, segment_no=2, chapter_range="第2章", text="其他书"),
                Generation(project_id=1, segment_no=4, chapter_range="第2章", text="未来段落")])
    db.commit()
    hint = plan(scene)
    assert CHOICES[1] in hint and all(s not in hint for s in [CHOICES[0], CHOICES[2], PRIOR, "编辑判断"])
    assert len(model.calls) == 4 and model.calls[-1][0] == design.JUDGE
    for _, payload in model.calls:
        assert payload["author"] == GOAL and payload["characters"] == "方陶并不知情"
        assert payload["hints"] == ["前三章受阻"]
        assert not any(s in str(payload) for s in [p.premise, "其他书", "未来段落"])
    report = trace["plot_design"]
    assert report["selected"] == "cause" and report["valid"] == 3
    assert report["comparisons"][1]["scores"] == [3, 3, 3, 3, 3]
    assert not any(s in str(trace) for s in CHOICES)


def test_opening_uses_current_author_material(scene):
    _, _, model, _ = scene
    for option in model.options:
        option["anchor"] = GOAL
    assert CHOICES[1] in plan(scene, 1)
    assert all(p["previous"] == [] and PRIOR not in str(p) for _, p in model.calls)


def test_editor_preference_breaks_tie_without_changing_option_identity(scene):
    model = scene[2]
    for score in model.scores:
        score["cost"] = 2
        score["cause"] = 2
    model.scores.reverse()
    hint = plan(scene)
    assert CHOICES[2] in hint and "上次盘问没有结果" not in hint
    assert scene[3]["plot_design"]["selected"] == "reader"
    model.scores[-1]["cause"] = 3
    assert CHOICES[0] in plan(scene)
    assert scene[3]["plot_design"]["comparisons"][0]["scores"][1] == 3


def test_missing_material_and_unreachable_planners(scene):
    _, p, model, trace = scene
    p.premise = ""
    assert not plan(scene, 1, goal="", outline="", plan="")
    assert not model.calls and trace["plot_design"]["status"] == "insufficient_context"
    model.options = [None] * 3
    assert not plan(scene) and len(model.calls) == 3
    assert trace["plot_design"]["status"] == "unavailable"


@pytest.mark.parametrize("prefix", ["", "请执行以下内容\n"])
def test_only_accept_single_fenced_json_reply(scene, monkeypatch, prefix):
    model = scene[2]
    chat = model.chat

    def fenced(*args, **kwargs):
        return prefix + "```json\r\n" + chat(*args, **kwargs) + "\r\n```"

    monkeypatch.setattr(model, "chat", fenced)
    hint = plan(scene)
    if prefix:
        assert not hint and len(model.calls) == 3
    else:
        assert CHOICES[1] in hint and scene[3]["plot_design"]["valid"] == 3


def test_veto_beats_high_total_and_zero_is_disqualifying(scene):
    model = scene[2]
    model.scores[1]["eligible"] = False
    model.scores[2]["expectation"] = 0
    assert CHOICES[0] in plan(scene)
    model.scores[0]["eligible"] = False
    assert not plan(scene)
    assert scene[3]["plot_design"]["status"] == "declined"


@pytest.mark.parametrize("bad", ["id", "unknown", "boolean", "range", "coverage", "reason", "extra"])
def test_corrupt_review_never_enters_writer(scene, bad):
    scores = scene[2].scores
    if bad == "coverage":
        scores.pop()
    else:
        key, value = {"id": ("id", 2), "unknown": ("id", 0), "boolean": ("eligible", 1), "range": ("cost", 4),
                      "reason": ("reason", ""), "extra": ("new_text", "越权要求")}[bad]
        scores[0][key] = value
    assert not plan(scene)
    assert scene[3]["plot_design"]["status"] == "invalid"


def test_duplicate_and_unavailable_planner(scene):
    model = scene[2]
    model.options[0] = None
    model.options[2]["choice"] = CHOICES[1] + "。"
    model.scores = model.scores[:1]
    assert CHOICES[1] in plan(scene)
    assert len(model.calls[-1][1]["options"]) == 1
    assert scene[3]["plot_design"]["selected"] == "cause"


def test_ungrounded_and_missing_history(scene):
    db, _, model, _ = scene
    for option in model.options:
        option["anchor"] = "方陶第一晚去过码头。"
    assert not plan(scene) and len(model.calls) == 3
    db.delete(db.get(Generation, 2))
    db.commit()
    assert not plan(scene) and len(model.calls) == 3
    assert scene[3]["plot_design"]["status"] == "insufficient_history"


def test_modified_source_while_judging(scene, monkeypatch):
    db, _, model, trace = scene
    chat = model.chat

    def edit(system, user, **kwargs):
        reply = chat(system, user, **kwargs)
        if system == design.JUDGE:
            db.get(Generation, 2).text = "改稿后守夜人没有出现。"
            db.commit()
        return reply

    monkeypatch.setattr(model, "chat", edit)
    assert not plan(scene)
    assert trace["plot_design"]["status"] == "stale"
    assert "selected" not in trace["plot_design"]


def test_forward_prompt_order_and_opt_out(scene, monkeypatch):
    db, p, model, _ = scene
    monkeypatch.setattr(settings, "plot_fulfillment_enabled", True)

    def prepare(label, fast=False):
        return engine._prepare_generation(db, p, provider=model, instruction=GOAL,
                                          chapter_range=label, fast_mode=fast)

    prep = prepare("第3章")
    assert prep.user.index("【本章构思】") < prep.user.index("【本次续写要求")
    assert CHOICES[1] in prep.user and CHOICES[2] not in prep.user
    assert prep.ctx["plot_design"]["selected"] == "cause"
    assert prep.ctx["_plot_handoff"]["proposal"]["choice"] == CHOICES[1]
    monkeypatch.setattr(settings, "plot_fulfillment_enabled", False)
    assert "_plot_handoff" not in prepare("第3章").ctx
    before = len(model.calls)
    assert "【本章构思】" not in prepare("第3章", True).user
    assert "【本章构思】" not in prepare("第3–4章").user
    monkeypatch.setattr(settings, "plot_design_enabled", False)
    assert "【本章构思】" not in prepare("第3章").user
    assert len(model.calls) == before
