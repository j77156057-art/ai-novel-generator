# -*- coding: utf-8 -*-
"""项目级生成租约互斥：助手同步生成 / 自动返修 / 作者编排 / 动作提案共用同一把锁。

背景：作者编排（`author_jobs.run_author_job`）与 `/api/generate` 都占
`app.generation.inflight` 租约，但 `/api/assistant/invoke-generation`、
`/auto-repair` 与动作提案的 `invoke_generation` 此前不占——同时触发会并发
写正文。本文件钉死：

1. 助手入口拿不到租约 → 409，且不执行生成；
2. 助手入口正常结束 → 释放租约；
3. 上层已持有租约时（作者编排的正文返修）→ `hold_lease=False` 不自锁、
   也不释放别人的租约；
4. 返修 HTTP 入口自己占租约；实现体 `run_auto_repair` 不占；
5. 动作提案 `invoke_generation` 占租约，忙时抛 `generation_busy`。
"""
from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import app.routers.assistant_generation as ag  # noqa: E402
import app.routers.auto_repair as ar  # noqa: E402
from app.agents import action_proposals as ap  # noqa: E402
from app.generation import inflight  # noqa: E402


def _body(project_id: int = 11) -> ag.AssistantInvokeGenerationRequest:
    return ag.AssistantInvokeGenerationRequest(
        project_id=project_id, action="generate_next", instruction="继续写下一章",
    )


@pytest.fixture(autouse=True)
def _clean_leases():
    inflight.reset()
    yield
    inflight.reset()


def _patch_project(monkeypatch, project_id: int = 11):
    monkeypatch.setattr(
        ag, "_require_project", lambda db, pid: SimpleNamespace(id=project_id)
    )


def test_invoke_generation_refuses_when_project_busy(monkeypatch):
    _patch_project(monkeypatch)
    called = {"body": False}

    def _body_impl(*args, **kwargs):
        called["body"] = True
        return {"ok": True}

    monkeypatch.setattr(ag, "_invoke_generation_body", _body_impl)
    assert inflight.try_begin(11) is True
    with pytest.raises(HTTPException) as exc:
        ag._invoke_generation_impl(_body(), None, hold_lease=True)
    assert exc.value.status_code == 409
    assert called["body"] is False


def test_invoke_generation_releases_lease_after_success(monkeypatch):
    _patch_project(monkeypatch)
    monkeypatch.setattr(
        ag, "_invoke_generation_body", lambda *a, **k: {"ok": True}
    )
    result = ag._invoke_generation_impl(_body(), None, hold_lease=True)
    assert result == {"ok": True}
    assert inflight.is_in_flight(11) is False


def test_invoke_generation_releases_lease_on_failure(monkeypatch):
    _patch_project(monkeypatch)

    def boom(*args, **kwargs):
        raise RuntimeError("渠道超时")

    monkeypatch.setattr(ag, "_invoke_generation_body", boom)
    with pytest.raises(RuntimeError):
        ag._invoke_generation_impl(_body(), None, hold_lease=True)
    assert inflight.is_in_flight(11) is False


def test_invoke_generation_skips_lease_when_upper_layer_holds_it(monkeypatch):
    """作者编排持有租约后调返修：不能自锁，也不能释放别人的租约。"""
    _patch_project(monkeypatch)
    monkeypatch.setattr(
        ag, "_invoke_generation_body", lambda *a, **k: {"ok": True}
    )
    assert inflight.try_begin(11, ttl=inflight.AUTHOR_LEASE_SECONDS) is True
    result = ag._invoke_generation_impl(_body(), None, hold_lease=False)
    assert result == {"ok": True}
    assert inflight.is_in_flight(11) is True


def test_auto_repair_route_refuses_when_project_busy(monkeypatch):
    called = {"impl": False}

    def _impl(*args, **kwargs):
        called["impl"] = True
        return {"ok": True}

    monkeypatch.setattr(ar, "run_auto_repair", _impl)
    assert inflight.try_begin(12) is True
    with pytest.raises(HTTPException) as exc:
        ar.auto_repair_segment(12, 1, None, None)
    assert exc.value.status_code == 409
    assert called["impl"] is False


def test_auto_repair_route_releases_lease(monkeypatch):
    monkeypatch.setattr(ar, "run_auto_repair", lambda *a, **k: {"ok": True})
    assert ar.auto_repair_segment(12, 1, None, None) == {"ok": True}
    assert inflight.is_in_flight(12) is False


def test_run_auto_repair_does_not_take_lease(monkeypatch):
    """实现体不占租约：上层已持有时仍能继续（这里以 404 证明没被 409 挡）。"""

    class _FakeDB:
        def get(self, model, pk):
            return SimpleNamespace(id=pk)

        def scalars(self, stmt):
            return SimpleNamespace(first=lambda: None)

    assert inflight.try_begin(12, ttl=inflight.AUTHOR_LEASE_SECONDS) is True
    with pytest.raises(HTTPException) as exc:
        ar.run_auto_repair(12, 1, None, _FakeDB())
    assert exc.value.status_code == 404
    assert inflight.is_in_flight(12) is True


def _patch_action_proposal(monkeypatch, project_id: int = 13):
    from app.agents import workflow
    from app.generation import chapter_labels, engine

    monkeypatch.setattr(workflow, "generation_block", lambda *a, **k: None)
    monkeypatch.setattr(
        chapter_labels, "resolve",
        lambda db, project, raw: {"label": "第1章"},
    )
    called = {"generate": False}

    def _generate(*args, **kwargs):
        called["generate"] = True
        return {"segment_no": 1, "text": "新正文"}

    monkeypatch.setattr(engine, "generate_next_segment", _generate)
    return called


def test_action_proposal_invoke_generation_refuses_when_busy(monkeypatch):
    called = _patch_action_proposal(monkeypatch)
    project = SimpleNamespace(id=13)
    assert inflight.try_begin(13) is True
    with pytest.raises(ap.ActionProposalError) as exc:
        ap._exec_invoke_generation(
            None, project, SimpleNamespace(body_json={}))
    assert exc.value.code == "generation_busy"
    assert called["generate"] is False


def test_action_proposal_invoke_generation_releases_lease(monkeypatch):
    _patch_action_proposal(monkeypatch)
    project = SimpleNamespace(id=13)
    result = ap._exec_invoke_generation(
        None, project, SimpleNamespace(body_json={}))
    assert result["segment_no"] == 1
    assert inflight.is_in_flight(13) is False


def test_action_proposal_invoke_generation_releases_lease_on_failure(monkeypatch):
    from app.agents import workflow
    from app.generation import chapter_labels, engine

    monkeypatch.setattr(workflow, "generation_block", lambda *a, **k: None)
    monkeypatch.setattr(
        chapter_labels, "resolve", lambda db, project, raw: {"label": "第1章"})

    def boom(*args, **kwargs):
        raise RuntimeError("渠道超时")

    monkeypatch.setattr(engine, "generate_next_segment", boom)
    project = SimpleNamespace(id=13)
    with pytest.raises(RuntimeError):
        ap._exec_invoke_generation(None, project, SimpleNamespace(body_json={}))
    assert inflight.is_in_flight(13) is False
