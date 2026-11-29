"""副本单元（L4）：存在 plot_bible 数组里，零迁移、零新表。

## 被钉住的行为

  D1  副本是 `plot_bible["dungeons"]` 数组，不是独立表。
  D2  脏数据（非 dict、空字段、类型不对）跳过，不抛异常。
  D3  按章过滤：只渲染覆盖本章的副本。
  D4  渲染有上限，超出按副本整条省略并注明。
  D5  没有副本时 `build_system_prompt` 输出与旧版逐字节相同。
  D6  `dungeons` / `副本` 两个键都认。
  D7  `PlotBibleOut` 必须声明 dungeons —— 否则响应序列化会静默丢掉它。
"""

from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.generation import dungeons  # noqa: E402
from app.generation.prompts import build_system_prompt  # noqa: E402

BIBLE = {
    "dungeons": [
        {
            "seq": 1, "title": "夜班车库", "background": "旧停车场",
            "entry": "零点交班", "rules": ["零点后只留在有光区域", "无牌车不抬杆"],
            "routes": "白线可走", "settle": "实车与登记一致", "cost": "手电电量",
            "chapter_from": 1, "chapter_to": 6,
        },
        {
            "seq": 2, "title": "雾夜酒店", "background": "废弃酒店",
            "rules": ["不要回应后窗敲门"], "chapter_from": 7, "chapter_to": 12,
        },
    ]
}


# ---------------------------------------------------------------------------
# D1 / D2：归一化
# ---------------------------------------------------------------------------


def test_normalize_keeps_valid_items():
    items = dungeons.normalize(BIBLE["dungeons"])
    assert len(items) == 2
    assert items[0]["title"] == "夜班车库"
    assert items[0]["seq"] == 1


def test_normalize_skips_dirty_items():
    raw = [
        "不是字典",
        None,
        {},
        {"title": ""},
        {"title": "有效", "rules": "单条规则"},
    ]
    items = dungeons.normalize(raw)
    assert len(items) == 1
    assert items[0]["title"] == "有效"
    assert items[0]["rules"] == "单条规则"


def test_normalize_non_list_returns_empty():
    assert dungeons.normalize(None) == []
    assert dungeons.normalize({"a": 1}) == []
    assert dungeons.normalize("字符串") == []


def test_normalize_sorts_by_seq():
    raw = [{"seq": 3, "title": "C"}, {"seq": 1, "title": "A"}, {"seq": 2, "title": "B"}]
    assert [d["title"] for d in dungeons.normalize(raw)] == ["A", "B", "C"]


# ---------------------------------------------------------------------------
# D3：按章过滤
# ---------------------------------------------------------------------------


def test_render_filters_by_chapter():
    ch3 = dungeons.render_block(BIBLE, chapter=3)
    assert "夜班车库" in ch3
    assert "雾夜酒店" not in ch3

    ch9 = dungeons.render_block(BIBLE, chapter=9)
    assert "雾夜酒店" in ch9
    assert "夜班车库" not in ch9


def test_render_without_chapter_shows_all():
    text = dungeons.render_block(BIBLE)
    assert "夜班车库" in text and "雾夜酒店" in text


def test_render_empty_when_no_dungeons():
    assert dungeons.render_block(None) == ""
    assert dungeons.render_block({}) == ""


# ---------------------------------------------------------------------------
# D4：预算
# ---------------------------------------------------------------------------


def test_render_truncates_when_over_budget(monkeypatch):
    # 预算够放第一个副本、放不下两个：应截断并注明，而不是切半条。
    monkeypatch.setattr(dungeons, "MAX_BLOCK_CHARS", 150)
    text = dungeons.render_block(BIBLE)
    assert "夜班车库" in text
    assert "超出长度上限" in text


def test_render_empty_when_budget_too_small(monkeypatch):
    """连第一个副本都放不下时不注入半截内容。"""
    monkeypatch.setattr(dungeons, "MAX_BLOCK_CHARS", 20)
    assert dungeons.render_block(BIBLE) == ""


# ---------------------------------------------------------------------------
# D5 / D6：提示词与键兼容
# ---------------------------------------------------------------------------


def test_system_prompt_unchanged_without_dungeons():
    base = dict(project_title="t", reminders={}, style_dims=None)
    assert build_system_prompt(**base, plot_bible=None) == build_system_prompt(
        **base, plot_bible={"characters": []}
    )


def test_system_prompt_includes_dungeon_block():
    base = dict(project_title="t", reminders={}, style_dims=None)
    text = build_system_prompt(**base, plot_bible=BIBLE, chapter=3)
    assert "副本结构" in text
    assert "夜班车库" in text
    assert "雾夜酒店" not in text


def test_chinese_key_is_accepted():
    assert dungeons.dungeons_of({"副本": [{"title": "中文键"}]})[0]["title"] == "中文键"


# ---------------------------------------------------------------------------
# D7：响应模型不能吞掉 dungeons
# ---------------------------------------------------------------------------


def test_plot_bible_out_keeps_dungeons():
    """`PlotBibleOut` 未声明 dungeons 时，pydantic 会在响应序列化时静默丢弃它。

    真机踩过：模型确实产出了副本，但 `POST /build-bible` 返回体里 dungeons
    恒为空数组，前端与落库都拿不到（与 background 那条同源的坑）。
    """
    from app.schemas import PlotBibleOut

    out = PlotBibleOut(**{"synopsis": "x", "dungeons": BIBLE["dungeons"]})
    assert len(out.model_dump()["dungeons"]) == 2
