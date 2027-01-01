# -*- coding: utf-8 -*-
"""幽默维度：维度注册 + 语料笑点基准 + 重写块的数据源边界。

背景（2026-12-07）：用户要求「不是直接往里加提示词，而是通过语料让平台
生成对应的提示词，然后让 agent 自己测试调整」。原平台 13 个蒸馏维度里
没有任何一维回答「怎么让人笑」，搞怪基调只能靠手写提示词硬塞。

## R90 之后这份文件还剩什么

旧蒸馏引擎删除后，「语料笑点基线 → 重写判据 → 自动重写」这条链失去了数据源：
- 基线存在项目级文风档案的 `audit_metrics` 里，该列已删除（R90）；
- 所以 `_humor_rewrite_reason` 恒返回 None（判据退役，函数保留签名）；
- 「怎么造笑点」的规则改由新引擎书级 `dim=幽默手法` 卡提供
  （取数路径在 `backend/tests/test_humor_block.py` 覆盖）。

本文件锁住：维度仍在注册表里、确定性特征里仍有笑点基准的算法（`build_deterministic_features`
本身是纯函数，仍被新引擎用来算统计），以及重写判据/块在无数据源时的空行为。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.generation.engine import _humor_rewrite_reason
from app.style.narrative_dimensions import NARRATIVE_DIMENSIONS
from app.style.prose_features import build_deterministic_features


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


# ── 重写判据：R90 起恒不触发 ─────────────────────────────────────────


def _project(premise: str, audit: dict | None):
    return SimpleNamespace(
        premise=premise,
        style_narrative={"audit_metrics": audit} if audit is not None else None,
    )


HUMOR_PREMISE = "【创作问答】\n情感基调：幽默、搞怪：用荒诞和反差消解沉重"


def test_no_reason_for_non_humor_tone():
    proj = _project("一场连环杀人案的追查。", {"笑点": 0.97})
    assert _humor_rewrite_reason(proj, "随便一段正文。") is None


def test_no_reason_after_archive_removal():
    """R90：语料笑点基线的唯一来源（项目级档案）已删 → 判据恒不触发。

    这里仍用 `SimpleNamespace(style_narrative=...)` 体现「就算外面硬塞一份旧档案
    形状的对象进来，判据也不再看它」——取数已不再走项目属性。
    """
    proj = _project(HUMOR_PREMISE, {"笑点": 0.97, "纯对白段占比": 0.008})
    assert _humor_rewrite_reason(proj, "随便一段正文。") is None
    proj2 = _project(HUMOR_PREMISE, None)
    assert _humor_rewrite_reason(proj2, "随便一段正文。") is None


# ── 重写块：没有数据源时是空串 ───────────────────────────────────────


def test_humor_rewrite_block_empty_without_any_source():
    """没有 db（读不到书级卡）时返回空串——重写提示词与旧版逐字节一致。"""
    from app.generation.engine import _humor_rewrite_block

    assert _humor_rewrite_block(None, SimpleNamespace(style_narrative=None)) == ""
    assert _humor_rewrite_block(
        None, SimpleNamespace(style_narrative={"rules": {}})) == ""
    assert _humor_rewrite_block(
        None, SimpleNamespace(style_narrative={"rules": {"幽默手法": []}})) == ""
