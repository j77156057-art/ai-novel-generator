"""题材方法包（L1 + L2）：数据文件 + 时刻加载器。

## 被钉住的行为

  M1  题材包是数据文件：新增题材只加 md + manifest，不改代码。
  M2  关键词命中才采用；题材族只是弱信号，单独命中不够。
  M3  每个时刻只加载 manifest 声明的小节，不整份塞进提示词。
  M4  预算上限生效：超出按小节截断并注明，不切半节。
  M5  任何异常（manifest 缺失 / 文件缺失 / 未知时刻）都返回空串，不阻断生成。
  M6  空方法包时 `build_system_prompt` 输出与旧版逐字节相同。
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
