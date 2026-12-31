# -*- coding: utf-8 -*-
"""规则卡：把项目 shortlist 规则变成可按场景检索的卡。

- `build_cards_for_project`：从 `style_narrative.rules` 抽卡，写 `style_rule_cards`
- `retrieve_cards`：按当前章大纲/场景 BM25 检索 top-k
- `render_cards_block`：渲染成 user prompt 的动态块

卡不是新规则，只是原规则的索引；不改写、不删除原 rules。
"""
from __future__ import annotations

import hashlib
import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import Project, StyleRuleCard
from app.retrieval.bm25 import bm25_scores
from app.style.narrative_dimensions import CHARACTER_VOICE_DIMENSION, DEPRECATED_DIMENSIONS

#: 书级规则卡的 `project_id`：P2 归纳卡按参考书共享，不再绑在跑归纳的项目上。
#: 生成时按项目 `reference_novel_ids` 过滤，只有引用该书的项目才检索得到。
BOOK_CARD_PROJECT_ID = 0

#: 不抽卡的维度：角色声音/漂移分析是参考书专属信息（含参考书人名），
#: 高频场景模板是已停用的剧情摘要；三者进动态块都会泄漏或空转。
_SKIP_DIMS = {
    CHARACTER_VOICE_DIMENSION,
    "文风漂移分析",
    "文笔量化审计",
    *DEPRECATED_DIMENSIONS,
}

#: 场景关键词 → 规则卡 scope。命中即给该卡打上场景标签。
_SCENE_HINTS: dict[str, tuple[str, ...]] = {
    "吃饭": ("碗", "筷", "饭桌", "嚼", "咽", "夹菜", "盛饭"),
    "小卖部": ("柜台", "货架", "小卖部", "冰柜", "零钱"),
    "医院": ("医院", "医生", "手术", "病房", "化疗", "挂号"),
    "车站": ("车站", "站台", "中巴", "火车", "行李", "候车"),
    "告别": ("告别", "离开", "回头", "最后一面", "送行"),
    "重逢": ("重逢", "久别", "多年没见", "回来"),
    "争吵": ("吵", "骂", "吼", "翻脸", "争执"),
    "沉默": ("沉默", "没说话", "不说话", "安静", "停住"),
    "雨": ("雨", "伞", "淋湿"),
    "夜": ("夜里", "晚上", "月光", "路灯", "天黑"),
    "电话": ("电话", "听筒", "手机", "短信"),
    "走路": ("巷子", "街道", "脚步", "路口"),
}

#: 维度 → 默认场景。只给「文本里没命中任何场景词」的卡一个弱兜底；
#: 不再给多场景（否则所有「场景构建」卡都同时命中医院/车站，scope 加分失真）。
_DIM_SCENES: dict[str, tuple[str, ...]] = {
    "对白风格": ("沉默",),
    "节奏控制": ("走路",),
}

#: 检索多样性最低配额：防止纯 BM25 把某一维（尤其对白）全部挤出 top-k。
#: k 足够时至少保留这些；若某维没有 active 卡则跳过。不改总名额与每维上限。
_MIN_DIM_QUOTA: dict[str, int] = {
    "对白风格": 2,
    "人物描写手法": 1,
    "节奏控制": 1,
}


#: 纯评价词：出现越多越像「正确的废话」，不是可执行写法。
_EVAL_WORDS = (
    "合理", "自然", "细腻", "生动", "丰富", "恰当", "流畅", "紧凑", "张弛",
    "符合", "增强", "提升", "突出", "鲜明", "深刻", "巧妙", "得当", "到位",
    "多样", "真实感", "代入感", "节奏感", "感染力", "引人入胜",
)

#: 可操作词：句式、标点、数量、删改动作。至少命中一个才算「能照着写」。
_ACTION_WORDS = (
    "不写", "删", "改成", "换成", "落在", "停在", "先", "再", "最后",
    "不要", "避免", "只", "短句", "长句", "对白", "段落", "句号", "逗号",
    "省略号", "破折号", "字", "句", "段", "%", "起段", "收尾", "开头",
)

#: 主题词：只说明「写什么」，不说明「怎么写」；单独出现不算可执行。
_TOPIC_WORDS = (
    "写", "看", "听", "闻", "摸", "说", "问", "答", "喊", "笑", "哭",
    "动作", "神态", "环境", "细节", "物件", "声音", "颜色", "光", "味道",
)


def _is_executable(text: str) -> bool:
    """规则是否可执行：必须含可操作词，且不是纯评价句。

    - 没有可操作词 → weak（「通过环境描写展现心境」这类只说了写什么）；
    - 评价词 >1 且主题词 <2 → weak（「生动刻画人物形象」）。
    """
    if len(text) < 12:
        return False
    eval_hits = sum(1 for word in _EVAL_WORDS if word in text)
    action_hits = sum(1 for word in _ACTION_WORDS if word in text)
    topic_hits = sum(1 for word in _TOPIC_WORDS if word in text)
    if action_hits == 0:
        return False
    return eval_hits <= 1 or topic_hits >= 2


def _text(item) -> str:
    if isinstance(item, dict):
        raw = str(item.get("rule") or item.get("text") or "").strip()
    else:
        raw = str(item or "").strip()
    # 规则正文可能带「（证据：原文）」。证据含参考书人物/情节，进动态块会泄漏，
    # 卡只保留可执行的规则句。
    return re.sub(r"[（(]证据[:：].*?[）)]", "", raw, flags=re.S).strip()


def _infer_scope(text: str, dim: str) -> dict:
    scenes = [
        scene for scene, words in _SCENE_HINTS.items()
        if any(word in text for word in words)
    ]
    if not scenes:
        scenes = list(_DIM_SCENES.get(dim) or [])
    beat = ""
    for key in ("高潮", "铺垫", "结尾", "开头", "过渡"):
        if key in text:
            beat = key
            break
    characters = [
        name for name in ("外婆", "母亲", "父亲", "孩子", "姑娘", "老头")
        if name in text
    ]
    return {"scenes": scenes[:4], "beat": beat, "characters": characters[:3]}


def build_cards_for_project(db: Session, project: Project) -> int:
    """从项目 shortlist 抽卡并重建；返回写入的卡数。

    每次重建前先清空该项目旧卡：卡 id 按规则文本算，规则文本剥掉证据后
    id 会变；不清理会同时留下「带证据的旧卡」和「不带证据的新卡」。
    """
    profile = getattr(project, "style_narrative", None) or {}
    rules = profile.get("rules") if isinstance(profile, dict) else None
    if not isinstance(rules, dict):
        return 0
    db.execute(delete(StyleRuleCard).where(
        StyleRuleCard.project_id == project.id,
        # 只重建「从 shortlist 抽的旧卡」；P2 归纳卡（ind_）与手工卡（manual_）
        # 由各自流程维护。
        StyleRuleCard.card_id.notlike("ind_%"),
        StyleRuleCard.card_id.notlike("manual_%"),
    ))
    written = 0
    # 同一维、同一文本可能在档案里重复（跨片合并 / 补维回填都会产生），
    # 卡 id 按「维度 + 文本」算，重复条目会算出同一个 id 并撞唯一约束。
    # 必须在写库前按 id 去重，而不是指望数据库报错。
    seen: set[str] = set()
    try:
        for dim, items in rules.items():
            if not isinstance(items, list) or dim in _SKIP_DIMS:
                continue
            for item in items:
                text = _text(item)
                if len(text) < 6:
                    continue
                card_id = hashlib.sha1(
                    f"{dim}\x00{text}".encode("utf-8")
                ).hexdigest()[:20]
                if card_id in seen:
                    continue
                seen.add(card_id)
                scope = _infer_scope(text, dim)
                source = {}
                if isinstance(item, dict):
                    source = {
                        "novel_id": item.get("novel_id"),
                        "chapter_no": item.get("chapter_no"),
                        "evidence_chapter_no": item.get("evidence_chapter_no"),
                    }
                db.add(StyleRuleCard(
                    project_id=project.id,
                    card_id=card_id,
                    dim=dim,
                    text=text,
                    scope=scope,
                    source=source,
                    # 纯评价句（「悬念回收合理，符合情节发展」）标 weak，不进检索。
                    status="active" if _is_executable(text) else "weak",
                ))
                written += 1
        db.commit()
    except Exception:
        # 建卡是增强：失败要把 session 恢到可用状态，不能留给调用方
        # 一个 PendingRollback 的坏会话（生成链路会被它拖成 500）。
        db.rollback()
        raise
    return written


def _project_novel_ids(db: Session, project_id: int) -> set[int]:
    """项目引用的参考书 id（用于过滤书级归纳卡）。"""
    project = db.get(Project, project_id)
    out: set[int] = set()
    for value in (getattr(project, "reference_novel_ids", None) or []):
        try:
            out.add(int(value))
        except (TypeError, ValueError):
            continue
    return out


def _card_allowed(card: StyleRuleCard, allowed: set[int]) -> bool:
    """书级卡只给引用该书的项目；项目自己的旧卡不受影响。"""
    if card.card_id.startswith("manual_"):
        return True
    source = card.source if isinstance(card.source, dict) else {}
    novel_id = source.get("novel_id")
    if novel_id is None:
        return True
    try:
        novel_id = int(novel_id)
    except (TypeError, ValueError):
        return True
    if allowed:
        return novel_id in allowed
    # 项目没有参考语料：书级归纳卡不参与；项目自己的旧卡仍可用。
    return card.project_id != BOOK_CARD_PROJECT_ID


def retrieve_cards(
    db: Session,
    project_id: int,
    query: str,
    *,
    k: int = 8,
    max_per_dim: int = 3,
) -> list[StyleRuleCard]:
    """按当前章大纲检索规则卡：BM25 + 场景命中加分 + 每维上限。

    同时读「项目自己的卡」与「书级归纳卡（project_id=0）」，后者按项目
    引用的参考书过滤；没有参考语料的项目不会拿到书级卡。
    """
    allowed = _project_novel_ids(db, project_id)
    cards = [
        card for card in db.scalars(
            select(StyleRuleCard).where(
                StyleRuleCard.project_id.in_([project_id, BOOK_CARD_PROJECT_ID]),
                StyleRuleCard.status == "active",
            )
        ).all()
        if card.dim not in _SKIP_DIMS and _card_allowed(card, allowed)
    ]
    if not cards:
        return []
    query = str(query or "").strip()
    if not query:
        return cards[:k]
    # 场景类型由模型从参考书里发现（不是固定清单）：先把当前章大纲归到
    # 这本书自己的场景类型，再给 scope 命中的卡加分。没有发现类型时退回
    # 原来的「场景词直接出现在 query 里」。
    matched_types: set[str] = set()
    try:
        from app.style.scene_types import classify_text, load_scene_types

        scene_types = []
        for novel_id in allowed:
            scene_types.extend(load_scene_types(db, novel_id))
        if scene_types:
            # top_k=3：只取 top-2 时，一个宽类型 + 一个无卡类型就会把章节的
            # 场景名额占满（实测青梅第 130 章因此找不到任何场景匹配卡）。
            matched_types = {
                item.name
                for item, _ in classify_text(query, scene_types, top_k=3)
            }
    except Exception:  # noqa: BLE001 —— 场景类型是增强，失败退回旧加分
        matched_types = set()

    docs = [
        f"{card.text} {' '.join((card.scope or {}).get('scenes') or [])}"
        for card in cards
    ]
    raw = bm25_scores(query, docs)
    max_raw = max(raw) or 1.0
    # 生成后反馈：持续没被正文执行的卡权重会降到 0.6，慢慢沉出 top-8。
    try:
        from app.style.rule_feedback import load_rule_weights

        weights = load_rule_weights(db, [card.card_id for card in cards])
    except Exception:  # noqa: BLE001 - 反馈权重是增强，读不到按 1.0
        weights = {}
    ranked: list[tuple[float, StyleRuleCard]] = []
    for card, score in zip(cards, raw):
        bonus = 0.0
        for scene in (card.scope or {}).get("scenes") or []:
            if scene and scene in matched_types:
                bonus += 1.2
            elif scene and scene in query:
                bonus += 0.8
        # 节拍卡按剧情位置加分：章纲里出现「爆发/余波/新钩子」等步骤词时，
        # 对应的节拍卡优先进入 top-8。
        beat = str((card.scope or {}).get("beat") or "").strip()
        if beat and beat in query:
            bonus += 0.6
        weight = float(weights.get(card.card_id, 1.0))
        ranked.append(((score / max_raw + bonus) * weight, card))
    ranked.sort(key=lambda pair: -pair[0])

    # 手工卡（manual_）是作者显式要求的硬约束，优先占位、不参与 BM25 竞争；
    # BM25 只补剩余名额，避免「对白归属」这类规则被 top-k 挤掉。
    manual = [card for card in cards if card.card_id.startswith("manual_")][:3]
    picked: list[StyleRuleCard] = list(manual)
    per_dim: dict[str, int] = {}
    for _, card in ranked:
        if card in picked:
            continue
        if per_dim.get(card.dim, 0) >= max_per_dim:
            continue
        picked.append(card)
        per_dim[card.dim] = per_dim.get(card.dim, 0) + 1
        if len(picked) >= k + len(manual):
            break

    def _dim_count(dim: str) -> int:
        return sum(1 for item in picked if item.dim == dim)

    # 维度最低配额：从末尾挑「超过该维配额」的非手工卡替换，不动 manual。
    for dim, minimum in _MIN_DIM_QUOTA.items():
        missing = minimum - _dim_count(dim)
        if missing <= 0:
            continue
        candidates = [
            card for _, card in ranked
            if card.dim == dim and card not in picked
        ]
        for candidate in candidates[:missing]:
            replace_at = None
            for idx in range(len(picked) - 1, len(manual) - 1, -1):
                current = picked[idx]
                if current.dim == dim:
                    continue
                if _dim_count(current.dim) > _MIN_DIM_QUOTA.get(current.dim, 0):
                    replace_at = idx
                    break
            if replace_at is None:
                break
            picked[replace_at] = candidate
    return picked


def render_cards_block(cards: list[StyleRuleCard], max_chars: int = 1200) -> str:
    """渲染动态块；没有卡时返回空串（提示词逐字节不变）。"""
    if not cards:
        return ""
    lines = [
        "【本章写法卡（按本章场景检索，只借写法，不搬内容）】",
        "下面每张卡是一条可执行的写法约束；与本章无关的可以忽略，不要为了用卡硬凑情节。",
    ]
    for index, card in enumerate(cards, start=1):
        lines.append(f"{index}. [{card.dim}] {card.text}")
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[:max_chars].rstrip() + "…"
