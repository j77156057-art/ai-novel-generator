"""`/qa` 的两块新增能力：打转检测 + 无据断言守卫。

## 为什么单独一个文件

这两块能力是从 origin/main 的 `run_react` 移植过来的，但**没有换架构**：
HEAD 的 `/qa` 已经是原生 function calling 的多轮循环，比 `run_react` 的
文本 JSON 决策更可靠。所以这里只补两块能力，不动循环本身：

1. **打转检测**：同一处（同工具 + 同规范化参数）累计 5 次 → 注入换思路告警
   并硬拦截；告警后再被拦 2 次 → 中止回落。用户口径是「在同一个地方打转
   五次那就需要改换思路」。
2. **无据断言守卫**（`claim_guard`）：模型跑完循环不代表它讲的有据。
   声称「已写入」「与图谱一致」「没有异常」而没调对应工具 → 答案加
   「未经核对」前缀、AgentRun 标 failed。

## 与 `test_assistant_agent_tools.py` 的分工

那边守的是**既有契约**（tool_mode / tool_trace / 白名单 / 回落），
这边守的是**新增能力**。两边都用同一套 `_ScriptedProvider` 假 provider。
"""
from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.db import Base  # noqa: E402
from app.models import AgentRun, Generation, Project  # noqa: E402
from app.routers import assistant as assistant_router  # noqa: E402


# ====================================================================
# 夹具
# ====================================================================

@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def project_id(db_session):
    proj = Project(title="打转与无据断言测试", target_length=5000, mode="quick")
    db_session.add(proj)
    db_session.commit()
    db_session.refresh(proj)
    return proj.id


def _seed_segment(db, project_id: int, segment_no: int, text: str) -> None:
    """与 `test_assistant_agent_tools._seed_segment` 同形：带 summary。

    `summary` 不能省：`_qa_segment_snippet` 会读它拼证据片段，缺了会走
    另一条分支，evidence 的 score 形状随之变化。
    """
    db.add(Generation(
        project_id=project_id, segment_no=segment_no,
        chapter_range=f"段{segment_no}", text=text,
        summary={"text": f"第 {segment_no} 段摘要"},
    ))
    db.commit()


class _ScriptedProvider:
    """按脚本返回 `complete_message` 结果；脚本用尽后返回一句收尾文本。"""

    def __init__(self, script, chat_reply: str = "确定性兜底回答"):
        self._script = list(script)
        self._chat_reply = chat_reply
        self.calls: list[dict] = []
        self.chat_calls = 0

    def complete_message(self, messages, *, tools=None, tool_choice=None,
                         stop_sequences=None) -> dict:
        self.calls.append({
            "messages": [dict(m) for m in messages],
            "tools": tools,
            "tool_choice": tool_choice,
        })
        if self._script:
            item = self._script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return _tool_text("（脚本已用尽）")

    def chat(self, system, user, constraints=None) -> str:
        self.chat_calls += 1
        return self._chat_reply


def _tool_text(content: str, model: str = "scripted-tool-model") -> dict:
    return {"content": content, "tool_calls": [], "finish_reason": "stop",
            "usage": None, "model": model}


def _tool_call(name: str, arguments: str = "{}", call_id: str = "call-1") -> dict:
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": arguments}}


def _ask(db, project_id: int, query: str) -> dict:
    return assistant_router.assistant_qa(
        body=assistant_router.AssistantQARequest(project_id=project_id, query=query),
        db=db,
    )


# ====================================================================
# 打转检测
# ====================================================================

def test_same_call_five_times_blocks_the_sixth(db_session, project_id, monkeypatch):
    """同一处累计 5 次 → 第 6 次硬拦截，且注入换思路告警。

    用户口径：「在同一个地方打转五次那就需要改换思路」。
    """
    _seed_segment(db_session, project_id, 1, "第一段正文。" * 5)
    # 连续 6 次同参数调用，然后收尾。
    script = [
        {"content": "", "tool_calls": [_tool_call("read_generation_segments", '{"limit": 1}')],
         "finish_reason": "tool_calls", "usage": None, "model": "scripted-tool-model"}
        for _ in range(6)
    ] + [_tool_text("第 1 段写的是正文。")]
    provider = _ScriptedProvider(script)
    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider", lambda: provider)

    result = _ask(db_session, project_id, "第 1 段写了什么？")

    stagnation = result["stagnation"]
    assert stagnation["threshold"] == 5
    assert stagnation["redirected"] is True
    assert stagnation["blocked"] >= 1
    assert stagnation["hits"], "打转命中没有留痕"
    assert stagnation["hits"][0]["tool"] == "read_generation_segments"
    assert stagnation["hits"][0]["count"] == 5

    # 第 6 次被拦：trace 里应有 stagnation_blocked 标记
    blocked = [e for e in result["tool_trace"] if e.get("stagnation_blocked")]
    assert blocked, "第 6 次同参数调用没有被拦截"
    assert blocked[0]["status"] == "denied"

    # 换思路告警确实进了某一轮的 user 消息
    all_user = "\n".join(
        str(m.get("content") or "")
        for call in provider.calls
        for m in call["messages"]
        if m.get("role") == "user"
    )
    assert "打转告警" in all_user
    assert "换一条路径" in all_user


def test_different_arguments_are_not_stagnation(db_session, project_id, monkeypatch):
    """参数不同 = 不同位置，不算打转。"""
    _seed_segment(db_session, project_id, 1, "第一段正文。" * 5)
    _seed_segment(db_session, project_id, 2, "第二段正文。" * 5)
    script = [
        {"content": "", "tool_calls": [_tool_call("read_generation_segments", '{"limit": 1}')],
         "finish_reason": "tool_calls", "usage": None, "model": "scripted-tool-model"},
        {"content": "", "tool_calls": [_tool_call("read_generation_segments", '{"limit": 2}')],
         "finish_reason": "tool_calls", "usage": None, "model": "scripted-tool-model"},
        _tool_text("两段都读过了。"),
    ]
    provider = _ScriptedProvider(script)
    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider", lambda: provider)

    result = _ask(db_session, project_id, "前两段写了什么？")

    assert result["stagnation"]["redirected"] is False
    assert result["stagnation"]["blocked"] == 0
    assert all(e["status"] == "ok" for e in result["tool_trace"])


def test_argument_key_order_does_not_bypass_stagnation(db_session, project_id, monkeypatch):
    """参数键序不同但语义相同 → 仍算同一处（否则换个键序就能绕过检测）。"""
    _seed_segment(db_session, project_id, 1, "第一段正文。" * 5)
    script = [
        {"content": "", "tool_calls": [_tool_call("search_novel_chunks",
                                                  '{"query": "雨夜", "k": 3}')],
         "finish_reason": "tool_calls", "usage": None, "model": "scripted-tool-model"}
        for _ in range(6)
    ] + [_tool_text("没有找到相关内容。")]
    provider = _ScriptedProvider(script)
    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider", lambda: provider)

    result = _ask(db_session, project_id, "雨夜那段在哪？")

    assert result["stagnation"]["redirected"] is True
    assert result["stagnation"]["hits"][0]["count"] == 5


def test_stagnation_marks_run_failed(db_session, project_id, monkeypatch):
    """打转收尾不能记 success —— 模型确实循环过，但没换思路。"""
    _seed_segment(db_session, project_id, 1, "第一段正文。" * 5)
    script = [
        {"content": "", "tool_calls": [_tool_call("read_generation_segments", '{"limit": 1}')],
         "finish_reason": "tool_calls", "usage": None, "model": "scripted-tool-model"}
        for _ in range(8)
    ]
    provider = _ScriptedProvider(script)
    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider", lambda: provider)

    result = _ask(db_session, project_id, "第 1 段写了什么？")

    run = db_session.get(AgentRun, result["agent_run_id"])
    assert run.status == "failed"
    assert "打转" in (run.note or "")
    assert result["trustworthy"] is False


# ====================================================================
# 无据断言守卫
# ====================================================================

def test_write_done_claim_marks_failed_with_prefix(db_session, project_id, monkeypatch):
    """声称「已写入」→ 答案加「未经核对」前缀，AgentRun 标 failed。

    ReAct 没有任何写路径（写只走待确认卡片），所以「已写入」一定是假的。
    """
    _seed_segment(db_session, project_id, 1, "第一段正文。" * 5)
    provider = _ScriptedProvider([
        {"content": "", "tool_calls": [_tool_call("read_generation_segments", '{"limit": 1}')],
         "finish_reason": "tool_calls", "usage": None, "model": "scripted-tool-model"},
        _tool_text("已完成，已经帮你改好了。"),
    ])
    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider", lambda: provider)

    result = _ask(db_session, project_id, "把第 1 段改得紧凑些")

    assert result["unsupported_claims"], "「已改好」没有被识别为无据断言"
    kinds = {item["kind"] for item in result["unsupported_claims"]}
    assert "write_done" in kinds
    assert result["answer"].startswith("⚠ 未经核对")
    assert result["trustworthy"] is False

    run = db_session.get(AgentRun, result["agent_run_id"])
    assert run.status == "failed"
    assert "无据断言" in (run.note or "")


def test_consistency_claim_without_graph_tool_is_unsupported(db_session, project_id, monkeypatch):
    """只读过正文就说「与图谱一致」→ 无据断言（从未查过图谱）。"""
    _seed_segment(db_session, project_id, 1, "第一段正文。" * 5)
    provider = _ScriptedProvider([
        {"content": "", "tool_calls": [_tool_call("read_generation_segments", '{"limit": 1}')],
         "finish_reason": "tool_calls", "usage": None, "model": "scripted-tool-model"},
        _tool_text("第 1 段的内容与知识图谱完全一致。"),
    ])
    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider", lambda: provider)

    result = _ask(db_session, project_id, "第 1 段和图谱对得上吗？")

    kinds = {item["kind"] for item in result["unsupported_claims"]}
    assert "consistency" in kinds
    assert result["answer"].startswith("⚠ 未经核对")


def test_clean_answer_is_trustworthy(db_session, project_id, monkeypatch):
    """有据的回答不加前缀、不标 failed。"""
    _seed_segment(db_session, project_id, 1, "第一段正文：主角在雨夜登场。" * 5)
    provider = _ScriptedProvider([
        {"content": "", "tool_calls": [_tool_call("read_generation_segments", '{"limit": 1}')],
         "finish_reason": "tool_calls", "usage": None, "model": "scripted-tool-model"},
        _tool_text("第 1 段写的是主角在雨夜登场。"),
    ])
    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider", lambda: provider)

    result = _ask(db_session, project_id, "第 1 段写了什么？")

    assert result["unsupported_claims"] == []
    assert not result["answer"].startswith("⚠")
    assert result["trustworthy"] is True

    run = db_session.get(AgentRun, result["agent_run_id"])
    assert run.status == "success"


def test_rewrite_intent_without_card_gets_draft_banner(db_session, project_id, monkeypatch):
    """用户要改写但本次没有写路径 → 答案标「建议稿」。

    用「改写」但**不带段号**：`propose_invoke_generation` 命中重写标记却解析
    不出段号时明确不提卡（提了确认后必然 422），于是走到「有改写意图但无卡」
    这条分支。
    """
    _seed_segment(db_session, project_id, 1, "第一段正文。" * 5)
    provider = _ScriptedProvider([
        {"content": "", "tool_calls": [_tool_call("read_generation_segments", '{"limit": 1}')],
         "finish_reason": "tool_calls", "usage": None, "model": "scripted-tool-model"},
        _tool_text("可以改写成：雨夜里，主角推门而入。"),
    ])
    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider", lambda: provider)

    result = _ask(db_session, project_id, "帮我改写一下这段的措辞")

    assert result["pending_actions"] == [], "没给段号时不该提生成卡"
    assert result["answer"].startswith("（以下仅为建议稿，尚未写入正文）")


def test_deterministic_path_skips_claim_guard(db_session, project_id, monkeypatch):
    """确定性回落路径不跑无据断言检测（模板文案不含模型断言）。"""
    provider = _ScriptedProvider([RuntimeError("模型挂了")])
    monkeypatch.setattr(assistant_router, "_ensure_assistant_provider", lambda: provider)

    result = _ask(db_session, project_id, "第 1 段写了什么？")

    assert result["tool_mode"] == "deterministic"
    assert result["unsupported_claims"] == []
    assert result["stagnation"] == {}


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
