# -*- coding: utf-8 -*-
"""故事容量审计：目标章数是否超过题材/计划真正能承载的量。

平台原来的预算只按参考书密度分配弧线、峰位和场景，默认「目标多少章就
一定能写多少章」。但有些前提只有一个核心冲突，20 条弧只是把同一冲突
换皮；这时 1000 章会写成 100 章的量，读者看到的就是「剧情拖拉、水文」。

本模块用确定性规则估算可承载章数：

1. 把每条弧的目标/阻碍/转折/回报归类到「冲突引擎」；
2. 统计不同引擎数量、最大引擎占比、一句话主线覆盖了几条弧；
3. 每类引擎按 40–80 章估算承载区间；
4. 目标超过上限 1.3 倍判为 over，给出缩章或补引擎的建议。

它不替代人工判断，但能在生成 1000 章之前明确提示：
「这个材料只够 300–400 章，剩下的会变成重复指标」。
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Any

#: 冲突引擎关键词。一个引擎代表一种可重复但彼此不同的冲突来源。
ENGINE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "case": (
        "送行单", "订单", "客户", "遗愿", "外卖", "跑单", "接单", "单子",
    ),
    "relationship": (
        "林甜甜", "周大勇", "李想", "赵小满", "老赵", "老钱", "顾长生",
        "老葛", "信任", "背叛", "答应", "拒绝", "感情", "父女", "妻子",
        "女儿", "人情",
    ),
    "mystery": (
        "秘密", "真相", "地图", "线索", "身份", "录音", "夹层", "幕后",
        "查清",
    ),
    "survival": (
        "倒计时", "替死", "归零", "死期", "活下去", "救命", "手术",
        "救人",
    ),
    "faction": (
        "灰伞", "转嫁", "组织", "总部", "反扑", "余党", "复活", "首领",
        "阵营",
    ),
    "institution": (
        "墙", "守店", "规矩", "底账", "考核", "试炼", "送行", "权限",
        "招牌", "杯额", "划名",
    ),
    "growth": (
        "持伞", "守店人", "能力", "升级", "候选", "转正", "接伞", "认主",
        "三年", "师父", "徒弟", "出师", "收徒", "传承", "教他",
    ),
    "community": (
        "跑单群", "分店", "网络", "学生", "外卖员", "站点", "群",
    ),
    "city": (
        "跨城", "另一座城", "分墙", "异地", "城市墙", "区域墙",
        "邻市", "出城", "外城", "跨城墙", "何守义",
    ),
    "politics": (
        "议会", "区域经理", "投票", "任命", "派系", "权力斗争",
        "守店人大会", "周培文",
    ),
    "rival": (
        "同行", "抢单", "竞争", "对手", "行业联盟", "其他持伞人",
        "骨伞", "倒戈",
    ),
    "family": (
        "家庭", "亲情", "父子", "母女", "家人", "学费",
    ),
    "romance": (
        "喜欢", "表白", "约会", "在一起", "恋人", "感情线", "心动",
        "在意", "舍不得", "别走", "我在", "怕失去", "握住", "抱住",
        "心跳", "脸红", "等你",
    ),
    "media": (
        "差评", "舆论", "网红", "直播", "采访", "名声",
    ),
    "past": (
        "前任", "第一任", "老太太", "旧档", "十年前", "历史", "起源",
    ),
    "identity": (
        "转世", "记忆", "身份", "谁是谁", "复活", "双核", "人格",
    ),
}
ENGINE_LABELS = {
    "case": "送行单/案件",
    "relationship": "人物关系",
    "mystery": "秘密/真相",
    "survival": "倒计时/保命",
    "faction": "灰伞人/阵营",
    "institution": "墙/守店/底账",
    "growth": "持伞/守店人成长",
    "community": "跑单群/分店网络",
    "city": "跨城/异地墙",
    "politics": "墙内权力/议会",
    "rival": "同行持伞人竞争",
    "family": "家庭/亲情",
    "romance": "感情线",
    "media": "舆论/招牌/差评",
    "past": "墙的历史/前任",
    "identity": "转世/身份/记忆",
    "other": "未归类",
}
#: 同分时优先更具体的引擎（越靠前越具体）。
ENGINE_PRIORITY = (
    "case", "romance", "family", "identity", "rival", "politics",
    "city", "media", "past", "mystery", "survival", "faction",
    "institution", "growth", "community", "relationship", "other",
)
#: 感情线的双人判定：陈默和林甜甜同时在场 + 一个情绪动作，才算感情戏。
ROMANCE_PAIR_BEATS = (
    "喜欢", "表白", "在一起", "心动", "脸红", "心跳", "舍不得",
    "别走", "我在", "等你", "怕失去", "握住", "抱住", "担心", "护",
    "陪", "主动", "一起",
)
#: 章纲覆盖门禁用的关键词：比计划分类更宽一点，避免“写了但没命中”误杀。
ENGINE_COVERAGE_KEYWORDS: dict[str, tuple[str, ...]] = {
    **ENGINE_KEYWORDS,
    "romance": tuple(dict.fromkeys(
        ENGINE_KEYWORDS["romance"] + ROMANCE_PAIR_BEATS)),
    "growth": ENGINE_KEYWORDS["growth"] + ("教", "学", "带", "练"),
    "rival": ENGINE_KEYWORDS["rival"] + ("联盟", "规矩"),
}


def chapter_matches_engine(summary: str, engine: str) -> bool:
    """判断一章 summary 是否真的交付了主引擎。"""
    text = str(summary or "")
    if engine == "romance":
        if "陈默" in text and "林甜甜" in text:
            if any(beat in text for beat in ROMANCE_PAIR_BEATS):
                return True
    keywords = ENGINE_COVERAGE_KEYWORDS.get(engine) or ()
    return any(keyword in text for keyword in keywords)
#: 一类冲突引擎大致能承载的章数区间。
MIN_CHAPTERS_PER_ENGINE = 40
MAX_CHAPTERS_PER_ENGINE = 80
#: 超过上限这个倍数就判为「明显超载」。
OVER_RATIO = 1.3
#: 目标超过上限这个倍数时硬拦截，避免把 100 章的材料写成 1000 章。
HARD_BLOCK_RATIO = 2.0
#: 少于这个章数不做硬拦截，短篇允许一定冗余。
MIN_GATE_CHAPTERS = 500


def _arc_text(arc: dict) -> str:
    return " ".join(
        str(arc.get(key) or "")
        for key in ("title", "goal", "obstacle", "turn", "payoff")
    )


def classify_engine(text: str) -> tuple[str, dict[str, int]]:
    """返回主引擎与各引擎命中数；同分按具体度优先。"""
    scores: dict[str, int] = {}
    for engine, keywords in ENGINE_KEYWORDS.items():
        hits = sum(1 for keyword in keywords if keyword in text)
        if hits:
            scores[engine] = hits
    if not scores:
        return "other", {}
    primary = max(
        scores,
        key=lambda engine: (
            scores[engine],
            -ENGINE_PRIORITY.index(engine),
        ),
    )
    return primary, scores


def _logline_arcs(logline: str, arcs: list[dict]) -> list[int]:
    """一句话主线里的核心词覆盖了哪些弧。"""
    keywords = [
        keyword
        for keyword in ("倒计时", "替死", "七天", "死期", "救", "归零")
        if keyword in logline
    ]
    if not keywords:
        return []
    return [
        index
        for index, arc in enumerate(arcs, start=1)
        if any(keyword in _arc_text(arc) for keyword in keywords)
    ]


def audit_story_capacity(
    plan: dict | None,
    target_chapters: int,
    *,
    min_chapters_per_engine: int = MIN_CHAPTERS_PER_ENGINE,
    max_chapters_per_engine: int = MAX_CHAPTERS_PER_ENGINE,
) -> dict:
    """估算计划能承载的章数；返回报告，不修改计划。"""
    target = max(1, int(target_chapters))
    arcs = [
        arc for arc in (plan or {}).get("arcs") or []
        if isinstance(arc, dict)
    ]
    if not arcs:
        return {
            "level": "unknown",
            "target_chapters": target,
            "arcs": 0,
            "distinct_engines": 0,
            "capacity_low": 0,
            "capacity_high": 0,
            "recommended_chapters": 0,
            "risks": ["没有弧线计划，无法估算容量"],
            "suggestions": [],
            "arc_rows": [],
        }

    rows: list[dict] = []
    counts: Counter[str] = Counter()
    mismatches: list[str] = []
    for index, arc in enumerate(arcs, start=1):
        primary, scores = classify_engine(_arc_text(arc))
        declared = str(arc.get("engine") or "").strip()
        if declared in ENGINE_LABELS and declared != "other":
            if not scores.get(declared):
                mismatches.append(
                    f"第{index}弧声明引擎「{ENGINE_LABELS[declared]}」"
                    "但正文没有对应关键词"
                )
            primary = declared
            scores = {**scores, declared: max(1, scores.get(declared, 0))}
        counts[primary] += 1
        rows.append({
            "arc": index,
            "range": [arc.get("start"), arc.get("end")],
            "title": arc.get("title") or "",
            "engine": primary,
            "engine_label": ENGINE_LABELS.get(primary, primary),
            "scores": scores,
        })

    distinct = len([engine for engine in counts if engine != "other"])
    dominant, dominant_count = counts.most_common(1)[0]
    capacity_low = max(1, distinct) * int(min_chapters_per_engine)
    capacity_high = max(1, distinct) * int(max_chapters_per_engine)
    recommended = max(100, int(round(capacity_high / 50.0) * 50))
    over_ratio = target / capacity_high if capacity_high else 99.0
    if target <= capacity_high:
        level = "ok"
    elif over_ratio <= OVER_RATIO:
        level = "tight"
    else:
        level = "over"
    needed_engines = max(
        0,
        math.ceil(target / max_chapters_per_engine) - distinct,
    )

    risks: list[str] = []
    if level == "over":
        risks.append(
            f"目标 {target} 章超过可承载上限 {capacity_high} 章"
            f"（{over_ratio:.1f} 倍）"
        )
    if len(arcs) and dominant_count / len(arcs) >= 0.35:
        risks.append(
            f"「{ENGINE_LABELS.get(dominant, dominant)}」占 "
            f"{dominant_count}/{len(arcs)} 弧，单一引擎过重"
        )
    if distinct <= 5 and target >= 500:
        risks.append(
            f"只有 {distinct} 类冲突引擎，长篇需要更多独立冲突源"
        )
    other = counts.get("other", 0)
    if other:
        risks.append(f"{other} 条弧无法归类，可能缺少明确冲突")
    risks.extend(mismatches[:6])

    logline = str((plan or {}).get("logline") or "")
    logline_arcs = _logline_arcs(logline, arcs)
    if logline_arcs and logline_arcs == [1]:
        risks.append(
            "一句话主线只覆盖第 1 弧：它是前提型 logline，"
            "不是系列型 logline，后续弧需要新的读者承诺"
        )

    suggestions: list[str] = []
    if level == "over":
        suggestions.append(
            f"把篇幅缩到约 {recommended} 章；或补 {needed_engines} 类新引擎"
            "（新阵营/新城市/新主角视角/新案件类型/新关系线）"
        )
    if len(arcs) and dominant_count / len(arcs) >= 0.35:
        suggestions.append(
            f"拆开「{ENGINE_LABELS.get(dominant, dominant)}」弧："
            "至少一半改成其他引擎，或把重复弧合并"
        )
    if logline_arcs and logline_arcs == [1]:
        suggestions.append(
            "把一句话主线改写成系列承诺：写清「每送走一个人/每揭开一条规则」"
            "的可重复单元，而不是只写七天保命"
        )
    suggestions.append(
        f"每类引擎建议 {min_chapters_per_engine}–{max_chapters_per_engine} 章；"
        "超过上限就需要新的冲突源，而不是继续加指标"
    )

    return {
        "level": level,
        "target_chapters": target,
        "arcs": len(arcs),
        "distinct_engines": distinct,
        "engine_counts": dict(counts),
        "dominant_engine": dominant,
        "dominant_label": ENGINE_LABELS.get(dominant, dominant),
        "dominant_share": round(dominant_count / len(arcs), 2),
        "capacity_low": capacity_low,
        "capacity_high": capacity_high,
        "recommended_chapters": recommended,
        "needed_engines": needed_engines,
        "logline_arcs": logline_arcs,
        "risks": risks,
        "suggestions": suggestions,
        "arc_rows": rows,
    }


def should_block_capacity(
    report: dict | None,
    target_chapters: int | None = None,
) -> bool:
    """明显超载（目标 ≥ 上限 2 倍）时是否硬拦截。"""
    if not isinstance(report, dict):
        return False
    try:
        target = int(target_chapters or report.get("target_chapters") or 0)
        high = int(report.get("capacity_high") or 0)
    except (TypeError, ValueError):
        return False
    if target < MIN_GATE_CHAPTERS or high <= 0:
        return False
    return (
        report.get("level") == "over"
        and target / high >= HARD_BLOCK_RATIO
    )
