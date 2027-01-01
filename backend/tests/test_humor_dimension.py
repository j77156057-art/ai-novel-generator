# -*- coding: utf-8 -*-
"""幽默维度：维度注册 + 书级笑点基线 + 重写判据/块的数据源边界。

背景（2026-12-07）：用户要求「不是直接往里加提示词，而是通过语料让平台
生成对应的提示词，然后让 agent 自己测试调整」。原平台 13 个蒸馏维度里
没有任何一维回答「怎么让人笑」，搞怪基调只能靠手写提示词硬塞。

## R90 删除旧档案之后补回的数据源

旧蒸馏引擎删除（R90）时，项目级文风档案的 `audit_metrics`（「笑点」/
「纯对白段占比」）一并删除，`_humor_rewrite_reason` 一度恒返回 None。
`app/style/humor_baseline.py` 用**确定性计算**（逐章 `stylometry.humor_profile`
取平均）在书级重建基线，判据按老阈值与老语义恢复：

- 书级基线优先读流水线落库的 `raw_novels.pipeline_json["humor_baseline"]`，
  没有就从 `novel_chunks` 现算（最多 200 章，超出均匀抽样；进程内缓存）；
- 项目级基线按参考书章数加权；
- 只有「情感基调：搞怪」且基线笑点密度 > 0 才触发；基线缺失/为 0 → None。

「怎么造笑点」的规则仍由新引擎书级 `dim=幽默手法` 卡提供
（取数路径在 `backend/tests/test_humor_block.py` 覆盖）。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from types import SimpleNamespace

from app.db import Base
from app.generation.engine import _humor_rewrite_reason
from app.models import NovelChunk, Project, RawNovel
from app.style import humor_baseline as humor_baseline_mod
from app.style.humor_baseline import (
    BASELINE_VERSION,
    clear_cache,
    for_novel,
    for_project,
    from_chapters,
)
from app.style.narrative_dimensions import NARRATIVE_DIMENSIONS
from app.style.prose_features import build_deterministic_features
from app.style.stylometry import humor_profile


# ── 维度注册 ─────────────────────────────────────────────────────────


def test_humor_is_a_narrative_dimension():
    assert "幽默手法" in NARRATIVE_DIMENSIONS


# 2027-01-01 旧文风蒸馏引擎删除：`_build_humor_prompt`（旧蒸馏的幽默维度提炼
# prompt 构造器）随 `app.style.narrative` 整文件消失，新引擎改用
# `app/style/forbidden_library.py::humor_rules_for_project` 从书级
# `dim=幽默手法` 卡取规则；原「提炼 prompt 文案」两条用例（落点/允许空数组）
# 测的行为已不存在，一并删除。


# ── 语料基准（确定性特征，算法仍在） ─────────────────────────────────


def test_deterministic_features_include_humor_baseline():
    text = "\n".join([
        "陈默心里一万匹草泥马跑过。",
        "“绝了。”周大勇乐了。",
        "他站在门口，灯管闪了两下。",
    ])
    feats = build_deterministic_features(text)
    assert "幽默" in feats
    assert feats["幽默"]["笑点密度千字"] > 0
    assert "纯对白段占比" in feats["幽默"]


def test_humor_baseline_zero_for_plain_text():
    feats = build_deterministic_features("他站在门口。灯管闪了两下。")
    assert feats["幽默"]["笑点密度千字"] == 0.0


# ── 书级基线：确定性聚合（R90 后补回的数据源） ───────────────────────

HUMOR_CHAPTER = "\n".join([
    "陈默心里一万匹草泥马跑过。",
    "“绝了。”周大勇乐了。",
    "他站在门口，灯管闪了两下。",
])
PLAIN_CHAPTER = "他站在门口。灯管闪了两下。"
PURE_DIALOGUE_TEXT = "\n".join(['“绝了。”', '“服了。”', '“卧槽。”'])


@pytest.fixture()
def db():
    """临时内存库 + 清空现算缓存（缓存是模块级 dict，跨用例会串）。"""
    clear_cache()
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        clear_cache()


def _novel(db, novel_id: int, *, pipeline_json=None, source_text=None) -> RawNovel:
    novel = RawNovel(
        id=novel_id, title=f"参考书{novel_id}", content_hash=f"h{novel_id}",
        pipeline_json=pipeline_json, source_text=source_text,
    )
    db.add(novel)
    db.commit()
    return novel


def test_from_chapters_averages_chapters():
    """两段人造文本（含/不含笑点词）：断言平均值与 chapters。"""
    baseline = from_chapters({1: HUMOR_CHAPTER, 2: PLAIN_CHAPTER})
    assert baseline is not None
    assert baseline["chapters"] == 2
    assert baseline["version"] == BASELINE_VERSION
    prof_humor = humor_profile(HUMOR_CHAPTER)
    prof_plain = humor_profile(PLAIN_CHAPTER)
    expected_density = (
        prof_humor["笑点密度千字"] + prof_plain["笑点密度千字"]
    ) / 2.0
    expected_pure = (
        prof_humor["纯对白段占比"] + prof_plain["纯对白段占比"]
    ) / 2.0
    assert baseline["笑点密度千字"] == pytest.approx(expected_density, abs=0.01)
    assert baseline["纯对白段占比"] == pytest.approx(expected_pure, abs=0.001)
    assert baseline["笑点密度千字"] > 0  # 含笑点词的章把平均拉起来


def test_from_chapters_empty_input_returns_none():
    assert from_chapters({}) is None


def test_from_chapters_skips_single_failing_chapter(monkeypatch):
    real_profile = humor_baseline_mod.humor_profile
    calls = {"count": 0}

    def flaky(text):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("第一章 profile boom")
        return real_profile(text)

    monkeypatch.setattr(humor_baseline_mod, "humor_profile", flaky)
    baseline = from_chapters({1: HUMOR_CHAPTER, 2: PLAIN_CHAPTER})
    assert baseline is not None
    assert baseline["chapters"] == 1  # 失败的那章被跳过
    assert baseline["笑点密度千字"] == pytest.approx(
        real_profile(PLAIN_CHAPTER)["笑点密度千字"], abs=0.01)


def test_from_chapters_returns_none_when_every_chapter_fails(monkeypatch):
    def boom(text):  # noqa: ARG001
        raise RuntimeError("全炸")

    monkeypatch.setattr(humor_baseline_mod, "humor_profile", boom)
    assert from_chapters({1: "甲", 2: "乙"}) is None


def test_for_novel_prefers_pipeline_baseline(db):
    _novel(db, 11, pipeline_json={"humor_baseline": {
        "笑点密度千字": 0.97, "纯对白段占比": 0.008,
        "chapters": 40, "version": BASELINE_VERSION,
    }})
    baseline = for_novel(db, 11)
    assert baseline is not None
    assert baseline["source"] == "pipeline_json"
    assert baseline["笑点密度千字"] == pytest.approx(0.97)
    assert baseline["纯对白段占比"] == pytest.approx(0.008)
    assert baseline["chapters"] == 40
    assert baseline["version"] == BASELINE_VERSION


def test_for_novel_computes_from_chunks_when_baseline_absent(db):
    _novel(db, 12, pipeline_json={"status": "done"}, source_text="一本参考书的原文")
    db.add(NovelChunk(novel_id=12, chapter_no=1, idx=0, text=HUMOR_CHAPTER))
    db.add(NovelChunk(novel_id=12, chapter_no=2, idx=0, text=PLAIN_CHAPTER))
    db.commit()
    baseline = for_novel(db, 12)
    expected = from_chapters({1: HUMOR_CHAPTER, 2: PLAIN_CHAPTER})
    assert baseline is not None
    assert baseline["source"] == "computed"  # 真读了 novel_chunks
    assert baseline["chapters"] == 2
    assert baseline["version"] == BASELINE_VERSION
    assert expected is not None
    assert baseline["笑点密度千字"] == pytest.approx(expected["笑点密度千字"], abs=0.01)
    assert baseline["纯对白段占比"] == pytest.approx(expected["纯对白段占比"], abs=0.001)


def test_for_novel_caches_computed_baseline(db, monkeypatch):
    _novel(db, 13, source_text="")
    db.add(NovelChunk(novel_id=13, chapter_no=1, idx=0, text=HUMOR_CHAPTER))
    db.commit()
    real_from_chapters = humor_baseline_mod.from_chapters
    calls: list[int] = []

    def counting(chapters):
        calls.append(len(chapters))
        return real_from_chapters(chapters)

    monkeypatch.setattr(humor_baseline_mod, "from_chapters", counting)
    first = for_novel(db, 13)
    second = for_novel(db, 13)
    assert len(calls) == 1  # 第二次命中进程内缓存，不重算
    assert first == second


def test_for_novel_returns_none_without_book_or_chunks(db):
    assert for_novel(db, 404) is None
    _novel(db, 14)  # 入库但一个分片都没有
    assert for_novel(db, 14) is None
    assert for_novel(None, 14) is None


def test_for_novel_caps_at_200_chapters_and_samples_evenly(db):
    """250 章只算 200 章，且是均匀抽样（末尾第 250 章也要被抽中）。"""
    _novel(db, 15, source_text="")
    for chapter_no in range(1, 250):
        db.add(NovelChunk(
            novel_id=15, chapter_no=chapter_no, idx=0, text=PLAIN_CHAPTER))
    db.add(NovelChunk(  # 只有最后一章有笑点词
        novel_id=15, chapter_no=250, idx=0, text=HUMOR_CHAPTER))
    db.commit()
    baseline = for_novel(db, 15)
    assert baseline["source"] == "computed"
    assert baseline["chapters"] == 200  # 不是 250
    assert baseline["笑点密度千字"] > 0  # 末章被抽到，说明不是「只取前 200」


def test_for_project_weights_books_by_chapters(db):
    _novel(db, 21, pipeline_json={"humor_baseline": {
        "笑点密度千字": 1.0, "纯对白段占比": 0.1, "chapters": 10,
        "version": BASELINE_VERSION,
    }})
    _novel(db, 22, pipeline_json={"humor_baseline": {
        "笑点密度千字": 2.0, "纯对白段占比": 0.3, "chapters": 30,
        "version": BASELINE_VERSION,
    }})
    project = Project(title="加权项目", reference_novel_ids=[21, 22])
    db.add(project)
    db.commit()
    baseline = for_project(db, project)
    # 1.0*10 + 2.0*30 = 70，除以 40 章 → 1.75；0.1*10 + 0.3*30 = 10 → 0.25
    assert baseline == {
        "笑点密度千字": 1.75,
        "纯对白段占比": 0.25,
        "chapters": 40,
        "books": 2,
        "source": "mixed",
    }


def test_for_project_none_without_any_baseline(db):
    project = Project(title="空项目", reference_novel_ids=[404])
    db.add(project)
    db.commit()
    assert for_project(db, project) is None
    assert for_project(db, None) is None


# ── 重写判据：搞怪基调 + 书级基线 ───────────────────────────────────


HUMOR_PREMISE = "【创作问答】\n情感基调：幽默、搞怪：用荒诞和反差消解沉重"


def _project(premise: str, *, legacy_archive: dict | None = None):
    project = SimpleNamespace(premise=premise)
    if legacy_archive is not None:
        # 旧档案形状（`style_narrative.audit_metrics`）：判据不该再读它。
        project.style_narrative = legacy_archive
    return project


def test_no_reason_without_project():
    assert _humor_rewrite_reason(None, None, "随便一段正文。") is None


def test_no_reason_for_non_humor_tone(monkeypatch):
    calls: list[object] = []

    def fake_for_project(db, project):  # noqa: ARG001
        calls.append(project)
        return {"笑点密度千字": 0.97, "纯对白段占比": 0.008}

    monkeypatch.setattr(humor_baseline_mod, "for_project", fake_for_project)
    proj = _project("一场连环杀人案的追查。")
    assert _humor_rewrite_reason(None, proj, "随便一段正文。") is None
    assert calls == []  # 非搞怪基调在取基线之前就退出了


def test_reason_for_low_humor_density(monkeypatch):
    seen_db: list[object] = []

    def fake_for_project(db, project):  # noqa: ARG001
        seen_db.append(db)
        return {"笑点密度千字": 0.9, "纯对白段占比": 0.8, "chapters": 40,
                "source": "mixed"}

    monkeypatch.setattr(humor_baseline_mod, "for_project", fake_for_project)
    db_sentinel = object()
    reason = _humor_rewrite_reason(
        db_sentinel, _project(HUMOR_PREMISE), "他站在门口，灯管闪了两下。")
    assert reason is not None
    assert "笑点密度" in reason
    assert "50%" in reason
    assert seen_db == [db_sentinel]  # 调用点确实把 db 传下来了


def test_reason_for_pure_dialogue_flow(monkeypatch):
    monkeypatch.setattr(
        humor_baseline_mod, "for_project",
        lambda db, project: {"笑点密度千字": 0.9, "纯对白段占比": 0.008},
    )
    reason = _humor_rewrite_reason(
        None, _project(HUMOR_PREMISE), PURE_DIALOGUE_TEXT)
    assert reason is not None
    assert "剧本式对白流" in reason
    assert "纯对白段占" in reason


def test_no_reason_without_any_baseline(monkeypatch):
    """没有书级基线（参考语料没入库/没分片）→ 整条不触发，旧档案不再参与。"""
    monkeypatch.setattr(
        humor_baseline_mod, "for_project", lambda db, project: None)
    legacy = {"audit_metrics": {"笑点": 0.97, "纯对白段占比": 0.008}}
    proj = _project(HUMOR_PREMISE, legacy_archive=legacy)
    assert _humor_rewrite_reason(None, proj, "随便一段正文。") is None


def test_no_reason_when_baseline_density_is_zero(monkeypatch):
    """基准笑点密度 ≤ 0（参考语料本身没有笑点）→ 纯对白判据也不触发。"""
    monkeypatch.setattr(
        humor_baseline_mod, "for_project",
        lambda db, project: {"笑点密度千字": 0.0, "纯对白段占比": 0.0},
    )
    # 这段纯对白段占比 100%，若基准密度 > 0 会命中「剧本式对白流」。
    assert _humor_rewrite_reason(
        None, _project(HUMOR_PREMISE), PURE_DIALOGUE_TEXT) is None


# ── 重写块：没有数据源时是空串 ───────────────────────────────────────


def test_humor_rewrite_block_empty_without_any_source():
    """没有 db（读不到书级卡）时返回空串——重写提示词与旧版逐字节一致。"""
    from app.generation.engine import _humor_rewrite_block

    assert _humor_rewrite_block(None, SimpleNamespace(style_narrative=None)) == ""
    assert _humor_rewrite_block(
        None, SimpleNamespace(style_narrative={"rules": {}})) == ""
    assert _humor_rewrite_block(
        None, SimpleNamespace(style_narrative={"rules": {"幽默手法": []}})) == ""
