"""节点判定器的正文窗口：不能只看结尾。

实测回归（2026-12-02，项目 47 第 10 章）：3162 字正文里「每月」划掉改
「每半月」的证据在第 526 字，旧实现只送最后 2000 字（从第 1162 字起），
判定器看不到划改动作，把已完成的退出条件判成 unknown。
"""
from __future__ import annotations

from app.generation.engine import _judge_text_window


def test_normal_chapter_is_judged_in_full():
    text = "甲" * 526 + "每月改每半月" + "乙" * 2630
    window = _judge_text_window(text)
    assert window == text
    assert "每月改每半月" in window


def test_long_text_keeps_head_middle_and_tail():
    text = "头" * 4000 + "中" * 4000 + "尾" * 4000
    window = _judge_text_window(text, limit=3000)
    assert "头" in window and "中" in window and "尾" in window
    assert len(window) <= 3000 + 40  # 两段「中略」标记的余量


def test_middle_evidence_survives_sampling():
    text = "甲" * 6000 + "中段证据" + "乙" * 6000
    window = _judge_text_window(text, limit=3000)
    assert "中段证据" in window
