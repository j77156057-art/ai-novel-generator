# -*- coding: utf-8 -*-
"""对白换段：把同段多说话人的引语按边界拆开，只拆段不改字。"""
from __future__ import annotations

import pathlib
import re
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.style.consistency import split_dialogue_turns  # noqa: E402

_JAM = re.compile(r'[」”]\s*[「“]')


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in text.split("\n") if p.strip()]


def test_split_adjacent_quotes_and_attribution():
    text = '程野说：“嗯。”“考不上也没事。”她把豆角掐成两段，“反正这店也没人看。”'
    out, info = split_dialogue_turns(text)
    paras = _paragraphs(out)
    assert info["applied"] is True
    # 第一个边界是换人（“嗯。”→“考不上…”），必须拆；
    # 后两句是同一说话人中间插动作，保留在一段里是对的。
    assert len(paras) == 2
    assert not any(_JAM.search(p) for p in paras)
    assert "".join(paras) == "".join(_paragraphs(text))


def test_split_narration_then_quote():
    text = '他停下。“走吧。”'
    out, _ = split_dialogue_turns(text)
    assert _paragraphs(out) == ["他停下。", "“走吧。”"]


def test_no_split_without_dialogue_boundary():
    text = '他抬头看了看天，说：“走吧。”'
    out, info = split_dialogue_turns(text)
    assert info["applied"] is False
    assert _paragraphs(out) == [text]
