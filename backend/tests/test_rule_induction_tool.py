"""规则归纳工具化：写动作只能由助手提卡、用户确认后执行。

锁住五件事：
1. 目录里是 `propose_write`，不混进模型可直调的只读工具集；
2. 提卡前做确定性预检（参考语料 / 书目归属 / 故事底图 / 模型渠道 / 已有任务）；
3. 服务端自己补 novel_id、按书长算默认对数，模型只需给可选的 max_pairs；
4. 预检不通过时明确说原因，不提一张点了必然失败或空转的卡；
5. 状态查询只读、按项目参考书收敛，不跨项目。
"""
from __future__ import annotations

from app.agents.action_catalog import ACTIONS, match_actions, model_tool_names
from app.agents.pending_actions import PENDING_ACTION_KINDS, build_operation_card
from app.agents.registry import get_tool_registry
from app.db import Base, SessionLocal, engine
from app.models import Project, RawNovel

Base.metadata.create_all(bind=engine)


def _spec(key: str):
    return next(spec for spec in ACTIONS if spec.key == key)


def _new_project_with_novel(
    db, *, title: str = "参考书甲", job_status: str | None = None,
    job_updated_at: str | None = None,
) -> tuple[Project, RawNovel]:
    pipeline = None
    if job_status:
        job = {"status": job_status}
        if job_updated_at:
            job["updated_at"] = job_updated_at
        pipeline = {"rule_induction": job}
    novel = RawNovel(title=title, pipeline_json=pipeline)
    db.add(novel)
    db.commit()
    db.refresh(novel)
    project = Project(title="规则归纳测试", reference_novel_ids=[novel.id])
    db.add(project)
    db.commit()
    db.refresh(project)
    return project, novel


def _patch_ready(monkeypatch, *, chapters: int = 2) -> None:
    """满足归纳前置条件：有故事底图 + 有可用模型渠道。"""
    monkeypatch.setattr(
        "app.style.story_map.load_story_map",
        lambda db, novel_id: {
            "chapters": [{"index": i + 1} for i in range(chapters)]
        },
    )
    monkeypatch.setattr("app.llm.provider.get_llm_provider", lambda: object())


def _propose(db, project_id: int, params: dict | None = None) -> dict:
    return get_tool_registry().invoke(
        "propose_operation",
        db=db,
        project_id=project_id,
        action_key="rule_induction_start",
        params=params or {},
    )


def _status(db, project_id: int, **kwargs) -> dict:
    return get_tool_registry().invoke(
        "get_rule_induction_status", db=db, project_id=project_id, **kwargs,
    )


# ── 目录与契约 ──────────────────────────────────────────────────────


def test_rule_induction_is_proposable_not_model_tool():
    spec = _spec("rule_induction_start")
    assert spec.policy == "propose_write"
    assert spec.category == "write"
    assert spec.endpoint == "/api/projects/{project_id}/rule-induction"
    assert spec.method == "POST"
    assert spec.requires_confirmation is True
    assert "rule_induction_start" not in model_tool_names()

    keys = [item.key for item in match_actions("重新做一次规则归纳", limit=3)]
    assert keys[0] == "rule_induction_start"


def test_style_engine_run_is_proposable_not_model_tool():
    spec = _spec("style_engine_run")
    assert spec.policy == "propose_write"
    assert spec.category == "write"
    assert spec.endpoint == "/api/projects/{project_id}/style-engine/run"
    assert spec.method == "POST"
    assert spec.requires_confirmation is True
    assert "style_engine_run" not in model_tool_names()
    assert "style_engine_run" in PENDING_ACTION_KINDS
    keys = [item.key for item in match_actions("分析参考书", limit=3)]
    assert "style_engine_run" in keys


def test_style_engine_run_card_targets_project_novels():
    db = SessionLocal()
    try:
        project, novel = _new_project_with_novel(db)
        result = get_tool_registry().invoke(
            "propose_operation", db=db, project_id=project.id,
            action_key="style_engine_run", params={},
        )
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["kind"] == "style_engine_run"
        assert card["endpoint"] == (
            f"/api/projects/{project.id}/style-engine/run")
        assert card["body"] == {"novel_id": None, "force": False}
        assert card["detail"]["novel_ids"] == [novel.id]
    finally:
        db.close()


def test_style_engine_run_rejects_project_without_corpus():
    db = SessionLocal()
    try:
        project = Project(title="无参考语料", reference_novel_ids=[])
        db.add(project)
        db.commit()
        db.refresh(project)
        result = get_tool_registry().invoke(
            "propose_operation", db=db, project_id=project.id,
            action_key="style_engine_run", params={},
        )
        assert result["ok"] is False
        assert "参考语料" in result["note"]
    finally:
        db.close()


def test_induction_status_falls_back_to_pipeline_rules():
    db = SessionLocal()
    try:
        project, novel = _new_project_with_novel(db)
        novel.pipeline_json = {
            "status": "done",
            "rules": {"rules": 15, "passed": 1, "precision": 0.067, "written": 15},
            "story_map": {"chapters": 9},
        }
        db.commit()
        result = _status(db, project.id)
        item = result["items"][0]
        assert item["status"] == "done"
        assert item["source"] == "corpus_pipeline"
        assert item["rules"] == 15
        assert item["precision"] == 0.067
        assert item["chapters"] == 9
    finally:
        db.close()


def test_rule_induction_kind_is_registered():
    assert "rule_induction_start" in PENDING_ACTION_KINDS
    card = build_operation_card(
        kind="rule_induction_start",
        title="归纳写作规则",
        detail={"novel_id": 3},
        body={"novel_id": 3, "max_pairs": None, "background": True},
        path_params={"project_id": 7},
    )
    assert card["endpoint"] == "/api/projects/7/rule-induction"
    assert card["method"] == "POST"


# ── 正常提卡 ────────────────────────────────────────────────────────


def test_rule_induction_card_uses_first_novel_and_auto_pairs(monkeypatch):
    _patch_ready(monkeypatch)
    db = SessionLocal()
    try:
        project, novel = _new_project_with_novel(db)
        result = _propose(db, project.id)
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["kind"] == "rule_induction_start"
        assert card["endpoint"] == (
            f"/api/projects/{project.id}/rule-induction")
        assert card["body"] == {
            "novel_id": novel.id, "max_pairs": None, "background": True,
        }
        # 2 章 → induction_scale 的短书档：5 对正负例。
        assert card["detail"]["pairs"] == 5
        assert "参考书甲" in card["title"]
        assert "5 对正负例" in card["title"]
        assert card["detail"]["last_status"] == "not_started"
    finally:
        db.close()


def test_rule_induction_card_passes_max_pairs(monkeypatch):
    _patch_ready(monkeypatch)
    db = SessionLocal()
    try:
        project, novel = _new_project_with_novel(db)
        result = _propose(db, project.id, {"max_pairs": 8})
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["body"]["max_pairs"] == 8
        assert card["detail"]["pairs"] == 8
        assert "8 对正负例" in card["title"]
    finally:
        db.close()


# ── 预检拒绝 ────────────────────────────────────────────────────────


def test_rule_induction_rejects_project_without_corpus():
    db = SessionLocal()
    try:
        project = Project(title="无参考语料", reference_novel_ids=[])
        db.add(project)
        db.commit()
        db.refresh(project)
        result = _propose(db, project.id)
        assert result["ok"] is False
        assert "参考语料" in result["note"]
    finally:
        db.close()


def test_rule_induction_rejects_foreign_novel(monkeypatch):
    _patch_ready(monkeypatch)
    db = SessionLocal()
    try:
        project, _ = _new_project_with_novel(db)
        result = _propose(db, project.id, {"novel_id": 999999})
        assert result["ok"] is False
        assert "不属于本项目" in result["note"]
    finally:
        db.close()


def test_rule_induction_rejects_invalid_max_pairs(monkeypatch):
    _patch_ready(monkeypatch)
    db = SessionLocal()
    try:
        project, _ = _new_project_with_novel(db)
        result = _propose(db, project.id, {"max_pairs": 99})
        assert result["ok"] is False
        assert "1~20" in result["note"]
    finally:
        db.close()


def test_rule_induction_rejects_while_running(monkeypatch):
    _patch_ready(monkeypatch)
    db = SessionLocal()
    try:
        project, _ = _new_project_with_novel(db, job_status="running")
        result = _propose(db, project.id)
        assert result["ok"] is False
        assert "正在跑" in result["note"]
    finally:
        db.close()


def test_rule_induction_allows_rerun_when_previous_job_is_stale(monkeypatch):
    """进程被杀后状态会永远停在 running；超过阈值要允许重跑，不能永久拦住。"""
    _patch_ready(monkeypatch)
    from datetime import datetime, timedelta, timezone

    stale_at = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    db = SessionLocal()
    try:
        project, _ = _new_project_with_novel(
            db, job_status="running", job_updated_at=stale_at)
        result = _propose(db, project.id)
        assert result["ok"] is True, result
        assert result["pending_action"]["detail"]["stale_previous"] is True
    finally:
        db.close()


def test_rule_induction_rejects_without_story_map(monkeypatch):
    monkeypatch.setattr(
        "app.style.story_map.load_story_map", lambda db, novel_id: {})
    db = SessionLocal()
    try:
        project, _ = _new_project_with_novel(db)
        result = _propose(db, project.id)
        assert result["ok"] is False
        assert "故事底图" in result["note"]
    finally:
        db.close()


def test_rule_induction_rejects_without_model_channel(monkeypatch):
    _patch_ready(monkeypatch)

    class FakeFallback:
        pass

    monkeypatch.setattr(
        "app.llm.provider.LocalFallbackLLMProvider", FakeFallback)
    monkeypatch.setattr(
        "app.llm.provider.get_llm_provider", lambda: FakeFallback())
    db = SessionLocal()
    try:
        project, _ = _new_project_with_novel(db)
        result = _propose(db, project.id)
        assert result["ok"] is False
        assert "模型渠道" in result["note"]
    finally:
        db.close()


# ── 状态查询工具 ────────────────────────────────────────────────────


def test_rule_induction_status_is_model_visible_read_tool():
    spec = _spec("rule_induction_status")
    assert spec.policy == "auto_read"
    assert spec.read_tool == "get_rule_induction_status"
    assert "get_rule_induction_status" in model_tool_names()
    keys = [item.key for item in match_actions("规则归纳进度", limit=3)]
    assert keys[0] == "rule_induction_status"


def test_rule_induction_status_returns_all_reference_novels():
    db = SessionLocal()
    try:
        done = RawNovel(
            title="已完成书",
            pipeline_json={"rule_induction": {
                "status": "done",
                "chapters": 120,
                "max_pairs": 9,
                "updated_at": "2026-12-12T10:00:00+00:00",
                "result": {
                    "rules": 40, "passed": 25, "precision": 0.62,
                    "written": 20, "pairs": 9,
                },
            }},
        )
        fresh = RawNovel(title="没跑过书", pipeline_json=None)
        db.add_all([done, fresh])
        db.commit()
        db.refresh(done)
        db.refresh(fresh)
        project = Project(
            title="状态查询", reference_novel_ids=[done.id, fresh.id])
        db.add(project)
        db.commit()
        db.refresh(project)

        result = _status(db, project.id)
        assert result["status"] == "ok"
        assert result["count"] == 2
        assert result["running_count"] == 0
        by_id = {item["novel_id"]: item for item in result["items"]}
        assert by_id[done.id]["novel_title"] == "已完成书"
        assert by_id[done.id]["status"] == "done"
        assert by_id[done.id]["rules"] == 40
        assert by_id[done.id]["passed"] == 25
        assert by_id[done.id]["precision"] == 0.62
        assert by_id[fresh.id]["status"] == "not_started"
    finally:
        db.close()


def test_rule_induction_status_filters_by_novel_and_rejects_foreign():
    db = SessionLocal()
    try:
        mine = RawNovel(title="我的书")
        other = RawNovel(title="别人的书")
        db.add_all([mine, other])
        db.commit()
        db.refresh(mine)
        db.refresh(other)
        project = Project(title="过滤", reference_novel_ids=[mine.id])
        db.add(project)
        db.commit()
        db.refresh(project)

        denied = _status(db, project.id, novel_id=other.id)
        assert denied["status"] == "error"
        assert "不属于本项目" in denied["error"]

        allowed = _status(db, project.id, novel_id=mine.id)
        assert allowed["count"] == 1
        assert allowed["items"][0]["novel_id"] == mine.id
    finally:
        db.close()


def test_rule_induction_status_reports_failure_reason():
    db = SessionLocal()
    try:
        novel = RawNovel(
            title="失败书",
            pipeline_json={"rule_induction": {
                "status": "failed",
                "error": "没有可用的 LLM 渠道",
            }},
        )
        db.add(novel)
        db.commit()
        db.refresh(novel)
        project = Project(title="失败状态", reference_novel_ids=[novel.id])
        db.add(project)
        db.commit()
        db.refresh(project)

        result = _status(db, project.id)
        item = result["items"][0]
        assert item["status"] == "failed"
        assert "没有可用的 LLM 渠道" in item["error"]
    finally:
        db.close()
