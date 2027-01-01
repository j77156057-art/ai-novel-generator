# -*- coding: utf-8 -*-
"""书级笑点基线：确定性计算，零模型调用。

R90 删掉旧项目级文风档案（`style_narrative.audit_metrics`）后，
`generation.engine._humor_rewrite_reason` 失去「语料笑点基线」，搞怪基调的
自动重写判据（笑点密度不足参考 50% / 纯对白段占比超参考 +0.15）退化成恒 None。
这里用纯计数方案在**书级**重建基线：

- `from_chapters`：逐章 `stylometry.humor_profile`，取平均；
- `for_novel`：优先读流水线落库的 `pipeline_json["humor_baseline"]`（
  `corpus_pipeline` 步骤 1 后写入），没有就按 `NovelChunk` 现算
  （最多 200 章，超出均匀抽样），进程内按 `(novel_id, len(source_text))` 缓存；
- `for_project`：按 `project.reference_novel_ids` 逐本取基线，按章数加权平均。

字段口径（`version = "humor-baseline-v1"`）：
    `{"笑点密度千字": 平均, "纯对白段占比": 平均, "chapters": n, "version": ...}`

约束：只读库，不建表/不写列；空输入、读不到书/分片一律返回 None
（判据走「没有基准 → 整条不触发」的老分支）。
"""
from __future__ import annotations

import logging
import statistics

from sqlalchemy import func, select
from sqlalchemy.orm import Session, load_only

from app.models import NovelChunk, RawNovel
from app.style.story_map import _merge_group
from app.style.stylometry import humor_profile

logger = logging.getLogger(__name__)

#: 基线口径版本。字段/算法变化时递增，旧落库值仍可被读回但需要重算才升级。
BASELINE_VERSION = "humor-baseline-v1"
#: 现算时最多看的章节数：再多只是白读，按均匀抽样覆盖全书。
MAX_CHAPTERS = 200

#: 现算缓存：key = `(novel_id, len(source_text or ""))`，value = 基线或 None。
#: 只缓存「没有流水线落库基线」的书；落库基线每轮都从 DB 读，天然最新。
_COMPUTED_CACHE: dict[tuple[int, int], dict | None] = {}


def clear_cache() -> None:
    """清空现算缓存（语料重切 / 测试隔离时用）。"""
    _COMPUTED_CACHE.clear()


def _num(value) -> float | None:
    """只接受真正的数值（排除 bool 与数字字符串），否则 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def from_chapters(chapters: dict[int, str]) -> dict | None:
    """把一本参考书的分章文本聚合成书级笑点基线（零模型）。

    每章各算一次 `humor_profile` 再取算术平均，章等权——不按字数加权，
    避免一个超长章把整本书的基线吃掉。单章失败（空串、非字符串等）跳过；
    全部失败或空输入返回 None。
    """
    if not chapters:
        return None
    densities: list[float] = []
    pure_ratios: list[float] = []
    used = 0
    for chapter_no, text in chapters.items():
        try:
            prof = humor_profile(text or "")
        except Exception as exc:  # noqa: BLE001 —— 单章失败不拖垮整本
            logger.warning(
                "笑点基线：第 %s 章 profile 失败: %s", chapter_no, exc
            )
            continue
        if not isinstance(prof, dict):
            continue
        density = _num(prof.get("笑点密度千字"))
        pure = _num(prof.get("纯对白段占比"))
        if density is None or pure is None:
            continue
        densities.append(density)
        pure_ratios.append(pure)
        used += 1
    if not used:
        return None
    return {
        "笑点密度千字": round(statistics.fmean(densities), 2),
        "纯对白段占比": round(statistics.fmean(pure_ratios), 3),
        "chapters": used,
        "version": BASELINE_VERSION,
    }


def _sample_evenly(values: list[int], limit: int) -> list[int]:
    """从有序列表里等距抽 `limit` 个值（均匀覆盖全书，不只看前 200 章）。"""
    n = len(values)
    if limit <= 0:
        return []
    if n <= limit:
        return list(values)
    if limit == 1:
        return [values[0]]
    indices = {round(i * (n - 1) / (limit - 1)) for i in range(limit)}
    return [values[i] for i in sorted(indices)]


def _chapter_texts(
    db: Session, novel_id: int, *, max_chapters: int = MAX_CHAPTERS,
) -> dict[int, str]:
    """按章合并 `NovelChunk`，返回 `{chapter_no: text}`（最多 max_chapters 章）。

    `chapter_no` 为空的老分片归一成第 0 章。只取 `id/chapter_no/idx/text`
    四列，embedding 等大字段不读；章节数超过上限时先按章号均匀抽样，
    再只读取被抽中章的正文。
    """
    nid = int(novel_id)
    chapter_nos = sorted({
        _int(value)
        for value in db.scalars(
            select(NovelChunk.chapter_no).where(NovelChunk.novel_id == nid)
        ).all()
    })
    if not chapter_nos:
        return {}
    selected = _sample_evenly(chapter_nos, max_chapters)
    rows = db.scalars(
        select(NovelChunk)
        .where(
            NovelChunk.novel_id == nid,
            func.coalesce(NovelChunk.chapter_no, 0).in_(selected),
        )
        .order_by(NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.id)
        .options(load_only(
            NovelChunk.id, NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.text,
        ))
    ).all()
    grouped: dict[int, list[NovelChunk]] = {}
    for row in rows:
        grouped.setdefault(_int(row.chapter_no), []).append(row)
    return {
        chapter_no: _merge_group(chunks)
        for chapter_no, chunks in grouped.items()
    }


def _pipeline_baseline(novel: RawNovel) -> dict | None:
    """读流水线落库的基线；形状不合法（缺数值）就当没有。"""
    state = novel.pipeline_json if isinstance(novel.pipeline_json, dict) else {}
    stored = state.get("humor_baseline")
    if not isinstance(stored, dict):
        return None
    density = _num(stored.get("笑点密度千字"))
    if density is None:
        return None
    baseline = dict(stored)
    baseline["笑点密度千字"] = density
    pure = _num(stored.get("纯对白段占比"))
    if pure is not None:
        baseline["纯对白段占比"] = pure
    baseline["source"] = "pipeline_json"
    return baseline


def for_novel(db: Session | None, novel_id) -> dict | None:
    """一本参考书的书级笑点基线：先读流水线落库值，没有才从分片现算。

    现算结果按 `(novel_id, len(source_text or ""))` 进程内缓存：同一本书
    第一次生成付一次性计算成本（最多 200 章），后续调用直接命中。
    读不到书、没有任何分片、形状不合法都返回 None。
    """
    if db is None or novel_id is None:
        return None
    try:
        nid = int(novel_id)
    except (TypeError, ValueError):
        return None
    try:
        novel = db.get(RawNovel, nid)
    except Exception as exc:  # noqa: BLE001 —— 读库失败只告警，判据不触发
        logger.warning("笑点基线读取失败 novel=%s: %s", nid, exc)
        return None
    if novel is None:
        return None
    stored = _pipeline_baseline(novel)
    if stored is not None:
        return stored

    key = (nid, len(novel.source_text or ""))
    if key in _COMPUTED_CACHE:
        cached = _COMPUTED_CACHE[key]
        return dict(cached) if cached is not None else None
    try:
        baseline = from_chapters(_chapter_texts(db, nid))
    except Exception as exc:  # noqa: BLE001 —— 现算是增强，失败按无基线
        logger.warning("笑点基线现算失败 novel=%s: %s", nid, exc)
        _COMPUTED_CACHE[key] = None
        return None
    if baseline is not None:
        baseline = {**baseline, "source": "computed"}
    _COMPUTED_CACHE[key] = baseline
    return dict(baseline) if baseline is not None else None


def for_project(db: Session | None, project) -> dict | None:
    """项目级基线：参考书逐本取基线，按章数加权平均（多本混合口径）。

    无任何可用基线（没选参考语料、书没入库、书里没有分片）返回 None。
    """
    if project is None:
        return None
    books: list[tuple[float, float, int, int]] = []
    for value in (getattr(project, "reference_novel_ids", None) or []):
        try:
            nid = int(value)
        except (TypeError, ValueError):
            continue
        baseline = for_novel(db, nid)
        if not isinstance(baseline, dict):
            continue
        density = _num(baseline.get("笑点密度千字"))
        pure = _num(baseline.get("纯对白段占比"))
        if density is None or pure is None:
            continue
        chapters = _int(baseline.get("chapters"))
        # 没有章数（异常落库值）按 1 计权，至少不让这本书被静默丢掉。
        weight = chapters if chapters > 0 else 1
        books.append((density, pure, weight, max(chapters, 0)))
    if not books:
        return None
    total_weight = sum(item[2] for item in books)
    density = sum(item[0] * item[2] for item in books) / total_weight
    pure = sum(item[1] * item[2] for item in books) / total_weight
    return {
        "笑点密度千字": round(density, 2),
        "纯对白段占比": round(pure, 3),
        "chapters": sum(item[3] for item in books),
        "books": len(books),
        "source": "mixed",
    }
