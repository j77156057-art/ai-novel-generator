"""新引擎章纲结构参考：书级产物（`StylePlotStructure`）。

## 与旧引擎的差异（Round46，2026-12-30）

旧实现（`generation/plot_structure.py`）：从 `style_narrative.method` 的三个
自由文本维度（剧情编排模式 / 节拍序列 / 伏笔与悬念设计）里挑规则；这些规则
是整本分片蒸馏出来的（真实库项目 6：1826 / 3161 / 1845 条），成本高；注入前
必须按来源书专名表脱敏，**没有专名表就整块不给**（fail closed）。

新实现改成「确定性统计 + 少量结构化编排卡」：

1. **节奏结构数字**：直接用 `story_map` 已有的确定性标签（情绪峰 / 对白密集 /
   铺陈 / 推进）算高潮位置与间隔、节拍构成、章长波动、每章场景数——**零模型
   调用**。规划层拿到的不是「某本书的规则原文」，而是「这本书的骨架长什么样」；
2. **编排卡**：一次模型调用产出 3–5 张结构化卡，字段固定为
   场景类型 / 节拍序列 / 钩子位置与类型 / 伏笔跨度。**禁止写专名与剧情摘要**，
   从根上消除专名泄漏，不再依赖新引擎并不存在的专名表；
3. **按章纲检索**：规划层仍用 `plot_structure.select` 的字面重合度挑条目，
   与旧引擎同一套确定性选择，不改调用方。

调用量：每本书 **1 次**模型调用（旧引擎的结构维来自全本分片蒸馏）。
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import Project, RawNovel, StylePlotStructure

log = logging.getLogger(__name__)

STRUCTURE_VERSION = 1
#: 一次调用最多产出几张编排卡。
MAX_CARDS = 5
#: 抽样章数 / 单章字数上限。
SAMPLE_CHAPTERS = 3
CHAPTER_EXCERPT_CHARS = 5000
#: 合法元层（与旧结构三维对齐：编排 / 节拍 / 伏笔）。
HOOK_POSITIONS = ("开头", "章中", "章末")

_JSON_BLOCK = re.compile(r"```(?:json)?\s*\n(.*?)\n```", re.DOTALL)


def _parse_json(raw: str) -> dict:
    text = str(raw or "").strip()
    for candidate in (text,):
        try:
            value = json.loads(candidate)
            return value if isinstance(value, dict) else {}
        except (json.JSONDecodeError, ValueError):
            pass
    match = _JSON_BLOCK.search(text)
    if match:
        try:
            value = json.loads(match.group(1))
            return value if isinstance(value, dict) else {}
        except (json.JSONDecodeError, ValueError):
            pass
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            value = json.loads(match.group(0))
            return value if isinstance(value, dict) else {}
        except (json.JSONDecodeError, ValueError):
            pass
    return {}


def _load_map(db: Session, novel_id: int) -> dict:
    from app.style.story_map import build_story_map, load_story_map

    payload = load_story_map(db, novel_id)
    if payload:
        return payload
    try:
        return build_story_map(db, novel_id) or {}
    except Exception as exc:  # noqa: BLE001 —— 底图失败不阻断结构统计
        log.warning("结构统计：故事底图不可用 novel=%s: %s", novel_id, exc)
        return {}


def structure_stats(payload: dict) -> list[str]:
    """从 story_map 的确定性标签归纳节奏结构（中文短句列表）。"""
    beats = [row for row in (payload.get("beats") or []) if isinstance(row, dict)]
    if not beats:
        return []
    total = len(beats)
    counts = Counter(str(row.get("beat") or "") for row in beats)
    peaks = [int(row.get("chapter_no") or 0) for row in beats
             if row.get("beat") == "情绪峰" and row.get("chapter_no")]
    lines: list[str] = []
    if peaks:
        gaps = [b - a for a, b in zip(peaks, peaks[1:]) if b > a]
        gap_text = f"，间隔约 {round(sum(gaps) / len(gaps))} 章" if gaps else ""
        first = peaks[0]
        line = (f"情绪峰（高潮）落在第 {', '.join(str(p) for p in peaks[:6])} 章"
                f"{gap_text}；全章数 {total}")
        lines.append(line)
    ratios = []
    for beat in ("推进", "铺陈", "对白密集", "情绪峰"):
        if counts.get(beat):
            ratios.append(f"{beat} {round(counts[beat] * 100 / total)}%")
    if ratios:
        lines.append("节拍构成：" + " / ".join(ratios))
    chars = [int(row.get("chars") or 0) for row in beats if row.get("chars")]
    if chars:
        mean = sum(chars) / len(chars)
        lines.append(f"章长：均值 {round(mean)} 字，最长 {max(chars)} 字，最短 {min(chars)} 字")
    scenes = [row for row in (payload.get("scenes") or []) if isinstance(row, dict)]
    if scenes:
        by_chapter = Counter(int(row.get("chapter_no") or 0) for row in scenes)
        if by_chapter:
            per = sum(by_chapter.values()) / len(by_chapter)
            lines.append(f"每章场景片段：均值 {round(per, 1)} 个")
    return lines


def _sample_chapters(db: Session, novel_id: int, payload: dict) -> list[tuple[int, str]]:
    chapters = _chapter_pairs(db, novel_id)
    if not chapters:
        return []
    by_no = dict(chapters)
    picked: list[int] = []
    for beat in ("情绪峰", "对白密集", "铺陈"):
        for row in (payload.get("beats") or []):
            if not isinstance(row, dict) or row.get("beat") != beat:
                continue
            try:
                no = int(row.get("chapter_no") or 0)
            except (TypeError, ValueError):
                continue
            if no in by_no and no not in picked:
                picked.append(no)
                break
    if len(picked) < SAMPLE_CHAPTERS:
        for no, _text in sorted(
            ((no, text) for no, text in by_no.items() if no not in picked),
            key=lambda item: -len(item[1]),
        ):
            picked.append(no)
            if len(picked) >= SAMPLE_CHAPTERS:
                break
    return [(no, by_no[no][:CHAPTER_EXCERPT_CHARS]) for no in picked]


def _chapter_pairs(db: Session, novel_id: int) -> list[tuple[int, str]]:
    from app.style.character_profile_store import _chapter_texts

    return _chapter_texts(db, novel_id, max_chapters=300)


def _names(db: Session, novel_id: int) -> tuple[list[str], str]:
    from app.models import StyleVoiceCard

    rows = db.scalars(
        select(StyleVoiceCard).where(
            StyleVoiceCard.novel_id == novel_id,
            StyleVoiceCard.status == "active",
        )
    ).all()
    names = [str(row.name or "").strip() for row in rows if str(row.name or "").strip()]
    novel = db.get(RawNovel, novel_id)
    return names, str((novel.title if novel else "") or "")


def _scrub(text: object, names: list[str], title: str) -> str:
    out = str(text or "").strip()
    for name in sorted(names, key=len, reverse=True):
        if len(name) >= 2 and name in out:
            out = out.replace(name, "某角色")
    if title and len(title) >= 2 and title in out:
        out = out.replace(title, "本书")
    return out


def _card_prompt(title: str, sampled: list[tuple[int, str]]) -> tuple[str, str]:
    system = (
        "你是网文结构编辑。下面给出同一本参考书的三段场景片段，只用于分析**结构**，"
        "不是让你复述剧情。\n"
        f"任务：提炼 3–{MAX_CARDS} 张「章纲编排卡」，描述作者怎么排故事"
        "（节拍顺序、钩子位置、伏笔跨度），而不是句子怎么写。\n"
        "每张卡必须是 JSON 对象，字段：\n"
        '  "场景类型"：冲突 / 日常 / 情感 / 悬疑 / 爽点 这类功能名（≤8 字，自拟）\n'
        '  "节拍"：3–5 步的功能顺序，如 ["铺垫","升温","爆发","余波"]（每步≤8 字）\n'
        '  "钩子"：{"位置":"开头|章中|章末","类型":"悬念|反转|情绪落差"}\n'
        '  "伏笔"：{"埋伏":"怎么埋（≤20 字，不写具体人物情节）","回收跨度":整数章}\n'
        "硬要求：\n"
        "1. 禁止出现任何人物名、地名、门派名、专有名词；一律用「主角/配角/对手」等泛称。\n"
        "2. 禁止复述具体剧情（不要写谁做了什么、发生了什么）。\n"
        "3. 只输出 JSON：{\"编排卡\":[...]}，不要解释。"
    )
    parts = [f"参考书（不写书名）：{title or '某书'}"]
    for no, text in sampled:
        parts.append(f"[第{no}章片段]\n{text}")
    parts.append("请输出编排卡 JSON。")
    return system, "\n\n".join(parts)


def _sanitize_cards(raw: dict, names: list[str], title: str) -> list[dict]:
    items = raw.get("编排卡") or raw.get("cards") or []
    if not isinstance(items, list):
        return []
    cards: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        scene = _scrub(item.get("场景类型") or item.get("scene_type"), names, title)
        beats = item.get("节拍") or item.get("beats") or []
        if isinstance(beats, str):
            beats = [b.strip() for b in re.split(r"[→>、,，；;]+", beats) if b.strip()]
        if not isinstance(beats, list):
            continue
        beats = [_scrub(b, names, title)[:12] for b in beats if str(b or "").strip()][:5]
        hook = item.get("钩子") if isinstance(item.get("钩子"), dict) else {}
        position = str(hook.get("位置") or "").strip()
        if position not in HOOK_POSITIONS:
            position = "章末"
        hook_type = _scrub(hook.get("类型"), names, title)[:12] or "悬念"
        foreshadow = item.get("伏笔") if isinstance(item.get("伏笔"), dict) else {}
        setup = _scrub(foreshadow.get("埋伏"), names, title)[:40]
        try:
            span = int(foreshadow.get("回收跨度") or 0)
        except (TypeError, ValueError):
            span = 0
        if not scene or len(beats) < 2:
            continue
        cards.append({
            "场景类型": scene[:10],
            "节拍": beats,
            "钩子": {"位置": position, "类型": hook_type},
            "伏笔": {"埋伏": setup, "回收跨度": span},
        })
    return cards[:MAX_CARDS]


def build_plot_structure_for_novel(
    db: Session, novel_id: int, *, force: bool = False, provider=None,
) -> dict:
    """为一本参考书建章纲结构产物（幂等；失败留痕，不阻断主产物）。"""
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise ValueError(f"语料 {novel_id} 不存在")
    existing = db.scalar(
        select(StylePlotStructure).where(StylePlotStructure.novel_id == novel_id)
    )
    if existing is not None and not force:
        payload = existing.payload if isinstance(existing.payload, dict) else {}
        return {"novel_id": novel_id, "built": False,
                "cards": len(payload.get("cards") or []),
                "stats": len(payload.get("stats") or [])}

    story_map = _load_map(db, novel_id)
    stats = structure_stats(story_map)
    sampled = _sample_chapters(db, novel_id, story_map or {})
    if not sampled:
        return {"novel_id": novel_id, "built": False, "reason": "no_chapters"}

    names, title = _names(db, novel_id)
    cards: list[dict] = []
    usage = {"calls": 0}
    try:
        system, user = _card_prompt(title, sampled)
        raw = provider.chat(system, user) if provider is not None else ""
        usage["calls"] = 1
        cards = _sanitize_cards(_parse_json(raw or ""), names, title)
    except Exception as exc:  # noqa: BLE001 —— 结构卡是增强，统计仍要落库
        log.warning("结构编排卡抽取失败 novel=%s: %s", novel_id, exc)

    payload = {
        "version": STRUCTURE_VERSION,
        "stats": stats,
        "cards": cards,
        "source_chapters": [no for no, _ in sampled],
        "usage": usage,
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    db.execute(delete(StylePlotStructure).where(
        StylePlotStructure.novel_id == novel_id))
    db.add(StylePlotStructure(
        novel_id=novel_id, payload=payload,
        signature={"version": STRUCTURE_VERSION,
                   "chapters": [no for no, _ in sampled]},
        status="active",
    ))
    db.commit()
    return {"novel_id": novel_id, "built": True,
            "cards": len(cards), "stats": len(stats),
            "calls": usage["calls"]}


def _project_ref_ids(project: Project) -> list[int]:
    ids: list[int] = []
    for raw in (getattr(project, "reference_novel_ids", None) or []):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    return ids


def _card_text(card: dict) -> str:
    beats = "→".join(str(x) for x in (card.get("节拍") or []))
    hook = card.get("钩子") or {}
    fore = card.get("伏笔") or {}
    parts = [f"{card.get('场景类型') or '结构'}：{beats}"]
    if hook.get("位置"):
        parts.append(f"钩子在{hook.get('位置')}（{hook.get('类型') or '悬念'}）")
    if fore.get("埋伏"):
        span = fore.get("回收跨度") or 0
        parts.append(f"伏笔：{fore.get('埋伏')}" + (f"，约 {span} 章后回收" if span else ""))
    return "；".join(parts)


def structure_rules_for_project(db: Session, project: Project) -> dict[str, list[str]]:
    """新引擎结构参考：`{结构统计: [一段], 编排卡: [每条]}（供 plot_structure 选择）。"""
    ids = _project_ref_ids(project)
    if not ids:
        return {}
    rows = db.scalars(
        select(StylePlotStructure)
        .where(StylePlotStructure.novel_id.in_(ids),
               StylePlotStructure.status == "active")
        .order_by(StylePlotStructure.novel_id, StylePlotStructure.id)
    ).all()
    if not rows:
        return {}
    stats: list[str] = []
    cards: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        if not stats:
            stats = [str(x) for x in (payload.get("stats") or []) if str(x or "").strip()]
        for card in (payload.get("cards") or []):
            if not isinstance(card, dict):
                continue
            text = _card_text(card)
            if text and text not in seen:
                seen.add(text)
                cards.append(card)
    out: dict[str, list[str]] = {}
    if stats:
        out["结构统计"] = ["；".join(stats)]
    if cards:
        out["编排卡"] = [_card_text(card) for card in cards]
    return out
