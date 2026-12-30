"""新引擎人物写作档案（L2）：书级存储 + 按项目人物同名注入。

覆盖 2026-12-30 实测的模型输出形态：**直出六字段、没有 `claims` 数组**，
且被 ```json 代码块包裹（旧严格路径会把这种输出全部丢弃）。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import (
    NovelChunk,
    Project,
    RawNovel,
    StyleCharacterProfile,
    StyleVoiceCard,
)
from app.style.character_profile_store import (
    PROFILE_EVIDENCE_GROUNDED,
    PROFILE_EVIDENCE_PARTIAL,
    PROFILE_EVIDENCE_STATUS,
    build_character_profiles_for_novel,
    render_character_profiles_block,
)

RAW_PROFILE = {
    "name": "阿明",
    "身份": "店里的伙计",
    "说话方式": "自称「我」，短句，爱用「得嘞」",
    "行为倾向": ["被东家催时→先应一声再去干", "遇上生人→先递烟再说话"],
    "性格底线": ["不坑熟人", "不在人前示弱"],
    "关系网": {
        "东家": {"称呼": "东家", "态度": "敬，不敢多话",
                  "位阶": "东家压他", "来历": "雇佣",
                  "互动史": ["东家救过他"], "边界": ["不敢顶嘴"],
                  "解读差": "我看作恩情，东家看作本分"},
    },
    "关键经历": ["第1章：被东家救过"],
}


class FakeProvider:
    """返回 ```json 包裹、无 claims 的模型输出（实测形态）。"""

    def __init__(self, payload=None) -> None:
        self.payload = payload if payload is not None else RAW_PROFILE
        self.calls: list[tuple[str, str]] = []

    def chat(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        body = json.dumps(self.payload, ensure_ascii=False, indent=2)
        return f"```json\n{body}\n```"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _seed(db, *, name="阿明", chunks=2) -> RawNovel:
    novel = RawNovel(title="参考书", status="ready", content_hash="hash-cp")
    db.add(novel)
    db.flush()
    for i in range(chunks):
        db.add(NovelChunk(
            novel_id=novel.id, chapter_no=i + 1, idx=0,
            # `_find_character_chapters` 要求角色在单章出现 ≥2 次才会入选。
            text=(f"第{i + 1}章：{name}把碗往桌上一搁，说了句得嘞。"
                  f"东家看了他一眼，{name}没吭声。"),
        ))
    db.add(StyleVoiceCard(
        novel_id=novel.id, card_id="vc_cp", name=name, status="active",
        lines=[{"text": "得嘞。"}], habits="",
    ))
    db.commit()
    db.refresh(novel)
    return novel


def test_build_profiles_keeps_model_fields_without_claims(db):
    """实测形态：无 claims 也要存下六字段（旧严格路径会全空）。"""
    novel = _seed(db)
    provider = FakeProvider()
    first = build_character_profiles_for_novel(db, novel.id, provider=provider)
    assert first["profiles"] == 1 and first["built"] is True
    assert len(provider.calls) == 1
    row = db.query(StyleCharacterProfile).one()
    assert row.name == "阿明"
    assert row.profile["行为倾向"] == ["被东家催时→先应一声再去干",
                                       "遇上生人→先递烟再说话"]
    assert row.profile["性格底线"] == ["不坑熟人", "不在人前示弱"]
    assert row.profile["关系网"]["东家"]["称呼"] == "东家"
    # 无 claims：关系人名在原文 + 经历章号可定位 → grounded；其余字段 inferred。
    assert row.profile["evidence_status"] == PROFILE_EVIDENCE_GROUNDED
    assert row.profile["field_evidence"]["说话方式"]["status"] == "inferred"
    assert row.profile["field_evidence"]["关系网"]["status"] == "observed_names"
    assert row.source["kind"] == "fields_with_field_evidence"


def test_build_profiles_is_idempotent(db):
    novel = _seed(db)
    provider = FakeProvider()
    build_character_profiles_for_novel(db, novel.id, provider=provider)
    again = build_character_profiles_for_novel(db, novel.id, provider=provider)
    assert again["profiles"] == 1 and again["built"] is False
    assert len(provider.calls) == 1


def test_build_profiles_skips_empty_model_output(db):
    """模型只回空字段时不落空壳（避免「有档案但没内容」）。"""
    novel = _seed(db)
    empty = {"name": "阿明", "身份": "", "说话方式": "",
             "行为倾向": [], "性格底线": [], "关系网": {}, "关键经历": []}
    out = build_character_profiles_for_novel(db, novel.id, provider=FakeProvider(empty))
    assert out["profiles"] == 0
    assert db.query(StyleCharacterProfile).count() == 0


def test_build_profiles_without_voice_cards_returns_reason(db):
    novel = RawNovel(title="无声纹", status="ready")
    db.add(novel)
    db.commit()
    out = build_character_profiles_for_novel(db, novel.id, provider=FakeProvider())
    assert out["profiles"] == 0
    assert out["reason"] == "no_voice_cards"


def test_render_injects_only_same_name_project_characters(db):
    novel = _seed(db)
    build_character_profiles_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(
        title="同名人项目", reference_novel_ids=[novel.id],
        plot_bible={"characters": [{"name": "阿明", "role": "伙计"}]},
    )
    db.add(project)
    db.commit()
    block = render_character_profiles_block(db, project)
    assert "参考书人物写作档案" in block
    assert "阿明" in block
    assert "模型归纳" in block
    assert "〔推断〕" in block
    assert "被东家催时" in block
    assert "不坑熟人" in block
    assert "东家" in block


def test_render_empty_when_no_name_match(db):
    novel = _seed(db)
    build_character_profiles_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(
        title="不同名项目", reference_novel_ids=[novel.id],
        plot_bible={"characters": [{"name": "张三"}]},
    )
    db.add(project)
    db.commit()
    assert render_character_profiles_block(db, project) == ""


def test_character_map_renders_project_name_with_reference_note(db):
    """项目角色不同名时，映射后注入该参考角色档案，并标注「对应参考角色」。"""
    novel = _seed(db)
    build_character_profiles_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(
        title="映射项目", reference_novel_ids=[novel.id],
        plot_bible={"characters": [{"name": "张三", "role": "伙计"}]},
        character_map={"张三": "阿明"},
    )
    db.add(project)
    db.commit()
    block = render_character_profiles_block(db, project)
    assert "- 张三（店里的伙计" in block
    assert "对应参考角色：阿明" in block
    assert "被东家催时" in block
    # 反向：映射到不存在的参考角色名时不注入、也不报错。
    project.character_map = {"张三": "查无此人"}
    db.commit()
    assert render_character_profiles_block(db, project) == ""


def test_claims_verify_field_and_mark_inferred_fields(db):
    """有逐句 claim 的字段标 verified；无 claim 的字段渲染时标〔推断〕。"""
    novel = _seed(db)
    claim_profile = dict(RAW_PROFILE, claims=[{
        "field": "说话方式",
        "quote": "说了句得嘞",
        "source": {"chapter": 1},
        "status": "observed",
    }])
    build_character_profiles_for_novel(
        db, novel.id, provider=FakeProvider(claim_profile))
    row = db.query(StyleCharacterProfile).one()
    profile = dict(row.profile)
    assert profile["evidence_status"] == PROFILE_EVIDENCE_PARTIAL
    assert profile["field_evidence"]["说话方式"]["status"] == "verified"
    assert profile["field_evidence"]["行为倾向"]["status"] == "inferred"
    project = Project(
        title="同名项目", reference_novel_ids=[novel.id],
        plot_bible={"characters": [{"name": "阿明"}]},
    )
    db.add(project)
    db.commit()
    block = render_character_profiles_block(db, project)
    assert "说话：" in block          # 已验证字段无〔推断〕标记
    assert "行为〔推断〕：" in block


def test_evidence_stats_recorded_and_rendered(db):
    """证据量（提及/覆盖章/窗口/字数/等级）要落库并在渲染块里可见。"""
    novel = _seed(db)
    build_character_profiles_for_novel(db, novel.id, provider=FakeProvider())
    row = db.query(StyleCharacterProfile).one()
    stats = row.profile["evidence_stats"]
    assert stats["mentions"] >= 4
    assert stats["chapters_with_name"] >= 1
    assert stats["windows"] >= 2
    assert stats["chars"] > 0
    assert stats["level"] in ("thin", "medium", "rich")
    assert row.source["evidence_level"] == stats["level"]
    project = Project(
        title="同名项目", reference_novel_ids=[novel.id],
        plot_bible={"characters": [{"name": "阿明"}]},
    )
    db.add(project)
    db.commit()
    block = render_character_profiles_block(db, project)
    assert "证据：" in block and "窗口/" in block


def test_render_reference_character_block_for_roleplay(db):
    """角色对话只取该角色的参考档案；有映射时按项目名渲染。"""
    from types import SimpleNamespace

    from app.style.character_profile_store import (
        render_reference_character_block,
    )

    novel = _seed(db)
    build_character_profiles_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(
        title="角色对话项目", reference_novel_ids=[novel.id],
        plot_bible={"characters": [{"name": "张三"}]},
    )
    db.add(project)
    db.commit()
    block = render_reference_character_block(db, project, "阿明")
    assert "【参考书人物档案：阿明" in block
    assert "被东家催时" in block
    # 映射：项目角色名 → 参考角色
    project.character_map = {"张三": "阿明"}
    db.commit()
    mapped = render_reference_character_block(db, project, "张三")
    assert "【参考书人物档案：张三" in mapped
    assert "被东家催时" in mapped
    # 查无此人 / 空名 → 空块，不报错
    assert render_reference_character_block(db, project, "查无此人") == ""
    assert render_reference_character_block(db, project, "") == ""
    # 项目未绑定参考书 → 空块
    empty = SimpleNamespace(reference_novel_ids=[], character_map=None)
    assert render_reference_character_block(db, empty, "阿明") == ""


def test_deep_profile_gets_larger_injection_budget(db):
    """deep 档案每角色 1600 字、列表 8 条；lite 仍是 700 字/4 条。"""
    from app.style.character_profile_store import _render_one

    long_profile = {
        "name": "阿明",
        "身份": "店里的伙计" * 10,
        "说话方式": "短句，爱用「得嘞」" * 12,
        "行为倾向": [f"情境{i}→反应{i}" for i in range(10)],
        "性格底线": [f"不会做第{i}件事" for i in range(8)],
        "关系网": {
            f"人物{i}": {"称呼": f"称呼{i}", "态度": "亲"}
            for i in range(5)
        },
        "关键经历": [f"第1章：经历{i}" for i in range(8)],
        "field_evidence": {field: {"status": "observed_extracts"}
                           for field in ("身份", "说话方式", "行为倾向",
                                          "性格底线", "关系网", "关键经历")},
        "evidence_stats": {"level": "deep", "windows": 32, "chars": 20000,
                           "mentions": 100, "chapters_with_name": 10},
    }
    deep_text = _render_one(dict(long_profile, depth="deep"))
    lite_profile = dict(long_profile)
    lite_profile["evidence_stats"] = {"level": "rich", "windows": 8}
    lite_text = _render_one(lite_profile)
    assert len(deep_text) > len(lite_text)
    # deep 关系取 5 人；lite 只取 3 人（前 4 条行为同理）
    assert "人物4" in deep_text
    assert "人物4" not in lite_text
