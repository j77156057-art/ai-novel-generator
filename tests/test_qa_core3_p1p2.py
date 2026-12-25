# -*- coding: utf-8 -*-
"""QA 独立验证（core3 P1/P2 收尾 T5.1–T5.5）：豁免 / 教训 / 再跑 / 地图 / 提案入口 / 门禁。

与实现者自测互不引用：数值、文本、地图、提案都换成我自己的一组；只照
`docs/ARCH-core3-p1p2.md` 的验收口径写。

跑法：pytest tests/test_qa_core3_p1p2.py -q
"""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.creative_feedback import text_version
from app.db import Base, get_db
from app.generation import ai_flavor_catalog as catalog
from app.generation import deslop_guard
from app.generation import engine
from app.generation import outline_proposal as proposal_lib
from app.generation import play_world as pw
from app.generation import story_plan as story
from app.generation import theatre
from app.models import AssistantMessage, Generation, Project
from app.routers import deslop as deslop_router
from app.routers import outline_proposal as proposal_router
from app.routers import story_plan as story_router

# ── 一、A9/A12：豁免与教训 ────────────────────────────────────────────────

TEXT = "他盯着门口，瞳孔骤缩。时间：三点整。说到底，他不信——第 3 章还早。\n他非常生气地攥紧了拳头，盯着窗外。"
REF = "他盯着门口。她说：好。\n他非常生气地攥了攥手。"

#: 改造前（09dc4b9）跑出来的基线（我用旧源码逐字节比对过：scan 两处调用 + locate_all 全等）
GOLDEN_COUNTS = {"t_pupil": 1, "t_summary": 1, "p_dash": 1, "p_uplift": 1,
                 "p_punct": 1, "p_para_cv": 2, "p_gaze": 2,
                 "p_opening_repeat": 1, "p_colon_reveal": 1, "p_emotion_gesture": 1}
GOLDEN_ENFORCED = ["t_pupil", "p_dash", "p_uplift"]


def test_scan_default_is_the_pre_change_baseline():
    report = catalog.scan(TEXT)
    assert len(report["rules"]) == 35                     # 35 条一条不少
    counts = {r["id"]: r["count"] for r in report["rules"] if r["count"]}
    assert counts == GOLDEN_COUNTS
    assert [r["id"] for r in report["enforced"]] == GOLDEN_ENFORCED
    # 缺省调用与显式空 exempt 完全一致
    assert report == catalog.scan(TEXT, exempt=())


def test_scan_with_reference_texts_also_unchanged():
    report = catalog.scan(TEXT, reference_texts=[REF])
    assert len(report["rules"]) == 35
    assert report["reference_chars"] == len(REF)
    # 参考语料裁决路径仍在（conflict 键存在，且不因 exempt 改动而消失）
    assert all("conflict" in r for r in report["rules"])


def test_exempt_removes_the_rule_from_rules_and_enforced():
    report = catalog.scan(TEXT, exempt=("p_dash",))
    assert len(report["rules"]) == 34
    assert "p_dash" not in {r["id"] for r in report["rules"]}
    assert "p_dash" not in {r["id"] for r in report["enforced"]}
    # 其它规则一条不少
    assert {r["id"] for r in report["rules"]} == {
        rule.id for rule in catalog.RULES if rule.id != "p_dash"}


def test_exempt_ignores_unknown_ids_and_does_not_take_labels():
    """豁免是 rule_id 不是 label；写 label 等于没豁免（不能悄悄生效）。"""
    by_id = catalog.scan(TEXT, exempt=("不存在的规则",))
    assert len(by_id["rules"]) == 35
    by_label = catalog.scan(TEXT, exempt=("破折号过密",))
    assert len(by_label["rules"]) == 35
    assert "p_dash" in {r["id"] for r in by_label["rules"]}


def test_locate_all_and_flagged_sentences_honour_exempt():
    spans = catalog.locate_all(TEXT, exempt=("p_gaze", "p_dash"))
    ids = {s.rule_id for s in spans}
    assert "p_gaze" not in ids and "p_dash" not in ids
    flagged = deslop_guard.flagged_sentences(TEXT, exempt=("p_gaze",))
    assert all(item["rule_id"] != "p_gaze" for item in flagged)


def test_build_report_exposes_exempted_and_keeps_shape():
    plain = deslop_guard.build_report(TEXT)
    assert plain["exempted"] == []
    assert set(plain) == {"hits", "score", "gaze_count", "rules", "flagged", "exempted"}
    exempted = deslop_guard.build_report(TEXT, exempt=("p_dash",))
    assert exempted["exempted"] == ["p_dash"]
    assert exempted["score"] == plain["score"] - 1        # p_dash 是 high，计 1
    assert all(r["id"] != "p_dash" for r in exempted["rules"])


class _Provider:
    def __init__(self, replies, summarize_reply="SUMMARY-NOT-CALLED"):
        self.replies = list(replies)
        self.calls = 0
        self.summarize_calls = 0
        self.summarize_reply = summarize_reply

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.replies.pop(0) if self.replies else ""

    def summarize(self, text, **kwargs):
        self.summarize_calls += 1
        return self.summarize_reply


DASH_TEXT = "他盯着门口——灯灭了。\n她盯着窗户——雨停了。"


def test_rewrite_once_uses_the_same_exempt_on_before_and_after():
    """豁免 p_dash 后：改后的分数也要按同一份 exempt 算，否则护栏会错判未下降。"""
    cleaner = "他看向门口——灯灭了。\n她看向窗户——雨停了。"
    assert len(cleaner) == len(DASH_TEXT)                 # 字数不变，过长度闸
    before = deslop_guard.build_report(DASH_TEXT, exempt=("p_dash",))
    assert "p_dash" not in {r["id"] for r in before["rules"]}
    provider = _Provider([cleaner])
    got, info = deslop_guard.deslop_rewrite_once(
        provider, DASH_TEXT, before["flagged"], 3000,
        reference_texts=None, exempt=("p_dash",))
    assert info["applied"] is True, info["reason"]
    assert got == cleaner
    # before/after 的分数必须都等于「带同一份 exempt」的扫描结果
    assert info["before_score"] == before["score"]
    assert info["after_score"] == deslop_guard.build_report(
        cleaner, exempt=("p_dash",))["score"]
    assert info["before_score"] - info["after_score"] == 2      # 两处凝视都被消掉
    # 不传 exempt 时两侧都不用豁免（自洽）→ 也能采纳，但分数口径不同（含 p_dash）
    provider2 = _Provider([cleaner])
    _got2, info2 = deslop_guard.deslop_rewrite_once(
        provider2, DASH_TEXT, deslop_guard.flagged_sentences(DASH_TEXT), 3000,
        reference_texts=None)
    assert info2["before_score"] == deslop_guard.build_report(DASH_TEXT)["score"]


def test_prompt_lessons_go_to_the_user_tail_and_empty_is_byte_identical():
    flagged = deslop_guard.flagged_sentences(TEXT)
    base_system, base_user = deslop_guard._prompt(TEXT, flagged, 1, 6)
    same_system, same_user = deslop_guard._prompt(TEXT, flagged, 1, 6, lessons="")
    assert (base_system, base_user) == (same_system, same_user)
    _, with_lessons = deslop_guard._prompt(
        TEXT, flagged, 1, 6, lessons="- 上次盯着被删后句子塌了，别整句删。")
    assert "【上一轮没改动的教训】" in with_lessons
    assert "别整句删" in with_lessons
    assert with_lessons.index("【上一轮没改动的教训】") > with_lessons.index("【原文】")
    assert with_lessons.startswith(base_user)


def test_flavor_exemptions_reads_rule_ids_only_and_dedupes():
    project = SimpleNamespace(plot_bible={
        "ai_flavor_exemptions": ["p_dash", "凝视动作密集", "p_dash", "p_gaze", "乱写", 7]})
    assert engine._flavor_exemptions(project) == ("p_dash", "p_gaze")   # 保序去重、丢 label
    assert engine._flavor_exemptions(SimpleNamespace(plot_bible={})) == ()
    assert engine._flavor_exemptions(SimpleNamespace(plot_bible=None)) == ()
    assert engine._flavor_exemptions(SimpleNamespace()) == ()


def test_deslop_lessons_is_empty_without_db():
    assert engine._deslop_lessons(None, SimpleNamespace(id=1)) == ""


def test_rewrite_reasons_honour_exempt():
    reasons = catalog.rewrite_reasons(TEXT)
    assert any("破折号" in item for item in reasons)
    without = catalog.rewrite_reasons(TEXT, exempt=("p_dash",))
    assert not any("破折号" in item for item in without)


# ── 二、A11/A10：再跑一次 + 隐测 status ───────────────────────────────────


def test_rerun_does_not_copy_the_loop_and_carries_force_mode():
    import pathlib

    source = pathlib.Path(deslop_router.__file__).read_text(encoding="utf-8")
    assert "while rounds <" not in source
    assert "deslop_rewrite_once" not in source
    assert 'force_mode="rewrite"' in source
    assert "summary_stale" in source


def test_detect_status_follows_mode_with_shadow_default():
    from app.ai_detection import engine as detect_engine

    default = detect_engine.detect("他盯着门口。")
    assert default["status"] == "shadow" and default["mode"] == "shadow"
    for mode in ("report", "rewrite"):
        got = detect_engine.detect("他盯着门口。", mode=mode)
        assert got["status"] == mode and got["mode"] == mode


# ── 三、B16/B17：地图与节点 ──────────────────────────────────────────────


SCENE_NO_MAP = {"chapter": 1, "place": "北港", "conflict": "冲突",
                "cast": [{"name": "秋", "secret": ""}, {"name": "宋", "secret": ""}],
                "engine_cards": [{"id": 1, "kind": "item", "title": "旧船票"}]}
NODES = [
    {"name": "北港", "neighbors": ["码头"], "location": "河口", "atmosphere": "湿冷",
     "time": "夜", "senses": "汽笛"},
    {"name": "码头", "neighbors": ["镇上"], "location": "栈桥", "atmosphere": "风大"},
    {"name": "镇上", "location": "石街"},
]
SCENE_MAP = {**SCENE_NO_MAP, "place_nodes": NODES}


def test_empty_map_emits_no_places_key_anywhere():
    """Z5：`place_nodes` 为空 → 三处投影都没有 `places` 键（逐字节等于改造前）。"""
    state = pw.aggregate([{"id": 1, "changes": []}], scene=SCENE_NO_MAP)
    assert state.places.nodes == {}
    assert "places" not in pw.to_payload(state)
    assert "places" not in pw.render_for_prompt(state)
    scene_objects = pw.aggregate([{"id": 1, "changes": [{
        "kind": "scene", "target": "北港", "before": "", "after": "入夜",
        "reason": "船离岸"}]}], scene=SCENE_NO_MAP)
    public = pw.project_public(scene_objects, [])
    assert public is not None and "places" not in public
    # 落库形状的键集 = 批次 3 之前的老 6 键
    assert set(pw.to_payload(state)) == {"version", "objects", "ledger",
                                         "checkpoint", "turn_count", "dropped"}


def test_places_live_at_the_top_level_with_normalized_edges():
    state = pw.aggregate([{"id": 1, "changes": []}], scene=SCENE_MAP)
    places = state.places
    assert set(places.nodes) == {"北港", "码头", "镇上"}
    # 反向边补齐（无向图）：北港 — 码头 — 镇上 是一条链
    assert places.nodes["码头"].neighbors == ("北港", "镇上")
    assert places.nodes["北港"].neighbors == ("码头",)
    assert places.nodes["镇上"].neighbors == ("码头",)
    assert places.adjacency == "declared"
    assert places.current == "北港"
    payload = pw.to_payload(state)
    assert "places" in payload                        # 新顶层键，不是 objects 的新 kind
    assert set(payload["places"]) == {"current", "nodes", "moves", "spent",
                                      "adjacency", "budget", "origin"}
    assert "places" not in payload["objects"]
    assert payload["places"]["moves"] == []


def test_undeclared_neighbors_fall_back_to_fully_connected():
    scene = {**SCENE_NO_MAP, "place_nodes": [
        {"name": "北港"}, {"name": "码头"}]}
    places = pw.aggregate([{"id": 1, "changes": []}], scene=scene).places
    assert places.adjacency == "fallback_fully_connected"
    assert places.nodes["北港"].neighbors == ()       # 不发明边
    assert pw.render_for_prompt(
        pw.aggregate([{"id": 1, "changes": []}], scene=scene))["places"]["adjacency"] \
        == "fallback_fully_connected"


def _move_turn(tid, to, cost=1, reason="走过去"):
    return {"id": tid, "changes": [], "move": {"to": to, "cost": cost, "reason": reason}}


def test_move_is_applied_current_and_spent():
    state = pw.aggregate([_move_turn(1, "码头", 2), _move_turn(2, "镇上", 1)],
                         scene=SCENE_MAP)
    assert state.places.current == "镇上"
    assert state.places.spent == 3
    assert [m.to for m in state.places.moves] == ["码头", "镇上"]
    assert all(m.accepted for m in state.places.moves)
    assert state.places.moves[0].origin_from == "北港"
    assert state.places.moves[1].origin_from == "码头"
    assert pw.render_for_prompt(state)["places"]["current"] == "镇上"
    # 落库往返
    again = pw.from_payload(pw.to_payload(state))
    assert again.places.current == "镇上" and again.places.spent == 3
    assert [m.to for m in again.places.moves] == ["码头", "镇上"]


@pytest.mark.parametrize("turn,code", [
    (_move_turn(1, "不存在的地方"), "unknown_place"),
    (_move_turn(1, "码头", 0), "malformed_move"),
    (_move_turn(1, "码头", 9), "malformed_move"),
    (_move_turn(1, "", 1), "malformed_move"),
])
def test_move_rejections_keep_current(turn, code):
    state = pw.aggregate([turn], scene=SCENE_MAP)
    assert state.places.current == "北港"
    assert state.places.spent == 0
    log = state.places.moves[0]
    assert log.accepted is False and log.reject_reason.startswith(code)


def test_move_not_adjacent_is_rejected_unless_fallback():
    state = pw.aggregate([_move_turn(1, "镇上")], scene=SCENE_MAP)     # 北港 → 镇上 不相邻
    assert state.places.current == "北港"
    assert state.places.moves[0].reject_reason.startswith("not_adjacent")
    fallback = {**SCENE_NO_MAP, "place_nodes": [{"name": "北港"}, {"name": "镇上"}]}
    jumped = pw.aggregate([_move_turn(1, "镇上")], scene=fallback)
    assert jumped.places.current == "镇上"                            # 兜底全联通可走


def test_move_budget_and_secret_rejections():
    scene = copy.deepcopy(SCENE_MAP)
    scene["engine_cards"].append({"id": 9, "kind": "rule", "title": "宵禁",
                                  "fields": {"移动预算": 2}})
    ok = pw.aggregate([_move_turn(1, "码头", 1), _move_turn(2, "镇上", 1)], scene=scene)
    assert ok.places.current == "镇上" and ok.places.spent == 2
    over = pw.aggregate([_move_turn(1, "码头", 1), _move_turn(2, "镇上", 1),
                         _move_turn(3, "码头", 1)], scene=scene)
    assert over.places.current == "镇上"                              # 第三条被拒，current 不变
    assert over.places.moves[-1].reject_reason.startswith("move_budget_exhausted")

    secret = "秋的女儿在城南"
    leaky = pw.aggregate([_move_turn(1, "码头", 1, f"因为{secret}")],
                         scene=SCENE_MAP, secrets=[secret])
    assert leaky.places.current == "北港"
    assert leaky.places.moves[0].reject_reason.startswith("move_contains_secret")
    # 被拒的移动留痕里**不能**留着秘密（见 B5-O1：xfail 用例专门记这条）
    assert secret not in json.dumps(pw.render_for_prompt(leaky), ensure_ascii=False)


@pytest.mark.xfail(
    reason="KNOWN-DEFECT(P3)：`move_contains_secret` 命中时 `MoveLog.reason`（与 `to`）"
           "仍原样落库，随 `world_state.places.moves` 回给前端——与 R7 的「被拒条目"
           "逐字段脱敏」口径不一致（不进提示词，故 P3）。",
    strict=False,
)
def test_rejected_move_does_not_keep_the_secret_in_the_move_log():
    secret = "秋的女儿在城南"
    leaky = pw.aggregate([_move_turn(1, "码头", 1, f"因为{secret}")],
                         scene=SCENE_MAP, secrets=[secret])
    assert leaky.places.moves[0].reject_reason.startswith("move_contains_secret")
    assert secret not in json.dumps(pw.to_payload(leaky), ensure_ascii=False)


def test_no_map_ignores_move_declarations_entirely():
    state = pw.aggregate([_move_turn(1, "码头")], scene=SCENE_NO_MAP)
    assert state.places.nodes == {}
    assert state.places.moves == ()
    assert "places" not in pw.to_payload(state)


def test_moves_cap_at_the_limit_and_branch_isolation():
    state = pw.aggregate([_move_turn(1, "码头", 1), _move_turn(2, "镇上", 1),
                          _move_turn(3, "北港", 1)], scene=SCENE_MAP)
    left = state
    right = pw.aggregate([_move_turn(1, "码头", 1)], scene=SCENE_MAP)
    assert left.places.current == "镇上" and right.places.current == "码头"
    assert left.places.moves[-1].accepted is False       # 镇上 → 北港 不相邻
    assert left.places.moves[-1].reject_reason.startswith("not_adjacent")
    many = pw.aggregate([_move_turn(i, "码头" if i % 2 else "北港", 0) for i in range(1, 26)],
                        scene=SCENE_MAP)
    assert len(many.places.moves) == pw.PLACES_MOVES_LIMIT


def test_place_rule_only_when_map_is_declared():
    assert theatre._place_rule(pw.Places()) == ""
    fallback = pw.aggregate([{"id": 1, "changes": []}],
                            scene={**SCENE_NO_MAP, "place_nodes": [{"name": "北港"}]}).places
    assert theatre._place_rule(fallback) == ""            # 兜底态不下发约束
    declared = pw.aggregate([{"id": 1, "changes": []}], scene=SCENE_MAP).places
    rule = theatre._place_rule(declared)
    assert "move" in rule and "neighbours" in rule and "相邻" in rule


def test_seed_for_inherit_carries_places_without_moves():
    state = pw.aggregate([_move_turn(1, "码头", 2)], scene=SCENE_MAP)
    seed = pw.seed_for_inherit(state, from_turn_id=1, chapter=2, from_chapter=1)
    assert seed["places"]["current"] == "码头"
    assert seed["places"]["moves"] == []
    assert set(seed["places"]) == {"current", "nodes", "moves", "spent",
                                   "adjacency", "budget", "origin"}
    # 继承后的下一场从 seed 恢复（不从零开始）
    nxt = pw.aggregate([], scene=SCENE_MAP,
                       prior=pw.from_payload(seed))
    assert nxt.places.current == "码头" and nxt.places.spent == 2
    assert nxt.places.moves == ()                          # 留痕不继承


def test_result_move_is_optional_and_bounded():
    base = dict(consequence="灯灭了", hook="谁换的灯芯", end=False, changes=[])
    assert theatre.Result.model_validate(base).move is None
    got = theatre.Result.model_validate({**base, "move": {"to": "码头", "cost": 2}})
    assert got.move.to == "码头" and got.move.cost == 2 and got.move.reason == ""
    for bad in ({"to": "码头", "cost": 0}, {"to": "码头", "cost": 6},
                {"to": "码头", "cost": "1"}):
        with pytest.raises(Exception):
            theatre.Result.model_validate({**base, "move": bad})


# ── 四、C9/C10-a：提案入口 + 分卷级门禁 ──────────────────────────────────

VOLS = [
    {"title": "雨夜", "start": 1, "end": 3, "goal": "把他逼回渡口", "turn": "只剩一张旧船票"},
    {"title": "旧约", "start": 4, "end": 6, "goal": "让两段回忆对不上", "turn": "他说法变了三次"},
    {"title": "收束", "start": 7, "end": 8, "goal": "逼他选一边", "turn": "渡口交给新人"},
]
GOOD = {"answer": "先给一版方向。",
        "overview": {"premise": "一个人回到渡口等一个不会来的约定。",
                     "synopsis": "他翻出旧船票回到十七年前的渡口，船夫说法一次比一次不同。",
                     "ending": "他接过船篙。"},
        "volumes": VOLS}


def test_proposal_gate_pass_warn_block():
    ok = proposal_lib.proposal_gate(proposal_lib.parse_proposal(json.dumps(GOOD, ensure_ascii=False)))
    assert ok["status"] == "pass" and ok["blocking"] == [] and ok["warnings"] == []
    assert ok["source"] == "proposal_gate_v1"

    warn_payload = copy.deepcopy(GOOD)
    warn_payload["overview"]["ending"] = warn_payload["overview"]["synopsis"]   # 结局复述简介
    warn = proposal_lib.proposal_gate(
        proposal_lib.parse_proposal(json.dumps(warn_payload, ensure_ascii=False)))
    assert warn["status"] == "warn" and warn["blocking"] == [] and warn["warnings"]
    assert any("复述" in item for item in warn["warnings"])

    dup_payload = copy.deepcopy(GOOD)
    dup_payload["volumes"][1]["goal"] = dup_payload["volumes"][0]["goal"]
    dup_payload["volumes"][1]["turn"] = dup_payload["volumes"][0]["turn"]
    dup_payload["volumes"][1]["title"] = dup_payload["volumes"][0]["title"]
    block = proposal_lib.proposal_gate(
        proposal_lib.parse_proposal(json.dumps(dup_payload, ensure_ascii=False)))
    assert block["status"] == "block" and block["blocking"]


def test_title_regex_only_recognizes_chapter_titles():
    """偏离 3 的前提核实：`outline_qa.titles._TITLE_RE` 只认「第N章《…》」。"""
    from app.outline_qa import titles

    assert titles._TITLE_RE.search("第3章《雨夜》") is not None
    assert titles._TITLE_RE.search("第3卷《雨夜》") is None
    # 所以门禁里标题检查单独用「第N章《卷名》」行——喂卷号它解析不出标题
    issues = titles.check_titles(["第1卷《雨夜》", "第4卷《雨夜》"])
    assert issues == []


# ── HTTP 夹具：deslop 豁免/再跑 + 提案 accept 门禁 + story-room propose ──


@pytest.fixture
def env(monkeypatch):
    engine_ = create_engine("sqlite://", poolclass=StaticPool,
                            connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine_)
    factory = sessionmaker(engine_)
    with factory.begin() as db:
        db.add_all([
            Project(id=1, title="夜渡", premise="摆渡人失踪", plot_bible={},
                    outline=[], target_length=20000),
            Generation(id=1, project_id=1, segment_no=1, chapter_range="第1章",
                       text=DASH_TEXT, summary="旧摘要", quality_json="{}"),
        ])
    app = FastAPI()
    app.include_router(deslop_router.router)
    app.include_router(proposal_router.router)
    app.include_router(story_router.router)

    def dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dep
    provider = _Provider(["他看向门口——灯灭了。\n她盯着窗户——雨停了。"] * 6)
    import app.llm.provider as provider_module

    monkeypatch.setattr(provider_module, "get_llm_provider", lambda: provider)
    monkeypatch.setattr(provider_module, "get_assistant_provider", lambda: provider)
    monkeypatch.setattr(story_router, "get_assistant_provider", lambda: provider,
                        raising=False)
    monkeypatch.setattr(story_router, "get_llm_provider", lambda: provider,
                        raising=False)
    jobs: list = []
    monkeypatch.setattr(story_router, "run_deep_story_plan_job",
                        lambda job_id, pid: jobs.append((job_id, pid)))
    with TestClient(app) as http:
        yield http, factory, provider, jobs
    engine_.dispose()


def test_exemptions_endpoint_contract(env):
    http, factory, _, _ = env
    got = http.get("/api/projects/1/deslop-exemptions")
    assert got.status_code == 200
    body = got.json()
    assert body["exemptions"] == []
    assert len(body["rules"]) == 35                       # 规则清单带 id + label
    assert {"id", "label", "category", "severity"} <= set(body["rules"][0])
    assert any(item["id"] == "p_dash" and item["label"] == "破折号过密"
               for item in body["rules"])

    put = http.put("/api/projects/1/deslop-exemptions",
                   json={"exemptions": ["p_dash", "p_gaze", "p_dash"]})
    assert put.status_code == 200
    assert put.json()["exemptions"] == ["p_dash", "p_gaze"]      # 去重、保序
    assert http.get("/api/projects/1/deslop-exemptions").json()["exemptions"] == [
        "p_dash", "p_gaze"]
    with factory() as db:
        assert db.get(Project, 1).plot_bible["ai_flavor_exemptions"] == ["p_dash", "p_gaze"]

    assert http.put("/api/projects/1/deslop-exemptions",
                    json={"exemptions": ["凝视动作密集"]}).status_code == 422  # label 不算
    too_many = [r["id"] for r in body["rules"][:9]]
    assert http.put("/api/projects/1/deslop-exemptions",
                    json={"exemptions": too_many}).status_code == 422
    assert http.put("/api/projects/1/deslop-exemptions", json={"exemptions": ["p_dash"]},
                    headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert http.put("/api/projects/9/deslop-exemptions",
                    json={"exemptions": []}).status_code == 404


def test_deslop_rerun_refuses_project_off_and_stale_version(env, monkeypatch):
    http, factory, _, _ = env
    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "report")
    monkeypatch.setattr(settings, "deslop_min_hits", 1)
    monkeypatch.setattr(settings, "deslop_gaze_max", 99)
    monkeypatch.setattr(settings, "deslop_max_rounds", 1)

    stale = http.post("/api/projects/1/generations/1/deslop-rerun",
                      json={"expected_text_version": text_version("别的正文")})
    assert stale.status_code == 409

    with factory.begin() as db:
        db.get(Project, 1).plot_bible = {"deslop_mode": "off"}
    off = http.post("/api/projects/1/generations/1/deslop-rerun",
                    json={"expected_text_version": text_version(DASH_TEXT)})
    assert off.status_code == 409
    assert "关闭" in off.json()["detail"]
    assert http.post("/api/projects/9/generations/1/deslop-rerun",
                     json={"expected_text_version": text_version(DASH_TEXT)}).status_code == 404


def test_deslop_rerun_rewrites_marks_summary_stale_and_keeps_original(env, monkeypatch):
    http, factory, provider, _ = env
    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "report")   # 手动再跑要越过 report
    monkeypatch.setattr(settings, "deslop_min_hits", 1)
    monkeypatch.setattr(settings, "deslop_gaze_max", 99)
    monkeypatch.setattr(settings, "deslop_max_rounds", 1)

    response = http.post("/api/projects/1/generations/1/deslop-rerun",
                         json={"expected_text_version": text_version(DASH_TEXT)})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] is True and body["summary_stale"] is True
    assert body["deslop"]["summary_stale"] is True
    assert body["deslop"]["original_text"] == DASH_TEXT      # 首次写入原稿
    assert body["deslop"]["original_summary"] == "旧摘要"
    assert body["deslop"]["restored"] is False
    assert body["deslop"]["rerun"]["count"] == 1
    assert body["deslop"]["rerun"]["before_text_version"] == text_version(DASH_TEXT)
    assert provider.summarize_calls == 0                     # U2：不重算摘要
    with factory() as db:
        gen = db.get(Generation, 1)
        assert gen.text != DASH_TEXT and "看向" in gen.text and gen.text.count("盯着") == 1
        assert gen.summary == "旧摘要"                        # 摘要没被改
        quality = json.loads(gen.quality_json)
        assert quality["deslop"]["rerun"]["count"] == 1
        assert quality["deslop"]["rounds"] == 1

    # 再跑一次：原稿仍是**第一次**动手前的正文，rerun.count 递增
    provider.replies = ["他看向门口——灯灭了。\n她望向窗户——雨停了。"] * 4
    with factory() as db:
        current = db.get(Generation, 1).text
    again = http.post("/api/projects/1/generations/1/deslop-rerun",
                      json={"expected_text_version": text_version(current)})
    assert again.status_code == 200, again.text
    second = again.json()["deslop"]
    assert second["rerun"]["count"] == 2
    assert second["original_text"] == DASH_TEXT               # 原稿不被覆盖
    assert len(second["rerun"]["passes"]) == 2


def test_deslop_rerun_without_any_applied_round_writes_nothing(env, monkeypatch):
    http, factory, provider, _ = env
    monkeypatch.setattr(settings, "deslop_enabled", True)
    monkeypatch.setattr(settings, "deslop_mode", "report")
    monkeypatch.setattr(settings, "deslop_min_hits", 1)
    monkeypatch.setattr(settings, "deslop_max_rounds", 1)
    monkeypatch.setattr(settings, "deslop_gaze_max", 99)
    provider.replies = [DASH_TEXT] * 4                       # 模型原样吐回 → 护栏拒绝
    response = http.post("/api/projects/1/generations/1/deslop-rerun",
                         json={"expected_text_version": text_version(DASH_TEXT)})
    assert response.status_code == 200
    assert response.json()["applied"] is False
    with factory() as db:
        gen = db.get(Generation, 1)
        assert gen.text == DASH_TEXT
        assert gen.quality_json == "{}"                      # 一字未写


def _proposal_row(db, payload):
    """直接落一条 pending 提案（省掉模型调用）。"""
    proposal = proposal_lib.parse_proposal(json.dumps(payload, ensure_ascii=False))
    row = AssistantMessage(
        project_id=1, kind=proposal_lib.KIND, role="assistant",
        text=proposal.answer[:4000], dedupe_key="outline-proposal:" + uuid4().hex,
        payload={"signature": "s", "status": "pending", "base_fingerprint": "",
                 "answer": proposal.answer,
                 "overview": proposal.overview.model_dump(),
                 "volumes": [v.model_dump() for v in proposal.volumes],
                 "violations": [], "attempts": 1, "truncated": False,
                 "chars": proposal_lib.proposal_chars(proposal),
                 "synthesized_timeline": True, "parent_proposal_id": None,
                 "source": "http", "created_at": "2026-12-26T00:00:00Z"},
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    fp = story.fingerprint(db.get(Project, 1), None)
    data = dict(row.payload)
    data["base_fingerprint"] = fp
    row.payload = data
    db.commit()
    return row.id, fp


def test_accept_deep_blocked_by_gate_keeps_pending(env):
    http, factory, _, jobs = env
    dup = copy.deepcopy(GOOD)
    dup["volumes"][1]["goal"] = dup["volumes"][0]["goal"]
    dup["volumes"][1]["turn"] = dup["volumes"][0]["turn"]
    dup["volumes"][1]["title"] = dup["volumes"][0]["title"]
    with factory() as db:
        oid, fp = _proposal_row(db, dup)
    blocked = http.post(f"/api/projects/1/outline-proposals/{oid}/accept",
                        json={"base_fingerprint": fp, "deep": True})
    assert blocked.status_code == 409
    assert "门禁" in blocked.json()["detail"]
    assert jobs == []                                        # 没排深入构造
    with factory() as db:
        row = db.get(AssistantMessage, oid)
        assert row.payload["status"] == "pending"             # 提案没被消费
        assert "gate" not in row.payload
    # 门禁不拦快速粗纲（不跑深构造，没有门禁的意义）
    quick = http.post(f"/api/projects/1/outline-proposals/{oid}/accept",
                      json={"base_fingerprint": fp, "deep": False})
    assert quick.status_code == 200


def test_accept_deep_records_gate_when_pass(env):
    http, factory, _, jobs = env
    with factory() as db:
        oid, fp = _proposal_row(db, GOOD)
    ok = http.post(f"/api/projects/1/outline-proposals/{oid}/accept",
                   json={"base_fingerprint": fp, "deep": True})
    assert ok.status_code == 200, ok.text
    assert jobs and jobs[0][1] == 1
    with factory() as db:
        row = db.get(AssistantMessage, oid)
        assert row.payload["gate"]["status"] == "pass"
        assert row.payload["status"] == "pending"             # 成功才置 accepted


def test_story_plan_propose_mode_writes_two_rows_and_detail_carries_proposal(env):
    http, factory, provider, _ = env
    provider.replies = [json.dumps(GOOD, ensure_ascii=False)] * 4
    with factory() as db:
        fp = story.fingerprint(db.get(Project, 1), None)
    body = {"base": fp, "request_id": uuid4().hex, "message": "先出方向",
            "mode": "propose"}
    response = http.post("/api/projects/1/story-room", json=body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["proposal"] is not None
    assert data["proposal"]["status"] == "pending"
    assert set(data["proposal"]["overview"]) == {"premise", "synopsis", "ending"}
    with factory() as db:
        kinds = [row.kind for row in db.scalars(select(AssistantMessage).where(
            AssistantMessage.project_id == 1)).all()]
        assert kinds.count("outline_proposal") == 1 and kinds.count("story_turn") == 1
        story_row = db.scalar(select(AssistantMessage).where(
            AssistantMessage.kind == "story_turn"))
        assert story_row.payload["proposal_id"] == data["proposal"]["id"]
        assert story_row.payload["mode"] == "propose"
        assert list(db.get(Project, 1).outline or []) == []   # 不动大纲
    # 提案态不写 story_active（V3）
    with factory() as db:
        assert db.scalars(select(AssistantMessage).where(
            AssistantMessage.kind == "story_active")).all() == []


def test_story_plan_propose_rejects_section_plan_and_discussion(env):
    http, factory, provider, _ = env
    with factory() as db:
        fp = story.fingerprint(db.get(Project, 1), None)
    base = {"base": fp, "request_id": uuid4().hex, "mode": "propose"}
    assert http.post("/api/projects/1/story-room",
                     json={**base, "message": "x", "section": "overview"}).status_code == 422
    assert http.post("/api/projects/1/story-room",
                     json={**base, "message": "想先讨论一下要不要写这个方向"}).status_code == 422
    # 幂等：同一 request_id 重放返回同一轮
    key = uuid4().hex
    provider.replies = [json.dumps(GOOD, ensure_ascii=False)] * 4
    first = http.post("/api/projects/1/story-room",
                      json={**base, "request_id": key, "message": "先出方向"})
    again = http.post("/api/projects/1/story-room",
                      json={**base, "request_id": key, "message": "先出方向"})
    assert first.status_code == again.status_code == 200
    assert first.json()["id"] == again.json()["id"]


def test_turn_extra_field_still_forbidden_with_propose_mode():
    """`Turn` 是 extra=forbid：新 mode 值不会让多余字段悄悄通过。"""
    from app.routers.story_plan import Turn

    with pytest.raises(Exception):
        Turn.model_validate({"base": "a" * 64, "request_id": "req-12345678",
                             "message": "x", "mode": "propose", "proposal_id": 1})
    ok = Turn.model_validate({"base": "a" * 64, "request_id": "req-12345678",
                              "message": "x", "mode": "propose"})
    assert ok.mode == "propose"


# ── 五、T5.5 P4 三条 ────────────────────────────────────────────────────


def test_b4_o2_clean_generate_returns_empty_violations():
    dirty = copy.deepcopy(GOOD)
    dirty["volumes"][0]["goal"] = "第3章分手"
    provider = _Provider([json.dumps(dirty, ensure_ascii=False),
                          json.dumps(GOOD, ensure_ascii=False)])
    proposal, info = proposal_lib.generate(provider, {"作品": ["夜渡"]})
    assert info["truncated"] is False
    assert info["violations"] == []                        # 不再残留上一轮的违规
    assert proposal.volumes[0].goal == GOOD["volumes"][0]["goal"]


def test_b3_o2_warning_skips_empty_reasons():
    rounds = [{"id": 1, "player": "秋", "changes": [{"kind": "item", "target": "x"}] * 4,
               "dropped": [{}, {}, {}]}]
    warning = theatre.world_state_warning(rounds)
    assert warning.startswith("上一轮有 3 条状态变化未通过校验。")
    assert "；" not in warning and "：" not in warning.split("。")[0]
