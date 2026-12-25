"""`exec_event` 协议（upgrade2 / U-A / T6.2）：状态机、心跳、预算、源码断言。

跑法：pytest tests/test_assistant_exec_events.py -q
"""
import json
import pathlib
import time

import pytest

from app.routers import assistant as router

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _frames(text: str) -> list[dict]:
    """把 SSE 文本切成事件 dict 列表。"""
    out = []
    for line in text.splitlines():
        if line.startswith("data: "):
            out.append(json.loads(line[len("data: "):]))
    return out


def _exec(text: str) -> list[dict]:
    return [f for f in _frames(text) if f.get("type") == "exec_event"]


# ── VA2 / VA6：字段与类型 ────────────────────────────────────────────────


def test_tool_exec_event_carries_real_fields_and_types():
    phase = router._ExecPhase(time.monotonic())
    frame = phase.phase("queued")
    assert _exec(frame)[0]["phase"] == "queued"
    assert _exec(frame)[0]["seq"] == 1

    entry = {"step": 2, "seq": 5, "name": "read_outline", "status": "ok",
             "latency_ms": 312, "cached": False, "arguments": "chapter_range=1-3"}
    tool_frame = phase.tool(entry)
    payload = _exec(tool_frame)[0]
    assert payload["phase"] == "tool"
    assert payload["status"] == "ok"
    tool = payload["tool"]
    assert isinstance(tool["step"], int) and isinstance(tool["seq"], int)
    assert isinstance(tool["latency_ms"], int) and isinstance(tool["cached"], bool)
    assert tool["name"] == "read_outline"
    assert tool["args_preview"] == "chapter_range=1-3"
    assert tool["cached"] is False
    assert payload["at_ms"] == 0 or isinstance(payload["at_ms"], int)


def test_cached_and_denied_tool_events_keep_their_status():
    phase = router._ExecPhase(time.monotonic())
    cached = _exec(phase.tool({"step": 1, "seq": 1, "name": "x", "status": "ok",
                               "latency_ms": 4, "cached": True, "arguments": "{}"}))[0]
    assert cached["tool"]["cached"] is True
    denied = _exec(phase.tool({"step": 1, "seq": 2, "name": "propose_x",
                               "status": "denied", "latency_ms": 0,
                               "cached": False, "arguments": "{}"}))[0]
    assert denied["status"] == "denied"
    assert denied["tool"]["status"] == "denied"


# ── VA3：phase 序列与合法转移 ────────────────────────────────────────────


def test_phase_sequence_path_is_legal():
    phase = router._ExecPhase(time.monotonic())
    path = ["queued", "retrieving", "thinking", "tool", "thinking", "writing",
            "finalizing", "needs_human", "done"]
    seq = []
    for name in path:
        frame = phase.phase(name)
        seq.append(_exec(frame)[0]["phase"])
    assert seq[0] == "queued"
    assert seq[-1] == "done"
    for left, right in zip(seq, seq[1:]):
        assert right in router._LEGAL_TRANSITIONS[left], (left, right)
    # 不得 queued → writing
    assert "writing" not in router._LEGAL_TRANSITIONS["queued"]


def test_thinking_heartbeat_is_throttled_and_capped(monkeypatch):
    monkeypatch.setattr(router, "_THINK_INTERVAL_MS", 0)
    phase = router._ExecPhase(time.monotonic())
    frames = [phase.thinking(100) for _ in range(30)]
    sent = [f for f in frames if f]
    assert 1 <= len(sent) <= router._THINK_HEARTBEAT_LIMIT
    for frame in sent:
        beat = _exec(frame)[0]["thinking"]
        assert isinstance(beat["chars"], int) and isinstance(beat["elapsed_ms"], int)


def test_thinking_heartbeat_respects_the_interval():
    phase = router._ExecPhase(time.monotonic())
    first = phase.thinking(10)
    second = phase.thinking(20)          # 立刻再来 → 被间隔挡住
    assert first and second is None


# ── VA7：事件预算 ────────────────────────────────────────────────────────


def test_exec_event_budget_caps_tool_events_but_done_is_still_sent():
    phase = router._ExecPhase(time.monotonic())
    phase.phase("queued")
    emitted = 0
    for index in range(300):
        if phase.tool({"step": 1, "seq": index + 1, "name": "t",
                       "status": "ok", "latency_ms": 1, "cached": False,
                       "arguments": "{}"}):
            emitted += 1
    phase.phase("done")
    assert emitted < 300
    assert phase.events_sent() <= router._EXEC_EVENT_LIMIT
    assert phase.current == "done"


def test_seq_is_strictly_increasing():
    phase = router._ExecPhase(time.monotonic())
    frames = [phase.phase("queued"), phase.phase("retrieving")]
    frames.append(phase.tool({"step": 1, "seq": 1, "name": "a", "status": "ok",
                              "latency_ms": 2, "cached": False, "arguments": ""}))
    frames.append(phase.phase("writing"))
    seqs = [_exec(frame)[0]["seq"] for frame in frames]
    assert seqs == sorted(set(seqs)) == list(range(1, len(seqs) + 1))


def test_unknown_phase_is_rejected():
    phase = router._ExecPhase(time.monotonic())
    with pytest.raises(ValueError):
        phase.phase("thinking_hard")


# ── VA4：心跳（线程 + 队列） ──────────────────────────────────────────────


def test_iter_with_heartbeat_emits_heartbeats_while_waiting(monkeypatch):
    def slow():
        time.sleep(0.12)
        yield ("content", "第一段")
        time.sleep(0.12)
        yield ("content", "第二段")

    phase = router._ExecPhase(time.monotonic())
    kinds, payloads = [], []
    for kind, payload in router._iter_with_heartbeat(slow(), phase=phase,
                                                     timeout_s=0.02):
        kinds.append(kind)
        payloads.append(payload)
    assert kinds.count("heartbeat") >= 1
    assert [p for k, p in zip(kinds, payloads) if k == "event"] == [
        ("content", "第一段"), ("content", "第二段")]


def test_iter_with_heartbeat_propagates_provider_errors():
    def broken():
        yield ("content", "开头")
        raise RuntimeError("provider 挂了")

    phase = router._ExecPhase(time.monotonic())
    seen = []
    with pytest.raises(RuntimeError, match="provider 挂了"):
        for kind, payload in router._iter_with_heartbeat(broken(), phase=phase,
                                                         timeout_s=0.02):
            seen.append((kind, payload))
    assert ("event", ("content", "开头")) in seen


# ── VA1：源码级（不留静态占位字面量） ────────────────────────────────────


def test_backend_has_no_static_placeholder_literals():
    source = (ROOT / "backend/app/routers/assistant.py").read_text(encoding="utf-8")
    assert "模型正在选择只读工具" not in source
    assert "进行中" not in source
    assert '"type": "exec_event"' in source


def test_frontend_has_no_status_string_matching_or_static_pipeline():
    workspace = (ROOT / "frontend/src/views/AssistantWorkspace.vue").read_text(
        encoding="utf-8")
    assert '=== "进行中"' not in workspace
    theatre = (ROOT / "frontend/src/views/TheatreView.vue").read_text(encoding="utf-8")
    assert "读取卡片" not in theatre
    assert "推理行动" not in theatre
    assert "裁决后果" not in theatre
    assert "记账与续接" not in theatre
