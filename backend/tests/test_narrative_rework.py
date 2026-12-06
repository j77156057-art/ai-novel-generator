# -*- coding: utf-8 -*-
"""蒸馏维度级重蒸：默认合并保留旧规则，替换模式有数量保护。"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.style import rework  # noqa: E402


class _DB:
    def __init__(self):
        self.committed = False

    def commit(self):
        self.committed = True


def test_rerun_merges_target_dimension_by_default(monkeypatch):
    monkeypatch.setattr(
        rework, "extract_narrative_profile",
        lambda *a, **k: {"rules": {"人物描写手法": [{"rule": "新"}]}, "rejected": 0},
    )
    project = SimpleNamespace(
        style_narrative={
            "tier": "full", "n_chapters": 30,
            "rules": {
                "人物描写手法": [{"rule": "旧"}],
                "对白风格": [{"rule": "对白旧"}],
            },
        },
        reference_novel_ids=[9], narrative_tier="full",
    )
    db = _DB()
    result = rework.rerun_narrative_dimensions(
        db, project, ["人物描写手法"], provider=object())
    assert result["status"] == "regenerated"
    rules = project.style_narrative["rules"]
    assert [item["rule"] for item in rules["人物描写手法"]] == ["旧", "新"]
    assert rules["对白风格"] == [{"rule": "对白旧"}]
    assert result["stats"]["人物描写手法"] == {
        "before": 1, "fresh": 1, "added": 1, "after": 2,
    }
    assert db.committed


def test_rerun_replace_mode_guards_against_shrink(monkeypatch):
    monkeypatch.setattr(
        rework, "extract_narrative_profile",
        lambda *a, **k: {"rules": {"人物描写手法": [{"rule": "新"}]}, "rejected": 0},
    )
    project = SimpleNamespace(
        style_narrative={
            "tier": "full", "n_chapters": 30,
            "rules": {
                "人物描写手法": [{"rule": f"旧{i}"} for i in range(10)],
            },
        },
        reference_novel_ids=[9], narrative_tier="full",
    )
    db = _DB()
    result = rework.rerun_narrative_dimensions(
        db, project, ["人物描写手法"], provider=object(), merge=False)
    assert result["status"] == "rejected_by_guard"
    assert len(project.style_narrative["rules"]["人物描写手法"]) == 10
    assert not db.committed


def test_rerun_replace_mode_allows_when_volume_kept(monkeypatch):
    fresh = [{"rule": f"新{i}"} for i in range(10)]
    monkeypatch.setattr(
        rework, "extract_narrative_profile",
        lambda *a, **k: {"rules": {"人物描写手法": fresh}, "rejected": 0},
    )
    project = SimpleNamespace(
        style_narrative={
            "tier": "full", "n_chapters": 30,
            "rules": {
                "人物描写手法": [{"rule": f"旧{i}"} for i in range(10)],
            },
        },
        reference_novel_ids=[9], narrative_tier="full",
    )
    result = rework.rerun_narrative_dimensions(
        _DB(), project, ["人物描写手法"], provider=object(), merge=False)
    assert result["status"] == "regenerated"
    assert project.style_narrative["rules"]["人物描写手法"] == fresh


def test_rerun_skips_auxiliary_steps(monkeypatch):
    captured = {}

    def fake_extract(*args, **kwargs):
        captured.update(kwargs)
        return {"rules": {"人物描写手法": []}, "rejected": 0}

    monkeypatch.setattr(rework, "extract_narrative_profile", fake_extract)
    project = SimpleNamespace(
        style_narrative={"tier": "full", "n_chapters": 30, "rules": {"人物描写手法": []}},
        reference_novel_ids=[9], narrative_tier="full",
    )
    rework.rerun_narrative_dimensions(
        _DB(), project, ["人物描写手法"], provider=object())
    assert captured.get("with_aux") is False


def test_rerun_blocks_without_archive():
    project = SimpleNamespace(
        style_narrative=None, reference_novel_ids=[9], narrative_tier="full")
    result = rework.rerun_narrative_dimensions(
        _DB(), project, ["人物描写手法"], provider=object())
    assert result["status"] == "blocked"


def test_rerun_rejects_unknown_dimensions():
    project = SimpleNamespace(
        style_narrative={"tier": "full", "rules": {"人物描写手法": []}},
        reference_novel_ids=[9], narrative_tier="full",
    )
    result = rework.rerun_narrative_dimensions(
        _DB(), project, ["不存在的维度"], provider=object())
    assert result["status"] == "failed"
