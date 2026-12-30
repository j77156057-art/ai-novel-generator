"""参考书分析（新引擎）项目级 API：状态 / 触发。

2026-12-30 切默认（Phase 2）：前端不再展示旧蒸馏「提炼档位」，改为读这两个端点。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import NovelChunk, Project, RawNovel, StyleRuleCard, StyleSceneType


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


@pytest.fixture()
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _project(db, *, status="done", card=True, chunks=3) -> Project:
    novel = RawNovel(
        title="参考书", status="ready", content_hash="hash-api",
        pipeline_json={"status": status, "scene_types": {"names": ["街巷"]}},
    )
    db.add(novel)
    db.flush()
    for i in range(chunks):
        db.add(NovelChunk(novel_id=novel.id, chapter_no=i + 1, idx=0, text="正文" * 100))
    if card:
        db.add(StyleRuleCard(
            project_id=0, card_id="ind_api", dim="对白风格",
            text="对白短句打断，说话前先给动作。",
            source={"kind": "induced", "novel_id": novel.id}, status="active",
        ))
        db.add(StyleSceneType(
            novel_id=novel.id, type_id="t1", name="街巷", definition="街巷闲谈",
            status="active",
        ))
    project = Project(
        title="测试项目", reference_novel_ids=[novel.id], active_novel_id=novel.id,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_status_404_for_missing_project(client):
    resp = client.get("/api/projects/999/style-engine/status")
    assert resp.status_code == 404


def test_status_without_reference_novels(client, db):
    project = Project(title="空项目", reference_novel_ids=[])
    db.add(project)
    db.commit()
    resp = client.get(f"/api/projects/{project.id}/style-engine/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["engine_ready"] is False
    assert body["novels"] == []


def test_status_reports_ready_book(client, db):
    project = _project(db, status="done", card=True)
    resp = client.get(f"/api/projects/{project.id}/style-engine/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["engine_ready"] is True
    assert len(body["novels"]) == 1
    book = body["novels"][0]
    assert book["status"] == "done"
    assert book["chapters"] == 3
    assert book["cards_active"] >= 1
    assert book["scene_types"] == 1
    assert book["voice_cards"] == 0
    assert book["error"] is None


def test_status_reports_voice_cards(client, db):
    """L2 声纹：状态接口透出该书 active 声纹卡数。"""
    from app.models import StyleVoiceCard

    project = _project(db, status="done", card=True)
    db.add(StyleVoiceCard(
        novel_id=int(project.reference_novel_ids[0]), card_id="vc_test_1",
        name="阿明",
        status="active", lines=[], habits="",
    ))
    db.commit()
    resp = client.get(f"/api/projects/{project.id}/style-engine/status")
    assert resp.status_code == 200
    assert resp.json()["novels"][0]["voice_cards"] == 1


def test_status_reports_character_profiles(client, db):
    """L2 人物：状态接口透出该书 active 人物写作档案数。"""
    from app.models import StyleCharacterProfile

    project = _project(db, status="done", card=True)
    db.add(StyleCharacterProfile(
        novel_id=int(project.reference_novel_ids[0]), card_id="cp_test_1",
        name="阿明", profile={"name": "阿明", "身份": "伙计"}, status="active",
    ))
    db.commit()
    resp = client.get(f"/api/projects/{project.id}/style-engine/status")
    assert resp.status_code == 200
    assert resp.json()["novels"][0]["character_profiles"] == 1


def test_status_reports_lens_and_structure(client, db):
    """书级镜头/结构产物在状态接口里透出（Round46）。"""
    from app.models import StyleNarrativeLens, StylePlotStructure

    project = _project(db, status="done", card=True)
    nid = int(project.reference_novel_ids[0])
    db.add(StyleNarrativeLens(
        novel_id=nid, status="active",
        payload={"lenses": [{"name": "信息差窗口", "status": "active"}],
                 "patterns": [{"name": "错位认知"}]},
    ))
    db.add(StylePlotStructure(
        novel_id=nid, status="active",
        payload={"stats": ["节拍构成：推进 40%"], "cards": [{"场景类型": "冲突"}]},
    ))
    db.commit()
    resp = client.get(f"/api/projects/{project.id}/style-engine/status")
    assert resp.status_code == 200
    book = resp.json()["novels"][0]
    assert book["narrative_lenses"] == 1
    assert book["plot_structure_cards"] == 1
    assert book["plot_structure_stats"] == 1


def test_character_deep_endpoints_start_and_reuse(client, db, monkeypatch):
    """人物深度画像：按需触发、角色白名单校验、活动任务复用、状态可查。"""
    from app.models import StyleVoiceCard, DistillRun

    project = _project(db, status="done", card=True)
    nid = int(project.reference_novel_ids[0])
    db.add(StyleVoiceCard(
        novel_id=nid, card_id="vc_api_deep", name="阿明", role="主角",
        status="active", lines=[{"text": "得嘞。"}], habits="",
    ))
    db.commit()
    import app.style.character_deep_jobs as deep_jobs

    monkeypatch.setattr(deep_jobs, "run_character_deep_job", lambda job_id: None)
    resp = client.post(
        f"/api/projects/{project.id}/character-profiles/deep",
        json={"characters": ["阿明"], "max_groups": 4},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["characters"] == ["阿明"]
    assert data["reused"] is False
    assert data["estimate"]["calls"] == 5   # 1 角色 × (4+1)
    # 并发防重：再点一次复用同一个 job
    again = client.post(
        f"/api/projects/{project.id}/character-profiles/deep",
        json={"characters": ["阿明"], "max_groups": 4},
    ).json()
    assert again["reused"] is True and again["job_id"] == data["job_id"]
    status = client.get(
        f"/api/projects/{project.id}/character-profiles/deep").json()
    assert status["profiles"]["deep"] == 0
    assert status["job"]["id"] == data["job_id"]
    assert status["job"]["kind"] == "character_deep"
    # 非法角色名直接 400，不建任务
    bad = client.post(
        f"/api/projects/{project.id}/character-profiles/deep",
        json={"characters": ["不存在"], "force": True},
    )
    assert bad.status_code == 400


def test_character_map_get_and_put(client, db):
    """人物映射：GET 给出项目人物 + 参考角色候选，PUT 校验并保存。"""
    from app.models import StyleCharacterProfile, StyleVoiceCard

    project = _project(db, status="done", card=True)
    nid = int(project.reference_novel_ids[0])
    project.plot_bible = {"characters": [
        {"name": "程野", "role": "主角"}, {"name": "许南", "role": "女主"},
    ]}
    db.add_all([
        StyleVoiceCard(
            novel_id=nid, card_id="vc_map_1", name="林川", role="主角",
            status="active", lines=[], habits="",
        ),
        StyleCharacterProfile(
            novel_id=nid, card_id="cp_map_1", name="林川",
            profile={"name": "林川", "身份": "少年"}, status="active",
        ),
        StyleCharacterProfile(
            novel_id=nid, card_id="cp_map_2", name="苏晚",
            profile={"name": "苏晚", "身份": "少女"}, status="active",
        ),
    ])
    db.commit()
    resp = client.get(f"/api/projects/{project.id}/character-map")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["project_characters"] == ["程野", "许南"]
    assert {item["name"] for item in body["reference_characters"]} == {
        "林川", "苏晚"}
    assert body["mapping"] == {}

    ok = client.put(
        f"/api/projects/{project.id}/character-map",
        json={"mapping": {"程野": "林川", "许南": "苏晚"}},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["mapping"] == {"程野": "林川", "许南": "苏晚"}
    assert client.get(
        f"/api/projects/{project.id}/character-map").json()["mapping"] == {
            "程野": "林川", "许南": "苏晚"}

    bad_project_char = client.put(
        f"/api/projects/{project.id}/character-map",
        json={"mapping": {"查无此人": "林川"}},
    )
    assert bad_project_char.status_code == 400
    bad_ref_char = client.put(
        f"/api/projects/{project.id}/character-map",
        json={"mapping": {"程野": "查无此人"}},
    )
    assert bad_ref_char.status_code == 400
    # 非法请求不改已存映射
    assert client.get(
        f"/api/projects/{project.id}/character-map").json()["mapping"] == {
            "程野": "林川", "许南": "苏晚"}


def test_status_exposes_character_names_for_mapping_ui(client, db):
    """参考书分析卡要给出可映射名字（声纹卡 + 人物档案）。"""
    from app.models import StyleCharacterProfile, StyleVoiceCard

    project = _project(db, status="done", card=True)
    nid = int(project.reference_novel_ids[0])
    db.add_all([
        StyleVoiceCard(novel_id=nid, card_id="vc_names", name="阿明",
                       status="active", lines=[], habits=""),
        StyleCharacterProfile(novel_id=nid, card_id="cp_names", name="阿明",
                              profile={"name": "阿明"}, status="active"),
    ])
    db.commit()
    body = client.get(
        f"/api/projects/{project.id}/style-engine/status").json()
    book = body["novels"][0]
    assert book["voice_card_names"] == ["阿明"]
    assert book["profile_names"] == ["阿明"]
    assert body["character_map"] == {}


def test_status_reports_failed_pipeline(client, db):
    project = _project(db, status="failed", card=False)
    resp = client.get(f"/api/projects/{project.id}/style-engine/status")
    body = resp.json()
    assert body["engine_ready"] is False
    assert body["novels"][0]["status"] == "failed"


def test_run_400_without_reference_novels(client, db):
    project = Project(title="空项目", reference_novel_ids=[])
    db.add(project)
    db.commit()
    resp = client.post(f"/api/projects/{project.id}/style-engine/run", json={})
    assert resp.status_code == 400
    assert "参考语料" in resp.json()["detail"]


def test_run_400_for_book_not_in_project(client, db):
    project = _project(db)
    other = RawNovel(title="别的书", status="ready")
    db.add(other)
    db.commit()
    resp = client.post(
        f"/api/projects/{project.id}/style-engine/run",
        json={"novel_id": other.id},
    )
    assert resp.status_code == 400


def test_run_queues_all_reference_novels(client, db, monkeypatch):
    project = _project(db)
    calls: list[tuple] = []
    monkeypatch.setattr(
        "app.ingestion.queue.queue_corpus_pipeline",
        lambda bg, nid, opts: calls.append((nid, opts)),
    )
    resp = client.post(f"/api/projects/{project.id}/style-engine/run", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "queued"
    assert body["novel_ids"] == [int(project.reference_novel_ids[0])]
    assert len(calls) == 1
    assert calls[0][1]["force"] is False


def test_run_single_novel_with_force(client, db, monkeypatch):
    project = _project(db)
    calls: list[tuple] = []
    monkeypatch.setattr(
        "app.ingestion.queue.queue_corpus_pipeline",
        lambda bg, nid, opts: calls.append((nid, opts)),
    )
    nid = int(project.reference_novel_ids[0])
    resp = client.post(
        f"/api/projects/{project.id}/style-engine/run",
        json={"novel_id": nid, "force": True},
    )
    assert resp.status_code == 200
    assert resp.json()["force"] is True
    assert calls == [(nid, {"force": True})]
