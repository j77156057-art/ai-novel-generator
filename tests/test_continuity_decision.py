"""Author decisions for cross-chapter continuity findings."""
from __future__ import annotations

import json

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.generation import chapter_evidence
from app.models import Generation, Project
from app.routers import generation as generation_router


def _scene():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = Session(engine)
    project = Project(title="连续性裁决", outline=["第1章：a"])
    db.add(project)
    db.commit()
    text = "旧渠口被碎石堵着。"
    quality = {
        "repetition": {"verdict": "ok", "triggers": [], "reason_text": ""},
        "chapter_evidence": {
            "status": "review",
            "version": chapter_evidence._version(text),
            "chapter": 2,
            "continuity_review": {
                "status": "review", "prior_chapter": 1, "chapter": 2,
                "prior_version": chapter_evidence._version("前章"),
                "checks": [{
                    "id": "continuity:test-finding",
                    "kind": "space", "severity": "medium", "reason": "出口状态不一致",
                    "prior_sources": [{"paragraph": 1, "quote": "前章出口"}],
                    "sources": [{"paragraph": 1, "quote": "旧渠口被碎石堵着"}],
                }],
                "decisions": {},
            },
        },
    }
    gen = Generation(project_id=project.id, segment_no=2, chapter_range="第2章",
                     text=text, quality_json=json.dumps(quality, ensure_ascii=False))
    db.add(gen)
    db.commit()
    db.refresh(project)
    db.refresh(gen)
    return engine, db, project, gen, quality["chapter_evidence"]


def test_continuity_finding_id_is_stable_and_ignores_model_wording():
    prior = [{"paragraph": 1, "quote": "前章出口"}]
    current = [{"paragraph": 1, "quote": "本章出口"}]
    first = chapter_evidence.continuity_finding_id("space", prior, current)
    second = chapter_evidence.continuity_finding_id("space", prior, current)
    assert first == second and first.startswith("continuity:")


def test_set_continuity_decision_keeps_evidence_and_returns_repair_prompt():
    engine, db, _project, gen, _report = _scene()
    before = gen.text
    result = chapter_evidence.set_continuity_decision(
        gen, "continuity:test-finding", "revise", "请先核对是否还有另一个出口",
    )
    saved = json.loads(gen.quality_json)["chapter_evidence"]["continuity_review"]
    assert gen.text == before
    assert saved["checks"][0]["reason"] == "出口状态不一致"
    assert saved["decisions"]["continuity:test-finding"]["decision"] == "revise"
    assert "只处理第2章这一条" in result["repair_prompt"]
    db.close()
    engine.dispose()


def test_continuity_decision_endpoint_is_version_bound(monkeypatch):
    engine, db, project, gen, report = _scene()
    monkeypatch.setattr(chapter_evidence, "public_report", lambda *_args, **_kwargs: report)
    body = generation_router.ContinuityDecisionBody(
        key="continuity:test-finding", decision="accepted",
        expected_text_version=chapter_evidence._version(gen.text),
    )
    out = generation_router.decide_continuity_finding(project.id, gen.id, body, db=db)
    assert out["decision"]["decision"] == "accepted"
    db.refresh(gen)
    assert json.loads(gen.quality_json)["chapter_evidence"]["continuity_review"]["decisions"][
        "continuity:test-finding"
    ]["decision"] == "accepted"

    stale = generation_router.ContinuityDecisionBody(
        key="continuity:test-finding", decision="revise", expected_text_version="0" * 64,
    )
    try:
        generation_router.decide_continuity_finding(project.id, gen.id, stale, db=db)
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 409
    else:
        raise AssertionError("stale continuity decision must be rejected")
    db.close()
    engine.dispose()
