# -*- coding: utf-8 -*-
"""新蒸馏引擎项目的确定性 style guardrails。

旧 `style_narrative` 除了规则外，还提供「文笔量化审计 / 语感合同 / 笑点基线」。
新 `corpus_pipeline` 引擎不产这些字段；本模块用**纯确定性统计**（不调 LLM）
从参考书章节现算新引擎缺失的少量锚点，供生成提示做轻量校准：

- 笑点密度 / 叙述承载占比 / 纯对白段占比（stylometry.humor_profile）
- 短句（≤5 字）占比、情绪直陈/感叹/问号/省略号密度（stylometry.features）

不复制旧 prose_contract 的硬配额（R28 证明那会把句长/对白拉偏）；这里只描述
参考书实测，并明确“不是硬配额”。新引擎项目才注入；旧 style_narrative 项目
继续走旧档案，不重复。
"""
from __future__ import annotations

import math
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import NovelChunk, RawNovel
from app.style import stylometry

GUARDRAIL_VERSION = 1
#: 最多取多少章做确定性统计；300 章约 1.6M 字、几十毫秒级，足够稳定。
MAX_CHAPTERS = 300

_CACHE: dict[tuple, dict] = {}


def _load_chapters(db: Session, ids: list[int]) -> list[tuple[int, int, str]]:
    # 只取章号索引（允许的聚合/索引形状），再从每本已抽样的章号读文本——避免
    # 无界 `SELECT text` 整本读；重生成路径有“禁止整本加载语料”的 SQL 门禁。
    pairs = db.execute(
        select(NovelChunk.novel_id, NovelChunk.chapter_no)
        .where(NovelChunk.novel_id.in_(ids), NovelChunk.chapter_no.isnot(None))
        .distinct()
        .order_by(NovelChunk.novel_id, NovelChunk.chapter_no)
    ).all()
    keys = sorted({(int(nid), int(cno)) for nid, cno in pairs})
    if len(keys) > MAX_CHAPTERS:
        step = len(keys) / MAX_CHAPTERS
        keys = [keys[int(i * step)] for i in range(MAX_CHAPTERS)]
    picked: dict[int, list[int]] = {}
    for nid, cno in keys:
        picked.setdefault(nid, []).append(cno)
    chapters: list[tuple[int, int, str]] = []
    for nid in sorted(picked):
        rows = db.execute(
            select(NovelChunk.chapter_no, NovelChunk.text)
            .where(
                NovelChunk.novel_id == nid,
                NovelChunk.chapter_no.in_(picked[nid]),
            )
            .order_by(NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.id)
        ).all()
        parts: dict[int, list[str]] = {}
        for cno, text in rows:
            parts.setdefault(int(cno), []).append(text or "")
        for cno in picked[nid]:
            chapters.append((nid, cno, "\n".join(parts.get(cno, [])).strip()))
    return chapters


def _cache_key(db: Session, ids: list[int]) -> tuple:
    hashes: list[str] = []
    for nid in ids:
        novel = db.get(RawNovel, int(nid))
        hashes.append(str(getattr(novel, "content_hash", "") or ""))
    count = int(db.scalar(
        select(func.count(NovelChunk.id)).where(NovelChunk.novel_id.in_(ids))
    ) or 0)
    return (tuple(ids), tuple(hashes), count)


def collect_guardrail_metrics(db: Session, project) -> dict[str, Any]:
    """从项目参考书确定性计算缺失的写作基线（有缓存，不调 LLM）。"""
    ids = [int(i) for i in (getattr(project, "reference_novel_ids", None) or [])]
    if not ids:
        return {}
    key = _cache_key(db, ids)
    cached = _CACHE.get(key)
    if cached is not None:
        return dict(cached)

    chapters = _load_chapters(db, ids)
    if not chapters:
        return {}

    total_chars = 0
    total_humor = 0.0
    total_narr_humor = 0.0
    pure_dialogue_parts: list[float] = []
    short5: list[float] = []
    density_sums = {
        "emotion_per_k": 0.0, "exclaim_per_k": 0.0,
        "question_per_k": 0.0, "ellipsis_per_k": 0.0,
    }
    density_map = {
        "emotion_per_k": "情绪直陈密度",
        "exclaim_per_k": "感叹号密度",
        "question_per_k": "问号密度",
        "ellipsis_per_k": "省略号密度",
    }
    used = 0
    for _nid, _cno, text in chapters:
        if len(text) < 300:
            continue
        chars = len(re.sub(r"\s+", "", text)) or len(text)
        hp = stylometry.humor_profile(text)
        feat = stylometry.features(text, unit_chars=0)
        lens = stylometry.sentence_lens(text)
        total_chars += chars
        total_humor += float(hp.get("笑点密度千字") or 0.0) * chars / 1000.0
        total_narr_humor += float(hp.get("叙述笑点密度千字") or 0.0) * chars / 1000.0
        pure_dialogue_parts.append(float(hp.get("纯对白段占比") or 0.0))
        if lens:
            short5.append(sum(1 for x in lens if x <= 5) / len(lens))
        for out_name, feat_name in density_map.items():
            density_sums[out_name] += float(feat.get(feat_name) or 0.0) * chars / 1000.0
        used += 1
    if not used or total_chars <= 0:
        return {}
    result = {
        "version": GUARDRAIL_VERSION,
        "source_ids": ids,
        "n_chapters": used,
        "metrics": {
            "humor_per_k": round(total_humor * 1000.0 / total_chars, 2),
            "narrative_humor_share": round(total_narr_humor / total_humor, 3) if total_humor else 0.0,
            "pure_dialogue_ratio": round(
                sum(pure_dialogue_parts) / len(pure_dialogue_parts), 3
            ) if pure_dialogue_parts else 0.0,
            "short5_ratio": round(sum(short5) / len(short5), 3) if short5 else 0.0,
            **{
                name: round(total * 1000.0 / total_chars, 2)
                for name, total in density_sums.items()
            },
        },
    }
    _CACHE[key] = dict(result)
    return dict(result)


def render_guardrails_block(metrics: dict[str, Any], *, gate_limits: dict | None = None) -> str:
    """渲染成短提示块；没数据返回空串。"""
    data = metrics.get("metrics") if isinstance(metrics, dict) else None
    if not isinstance(data, dict):
        return ""
    try:
        humor = float(data.get("humor_per_k") or 0.0)
        share = float(data.get("narrative_humor_share") or 0.0) * 100.0
        pure = float(data.get("pure_dialogue_ratio") or 0.0) * 100.0
        short5 = float(data.get("short5_ratio") or 0.0) * 100.0
        emotion = float(data.get("emotion_per_k") or 0.0)
        exclaim = float(data.get("exclaim_per_k") or 0.0)
        question = float(data.get("question_per_k") or 0.0)
        ellipsis = float(data.get("ellipsis_per_k") or 0.0)
    except (TypeError, ValueError):
        return ""
    text = (
        "【参考书补充基线（确定性统计，只作校准，不是硬配额）】\n"
        f"- 笑点密度 {humor:.2f}/千字（叙述承载约 {share:.0f}%），"
        f"纯对白段占比约 {pure:.1f}%\n"
        f"- 短句（≤5 字）约 {short5:.1f}%；感叹号 {exclaim:.1f}/千字 · "
        f"问号 {question:.1f} · 省略号 {ellipsis:.1f} · 情绪直陈 {emotion:.2f}/千字\n"
        "- 以上只描述参考书实测；与当前场景/章节意图冲突时以场景为准，不要为凑数字硬改。"
    )
    # 段数下限是整数段落判定，但 gate 值是 57.75/45.75 这类小数；提示里此前
    # 没有它，模型写 57/45 就会差 0.75 段失败（R32/R33 实测）。把「向上取整」
    # 后的硬门禁写进 guardrail，避免 prompt 与 gate 脱节。
    limits = gate_limits if isinstance(gate_limits, dict) else {}
    para_min = (limits.get("段数") or {}).get("min") if isinstance(limits.get("段数"), dict) else None
    dlg_min = (limits.get("对白字占比") or {}).get("min") if isinstance(limits.get("对白字占比"), dict) else None
    # 极短纯对白是最后一个没进提示的硬判罚项：R35/R36 复跑里唯一剩下的 gate 失败
    # 全是它（10.5% / 8.9% / 8.1%）。`scene_prose.diagnose` 的硬口径是
    # ①连续极短对白段数 > limits["dialogue"]（大奉=2，即连续 3 段）
    # ②short_count≥4 且占比 > max，且（六段内三次 或 占比 ≥2×max）。
    # 提示此前只写了行文块里的「避免连续超过 2 段」，既没给占比上限也没给 cluster 规则。
    ultra = limits.get("极短纯对白段占比")
    ultra_max = None
    ultra_run = None
    if isinstance(ultra, dict):
        policy = ultra.get("policy") if isinstance(ultra.get("policy"), dict) else {}
        # 作者已豁免本章时只记录、不硬判；提示里也不再写硬门禁。
        if not policy.get("authorial_waiver"):
            ultra_max = ultra.get("max")
            run_limit = (policy.get("limits") or {}).get("dialogue")
            if isinstance(run_limit, (int, float)):
                ultra_run = int(run_limit) + 1
    try:
        hard = []
        if para_min is not None:
            hard.append(f"自然段至少 {math.ceil(float(para_min))} 段")
        if dlg_min is not None:
            hard.append(f"对白字占比 ≥ {float(dlg_min) * 100:.1f}%")
        if ultra_max is not None:
            rule = (
                "极短纯对白段（整段只有一个 ≤4 字引语，如“好。”“嗯？”）"
                f"占比 ≤ {float(ultra_max) * 100:.1f}%（按最终段数折算）"
            )
            if ultra_run is not None:
                rule += f"，不得连续 {ultra_run} 段及以上"
            rule += "、六个自然段内不得出现 3 次及以上"
            hard.append(rule)
        if hard:
            text += "\n- 本章硬门禁（写完自查）：" + "；".join(hard) + "。"
    except (TypeError, ValueError):
        pass
    return text


def guardrail_prompt_block(db: Session, project) -> str:
    """仅新引擎项目（无旧 style_narrative）使用；有旧档案返回空串。"""
    if getattr(project, "style_narrative", None):
        try:
            from app.style.corpus_pipeline import corpus_engine_preferred

            if not corpus_engine_preferred(db, project):
                return ""
        except Exception:  # noqa: BLE001 —— 判定失败保持旧行为
            return ""
    try:
        from app.style.consistency import active_gate_limits

        limits = active_gate_limits()
    except Exception:  # noqa: BLE001 —— 门禁带不可读时只给统计基线
        limits = None
    return render_guardrails_block(
        collect_guardrail_metrics(db, project), gate_limits=limits
    )


def clear_guardrail_cache() -> None:
    _CACHE.clear()
