"""流式讨论（/chat/stream）必须把工具轮提出的写操作卡带出来。

背景：助手页默认走流式讨论，取证轮的 `gather_only=True` 只收集资料、
不执行写操作。若 done 阶段不把 `tool_results` 里的 `propose_operation`
卡片带出来，「改章纲」这类请求在正常对话里永远不出现确认卡 —— 只有流式
完全失败回落 /qa 时才有。本测试守这条接线。
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.models import Project
from app.routers import assistant as assistant_router


@pytest.fixture(autouse=True)
def _clean_state():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


def _project() -> int:
    db = SessionLocal()
    try:
        proj = Project(
            title="流式提卡测试",
            target_length=5000,
            mode="quick",
            status="created",
            generation_length=3000,
            premise="一个雨夜的悬疑故事。",
            outline=["第1章《起点》：陈默捡到铜镜。"],
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        return proj.id
    finally:
        db.close()


def _done_events(text: str) -> list[dict]:
    out: list[dict] = []
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        raw = line[len("data:"):].strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except ValueError:
            continue
        if isinstance(payload, dict) and payload.get("type") == "done":
            out.append(payload)
    return out


def test_chat_stream_carries_propose_operation_card(monkeypatch):
    pid = _project()

    def fake_iter(**_kwargs):
        yield ("result", {
            "tool_results": {
                "propose_operation": {
                    "ok": True,
                    "pending_action": {
                        "kind": "chapter_outline_put",
                        "title": "改写第 1 章章纲",
                        "detail": {"chapter": 1},
                        "endpoint": f"/api/projects/{pid}/chapter-outline/1",
                        "method": "PUT",
                        "body": {
                            "entry": "第1章《起点》：陈默在雨夜捡到铜镜。",
                            "expected_fingerprint": "fp",
                            "confirm": True,
                        },
                    },
                }
            },
            "tool_trace": [],
            "tool_steps": 0,
            "forced_wrap_up": False,
            "evidence_lines": [],
            "evidence_rows": [],
        })

    class FakeProvider:
        model = "fake-model"

        def stream_chat(self, system, user):  # noqa: ARG002 - 测试桩
            yield "我把这次修改整理成待确认卡片了。"

    monkeypatch.setattr(assistant_router, "_qa_answer_with_tools_iter", fake_iter)
    monkeypatch.setattr(
        assistant_router, "_build_chat_context", lambda *a, **k: ("", [], [])
    )
    monkeypatch.setattr(assistant_router, "_needs_tool_round", lambda q: True)
    monkeypatch.setattr(
        assistant_router, "_ensure_assistant_provider", lambda: FakeProvider()
    )

    from app.main import app as fastapi_app

    with TestClient(fastapi_app) as client:
        with client.stream(
            "POST",
            "/api/assistant/chat/stream",
            json={"project_id": pid, "query": "帮我改第 1 章的章纲"},
        ) as resp:
            assert resp.status_code == 200
            body = "".join(resp.iter_text())

    done = _done_events(body)
    assert done, body[:500]
    cards = done[-1]["pending_actions"]
    assert [c["kind"] for c in cards] == ["chapter_outline_put"]
    assert cards[0]["method"] == "PUT"
    assert cards[0]["body"]["confirm"] is True


def test_chat_stream_without_cards_stays_empty(monkeypatch):
    pid = _project()

    def fake_iter(**_kwargs):
        yield ("result", {
            "tool_results": {}, "tool_trace": [], "tool_steps": 0,
            "forced_wrap_up": False, "evidence_lines": [], "evidence_rows": [],
        })

    class FakeProvider:
        model = "fake-model"

        def stream_chat(self, system, user):  # noqa: ARG002
            yield "这段的节奏还可以。"

    monkeypatch.setattr(assistant_router, "_qa_answer_with_tools_iter", fake_iter)
    monkeypatch.setattr(
        assistant_router, "_build_chat_context", lambda *a, **k: ("", [], [])
    )
    monkeypatch.setattr(assistant_router, "_needs_tool_round", lambda q: True)
    monkeypatch.setattr(
        assistant_router, "_ensure_assistant_provider", lambda: FakeProvider()
    )

    from app.main import app as fastapi_app

    with TestClient(fastapi_app) as client:
        with client.stream(
            "POST",
            "/api/assistant/chat/stream",
            json={"project_id": pid, "query": "这段的节奏怎么样"},
        ) as resp:
            body = "".join(resp.iter_text())

    done = _done_events(body)
    assert done
    assert done[-1]["pending_actions"] == []
    # 需要工具的提问却没有调用任何工具 → 明示本次未启用工具，不等同于工具轮成功。
    assert "未调用工具" in done[-1]["tool_fallback_reason"]
    assert "待确认卡" in done[-1]["tool_fallback_reason"]


def _events(text: str, kind: str) -> list[dict]:
    found: list[dict] = []
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        try:
            payload = json.loads(line[len("data:"):].strip())
        except ValueError:
            continue
        if isinstance(payload, dict) and payload.get("type") == kind:
            found.append(payload)
    return found


def test_chat_stream_tool_round_failure_surfaces_tool_disabled_notice(monkeypatch):
    pid = _project()
    seen: dict[str, str] = {}

    def fake_iter(**_kwargs):
        raise RuntimeError("OpenCodeGo chat 调用失败: 连接重置")
        yield  # pragma: no cover - 让它保持生成器形态

    class FakeProvider:
        model = "fake-model"

        def stream_chat(self, system, user):
            seen["system"] = system
            seen["user"] = user
            yield "已把修改整理成待确认卡，点确认即可写入。"

    monkeypatch.setattr(assistant_router, "_qa_answer_with_tools_iter", fake_iter)
    monkeypatch.setattr(
        assistant_router, "_build_chat_context", lambda *a, **k: ("", [], [])
    )
    monkeypatch.setattr(assistant_router, "_needs_tool_round", lambda q: True)
    monkeypatch.setattr(
        assistant_router, "_ensure_assistant_provider", lambda: FakeProvider()
    )

    from app.main import app as fastapi_app

    with TestClient(fastapi_app) as client:
        with client.stream(
            "POST", "/api/assistant/chat/stream",
            json={"project_id": pid, "query": "请帮我改第 1 章章纲并给我确认卡"},
        ) as resp:
            assert resp.status_code == 200
            body = "".join(resp.iter_text())

    done = _done_events(body)
    assert done, body[:500]
    payload = done[-1]
    assert payload["pending_actions"] == []
    assert payload["tool_mode"] == "chat"
    assert "工具轮调用失败" in payload["tool_fallback_reason"]
    assert "无法生成或执行待确认卡" in payload["tool_fallback_reason"]
    # 回答模型与前端拿到同一事实：系统提示明确禁止空承诺，用户侧也会看到。
    assert "本次未启用工具" in seen["system"]
    assert "不得声称" in seen["system"] and "已提交待确认卡" in seen["system"]
    assert "本次未启用工具" in seen["user"]
    steps = _events(body, "steps")
    flat = [step for frame in steps for step in (frame.get("steps") or [])]
    assert any(step.get("name") == "工具状态" and step.get("meta") == "本次未启用工具" for step in flat)


def test_chat_stream_tool_results_without_trace_do_not_claim_tools_disabled(monkeypatch):
    """有真实卡片产出（即便测试桩没填 trace）不应误报「未启用工具」。"""
    pid = _project()

    def fake_iter(**_kwargs):
        yield ("result", {
            "tool_results": {"propose_operation": {"ok": True, "pending_action": {
                "kind": "proposal", "title": "改设定卡", "endpoint": "/api/assistant/proposals",
                "method": "POST", "detail": {}, "body": {"project_id": pid, "after_text": "新文本"},
            }}},
            "tool_trace": [], "tool_steps": 0, "forced_wrap_up": False,
            "evidence_lines": [], "evidence_rows": [],
        })

    class FakeProvider:
        model = "fake-model"

        def stream_chat(self, system, user):  # noqa: ARG002
            yield "卡片已生成，尚未写入。"

    monkeypatch.setattr(assistant_router, "_qa_answer_with_tools_iter", fake_iter)
    monkeypatch.setattr(
        assistant_router, "_build_chat_context", lambda *a, **k: ("", [], [])
    )
    monkeypatch.setattr(assistant_router, "_needs_tool_round", lambda q: True)
    monkeypatch.setattr(
        assistant_router, "_ensure_assistant_provider", lambda: FakeProvider()
    )

    from app.main import app as fastapi_app

    with TestClient(fastapi_app) as client:
        with client.stream(
            "POST", "/api/assistant/chat/stream",
            json={"project_id": pid, "query": "帮我改老周的设定卡"},
        ) as resp:
            body = "".join(resp.iter_text())

    done = _done_events(body)
    assert done and len(done[-1]["pending_actions"]) == 1
    assert done[-1]["tool_fallback_reason"] == ""
