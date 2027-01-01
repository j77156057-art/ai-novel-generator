"""人物个性 / 声纹卡的工具化。

2027-01-01 旧文风蒸馏引擎彻底删除：档案冲突体检/修复链
（`GET /style-narrative/conflicts`、`POST /style-narrative/repair`、
动作键 `style_conflicts` / `style_narrative_repair`、工具
`get_style_conflicts`、`app/style/narrative_conflicts.py`）全部消失，
原第 3 组「文风冲突只读 + 修复提卡」4 条用例与其 `_fake_conflicts`
辅助函数一并删除。

保留覆盖：
1. 两条只读工具（角色个性、声纹卡）能被模型看到并返回项目数据；
2. 两个写动作（保存个性、构建声纹卡）提卡前校验角色 / 参考书归属。
"""
from __future__ import annotations

from app.agents.action_catalog import ACTIONS, match_actions, model_tool_names
from app.agents.registry import get_tool_registry
from app.db import Base, SessionLocal, engine
from app.models import Project, RawNovel, StyleVoiceCard

import pytest

Base.metadata.create_all(bind=engine)


@pytest.fixture(autouse=True)
def _ensure_tables():
    """本文件直接用全局 engine（进程内共享同一临时库），不做 per-test 清库。

    别的测试模块的 autouse 清理可能在收集期之后 `drop_all`，此时仅靠 import 期
    的 `create_all` 会撞「no such table: projects」（跨模块顺序相关，实测复现）。
    这里每条用例前重建表结构（已有表时是 no-op），用例仍按 project_id 隔离自己的
    数据，断言口径不变。
    """
    Base.metadata.create_all(bind=engine)
    yield


def _spec(key: str):
    return next(spec for spec in ACTIONS if spec.key == key)


def _project(db, *, bible: dict | None = None,
             refs: list[int] | None = None) -> Project:
    project = Project(
        title="个性声纹测试",
        plot_bible=bible,
        reference_novel_ids=refs or [],
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _propose(db, project_id: int, key: str, params: dict) -> dict:
    return get_tool_registry().invoke(
        "propose_operation",
        db=db,
        project_id=project_id,
        action_key=key,
        params=params,
    )


def _read(db, tool: str, project_id: int, **kwargs) -> dict:
    return get_tool_registry().invoke(
        tool, db=db, project_id=project_id, **kwargs,
    )


# ── 角色个性 ────────────────────────────────────────────────────────


def test_persona_tools_are_model_visible():
    for key, tool in (
        ("persona_list", "list_project_personas"),
        ("voice_cards_list", "list_voice_cards"),
    ):
        assert _spec(key).policy == "auto_read"
        assert _spec(key).read_tool == tool
        assert tool in model_tool_names()
    keys = [item.key for item in match_actions("角色个性", limit=3)]
    assert keys[0] == "persona_list"


def test_persona_read_lists_and_filters():
    db = SessionLocal()
    try:
        project = _project(db, bible={"characters": [
            {"name": "张三", "role": "主角", "motivation": "活下去",
             "persona": {"说话方式": "短句", "来源": "user"}},
            {"name": "李四", "role": "配角", "persona": {}},
        ]})
        result = _read(db, "list_project_personas", project.id)
        assert result["status"] == "ok"
        assert result["count"] == 2
        assert len(result["items"]) == 2
        assert result["has_bible"] is True

        one = _read(db, "list_project_personas", project.id, name="张三")
        assert len(one["items"]) == 1
        assert one["items"][0]["persona"]["说话方式"] == "短句"
        assert one["items"][0]["source"] == "user"
    finally:
        db.close()


def test_persona_save_card_checks_character_and_fields():
    db = SessionLocal()
    try:
        project = _project(db, bible={"characters": [
            {"name": "张三", "persona": {"说话方式": "短句"}},
        ]})
        denied = _propose(db, project.id, "persona_save",
                          {"name": "王五", "persona": {"说话方式": "长句"}})
        assert denied["ok"] is False
        assert "没有角色" in denied["note"]

        empty = _propose(db, project.id, "persona_save",
                         {"name": "张三", "persona": {}})
        assert empty["ok"] is False
        assert "非空对象" in empty["note"]

        result = _propose(db, project.id, "persona_save", {
            "name": "张三",
            "persona": {"说话方式": "短句", "性格底线": "不伤人"},
        })
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["body"]["name"] == "张三"
        assert card["body"]["persona"]["性格底线"] == "不伤人"
        assert card["endpoint"] == (
            f"/api/projects/{project.id}/style-narrative/personas")
    finally:
        db.close()


# ── 声纹卡 ──────────────────────────────────────────────────────────


def test_voice_cards_read_and_build_card():
    db = SessionLocal()
    try:
        novel = RawNovel(title="参考书甲")
        db.add(novel)
        db.commit()
        db.refresh(novel)
        db.add(StyleVoiceCard(
            novel_id=novel.id, card_id="c1", name="张三",
            habits="短句，少用形容词", lines=[{"text": "走。"}],
        ))
        db.commit()
        project = _project(db, refs=[novel.id])

        read = _read(db, "list_voice_cards", project.id)
        assert read["status"] == "ok"
        assert read["count"] == 1
        assert read["cards"][0]["name"] == "张三"

        result = _propose(db, project.id, "voice_cards_build",
                          {"force": True})
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["body"] == {"novel_id": novel.id, "force": True}
        assert card["detail"]["existing_cards"] == 1
        assert "参考书甲" in card["title"]

        foreign = _propose(db, project.id, "voice_cards_build",
                           {"novel_id": 999999})
        assert foreign["ok"] is False
        assert "不属于本项目" in foreign["note"]
    finally:
        db.close()


def test_voice_cards_build_requires_corpus():
    db = SessionLocal()
    try:
        project = _project(db)
        result = _propose(db, project.id, "voice_cards_build", {})
        assert result["ok"] is False
        assert "参考语料" in result["note"]
    finally:
        db.close()
