"""剧情圣经压缩（排纲提示）：按字段优先级裁剪，绝不从中间截断 JSON。

## 被钉住的行为

  B1  不超上限时原样输出（合法 JSON，内容不变）。
  B2  超上限时输出仍是**合法 JSON**——这是本模块存在的理由：
      旧实现 `json.dumps(...)[:5000]` 会断在字符串中间。
  B3  副本优先保留：超长时先压副本字段，不整项丢弃。
  B4  伏笔的 `truth` / `hints` 不进排纲提示（否则模型提前写破真相）。
  B5  非 dict 入参返回空串，调用方按「没有圣经」处理。
  B6  极端超限时从低优先级字段开始整项丢弃，高优先级（副本/角色）最后才丢。
"""

from __future__ import annotations

import json
import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.generation.bible_brief import compact_bible  # noqa: E402

BIBLE = {
    "synopsis": "一个记者进入回魂旅馆调查旧案。" * 20,
    "characters": [{"name": f"角色{i}", "role": "配角"} for i in range(20)],
    "relationships": [{"a": "甲", "b": "乙", "relation": "旧识"} for _ in range(20)],
    "conflicts": ["冲突一", "冲突二"],
    "foreshadowing": [
        {"name": "第七页的空白", "tier": "main",
         "truth": "真凶是陈砚的父亲", "hints": ["虎口有疤", "樟脑丸味"]},
        {"name": "打火机", "tier": "arc", "truth": "陆沉认识死者", "hints": ["反复开合"]},
    ],
    "dungeons": [
        {"seq": i, "title": f"副本{i}", "background": "背景" * 60,
         "entry": "准入" * 40, "rules": ["规则一" * 30, "规则二" * 30],
         "routes": "通路" * 40, "settle": "结算" * 30, "cost": "代价" * 30,
         "chapter_from": i * 8 - 7, "chapter_to": i * 8}
        for i in range(1, 6)
    ],
}


# ---------------------------------------------------------------------------
# B1 / B2：合法性与上限
# ---------------------------------------------------------------------------


def test_small_bible_passes_through():
    small = {"synopsis": "短梗概", "conflicts": ["冲突"]}
    out = compact_bible(small)
    assert json.loads(out) == small


def test_oversize_output_is_valid_json():
    """核心回归：旧实现截断后 JSON 解析失败，新实现必须始终可解析。"""
    raw = json.dumps(BIBLE, ensure_ascii=False)
    assert len(raw) > 5000, "测试数据必须超上限，否则测不到截断路径"
    out = compact_bible(BIBLE, max_chars=5000)
    assert len(out) <= 5000
    json.loads(out)  # 不抛异常即通过


def test_old_truncation_would_break_json():
    """对照：证明旧写法确实会产出坏 JSON（防止有人改回去）。"""
    raw = json.dumps(BIBLE, ensure_ascii=False)[:5000]
    try:
        json.loads(raw)
        broken = False
    except ValueError:
        broken = True
    assert broken, "测试数据应能复现旧实现的截断损坏"


def test_input_is_not_mutated():
    """压缩必须深拷贝：原地裁剪会污染调用方的 plot_bible。"""
    before = json.dumps(BIBLE, ensure_ascii=False)
    compact_bible(BIBLE, max_chars=3000)
    assert json.dumps(BIBLE, ensure_ascii=False) == before


# ---------------------------------------------------------------------------
# B3：副本优先保留
# ---------------------------------------------------------------------------


def test_dungeons_survive_compaction():
    out = compact_bible(BIBLE, max_chars=5000)
    data = json.loads(out)
    dungeons = data.get("dungeons") or []
    assert len(dungeons) == 5, "5 个副本一个都不能丢"
    assert [d["seq"] for d in dungeons] == [1, 2, 3, 4, 5]
    # 章节区间必须完整——排纲靠它判断每章属于哪个副本
    assert dungeons[0]["chapter_from"] == 1
    assert dungeons[-1]["chapter_to"] == 40


def test_dungeon_fields_are_trimmed_not_dropped():
    out = compact_bible(BIBLE, max_chars=5000)
    data = json.loads(out)
    first = data["dungeons"][0]
    assert first.get("title") == "副本1"
    assert first.get("rules"), "规则不能整项丢，只能压短"


# ---------------------------------------------------------------------------
# B4：伏笔答案不进排纲提示
# ---------------------------------------------------------------------------


def test_foreshadow_truth_is_stripped():
    out = compact_bible(BIBLE)
    assert "真凶是陈砚的父亲" not in out
    assert "陆沉认识死者" not in out
    assert "虎口有疤" not in out


def test_foreshadow_name_and_tier_kept():
    out = compact_bible(BIBLE)
    data = json.loads(out)
    names = [f.get("name") for f in data.get("foreshadowing") or []]
    assert "第七页的空白" in names
    tiers = [f.get("tier") for f in data.get("foreshadowing") or []]
    assert "main" in tiers


# ---------------------------------------------------------------------------
# B5 / B6：边界
# ---------------------------------------------------------------------------


def test_non_dict_returns_empty():
    assert compact_bible(None) == ""
    assert compact_bible([]) == ""
    assert compact_bible("字符串") == ""


def test_empty_bible_returns_empty():
    assert compact_bible({}) == ""
    assert compact_bible({"synopsis": "", "conflicts": []}) == ""


def test_low_priority_dropped_before_dungeons():
    """极端超限：先丢 background/direction，副本与角色最后才丢。"""
    bible = dict(BIBLE)
    bible["background"] = "背景" * 500
    bible["direction"] = "走向" * 500
    out = compact_bible(bible, max_chars=3000)
    data = json.loads(out)
    assert "background" not in data
    assert "direction" not in data
    assert data.get("dungeons"), "副本必须还在"
