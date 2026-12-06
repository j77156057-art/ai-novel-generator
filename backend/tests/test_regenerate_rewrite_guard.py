"""带用户指令的重写：可以写多、不能写少，且硬指标不过要参与修复。

实测回归（2026-12-02，项目 47 第 9 章）：
- 指令重写一律按 style_only 只修表达，硬指标（极短纯对白段等）只进告警；
- 最终字数守卫压不回上限也照常落库（2877→4946，上限 3600）；
- 另一次压缩指令把 2877 写成 2017，跌幅 30% 也不会被拒。
用户口径：超长可以接受（作者自己拆），但**不能写少**，下限必须失败关闭。
"""
from __future__ import annotations

from app.generation.engine import (
    _regen_rewrite_mode,
    _rewrite_prompt,
    _rewrite_shrunk_evidence,
)


def test_instruction_with_failed_gate_runs_full_round():
    # 带指令 + 硬指标不过 → full（不再一律 style_only）
    assert _regen_rewrite_mode("按我的要求重写", True, False) == "full"
    assert _regen_rewrite_mode("按我的要求重写", False, False) == "full"


def test_instruction_with_passing_gate_only_fixes_style():
    assert _regen_rewrite_mode("按我的要求重写", True, True) == "style_only"
    assert _regen_rewrite_mode("按我的要求重写", False, True) is None


def test_no_instruction_uses_full_for_style_or_gate():
    assert _regen_rewrite_mode("", True, True) == "full"
    assert _regen_rewrite_mode("", False, False) == "full"
    assert _regen_rewrite_mode("", False, True) is None


def test_shrunk_under_floor_is_rejected_and_growth_is_allowed():
    before = "原" * 2877
    # 2877 → 2017（70%）：低于普通重写 92% 地板 → 拦
    evidence = _rewrite_shrunk_evidence(before, "新" * 2017, "重写本章")
    assert evidence is not None
    assert evidence["floor_ratio"] == 0.92
    # 2877 → 4946：写多放行
    assert _rewrite_shrunk_evidence(before, "新" * 4946, "重写本章") is None
    # 2877 → 2700（93.8%）：正常小幅收紧放行
    assert _rewrite_shrunk_evidence(before, "新" * 2700, "重写本章") is None
    # 用户明确要求压缩：跌幅由用户负责，不拦
    assert _rewrite_shrunk_evidence(before, "新" * 2500, "压缩到两千五") is None
    assert _rewrite_shrunk_evidence(before, "新" * 2000, "压缩到两千五") is None
    # 没要求压缩却写短一半：仍拦
    assert _rewrite_shrunk_evidence(before, "新" * 2000, "换一种语气") is not None


def test_shrunk_skips_tiny_fragments():
    # 原文不足 100 字不判，避免误伤碎片/测试段
    assert _rewrite_shrunk_evidence("短" * 60, "更短" * 5, "重写") is None


def test_rewrite_prompt_keeps_user_request_while_fixing_gate():
    text = "他走进屋子，看见桌上有张纸。"
    style_system, _ = _rewrite_prompt(
        text, ["字数超上限"], {}, preserve_note="重写并压到三千字", style_only=True,
    )
    full_system, _ = _rewrite_prompt(
        text, ["字数超上限"], {}, preserve_note="重写并压到三千字", style_only=False,
    )
    assert "本次只做表达修正" in style_system
    assert "保留用户要求并修正问题" in full_system
    assert "重写并压到三千字" in full_system
