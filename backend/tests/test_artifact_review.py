# -*- coding: utf-8 -*-
"""蒸馏 md 数据包审核：通过 / 不通过两种回执。"""
from __future__ import annotations

import pathlib
import sys
import types

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.agents.artifact_review import (  # noqa: E402
    execute_artifact_rework,
    review_artifact,
)


class _DB:
    def commit(self):
        pass


def _artifact(tmp_path, files, source):
    root = tmp_path / "v1"
    root.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    manifest = {
        "files": [
            {"path": name, "chars": len(content),
             "evidence_refs": content.count("第")}
            for name, content in files.items()
        ],
        "source": source,
    }
    return types.SimpleNamespace(
        path=str(root), manifest=manifest, review=None,
        review_round=0, status="reviewing",
    )


def test_pass_when_package_complete(tmp_path):
    files = {
        "总纲.md": "# 总纲\n第1章 事件",
        "时间线.md": "第1章 事件",
        "文风规则.md": (
            "- 这是一条足够长的可执行规则说明文字\n"
            "- 第二条足够长的可执行规则说明文字"
        ),
        "证据索引.md": "| 时间线 | 第1章 | 事件 |",
        "小纲.md": "- 第1章 开端",
        "人物卡/陈默.md": "## 身份\n外卖员\n## 弧线\n从逃避到承担",
    }
    artifact = _artifact(tmp_path, files, {"timeline": 1, "characters": 1})
    review = review_artifact(_DB(), artifact)
    assert review["verdict"] == "pass"
    assert review["score"] >= 70
    assert artifact.status == "passed"


def test_fail_when_package_incomplete(tmp_path):
    artifact = _artifact(tmp_path, {"总纲.md": ""}, {"timeline": 0, "characters": 0})
    review = review_artifact(_DB(), artifact)
    assert review["verdict"] == "fail"
    codes = {i["code"] for i in review["issues"]}
    assert "INCOMPLETE_PACKAGE" in codes
    assert "MISSING_DATA" in codes
    assert review["rework"]["scope"] in ("targeted", "full")
    assert artifact.status == "rework"


def test_review_flags_dimension_for_targeted_rerun(tmp_path):
    files = {
        "总纲.md": "第1章 事件",
        "时间线.md": "第1章 事件",
        "文风规则.md": "- 规则",
        "证据索引.md": "| 时间线 | 第1章 | 事件 |",
        "小纲.md": "- 第1章 开端",
        "人物卡/陈默.md": "## 身份\n外卖员\n## 弧线\n成长",
    }
    artifact = _artifact(tmp_path, files, {"timeline": 1, "characters": 1})
    narrative = {"rules": {"人物描写手法": [{"rule": "太短"}, {"rule": "也短"}]}}
    review = review_artifact(_DB(), artifact, narrative=narrative)
    dimensions = {
        item.get("dimension")
        for item in review["issues"]
        if item.get("dimension")
    }
    assert "人物描写手法" in dimensions


def test_execute_rework_no_dimension_returns_no_action():
    artifact = types.SimpleNamespace(
        review={"issues": [{"code": "MISSING_DATA"}]},
        novel_id=9, distill_run_id=24, id=1,
    )
    result = execute_artifact_rework(
        _DB(), types.SimpleNamespace(id=50), object(), artifact=artifact)
    assert result["status"] == "no_action"


def test_execute_rework_calls_rerun_and_repack(monkeypatch):
    import app.agents.artifact_review as review_mod
    import app.style.rework as rework_mod

    calls = {}
    monkeypatch.setattr(
        rework_mod, "rerun_narrative_dimensions",
        lambda db, project, dims, provider=None: (
            calls.__setitem__("dims", dims) or {"status": "regenerated"}
        ),
    )
    new_artifact = types.SimpleNamespace(id=9)
    monkeypatch.setattr(
        review_mod, "pack_and_review",
        lambda db, project, novel_id=None, run_id=None: (
            new_artifact, {"verdict": "pass"}
        ),
    )
    artifact = types.SimpleNamespace(
        review={"issues": [{"code": "LOW_VALUE", "dimension": "人物描写手法"}]},
        novel_id=9, distill_run_id=24, id=1,
    )
    result = execute_artifact_rework(
        _DB(), types.SimpleNamespace(id=50), object(), artifact=artifact)
    assert result["status"] == "reworked"
    assert calls["dims"] == ["人物描写手法"]
    assert result["artifact_id"] == 9
