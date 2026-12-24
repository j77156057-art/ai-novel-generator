# -*- coding: utf-8 -*-
"""阶段 C · 评测/回归看板验收测试（确定性指标 + 基线对比 + API 契约）。

口径：

* 指标：``evaluate_chapter`` 7 项（template_per_k / repetition_coverage /
  unique_sentence_ratio / dup20 / dialogue_ratio / avg_chars / avg_sentence_len），
  同一文本重复计算结果一致；重复文本的重复类指标严格高于干净文本；空文本不炸。
* 回归：仅方向性指标（lower / higher）朝坏方向**严格变差**才标；中性指标
  （dialogue_ratio / avg_chars / avg_sentence_len）只给 delta 不判回归；无基线不判。
* 落库：一次 ``run_eval`` 一条 ``eval_runs``（含逐章明细、聚合=各章均值、label 去空白并截 128）；
  同范围上一次评测为基线（scope=project 按项目、scope=all 独立），跨范围互不干扰；
  失败（项目不存在 LookupError / 没有正文 ValueError / 超上限）不落空记录。
* API：POST/GET 列表/GET 详情；404（项目/记录不存在）、400（无正文）、422（未知字段/越界）。
"""
from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import eval_board  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import EvalRun, Generation, Project  # noqa: E402

PREFIX = "eval-board-test"

CLEAN = (
    "他推开门，冷风灌进来，灯芯抖了一下。\n\n"
    "“你终于来了。”她把灯举高了些，照亮墙角那只旧木箱。\n\n"
    "窗外雨声落在铁皮棚上，一阵紧过一阵；他伸手拂去箱盖上的灰，指尖停在那道裂纹上。"
)
REPETITIVE = (
    "他推开门，屋里一片漆黑，冷风从门缝里灌了进来，吹得烛火猛地一晃。\n\n"
    "他推开门，屋里一片漆黑，冷风从门缝里灌了进来，吹得烛火猛地一晃。\n\n"
    "他推开门，屋里一片漆黑，冷风从门缝里灌了进来，吹得烛火猛地一晃。\n\n"
    "他推开门，屋里一片漆黑，冷风从门缝里灌了进来，吹得烛火猛地一晃。"
)
METRIC_KEYS = [
    "template_per_k",
    "repetition_coverage",
    "unique_sentence_ratio",
    "dup20",
    "dialogue_ratio",
    "avg_chars",
    "avg_sentence_len",
]
BACK = {
    "template_per_k": 1.0,
    "repetition_coverage": 0.2,
    "unique_sentence_ratio": 0.8,
    "dup20": 0.1,
    "dialogue_ratio": 0.3,
    "avg_chars": 3000.0,
    "avg_sentence_len": 18.0,
}


def _wipe(session) -> None:
    session.query(EvalRun).delete()
    pids = [
        int(pid)
        for (pid,) in session.query(Project.id)
        .filter(Project.title.like(f"{PREFIX}%"))
        .all()
    ]
    if pids:
        session.query(Generation).filter(Generation.project_id.in_(pids)).delete(
            synchronize_session=False
        )
        session.query(Project).filter(Project.id.in_(pids)).delete(synchronize_session=False)
    session.commit()


@pytest.fixture()
def db():
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    _wipe(session)
    try:
        yield session
    finally:
        _wipe(session)
        session.close()


def _seed(db, title: str, chapters: list[tuple[int, str]]) -> int:
    proj = Project(title=f"{PREFIX}-{title}", genre="都市")
    db.add(proj)
    db.commit()
    for segment_no, text in chapters:
        db.add(
            Generation(
                project_id=proj.id,
                segment_no=segment_no,
                text=text,
                chapter_range=f"第{segment_no}章",
            )
        )
    db.commit()
    return int(proj.id)


# ---------------------------------------------------------------------------
# 1) 指标计算
# ---------------------------------------------------------------------------


def test_evaluate_chapter_is_deterministic_and_direction_consistent():
    first = eval_board.evaluate_chapter(CLEAN)
    second = eval_board.evaluate_chapter(CLEAN)
    assert first == second
    assert list(first) == METRIC_KEYS
    assert [item["key"] for item in eval_board.metrics_meta()] == METRIC_KEYS
    for key in ("repetition_coverage", "unique_sentence_ratio", "dup20", "dialogue_ratio"):
        assert 0.0 <= first[key] <= 1.0
    assert first["avg_chars"] == float(len(CLEAN))
    assert first["avg_sentence_len"] > 0
    assert first["template_per_k"] >= 0

    rep = eval_board.evaluate_chapter(REPETITIVE)
    assert rep["repetition_coverage"] > first["repetition_coverage"]
    assert rep["dup20"] > first["dup20"]
    assert rep["unique_sentence_ratio"] <= first["unique_sentence_ratio"]


def test_evaluate_chapter_handles_empty_text():
    out = eval_board.evaluate_chapter("")
    assert out["avg_chars"] == 0.0 and out["avg_sentence_len"] == 0.0
    assert out["repetition_coverage"] == 0.0 and out["dialogue_ratio"] == 0.0


def test_aggregate_is_mean_of_chapters():
    a = {
        "template_per_k": 1.0, "repetition_coverage": 0.2, "unique_sentence_ratio": 0.8,
        "dup20": 0.1, "dialogue_ratio": 0.3, "avg_chars": 1000.0, "avg_sentence_len": 18.0,
    }
    b = {
        "template_per_k": 3.0, "repetition_coverage": 0.4, "unique_sentence_ratio": 0.6,
        "dup20": 0.3, "dialogue_ratio": 0.5, "avg_chars": 3000.0, "avg_sentence_len": 22.0,
    }
    out = eval_board.aggregate([a, b])
    assert out == {
        "template_per_k": 2.0, "repetition_coverage": 0.3, "unique_sentence_ratio": 0.7,
        "dup20": 0.2, "dialogue_ratio": 0.4, "avg_chars": 2000.0, "avg_sentence_len": 20.0,
    }
    assert eval_board.aggregate([]) == {key: 0.0 for key in out}


# ---------------------------------------------------------------------------
# 2) 回归判定
# ---------------------------------------------------------------------------


def test_regressions_follow_direction_and_ignore_neutral():
    cur = {
        "template_per_k": 1.5, "repetition_coverage": 0.1, "unique_sentence_ratio": 0.7,
        "dup20": 0.1, "dialogue_ratio": 0.5, "avg_chars": 2800.0, "avg_sentence_len": 18.0,
    }
    reg = eval_board.find_regressions(cur, BACK)
    assert {r["metric"] for r in reg} == {"template_per_k", "unique_sentence_ratio"}
    # 中性指标（对白占比 / 字数 / 句长）变化不判回归
    assert "dialogue_ratio" not in {r["metric"] for r in reg}
    for item in reg:
        assert set(item) == {"metric", "label", "direction", "baseline", "current", "delta"}
    tpl = next(r for r in reg if r["metric"] == "template_per_k")
    assert tpl["delta"] == pytest.approx(0.5)
    assert tpl["baseline"] == 1.0 and tpl["current"] == 1.5
    assert eval_board.find_regressions(cur, None) == []
    assert eval_board.find_regressions(BACK, BACK) == []
    delta = eval_board.compute_delta(cur, BACK)
    assert delta["template_per_k"] == pytest.approx(0.5)
    assert delta["dialogue_ratio"] == pytest.approx(0.2)
    assert eval_board.compute_delta(cur, None) == {key: None for key in BACK}


# ---------------------------------------------------------------------------
# 3) 落库：首次评测、基线、回归、范围隔离、错误条件
# ---------------------------------------------------------------------------


def test_run_eval_persists_run_and_details(db):
    pid = _seed(db, "persist", [(1, CLEAN), (2, CLEAN + "\n\n夜色更深了。")])
    run = eval_board.run_eval(db, project_id=pid, label="  首次  ")
    assert run["scope"] == "project" and run["project_id"] == pid
    assert run["project_title"] == f"{PREFIX}-persist"
    assert run["label"] == "首次"
    assert run["chapters"] == 2
    assert run["baseline_run_id"] is None
    assert set(run["metrics"]) == set(BACK)
    assert [d["segment_no"] for d in run["details"]] == [1, 2]
    assert [d["chapter_range"] for d in run["details"]] == ["第1章", "第2章"]
    assert run["details"][0]["chars"] == len(CLEAN)
    mean_chars = sum(d["chars"] for d in run["details"]) / 2
    assert run["metrics"]["avg_chars"] == pytest.approx(mean_chars, abs=0.01)
    assert run["delta"] == {key: None for key in BACK}
    assert run["regressed"] == []
    assert [m["key"] for m in run["metrics_meta"]] == METRIC_KEYS
    row = db.get(EvalRun, run["id"])
    assert row is not None and row.chapters == 2 and row.metrics_json


def test_second_run_compares_baseline_and_flags_regressions(db):
    pid = _seed(db, "regress", [(1, CLEAN)])
    r1 = eval_board.run_eval(db, project_id=pid)
    base_rep = r1["metrics"]["repetition_coverage"]

    gen = (
        db.query(Generation)
        .filter(Generation.project_id == pid, Generation.segment_no == 1)
        .one()
    )
    gen.text = REPETITIVE
    db.commit()
    r2 = eval_board.run_eval(db, project_id=pid, label="变差")
    assert r2["baseline_run_id"] == r1["id"]
    reg_metrics = {item["metric"] for item in r2["regressed"]}
    assert {"repetition_coverage", "dup20"} <= reg_metrics
    assert r2["delta"]["repetition_coverage"] > 0
    assert r2["metrics"]["repetition_coverage"] > base_rep
    rep_item = next(i for i in r2["regressed"] if i["metric"] == "repetition_coverage")
    assert rep_item["baseline"] == base_rep
    assert rep_item["current"] == r2["metrics"]["repetition_coverage"]

    # 第三次：改回干净正文 → 基线是 r2，重复类指标改善不判回归
    gen.text = CLEAN + "\n\n她把灯放在箱盖上，坐了下来。"
    db.commit()
    r3 = eval_board.run_eval(db, project_id=pid, label="恢复")
    assert r3["baseline_run_id"] == r2["id"]
    assert r3["delta"]["repetition_coverage"] < 0
    assert "repetition_coverage" not in {item["metric"] for item in r3["regressed"]}
    assert "dup20" not in {item["metric"] for item in r3["regressed"]}


def test_scopes_have_independent_baselines(db):
    pa = _seed(db, "scope-a", [(1, CLEAN)])
    pb = _seed(db, "scope-b", [(1, REPETITIVE)])
    r_a = eval_board.run_eval(db, project_id=pa)
    r_b = eval_board.run_eval(db, project_id=pb)
    assert r_a["chapters"] == 1 and r_b["chapters"] == 1
    assert r_a["baseline_run_id"] is None and r_b["baseline_run_id"] is None
    r_a2 = eval_board.run_eval(db, project_id=pa)
    assert r_a2["baseline_run_id"] == r_a["id"]
    assert eval_board.get_run(db, r_b["id"])["baseline_run_id"] is None  # B 的基线不被 A 影响

    r_all1 = eval_board.run_eval(db)  # 全部项目
    assert r_all1["scope"] == "all" and r_all1["project_id"] is None
    assert r_all1["chapters"] == 2
    assert r_all1["baseline_run_id"] is None  # 与 project 范围分开
    r_all2 = eval_board.run_eval(db)
    assert r_all2["baseline_run_id"] == r_all1["id"]
    assert r_all2["project_id"] is None


def test_run_eval_error_conditions(db):
    with pytest.raises(LookupError):
        eval_board.run_eval(db, project_id=999999)
    empty_pid = _seed(db, "empty", [])
    with pytest.raises(ValueError) as ei:
        eval_board.run_eval(db, project_id=empty_pid)
    assert "没有可评测的正文" in str(ei.value)
    blank_pid = _seed(db, "blank", [(1, "   \n\n  ")])
    with pytest.raises(ValueError):
        eval_board.run_eval(db, project_id=blank_pid)
    assert db.query(EvalRun).count() == 0  # 失败不落空评测


def test_run_eval_caps_chapters_and_truncates_label(db, monkeypatch):
    pid = _seed(db, "cap", [(1, CLEAN)])
    monkeypatch.setattr(eval_board, "MAX_CHAPTERS", 0)
    with pytest.raises(ValueError) as ei:
        eval_board.run_eval(db, project_id=pid)
    assert "上限" in str(ei.value)
    monkeypatch.setattr(eval_board, "MAX_CHAPTERS", 2000)
    run = eval_board.run_eval(db, project_id=pid, label="x" * 200)
    assert len(run["label"]) == 128


def test_list_runs_and_get_run(db):
    pid = _seed(db, "list", [(1, CLEAN)])
    r1 = eval_board.run_eval(db, project_id=pid)
    r2 = eval_board.run_eval(db, project_id=pid)
    listed = eval_board.list_runs(db, limit=10)
    assert [r["id"] for r in listed["runs"]] == [r2["id"], r1["id"]]
    assert "details" not in listed["runs"][0]
    assert listed["runs"][0]["baseline_run_id"] == r1["id"]
    assert listed["runs"][0]["project_title"] == f"{PREFIX}-list"
    assert [m["key"] for m in listed["metrics_meta"]] == METRIC_KEYS
    assert eval_board.list_runs(db, limit=1)["runs"][0]["id"] == r2["id"]
    with pytest.raises(ValueError):
        eval_board.list_runs(db, limit=0)
    with pytest.raises(ValueError):
        eval_board.list_runs(db, limit=101)
    assert eval_board.get_run(db, r1["id"])["details"]
    assert eval_board.get_run(db, 999999) is None


# ---------------------------------------------------------------------------
# 4) HTTP 契约
# ---------------------------------------------------------------------------


def test_eval_api_contract(db):
    pid = _seed(db, "api", [(1, CLEAN), (2, REPETITIVE)])
    client = TestClient(app)

    created = client.post("/api/eval/runs", json={"project_id": pid, "label": "api"})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["scope"] == "project" and body["chapters"] == 2
    assert body["baseline_run_id"] is None and body["regressed"] == []
    assert len(body["details"]) == 2 and body["metrics_meta"]

    # 把第 1 章改成重复文本后再跑一次 → 相对基线出现重复类回归
    gen = (
        db.query(Generation)
        .filter(Generation.project_id == pid, Generation.segment_no == 1)
        .one()
    )
    gen.text = REPETITIVE
    db.commit()

    second = client.post("/api/eval/runs", json={"project_id": pid})
    assert second.status_code == 200, second.text
    b2 = second.json()
    assert b2["baseline_run_id"] == body["id"]
    assert "repetition_coverage" in {r["metric"] for r in b2["regressed"]}

    listed = client.get("/api/eval/runs?limit=5")
    assert listed.status_code == 200
    assert [r["id"] for r in listed.json()["runs"]][:2] == [b2["id"], body["id"]]
    assert listed.json()["metrics_meta"]

    detail = client.get(f"/api/eval/runs/{body['id']}")
    assert detail.status_code == 200 and detail.json()["id"] == body["id"]
    assert client.get("/api/eval/runs/999999").status_code == 404

    assert client.post("/api/eval/runs", json={"project_id": 999999}).status_code == 404
    empty_pid = _seed(db, "api-empty", [])
    assert client.post("/api/eval/runs", json={"project_id": empty_pid}).status_code == 400
    assert (
        client.post("/api/eval/runs", json={"project_id": pid, "label": "x" * 200}).status_code
        == 422
    )
    assert client.post("/api/eval/runs", json={"bogus": 1}).status_code == 422
    assert client.post("/api/eval/runs", json={"project_id": 0}).status_code == 422
    assert client.get("/api/eval/runs?limit=0").status_code == 422
    assert client.get("/api/eval/runs?limit=101").status_code == 422
