"""用户提示词的收尾：必须以明确的「开始写」指令结束。"""
from __future__ import annotations

from app.generation.prompts import build_user_prompt


def test_user_prompt_ends_with_write_directive():
    prompt = build_user_prompt([], [], ["大纲一"], 3000)
    tail = prompt.rstrip().splitlines()[-1]
    assert "现在直接输出正文" in tail
    assert prompt.rstrip().endswith("——")


def test_write_directive_is_not_duplicated():
    prompt = build_user_prompt([], [], ["大纲一"], 3000)
    assert prompt.count("现在直接输出正文") == 1
