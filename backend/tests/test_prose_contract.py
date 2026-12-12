# -*- coding: utf-8 -*-
"""参考书语感合同：从文笔量化审计抽数字并渲染硬指标。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.style.prose_contract import extract_targets, render_contract  # noqa: E402


def _profile() -> dict:
    return {
        "rules": {
            "文笔量化审计": [
                {
                    "rule": (
                        "本块实测：句长 25.5±14.7 字，短句(≤5字)占 5.8%，"
                        "短句(≤15字)占 25.2%，一两句短段占 89.2%，"
                        "对白开头段占 3.9%，对白占正文 23.3%，"
                        "情绪直陈 0.92/千字，动作承载 0.61/千字，"
                        "问号 4.46/千字，省略号 2.09/千字"
                    )
                },
                {
                    "rule": (
                        "本块实测：句长 21.4±11.3 字，短句(≤5字)占 7.2%，"
                        "对白占正文 15.0%，省略号 1.41/千字"
                    )
                },
            ]
        }
    }


def test_extract_targets_handles_plus_minus():
    targets = extract_targets(_profile())
    assert targets["sentence_mean"] == 23.4
    assert targets["short5_pct"] == 5.8
    assert targets["dialogue_pct"] == 23.3
    assert targets["ellipsis_per_k"] == 2.09
    assert targets["one_two_para_pct"] == 89.2
    assert targets["dialogue_start_pct"] == 3.9


def test_render_contract_is_hard_and_short():
    text = render_contract(_profile())
    assert "句长均值：参考 23.4 字" in text
    assert "短句（≤5 字）" in text
    assert "对白分段：每句对白单独成段" in text
    assert "少用比喻" in text
    assert "比喻要对得上" in text
    assert "不解释潜台词" in text
    assert "能一句写完的，不写三句" in text
    assert "动作要接得上" in text
    assert "视角守住" in text
    assert "不要把 A 的问题或回答安到 B 头上" in text
    assert "段尾停在动作或一句对白上" in text
    assert "破折号不超过 1/千字" in text
    assert len(text) < 900


def test_render_contract_empty_without_audit():
    assert render_contract(None) == ""
    assert render_contract({"rules": {}}) == ""
