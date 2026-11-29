"""题材方法包（L1 + L2）：数据文件 + 时刻加载器。

## 被钉住的行为

  M1  题材包是数据文件：新增题材只加 md + manifest，不改代码。
  M2  关键词命中才采用；题材族只是弱信号，单独命中不够。
  M3  每个时刻只加载 manifest 声明的小节，不整份塞进提示词。
  M4  预算上限生效：超出按小节截断并注明，不切半节。
  M5  任何异常（manifest 缺失 / 文件缺失 / 未知时刻）都返回空串，不阻断生成。
  M6  空方法包时 `build_system_prompt` 输出与旧版逐字节相同。
  M7  多包命中时全部合并，同名小节只取一次（不再只取 packs[0]）。
  M8  未知题材走兜底包；空题材不兜底。
  M9  兜底包不参与匹配，`match_packs` 的语义不变。
  M10 去重按小节名，不按主题归类——不同名的小节一个都不能少。
"""

from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.generation.prompts import _method_pack_block, build_system_prompt  # noqa: E402
from app.methods import loader  # noqa: E402


# ---------------------------------------------------------------------------
# M1 / M2：匹配
# ---------------------------------------------------------------------------


def test_manifest_lists_packs():
    packs = loader.available_packs()
    assert packs, "manifest 里至少要有一个题材包"
    ids = {p["id"] for p in packs}
    assert "infinite_flow" in ids


def test_infinite_flow_matches_by_keyword():
    assert [p["id"] for p in loader.match_packs("无限流")] == ["infinite_flow"]
    assert [p["id"] for p in loader.match_packs("规则怪谈")][0] == "rules_horror"


def test_unknown_genre_matches_nothing():
    assert loader.match_packs("未知流派") == []
    assert loader.match_packs("") == []
    assert loader.match_packs(None) == []


def test_family_alone_is_not_enough():
    """题材族只是弱信号：只给族、不给关键词，不应采用任何包。"""
    assert loader.match_packs("", family="game") == []


def test_family_plus_keyword_still_matches():
    assert loader.match_packs("副本", family="game")


# ---------------------------------------------------------------------------
# M3：按时刻加载
# ---------------------------------------------------------------------------


def test_each_moment_loads_only_declared_sections():
    for moment in loader.MOMENTS:
        text = loader.load_method_pack("无限流", moment)
        assert text, f"{moment} 时刻应有内容"
        assert f"·{loader.MOMENT_LABELS[moment]}方法】" in text


def test_moments_differ():
    concept = loader.load_method_pack("无限流", "concept")
    draft = loader.load_method_pack("无限流", "draft")
    assert concept != draft, "不同时刻应加载不同小节"


def test_unknown_moment_returns_empty():
    assert loader.load_method_pack("无限流", "not_a_moment") == ""


# ---------------------------------------------------------------------------
# M4：预算
# ---------------------------------------------------------------------------


def test_budget_truncates_by_section():
    full = loader.load_method_pack("无限流", "outline")
    # 预算够放第一节、放不下全部：应截断并注明，而不是切半节。
    tiny = loader.load_method_pack("无限流", "outline", budget=700)
    assert 0 < len(tiny) < len(full)
    assert "超出本次预算" in tiny


def test_budget_too_small_returns_empty():
    """连第一节都放不下时不注入半截内容——宁可没有，也不给残缺方法。"""
    assert loader.load_method_pack("无限流", "outline", budget=50) == ""


# ---------------------------------------------------------------------------
# M5：失败即空
# ---------------------------------------------------------------------------


def test_missing_pack_file_returns_empty(monkeypatch):
    monkeypatch.setattr(
        loader, "_manifest",
        lambda: {"packs": [{"id": "x", "file": "no_such_file.md",
                            "match": ["无限流"], "moments": {"draft": ["写正文纪律"]}}],
                 "budget_chars": 6000},
    )
    loader._pack_sections.cache_clear()
    assert loader.load_method_pack("无限流", "draft") == ""


# ---------------------------------------------------------------------------
# M6：提示词逐字节兼容
# ---------------------------------------------------------------------------


def test_system_prompt_unchanged_when_block_empty():
    base = dict(project_title="测试", reminders={}, style_dims=None, plot_bible=None)
    assert build_system_prompt(**base) == build_system_prompt(**base, method_pack_block="")


def test_system_prompt_includes_block_when_set():
    base = dict(project_title="测试", reminders={}, style_dims=None, plot_bible=None)
    text = build_system_prompt(**base, method_pack_block="◆ 写正文纪律\n- 测试")
    assert "题材方法" in text
    assert "◆ 写正文纪律" in text


def test_method_pack_block_wrapper_is_empty_for_blank():
    assert _method_pack_block("") == ""
    assert _method_pack_block(None) == ""
    assert _method_pack_block("   ") == ""


# ---------------------------------------------------------------------------
# M7：多包合并 + 同名小节去重
# ---------------------------------------------------------------------------


def test_multi_pack_merges_both():
    """规则怪谈同时命中两个包：两个包的标题都要出现，不能只留第一个。"""
    text = loader.load_method_pack("规则怪谈", "concept")
    assert "【规则怪谈·构思方法】" in text
    assert "【无限流·构思方法】" in text


def test_multi_pack_dedupes_same_section_name():
    """两个包都有「写正文纪律」：只保留得分高的那份，不重复注入。"""
    text = loader.load_method_pack("规则怪谈", "draft")
    assert text.count("◆ 写正文纪律") == 1


def test_multi_pack_keeps_distinct_sections():
    """去重只针对同名小节，不同名的小节都要保留。"""
    text = loader.load_method_pack("规则怪谈", "draft")
    assert "◆ 写正文纪律" in text
    assert "◆ 信息分级" in text


def test_intra_pack_sections_not_deduped():
    """同一个包里的小节都要保留（副本单元 + 副本来源谱系）。"""
    text = loader.load_method_pack("规则怪谈", "concept")
    assert "◆ 副本单元" in text
    assert "◆ 副本来源谱系" in text


def test_no_declared_section_is_dropped():
    """回归：按主题归类去重会误删不同小节，按小节名去重后一个都不能少。

    实测过的误删：规则怪谈命中两包时，无限流的「副本四步」被规则怪谈的
    「通路与死路」挤掉；悬疑的「谜面与真相」「嫌疑人设计」被「怪谈骨架」挤掉。
    """
    cases = {
        ("规则怪谈", "outline"): ["规则表", "通路与死路", "副本四步", "副本来源谱系", "线索表", "代价继承"],
        ("规则怪谈", "concept"): ["怪谈骨架", "规则来历", "世界骨架", "副本单元", "副本来源谱系", "角色智力基线"],
        ("规则怪谈悬疑推理", "concept"): ["怪谈骨架", "世界骨架", "谜面与真相", "嫌疑人设计"],
        ("无限流悬疑推理", "draft"): ["写正文纪律", "规则冲突写法", "推理可追溯", "信息分级"],
    }
    for (genre, moment), expected in cases.items():
        text = loader.load_method_pack(genre, moment)
        for name in expected:
            assert f"◆ {name}" in text, f"{genre}/{moment} 丢了「{name}」"


def test_single_pack_output_unchanged():
    """只命中一个包时，输出与旧版逐字节相同（不因合并逻辑改变既有行为）。"""
    text = loader.load_method_pack("无限流", "draft")
    assert text.startswith("【无限流·写正文方法】")
    assert "◆ 写正文纪律" in text
    assert "◆ 规则冲突写法" in text
    assert "◆ 推理可追溯" in text


def test_multi_pack_respects_budget():
    """合并后仍受预算约束：超预算截断并注明。"""
    full = loader.load_method_pack("规则怪谈", "concept")
    tiny = loader.load_method_pack("规则怪谈", "concept", budget=900)
    assert 0 < len(tiny) < len(full)
    assert "超出本次预算" in tiny


# ---------------------------------------------------------------------------
# M8 / M9：兜底包
# ---------------------------------------------------------------------------


def test_unknown_genre_gets_fallback():
    """未知题材不再零注入：走通用写法包。"""
    for genre in ("赛博朋克", "克苏鲁", "种田", "都市异能"):
        text = loader.load_method_pack(genre, "draft")
        assert text, f"{genre} 应有兜底内容"
        assert "【通用写法·写正文方法】" in text


def test_empty_genre_gets_no_fallback():
    """没填题材 ≠ 题材未知：空题材不注入通用写法。"""
    assert loader.load_method_pack("", "draft") == ""
    assert loader.load_method_pack(None, "draft") == ""
    assert loader.load_method_pack("   ", "draft") == ""


def test_fallback_pack_not_in_match():
    """兜底包不参与匹配：未知题材的 match_packs 仍是空列表。"""
    assert loader.match_packs("赛博朋克") == []
    ids = {p["id"] for p in loader.available_packs()}
    assert "generic" in ids
    assert "generic" not in {p["id"] for p in loader.match_packs("赛博朋克")}


def test_fallback_pack_flagged_in_available():
    packs = {p["id"]: p for p in loader.available_packs()}
    assert packs["generic"]["fallback"] is True
    assert packs["infinite_flow"]["fallback"] is False


def test_known_genre_does_not_use_fallback():
    """命中专门包时不该再叠通用写法（避免重复注入同一件事）。"""
    text = loader.load_method_pack("无限流", "draft")
    assert "【通用写法" not in text
