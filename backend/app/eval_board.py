# -*- coding: utf-8 -*-
"""阶段 C · 评测 / 回归看板（确定性、零 LLM、离线可复现）。

## 评的是什么

对「已经落库的正文」（``generations``）逐章计算**确定性**质量指标——不调用模型、
不依赖参考语料、不读网络，所以同一份正文任何时候重跑结果一致：

    key                   方向     含义
    template_per_k        lower    套路词密度（每千字，app.ai_detection.features.extract）
    repetition_coverage   lower    重复出现的句子字符占比（app.generation.repetition）
    unique_sentence_ratio higher   去重句数 / 总句数
    dup20                 lower    字符 20-gram 重复率
    dialogue_ratio        neutral  对白字符 / 去空白字符（与生成闸门同一把尺）
    avg_chars             neutral  章均字数
    avg_sentence_len      neutral  平均句长（字符）

## 一次评测（``run_eval``）

- 评测对象：该项目（或全部项目）里**正文非空**的 ``Generation`` 行（按 project_id,
  segment_no, id 排序）；项目不存在 → ``LookupError``；没有可评测正文 → ``ValueError``
  （不创建空评测）。
- 聚合指标 = 各章指标均值（round 4 位）。
- **基线** = 同一范围（同一项目 / 同为「全部项目」）的上一次评测；首次评测无基线。
- **回归判定**：仅方向性指标（lower / higher）；朝坏方向**严格变差**即记为回归
  （不设魔法阈值，delta 与 regressed 列表随记录落库）。中性指标只给 delta，不判好坏。
- 结果落 ``eval_runs``（新表，``create_all`` 自动建；无外键，项目删除不连带清历史）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

#: 评测指标定义（顺序即看板展示顺序）。方向 = 该指标「变好」的方向。
METRIC_META: tuple[dict[str, str], ...] = (
    {
        "key": "template_per_k",
        "label": "套路词密度",
        "direction": "lower",
        "unit": "次/千字",
        "description": "AI 套路表达每千字命中次数（app.ai_detection.features.extract）；越低越好。",
    },
    {
        "key": "repetition_coverage",
        "label": "重复句覆盖",
        "direction": "lower",
        "unit": "0–1",
        "description": "出现 ≥2 次的句子累计字符占全文比例；越低越好。",
    },
    {
        "key": "unique_sentence_ratio",
        "label": "句去重率",
        "direction": "higher",
        "unit": "0–1",
        "description": "去重句数 ÷ 总句数；越高越好。",
    },
    {
        "key": "dup20",
        "label": "20-gram 重复率",
        "direction": "lower",
        "unit": "0–1",
        "description": "字符 20-gram 重复率；越低越好。",
    },
    {
        "key": "dialogue_ratio",
        "label": "对白占比",
        "direction": "neutral",
        "unit": "0–1",
        "description": "对白字符 ÷ 去空白字符（与生成闸门同一把尺）；中性指标，只展示变化。",
    },
    {
        "key": "avg_chars",
        "label": "章均字数",
        "direction": "neutral",
        "unit": "字",
        "description": "各章正文字符数均值；中性指标。",
    },
    {
        "key": "avg_sentence_len",
        "label": "平均句长",
        "direction": "neutral",
        "unit": "字",
        "description": "句均字符数；中性指标。",
    },
)
_METRIC_KEYS = tuple(item["key"] for item in METRIC_META)
_DIRECTION = {item["key"]: item["direction"] for item in METRIC_META}
_LABELS = {item["key"]: item["label"] for item in METRIC_META}

#: 单次评测的章节上限：防止「全部项目」把上万章一次算进 JSON 明细拖垮请求。
MAX_CHAPTERS = 2000
#: 列表接口默认 / 最大返回条数。
DEFAULT_LIST_LIMIT = 20
MAX_LIST_LIMIT = 100


def metrics_meta() -> list[dict[str, str]]:
    """指标定义（浅拷贝，避免调用方改到模块常量）。"""
    return [dict(item) for item in METRIC_META]


def evaluate_chapter(text: str) -> dict[str, float]:
    """算一章正文的 7 项确定性指标（无副作用、无网络、无 LLM）。"""
    import re

    from app.ai_detection.features import extract
    from app.generation.repetition import measure_repetition, split_sentences
    from app.style import stylometry

    raw = text or ""
    features = extract(raw)
    rep = measure_repetition(raw)
    sentences = split_sentences(raw)
    non_ws = len(re.sub(r"\s+", "", raw))
    dialogue = (stylometry.dialogue_char_count(raw) / non_ws) if non_ws else 0.0
    sentence_lens = [len(s) for s in sentences if s.strip()]
    avg_sentence_len = (sum(sentence_lens) / len(sentence_lens)) if sentence_lens else 0.0
    return {
        "template_per_k": round(float(features.get("template_per_k") or 0.0), 4),
        "repetition_coverage": round(float(rep.repeated_sentence_coverage or 0.0), 4),
        "unique_sentence_ratio": round(float(rep.unique_sentence_ratio or 0.0), 4),
        "dup20": round(float(rep.dup20 or 0.0), 4),
        "dialogue_ratio": round(dialogue, 4),
        "avg_chars": float(len(raw)),
        "avg_sentence_len": round(avg_sentence_len, 4),
    }


def aggregate(chapter_metrics: list[dict[str, float]]) -> dict[str, float]:
    """各章指标均值（round 4 位）；空列表 → 全 0。"""
    if not chapter_metrics:
        return {key: 0.0 for key in _METRIC_KEYS}
    n = len(chapter_metrics)
    return {
        key: round(sum(float(m.get(key) or 0.0) for m in chapter_metrics) / n, 4)
        for key in _METRIC_KEYS
    }


def compute_delta(
    current: dict[str, float], baseline: dict[str, float] | None
) -> dict[str, float | None]:
    """逐指标变化量 = current − baseline；无基线或缺失指标 → None。"""
    if not baseline:
        return {key: None for key in _METRIC_KEYS}
    out: dict[str, float | None] = {}
    for key in _METRIC_KEYS:
        if key in baseline and key in current:
            out[key] = round(float(current[key]) - float(baseline[key]), 4)
        else:
            out[key] = None
    return out


def find_regressions(
    current: dict[str, float], baseline: dict[str, float] | None
) -> list[dict[str, Any]]:
    """方向性指标朝坏方向严格变差 → 回归项（不设阈值）。

    - lower（越低越好）：current > baseline → 回归；
    - higher（越高越好）：current < baseline → 回归；
    - neutral：永不判回归（只展示变化量）。
    """
    if not baseline:
        return []
    out: list[dict[str, Any]] = []
    for key in _METRIC_KEYS:
        direction = _DIRECTION.get(key)
        if direction == "neutral" or key not in baseline or key not in current:
            continue
        before = float(baseline[key])
        after = float(current[key])
        delta = round(after - before, 4)
        worse = delta > 0 if direction == "lower" else delta < 0
        if worse:
            out.append(
                {
                    "metric": key,
                    "label": _LABELS[key],
                    "direction": direction,
                    "baseline": before,
                    "current": after,
                    "delta": delta,
                }
            )
    return out


# ---------------------------------------------------------------------------
# 落库与查询
# ---------------------------------------------------------------------------


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _loads(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001 - 坏 JSON 按缺失处理，看板不 500
        logger.warning("eval_runs JSON 字段损坏，按缺失处理", exc_info=True)
        return fallback


def _project_titles(db, ids: list[int]) -> dict[int, str]:  # noqa: ANN001
    if not ids:
        return {}
    from sqlalchemy import select

    from app.models import Project

    return {
        int(pid): str(title or "")
        for pid, title in db.execute(
            select(Project.id, Project.title).where(Project.id.in_(sorted(set(ids))))
        ).all()
    }


def _row_to_summary(row, title: str | None) -> dict[str, Any]:  # noqa: ANN001
    return {
        "id": row.id,
        "created_at": _iso(row.created_at),
        "scope": row.scope,
        "project_id": row.project_id,
        "project_title": title,
        "label": row.label,
        "chapters": int(row.chapters or 0),
        "metrics": _loads(row.metrics_json, {}),
        "baseline_run_id": row.baseline_run_id,
        "delta": _loads(row.delta_json, {}),
        "regressed": _loads(row.regressed_json, []),
    }


def _row_to_detail(row, title: str | None) -> dict[str, Any]:  # noqa: ANN001
    summary = _row_to_summary(row, title)
    summary["details"] = _loads(row.details_json, [])
    summary["metrics_meta"] = metrics_meta()
    return summary


def _baseline_row(db, *, scope: str, project_id: int | None):  # noqa: ANN001, ANN202
    from sqlalchemy import select

    from app.models import EvalRun

    q = select(EvalRun).where(EvalRun.scope == scope)
    if project_id is None:
        q = q.where(EvalRun.project_id.is_(None))
    else:
        q = q.where(EvalRun.project_id == project_id)
    return db.scalars(q.order_by(EvalRun.id.desc()).limit(1)).first()


def run_eval(
    db,
    *,
    project_id: int | None = None,
    label: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """对已落库正文跑一次评测并落库，返回详情（含 baseline/delta/regressed/details）。

    Raises:
        LookupError: ``project_id`` 指定的项目不存在。
        ValueError: 没有可评测的非空正文，或可评测章节超过 ``MAX_CHAPTERS``。
    """
    from sqlalchemy import func, select

    from app.models import EvalRun, Generation, Project

    pid = int(project_id) if project_id is not None else None
    if pid is not None and db.get(Project, pid) is None:
        raise LookupError(f"项目 #{pid} 不存在")

    q = select(Generation).where(
        Generation.text.is_not(None),
        func.length(func.trim(Generation.text)) > 0,
    )
    if pid is not None:
        q = q.where(Generation.project_id == pid)
    rows = db.scalars(
        q.order_by(Generation.project_id, Generation.segment_no, Generation.id).limit(
            MAX_CHAPTERS + 1
        )
    ).all()
    gens = [g for g in rows if (g.text or "").strip()]
    if not gens:
        scope_name = f"项目 #{pid} " if pid is not None else "全部项目"
        raise ValueError(f"{scope_name}还没有可评测的正文（已落库章节为空），无法评测。")
    if len(gens) > MAX_CHAPTERS:
        raise ValueError(
            f"可评测章节超过单次上限 {MAX_CHAPTERS}；请按项目分别评测。"
        )

    details: list[dict[str, Any]] = []
    for g in gens:
        metrics = evaluate_chapter(g.text or "")
        details.append(
            {
                "generation_id": g.id,
                "project_id": g.project_id,
                "segment_no": g.segment_no,
                "chapter_range": g.chapter_range,
                "chars": int(metrics["avg_chars"]),
                "metrics": metrics,
            }
        )
    metrics = aggregate([item["metrics"] for item in details])

    scope = "project" if pid is not None else "all"
    base_row = _baseline_row(db, scope=scope, project_id=pid)
    base_metrics = _loads(base_row.metrics_json, {}) if base_row is not None else None
    delta = compute_delta(metrics, base_metrics)
    regressed = find_regressions(metrics, base_metrics)

    raw_label = str(label).strip()[:128] if label is not None else ""
    row = EvalRun(
        created_at=now or datetime.now(timezone.utc),
        scope=scope,
        project_id=pid,
        label=(raw_label or None),
        chapters=len(details),
        metrics_json=json.dumps(metrics, ensure_ascii=False, sort_keys=True),
        baseline_run_id=(base_row.id if base_row is not None else None),
        delta_json=json.dumps(delta, ensure_ascii=False, sort_keys=True),
        regressed_json=json.dumps(regressed, ensure_ascii=False),
        details_json=json.dumps(details, ensure_ascii=False),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    title = (db.get(Project, pid).title if pid is not None else None)
    return _row_to_detail(row, title)


def get_run(db, run_id: int) -> dict[str, Any] | None:
    """单次评测详情；不存在返回 None。"""
    from app.models import EvalRun

    row = db.get(EvalRun, run_id)
    if row is None:
        return None
    titles = _project_titles(db, [row.project_id] if row.project_id is not None else [])
    return _row_to_detail(row, titles.get(row.project_id) if row.project_id is not None else None)


def list_runs(db, limit: int = DEFAULT_LIST_LIMIT) -> dict[str, Any]:
    """最近评测列表（按 id 倒序）+ 指标定义。"""
    from sqlalchemy import select

    from app.models import EvalRun

    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > MAX_LIST_LIMIT:
        raise ValueError(f"limit 必须是 1..{MAX_LIST_LIMIT} 的整数，收到 {limit!r}")
    rows = db.scalars(select(EvalRun).order_by(EvalRun.id.desc()).limit(limit)).all()
    titles = _project_titles(
        db, [row.project_id for row in rows if row.project_id is not None]
    )
    return {
        "runs": [
            _row_to_summary(
                row,
                titles.get(row.project_id) if row.project_id is not None else None,
            )
            for row in rows
        ],
        "metrics_meta": metrics_meta(),
    }
