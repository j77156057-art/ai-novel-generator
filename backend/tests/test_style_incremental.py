# -*- coding: utf-8 -*-
"""第三层增量重蒸：片级对比、aux 失效、规划结果。"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.style import incremental  # noqa: E402
from app.style.incremental import (  # noqa: E402
    diff_keys,
    incremental_summary,
    invalidate_aux,
    plan_incremental,
    prepare_incremental_run,
    remap_chunks,
    should_refresh_aux,
)


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *args, **kwargs):
        return self

    def count(self):
        return len(self.rows)

    def all(self):
        return self.rows


class _DB:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.deleted = 0
        self.commits = 0

    def query(self, model):
        return _Query(self.rows)

    def delete(self, row):
        self.deleted += 1

    def commit(self):
        self.commits += 1


def test_diff_keys_splits_reusable_pending_orphan():
    result = diff_keys(["a", "b", "c"], {"b", "c", "d"})
    assert result["reusable"] == ["b", "c"]
    assert result["pending"] == ["a"]
    assert result["orphan"] == ["d"]
    assert result["pending_count"] == 1


def test_aux_refresh_only_when_chunks_change():
    assert should_refresh_aux(0) is False
    assert should_refresh_aux(2) is True


def test_plan_incremental_reports_pending_and_aux(monkeypatch):
    monkeypatch.setattr(
        "app.style.narrative.distill_resume_scope",
        lambda *a, **k: "scope1")
    monkeypatch.setattr(
        "app.style.incremental._latest_scope", lambda *a, **k: "scope1")
    monkeypatch.setattr(
        "app.style.narrative._load_done_chunks",
        lambda *a, **k: {"k7-1-2": {}})
    monkeypatch.setattr(
        "app.style.narrative._load_novel_chapters",
        lambda db, nid: [(1, "第一段"), (2, "第二段")])
    monkeypatch.setattr(
        "app.style.narrative.sample_chapters_for_tier",
        lambda chapters, cfg: chapters)
    monkeypatch.setattr(
        "app.style.narrative._chunk_key",
        lambda nid, cr, text: f"k{nid}-{cr}")
    monkeypatch.setattr(
        "app.style.narrative.resolve_tier",
        lambda tier: SimpleNamespace(key="fast", name="快速"))
    monkeypatch.setattr(
        "app.style.narrative.tier_with_sampling",
        lambda cfg, cap: cfg)
    project = SimpleNamespace(
        id=1, reference_novel_ids=[7], narrative_tier="fast")
    db = _DB(rows=[SimpleNamespace(id=1)])
    result = plan_incremental(db, project)
    assert result["chunks_total"] == 1
    assert result["reusable_chunks"] == 1
    assert result["pending_chunks"] == []
    assert result["refresh_aux"] is False
    assert result["estimated_calls"] == 0
    assert "无需重蒸" in result["recommendation"]


def test_plan_incremental_flags_changed_chunk(monkeypatch):
    monkeypatch.setattr(
        "app.style.narrative.distill_resume_scope",
        lambda *a, **k: "scope1")
    monkeypatch.setattr(
        "app.style.incremental._latest_scope", lambda *a, **k: "scope1")
    monkeypatch.setattr(
        "app.style.narrative._load_done_chunks", lambda *a, **k: {})
    monkeypatch.setattr(
        "app.style.narrative._load_novel_chapters",
        lambda db, nid: [(1, "改过的第一段"), (2, "第二段")])
    monkeypatch.setattr(
        "app.style.narrative.sample_chapters_for_tier",
        lambda chapters, cfg: chapters)
    monkeypatch.setattr(
        "app.style.narrative._chunk_key",
        lambda nid, cr, text: f"k{nid}-{cr}")
    monkeypatch.setattr(
        "app.style.narrative.resolve_tier",
        lambda tier: SimpleNamespace(key="fast", name="快速"))
    monkeypatch.setattr(
        "app.style.narrative.tier_with_sampling",
        lambda cfg, cap: cfg)
    project = SimpleNamespace(
        id=1, reference_novel_ids=[7], narrative_tier="fast")
    db = _DB(rows=[SimpleNamespace(id=1)])
    result = plan_incremental(db, project)
    assert result["pending_chunks"][0]["range"] == "1-2"
    assert result["refresh_aux"] is True
    # 10 次片级调用 + aux 重建（声音/L2/审计/漂移，约 24 次）。
    assert result["aux_rebuild_calls"] == 24
    assert result["estimated_calls"] == 34
    assert "需重跑 1 片" in result["recommendation"]


def test_plan_incremental_counts_cross_version_fill(monkeypatch):
    monkeypatch.setattr(
        "app.style.narrative.distill_resume_scope", lambda *a, **k: "new")
    monkeypatch.setattr(
        "app.style.incremental._latest_scope", lambda *a, **k: "old")
    monkeypatch.setattr(
        "app.style.narrative._load_done_chunks", lambda *a, **k: {})
    monkeypatch.setattr(
        "app.style.narrative._load_novel_chapters",
        lambda db, nid: [(1, "第一段")])
    monkeypatch.setattr(
        "app.style.narrative.sample_chapters_for_tier",
        lambda chapters, cfg: chapters)
    monkeypatch.setattr(
        "app.style.narrative._chunk_key",
        lambda nid, cr, text: f"k{nid}-{cr}")
    monkeypatch.setattr(
        "app.style.narrative.resolve_tier",
        lambda tier: SimpleNamespace(key="full", name="完整"))
    monkeypatch.setattr(
        "app.style.narrative.tier_with_sampling",
        lambda cfg, cap: cfg)
    project = SimpleNamespace(
        id=1, reference_novel_ids=[7], narrative_tier="full",
        style_narrative={"rules": {}})
    db = _DB(rows=[SimpleNamespace(id=1)])
    result = plan_incremental(db, project)
    assert result["scope_match"] is False
    assert result["deep_fill_calls"] == 1
    assert len(result["deep_dims_missing"]) == 5
    # 1 片 × 10 次 + aux 重建 24 次 + 跨版本补维 1 次
    assert result["estimated_calls"] == 35
    assert "补维" in result["recommendation"]


def test_chunk_call_count_matches_prompt_groups(monkeypatch):
    from app.style import narrative

    monkeypatch.setattr(
        "app.style.dimension_registry.active_dimensions",
        lambda db: list(narrative.NARRATIVE_DIMENSIONS)
        + ["道具视角反打", "重复段落的仪式化复现"],
    )
    cfg = SimpleNamespace(
        key="full", dimensions=tuple(narrative.NARRATIVE_DIMENSIONS))
    # 角色组 + 叙事组 + 节拍 + 潜台词 + 幽默 + 4 个通用动态维 + 2 个已采纳维。
    assert narrative.chunk_call_count(
        cfg, None, first_chunk=False) == 11
    # 全书第一片多一条反向禁忌。
    assert narrative.chunk_call_count(
        cfg, None, first_chunk=True) == 12


def test_invalidate_aux_deletes_rows():
    db = _DB(rows=[SimpleNamespace(id=1), SimpleNamespace(id=2)])
    removed = invalidate_aux(db, 1, "scope1")
    assert removed == 2
    assert db.deleted == 2
    assert db.commits == 1


def test_remap_moves_only_kept_non_aux_rows():
    kept = SimpleNamespace(chunk_key="k1", scope="old")
    changed = SimpleNamespace(chunk_key="k2", scope="old")
    aux = SimpleNamespace(chunk_key="aux_voice_7", scope="old")
    db = _DB(rows=[kept, changed, aux])
    moved = remap_chunks(db, 1, "old", "new", keep_keys={"k1"})
    assert moved == 1
    assert kept.scope == "new"
    assert changed.scope == "old"
    assert aux.scope == "old"


def test_prepare_incremental_run_remaps_and_clears_aux(monkeypatch):
    monkeypatch.setattr(
        incremental, "plan_incremental",
        lambda db, project: {
            "scope": "new", "baseline_scope": "old", "scope_match": False,
            "reusable_keys": ["k1"], "reusable_chunks": 1,
            "pending_chunks": [{"range": "1-5"}], "aux_cached": 1,
            "refresh_aux": True,
        },
    )
    monkeypatch.setattr(
        incremental, "invalidate_aux", lambda db, project_id, scope: 1)
    row = SimpleNamespace(chunk_key="k1", scope="old")
    db = _DB(rows=[row])
    result = prepare_incremental_run(db, SimpleNamespace(id=1))
    assert result["action"] == "remapped"
    assert result["moved"] == 1
    assert result["aux_moved"] == 0
    assert result["aux_removed"] == 1
    assert row.scope == "new"


def test_prepare_remaps_aux_when_content_unchanged(monkeypatch):
    monkeypatch.setattr(
        incremental, "plan_incremental",
        lambda db, project: {
            "scope": "new", "baseline_scope": "old", "scope_match": False,
            "reusable_keys": ["k1"], "reusable_chunks": 1,
            "pending_chunks": [], "aux_cached": 2, "refresh_aux": False,
        },
    )
    aux = SimpleNamespace(chunk_key="aux_voice_7", scope="old")
    db = _DB(rows=[aux])
    result = prepare_incremental_run(db, SimpleNamespace(id=1))
    assert result["aux_moved"] == 1
    assert result["aux_removed"] == 0
    assert aux.scope == "new"


def test_incremental_summary_shapes_response():
    summary = incremental_summary({
        "scope_match": False,
        "reusable_chunks": 634,
        "pending_chunks": [{"range": "1-5"}],
        "aux_cached": 2,
        "refresh_aux": True,
        "estimated_calls": 12,
        "background_calls": 7,
        "estimated_total_calls": 19,
        "recommendation": "需重跑 1 片",
    })
    assert summary["pending_chunks"] == 1
    assert summary["pending_ranges"] == ["1-5"]
    assert summary["estimated_calls"] == 12
    assert summary["background_calls"] == 7
    assert summary["estimated_total_calls"] == 19
