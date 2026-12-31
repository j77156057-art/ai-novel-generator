"""人物深度画像（全量出场 map-reduce）：抽取/验证/存储/任务/agent 动作。"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import (
    DistillRun,
    NovelChunk,
    Project,
    RawNovel,
    StyleCharacterProfile,
    StyleVoiceCard,
)
from app.style.character_deep import (
    estimate_cost,
    run_character_deep,
    select_characters,
)

TEXT = "第1章：阿明把碗往桌上一搁，说了句得嘞。东家看了他一眼，阿明没吭声。"


class DeepProvider:
    """map 返回两条观察（一条引文可定位、一条不可）；reduce 返回六字段 + claims。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def chat(self, system: str, user: str) -> str:
        self.calls.append(system[:12])
        if "观察抽取" in system:
            return json.dumps({"observations": [
                {"field": "行为倾向", "fact": "阿明把碗搁下后应了一声",
                 "quote": "把碗往桌上一搁", "chapter": 1},
                {"field": "说话方式", "fact": "阿明说话短",
                 "quote": "这句不在任何窗口里", "chapter": 1},
            ]}, ensure_ascii=False)
        return json.dumps({
            "name": "阿明",
            "身份": "店里的伙计",
            "说话方式": "短句，爱用「得嘞」",
            "行为倾向": ["被催时先应一声再去干"],
            "性格底线": ["不坑熟人"],
            "关系网": {},
            "关键经历": [],
            "claims": [
                {"field": "行为倾向", "quote": "把碗往桌上一搁",
                 "source": {"chapter": 1}, "status": "observed"},
            ],
        }, ensure_ascii=False)


class ClaimsOnlyProvider(DeepProvider):
    """reduce 只返回 fields/claims（实测模型形态）：字段正文要靠观察兜底。"""

    def chat(self, system: str, user: str) -> str:
        if "观察抽取" in system:
            return super().chat(system, user)
        self.calls.append(system[:12])
        return json.dumps({
            "character": "阿明",
            "fields": {
                "身份": {"claims": [
                    {"field": "身份", "quote": "把碗往桌上一搁", "chapter": 1}]},
                "行为倾向": {"claims": [
                    {"field": "行为倾向", "quote": "把碗往桌上一搁", "chapter": 1}]},
            },
        }, ensure_ascii=False)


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


def _seed(db, *, chapters: int = 3) -> RawNovel:
    novel = RawNovel(title="参考书", status="ready", content_hash="hash-deep")
    db.add(novel)
    db.flush()
    for i in range(chapters):
        db.add(NovelChunk(
            novel_id=novel.id, chapter_no=i + 1, idx=0,
            text=f"第{i + 1}章：阿明把碗往桌上一搁，说了句得嘞。东家看了他一眼，阿明没吭声。",
        ))
    db.add(StyleVoiceCard(
        novel_id=novel.id, card_id="vc_deep", name="阿明", role="主角",
        status="active", lines=[{"text": "得嘞。"}], habits="",
    ))
    db.commit()
    db.refresh(novel)
    return novel


def _project(db, novel: RawNovel) -> Project:
    project = Project(title="项目", reference_novel_ids=[novel.id])
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_run_character_deep_stores_profile_with_evidence_and_depth(db):
    novel = _seed(db)
    provider = DeepProvider()
    out = run_character_deep(
        db, novel.id, characters=["阿明"], max_groups=2, provider=provider)
    assert out["profiles"] == 1
    assert out["characters"] == ["阿明"]
    assert out["observations"] == 1          # 第二条引文无法定位，被拒
    assert out["rejected_observations"] == 1
    assert out["calls"] == out["groups"] + 1  # map + reduce
    row = db.query(StyleCharacterProfile).one()
    assert row.depth == "deep"
    assert row.profile["evidence_status"] == "deep_partially_verified"
    assert row.profile["field_evidence"]["行为倾向"]["status"] == "verified"
    assert row.profile["evidence_stats"]["level"] == "deep"
    assert row.profile["observations"]
    assert row.source["kind"] == "deep_map_reduce"


def test_claims_only_reduce_falls_back_to_observations_for_fields(db):
    novel = _seed(db)
    out = run_character_deep(
        db, novel.id, characters=["阿明"], max_groups=2,
        provider=ClaimsOnlyProvider())
    assert out["profiles"] == 1
    row = db.query(StyleCharacterProfile).one()
    profile = dict(row.profile)
    # reduce 没给正文，但观察里有；字段必须非空且证据状态正确。
    assert profile["行为倾向"], "reduce 未给正文时应由观察兜底"
    assert profile["field_evidence"]["行为倾向"]["status"] == "verified"
    assert profile["field_evidence"]["身份"]["status"] in (
        "verified", "observed_extracts")


def test_run_character_deep_rejects_unknown_character(db):
    novel = _seed(db)
    out = run_character_deep(db, novel.id, characters=["张三"], provider=DeepProvider())
    assert out["profiles"] == 0
    assert out["errors"]


def test_select_characters_prefers_lead_and_respects_spec(db):
    novel = _seed(db)
    db.add(StyleVoiceCard(novel_id=novel.id, card_id="vc_b", name="路人",
                          role="配角", status="active", lines=[], habits=""))
    db.commit()
    selected, invalid = select_characters(db, novel.id, None, max_characters=2)
    assert selected[0] == "阿明"          # 主角优先
    assert not invalid
    selected, invalid = select_characters(db, novel.id, ["阿明", "张三"], max_characters=6)
    assert selected == ["阿明"] and invalid == ["张三"]


def test_estimate_cost_is_deterministic():
    est = estimate_cost(3, 8)
    assert est["calls"] == 27
    assert est["tokens"] == 27 * 15000


def test_deep_map_groups_run_concurrently_and_keep_usage_context():
    """map 组并发 + contextvars 复制（计量归属不能丢在线程池里）。"""
    import json
    import threading

    from app.llm.metering import current_usage_context, usage_scope
    from app.style.character_deep import _map_concurrency, _run_map_groups

    barrier = threading.Barrier(2, timeout=3)
    threads: list[str] = []
    contexts: list[dict] = []

    class BarrierProvider:
        def chat(self, system: str, user: str) -> str:
            threads.append(threading.current_thread().name)
            contexts.append(dict(current_usage_context()))
            barrier.wait()
            return json.dumps({"observations": [
                {"field": "行为倾向", "fact": "阿明应了一声",
                 "quote": "阿明没吭声", "chapter": 1},
            ]}, ensure_ascii=False)

    assert _map_concurrency(4) >= 1
    groups = [
        [{"chapter": 1, "quote": "第1章：阿明把碗往桌上一搁，说了句得嘞。东家看了他一眼，阿明没吭声。"}],
        [{"chapter": 2, "quote": "第2章：阿明又端来一碗，阿明没吭声。东家看了他一眼。"}],
    ]
    with usage_scope(project_id=7, source="deep_ctx_test"):
        results = _run_map_groups(
            BarrierProvider(), "阿明", groups,
            concurrency=2, tick=lambda stage: None,
        )
    assert all(error is None for _, _, error in results)
    assert len(threads) == 2 and len(set(threads)) == 2
    assert all(ctx.get("source") == "deep_ctx_test" for ctx in contexts)
    assert all(ctx.get("project_id") == 7 for ctx in contexts)


def test_deep_job_runs_and_writes_status(db, monkeypatch):
    from app.style import character_deep_jobs

    novel = _seed(db)
    project = _project(db, novel)
    TestSession = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(character_deep_jobs, "SessionLocal", TestSession)
    from app.style.jobs import create_distill_run

    row = create_distill_run(
        db, project.id, "deep", kind="character_deep",
        scope={"characters": ["阿明"], "max_characters": 1, "max_groups": 2},
        novel_id=novel.id,
    )
    db.commit()
    provider = DeepProvider()
    monkeypatch.setattr(
        "app.style.narrative.resolve_distill_provider", lambda: provider)
    character_deep_jobs.run_character_deep_job(row.id)
    db.expire_all()
    row = db.get(DistillRun, row.id)
    assert row.status == "success", row.error
    assert row.rule_count == 1
    assert db.query(StyleCharacterProfile).filter_by(depth="deep").count() == 1


def test_deep_usage_summary_is_per_job(db):
    """旧口径按书累计：第二个 job 会把第一个 job 的调用也算进来（R63 实测）。"""
    from app.llm.metering import record_usage
    from app.style.character_deep_jobs import _usage_summary

    source_a = "character_deep:10:5"
    source_b = "character_deep:10:6"
    record_usage(provider="p", model="m", role="distiller",
                 usage={"total_tokens": 100}, source=source_a, db=db)
    record_usage(provider="p", model="m", role="distiller",
                 usage={"total_tokens": 200}, source=source_b, db=db)
    assert _usage_summary(db, source_a) == {"calls": 1, "total_tokens": 100}
    assert _usage_summary(db, source_b) == {"calls": 1, "total_tokens": 200}


def test_deep_job_scopes_metering_by_job_and_project(db, monkeypatch):
    """计量 source 必须带 job_id、project_id 必须是项目而不是 0。"""
    from contextlib import contextmanager

    from app.style import character_deep_jobs
    from app.style.jobs import create_distill_run

    novel = _seed(db)
    project = _project(db, novel)
    TestSession = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(character_deep_jobs, "SessionLocal", TestSession)
    row = create_distill_run(
        db, project.id, "deep", kind="character_deep",
        scope={"characters": ["阿明"], "max_characters": 1, "max_groups": 2},
        novel_id=novel.id,
    )
    db.commit()
    provider = DeepProvider()
    monkeypatch.setattr(
        "app.style.narrative.resolve_distill_provider", lambda: provider)

    captured: dict = {}

    @contextmanager
    def fake_scope(*, project_id: int | None = None, source: str | None = None):
        captured.update(project_id=project_id, source=source)
        yield

    monkeypatch.setattr("app.llm.metering.usage_scope", fake_scope)
    character_deep_jobs.run_character_deep_job(row.id)
    db.expire_all()
    run = db.get(DistillRun, row.id)
    assert captured["project_id"] == project.id
    assert captured["source"] == f"character_deep:{novel.id}:{row.id}"
    # 状态行写明真实计量调用数（fake provider 不落计量行 → 0 次）。
    assert "0 次调用" in (run.stage or "")
    assert run.scope_json["usage"] == {"calls": 0, "total_tokens": 0}


def test_action_catalog_lists_deep_profile_action():
    from app.agents.action_catalog import list_actions

    rows = list_actions(query="对阿明做深度画像")
    keys = [row["key"] for row in rows]
    assert "character_deep_start" in keys


def test_propose_operation_builds_deep_profile_card(db):
    from app.agents import registry

    novel = _seed(db)
    project = _project(db, novel)
    out = registry._impl_propose_operation(
        db=db, project_id=project.id, action_key="character_deep_start",
        params={"characters": ["阿明"], "max_groups": 4},
    )
    assert out["ok"] is True, out
    card = out["pending_action"]
    assert card["endpoint"].endswith("/character-profiles/deep")
    assert card["body"]["characters"] == ["阿明"]
    assert card["body"]["max_groups"] == 4
