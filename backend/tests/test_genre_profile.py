# -*- coding: utf-8 -*-
"""题材 profile：言情/悬疑口径、项目级覆盖、阈值生效。"""
from __future__ import annotations

import json
import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.methods import custom  # noqa: E402
from app.methods.custom import row_to_pack  # noqa: E402
from app.outline_qa.genre_profile import (  # noqa: E402
    profile_for_genre,
    resolve_profile,
)
from app.outline_qa.reader_critic import build_reader_prompt  # noqa: E402
from app.outline_qa.retrieval import similar_chapters  # noqa: E402
from app.outline_qa.structure_gate import structure_problems  # noqa: E402


def test_romance_profile_weights_relationship():
    profile = profile_for_genre("言情")
    assert profile["name"] == "言情"
    assert profile["min_state_types"] == 1
    assert profile["state_weights"]["relationship"] == 2.0
    assert profile["similarity_threshold"] == 0.35


def test_mystery_profile_weights_knowledge():
    profile = profile_for_genre("悬疑")
    assert profile["name"] == "悬疑"
    assert profile["state_weights"]["knowledge"] == 2.0
    assert profile["new_info_weight"] == 1.5


def test_resolve_profile_merges_project_override():
    project = SimpleNamespace(
        genre="言情",
        plot_bible={"qa_profile": {
            "min_state_types": 2,
            "state_weights": {"relationship": 1.5},
            "reader_persona": "只看感情线的读者",
        }},
    )
    profile = resolve_profile(project)
    assert profile["min_state_types"] == 2
    assert profile["state_weights"]["relationship"] == 1.5
    assert profile["state_weights"]["knowledge"] == 1.0
    assert profile["reader_persona"] == "只看感情线的读者"


def test_structure_problems_respects_min_state_types():
    row = {
        "event": "陈默把钥匙交给林甜甜",
        "new_info": "钥匙上刻着旧店地址",
        "decision": "先不惊动灰伞人",
        "state_change": ["relationship"],
    }
    assert structure_problems(row, None, {"min_state_types": 1}) == []
    reasons = structure_problems(row, None, {"min_state_types": 2})
    assert any("不足 2 类" in reason for reason in reasons)


def test_reader_prompt_uses_genre_persona():
    prompt = build_reader_prompt(
        "测试书", ["第1章《起》：陈默去店里"], 1, 1,
        persona="追更言情读者，最烦拖沓误会",
    )
    assert "追更言情读者，最烦拖沓误会" in prompt


def test_similarity_threshold_is_configurable():
    outline = [
        "第1章《起》：陈默把03:00小票摊在周大勇面前，周大勇承认黑伞下单并付了手术费。",
        "第2章《承》：陈默去店里取杯子，林甜甜把杯子推给他。",
        "第3章《转》：顾长生在旧仓说出黑伞规则，陈默记下。",
        "第4章《合》：陈默把03:00小票摊在周大勇面前，周大勇承认黑伞下单并付了手术费。",
    ]
    assert similar_chapters(outline, 4, near_window=1, threshold=0.2)
    assert similar_chapters(
        outline, 4, near_window=1, threshold=1.01) == []


def test_row_to_pack_extracts_qa_profile():
    row = SimpleNamespace(
        pack_id="romance_custom",
        title="言情进阶",
        match_json='["言情"]',
        families_json='["romance"]',
        moments_json='{"outline":["核心循环"]}',
        sections_json=json.dumps({
            "核心循环": "每三章一次关系推进",
            "__qa_profile__": json.dumps(
                {"name": "言情自定义", "min_state_types": 1},
                ensure_ascii=False),
        }, ensure_ascii=False),
        source_urls_json="[]",
        status="active",
    )
    pack = row_to_pack(row)
    assert pack["qa_profile"]["name"] == "言情自定义"
    assert "__qa_profile__" not in pack["sections"]
    assert "核心循环" in pack["sections"]


def test_resolve_profile_reads_active_pack(monkeypatch):
    monkeypatch.setattr(
        "app.methods.custom.active_packs",
        lambda db: [{
            "title": "言情进阶", "match": ["言情"], "families": ["romance"],
            "qa_profile": {
                "min_state_types": 2, "reader_persona": "只吃糖的读者",
            },
        }],
    )
    project = SimpleNamespace(genre="言情", plot_bible={})
    profile = resolve_profile(project, object())
    assert profile["min_state_types"] == 2
    assert profile["reader_persona"] == "只吃糖的读者"
    assert profile["state_weights"]["relationship"] == 2.0


def test_project_override_beats_pack(monkeypatch):
    monkeypatch.setattr(
        "app.methods.custom.active_packs",
        lambda db: [{
            "title": "言情进阶", "match": ["言情"], "families": ["romance"],
            "qa_profile": {"reader_persona": "包里的读者"},
        }],
    )
    project = SimpleNamespace(
        genre="言情",
        plot_bible={"qa_profile": {"reader_persona": "项目里的读者"}},
    )
    profile = resolve_profile(project, object())
    assert profile["reader_persona"] == "项目里的读者"


def test_save_persists_qa_profile():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        custom.save(db, {
            "id": "qa_profile_test_pack",
            "title": "QA 测试包",
            "match": ["QA测试"],
            "families": [],
            "moments": {},
            "sections": {"核心循环": "每三章一次推进"},
            "qa_profile": {"name": "QA测试", "min_state_types": 1},
        }, status="draft")
        data = custom.row_to_pack(custom.get(db, "qa_profile_test_pack"))
        assert data["qa_profile"]["name"] == "QA测试"
        assert "__qa_profile__" not in data["sections"]
        assert data["sections"]["核心循环"] == "每三章一次推进"
    finally:
        custom.delete(db, "qa_profile_test_pack")
        db.close()
