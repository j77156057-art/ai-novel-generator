"""章模式扩展规划：新章必须与「已被分配到该章的现存节点」同向。

背景（2026-12-02 实测）：项目 47 第 9 章扩展时，章纲起草成《窗口》，
但章号实际消费的节点是 n9《涨档》，正文写完节点退出条件没被兑现。
根因是扩展时既有节点数多于章数，新章会消费 `order[c-1]`，而旧实现
仍按 count 追加新节点、章纲也完全没看节点。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.agents import plan_extension


def _nodes(order_ids):
    return {
        nid: {
            "id": nid,
            "kind": "main",
            "title": f"节点{nid}",
            "entry_condition": f"{nid}进入",
            "exit_condition": f"{nid}退出",
            "beats": [],
            "chapter_start": 0,
            "chapter_end": 0,
        }
        for nid in order_ids
    }


def _project(outline_count: int, node_count: int) -> SimpleNamespace:
    order = [f"n{i}" for i in range(1, node_count + 1)]
    nodes = _nodes(order)
    return SimpleNamespace(
        id=1,
        premise="保存权威",
        outline=[f"第{i}章：旧章纲" for i in range(1, outline_count + 1)],
        plot_timeline={
            "nodes": nodes,
            "order": order,
            "done": [f"n{i}" for i in range(1, outline_count + 1)],
            "current_node": f"n{outline_count}",
        },
        plot_bible=None,
    )


def test_nodes_consumed_by_new_chapters_maps_positionally():
    order = [f"n{i}" for i in range(1, 16)]
    # 8 章 / 15 节点：第 9 章消费 order[8] = n9
    assert plan_extension._nodes_consumed_by_new_chapters(order, 8, 1) == [(9, "n9")]
    # 只剩 1 个预留节点：第 10 章必须走新节点
    assert plan_extension._nodes_consumed_by_new_chapters(order[:9], 8, 2) == [(9, "n9")]
    # 节点数与章数相等：没有可消费的
    assert plan_extension._nodes_consumed_by_new_chapters(order[:8], 8, 1) == []
    # 空章纲：第 1 章从 order[0] 开始
    assert plan_extension._nodes_consumed_by_new_chapters(["n1", "n2"], 0, 1) == [(1, "n1")]


def test_extend_chapters_reuses_existing_node_and_aligns_outline(monkeypatch):
    project = _project(outline_count=8, node_count=15)
    project.plot_timeline["nodes"]["n9"].update({
        "title": "涨档",
        "entry_condition": "演示过关，登记员回到桌后改单子。",
        "exit_condition": "评级单从萌动初期改成萌动中期，新单子递到手里。",
    })
    captured = {}

    def fake_draft(project_id, body, db):
        captured["direction"] = body.direction
        return {
            "validation": {"ok": True},
            "source_fingerprint": "fp",
            "entries": [{"chapter": 9, "entry": "第9章事件"}],
        }

    def fake_apply(*args, **kwargs):
        captured["applied"] = True

    def boom_propose(*args, **kwargs):
        raise AssertionError("有现成节点可消费时不应再调用提案模型")

    def boom_append(*args, **kwargs):
        raise AssertionError("有现成节点可消费时不应追加新节点")

    monkeypatch.setattr("app.routers.chapter_outline.draft_chapter_outline", fake_draft)
    monkeypatch.setattr("app.routers.chapter_outline.apply_chapter_outline", fake_apply)
    monkeypatch.setattr(plan_extension, "_propose", boom_propose)
    monkeypatch.setattr(plan_extension, "_append_chapter_nodes", boom_append)
    monkeypatch.setattr(
        "app.generation.engine._timeline_progress", lambda db, proj: (8, True)
    )
    monkeypatch.setattr(
        "app.generation.engine._timeline_state_for", lambda *a, **k: None
    )

    result = plan_extension._extend_chapters(None, project, None, 1)

    assert result["status"] == "extended"
    assert result["nodes"] == []
    assert result["reused_nodes"] == [{"chapter": 9, "node_id": "n9"}]
    assert "涨档" in captured["direction"]
    assert "萌动中期" in captured["direction"]
    assert captured.get("applied") is True


def test_extend_chapters_appends_node_when_no_surplus(monkeypatch):
    project = _project(outline_count=8, node_count=8)
    captured = {}

    def fake_draft(project_id, body, db):
        captured["direction"] = body.direction
        return {
            "validation": {"ok": True},
            "source_fingerprint": "fp",
            "entries": [{"chapter": 9, "entry": "第9章事件"}],
        }

    def fake_apply(*args, **kwargs):
        captured["applied"] = True

    def fake_propose(provider, authority, nodes, count, feedback, extra=None):
        captured["propose_count"] = count
        captured["propose_extra"] = extra
        return ([{
            "title": "新点", "emotion": "爽",
            "entry_condition": "e", "exit_condition": "x", "beats": [],
        }], [])

    def fake_append(db, project_, accepted, timeline, nodes, order):
        captured["appended"] = len(accepted)
        return [{"node_id": "n9", "title": "新点"}]

    monkeypatch.setattr("app.routers.chapter_outline.draft_chapter_outline", fake_draft)
    monkeypatch.setattr("app.routers.chapter_outline.apply_chapter_outline", fake_apply)
    monkeypatch.setattr(plan_extension, "_propose", fake_propose)
    monkeypatch.setattr(plan_extension, "_append_chapter_nodes", fake_append)
    monkeypatch.setattr(
        "app.generation.engine._timeline_progress", lambda db, proj: (8, True)
    )
    monkeypatch.setattr(
        "app.generation.engine._timeline_state_for", lambda *a, **k: None
    )

    result = plan_extension._extend_chapters(None, project, None, 1)

    assert result["status"] == "extended"
    assert result["reused_nodes"] == []
    assert result["nodes"] == [{"node_id": "n9", "title": "新点"}]
    assert captured["propose_count"] == 1
    assert captured["appended"] == 1
    assert "剧情点已经存在" not in captured["direction"]
