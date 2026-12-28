"""参考书优先提示层级：有档案时参考书为主，无档案时保持旧行为。"""
from __future__ import annotations

from app.generation.prompts import build_system_prompt, build_user_prompt


def _band(mean: float, p10: float, p50: float, p90: float, std: float = 1.0) -> dict:
    return {"mean": mean, "std": std, "p10": p10, "p50": p50, "p90": p90, "min": p10, "max": p90}


def _profile() -> dict:
    return {
        "version": 1,
        "unit_chars": 3000,
        "feat": {
            "句长均值": _band(19.7, 16.5, 19.7, 22.0, 2.2),
            "句长CV": _band(0.8, 0.6, 0.8, 1.0, 0.1),
            "段均句数": _band(1.5, 1.3, 1.5, 1.8, 0.2),
            "段长CV": _band(0.6, 0.4, 0.6, 0.8, 0.1),
            "对白字占比": _band(0.24, 0.14, 0.24, 0.36, 0.08),
            "对白段占比": _band(0.37, 0.25, 0.37, 0.50, 0.08),
            "逗号密度": _band(62.0, 55.0, 62.0, 70.0, 5.0),
            "句号密度": _band(29.0, 25.0, 29.0, 34.0, 3.0),
            "感叹号密度": _band(1.7, 0.7, 1.7, 3.8, 1.0),
            "问号密度": _band(3.6, 1.7, 3.6, 5.3, 1.2),
            "省略号密度": _band(0.5, 0.0, 0.5, 1.5, 0.5),
            "比喻密度": _band(1.0, 0.2, 1.0, 1.9, 0.5),
            "情绪直陈密度": _band(0.3, 0.0, 0.3, 0.7, 0.2),
            "段尾升华率": _band(0.005, 0.0, 0.005, 0.016, 0.005),
            "四字格密度": _band(12.6, 9.0, 12.6, 16.0, 2.0),
            "短串占比": _band(0.13, 0.09, 0.13, 0.17, 0.02),
        },
    }


def test_reference_profile_makes_reference_first_priority():
    system = build_system_prompt(
        "测试项目", {}, style_profile=_profile(), work_type="serial", max_chars=3000,
    )
    assert "【参考书优先（文风裁决）】" in system
    assert "以参考书为准" in system
    assert "与参考语料规则冲突时" not in system
    assert "【文风要求：真人小说感，忌 AI 腔】" not in system
    assert "【文风档案：从参考语料实测" in system


def test_no_profile_keeps_legacy_priority():
    system = build_system_prompt("测试项目", {}, work_type="serial", max_chars=3000)
    assert "【文风要求：真人小说感，忌 AI 腔】" in system
    assert "与参考语料规则冲突时" in system
    assert "是**硬约束**" in system
    assert "参考书优先（文风裁决）" not in system


def test_user_prompt_reference_aware_dialogue_craft():
    user = build_user_prompt(
        [], [], None, 3000, work_type="serial", style_profile=_profile(),
    )
    assert "【对白与声纹（按参考书）】" in user
    assert "按【文风档案】的区间和参考片段走" in user
    assert "短应答（≤4 字）不得超过全部对白的" not in user
    assert "无意义的语气词不要单独成段" not in user


def test_user_prompt_without_profile_keeps_old_dialogue_rules():
    user = build_user_prompt([], [], None, 3000, work_type="serial")
    assert "【对白工艺（硬要求，写完按条自查）】" in user
    assert "短应答（≤4 字）不得超过全部对白的" in user
    assert "无意义的语气词不要单独成段" in user
    assert "【对白与声纹（按参考书）】" not in user
