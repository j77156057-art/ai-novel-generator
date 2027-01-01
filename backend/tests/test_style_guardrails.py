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
        # 极短纯对白：判罚口径（占比上限 + 连续段数 + 六段内三次）必须进提示，
        # 否则模型只看到行文块的「避免连续超过 2 段」，不知道占比也会硬判。
        ultra = render_guardrails_block(got, gate_limits={
            "段数": {"min": 57.75},
            "对白字占比": {"min": 0.2188},
            "极短纯对白段占比": {
                "max": 0.0441,
                "policy": {"limits": {"dialogue": 2, "ratio": 0.0441}},
            },
        })
        assert "极短纯对白段（整段只有一个 ≤4 字引语" in ultra
        assert "占比 ≤ 4.4%" in ultra
        assert "不得连续 3 段及以上" in ultra
        assert "六个自然段内不得出现 3 次及以上" in ultra
        # 作者已豁免本章：只记录、不硬判，提示里不再写硬门禁。
        waived = render_guardrails_block(got, gate_limits={
            "段数": {"min": 57.75},
            "极短纯对白段占比": {
                "max": 0.12,
                "policy": {
                    "limits": {"dialogue": 5, "ratio": 0.12},
                    "authorial_waiver": {"mode": "shadow_only"},
                },
            },
        })
        assert "极短纯对白段（整段" not in waived
        # R90：旧「有旧档就不注入」的闸门随项目级档案列删除 → 统计块对所有项目都注入。
        us = guardrail_prompt_block(db, SimpleNamespace(
            reference_novel_ids=[novel.id],
        ))
        assert us, "旧档闸门删除后应照常注入统计基线"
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


def test_guardrail_prompt_block_injects_ultra_short_dialogue_rule(monkeypatch):
    """真实注入路径（active_gate_limits）也要带上极短纯对白硬门禁。"""
    import app.style.guardrails as guardrails

    db = _db()
    clear_guardrail_cache()
    try:
        novel = _seed(db)
        project = SimpleNamespace(reference_novel_ids=[novel.id])
        monkeypatch.setattr(
            "app.style.consistency.active_gate_limits",
            lambda: {
                "段数": {"min": 57.75},
                "极短纯对白段占比": {
                    "max": 0.0441,
                    "policy": {"limits": {"dialogue": 2, "ratio": 0.0441}},
                },
            },
        )
        block = guardrails.guardrail_prompt_block(db, project)
        assert "极短纯对白段" in block
        assert "不得连续 3 段及以上" in block
    finally:
        clear_guardrail_cache()
        db.close()
