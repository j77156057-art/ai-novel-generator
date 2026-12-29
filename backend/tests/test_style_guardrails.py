# -*- coding: utf-8 -*-
"""新引擎的确定性 guardrails：从参考书算笑点/纯对白/短句基线。

不调 LLM；结果可复现；旧 style_narrative 项目不注入（由 guardrail_prompt_block 判断）。
"""
from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import NovelChunk, RawNovel
from app.style.guardrails import (
    clear_guardrail_cache,
    collect_guardrail_metrics,
    guardrail_prompt_block,
    render_guardrails_block,
)


def _db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed(db):
    novel = RawNovel(title="基线参考书", content_hash="hash-guardrail")
    db.add(novel)
    db.flush()
    text = "\n".join([
        "陈默把保温箱往柜台上一搁，叹了口气。",
        "“绝了，这单谁接谁倒霉。”他笑出声，一脸懵。",
        "收银员抬头看了他一眼，没说话。",
        "“离谱，卧槽，今天真是见鬼了。”",
        "他把零钱一枚一枚码好，动作很慢。",
        "“我靠，你还真敢说。”",
    ] * 10)
    for i in range(3):
        db.add(NovelChunk(novel_id=novel.id, chapter_no=i + 1, idx=0, text=text))
    db.commit()
    return novel


def test_guardrail_metrics_are_deterministic_and_missing_anchor_only():
    db = _db()
    clear_guardrail_cache()
    try:
        novel = _seed(db)
        project = SimpleNamespace(reference_novel_ids=[novel.id])
        got = collect_guardrail_metrics(db, project)
        again = collect_guardrail_metrics(db, project)
        assert got == again
        assert got["n_chapters"] == 3
        m = got["metrics"]
        assert m["humor_per_k"] > 0
        assert 0.0 <= m["narrative_humor_share"] <= 1.0
        assert 0.0 <= m["pure_dialogue_ratio"] <= 1.0
        assert 0.0 <= m["short5_ratio"] <= 1.0
        for key in ("emotion_per_k", "exclaim_per_k", "question_per_k", "ellipsis_per_k"):
            assert key in m and m[key] >= 0
        block = render_guardrails_block(got)
        assert "参考书补充基线" in block
        assert "笑点密度" in block
        assert "不是硬配额" in block
        with_limits = render_guardrails_block(
            got, gate_limits={"段数": {"min": 57.75}, "对白字占比": {"min": 0.2188}},
        )
        assert "自然段至少 58 段" in with_limits
        assert "对白字占比 ≥ 21.9%" in with_limits
        # 旧档项目不注入（避免与旧 prose_contract/叙事档案重复）
        assert guardrail_prompt_block(db, SimpleNamespace(
            reference_novel_ids=[novel.id], style_narrative={"rules": {}}
        )) == ""
        # 实际注入块可能带 active gate 的硬门禁行（如自然段下限）；统计部分保持。
        assert guardrail_prompt_block(db, project).startswith(block)
    finally:
        clear_guardrail_cache()
        db.close()


def test_build_system_prompt_injects_guardrails_block_when_given():
    from app.generation.prompts import build_system_prompt

    prompt = build_system_prompt(
        "测试", {}, None, work_type="serial", max_chars=3000,
        guardrails_block="【参考书补充基线（确定性统计，只作校准，不是硬配额）】\n- X",
    )
    assert "【参考书补充基线" in prompt
    # 空块不改变原有提示
    plain = build_system_prompt("测试", {}, None, work_type="serial", max_chars=3000)
    assert "【参考书补充基线" not in plain
