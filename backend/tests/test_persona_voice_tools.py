"""人物个性 / 声纹卡 / 文风冲突的工具化。

覆盖：
1. 三条只读工具（角色个性、声纹卡、档案冲突）能被模型看到并返回项目数据；
2. 两个写动作（保存个性、构建声纹卡）提卡前校验角色 / 参考书归属；
3. 修复文风档案冲突只允许修「体检报出来的词」，不允许凭空改档案。
"""
from __future__ import annotations

from app.agents.action_catalog import ACTIONS, match_actions, model_tool_names
from app.agents.registry import get_tool_registry
from app.db import Base, SessionLocal, engine
from app.models import Project, RawNovel, StyleVoiceCard

Base.metadata.create_all(bind=engine)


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
        ("style_conflicts", "get_style_conflicts"),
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


# ── 文风档案冲突 / 修复 ──────────────────────────────────────────────


def test_style_conflicts_read_without_archive():
    db = SessionLocal()
    try:
        project = _project(db)
        result = _read(db, "get_style_conflicts", project.id)
        assert result["status"] == "ok"
        assert result["has_archive"] is False
        assert result["can_generate"] is True
        assert result["conflicts"] == []
    finally:
        db.close()


def _fake_conflicts(project) -> dict:
    return {
        "has_archive": True,
        "conflicts": [{
            "word": "然而", "dimension": "转折", "rule_dimension": "节奏",
            "context": "然而", "rule_text": "不要用然而",
        }],
        "attributive": [{
            "word": "其实", "dimension": "转折", "rule_dimension": "节奏",
            "context": "其实", "rule_text": "其实不然",
        }],
        "can_generate": False,
        "note": "档案正文在教模型用禁用清单里的转折词 —— 生成会被挡住。",
    }


def test_style_conflicts_read_uses_shared_analysis(monkeypatch):
    monkeypatch.setattr(
        "app.style.narrative_conflicts.analyze_project_conflicts",
        _fake_conflicts,
    )
    db = SessionLocal()
    try:
        project = _project(db)
        result = _read(db, "get_style_conflicts", project.id)
        assert result["can_generate"] is False
        assert result["conflicts"][0]["word"] == "然而"
        assert result["attributive"][0]["word"] == "其实"
    finally:
        db.close()


def test_repair_card_only_accepts_reported_words(monkeypatch):
    monkeypatch.setattr(
        "app.style.narrative_conflicts.analyze_project_conflicts",
        _fake_conflicts,
    )
    db = SessionLocal()
    try:
        project = _project(db)
        denied = _propose(db, project.id, "style_narrative_repair",
                          {"word": "但是"})
        assert denied["ok"] is False
        assert "不在当前冲突清单" in denied["note"]

        bad_mode = _propose(db, project.id, "style_narrative_repair",
                            {"word": "然而", "mode": "delete_everything"})
        assert bad_mode["ok"] is False
        assert "mode" in bad_mode["note"]

        result = _propose(db, project.id, "style_narrative_repair", {
            "word": "然而", "mode": "remove_word",
        })
        assert result["ok"] is True, result
        card = result["pending_action"]
        assert card["body"] == {
            "word": "然而", "mode": "remove_word", "preview": False,
        }
        assert card["detail"]["in_error_conflicts"] is True
        assert card["detail"]["can_generate_before"] is False
    finally:
        db.close()


def test_repair_card_requires_archive(monkeypatch):
    monkeypatch.setattr(
        "app.style.narrative_conflicts.analyze_project_conflicts",
        lambda project: {
            "has_archive": False, "conflicts": [], "attributive": [],
            "can_generate": True, "note": "没有档案",
        },
    )
    db = SessionLocal()
    try:
        project = _project(db)
        result = _propose(db, project.id, "style_narrative_repair",
                          {"word": "然而"})
        assert result["ok"] is False
        assert "没有文风档案" in result["note"]
    finally:
        db.close()
