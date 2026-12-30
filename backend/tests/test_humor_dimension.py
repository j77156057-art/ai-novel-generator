# -*- coding: utf-8 -*-
"""幽默手法维度：语料 → 规则 → 自测迭代的闭环。

背景（2026-12-07）：用户要求「不是直接往里加提示词，而是通过语料让平台
生成对应的提示词，然后让 agent 自己测试调整」。原平台 13 个蒸馏维度里
没有任何一维回答「怎么让人笑」，搞怪基调只能靠手写提示词硬塞，而手写的
那段又被模型执行成「多写对白」（第 33 章笑点密度 0.00/千字）。

本文件锁住四件事：
1. 「幽默手法」是正式蒸馏维度，有提炼 prompt；
2. 语料的笑点基准进 `audit_metrics`，可被生成侧读取；
3. 笑点不足 / 剧本式对白流会变成重写理由（agent 自测迭代）；
4. 非搞怪基调、无语料基准时整条不触发。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.generation.engine import _humor_rewrite_reason
from app.style.narrative import (
    NARRATIVE_DIMENSIONS,
    _build_humor_prompt,
    build_deterministic_features,
)


# ── 维度注册 ─────────────────────────────────────────────────────────


def test_humor_is_a_narrative_dimension():
    assert "幽默手法" in NARRATIVE_DIMENSIONS


def test_humor_prompt_asks_for_landing_spot():
    """提炼 prompt 必须要求写清「落点」（叙述/对白）——参考语料 56% 在叙述。"""
    system, user = _build_humor_prompt("正文片段", "语料7 第1-3章")
    assert "幽默手法" in system
    assert "落点" in system
    assert "内心吐槽" in system
    assert "荒诞比喻" in system
    assert "证据" in system
    assert "正文片段" in user


def test_humor_prompt_allows_empty_result():
    """没有笑点的片段要允许返回空数组，不能硬凑。"""
    system, _ = _build_humor_prompt("正文", "标签")
    assert "空数组" in system


# ── 语料基准 ─────────────────────────────────────────────────────────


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


# ── 自测迭代判据 ─────────────────────────────────────────────────────


def _project(premise: str, audit: dict | None):
    return SimpleNamespace(
        premise=premise,
        style_narrative={"audit_metrics": audit} if audit is not None else None,
    )


HUMOR_PREMISE = "【创作问答】\n情感基调：幽默、搞怪：用荒诞和反差消解沉重"


def test_no_reason_for_non_humor_tone():
    proj = _project("一场连环杀人案的追查。", {"笑点": 0.97})
    assert _humor_rewrite_reason(proj, "随便一段正文。") is None


def test_no_reason_without_corpus_baseline():
    """语料本身没有笑点基准时整条不触发——正剧项目不受影响。"""
    proj = _project(HUMOR_PREMISE, {"笑点": 0})
    assert _humor_rewrite_reason(proj, "随便一段正文。") is None
    proj2 = _project(HUMOR_PREMISE, None)
    assert _humor_rewrite_reason(proj2, "随便一段正文。") is None


def test_reason_when_humor_density_too_low():
    """第 33 章场景：笑点 0.00 vs 参考 0.97 → 必须触发重写。"""
    proj = _project(HUMOR_PREMISE, {"笑点": 0.97, "纯对白段占比": 0.008})
    text = "\n".join([
        "陈默把保温箱放在门口。",
        "楼道门虚掩着，里面没开灯。",
    ])
    reason = _humor_rewrite_reason(proj, text)
    assert reason is not None
    assert "笑点密度" in reason
    assert "叙述" in reason


def test_reason_when_script_style_dialogue():
    """剧本式对白流：笑点够但纯对白段远超参考 → 触发结构判据。"""
    proj = _project(HUMOR_PREMISE, {"笑点": 0.97, "纯对白段占比": 0.008})
    # 笑点密度达标（每段都带笑点词），但全是纯对白段——结构跑偏。
    text = "\n".join([
        "“绝了，这单谁接谁倒霉。”",
        "“服了，你在哪儿？”",
        "“无语，六号楼。”",
        "“离谱，那单你退了没有？”",
        "“好家伙，退了啊。”",
        "“我靠，真的？”",
        "“卧槽，真的。”",
    ])
    reason = _humor_rewrite_reason(proj, text)
    assert reason is not None
    assert "纯对白段" in reason


def test_no_reason_when_humor_meets_baseline():
    proj = _project(HUMOR_PREMISE, {"笑点": 0.5, "纯对白段占比": 0.01})
    text = "\n".join([
        "陈默心里一万匹草泥马跑过，脸上还得装没事。",
        "“绝了。”周大勇乐了，“这单谁接谁倒霉。”",
        "他站在门口，灯管闪了两下。",
    ])
    assert _humor_rewrite_reason(proj, text) is None


# ── 重写轮必须带上「怎么造笑点」 ─────────────────────────────────────


def test_humor_rewrite_block_carries_corpus_rules():
    """重写轮不能只说「笑点不够」，必须把语料提炼的手法一起下发。

    真机第 34 章：重写被幽默判据触发，但重写后笑点仍是 0——因为重写 system
    里只有一句「把笑点写进叙述」，没有具体手法。规则必须来自语料档案。
    """
    from app.generation.engine import _humor_rewrite_block

    proj = SimpleNamespace(style_narrative={
        "rules": {"幽默手法": [
            {"rule": "内心吐槽用夸张比喻（落点：叙述）：把震惊写成离谱的现代意象"
                     "（证据：宋书航只感觉心中有一万匹草泥马四处奔腾。）"},
            {"rule": "荒诞比喻（落点：叙述）：用跨界的现代生活意象打比方"
                     "（证据：那画面太美，我不敢看。宋书航瞪着眼睛死死盯着莲花。）"},
        ]},
        "audit_metrics": {"笑点": 0.97},
    })
    block = _humor_rewrite_block(None, proj)
    assert "内心吐槽" in block
    assert "荒诞比喻" in block
    # 证据是参考书原句，不能进提示词
    assert "草泥马四处奔腾" not in block
    assert "那画面太美" not in block


def test_humor_rewrite_block_empty_without_rules():
    """没有语料规则时返回空串——重写提示词与旧版逐字节一致。"""
    from app.generation.engine import _humor_rewrite_block

    assert _humor_rewrite_block(None, SimpleNamespace(style_narrative=None)) == ""
    assert _humor_rewrite_block(
        None, SimpleNamespace(style_narrative={"rules": {}})) == ""
    assert _humor_rewrite_block(
        None, SimpleNamespace(style_narrative={"rules": {"幽默手法": []}})) == ""
