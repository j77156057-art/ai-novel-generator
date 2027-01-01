# -*- coding: utf-8 -*-
"""回放合成原型：用 `distill_chunks` 里已落块的净产出重建叙事档案。

不调用模型、不重读原文。适用场景：

- 历史项目已经跑过旧蒸馏，但档案丢失/想换输出格式；
- 想验证“旧 17 维能力能不能被块级产物接住”，先做零成本对照。

边界：块里只有 rules / forbidden / rejected / meta / kg_events，
角色声音、文风漂移等 aux 块（chunk_key 以 `aux:` 开头）不参与合成。
"""
from __future__ import annotations

from typing import Any

REPLAY_VERSION = 1

RULE_DIMS = (
    "人物描写手法", "对白风格", "段落编排", "场景构建", "情绪表达",
    "节奏控制", "世界观呈现", "剧情编排模式", "角色声音词典",
    "伏笔与悬念设计", "文笔量化审计", "节拍序列", "潜台词模式",
    "幽默手法", "比喻与修辞", "用词偏好", "段落过渡", "语气正式度",
)


def _rule_text(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("rule") or "").strip()
    return str(item or "").strip()


def replay_from_rows(rows: list[Any]) -> dict:
    """纯函数版本：输入 DistillChunk 形状的行，输出聚合档案。

    兼容三种 payload：

    - 正文块：`{"rules": {维度: [...], "forbidden": {...}, "rejected": n}`
    - 角色声音 aux：`{"voices": [...]}` → 角色声音词典
    - 文风漂移 aux：`{"rules": [...]}`（list）→ 文风漂移分析
    """
    rules: dict[str, list[dict]] = {}
    forbidden: dict[str, list[str]] = {}
    seen_rules: set[tuple[str, str]] = set()
    seen_forbidden: set[tuple[str, str]] = set()
    rejected = 0
    chunks = 0
    aux_chunks = 0
    chapters: set[int] = set()

    def merge_rule(dim: str, item: Any) -> None:
        text = _rule_text(item)
        if not text or (dim, text) in seen_rules:
            return
        seen_rules.add((dim, text))
        rules.setdefault(dim, []).append(item)

    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        voices = payload.get("voices")
        if isinstance(voices, list):
            aux_chunks += 1
            for item in voices:
                merge_rule("角色声音词典", item)
            continue
        raw_rules = payload.get("rules")
        if isinstance(raw_rules, list):
            aux_chunks += 1
            for item in raw_rules:
                merge_rule("文风漂移分析", item)
            continue
        if not isinstance(raw_rules, dict):
            aux_chunks += 1
            continue
        chunks += 1
        rejected += int(payload.get("rejected") or 0)
        if row.chapter_start:
            chapters.update(
                range(int(row.chapter_start), int(row.chapter_end or row.chapter_start) + 1))
        for dim, items in raw_rules.items():
            if not isinstance(items, list):
                continue
            for item in items:
                merge_rule(dim, item)
        for dim, items in (payload.get("forbidden") or {}).items():
            if not isinstance(items, list):
                continue
            for item in items:
                text = _rule_text(item)
                if not text or (dim, text) in seen_forbidden:
                    continue
                seen_forbidden.add((dim, text))
                forbidden.setdefault(dim, []).append(text)

    return {
        "version": REPLAY_VERSION,
        "source": "replay",
        "rules": rules,
        "forbidden": forbidden,
        "rejected": rejected,
        "chunks": chunks,
        "aux_chunks": aux_chunks,
        "chapters": len(chapters),
        "rule_count": sum(len(items) for items in rules.values()),
        "forbidden_count": sum(len(items) for items in forbidden.values()),
    }


def replay_from_chunks(db, project_id: int, scope: str | None = None) -> dict:
    """聚合块级 payload；返回与 style_narrative 同形的 rules/forbidden。"""
    from app.models import DistillChunk

    query = db.query(DistillChunk).filter(
        DistillChunk.project_id == int(project_id))
    if scope:
        query = query.filter(DistillChunk.scope == scope)
    rows = query.order_by(DistillChunk.id).all()
    return replay_from_rows(rows)


def _voice_name(item: Any) -> str:
    text = _rule_text(item)
    for sep in ("：", ":"):
        if sep in text:
            return text.split(sep, 1)[0].strip()[:20]
    return ""


def aggregate_voice(replay: dict, *, per_name: int = 1) -> dict:
    """角色声音聚合：同角色只留最长的 per_name 条，按角色名排序。

    块里存的是逐章原始条目（几千条），直接注入会吃光预算；旧档案是聚合后的
    每角色一条。这里做确定性归并，不调模型。
    """
    rules = dict(replay.get("rules") or {})
    items = list(rules.get("角色声音词典") or [])
    if not items:
        return replay
    groups: dict[str, list[Any]] = {}
    for item in items:
        groups.setdefault(_voice_name(item) or "未命名", []).append(item)
    merged: list[Any] = []
    for group in groups.values():
        group.sort(key=lambda item: len(_rule_text(item)), reverse=True)
        merged.extend(group[:max(1, per_name)])
    merged.sort(key=_voice_name)
    rules["角色声音词典"] = merged
    return {**replay, "rules": rules}


def build_archive_payload(
    replay: dict,
    *,
    project_id: int,
    source_ids: list[int] | None = None,
    scope: str | None = None,
) -> dict:
    """把回放结果包装成 style_narrative 形状（带来源标记）。"""
    from app.style.content_hash import NARRATIVE_VERSION

    rules = replay.get("rules") or {}
    return {
        "version": 1,
        "source": "replay",
        "source_ids": list(source_ids or []),
        "narrative_version": NARRATIVE_VERSION,
        "tier": "replay",
        "tier_name": "回放合成",
        "tier_dimensions": sorted(rules),
        "n_chapters": int(replay.get("chapters") or 0),
        "rules": rules,
        "forbidden": replay.get("forbidden") or {},
        "rejected": int(replay.get("rejected") or 0),
        "failed_chunks": 0,
        "voice_name_audit": {},
        "fingerprint": {"project_id": int(project_id), "scope": scope},
        "replay_stats": {
            "chunks": replay.get("chunks"),
            "aux_chunks": replay.get("aux_chunks"),
            "rule_count": replay.get("rule_count"),
            "forbidden_count": replay.get("forbidden_count"),
        },
    }


def publish_replay(
    db,
    project_id: int,
    *,
    scope: str | None = None,
    status: str = "archived",
) -> dict:
    """把回放档案写进 style_distills，作为独立行；不覆盖旧档。

    用 `tier="replay"` + 伪 source hash，复用键永远匹配不到它；默认 archived，
    只在详情/对照时按 id 读取。
    """
    import hashlib

    from app.models import DistillChunk, StyleDistill

    replay = aggregate_voice(replay_from_chunks(db, project_id, scope))
    profile = build_archive_payload(
        replay, project_id=project_id, scope=scope)
    source_ids = sorted({
        int(row.novel_id)
        for row in db.query(DistillChunk).filter_by(
            project_id=project_id).all()
    })
    seed = f"replay:{project_id}:{scope or ''}"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    row = StyleDistill(
        source_ids=source_ids,
        source_ids_hash=f"replay_{digest[:24]}",
        tier="replay",
        tier_signature="replay-v1",
        content_hash=digest,
        narrative_version=profile["narrative_version"],
        status=status,
        style_narrative=profile,
        n_chapters=profile["n_chapters"],
        rule_count=sum(len(items) for items in profile["rules"].values()),
        rejected=profile["rejected"],
        created_by_project_id=project_id,
        product_key=f"replay:{project_id}:{digest[:12]}",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "status": row.status,
        "tier": row.tier,
        "chapters": row.n_chapters,
        "rules": row.rule_count,
        "replay_stats": profile["replay_stats"],
    }


def coverage(replay: dict, reference: dict) -> list[dict]:
    """逐维对比回放档案与旧档案：条数、交集、各自独有。"""
    replay_rules = replay.get("rules") or {}
    ref_rules = reference.get("rules") or {}
    dims = sorted(set(replay_rules) | set(ref_rules))
    rows = []
    for dim in dims:
        left = {_rule_text(item) for item in replay_rules.get(dim) or []}
        right = {_rule_text(item) for item in ref_rules.get(dim) or []}
        rows.append({
            "dimension": dim,
            "replay": len(left),
            "reference": len(right),
            "overlap": len(left & right),
            "replay_only": len(left - right),
            "reference_only": len(right - left),
            "recall": round(len(left & right) / len(right), 3) if right else None,
        })
    return rows
