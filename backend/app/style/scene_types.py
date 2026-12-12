# -*- coding: utf-8 -*-
"""参考书场景类型的**自动发现**：不用固定场景清单。

## 为什么

旧版 `rule_cards._SCENE_HINTS` 是手写的固定场景词（吃饭/小卖部/医院/车站…），
换到科幻、玄幻、诡异题材立刻失效。用户口径（2026-12-11）：

> 覆盖场景应该由模型调查得出，而不是固定的；整个项目是 AI agent 特化的
> 小说生成 harness，一切应该配合内部 agent 动态自更新。

本模块就是场景层的「模型调查 → 数据验证 → 采纳」闭环：

1. `discover_scene_types()`：把参考书的故事底图场景样本给模型，让它归纳
   **这本书自己的** 8–15 个场景类型（名称/定义/线索/例子），不给候选清单。
2. `verify_scene_types()`：用 BM25 把每个场景归到最匹配的类型，检查覆盖率
   与空类型；覆盖率不够就不采纳（不靠拍脑袋）。
3. `save_scene_types()` / `load_scene_types()`：书级落库，供规则卡 scope 归一
   与生成时场景检索复用。

## 与维度自生成的关系

维度发现（`dimension_discovery.py`）解决「写什么手法」，场景类型解决
「这类场面怎么写」。两者都是模型从语料长出来的增量，不写死清单；规则卡
的 `scope.scenes` 归一到场景类型上，生成时按当前章场景分类检索。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter, defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import StyleRuleCard, StyleRuleUsage, StyleSceneType
from app.retrieval.bm25 import bm25_scores
from app.style.story_map import load_story_map

logger = logging.getLogger(__name__)

#: 一次发现最多保留多少个场景类型。
MAX_SCENE_TYPES = 15

#: 少于这个数说明模型没认真归纳，验证会直接判不通过。
MIN_SCENE_TYPES = 5

#: 送给模型的场景样本数（均匀抽样，覆盖全书）。
MAX_SAMPLE_SCENES = 40

#: 场景覆盖率低于这个值就不采纳（0–1）。
MIN_COVERAGE = 0.6

#: 空类型（一个场景都没匹配上）允许的比例。
MAX_EMPTY_RATIO = 0.25

#: 单个类型 top-1 占比超过这个值就视为宽类型，需要拆分。
MAX_TYPE_SHARE = 0.25

#: 低频场景类型的自动淘汰门槛：按生成端 hit/miss 反馈，不按 BM25 命中硬删。
PRUNE_MIN_OBSERVATIONS = 10
PRUNE_MAX_HIT_RATE = 0.15
PRUNE_MAX_SCENE_SHARE = 0.02
PRUNE_MAX_SCENES = 3


def _json(raw: str) -> dict:
    text = str(raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|```$", "", text, flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        parsed = json.loads(text[start:end + 1])
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _sample_scenes(scenes: list[dict], limit: int = MAX_SAMPLE_SCENES) -> list[dict]:
    """全书均匀抽样，避免只看开头。"""
    if len(scenes) <= limit:
        return scenes
    step = len(scenes) / limit
    return [scenes[min(len(scenes) - 1, int(i * step))] for i in range(limit)]


def _scene_line(scene: dict) -> str:
    preview = str(scene.get("preview") or "").strip()
    reason = str(scene.get("boundary_reason") or "").strip()
    return (
        f"第{scene.get('chapter_no')}章｜{scene.get('chars')}字｜"
        f"对白{scene.get('dialogue')}%｜{reason}｜{preview}"
    )


def build_discovery_prompt(novel_id: int, payload: dict) -> tuple[str, str]:
    """构造「自由归纳场景类型」prompt：不给候选清单，只给场景样本。"""
    scenes = _sample_scenes(list(payload.get("scenes") or []))
    system = (
        "你是资深中文小说编辑。下面是一本参考书的场景样本。\n\n"
        "任务：归纳**这本书自己的场景类型**，不是通用模板，也不要按题材套清单。\n"
        "命名要求（很重要）：\n"
        "1. 用「场景类型」而不是剧情概括/人物关系：写「在哪里、人物在做什么」"
        "（如「小卖部日常」「校园课堂」「车站离别」「深夜独处」「医院走廊」）；\n"
        "2. 名称/定义/线索里**不要出现具体人物名、地名、组织名**；"
        "用「主角/长辈/同学/店主」这类角色词；\n"
        "3. 每个类型必须能迁移到同题材的另一本书；只有这本书才成立的类型不要提；\n"
        "4. 每个类型必须能覆盖样本里的一类场景（至少 2 个样本，且不是同一段剧情）；\n"
        "5. 名称 2–8 个字；定义写清「这类场景里通常发生什么、人物在做什么」；\n"
        "6. 线索给 3–6 个可识别词（地点/物件/动作/时间/情绪）；\n"
        "7. 例子给 2 个样本里的场景预览，逐字摘抄，不要改写。\n\n"
        f"数量 8–{MAX_SCENE_TYPES} 个；宁缺毋滥。\n"
        "只输出 JSON："
        '{"场景类型":[{"名称":"...","定义":"...","线索":["..."],"例子":["..."]}]}'
    )
    user = "\n".join([
        f"参考书 novel_id={novel_id}",
        "【场景样本】",
        "\n".join(_scene_line(scene) for scene in scenes),
        "请按上述格式输出 JSON。",
    ])
    return system, user


def parse_scene_types(raw: str) -> list[dict]:
    """解析模型输出；垃圾输入返回空列表，不抛异常。"""
    data = _json(raw)
    items = data.get("场景类型")
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("名称") or item.get("name") or "").strip("，。；、 ")
        definition = str(item.get("定义") or item.get("definition") or "").strip()
        if not (2 <= len(name) <= 12) or not definition:
            continue
        key = re.sub(r"\s+", "", name)
        if key in seen:
            continue
        seen.add(key)
        cues = item.get("线索") or item.get("cues")
        if isinstance(cues, str):
            cues = [cues]
        cues = [
            str(cue).strip() for cue in (cues or [])
            if str(cue).strip()
        ][:8]
        examples = item.get("例子") or item.get("examples")
        if isinstance(examples, str):
            examples = [examples]
        examples = [
            str(example).strip() for example in (examples or [])
            if str(example).strip()
        ][:3]
        out.append({
            "name": name,
            "definition": definition,
            "cues": cues,
            "examples": examples,
        })
        if len(out) >= MAX_SCENE_TYPES:
            break
    return out


def discover_scene_types(provider, novel_id: int, payload: dict) -> list[dict]:
    """让模型读场景样本，归纳这本书自己的场景类型。"""
    if provider is None:
        return []
    try:
        system, user = build_discovery_prompt(novel_id, payload)
        raw = provider.chat(system, user)
    except Exception as exc:  # noqa: BLE001 —— 发现失败不阻断归纳
        logger.warning("场景类型发现失败 novel=%s: %s", novel_id, exc)
        return []
    return parse_scene_types(raw)


def _type_doc(item: dict) -> str:
    return " ".join([
        str(item.get("name") or ""),
        str(item.get("definition") or ""),
        " ".join(item.get("cues") or []),
    ]).strip()


def verify_scene_types(types: list[dict], scenes: list[dict]) -> dict:
    """数据验证：每个场景能否归到某个类型，覆盖率与空类型比例。

    不调 LLM：BM25 把场景分到类型，覆盖率是**可复核**的数字。
    """
    if len(types) < MIN_SCENE_TYPES or not scenes:
        return {
            "passed": False,
            "coverage": 0.0,
            "empty_types": [],
            "reason": "类型太少或没有场景样本",
        }
    docs = [_type_doc(item) for item in types]
    matched = 0
    top_counter: Counter = Counter()
    for scene in scenes:
        scores = bm25_scores(_scene_line(scene), docs)
        if not scores:
            continue
        best = max(range(len(scores)), key=lambda i: scores[i])
        if scores[best] > 0:
            matched += 1
            top_counter[types[best]["name"]] += 1
    coverage = matched / max(1, len(scenes))
    empty = [
        item["name"] for item in types
        if top_counter[item["name"]] == 0
    ]
    top_share = (
        max(top_counter.values()) / max(1, len(scenes))
        if top_counter else 0.0
    )
    broad = [
        item["name"] for item in types
        if top_counter[item["name"]] / max(1, len(scenes)) > MAX_TYPE_SHARE
    ]
    passed = (
        coverage >= MIN_COVERAGE
        and len(empty) <= max(1, int(len(types) * MAX_EMPTY_RATIO))
    )
    return {
        "passed": passed,
        "coverage": round(coverage, 3),
        "empty_types": empty,
        "type_hits": dict(top_counter),
        "top_share": round(top_share, 3),
        "broad_types": broad,
        "reason": "" if passed else "覆盖率不足或空类型过多",
    }


def _type_id(name: str) -> str:
    return "scene_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:16]


def save_scene_types(
    db: Session, novel_id: int, types: list[dict], verification: dict,
) -> int:
    """整本替换：旧类型删掉，写这一轮发现的结果。"""
    db.query(StyleSceneType).filter(StyleSceneType.novel_id == novel_id).delete()
    written = 0
    for item in types:
        db.add(StyleSceneType(
            novel_id=novel_id,
            type_id=_type_id(item["name"]),
            name=item["name"],
            definition=item.get("definition") or "",
            cues=item.get("cues") or [],
            examples=item.get("examples") or [],
            source={
                "kind": "discovered",
                "coverage": verification.get("coverage"),
                "passed": verification.get("passed"),
                "empty_types": verification.get("empty_types") or [],
            },
            status="active" if verification.get("passed") else "weak",
        ))
        written += 1
    db.commit()
    return written


def load_scene_types(db: Session, novel_id: int) -> list[StyleSceneType]:
    return list(db.scalars(
        select(StyleSceneType)
        .where(
            StyleSceneType.novel_id == novel_id,
            StyleSceneType.status == "active",
        )
        .order_by(StyleSceneType.id)
    ).all())


def ensure_scene_types(
    db: Session, novel_id: int, provider=None, *, force: bool = False,
) -> list[StyleSceneType]:
    """取这本书的场景类型；没有就现场发现并验证。失败返回空列表。"""
    existing = load_scene_types(db, novel_id)
    if existing and not force:
        return existing
    payload = load_story_map(db, novel_id) or {}
    scenes = list(payload.get("scenes") or [])
    if not scenes:
        return existing
    types = discover_scene_types(provider, novel_id, payload)
    if not types:
        return existing
    verification = verify_scene_types(types, scenes)
    # 新一轮验证没过、但旧类型还在：保留旧的 active 类型，不用弱结果覆盖。
    if not verification.get("passed") and existing:
        logger.info(
            "场景类型重发现未通过，保留旧类型 novel=%s coverage=%s empty=%s",
            novel_id, verification.get("coverage"), verification.get("empty_types"),
        )
        return existing
    save_scene_types(db, novel_id, types, verification)
    if not verification.get("passed"):
        logger.info(
            "场景类型验证未通过 novel=%s coverage=%s empty=%s",
            novel_id, verification.get("coverage"), verification.get("empty_types"),
        )
    return load_scene_types(db, novel_id)


def merge_scene_type(
    db: Session,
    novel_id: int,
    source_name: str,
    target_name: str | None,
) -> bool:
    """把 source 场景类型并入 target；target 为空则直接删除。

    只改类型表与规则 scope，不重算故事底图（场景分类是运行时 BM25）。
    用于清理只有 1–2 个样本、或线索过宽导致命中几百章的「垃圾桶类型」。
    """
    source = db.scalars(
        select(StyleSceneType).where(
            StyleSceneType.novel_id == novel_id,
            StyleSceneType.name == source_name,
        )
    ).first()
    if source is None:
        return False
    if target_name:
        target = db.scalars(
            select(StyleSceneType).where(
                StyleSceneType.novel_id == novel_id,
                StyleSceneType.name == target_name,
            )
        ).first()
        if target is None:
            return False
        target.cues = list(dict.fromkeys(
            list(target.cues or []) + list(source.cues or [])
        ))[:12]
        target.examples = list(dict.fromkeys(
            list(target.examples or []) + list(source.examples or [])
        ))[:6]
    cards = db.scalars(
        select(StyleRuleCard).where(StyleRuleCard.project_id == 0)
    ).all()
    for card in cards:
        card_source = card.source if isinstance(card.source, dict) else {}
        try:
            card_novel = int(card_source.get("novel_id") or 0)
        except (TypeError, ValueError):
            card_novel = 0
        if card_novel != int(novel_id):
            continue
        scope = dict(card.scope) if isinstance(card.scope, dict) else {}
        scenes = list(scope.get("scenes") or [])
        if source_name not in scenes:
            continue
        if target_name:
            scope["scenes"] = [
                target_name if name == source_name else name
                for name in scenes
            ]
            card.scope = scope
        else:
            remaining = [name for name in scenes if name != source_name]
            if remaining:
                scope["scenes"] = remaining
                card.scope = scope
            else:
                db.delete(card)
    db.delete(source)
    db.commit()
    return True


def build_split_prompt(
    novel_id: int, parent: StyleSceneType, scenes: list[dict],
) -> tuple[str, str]:
    """构造「把一个宽类型拆成子类型」的 prompt。"""
    sample = _sample_scenes(list(scenes), limit=30)
    system = (
        "你是资深中文小说编辑。下面是一类场景的样本，当前类型名是"
        f"「{parent.name}」，定义：{parent.definition or ''}。\n\n"
        "这类场景太宽，命中了很多不同场面。请把它拆成 2–3 个更具体的子类型。\n"
        "要求：\n"
        "1. 子类型名 2–8 个字，用「在哪里、人物在做什么」命名；\n"
        "2. 名称/定义/线索里不要出现具体人物名、地名、组织名；\n"
        "3. 每个子类型至少覆盖 3 个样本，且子类型之间要有区分度；\n"
        "4. 例子逐字摘抄样本里的场景预览，不要改写。\n\n"
        "只输出 JSON："
        '{"场景类型":[{"名称":"...","定义":"...","线索":["..."],"例子":["..."]}]}'
    )
    user = "\n".join([
        f"参考书 novel_id={novel_id}",
        "【场景样本】",
        "\n".join(_scene_line(scene) for scene in sample),
        "请按上述格式输出 JSON。",
    ])
    return system, user


def _verify_split(children: list[dict], scenes: list[dict]) -> dict:
    """拆分子类型的验证：覆盖率 + 每个子类型至少有一个场景。"""
    if len(children) < 2 or not scenes:
        return {"passed": False, "coverage": 0.0, "reason": "子类型不足"}
    docs = [_type_doc(item) for item in children]
    hits: Counter = Counter()
    matched = 0
    for scene in scenes:
        scores = bm25_scores(_scene_line(scene), docs)
        if not scores:
            continue
        best = max(range(len(scores)), key=lambda i: scores[i])
        if scores[best] > 0:
            matched += 1
            hits[children[best]["name"]] += 1
    coverage = matched / max(1, len(scenes))
    empty = [item["name"] for item in children if hits[item["name"]] == 0]
    passed = coverage >= MIN_COVERAGE and not empty
    return {
        "passed": passed,
        "coverage": round(coverage, 3),
        "empty_types": empty,
        "type_hits": dict(hits),
        "reason": "" if passed else "覆盖率不足或存在空子类型",
    }


def split_scene_type(
    db: Session,
    novel_id: int,
    type_name: str,
    provider,
    *,
    max_children: int = 3,
) -> dict:
    """把过宽的场景类型拆成 2–3 个子类型（模型提议 + BM25 验证）。

    成功后：
    1. 写子类型，删父类型；
    2. 原来 scope 指向父类型的规则卡，按「规则文本 + 正例证据」重新归类到子类型；
    3. 返回子类型名与重映射的卡数，供后续定向补卡。
    """
    types = load_scene_types(db, novel_id)
    parent = next((item for item in types if item.name == type_name), None)
    if parent is None:
        return {"status": "missing", "type": type_name}
    scenes: list[dict] = []
    for scene in (load_story_map(db, novel_id) or {}).get("scenes") or []:
        hits = classify_text(_scene_line(scene), types, top_k=1)
        if hits and hits[0][0].name == type_name:
            scenes.append(scene)
    if len(scenes) < 4:
        return {"status": "too_few_scenes", "type": type_name, "scenes": len(scenes)}
    if provider is None:
        return {"status": "no_provider", "type": type_name}
    try:
        system, user = build_split_prompt(novel_id, parent, scenes)
        raw = provider.chat(system, user)
    except Exception as exc:  # noqa: BLE001 - 拆分失败保留父类型
        logger.warning("场景类型拆分失败 novel=%s type=%s: %s", novel_id, type_name, exc)
        return {"status": "model_failed", "type": type_name}
    existing_names = {item.name for item in types if item.name != type_name}
    children = [
        item for item in parse_scene_types(raw)
        if item["name"] not in existing_names
    ][:max_children]
    if len(children) < 2:
        return {"status": "too_few_children", "type": type_name}
    verification = _verify_split(children, scenes)
    if not verification.get("passed"):
        return {
            "status": "verify_failed",
            "type": type_name,
            "verification": verification,
        }
    child_rows: list[StyleSceneType] = []
    for item in children:
        row = StyleSceneType(
            novel_id=novel_id,
            type_id=_type_id(item["name"]),
            name=item["name"],
            definition=item.get("definition") or "",
            cues=item.get("cues") or [],
            examples=item.get("examples") or [],
            source={
                "kind": "split",
                "parent": type_name,
                "coverage": verification.get("coverage"),
                "passed": True,
            },
            status="active",
        )
        db.add(row)
        child_rows.append(row)
    db.flush()

    cards = db.scalars(
        select(StyleRuleCard).where(StyleRuleCard.project_id == 0)
    ).all()
    remapped = 0
    for card in cards:
        source = card.source if isinstance(card.source, dict) else {}
        try:
            card_novel = int(source.get("novel_id") or 0)
        except (TypeError, ValueError):
            card_novel = 0
        if card_novel != int(novel_id):
            continue
        scope = dict(card.scope) if isinstance(card.scope, dict) else {}
        scenes_in_card = list(scope.get("scenes") or [])
        if type_name not in scenes_in_card:
            continue
        evidence = source.get("evidence") if isinstance(source.get("evidence"), dict) else {}
        query = f"{card.text} {evidence.get('high') or ''}"
        hits = classify_text(query, child_rows, top_k=1)
        others = [name for name in scenes_in_card if name != type_name]
        new_names = [hits[0][0].name] if hits else []
        scope["scenes"] = list(dict.fromkeys(new_names + others))[:2]
        card.scope = scope
        remapped += 1

    db.delete(parent)
    db.commit()
    return {
        "status": "split",
        "type": type_name,
        "children": [item["name"] for item in children],
        "scenes": len(scenes),
        "coverage": verification.get("coverage"),
        "cards_remapped": remapped,
    }


def _type_doc_of(item) -> str:
    """类型文档：同时兼容 dict 与 StyleSceneType。"""
    if isinstance(item, dict):
        return _type_doc(item)
    return " ".join([
        str(getattr(item, "name", "") or ""),
        str(getattr(item, "definition", "") or ""),
        " ".join(getattr(item, "cues", None) or []),
    ]).strip()


def _type_hits(types: list, scenes: list[dict]) -> Counter:
    """BM25 把每个场景归到 top-1 类型，返回每个类型的场景数。"""
    if not types or not scenes:
        return Counter()
    docs = [_type_doc_of(item) for item in types]
    counts: Counter = Counter()
    for scene in scenes:
        scores = bm25_scores(_scene_line(scene), docs)
        if not scores:
            continue
        best = max(range(len(scores)), key=lambda i: scores[i])
        if scores[best] > 0:
            counts[types[best].name] += 1
    return counts


def _card_novel_id(card: StyleRuleCard) -> int:
    source = card.source if isinstance(card.source, dict) else {}
    try:
        return int(source.get("novel_id") or 0)
    except (TypeError, ValueError):
        return 0


def auto_split_broad_types(
    db: Session,
    novel_id: int,
    provider,
    *,
    max_share: float = MAX_TYPE_SHARE,
    max_splits: int = 2,
) -> list[dict]:
    """把 top-1 占比超过 max_share 的宽类型自动拆分，最多拆 max_splits 个。

    用于无限流/大杂烩这类场景特别多的书：一个类型吃掉太多场景时，先拆再补卡，
    避免检索总命中同一个宽类型。拆分失败的类型会被跳过，不影响其他类型。
    """
    results: list[dict] = []
    skipped: set[str] = set()
    for _ in range(max(1, int(max_splits))):
        types = load_scene_types(db, novel_id)
        scenes = list((load_story_map(db, novel_id) or {}).get("scenes") or [])
        if len(types) < 2 or not scenes:
            break
        counts = _type_hits(types, scenes)
        broad = [
            item for item in types
            if item.name not in skipped
            and counts[item.name] / max(1, len(scenes)) > max_share
            and counts[item.name] >= 4
        ]
        if not broad:
            break
        broad.sort(key=lambda item: -counts[item.name])
        target = broad[0]
        result = split_scene_type(db, novel_id, target.name, provider)
        results.append(result)
        if result.get("status") != "split":
            skipped.add(target.name)
    return results


def prune_scene_types_by_usage(
    db: Session,
    novel_id: int,
    *,
    min_observations: int = PRUNE_MIN_OBSERVATIONS,
    max_hit_rate: float = PRUNE_MAX_HIT_RATE,
    max_scene_share: float = PRUNE_MAX_SCENE_SHARE,
    max_scenes: int = PRUNE_MAX_SCENES,
) -> list[dict]:
    """按生成端 hit/miss 反馈淘汰低频场景类型（status → weak，不删数据）。

    条件必须同时成立：
    1. 不是拆分子类型（拆分是有意保留的细分）；
    2. 该类型 active 卡的 hit+miss 观测 >= `min_observations`；
    3. 执行率 hits/(hits+misses) < `max_hit_rate`；
    4. 场景占比 < `max_scene_share` 或场景数 <= `max_scenes`。

    没有使用反馈、或类型没有 active 卡时不动：0 卡的洞走定向补卡，
    不靠 BM25 命中硬删（BM25 top-1 有噪声，会误删低频但关键的场景）。
    """
    types = load_scene_types(db, novel_id)
    if not types:
        return []
    scenes = list((load_story_map(db, novel_id) or {}).get("scenes") or [])
    if not scenes:
        return []
    counts = _type_hits(types, scenes)
    total = max(1, len(scenes))

    cards = [
        card for card in db.scalars(
            select(StyleRuleCard).where(
                StyleRuleCard.project_id == 0,
                StyleRuleCard.status == "active",
            )
        ).all()
        if _card_novel_id(card) == int(novel_id)
    ]
    by_type: dict[str, list[StyleRuleCard]] = defaultdict(list)
    for card in cards:
        for scene in (card.scope or {}).get("scenes") or []:
            by_type[str(scene)].append(card)
    usage = {
        row.card_id: row
        for row in db.scalars(select(StyleRuleUsage)).all()
    }

    targets: list[dict] = []
    for item in types:
        source = item.source if isinstance(item.source, dict) else {}
        if source.get("kind") == "split":
            continue
        type_cards = by_type.get(item.name) or []
        if not type_cards:
            continue
        hits = sum(
            int(getattr(usage.get(card.card_id), "hits", 0) or 0)
            for card in type_cards
        )
        misses = sum(
            int(getattr(usage.get(card.card_id), "misses", 0) or 0)
            for card in type_cards
        )
        observations = hits + misses
        if observations < min_observations:
            continue
        hit_rate = hits / observations
        share = counts[item.name] / total
        if hit_rate >= max_hit_rate:
            continue
        if share >= max_scene_share and counts[item.name] > max_scenes:
            continue
        targets.append({
            "name": item.name,
            "hits": hits,
            "misses": misses,
            "hit_rate": round(hit_rate, 3),
            "scenes": counts[item.name],
            "scene_share": round(share, 4),
        })

    if not targets:
        return []
    retired_names = {item["name"] for item in targets}
    retired_cards: Counter = Counter()
    for card in cards:
        scenes_in_card = [
            str(name) for name in (card.scope or {}).get("scenes") or []
        ]
        if scenes_in_card and not set(scenes_in_card) <= retired_names:
            continue
        card.status = "weak"
        for name in scenes_in_card:
            retired_cards[name] += 1
    for item in types:
        if item.name in retired_names:
            item.status = "weak"
    db.commit()
    return [
        {**item, "cards": retired_cards[item["name"]]}
        for item in targets
    ]


def classify_text(
    text: str, types: list[StyleSceneType], *, top_k: int = 2,
) -> list[tuple[StyleSceneType, float]]:
    """把一段文本（章纲/场景预览）归到这本书的场景类型。"""
    if not text or not types:
        return []
    docs = [
        " ".join([
            item.name,
            item.definition or "",
            " ".join(item.cues or []),
        ])
        for item in types
    ]
    scores = bm25_scores(text, docs)
    ranked = sorted(zip(types, scores), key=lambda pair: -pair[1])
    return [(item, score) for item, score in ranked[:top_k] if score > 0]


def normalize_scope_scenes(
    text: str,
    types: list[StyleSceneType],
    *,
    fallback: list[str] | None = None,
    top_k: int = 2,
) -> list[str]:
    """把规则里的场景词归一到这本书的场景类型。

    模型归纳时可能写「王莺莺与程霜绑人」这种章节专属场景；这里用 BM25
    映射到通用类型（「重逢」「冲突」），映射不到才保留原词。
    """
    hits = classify_text(text, types, top_k=top_k)
    names = [item.name for item, _ in hits]
    if names:
        return names
    return [str(x).strip() for x in (fallback or []) if str(x).strip()][:top_k]


def canonicalize_scope_scenes(
    model_scenes: list[str] | None,
    types: list[StyleSceneType],
    *,
    rule_text: str = "",
    top_k: int = 2,
) -> list[str]:
    """把模型选的场景词归一到这本书的场景类型名。

    模型归纳时已经按提示从类型清单里选过；这里只做别名归一
    （「小卖部」→「小卖部日常」）。只有模型写的词一个都对不上时才用
    BM25 兜底；模型明确不选场景（规则适用全书）时保持空，不强行分配。
    """
    raw = [str(x).strip() for x in (model_scenes or []) if str(x).strip()]
    if not raw or not types:
        return []
    by_norm = {re.sub(r"\s+", "", item.name): item.name for item in types}
    matched: list[str] = []
    unmatched: list[str] = []
    for word in raw:
        key = re.sub(r"\s+", "", word)
        name = by_norm.get(key)
        if name is None:
            for norm, candidate in by_norm.items():
                if key and (key in norm or norm in key):
                    name = candidate
                    break
        if name:
            if name not in matched:
                matched.append(name)
        else:
            unmatched.append(word)
    if matched:
        return matched[:top_k]
    if not unmatched:
        return []
    return normalize_scope_scenes(
        " ".join(unmatched + [rule_text]), types, top_k=top_k,
    )
