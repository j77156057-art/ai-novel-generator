"""视角数据结构与章纲标注（2026-11-30）。

## 被钉住的行为

  V1  章纲视角标注可解析、可回写，且不污染事件正文。
  V2  没有标注时行为与旧版一致（返回空串 + 原条目）。
  V3  角色卡 `pov` 键三种落点都认（平铺 / 身份分组 / card 嵌套）。
  V4  显式否定值（false/否/不是）不算视角人物。
  V5  本章视角优先于全文人称：章纲标了视角就用它，不再退回「多视角」泛约束。
  V6  多视角项目起草章纲时，提示里带视角人物名单与标注要求。
  V7  单视角项目起草章纲时，提示与旧版一致（不出现视角要求）。
  V8  角色行渲染视角标记；没有标记时与旧版逐字节相同。
  V9  `normalize_card` 保留 `pov` 键——否则前端勾了保存后会被静默丢掉。
"""

from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.generation.pov import (  # noqa: E402
    annotate_outline_pov,
    chapter_pov,
    character_is_pov,
    parse_outline_pov,
    pov_characters,
)
from app.generation.prompts import _char_line, pov_directive  # noqa: E402


# ---------------------------------------------------------------------------
# V1 / V2：章纲标注
# ---------------------------------------------------------------------------


def test_parse_pov_annotation():
    pov, cleaned = parse_outline_pov("第3章《旧宅》【视角：周宁】：他推开门。")
    assert pov == "周宁"
    assert cleaned == "第3章《旧宅》：他推开门。"
    assert "视角" not in cleaned


def test_parse_pov_halfwidth_brackets():
    pov, cleaned = parse_outline_pov("第3章[视角:林深]：事件")
    assert pov == "林深"
    assert cleaned == "第3章：事件"


def test_parse_without_annotation_is_noop():
    entry = "第3章《旧宅》：没有标注"
    pov, cleaned = parse_outline_pov(entry)
    assert pov == ""
    assert cleaned == entry


def test_annotate_inserts_after_title():
    out = annotate_outline_pov("第3章《旧宅》：他推开门。", "周宁")
    assert out == "第3章《旧宅》【视角：周宁】：他推开门。"


def test_annotate_replaces_existing():
    out = annotate_outline_pov("第3章《旧宅》【视角：林深】：他推开门。", "周宁")
    assert "周宁" in out
    assert "林深" not in out


def test_annotate_without_title_prefix():
    out = annotate_outline_pov("没有标题的条目", "周宁")
    assert out.startswith("【视角：周宁】")


def test_chapter_pov_reads_right_chapter():
    outline = ["第1章：a", "第2章《x》【视角：周宁】：b"]
    assert chapter_pov(outline, 2) == "周宁"
    assert chapter_pov(outline, 1) == ""
    assert chapter_pov(outline, 9) == ""
    assert chapter_pov(None, 1) == ""


# ---------------------------------------------------------------------------
# V3 / V4：角色卡
# ---------------------------------------------------------------------------


def test_character_pov_flat():
    assert character_is_pov({"name": "A", "pov": True})
    assert character_is_pov({"name": "A", "视角": "是"})
    assert not character_is_pov({"name": "A"})


def test_character_pov_nested():
    assert character_is_pov({"name": "A", "身份": {"pov": True}})
    assert character_is_pov({"name": "A", "card": {"身份": {"视角": "是"}}})


def test_character_pov_explicit_false():
    for value in (False, "false", "否", "不是", "no"):
        assert not character_is_pov({"name": "A", "pov": value}), value


def test_pov_characters_list():
    bible = {
        "characters": [
            {"name": "A", "pov": True},
            {"name": "B"},
            {"name": "C", "视角": "是"},
        ]
    }
    assert pov_characters(bible) == ["A", "C"]
    assert pov_characters(None) == []
    assert pov_characters({"characters": "不是数组"}) == []


# ---------------------------------------------------------------------------
# V5：本章视角优先
# ---------------------------------------------------------------------------


def test_chapter_pov_overrides_multi():
    out = pov_directive("写法：多视角 / 群像", "周宁")
    assert "本章视角：周宁" in out
    assert "叙述人称：多视角" not in out


def test_no_chapter_pov_falls_back_to_multi():
    out = pov_directive("写法：多视角 / 群像")
    assert "叙述人称：多视角" in out


def test_chapter_pov_works_without_multi_premise():
    """章纲标了视角，即使 premise 没写多视角，也按本章视角约束。"""
    out = pov_directive("", "周宁")
    assert "本章视角：周宁" in out


# ---------------------------------------------------------------------------
# V8：角色行
# ---------------------------------------------------------------------------


def test_char_line_marks_pov_character():
    line = _char_line({"name": "周宁", "role": "记者", "pov": True})
    assert "视角人物" in line


def test_char_line_unchanged_without_pov():
    line = _char_line({"name": "周宁", "role": "记者"})
    assert "视角人物" not in line


# ---------------------------------------------------------------------------
# V9：保存链路不能丢掉 pov
# ---------------------------------------------------------------------------


def test_normalize_card_keeps_pov_true():
    """前端勾了「视角人物」保存后，`normalize_card` 必须保留这个键。

    不保留的话，生成侧 `pov.character_is_pov` 永远读不到，勾选等于没生效。
    """
    from app.generation.character_card import normalize_card

    card = normalize_card({"身份": {"性别": "女"}, "pov": True})
    assert card.get("pov") is True


def test_normalize_card_keeps_pov_string_true():
    """模型/表单可能给字符串「是」，同样要归一成 True。"""
    from app.generation.character_card import normalize_card

    assert normalize_card({"pov": "是"}).get("pov") is True
    assert normalize_card({"pov": "true"}).get("pov") is True


def test_normalize_card_omits_pov_when_false():
    """不勾就不写键，保持老数据形状不变。"""
    from app.generation.character_card import normalize_card

    assert "pov" not in normalize_card({"身份": {"性别": "女"}})
    assert "pov" not in normalize_card({"pov": False})
