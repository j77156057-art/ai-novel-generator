# -*- coding: utf-8 -*-
"""全书剧情预算：用参考书的剧情密度，给目标书定「弧线/情绪峰/场景/母题」配额。

要解决的问题：模型自己规划 1000 章时，经常只写出约 100 章的剧情量——
同一个目标反复追查、每章都在原地打转，读者感知就是「剧情拖拉、水文」。
根因不是模型不会写，而是**没人告诉它 1000 章需要多少条弧线、多少个
情绪峰、多少个独立问题**。

做法：把参考书的故事底图压成可量化的密度标尺（不抄剧情）：

- 每章场景数 = scenes / chapters
- 每 100 章情绪峰数 = beats 里「情绪峰」/ chapters × 100
- 每弧章数：情绪峰按「异常大的间隔」聚类，一个峰群视为一条弧
- 每 N 章一个母题 = chapters / motifs（候选池最多按 15 个在用母题折算）

再用这些密度给目标章数算预算。参考书只提供「数量标尺」，剧情仍由模型
按本书设定原创。
"""
from __future__ import annotations

import logging
import statistics
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

#: 没有参考书时的保守默认值（取自 6 本长篇的实测中位数附近）。
DEFAULT_SCENES_PER_CHAPTER = 5.5
DEFAULT_PEAKS_PER_100 = 11.0
DEFAULT_CHAPTERS_PER_ARC = 52.0
DEFAULT_CHAPTERS_PER_MOTIF = 38.0

#: 参考书太短时密度失真（十几章的书情绪峰占比会高得离谱），不参与测量。
MIN_REFERENCE_CHAPTERS = 20
#: 单次统计最多取 3 本参考书，避免提示词与计算失控。
MAX_REFERENCES = 3
#: 弧线数量上下限：1000 章约 19 弧，3000 章也不会爆。
MAX_ARCS = 40
MAX_MOTIFS = 40
#: 每条弧默认拆成 5 个剧情单元（约 10 章一个）。
PLOT_UNITS_PER_ARC = 5
#: 密度指标的合理区间；参考书异常时夹到区间内，避免把噪声当标尺。
_CLAMPS = {
    "scenes_per_chapter": (2.5, 10.0),
    "peaks_per_100": (6.0, 20.0),
    "chapters_per_arc": (30.0, 90.0),
    "chapters_per_motif": (20.0, 80.0),
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _peak_chapters(payload: dict) -> list[int]:
    peaks: list[int] = []
    for row in payload.get("beats") or []:
        if not isinstance(row, dict) or row.get("beat") != "情绪峰":
            continue
        try:
            peaks.append(int(row.get("chapter_no")))
        except (TypeError, ValueError):
            continue
    return sorted(set(peaks))


def _cluster_count(peaks: list[int], *, min_gap: int = 15) -> int:
    """把情绪峰按「异常大的间隔」聚类；一个峰群视为一条弧。

    长篇情绪峰平均 5–8 章一个，真正换弧的信号是明显高于中位数的空档
    （实测约 3 倍中位数最稳）。固定用 10 章会把正常起伏误判成新弧，
    486 章的书会算出 14 条弧而不是 9 条。
    """
    if not peaks:
        return 0
    gaps = [
        current - previous
        for previous, current in zip(peaks, peaks[1:])
    ]
    if not gaps:
        return 1
    threshold = max(min_gap, round(statistics.median(gaps) * 3))
    return 1 + sum(1 for gap in gaps if gap >= threshold)


def measure_story_map(payload: dict | None) -> dict | None:
    """把一本参考书的故事底图压成密度指标；数据不足返回 None。"""
    if not isinstance(payload, dict):
        return None
    chapters = payload.get("chapters") or []
    total = len(chapters)
    if total < MIN_REFERENCE_CHAPTERS:
        return None
    scenes = payload.get("scenes") or []
    peaks = _peak_chapters(payload)
    motifs = payload.get("motifs") or []
    arcs = _cluster_count(peaks)
    if arcs < 2:
        # 情绪峰均匀分布时聚类只会得到 1 组，不能据此认定全书只有一条弧；
        # 退回「约 52 章一弧」的经验密度。
        arcs = max(1, round(total / DEFAULT_CHAPTERS_PER_ARC))
    scenes_per_chapter = len(scenes) / total
    peaks_per_100 = len(peaks) / total * 100
    chapters_per_arc = total / arcs
    # 底图里的 motifs 是「候选池」，最多存 40 条，不等于全书实际用量；
    # 按最多 15 个在用的母题折算，避免把候选池当成真实密度。
    used_motifs = min(len(motifs), 15)
    chapters_per_motif = (
        total / used_motifs if used_motifs else DEFAULT_CHAPTERS_PER_MOTIF
    )
    return {
        "novel_id": payload.get("novel_id"),
        "title": str(payload.get("title") or ""),
        "chapters": total,
        "arcs": arcs,
        "peaks": len(peaks),
        "scenes": len(scenes),
        "motifs": len(motifs),
        "scenes_per_chapter": round(
            _clamp(scenes_per_chapter, *_CLAMPS["scenes_per_chapter"]), 2),
        "peaks_per_100": round(
            _clamp(peaks_per_100, *_CLAMPS["peaks_per_100"]), 1),
        "chapters_per_arc": round(
            _clamp(chapters_per_arc, *_CLAMPS["chapters_per_arc"]), 1),
        "chapters_per_motif": round(
            _clamp(chapters_per_motif, *_CLAMPS["chapters_per_motif"]), 1),
    }


def _median(values: list[float], fallback: float) -> float:
    return round(statistics.median(values), 2) if values else fallback


def _library_metrics(db) -> list[dict]:
    """项目参考书没建底图时，用平台参考库里的长书做密度标尺。

    只取每本书最新一版底图，且只读统计值（场景/峰/弧/母题），不碰剧情。
    """
    from sqlalchemy import select

    from app.models import NovelStoryMap

    rows = None
    try:
        rows = db.scalars(
            select(NovelStoryMap).order_by(NovelStoryMap.version.desc())
        ).all()
    except Exception as exc:  # noqa: BLE001 - 旧库/测试桩没有底图表时退回默认
        logger.warning("读取参考库底图失败：%s", exc)
        return []
    metrics: list[dict] = []
    seen: set[int] = set()
    for row in rows:
        novel_id = int(row.novel_id or 0)
        if novel_id in seen:
            continue
        seen.add(novel_id)
        measured = measure_story_map(row.payload)
        if measured:
            metrics.append(measured)
        if len(metrics) >= MAX_REFERENCES:
            break
    return metrics


def build_story_budget(
    db,
    project,
    chapters: int,
    *,
    references: list[dict] | None = None,
) -> dict:
    """按目标章数算全书预算；参考书缺失时退回保守默认值。

    ``references`` 允许调用方直接传已测好的指标（测试/复用），否则按
    ``project.reference_novel_ids`` 现查故事底图；项目参考书没有底图时，
    再用平台参考库里已建图的长书做密度标尺。
    """
    target = max(1, int(chapters))
    measured = list(references or [])
    source = "reference" if measured else ""
    if not measured and db is not None:
        from app.style.story_map import load_story_map

        for novel_id in list(getattr(project, "reference_novel_ids", None) or [])[
            :MAX_REFERENCES
        ]:
            try:
                payload = load_story_map(db, int(novel_id))
            except Exception as exc:  # noqa: BLE001 - 底图是增强，不阻断预算
                logger.warning("读取参考书底图失败 novel_id=%s: %s", novel_id, exc)
                continue
            metrics = measure_story_map(payload)
            if metrics:
                measured.append(metrics)
        if measured:
            source = "reference"
    if not measured and db is not None:
        measured = _library_metrics(db)
        if measured:
            source = "library"
    if not measured:
        source = "default"

    scenes_per_chapter = _median(
        [item["scenes_per_chapter"] for item in measured],
        DEFAULT_SCENES_PER_CHAPTER,
    )
    peaks_per_100 = _median(
        [item["peaks_per_100"] for item in measured],
        DEFAULT_PEAKS_PER_100,
    )
    chapters_per_arc = _median(
        [item["chapters_per_arc"] for item in measured],
        DEFAULT_CHAPTERS_PER_ARC,
    )
    chapters_per_motif = _median(
        [item["chapters_per_motif"] for item in measured],
        DEFAULT_CHAPTERS_PER_MOTIF,
    )

    arcs = max(1, min(round(target / chapters_per_arc), MAX_ARCS))
    peaks = max(arcs, round(target * peaks_per_100 / 100))
    scenes = round(target * scenes_per_chapter)
    motifs = max(1, min(round(target / chapters_per_motif), MAX_MOTIFS))
    plot_units = arcs * PLOT_UNITS_PER_ARC
    chapters_per_arc_int = max(1, round(target / arcs))
    chapters_per_unit = max(1, round(chapters_per_arc_int / PLOT_UNITS_PER_ARC))
    return {
        "target_chapters": target,
        "arcs": arcs,
        "peaks": peaks,
        "scenes": scenes,
        "motifs": motifs,
        "plot_units": plot_units,
        "chapters_per_arc": chapters_per_arc_int,
        "chapters_per_unit": chapters_per_unit,
        "metrics": {
            "scenes_per_chapter": scenes_per_chapter,
            "peaks_per_100": peaks_per_100,
            "chapters_per_arc": chapters_per_arc,
            "chapters_per_motif": chapters_per_motif,
        },
        "source": source,
        "references": measured,
        "built_at": datetime.now(timezone.utc).isoformat(),
    }


def render_budget_block(budget: dict | None, *, max_chars: int = 700) -> str:
    """把预算渲染成提示块：只给数量标尺，不给参考书剧情。"""
    if not isinstance(budget, dict) or not budget.get("target_chapters"):
        return ""
    lines = [
        "【全书剧情预算（按参考书密度折算，只做数量标尺，不抄剧情）】",
        "目标 {target} 章：约 {arcs} 条弧线、{peaks} 个情绪峰、"
        "{scenes} 个场景、{motifs} 个母题、{units} 个剧情单元。".format(
            target=budget["target_chapters"],
            arcs=budget["arcs"],
            peaks=budget["peaks"],
            scenes=budget["scenes"],
            motifs=budget["motifs"],
            units=budget.get("plot_units") or 0,
        ),
        "每条弧约 {arc} 章、{units} 个剧情单元（每单元约 {unit} 章）；"
        "每 100 章至少 {peaks} 个情绪峰。".format(
            arc=budget.get("chapters_per_arc") or 0,
            units=PLOT_UNITS_PER_ARC,
            unit=budget.get("chapters_per_unit") or 0,
            peaks=(budget.get("metrics") or {}).get("peaks_per_100") or 0,
        ),
        "硬要求：每个剧情单元必须解决一个独立问题并给出结果；"
        "不得把同一目标拆到多个单元反复拖延。",
    ]
    if budget.get("source") in ("reference", "library") and budget.get("references"):
        names = "、".join(
            str(item.get("title") or f"novel:{item.get('novel_id')}")
            for item in budget["references"][:MAX_REFERENCES]
        )
        label = "参考书" if budget.get("source") == "reference" else "平台参考库"
        lines.append(f"密度{label}：{names}（只借节奏，不搬情节）。")
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[:max_chars].rstrip() + "…"
