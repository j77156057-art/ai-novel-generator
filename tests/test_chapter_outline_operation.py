"""章纲编辑卡（2026-12-08 补写）的契约回归。

守四件事：

1. 单章改写提卡时，body 带 confirm=True 与**提卡时**的项目指纹 —— 用户确认
   期间设定若被改过，后端会 409 stale，而不是拿旧章纲覆盖新设定；
2. 提卡前先跑写入侧同一份校验：不通过就说明原因，不构造必然 422 的卡；
3. 清空章纲是 DELETE，指纹走 query（端点就是这么定义的）；
4. 短篇没有章：直接说明，不提卡。
"""

from __future__ import annotations

import pytest

from app.agents.registry import invoke_tool
from app.db import Base, SessionLocal, engine
from app.models import Project


@pytest.fixture(autouse=True)
def _clean_state():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


def _project(db, *, outline=None, work_type: str = "serial") -> Project:
    proj = Project(
        title="章纲提卡测试项目",
        target_length=5000,
        mode="quick",
        status="created",
        generation_length=3000,
        premise="一个雨夜的悬疑故事。",
        outline=outline,
        work_type=work_type,
    )
    db.add(proj)
    db.commit()
    db.refresh(proj)
    return proj


def _propose(db, project_id: int, key: str, params: dict) -> dict:
    return invoke_tool(
        "propose_operation",
        db=db,
        project_id=project_id,
        action_key=key,
        params=params,
    )


def test_valid_chapter_edit_builds_put_card_with_fingerprint():
    db = SessionLocal()
    try:
        proj = _project(db, outline=[
            "第1章《起点》：陈默在雨夜捡到一枚铜镜。",
            "第2章《验证》：他去找修表匠辨认铜镜的年份。",
        ])
        res = _propose(db, proj.id, "chapter_outline_edit", {
            "chapter": 2,
            "entry": "第2章《验证》：陈默带着铜镜去找修表匠，确认年份不对。",
        })
    finally:
        db.close()

    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "chapter_outline_put"
    assert card["method"] == "PUT"
    assert card["endpoint"].endswith("/chapter-outline/2")
    assert card["body"]["confirm"] is True
    assert card["body"]["expected_fingerprint"]
    assert "第2章《验证》" in card["body"]["entry"]
    # 旧章纲要一起给人看：用户要判断「这次改动到底改了什么」
    assert "修表匠" in card["detail"]["old_entry"]


def test_invalid_chapter_returns_note_instead_of_card():
    db = SessionLocal()
    try:
        proj = _project(db, outline=["第1章《起点》：陈默捡到铜镜。"])
        bad_chapter = _propose(db, proj.id, "chapter_outline_edit", {
            "chapter": 0, "entry": "第1章《起点》：随便写点。",
        })
        empty_entry = _propose(db, proj.id, "chapter_outline_edit", {
            "chapter": 1, "entry": "   ",
        })
    finally:
        db.close()

    assert bad_chapter["ok"] is False
    assert "章号" in bad_chapter["note"]
    assert empty_entry["ok"] is False
    assert "不能为空" in empty_entry["note"]


def test_remove_chapter_builds_delete_card_with_query_fingerprint():
    db = SessionLocal()
    try:
        proj = _project(db, outline=["第1章《起点》：陈默捡到铜镜。"])
        res = _propose(db, proj.id, "chapter_outline_remove", {"chapter": 1})
    finally:
        db.close()

    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "chapter_outline_remove"
    assert card["method"] == "DELETE"
    assert "expected_fingerprint=" in card["endpoint"]
    # 破坏性：前端据此要求输入确认词
    assert card["detail"]["destructive"] is True
    assert card["detail"]["confirm_phrase"]


def test_remove_empty_chapter_is_refused():
    db = SessionLocal()
    try:
        proj = _project(db, outline=["第1章《起点》：陈默捡到铜镜。", ""])
        res = _propose(db, proj.id, "chapter_outline_remove", {"chapter": 2})
    finally:
        db.close()

    assert res["ok"] is False
    assert "本来就是空" in res["note"]


def test_short_work_has_no_chapters():
    db = SessionLocal()
    try:
        proj = _project(db, outline=None, work_type="short")
        res = _propose(db, proj.id, "chapter_outline_edit", {
            "chapter": 1, "entry": "第1章《起点》：陈默捡到铜镜。",
        })
    finally:
        db.close()

    assert res["ok"] is False
    assert "短篇" in res["note"]


def test_frontend_only_actions_are_still_refused():
    """密钥类操作即使被模型点名也不能提卡（放权没放到这里）。"""
    db = SessionLocal()
    try:
        proj = _project(db, outline=None)
        res = _propose(db, proj.id, "llm_config_save", {})
    finally:
        db.close()

    assert res["ok"] is False
    assert res["policy"] == "frontend_only"
