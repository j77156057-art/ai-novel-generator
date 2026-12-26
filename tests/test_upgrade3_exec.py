"""upgrade3 可观测性：真实开始/完成工具事件、心跳不回退写作、收尾待确认可读。

这些测试走真实 `/api/assistant/chat/stream` 路由（只替换 provider 与工具轮桩），
不是只测手工构造的 `_ExecPhase`。
"""
from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.models import Project
from app.routers import assistant as assistant_router


def _project() -> int:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        project = Project(
            title="执行轨迹测试", target_length=5000, mode="quick",
            status="created", generation_length=3000,
            premise="一个雨夜悬案。", outline=["第1章《起点》：她拆开信。"],
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        return project.id
    finally:
        db.close()


def _frames(text: str) -> list[dict]:
    out: list[dict] = []
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        raw = line[len("data:"):].strip()
        if raw:
            try:
                parsed = json.loads(raw)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                out.append(parsed)
    return out


def _exec(frames: list[dict]) -> list[dict]:
    return [f for f in frames if f.get("type") == "exec_event"]


class _Provider:
    model = "fake-upgrade3"

    def __init__(self, events=None, chunks=None):
        self.events = events
        self.chunks = chunks or ["好的。"]

    def stream_chat(self, system, user):  # noqa: ARG002
        for chunk in self.chunks:
            yield chunk

    def stream_chat_events(self, system, user):  # noqa: ARG002
        if self.events is not None:
            yield from (self.events() if callable(self.events) else self.events)
        else:
            for chunk in self.chunks:
                yield ("content", chunk)


def _post_stream(monkeypatch, pid: int, provider: _Provider, *, tool_iter=None,
                 needs_tools: bool = False) -> list[dict]:
    def empty_iter(**kwargs):  # noqa: ARG001
        yield ("result", {
            "tool_results": {}, "tool_trace": [], "tool_steps": 0,
            "forced_wrap_up": False, "evidence_lines": [], "evidence_rows": [],
        })

    monkeypatch.setattr(assistant_router, "_qa_answer_with_tools_iter",
                        tool_iter or empty_iter)
    monkeypatch.setattr(assistant_router, "_build_chat_context",
                        lambda *a, **k: ("", [], []))
    monkeypatch.setattr(assistant_router, "_needs_tool_round",
                        lambda q: needs_tools)
    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider",
                        lambda: provider)
    from app.main import app as fastapi_app

    with TestClient(fastapi_app) as client:
        with client.stream(
            "POST", "/api/assistant/chat/stream",
            json={"project_id": pid, "query": "这段最后一句怎么收？"},
        ) as resp:
            assert resp.status_code == 200
            body = "".join(resp.iter_text())
    return _frames(body)


def test_route_heartbeat_during_writing_never_reverts_to_thinking(monkeypatch):
    """正文块间隔超过心跳超时：心跳只续计时，不能把「写正文」打回「思考」。"""
    pid = _project()
    monkeypatch.setattr(assistant_router, "_THINK_INTERVAL_MS", 0)

    def events():
        time.sleep(0.30)
        yield ("content", "第一段")
        # 留足 > 心跳超时（0.25s）的余量，避免慢 CI 上第二个正文块抢在心跳前到达。
        time.sleep(0.80)
        yield ("content", "第二段")

    frames = _post_stream(monkeypatch, pid, _Provider(events=events()))
    execs = _exec(frames)
    phases = [item["phase"] for item in execs]

    assert "writing" in phases and "done" in phases
    first_writing = phases.index("writing")
    after_writing = phases[first_writing:]
    # 只有收尾阶段允许离开 writing；心跳/后续正文都不得出现 thinking。
    assert "thinking" not in after_writing
    assert "finalizing" in after_writing
    # 写作期间长出过真实心跳（说明确实经过了静默间隔），而不是测试桩没触发。
    assert any(item.get("thinking") for item in execs[first_writing:]
               if item["phase"] == "writing")
    done = [item for item in execs if item["phase"] == "done"][-1]
    assert done.get("pending_count") == 0
    assert done.get("message")


def test_route_emits_tool_running_before_completion_with_same_tool_seq(monkeypatch):
    pid = _project()
    entry = {
        "step": 1, "seq": 1, "name": "read_chapter_outline",
        "arguments": "chapter=1", "status": "ok", "latency_ms": 12,
        "cached": False,
    }

    def tool_iter(**kwargs):  # noqa: ARG001
        yield ("exec_start", dict(entry))
        time.sleep(0.02)
        yield ("event", {"name": entry["name"], "meta": "第 1 步 · 好",
                         "detail": "chapter=1"})
        yield ("exec", dict(entry))
        yield ("result", {
            "tool_results": {}, "tool_trace": [dict(entry)], "tool_steps": 1,
            "forced_wrap_up": False, "evidence_lines": [], "evidence_rows": [],
        })

    frames = _post_stream(monkeypatch, pid, _Provider(chunks=["读到了。"]),
                          tool_iter=tool_iter, needs_tools=True)
    execs = _exec(frames)
    tool_events = [item for item in execs if item.get("tool")]
    running = [item for item in tool_events if item["tool"]["status"] == "running"]
    finished = [item for item in tool_events if item["tool"]["status"] == "ok"]
    assert running and finished
    assert running[0]["tool"]["seq"] == finished[0]["tool"]["seq"] == 1
    assert running[0]["seq"] < finished[0]["seq"]
    assert running[0]["tool"]["name"] == "read_chapter_outline"
    assert running[0].get("message", "").startswith("正在执行")
    # 真实 completed 帧带耗时；工具步骤不会因为开始帧多出一行（前端按 tool.seq 合并）。
    assert finished[0]["tool"]["latency_ms"] == 12


def test_route_done_carries_pending_count_even_when_needs_human_is_transient(monkeypatch):
    pid = _project()
    card = {
        "kind": "chapter_outline_put", "title": "改写第 1 章章纲",
        "detail": {"chapter": 1},
        "endpoint": f"/api/projects/{pid}/chapter-outline/1", "method": "PUT",
        "body": {"entry": "第1章《起点》：她拆开信。", "expected_fingerprint": "fp",
                 "confirm": True},
    }

    def tool_iter(**kwargs):  # noqa: ARG001
        yield ("result", {
            "tool_results": {"propose_operation": {"ok": True, "pending_action": card}},
            "tool_trace": [], "tool_steps": 0, "forced_wrap_up": False,
            "evidence_lines": [], "evidence_rows": [],
        })

    frames = _post_stream(monkeypatch, pid, _Provider(chunks=["已整理成待确认卡片。"]),
                          tool_iter=tool_iter, needs_tools=True)
    execs = _exec(frames)
    assert any(item["phase"] == "needs_human" for item in execs)
    done = [item for item in execs if item["phase"] == "done"][-1]
    assert done["pending_count"] == 1
    assert "待确认" in done.get("message", "")
    assert any(item["phase"] == "done" for item in execs)
    done_payload = [f for f in frames if f.get("type") == "done"][-1]
    assert len(done_payload["pending_actions"]) == 1


def test_exec_phase_pulse_preserves_current_phase_and_uses_phase_elapsed(monkeypatch):
    monkeypatch.setattr(assistant_router, "_THINK_INTERVAL_MS", 0)
    phase = assistant_router._ExecPhase(time.monotonic() - 5.0)
    phase.phase("queued")
    phase.phase("writing", message="正在生成回答正文")
    before = phase.seq
    frame = phase.pulse(reasoning_chars := 12)
    assert frame and phase.current == "writing"
    payload = json.loads(frame[len("data: "):].strip())
    assert payload["phase"] == "writing"
    assert payload["thinking"]["chars"] == reasoning_chars
    # 进入 writing 才几毫秒，绝不应把前面已过去的 5 秒算成「思考 5 秒」。
    assert payload["thinking"]["elapsed_ms"] < 1000
    assert phase.seq == before + 1


def test_start_tool_reserves_room_for_completion_and_does_not_create_unpaired_running():
    phase = assistant_router._ExecPhase(0.0)
    start = phase.start_tool({"step": 1, "seq": 1, "name": "read_tool",
                              "arguments": "{}"})
    assert start and phase.current == "tool"
    done = phase.tool({"step": 1, "seq": 1, "name": "read_tool", "status": "ok",
                       "latency_ms": 7, "cached": False, "arguments": "{}"})
    assert done
    events = phase.seq
    assert events == 2
    # 连续发送到预算边界：start 只在还容得下一条完成帧时才发。
    phase2 = assistant_router._ExecPhase(0.0)
    emitted_starts = 0
    for index in range(300):
        if phase2.start_tool({"step": 1, "seq": index + 1, "name": "x",
                              "arguments": "{}"}):
            emitted_starts += 1
    assert phase2.seq == assistant_router._EXEC_TOOL_BUDGET - 1
    assert emitted_starts == assistant_router._EXEC_TOOL_BUDGET - 1
    assert phase2.tool({"step": 1, "seq": 999, "name": "x", "status": "ok"})
    assert phase2.seq == assistant_router._EXEC_TOOL_BUDGET
