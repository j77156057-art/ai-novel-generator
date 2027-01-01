# -*- coding: utf-8 -*-
"""语料自动流水线：入库去重、指纹、状态、场景类型自动生成。"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.ingestion.store import ingest_text
from app.models import NovelChunk, Project, RawNovel, StyleRuleCard
from app.style.corpus_pipeline import (
    corpus_engine_ready, corpus_fingerprint, pipeline_status, run_corpus_pipeline,
)
from app.style.scene_types import load_scene_types

TYPES = [
    {"名称": "小卖部日常", "定义": "在店里数零钱、卖东西",
     "线索": ["小卖部", "零钱", "冰棍"], "例子": ["他在小卖部数零钱"]},
    {"名称": "车站等候", "定义": "在车站等车、送别",
     "线索": ["车站", "等车", "雨"], "例子": ["两人在车站等车"]},
    {"名称": "医院走廊", "定义": "在医院走廊等待、谈话",
     "线索": ["医院", "走廊", "安静"], "例子": ["医院走廊很安静"]},
    {"名称": "屋顶夜谈", "定义": "在屋顶看星星、聊天",
     "线索": ["屋顶", "星星", "夜里"], "例子": ["夜里他坐在屋顶看星星"]},
    {"名称": "饭桌日常", "定义": "在饭桌上吃饭、摆碗筷",
     "线索": ["饭桌", "碗筷", "吃饭"], "例子": ["饭桌上摆着碗筷"]},
]

CHAPTERS = [
    "他在小卖部数零钱。",
    "两人在车站等车。",
    "医院走廊很安静。",
    "夜里他坐在屋顶看星星。",
    "饭桌上摆着碗筷。",
    "教室里老师在训话。",
    "他在小卖部买冰棍。",
    "车站的雨下得很大。",
]


class _FakeProvider:
    def __init__(self):
        self.calls = 0

    def chat(self, system: str, user: str) -> str:  # noqa: ARG002
        self.calls += 1
        return json.dumps({"场景类型": TYPES}, ensure_ascii=False)


class _FakeEmbedding:
    def embed(self, texts):
        return [None] * len(texts)


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _seed_novel(db, chapters: int = 8) -> RawNovel:
    novel = RawNovel(title="测试语料", genre="言情")
    db.add(novel)
    db.flush()
    for index, text in enumerate(CHAPTERS[:chapters], start=1):
        body = "\n".join([
            text,
            f"{text}天色渐晚。",
            f"{text}他站了一会儿。",
            f"{text}然后离开。",
        ])
        db.add(NovelChunk(
            novel_id=novel.id, chapter_no=index, idx=0, text=body,
        ))
    db.commit()
    db.refresh(novel)
    return novel


def test_ingest_text_deduplicates_same_content(db, monkeypatch):
    import app.ingestion.store as store

    monkeypatch.setattr(store, "get_embedding_provider", lambda: _FakeEmbedding())
    text = "第一章 开始\n" + "他走进小卖部，数了数零钱。\n" * 40
    first = ingest_text(db, text, title="a.txt")
    second = ingest_text(db, text, title="b.txt")
    assert first["novel_id"] == second["novel_id"]
    assert second["deduplicated"] is True
    assert db.query(RawNovel).count() == 1
    novel = db.get(RawNovel, first["novel_id"])
    assert novel.content_hash
    assert novel.pipeline_json["status"] == "cleaned"


def test_corpus_pipeline_generates_scene_types_and_skips(db):
    novel = _seed_novel(db)
    provider = _FakeProvider()
    result = run_corpus_pipeline(
        db, novel.id, provider,
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
        run_voice_cards=False,
    )
    assert result["status"] == "done"
    assert result["story_map"]["chapters"] == 8
    assert result["scene_types"]["count"] == 5
    types = load_scene_types(db, novel.id)
    assert {item.name for item in types} == {item["名称"] for item in TYPES}
    assert provider.calls == 1

    # 同一 content_hash 再跑：跳过，不再调模型。
    again = run_corpus_pipeline(
        db, novel.id, provider,
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
        run_voice_cards=False,
    )
    assert again["status"] == "skipped"
    assert again["reason"] == "already_done"
    assert provider.calls == 1


def test_pipeline_status_and_fingerprint(db):
    novel = _seed_novel(db)
    status = pipeline_status(db, novel.id)
    assert status["status"] == "not_started"
    fingerprint = corpus_fingerprint(db, novel)
    assert len(fingerprint) == 32


def test_queued_state_is_runnable_not_skipped(db):
    """手动 /process 先把状态写 queued；后台任务必须继续跑，不能返回 skipped。"""
    novel = _seed_novel(db)
    novel.pipeline_json = {
        **(novel.pipeline_json or {}),
        "status": "queued",
        "fingerprint": corpus_fingerprint(db, novel),
    }
    db.commit()
    provider = _FakeProvider()
    result = run_corpus_pipeline(
        db, novel.id, provider,
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
        run_voice_cards=False,
    )
    assert result["status"] == "done", result
    assert provider.calls == 1
    assert novel.pipeline_json["status"] == "done"


def test_corpus_engine_ready_requires_done_and_active_book_card(db):
    novel = _seed_novel(db)
    novel.pipeline_json = {"status": "done"}
    db.commit()
    project = Project(title="引擎就绪", reference_novel_ids=[novel.id])
    db.add(project)
    db.commit()
    assert corpus_engine_ready(db, project) is False

    db.add(StyleRuleCard(
        project_id=0, card_id="ind_test_ready", dim="对白风格",
        text="对话动作先行", scope={}, source={"novel_id": novel.id},
        status="weak",
    ))
    db.commit()
    assert corpus_engine_ready(db, project) is False

    db.add(StyleRuleCard(
        project_id=0, card_id="ind_test_ready2", dim="对白风格",
        text="用短句打断对话", scope={}, source={"novel_id": novel.id},
        status="active",
    ))
    db.commit()
    assert corpus_engine_ready(db, project) is True


def test_pipeline_builds_voice_cards_on_done(db, monkeypatch):
    """L2 声纹：pipeline 完成前自动建人物声纹卡（2026-12-30 补）。"""
    novel = _seed_novel(db)
    calls: list[dict] = []

    def fake_build(db_session, novel_id, *, force=False, provider=None):
        calls.append({"novel_id": novel_id, "force": force})
        return {"novel_id": novel_id, "cards": 2, "built": True}

    monkeypatch.setattr(
        "app.style.voice_cards.build_voice_cards_for_novel", fake_build,
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
    )
    assert result["status"] == "done"
    assert result["voice_cards"]["cards"] == 2
    assert calls == [{"novel_id": novel.id, "force": False}]


def test_voice_card_failure_does_not_block_pipeline(db, monkeypatch):
    """声纹卡失败只留痕，不把整条 pipeline 判失败。"""
    novel = _seed_novel(db)

    def boom(*args, **kwargs):
        raise RuntimeError("voice boom")

    monkeypatch.setattr(
        "app.style.voice_cards.build_voice_cards_for_novel", boom,
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
    )
    assert result["status"] == "done"
    assert "voice boom" in result["voice_cards"]["error"]


def test_pipeline_builds_character_profiles_on_done(db, monkeypatch):
    """L2 人物档案：pipeline 完成前自动建（2026-12-30 补）。"""
    novel = _seed_novel(db)
    calls: list[dict] = []

    def fake_build(db_session, novel_id, *, force=False, provider=None):
        calls.append({"novel_id": novel_id, "force": force})
        return {"novel_id": novel_id, "profiles": 2, "built": True}

    monkeypatch.setattr(
        "app.style.character_profile_store.build_character_profiles_for_novel",
        fake_build,
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
        run_voice_cards=False,
    )
    assert result["status"] == "done"
    assert result["character_profiles"]["profiles"] == 2
    assert calls == [{"novel_id": novel.id, "force": False}]


def test_character_profile_failure_does_not_block_pipeline(db, monkeypatch):
    novel = _seed_novel(db)

    def boom(*args, **kwargs):
        raise RuntimeError("profile boom")

    monkeypatch.setattr(
        "app.style.character_profile_store.build_character_profiles_for_novel",
        boom,
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
        run_voice_cards=False,
    )
    assert result["status"] == "done"
    assert "profile boom" in result["character_profiles"]["error"]


def test_pipeline_builds_narrative_lenses_on_done(db, monkeypatch):
    """书级镜头档案：pipeline 完成前自动建（2026-12-30 补）。"""
    novel = _seed_novel(db)
    calls: list[dict] = []

    def fake_build(db_session, novel_id, *, force=False, provider=None):
        calls.append({"novel_id": novel_id, "force": force})
        return {"novel_id": novel_id, "built": True, "lenses": 2, "patterns": 3}

    monkeypatch.setattr(
        "app.style.lens_library.build_lenses_for_novel", fake_build,
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_voice_cards=False, run_character_profiles=False,
        run_plot_structure=False,
    )
    assert result["status"] == "done"
    assert result["narrative_lenses"]["lenses"] == 2
    assert calls == [{"novel_id": novel.id, "force": False}]


def test_pipeline_builds_plot_structure_on_done(db, monkeypatch):
    novel = _seed_novel(db)
    calls: list[dict] = []

    def fake_build(db_session, novel_id, *, force=False, provider=None):
        calls.append({"novel_id": novel_id, "force": force})
        return {"novel_id": novel_id, "built": True, "cards": 3, "stats": 4}

    monkeypatch.setattr(
        "app.style.structure_library.build_plot_structure_for_novel", fake_build,
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_voice_cards=False, run_character_profiles=False,
        run_lenses=False,
    )
    assert result["status"] == "done"
    assert result["plot_structure"]["cards"] == 3
    assert calls == [{"novel_id": novel.id, "force": False}]


def test_lens_and_structure_failure_does_not_block_pipeline(db, monkeypatch):
    novel = _seed_novel(db)

    def boom(*args, **kwargs):
        raise RuntimeError("lens boom")

    monkeypatch.setattr(
        "app.style.lens_library.build_lenses_for_novel", boom,
    )
    monkeypatch.setattr(
        "app.style.structure_library.build_plot_structure_for_novel", boom,
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_voice_cards=False, run_character_profiles=False,
    )
    assert result["status"] == "done"
    assert "lens boom" in result["narrative_lenses"]["error"]
    assert "lens boom" in result["plot_structure"]["error"]


def test_pipeline_builds_forbidden_on_done(db, monkeypatch):
    """书级反向禁忌：pipeline 完成前自动建（Round47）。"""
    novel = _seed_novel(db)
    calls: list[dict] = []

    def fake_build(db_session, novel_id, *, force=False, provider=None):
        calls.append({"novel_id": novel_id, "force": force})
        return {"novel_id": novel_id, "built": True, "dims": 2, "words": 6}

    monkeypatch.setattr(
        "app.style.forbidden_library.build_forbidden_for_novel", fake_build,
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_voice_cards=False, run_character_profiles=False,
        run_lenses=False, run_plot_structure=False,
    )
    assert result["status"] == "done"
    assert result["forbidden"]["words"] == 6
    assert calls == [{"novel_id": novel.id, "force": False}]


def test_forbidden_failure_does_not_block_pipeline(db, monkeypatch):
    novel = _seed_novel(db)

    def boom(*args, **kwargs):
        raise RuntimeError("forbidden boom")

    monkeypatch.setattr(
        "app.style.forbidden_library.build_forbidden_for_novel", boom,
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_voice_cards=False, run_character_profiles=False,
        run_lenses=False, run_plot_structure=False,
    )
    assert result["status"] == "done"
    assert "forbidden boom" in result["forbidden"]["error"]


def test_pipeline_records_usage_into_state(db, monkeypatch):
    """Round48：pipeline 用量按来源聚合后写回 `pipeline_json.usage`。"""
    novel = _seed_novel(db)
    monkeypatch.setattr(
        "app.style.corpus_pipeline._pipeline_usage",
        lambda db_session, source, started_at: {"calls": 7, "total_tokens": 1234},
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_voice_cards=False, run_character_profiles=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
    )
    assert result["status"] == "done"
    assert result["usage"] == {"calls": 7, "total_tokens": 1234}
    db.refresh(novel)
    assert novel.pipeline_json["usage"] == {"calls": 7, "total_tokens": 1234}


def test_pipeline_saves_humor_baseline_after_story_map(db):
    """R90 后补回：步骤 1（故事底图）之后把书级笑点基线落进 pipeline_json。

    生成侧 `_humor_rewrite_reason` 靠 `pipeline_json["humor_baseline"]` 恢复判据，
    所以这里锁住「跑完流水线就一定有基线」的落库行为（确定性、零模型）。
    """
    novel = _seed_novel(db)
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
        run_voice_cards=False, run_character_profiles=False,
    )
    assert result["status"] == "done"
    db.refresh(novel)
    baseline = novel.pipeline_json["humor_baseline"]
    assert baseline["version"] == "humor-baseline-v1"
    assert baseline["chapters"] == 8
    assert baseline["笑点密度千字"] == 0.0  # 种子语料没有笑点词
    assert baseline["纯对白段占比"] == 0.0
    assert result["humor_baseline"] == baseline


def test_humor_baseline_failure_does_not_block_pipeline(db, monkeypatch):
    """基线计算失败只告警：流水线照常 done，只是这一轮没有落库基线。"""
    novel = _seed_novel(db)

    def boom(chapters):  # noqa: ARG001
        raise RuntimeError("baseline boom")

    monkeypatch.setattr("app.style.humor_baseline.from_chapters", boom)
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
        run_voice_cards=False, run_character_profiles=False,
    )
    assert result["status"] == "done"
    db.refresh(novel)
    assert "humor_baseline" not in (novel.pipeline_json or {})


def test_force_rerun_purges_stale_book_cards(db):
    """R57：force 重跑先清该书旧书级卡，避免旧 weak 卡撞唯一键。"""
    novel = _seed_novel(db)
    db.add(StyleRuleCard(
        project_id=0, card_id="beat_stale_1", dim="节拍序列",
        text="旧规则", scope={},
        source={"kind": "induced_beat", "novel_id": novel.id}, status="weak",
    ))
    db.commit()
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(), force=True,
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
        run_voice_cards=False, run_character_profiles=False,
        enforce_card_evidence=False,
    )
    assert result["status"] == "done"
    assert result["card_purge"] == 1
    assert db.query(StyleRuleCard).filter_by(card_id="beat_stale_1").count() == 0


def test_pipeline_runs_card_evidence_gate(db, monkeypatch):
    """R57：pipeline 末尾执行规则卡证据门禁并把结果写进状态。"""
    novel = _seed_novel(db)
    monkeypatch.setattr(
        "app.style.card_quality.enforce_card_evidence",
        lambda db_session, novel_id: {"checked": 3, "located": 3, "active": 3},
    )
    result = run_corpus_pipeline(
        db, novel.id, _FakeProvider(),
        run_dimensions=False, run_rules=False,
        fill_scene_types=False, fill_dimensions=False, fill_beats=False,
        run_lenses=False, run_plot_structure=False, run_forbidden=False,
        run_voice_cards=False, run_character_profiles=False,
    )
    assert result["status"] == "done"
    assert result["card_evidence"]["located"] == 3
