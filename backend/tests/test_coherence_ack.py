"""一致性 finding 的确认（review_required 的「确认后放行」）。

## 语义

`review_required` 档是「需要作者看一眼再放行」。此前这一档既不拦、也没有
放行入口，只存在于数据里。本组测试钉住：

  A1  finding 有稳定键（`check@段落`），正文不变时重算仍是同一个键。
  A2  确认后 `quality_json.coherence.acknowledged` 记下该键。
  A3  撤销确认后该键被移除。
  A4  确认不存在的键 → 404（不静默吞掉）。
  A5  没有一致性报告（未检测 / 改字清空）→ 409，不凭空造一份。
  A6  确认**不改正文、不改其他 quality 键**——只记录作者的判断。
  A7  空 key → 422。
"""

from __future__ import annotations

import json
import os
import sys

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app import coherence  # noqa: E402
from app.db import Base  # noqa: E402
from app.models import Generation, Project  # noqa: E402
from app.routers.generation import (  # noqa: E402
    CoherenceAckBody,
    acknowledge_coherence_finding,
)

#: 一条 review_required 的 finding（指代无来源）。
FINDING = {
    "category": "reference",
    "check": "no_antecedent",
    "level": "definite",
    "paragraph": 2,
    "message": "「那张缴费单」在本章出现，前文没有来源",
    "quote": "那张缴费单",
    "evidence": [],
    "severity": "review_required",
    "key": "no_antecedent@2",
}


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


def _seed(db, *, quality: dict | None = None) -> tuple[Project, Generation]:
    project = Project(title="确认测试", outline=["第1章：a"])
    db.add(project)
    db.commit()
    db.refresh(project)
    gen = Generation(
        project_id=project.id,
        segment_no=1,
        chapter_range="第1章",
        text="他推开门。\n\n那张缴费单摊在桌上。",
        quality_json=json.dumps(quality, ensure_ascii=False) if quality else None,
    )
    db.add(gen)
    db.commit()
    db.refresh(gen)
    return project, gen


def _quality_with_finding(*, acknowledged: list[str] | None = None) -> dict:
    report = {
        "version": "coherence-v1",
        "chapter": 1,
        "counts": {"definite": 1, "suspected": 0},
        "severity_counts": {"blocking": 0, "review_required": 1, "advisory": 0},
        "findings": [dict(FINDING)],
        "notes": [],
        "anchors": {"year": None, "source": "default"},
    }
    if acknowledged is not None:
        report["acknowledged"] = acknowledged
    return {
        "repetition": {"verdict": "ok", "triggers": [], "reason_text": ""},
        "coherence": report,
    }


# ---------------------------------------------------------------------------
# A1：稳定键
# ---------------------------------------------------------------------------


def test_finding_key_is_stable():
    f = coherence.Finding(
        category="reference", check="no_antecedent", level="definite",
        paragraph=2, message="x",
    )
    assert f.key == "no_antecedent@2"
    assert f.to_dict()["key"] == "no_antecedent@2"


def test_finding_key_ignores_message_changes():
    """正文微调导致 message 变化时，键不变——确认记录才不会失效。"""
    a = coherence.Finding("reference", "no_antecedent", "definite", 2, "旧说明")
    b = coherence.Finding("reference", "no_antecedent", "definite", 2, "新说明")
    assert a.key == b.key


# ---------------------------------------------------------------------------
# A2 / A3：确认与撤销
# ---------------------------------------------------------------------------


def test_acknowledge_records_key(db):
    project, gen = _seed(db, quality=_quality_with_finding())
    out = acknowledge_coherence_finding(
        project.id, gen.id, CoherenceAckBody(key="no_antecedent@2"), db=db,
    )
    assert out["quality"]["coherence"]["acknowledged"] == ["no_antecedent@2"]


def test_acknowledge_is_idempotent(db):
    project, gen = _seed(db, quality=_quality_with_finding())
    for _ in range(2):
        acknowledge_coherence_finding(
            project.id, gen.id, CoherenceAckBody(key="no_antecedent@2"), db=db,
        )
    db.refresh(gen)
    quality = json.loads(gen.quality_json)
    assert quality["coherence"]["acknowledged"] == ["no_antecedent@2"]


def test_unacknowledge_removes_key(db):
    project, gen = _seed(
        db, quality=_quality_with_finding(acknowledged=["no_antecedent@2"]))
    out = acknowledge_coherence_finding(
        project.id, gen.id,
        CoherenceAckBody(key="no_antecedent@2", acknowledged=False), db=db,
    )
    assert out["quality"]["coherence"]["acknowledged"] == []


# ---------------------------------------------------------------------------
# A4 / A5 / A7：错误路径
# ---------------------------------------------------------------------------


def test_unknown_key_is_404(db):
    project, gen = _seed(db, quality=_quality_with_finding())
    with pytest.raises(HTTPException) as exc:
        acknowledge_coherence_finding(
            project.id, gen.id, CoherenceAckBody(key="not_a_real_key@9"), db=db,
        )
    assert exc.value.status_code == 404


def test_no_coherence_report_is_409(db):
    """没有一致性报告（未检测 / 改字清空）时不能凭空造一份。"""
    project, gen = _seed(db, quality=None)
    with pytest.raises(HTTPException) as exc:
        acknowledge_coherence_finding(
            project.id, gen.id, CoherenceAckBody(key="no_antecedent@2"), db=db,
        )
    assert exc.value.status_code == 409


def test_empty_key_is_422(db):
    project, gen = _seed(db, quality=_quality_with_finding())
    with pytest.raises(HTTPException) as exc:
        acknowledge_coherence_finding(
            project.id, gen.id, CoherenceAckBody(key="   "), db=db,
        )
    assert exc.value.status_code == 422


def test_wrong_project_is_404(db):
    project, gen = _seed(db, quality=_quality_with_finding())
    with pytest.raises(HTTPException) as exc:
        acknowledge_coherence_finding(
            project.id + 999, gen.id, CoherenceAckBody(key="no_antecedent@2"), db=db,
        )
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# A6：只记录，不改正文与其他键
# ---------------------------------------------------------------------------


def test_acknowledge_does_not_touch_text_or_other_keys(db):
    project, gen = _seed(db, quality=_quality_with_finding())
    before_text = gen.text
    before_quality = json.loads(gen.quality_json)

    acknowledge_coherence_finding(
        project.id, gen.id, CoherenceAckBody(key="no_antecedent@2"), db=db,
    )
    db.refresh(gen)
    after_quality = json.loads(gen.quality_json)

    assert gen.text == before_text, "确认不能改正文"
    assert after_quality["repetition"] == before_quality["repetition"], (
        "确认不能动其他 quality 键"
    )
    # findings 本身也不该被改写
    assert after_quality["coherence"]["findings"] == before_quality["coherence"]["findings"]
