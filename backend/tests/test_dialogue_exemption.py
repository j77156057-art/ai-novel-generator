"""对白豁免（2026-11-29）：不靠对白推进的题材不再被对白两条硬指标卡住。

## 被钉住的行为

  E1  题材关键词能识别「对白不是主要载体」（荒野求生/硬科幻/纯心理）。
  E2  对白密集的题材（言情/悬疑/都市）**不**豁免——漏豁免只是多一次改写，
      误豁免会让对白密集的题材失去约束。
  E3  豁免只动两项：去掉「对白字占比」下限、放宽「极短纯对白段占比」上限；
      段数、字数等与对白无关的结构指标照旧生效。
  E4  豁免后，无对白正文能通过闸门（常规判罚带下会被判不合格）。
  E5  提示块在豁免时不再写对白硬指标，也不写「对白校准」整块。
  E6  常规题材的提示块与判罚带逐字节不变。
"""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app.generation.engine import _dialogue_optional, _relax_dialogue_limits  # noqa: E402
from app.generation.prompts import _gate_block  # noqa: E402
from app.style.consistency import (  # noqa: E402
    CHAPTER_GATE_LIMITS,
    GEN_GATE_LIMITS,
    generation_gate,
    set_dialogue_optional,
    set_gate_limits,
)
from app.wizard_story import dialogue_is_optional  # noqa: E402


def _project(genre: str, premise: str = "", title: str = "测试") -> SimpleNamespace:
    return SimpleNamespace(genre=genre, premise=premise, title=title)


def _build(lines: list[str], target: int = 4000) -> str:
    out: list[str] = []
    n = 0
    while n < target:
        for line in lines:
            out.append(line)
            n += len(line)
    return "\n".join(out)


#: 有对白下限的判罚带（有参考书时的形态）。
WITH_FLOOR = {
    "极短纯对白段占比": {"max": 0.0},
    "段数": {"min": 70.0},
    "对白字占比": {"min": 0.065},
}

#: 叙述为主、只有零星对白的正文。
WILDERNESS = [
    "风从岩缝里灌进来，像有人在耳边吹气。他把外套裹紧，数了数剩下的火柴。",
    "三根。昨天还是五根。他记得自己没点过火，但火柴确实少了。",
    "“有人吗？”他朝洞口喊了一声，声音被风撕碎。",
    "雪停了，天边泛出一点灰白。他站起来，膝盖发出一声脆响。",
    "远处那片林子看起来比昨天近了一些，也可能只是光线的问题。",
    "他决定往东走，因为西边的坡太陡，而南边有他昨天留下的脚印。",
]


# ---------------------------------------------------------------------------
# E1 / E2：识别
# ---------------------------------------------------------------------------


def test_low_dialogue_genres_are_optional():
    for genre in ("荒野求生", "硬科幻", "纯心理", "散文", "诗歌", "动物视角"):
        assert dialogue_is_optional(genre), f"{genre} 应判为对白可选"


def test_dialogue_heavy_genres_are_not_optional():
    """对白密集的题材不能豁免——误豁免会让它们失去对白约束。"""
    for genre in ("言情", "悬疑", "都市", "无限流", "职场", "校园", "心理悬疑"):
        assert not dialogue_is_optional(genre), f"{genre} 不应豁免"


def test_unknown_genre_is_not_optional():
    """认不出就不豁免（漏豁免只是多一次改写，误豁免会失去约束）。"""
    assert not dialogue_is_optional("完全没听过的流派XYZ")
    assert not dialogue_is_optional("")


def test_engine_reads_genre_premise_title():
    assert _dialogue_optional(_project("荒野求生"))
    assert _dialogue_optional(_project("未指定", premise="一个人在孤岛上求生"))
    assert not _dialogue_optional(_project("都市"))


# ---------------------------------------------------------------------------
# E3：只动两项
# ---------------------------------------------------------------------------


def test_relax_only_touches_dialogue_limits():
    relaxed = _relax_dialogue_limits(WITH_FLOOR, ultra_ratio=0.2)
    assert "对白字占比" not in relaxed, "对白下限应被整项移除"
    assert relaxed["极短纯对白段占比"]["max"] == 0.2
    # 与对白无关的结构指标原样保留
    assert relaxed["段数"] == {"min": 70.0}


def test_relax_keeps_wider_ultra_limit():
    """参考书自己就更宽松时不往下压。"""
    relaxed = _relax_dialogue_limits(
        {"极短纯对白段占比": {"max": 0.35}}, ultra_ratio=0.2
    )
    assert relaxed["极短纯对白段占比"]["max"] == 0.35


def test_relax_none_returns_none():
    """没有判罚带时不臆造一个。"""
    assert _relax_dialogue_limits(None, ultra_ratio=0.2) is None


# ---------------------------------------------------------------------------
# E4：豁免后能通过闸门
# ---------------------------------------------------------------------------


def test_exempt_text_passes_gate():
    text = _build(WILDERNESS)
    before = generation_gate(text, max_chars=4000, gate_limits=WITH_FLOOR)
    assert not before["passed"], "常规判罚带下应因对白下限判不合格"
    assert "对白字占比" in [v["metric"] for v in before["violations"]]

    relaxed = _relax_dialogue_limits(WITH_FLOOR, ultra_ratio=0.2)
    after = generation_gate(text, max_chars=4000, gate_limits=relaxed)
    assert after["passed"], f"豁免后应通过，实际违规：{after['violations']}"


# ---------------------------------------------------------------------------
# E5 / E6：提示块
# ---------------------------------------------------------------------------


def test_gate_block_drops_dialogue_rules_when_exempt():
    set_gate_limits(judge=CHAPTER_GATE_LIMITS, full=GEN_GATE_LIMITS)
    set_dialogue_optional(True)
    try:
        block = _gate_block()
    finally:
        set_dialogue_optional(False)
    assert "对白字占比 ≥" not in block
    assert "对白校准" not in block
    assert "不设要求" in block


def test_gate_block_unchanged_for_normal_genre():
    set_gate_limits(judge=CHAPTER_GATE_LIMITS, full=GEN_GATE_LIMITS)
    set_dialogue_optional(False)
    block = _gate_block()
    assert "对白字占比 ≥" in block
    assert "对白校准" in block
