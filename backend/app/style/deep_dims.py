# -*- coding: utf-8 -*-
"""第二层：用少量原文样本补齐旧档案缺的 5 个 v9 维度。

旧蒸馏的 17 维里，新流水线/回放都覆盖不到的是：

- 幽默手法
- 比喻与修辞
- 用词偏好
- 段落过渡
- 语气正式度

做法：从参考书里**均匀抽 6–10 段**（每段 900 字以内），一次调用提炼 5 维；
只补空维度，不覆盖已有规则。相比旧流程“每 5 章一次 × 5 个动态维度”，
成本从数千次降到 1 次。
"""
from __future__ import annotations

import json

DEEP_DIMENSIONS = (
    "幽默手法", "比喻与修辞", "用词偏好", "段落过渡", "语气正式度",
)
MAX_RULES = 8

SYSTEM = (
    "你是网文文风分析员，只根据给出的原文片段提炼写法，不复述剧情。"
    "每条规则必须可执行，并引用片段里的短句作证据。只输出 JSON。"
)


def _dimension_names(dims=None) -> list[str]:
    """补维要覆盖的维度名（去重、保序）；缺省是固定的 v9 深维。"""
    names: list[str] = []
    for name in (dims if dims is not None else DEEP_DIMENSIONS):
        name = str(name or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def missing_dimensions(profile: dict, extra_names=()) -> list[str]:
    """当前档案里还空着的维度（全都有则返回空列表，调用方据此跳过补维）。

    `extra_names` 用来把「平台自动发现并已采纳」的动态维度一起算进来——
    它们进 scope 指纹，旧片里同样没有产出，漏补就会「采纳了却永远蒸不出来」。
    """
    rules = (profile or {}).get("rules") or {}
    names = _dimension_names(list(DEEP_DIMENSIONS) + [
        str(name or "").strip() for name in (extra_names or [])
    ])
    return [dim for dim in names if not rules.get(dim)]


def pick_even_indices(total: int, limit: int) -> list[int]:
    """在 [0, total) 里均匀取 limit 个下标（确定性）。"""
    if total <= 0 or limit <= 0:
        return []
    if limit >= total:
        return list(range(total))
    step = (total - 1) / (limit - 1)
    return sorted({round(index * step) for index in range(limit)})


def sample_excerpts(db, novel_id: int, *, limit: int = 8,
                    max_chars: int = 900) -> list[dict]:
    """按章均匀抽样；跳过过短片段。"""
    from app.models import NovelChunk

    rows = db.query(
        NovelChunk.id, NovelChunk.chapter_no
    ).filter(NovelChunk.novel_id == int(novel_id)).order_by(
        NovelChunk.chapter_no, NovelChunk.idx
    ).all()
    if not rows:
        return []
    indices = pick_even_indices(len(rows), limit)
    ids = [rows[index].id for index in indices]
    chunks = db.query(NovelChunk).filter(NovelChunk.id.in_(ids)).all()
    by_id = {chunk.id: chunk for chunk in chunks}
    samples = []
    for index in indices:
        chunk = by_id.get(rows[index].id)
        if chunk is None:
            continue
        text = str(chunk.text or "").strip()
        if len(text) < 200:
            continue
        samples.append({
            "chapter": chunk.chapter_no,
            "text": text[:max_chars],
        })
    return samples


#: 固定 5 个 v9 深维的提炼方向（顺序即 prompt 编号）。
_FIXED_SPECS: tuple[tuple[str, str], ...] = (
    ("幽默手法",
     "笑点怎么造（内心吐槽/错位反应/荒诞比喻/谐音/自嘲），写清触发位置和频率"),
    ("比喻与修辞", "比喻取材（生活化/古典/现代/荒诞）、密度、常用修辞"),
    ("用词偏好", "偏爱和回避的动词、形容词、语气词、领域词"),
    ("段落过渡", "怎么起段、怎么收段、怎么衔接上下段"),
    ("语气正式度", "口语 vs 书面、礼貌策略、确定性"),
)


def build_deep_dims_prompt(
    title: str, samples: list[dict], extra_dims: list[dict] | None = None,
) -> str:
    """构造补维 prompt；`extra_dims` 是动态已采纳维度（name + definition）。"""
    specs = list(_FIXED_SPECS)
    seen = {name for name, _ in specs}
    for item in extra_dims or []:
        name = str(item.get("name") or "").strip()
        if not name or name in seen:
            continue
        definition = str(item.get("definition") or "").strip()
        if not definition:
            definition = "按维度名理解，从片段里提炼可执行的写法"
        specs.append((name, definition))
        seen.add(name)

    lines = []
    for item in samples:
        lines.append(f"第{item['chapter']}章片段：")
        lines.append(item["text"])
        lines.append("")
    numbered = [
        f"{index}. {name}：{definition}；"
        for index, (name, definition) in enumerate(specs, 1)
    ]
    template = ",".join(
        json.dumps(name, ensure_ascii=False) + ':[{"rule":"...","evidence":"..."}]'
        for name, _ in specs
    )
    return "\n".join([
        f"《{title}》文风补维。只根据下面 {len(samples)} 段原文，"
        f"提炼 {len(specs)} 个维度：",
        "",
        *numbered,
        "",
        "要求：",
        "1. 每维 4–8 条；每条 rule 必须可执行（数量、位置、禁忌至少占一项）。",
        "2. evidence 必须引用片段里的短句（20 字以内），不要编。",
        "3. 不要复述剧情、不要评价好坏。",
        f"4. 只输出 JSON，{len(specs)} 个维度都必须出现。",
        "",
        f'输出 JSON：{{"rules":{{{template}}}}}',
        "",
        *lines,
    ])


def parse_deep_dims_reply(
    raw: str, dims=None,
) -> dict[str, list[dict]]:
    """解析并过滤：只收允许的维度、rule/evidence 非空、每维最多 8 条。"""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    left, right = text.find("{"), text.rfind("}")
    if left < 0 or right <= left:
        raise ValueError("模型没有返回 JSON 对象")
    payload = json.loads(text[left:right + 1])
    raw_rules = payload.get("rules")
    if not isinstance(raw_rules, dict):
        raise ValueError("回执缺少 rules 对象")
    parsed: dict[str, list[dict]] = {}
    for dim in _dimension_names(dims):
        items = raw_rules.get(dim)
        if not isinstance(items, list):
            continue
        kept = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rule = str(item.get("rule") or "").strip()
            evidence = str(item.get("evidence") or "").strip()
            if not rule or not evidence:
                continue
            kept.append({"rule": rule, "evidence": evidence[:60]})
            if len(kept) >= MAX_RULES:
                break
        if kept:
            parsed[dim] = kept
    return parsed


def _stamp(items: list[dict], samples: list[dict], novel_id: int) -> list[dict]:
    """给规则补上渲染层要求的字段：内联证据、novel_id、chapter_no。

    `select_rules_with_audit` 会硬过滤「规则里没有证据」和「无章号」的条目，
    所以证据必须写进 rule 文本（与旧档案同形）。
    """
    stamped = []
    for item in items:
        rule = str(item.get("rule") or "").strip()
        evidence = str(item.get("evidence") or "").strip()
        if not rule or not evidence:
            continue
        if "证据：" in rule:
            stamped.append(item)
            continue
        chapter = None
        probe = evidence[:14]
        for sample in samples:
            if probe and probe in sample["text"]:
                chapter = sample["chapter"]
                break
        if chapter is None:
            chapter = samples[0]["chapter"] if samples else 1
        stamped.append({
            "rule": f"{rule}（证据：{evidence}）",
            "novel_id": int(novel_id),
            "chapter_no": int(chapter),
            "evidence": evidence,
        })
    return stamped


def stamp_deep_dims(db, profile: dict, novel_id: int) -> dict:
    """给已合并但缺字段的深维规则补章号/内联证据（不调模型）。"""
    from app.models import NovelChunk

    rules = dict(profile.get("rules") or {})
    for dim in DEEP_DIMENSIONS:
        items = rules.get(dim) or []
        stamped = []
        for item in items:
            rule = str(item.get("rule") or "").strip()
            evidence = str(item.get("evidence") or "").strip()
            if not rule:
                continue
            if "证据：" in rule and item.get("chapter_no"):
                stamped.append(item)
                continue
            probe = evidence[:14]
            chapter = None
            if probe:
                row = db.query(NovelChunk.chapter_no).filter(
                    NovelChunk.novel_id == int(novel_id),
                    NovelChunk.text.like(f"%{probe}%"),
                ).first()
                chapter = row[0] if row else None
            if chapter is None:
                continue
            stamped.append({
                "rule": rule if "证据：" in rule
                else f"{rule}（证据：{evidence}）",
                "novel_id": int(novel_id),
                "chapter_no": int(chapter),
                "evidence": evidence,
            })
        if stamped:
            rules[dim] = stamped
    return {**profile, "rules": rules}


def merge_deep_dims(
    profile: dict, parsed: dict[str, list[dict]], dims=None,
) -> dict:
    """只补空维度，不覆盖已有规则。"""
    names = _dimension_names(dims)
    rules = dict(profile.get("rules") or {})
    filled = []
    for dim in names:
        if rules.get(dim):
            continue
        items = parsed.get(dim) or []
        if items:
            rules[dim] = items
            filled.append(dim)
    return {
        **profile,
        "rules": rules,
        "deep_dims": {
            **(profile.get("deep_dims") or {}),
            "filled": filled,
            "missing": [dim for dim in names if not rules.get(dim)],
        },
    }


def fill_deep_dimensions(
    db,
    project_id: int,
    profile: dict,
    provider,
    *,
    limit: int = 8,
    extra_dims: list[dict] | None = None,
) -> tuple[dict, dict]:
    """抽样本 → 一次调用 → 合并；返回 (新档案, 报告)。

    `extra_dims`（name + definition）用于把平台自动发现并已采纳的动态维度
    一起补——它们和 v9 深维一样，旧片里没有产出。
    """
    from app.models import Project

    project = db.get(Project, project_id)
    if project is None:
        return profile, {"status": "skipped", "reason": "项目不存在"}
    novel_ids = [
        int(item) for item in (project.reference_novel_ids or [])
        if str(item).isdigit()
    ]
    samples: list[dict] = []
    used_novel = None
    for novel_id in novel_ids:
        samples = sample_excerpts(db, novel_id, limit=limit)
        if samples:
            used_novel = novel_id
            break
    if not samples:
        return profile, {"status": "skipped", "reason": "参考语料没有正文块"}

    extras = [
        item for item in (extra_dims or [])
        if str(item.get("name") or "").strip()
    ]
    dims = _dimension_names(
        list(DEEP_DIMENSIONS)
        + [str(item.get("name") or "").strip() for item in extras]
    )
    prompt = build_deep_dims_prompt(
        str(getattr(project, "title", "") or ""), samples, extras)
    raw = provider.chat(SYSTEM, prompt, temperature=0.0)
    parsed = parse_deep_dims_reply(raw, dims)
    parsed = {
        dim: _stamp(items, samples, used_novel or 0)
        for dim, items in parsed.items()
    }
    merged = merge_deep_dims(profile, parsed, dims)
    usage = getattr(provider, "last_usage", None)
    usage = usage if isinstance(usage, dict) else {}
    report = {
        "status": "filled" if merged["deep_dims"]["filled"] else "no_change",
        "novel_id": used_novel,
        "samples": len(samples),
        "dimensions": len(dims),
        "filled": merged["deep_dims"]["filled"],
        "missing": merged["deep_dims"]["missing"],
        "calls": 1,
        "total_tokens": int(usage.get("total_tokens") or 0),
    }
    return merged, report
