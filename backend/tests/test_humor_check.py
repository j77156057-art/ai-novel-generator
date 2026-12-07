# -*- coding: utf-8 -*-
"""搞怪基调的落地检查：笑点密度 + 叙述/对白结构（只判不拦）。

背景（2026-12-07 第 33 章真机）：搞怪基调的提示词写了「每 300 字至少一处
荒诞细节」，实测「搞怪词/千字 = 0.00、笑类词/千字 = 0.00」（参考语料 p50
是 0.97）——模型把「搞怪」执行成了「多写对白」，笑点一个都没落地；同时结构
跑成剧本式对白流（纯对白段 26.9% vs 参考 0.8%，叙述单句段 9.3% vs 44.5%）。

本文件锁住三件事：笑点能数出来、叙述/对白结构能分开、非搞怪项目不产生噪音。
"""
from __future__ import annotations

from app.generation.engine import _humor_check
from app.style import stylometry

HUMOR_TONE = "【情感基调：搞怪（硬约束）】\n- 这一篇的底色是「好笑」……"


# ── 笑点计数 ─────────────────────────────────────────────────────────


def test_humor_profile_counts_markers():
    text = "\n".join([
        "陈默心里一万匹草泥马跑过，脸上还得装没事。",
        "“绝了。”周大勇乐了，“这单谁接谁倒霉。”",
    ])
    prof = stylometry.humor_profile(text)
    assert prof["笑点密度千字"] > 0
    assert prof["对白笑点密度千字"] > 0
    assert prof["叙述笑点密度千字"] > 0


def test_humor_profile_zero_when_no_markers():
    text = "\n".join([
        "陈默把保温箱放在门口，退后两步。",
        "楼道门虚掩着，里面没开灯。",
    ])
    prof = stylometry.humor_profile(text)
    assert prof["笑点密度千字"] == 0.0
    assert prof["叙述笑点占比"] is None


def test_humor_profile_splits_narrative_vs_dialogue():
    """叙述里的笑点与对白里的笑点要分开数——参考语料叙述承担 56%。"""
    text = "\n".join([
        "陈默心里一万匹草泥马跑过。",          # 叙述笑点
        "“绝了。”周大勇乐了。",                # 对白笑点
    ])
    prof = stylometry.humor_profile(text)
    assert prof["叙述笑点密度千字"] > 0
    assert prof["对白笑点密度千字"] > 0
    assert 0 < prof["叙述笑点占比"] < 1


def test_humor_profile_measures_script_style_structure():
    """剧本式对白流：纯对白段多、叙述单句段少。"""
    script = "\n".join([
        "“喂？”",
        "“你在哪儿？”",
        "“六号楼。”",
        "“那单你退了没有？”",
        "“退了啊。”",
    ])
    prof = stylometry.humor_profile(script)
    assert prof["纯对白段占比"] > 0.8
    assert prof["叙述单句段占比"] == 0.0


def test_humor_profile_measures_narrative_style_structure():
    """参考书式结构：叙述单句段多、纯对白段少。"""
    narrative = "\n".join([
        "陈默站在负一层走廊里。",
        "灯管有一根接触不良。",
        "他蹲下来把箱扣摁好。",
        "“这单谁挂的？”",
        "群里安静了两秒。",
    ])
    prof = stylometry.humor_profile(narrative)
    assert prof["叙述单句段占比"] >= 0.6
    assert prof["纯对白段占比"] <= 0.2


# ── 检查入口 ─────────────────────────────────────────────────────────


def test_humor_check_skipped_for_non_humor_tone():
    out = _humor_check("随便一段正文。", None)
    assert out["applied"] is False
    assert "笑点密度千字" not in out


def test_humor_check_skipped_for_warm_tone():
    warm = "【情感基调：温情（硬约束）】\n- 这一篇要写的是「暖」……"
    out = _humor_check("随便一段正文。", warm)
    assert out["applied"] is False


def test_humor_check_reports_for_humor_tone():
    text = "\n".join([
        "陈默心里一万匹草泥马跑过。",
        "“绝了。”周大勇乐了。",
    ])
    out = _humor_check(text, HUMOR_TONE)
    assert out["applied"] is True
    assert out["mode"] == "report"
    assert out["笑点密度千字"] > 0
    assert "只判不拦" in out["note"]


def test_humor_check_never_blocks():
    """只判不拦：输出里不能出现任何判罚字段。"""
    out = _humor_check("一段没有任何笑点的正文。", HUMOR_TONE)
    assert "violations" not in out
    assert "passed" not in out
    assert out["mode"] == "report"
