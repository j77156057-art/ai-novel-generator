# -*- coding: utf-8 -*-
"""情感基调硬约束（搞怪 / 温情）的识别与注入位置。

背景（2026-12-07）：项目 50 的参考语料是《修真聊天群》——口语吐槽 + 荒诞反差，
但生成正文是冷峻克制。根因有两层：

1. `tone_directive` 只认「温情」，搞怪/幽默被静默忽略；
2. 基调块挂在 user prompt 的 premise 分支上，而时间线模式（node_prompt 非空）
   整块剔除 premise —— 基调永远不生效。

本文件锁住三件事：识别口径、优先级、以及「基调必须进 system」。
"""
from __future__ import annotations

from app.generation.prompts import build_system_prompt, build_user_prompt, tone_directive


# ── 识别口径 ─────────────────────────────────────────────────────────


def test_humor_tone_recognized():
    text = tone_directive("情感基调：幽默、轻快：用荒诞和反差消解沉重")
    assert "情感基调：搞怪" in text
    assert "荒诞" in text
    assert "吐槽" in text
    # 不能把搞怪写成「温情」那一套
    assert "情感基调：温情" not in text


def test_humor_markers_cover_common_wording():
    for phrase in (
        "轻松带冷幽默",
        "沙雕搞笑",
        "无厘头喜剧",
        "诙谐戏谑",
        "反差萌",
        "黑色幽默",
    ):
        assert "情感基调：搞怪" in tone_directive(phrase), phrase


def test_humor_takes_priority_over_warm():
    """同时出现时以更具体的喜剧意图为准。"""
    text = tone_directive("情感基调：温情、幽默：日常里带吐槽")
    assert "情感基调：搞怪" in text
    assert "情感基调：温情" not in text


def test_warm_tone_still_works():
    text = tone_directive("重点写亲情：孩子在这三十年里长大。")
    assert "情感基调：温情" in text
    assert "情感基调：搞怪" not in text


def test_neutral_premise_returns_empty():
    assert tone_directive("一场连环杀人案的追查。") == ""
    assert tone_directive(None) == ""
    assert tone_directive("") == ""


def test_loose_word_alone_does_not_trigger_humor():
    """「轻松」单独出现不算喜剧信号——它常指节奏轻快，不是要写段子。"""
    assert tone_directive("节奏轻松，读起来不累。") == ""


# ── 注入位置：必须在 system，时间线模式也生效 ────────────────────────


def test_tone_block_injected_into_system():
    text = build_system_prompt(
        "都市异能", {}, tone_block=tone_directive("情感基调：幽默、搞怪"),
    )
    assert "【情感基调：搞怪（硬约束）】" in text


def test_tone_block_absent_keeps_prompt_unchanged():
    """不传 tone_block 时 system 与旧版逐字节相同。"""
    assert build_system_prompt("都市异能", {}) == build_system_prompt(
        "都市异能", {}, tone_block=None,
    )
    assert "情感基调" not in build_system_prompt("都市异能", {})


def test_tone_no_longer_in_user_prompt():
    """基调已上移到 system，user 里不再重复注入（否则非时间线模式会有两份）。"""
    user = build_user_prompt(
        [], [], None, 4000, premise="情感基调：幽默、搞怪：用荒诞消解沉重",
    )
    assert "情感基调：搞怪" not in user


def test_tone_survives_timeline_mode():
    """时间线模式剔除 premise，但 system 的基调块不受影响。

    这是项目 50 的真实场景：有 plot_timeline → node_prompt 非空 → premise 被剔除。
    """
    premise = "情感基调：幽默、搞怪：用荒诞和反差消解沉重"
    user = build_user_prompt(
        [], [], None, 4000, premise=premise, node_prompt="【当前剧情点】电梯口",
    )
    assert "小说大概内容" not in user  # premise 确实被剔除
    system = build_system_prompt("都市异能", {}, tone_block=tone_directive(premise))
    assert "【情感基调：搞怪（硬约束）】" in system
