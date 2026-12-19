"""场景动作必须能逐步执行。每轮写作隔离计划、原文和校验结果。"""
import json
from copy import deepcopy

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai_detection import world_state as audit
from app.config import settings
from app.db import Base
from app.generation import engine, scene_rehearsal as scene, world_state
from app.llm.provider import OpenAICompatibleChatProvider
from app.models import Generation, Project
from app.routers.assistant_generation import _segment_out
from app.routers.generation import list_generations


START = "沈遥和林柯在办公室。库房锁着。钥匙在沈遥手中。药箱在库房里。"
GOAL = "沈遥必须保管钥匙，林柯去搬药。"
INITIAL = [
    ["人在", "沈遥", "办公室", "沈遥和林柯在办公室"],
    ["人在", "林柯", "办公室", "沈遥和林柯在办公室"],
    ["物在", "钥匙", "沈遥", "钥匙在沈遥手中"],
    ["锁住", "库房", "钥匙", "库房锁着"],
    ["物在", "药箱", "库房", "药箱在库房里"],
]
OPEN = [["到门口", "沈遥", "库房"], ["开锁", "沈遥", "库房"]]
TAKE = [["移动", "林柯", "库房"], ["拿取", "林柯", "药箱"]]
PLAN = dict(initial=INITIAL, steps=OPEN + TAKE)
PASS = dict(ok=True, basis="持有人已开门")


def walk(steps, initial=INITIAL, text=START):
    raw = json.dumps(dict(initial=initial, steps=steps), ensure_ascii=False)
    return scene.simulate(scene.Plan.model_validate_json(raw), [text])


@pytest.mark.parametrize("steps", [
    TAKE, OPEN[1:], OPEN + TAKE[1:], [["到门口", "林柯", "库房"], ["开锁", "林柯", "库房"]],
    OPEN + TAKE + [["交给", "林柯", "药箱", "沈遥"]],
    [["交给", "沈遥", "钥匙", "林柯"], *OPEN],
    [["消耗", "沈遥", "钥匙"], ["使用", "沈遥", "钥匙"]],
    OPEN + TAKE + [["放下", "林柯", "药箱"], ["移动", "林柯", "办公室"], ["拿取", "林柯", "药箱"]],
    [["移动", "沈遥", "未出现的地方"]], [["开锁", "沈遥", "库房", "林柯"]],
    [["交给", "沈遥", "钥匙", "沈遥"]], [["使用", "局外人", "药箱"]],
])
def test_impossible_moves(steps):
    with pytest.raises(scene.Impossible):
        walk(steps)


def test_moving_handover_and_depletion():
    rows = walk(OPEN + [["到门口", "林柯", "库房"]] + TAKE + [
        ["移动", "林柯", "办公室"], ["放下", "林柯", "药箱"], ["移动", "沈遥", "办公室"],
        ["拿取", "沈遥", "药箱"], ["交给", "沈遥", "药箱", "林柯"], ["消耗", "林柯", "药箱"],
    ])
    assert "钥匙仍由沈遥持有" in rows[1] and "不可再取用" in rows[-1]
    assert len(walk(OPEN + TAKE)) == 4


def test_trace_information_paths():
    text = "叶清在码头。江平在茶馆。只有叶清知道船名白鹭。"
    facts = [["人在", "叶清", "码头", "叶清在码头"], ["人在", "江平", "茶馆", "江平在茶馆"],
             ["知道", "叶清", "白鹭", "只有叶清知道船名白鹭"]]
    steps = [["移动", "江平", "码头"], ["告知", "叶清", "白鹭", "江平"], ["据此行动", "江平", "白鹭"]]
    assert "江平才知情" in walk(steps, facts, text)[1]
    for skipped in (0, 1):
        with pytest.raises(scene.Impossible):
            walk(steps[:skipped] + steps[skipped + 1:], facts, text)


class Model(OpenAICompatibleChatProvider):
    def __init__(self):
        self.calls = []
        self.plans = [PLAN]
        self.verdict = PASS
        self.finding = dict(ok=False, paragraph=2, quote="拎起一箱药", basis="出发前不能拿到药箱")

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        data = json.loads(user)
        self.calls.append((system, data))
        if system.startswith(scene.PLAN):
            result = self.plans.pop(0)
        elif system == scene.VERIFY:
            result = self.verdict
        elif system == audit.SYSTEM:
            result = dict(local=[], cross=[], facts=[dict(subject="库房", kind="location", source=2)])
        elif system.startswith(scene.CHECK):
            result = self.finding
        else:
            raise AssertionError(system)
        return json.dumps(result() if callable(result) else result, ensure_ascii=False)


@pytest.fixture
def book(monkeypatch):
    for key in ("world_state_enabled", "scene_rehearsal_enabled", "continuity_guard_enabled",
                "continuity_guard_prompt_enabled"):
        monkeypatch.setattr(settings, key, True)
    monkeypatch.setattr(settings, "plot_design_enabled", True)
    monkeypatch.setattr(scene.plot_design, "prompt", lambda *args, **kw: "")
    sql = create_engine("sqlite://")
    Base.metadata.create_all(sql)
    with Session(sql, expire_on_commit=False) as db:
        project = Project(id=1, title="暴雨", mode="quick", target_length=100000, reference_novel_ids=[])
        db.add_all([project, Generation(id=1, project_id=1, chapter_range="第1章", segment_no=1, text=START)])
        db.commit()
        yield db, project, Model(), {}
    sql.dispose()


def prepare(book):
    db, project, model, trace = book
    return scene.prepare(db, project, model, 2, 2, trace, goal=GOAL, outline="", cards="",
                         memory="", proposal={"choice": "虚构的药箱在门口"})


def test_forward_rewrite_and_skipped_modes(book):
    db, project, model, trace = book
    model.plans.append(PLAN)
    prep = engine._prepare_generation(db, project, provider=model, instruction=GOAL, chapter_range="第2章")
    db.add_all([Generation(project_id=1, chapter_range="第2章", segment_no=2, text="不应看见的旧稿"),
                Generation(project_id=1, chapter_range="第3章", segment_no=3, text="不应看见的后文"),
                Generation(project_id=2, chapter_range="第1章", segment_no=1, text="不应看见的他书")])
    db.commit()
    def rewrite(instruction, fast=False):
        return engine._build_generation_prompts(db, project, before_segment=2, provider=model,
            instruction=instruction, world_chapter=2, runtime_context_out=trace, fast_mode=fast)[1]
    for prompt in (prep.user, rewrite(GOAL)):
        assert "【场景推演】" in prompt and prompt.index("钥匙打开库房") < prompt.index("在库房拿到药箱")
    assert prep.ctx["scene_rehearsal"] == trace["scene_rehearsal"]
    assert "不应看见" not in str(model.calls)
    before = len(model.calls)
    assert "【场景推演】" not in rewrite("只改最后一句")
    assert "【场景推演】" not in rewrite(GOAL, True)
    assert len(model.calls) == before


def test_retry_and_initial_lock(book):
    model, trace = book[2:]
    model.plans = [dict(PLAN, steps=TAKE), PLAN]
    assert prepare(book) and trace["scene_rehearsal"]["retried"]
    assert "尚未开锁" in model.calls[1][1]["error"]
    changed = deepcopy(PLAN)
    changed["initial"].pop(3)
    model.plans = [dict(PLAN, steps=TAKE), changed]
    assert not prepare(book) and trace["scene_rehearsal"]["status"] == "invalid"
    assert "_scene_hint" not in trace and "_scene_conditions" not in trace


@pytest.mark.parametrize("key", ["plot_design_enabled", "scene_rehearsal_enabled", "world_state_enabled",
                                 "continuity_guard_enabled", "continuity_guard_prompt_enabled"])
def test_disable_clears_transient_context_without_calls(book, monkeypatch, key):
    model, trace = book[2:]
    assert prepare(book)
    monkeypatch.setattr(settings, key, False)
    assert not prepare(book) and not trace and len(model.calls) == 2


def test_reject_stale_design_before_calling_model(book):
    db, project, model, trace = book
    assert not scene.prepare(db, project, model, 2, 2, trace, goal=GOAL, outline="", cards="", memory="",
                             expected_previous=[(1, "已被替换的开场")])
    assert trace["scene_rehearsal"]["status"] == "stale" and not model.calls


def test_vetoed_path_cannot_be_retried_unchanged(book):
    model, trace = book[2:]
    model.verdict = dict(ok=False, basis="人物已有明确限制")
    model.plans = [PLAN, PLAN]
    assert not prepare(book)
    assert len(model.calls) == 3 and trace["scene_rehearsal"] == dict(status="declined")


def test_invalid_origin_retry_is_grounded_and_writer_sees_only_validated_fields(book):
    model, trace = book[2:]
    fake = deepcopy(PLAN)
    fake["initial"][-1] = ["物在", "药箱", "门口", "虚构的药箱在门口"]
    model.plans = [fake, PLAN]
    hint = prepare(book)
    assert "trial" not in model.calls[1][1] and "proposal" not in model.calls[1][1]
    assert model.calls[2][1]["proposal"] == model.calls[0][1]["proposal"]
    assert '["物在", "钥匙", "沈遥"]' in hint and "钥匙在沈遥手中" not in hint
    assert "虚构" not in hint and hint.index("开场条件") < hint.index("尚未进入")
    assert trace["scene_rehearsal"]["retried"]


def test_proposal_is_not_evidence_and_history_edits_cancel_plan(book):
    db, _, model, trace = book
    fake = deepcopy(PLAN)
    fake["initial"][-1] = ["物在", "药箱", "门口", "虚构的药箱在门口"]
    model.plans = [fake, fake]
    assert not prepare(book)
    def edit():
        db.get(Generation, 1).text = "门原来开着。"
        db.commit()
        return PASS
    model.plans = [PLAN]
    model.verdict = edit
    assert not prepare(book) and trace["scene_rehearsal"] == dict(status="stale")


def test_inspect_final_version_and_hide_stale_quotes(book):
    db, project, model, trace = book
    assert prepare(book)
    text = "两人还在办公室。\r\n\r\n沈遥拎起一箱药。"
    trace["plot_fulfillment"] = dict(version=audit.digest("上次初稿"), evidence={"scene": {"ok": True}})
    quality = {"repetition": {"verdict": "ok"}}
    world_state.attach(db, project, model, text, quality, "第2章", 2, trace=trace)
    assert set(model.calls[-1][1]) == {"author", "outline", "initial", "body"}
    report = quality["world_state"]
    assert report["rehearsal"]["check"] == "issue" and not report["facts"]
    assert report["rehearsal"]["source"]["start"] == text.index("拎起")
    assert GOAL not in str(report) and "尚未进入" not in str(report)
    gen = Generation(project_id=1, chapter_range="第2章", segment_no=2, text=text, quality_json=json.dumps(quality))
    db.add(gen)
    db.commit()
    assert _segment_out(gen)["quality"]["world_state"] == report
    assert list_generations(1, 1, db)[1]["quality"]["world_state"] == report
    assert not world_state.next_hint(db, project, 3, 3)
    report["rehearsal"]["source"]["start"] += 1
    assert audit.present(report, {1: START, 2: text}) == {"status": "stale"}
    gen.text = "已修正。"
    db.commit()
    assert _segment_out(gen)["quality"]["world_state"] == {"status": "stale"}


def test_invalid_evidence_is_not_clear(book):
    db, project, model, trace = book
    assert prepare(book)
    q = {}
    world_state.attach(db, project, model, "沈遥开了门。", q, "第2章", 2, trace=trace)
    assert q["world_state"]["rehearsal"]["check"] == "unavailable"
    assert q["world_state"]["facts"]


def test_reuse_only_evidence_for_this_body_and_history(book):
    db, project, model, trace = book
    assert prepare(book)
    text = "沈遥打开库房门。"
    trace["plot_fulfillment"] = dict(version=audit.digest(text), evidence={
        "scene": dict(ok=True, start=0, end=6)})
    q = {}
    world_state.attach(db, project, model, text, q, "第2章", 2, trace=trace)
    state = q["world_state"]["rehearsal"]
    assert state["source"]["quote"] == text[:6] and state["check"] == "clear"
    db.get(Generation, 1).text = "库房已拆。"
    db.commit()
    world_state.attach(db, project, model, text, q, "第2章", 2, trace=trace)
    assert q["world_state"]["rehearsal"] == {"status": "stale"}
    assert not any(system.startswith(scene.CHECK) for system, _ in model.calls)
