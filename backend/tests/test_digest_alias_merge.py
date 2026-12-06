# -*- coding: utf-8 -*-
"""摘要人物卡的相似写法合并（同首尾、等长 ≥4、稀有度 ≤20%）。"""
from __future__ import annotations

import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.style.digest import merge_similar_character_names  # noqa: E402


def _chapters(counts: dict[str, int]) -> dict[int, str]:
    return {11: "\n".join(f"{name}" * n for name, n in counts.items())}


def _digest() -> dict:
    return {
        "characters": [
            {
                "name": "伊娜莎娃",
                "role": "莫斯科芭蕾舞学院老师，前芭蕾舞者",
                "arc": "来江大交流，赏识苏乔却因脚伤未录取；愿负担治疗费，吃熊妈妈药膳后改变态度并给一天考虑。",
                "key_events": [11],
                "relations": [{"name": "苏乔", "kind": "赏识", "changed_at": 11}],
                "voice": {"avg_len": 10, "habits": ["语速慢"]},
                "evidence": [
                    {"chapter_no": 11, "quote": "伊娜莎娃说：治疗费用由我来负担"},
                ],
            },
            {
                "name": "伊莎那娃",
                "role": "莫斯科学院老师/芭蕾舞者",
                "arc": "想买熊妈妈药膳，在送别会追问苏乔答复。",
                "key_events": [12, 13],
                "relations": [{"name": "路远", "kind": "买家与卖家", "changed_at": 47}],
                "voice": {"avg_len": 8, "habits": ["礼貌追问"]},
                "evidence": [{"chapter_no": 14, "quote": "考虑好了吗？同学。"}],
            },
        ],
        "timeline": [
            {
                "event": "伊娜莎娃吃后改变态度，给苏乔一天考虑。",
                "actors": ["伊娜莎娃", "苏乔"],
                "evidence": [
                    {"chapter_no": 11, "quote": "伊娜莎娃吃后改变态度"},
                ],
            }
        ],
        "reactions": [
            {"character": "伊娜莎娃", "trigger": "苏乔推荐药膳", "says": "考虑好了吗"},
        ],
    }


def test_merges_similar_name_into_corpus_frequent_canonical():
    digest, aliases = merge_similar_character_names(
        _digest(), _chapters({"伊莎那娃": 20, "伊娜莎娃": 1}))

    assert aliases == {"伊娜莎娃": "伊莎那娃"}
    names = [c["name"] for c in digest["characters"]]
    assert names == ["伊莎那娃"]

    card = digest["characters"][0]
    # 身份取更完整的一条；弧线两次经历都保留。
    assert "前芭蕾舞者" in card["role"]
    assert "来江大交流" in card["arc"] and "送别会" in card["arc"]
    assert "。；" not in card["arc"]
    assert card["key_events"] == [11, 12, 13]
    assert {(r["name"], r["kind"]) for r in card["relations"]} == {
        ("苏乔", "赏识"), ("路远", "买家与卖家")}
    assert set(card["voice"]["habits"]) == {"语速慢", "礼貌追问"}
    assert len(card["evidence"]) == 2

    # 时间线/反应改成规范名；证据引文保持原文。
    assert "伊娜莎娃" not in digest["timeline"][0]["event"]
    assert digest["timeline"][0]["actors"] == ["伊莎那娃", "苏乔"]
    assert digest["timeline"][0]["evidence"][0]["quote"] == "伊娜莎娃吃后改变态度"
    assert digest["reactions"][0]["character"] == "伊莎那娃"


def test_does_not_merge_when_frequencies_are_close():
    digest, aliases = merge_similar_character_names(
        _digest(), _chapters({"伊莎那娃": 10, "伊娜莎娃": 9}))
    assert aliases == {}
    assert {c["name"] for c in digest["characters"]} == {"伊娜莎娃", "伊莎那娃"}


def test_does_not_merge_when_first_or_last_char_differs():
    data = _digest()
    data["characters"][0]["name"] = "伊娜莎娜"
    digest, aliases = merge_similar_character_names(
        data, _chapters({"伊莎那娃": 20, "伊娜莎娜": 1}))
    assert aliases == {}
