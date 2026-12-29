"""重生成路径自动重写（2026-12-02）。

被钉住的语义：
  - 无用户指令的「重新生成」= 对同一段重新抽稿，抽出来的 AI 腔/硬指标问题
    在落库前自动修好（整章自动重写 `mode="full"`）。
  - 带用户指令的重写走受限重写 `mode="style_only"`：只修表达层，篇幅/结构
    遵从用户指令；候选明显拉长（>8%）或大段删减（<92%，压缩指令为 <85%）
    整轮丢弃，避免把用户已定的篇幅改回去。
  - 没有表达层问题时不产生任何额外 LLM 调用。
  - **2026-12-30 用户口径**：AI 腔命中默认只记录（`ai_flavor_catalog` 报告照旧），
    不再触发整章重写——实测整章重写会把本来自然的稿子改平、改出 AI 味。
    旧行为用 `settings.rewrite_on_ai_flavor=True` 显式恢复并单独钉住。
  - 自动改写后仍未达标：告警同时带 `rewritten_chars`，前端能说清「改过但还差什么」。
  - 候选被拒/无改善时不谎报改写：`rewritten_chars` 为 null，正文一字不动。
"""
from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from sqlalchemy import select  # noqa: E402

import app.generation.engine as engine_mod  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.generation.engine import regenerate_segment_stream  # noqa: E402
from app.models import Generation, Project  # noqa: E402
from app.config import settings  # noqa: E402

#: 11 个字符（含标点），命中「像是」×3（单模式阈值直接触发）。
FLAVOR_TEXT = "像是" * 3 + "夜风很凉。"
#: 同样 11 个字符、不含任何固定模式：重写轮候选会被接受（不比原文短）。
CLEAN_TEXT = "林夜走进长街，风很凉。"
#: 仍带 AI 腔的候选：验证「改过但仍有问题」的告警形态。
STILL_FLAVORED = "仿佛" * 3 + "夜风很凉。"


class _Provider:
    """第 1 次 stream_chat 是重新抽稿，之后是重写轮候选。"""

    def __init__(self, draft: str, rewrite: str | None = None) -> None:
        self.draft = draft
        self.rewrite = rewrite
        self.stream_calls = 0
        self.stream_users: list[str] = []
        self.stream_systems: list[str] = []

    def chat(self, system, user, constraints=None, **kwargs):
        return ""

    def stream_chat(self, system, user, constraints=None, **kwargs):
        self.stream_users.append(user)
        self.stream_systems.append(system)
        self.stream_calls += 1
        if self.stream_calls == 1 or self.rewrite is None:
            yield self.draft
        else:
            yield self.rewrite

    def summarize(self, text):
        return f"摘要({len(text)})"

    def summarize_rollup(self, texts, level):
        return f"{level}滚上"


@pytest.fixture(autouse=True)
def _clean_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


def _project(db) -> Project:
    proj = Project(
        title="自动重写测试", target_length=5000, generation_length=3000,
        mode="quick", status="created", reference_novel_ids=[],
    )
    db.add(proj)
    db.commit()
    db.refresh(proj)
    db.add(Generation(
        project_id=proj.id, segment_no=1, text="旧正文。" * 20,
        summary={"text": "段1摘要"},
    ))
    db.commit()
    return proj


def _isolate(monkeypatch, *, legacy_ai_rewrite: bool = True) -> None:
    """隔离档案/语料/图谱写回与硬指标闸门，只验自动重写调度本身。"""
    # 这些历史用例钉的是「AI 腔触发整章重写」的旧行为；2026-12-30 起默认关闭，
    # 所以这里显式打开。新默认行为由下面的 `test_default_ai_flavor_reports_only` 钉住。
    monkeypatch.setattr(settings, "rewrite_on_ai_flavor", legacy_ai_rewrite)
    monkeypatch.setattr(engine_mod, "_require_distill_ready", lambda db, p: None)
    monkeypatch.setattr(engine_mod, "_style_narrative", lambda db, p: None)
    monkeypatch.setattr(engine_mod, "_catalog_reference_texts", lambda db, p: [])
    monkeypatch.setattr(engine_mod, "_catalog_rewrite_reasons",
                    lambda text, refs, exempt=(): [])
    monkeypatch.setattr(engine_mod, "_item_holding_text", lambda db, p, n: "")
    monkeypatch.setattr(
        engine_mod, "_enqueue_v3_extraction", lambda *a, **k: {"enqueued": False})
    # 闸门恒通过：本条测的是 AI 腔触发的重写调度，不重复测闸门判据。
    monkeypatch.setattr(
        engine_mod, "generation_gate",
        lambda *a, **k: {"passed": True, "reasons": [], "metrics": {}},
    )


def _run(db, proj, provider, instruction=None) -> dict:
    events = list(regenerate_segment_stream(
        db, proj, 1, provider=provider, instruction=instruction))
    return next(e for e in events if e.get("type") == "done")


def _stored(db, proj) -> Generation:
    db.expire_all()
    return db.scalars(
        select(Generation).where(
            Generation.project_id == proj.id, Generation.segment_no == 1)
    ).one()


def test_no_instruction_regenerate_auto_rewrites(db, monkeypatch):
    """无指令重生成：命中 AI 腔 → 自动重写并落库，告警不误报成「没改」。"""
    _isolate(monkeypatch)
    proj = _project(db)
    prov = _Provider(FLAVOR_TEXT, CLEAN_TEXT)

    done = _run(db, proj, prov)

    assert prov.stream_calls == 2, "应有一次抽稿 + 一次自动重写"
    info = done.get("rewrite_info") or {}
    assert info.get("alert") is not True, f"改好后不应再告警：{info}"
    assert info.get("rewritten_chars") == len(CLEAN_TEXT)
    assert done.get("rewrite_rounds"), "done 应带重写轮留痕"
    assert _stored(db, proj).text == CLEAN_TEXT


def test_instruction_regenerate_runs_style_only_rewrite(db, monkeypatch):
    """带用户指令 + 表达层问题：走受限重写（只修文风，保留指令改动）。"""
    _isolate(monkeypatch)
    proj = _project(db)
    prov = _Provider(FLAVOR_TEXT, CLEAN_TEXT)
    instruction = "把这一段写得更紧张一些。"

    done = _run(db, proj, prov, instruction=instruction)

    assert prov.stream_calls == 2, "受限重写应有一次抽稿 + 一次只修文风的重写"
    info = done.get("rewrite_info") or {}
    assert info.get("mode") == "style_only"
    assert info.get("alert") is not True
    assert info.get("rewritten_chars") == len(CLEAN_TEXT)
    # 用户指令必须写进重写 system，声明只修表达、不得撤回指令改动
    assert "【本次只做表达修正】" in prov.stream_systems[1]
    assert instruction in prov.stream_systems[1]
    assert _stored(db, proj).text == CLEAN_TEXT


def test_instruction_regenerate_rejects_reexpansion_after_compaction(db, monkeypatch):
    """用户要求压短后，文风重写不得把篇幅重新拉长：候选超 +8% 整轮丢弃。"""
    _isolate(monkeypatch)
    proj = _project(db)
    # 17 字 > 11 字 × 1.08 = 11.88，会被 growth 护栏拒绝
    expanded = "林夜走进长街，夜风很凉，灯火通明。"
    prov = _Provider(FLAVOR_TEXT, expanded)
    instruction = "把这一段压到 500 字以内，精简一些。"

    done = _run(db, proj, prov, instruction=instruction)

    assert prov.stream_calls == 2
    info = done.get("rewrite_info") or {}
    assert info.get("alert") is True
    assert info.get("mode") == "style_only"
    assert info.get("rewritten_chars") is None, "候选被拒时必须如实说「没改」"
    assert _stored(db, proj).text == FLAVOR_TEXT


def test_instruction_regenerate_rejects_big_shrink_without_compaction(db, monkeypatch):
    """用户没要求压短时，候选跌破 92% 也整轮丢弃（防大段删内容）。"""
    _isolate(monkeypatch)
    proj = _project(db)
    # 10 字 < 11 字 × 0.92 = 10.12
    shrunk = "林夜走进长街，风凉。"
    prov = _Provider(FLAVOR_TEXT, shrunk)

    done = _run(db, proj, prov, instruction="把这一段写得更紧张一些。")

    assert prov.stream_calls == 2
    assert (done.get("rewrite_info") or {}).get("alert") is True
    assert _stored(db, proj).text == FLAVOR_TEXT


def test_instruction_regenerate_without_style_issue_makes_no_extra_call(db, monkeypatch):
    """没有表达层问题：带指令重写不产生任何额外 LLM 调用。"""
    _isolate(monkeypatch)
    proj = _project(db)
    prov = _Provider(CLEAN_TEXT)

    done = _run(db, proj, prov, instruction="把这一段写得更紧张一些。")

    assert prov.stream_calls == 1
    assert done.get("rewrite_info") is None
    assert _stored(db, proj).text == CLEAN_TEXT


def test_auto_rewrite_still_failing_reports_both(db, monkeypatch):
    """自动改写后仍有 AI 腔：alert 与 rewritten_chars 同时给出。"""
    _isolate(monkeypatch)
    proj = _project(db)
    prov = _Provider(FLAVOR_TEXT, STILL_FLAVORED)

    done = _run(db, proj, prov)

    assert prov.stream_calls == 2
    info = done.get("rewrite_info") or {}
    assert info.get("alert") is True
    assert info.get("rewritten_chars") == len(STILL_FLAVORED)
    assert _stored(db, proj).text == STILL_FLAVORED


def test_default_ai_flavor_reports_only_without_rewriting(db, monkeypatch):
    """2026-12-30 用户口径：AI 腔默认只记录，不整章重写（避免越改越平）。"""
    _isolate(monkeypatch, legacy_ai_rewrite=False)
    proj = _project(db)
    prov = _Provider(FLAVOR_TEXT, CLEAN_TEXT)

    done = _run(db, proj, prov)

    # 只抽了一次稿：没有第二个 stream 调用 = 没有整章重写。
    assert prov.stream_calls == 1
    # 但必须仍有告警：检测到 AI 腔 → alert=True、rewritten_chars=None、rounds=[]。
    info = done.get("rewrite_info") or {}
    assert info.get("alert") is True
    assert info.get("rewritten_chars") is None
    assert info.get("rounds") == []
    assert info.get("rewrite_disabled") is True
    # 正文保留原稿，但 AI 腔报告仍落库（记录 ≠ 重写）。
    assert _stored(db, proj).text == FLAVOR_TEXT
    quality = _stored(db, proj).quality_json or {}
    assert "ai_flavor_catalog" in quality or "ai_flavor" in quality
