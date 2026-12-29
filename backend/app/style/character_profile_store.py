"""新引擎人物写作档案：书级存储（`StyleCharacterProfile`）+ 渲染。

背景：旧引擎的 L2 人物档案由 `style_narrative.characters` 提供（抽取入口在
`style/narrative.py::_extract_character_profiles`，渲染在
`style/character_profile.py::render_character_profile`）。2026-12-30 切新引擎后，
新项目没有 `style_narrative`，人物档案整块缺失。

为什么不用旧 `_extract_character_profiles` 的严格路径
----------------------------------------------------

旧入口把模型输出过 `normalize_character_profile(..., sources=...)`，即
**Strict production path**：只接受模型给出的 `claims` 数组，并且每条 claim 要
能逐字命中原文、`status=observed`、`value in quote`，否则字段一律置空。

2026-12-30 实测（《云边有个小卖部》，真实 provider `deepseek-v4.1-flash-1214`）：
模型给出了高质量的六字段档案（身份 / 说话方式 / 9 条「情境→反应」行为倾向 /
5 条否定式底线 / 七字段关系网 / 关键经历），但**没有 `claims` 数组**。
结果是 `style_narrative.characters` 和新的 `StyleCharacterProfile` 里六个字段
**全为空**（真实库 project 6 的 8 个角色同样为空——这是长期存在的空壳，不是
本轮引入的回归）。

所以本模块直接走 `normalize_character_profile(parsed, name)` 的**非严格分支**
（`sources=None`），取模型直出的六字段，并把 `evidence_status` 标成
`model_claimed_unverified`（明确：模型归纳、非逐句原文证据）。渲染块同样明确
标注，避免被当成「事实台账」。

- 生成：候选角色取 `StyleVoiceCard`（声纹卡，角色名已归一化）；
- 存储：`StyleCharacterProfile`（书级、跨项目复用），**不写旧 `style_narrative`**；
- 渲染：只给「项目人物与参考书角色同名」的角色注入（与旧 L2 同规则），
  避免把参考书人名/情节带进原创正文。
"""
from __future__ import annotations

import hashlib
import logging

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    NovelChunk,
    Project,
    RawNovel,
    StyleCharacterProfile,
    StyleVoiceCard,
)

log = logging.getLogger(__name__)

#: 每本书最多建几份人物档案（逐角色一次调用，控制成本）。
MAX_PROFILES_PER_NOVEL = 6
#: 读取章节上限（只取前 N 章，与 pipeline 其他步骤抽样口径一致）。
MAX_CHAPTERS = 300
#: 单角色最多看几章。
MAX_SOURCE_CHAPTERS = 6
#: 单角色 prompt 的原文预算（字符）。
EXCERPT_BUDGET = 6000
#: 角色名前后取多大的局部窗口。
WINDOW_LEFT = 450
WINDOW_RIGHT = 750
#: 渲染块上限。
MAX_BLOCK_CHARS = 2400
#: 渲染时单角色上限。
MAX_ONE_CHARACTER_CHARS = 700
#: 渲染时每类条目取几条 / 每条截多少字。
MAX_LIST_ITEMS = 4
ITEM_MAX_CHARS = 60
MAX_RELATIONS = 3

#: 模型直出、未经逐句原文核验的档案状态。渲染层显式接受该状态并加标注。
PROFILE_EVIDENCE_STATUS = "model_claimed_unverified"


def _chapter_texts(db: Session, novel_id: int, *, max_chapters: int) -> list[tuple[int, str]]:
    """按章合并 chunk 文本（有界：只取前 `max_chapters` 章）。"""
    rows = db.execute(
        select(NovelChunk.chapter_no, NovelChunk.text)
        .where(
            NovelChunk.novel_id == novel_id,
            NovelChunk.chapter_no <= max_chapters,
        )
        .order_by(NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.id)
    ).all()
    by_chapter: dict[int, list[str]] = {}
    for chapter, text in rows:
        if not str(text or "").strip():
            continue
        by_chapter.setdefault(int(chapter), []).append(str(text))
    return [(ch, "\n".join(parts)) for ch, parts in sorted(by_chapter.items())]


def _excerpts_for(
    chapters: list[tuple[int, str]], name: str,
) -> tuple[list[str], list[dict], list[int]]:
    """取角色出场最多的若干章 + 名字附近窗口（与旧抽取同口径）。"""
    from app.style.narrative import _find_character_chapters

    selected = _find_character_chapters(chapters, name, max_chapters=MAX_SOURCE_CHAPTERS)
    excerpts: list[str] = []
    windows: list[dict] = []
    numbers: list[int] = []
    budget = EXCERPT_BUDGET
    for chapter_no, text in selected:
        pos = text.find(name)
        if pos < 0 or budget <= 0:
            continue
        left = max(0, pos - WINDOW_LEFT)
        right = min(len(text), pos + WINDOW_RIGHT)
        excerpt = text[left:right]
        if len(excerpt) > budget:
            excerpt = excerpt[:budget]
        if not excerpt:
            continue
        excerpts.append(f"[第{chapter_no}章]\n{excerpt}")
        windows.append({"chapter": int(chapter_no), "start": left,
                        "end": left + len(excerpt), "quote": excerpt})
        numbers.append(int(chapter_no))
        budget -= len(excerpt)
    return excerpts, windows, numbers


def _unwrap_payload(parsed: dict, name: str) -> dict:
    """兼容模型把档案包在 `characters` 列表或 `{name: {...}}` 里。"""
    inner = parsed.get("characters")
    if isinstance(inner, list):
        found = next(
            (item for item in inner
             if isinstance(item, dict) and str(item.get("name") or "").strip() == name),
            None,
        )
        return dict(found) if isinstance(found, dict) else {}
    inner = parsed.get(name)
    if isinstance(inner, dict):
        out = dict(inner)
        out.setdefault("name", name)
        return out
    return parsed


def _has_content(profile: dict) -> bool:
    from app.style.character_profile import CHARACTER_FIELDS

    return any(profile.get(field) for field in CHARACTER_FIELDS)


def build_character_profiles_for_novel(
    db: Session,
    novel_id: int,
    *,
    force: bool = False,
    provider=None,
    max_characters: int = MAX_PROFILES_PER_NOVEL,
    max_chapters: int = MAX_CHAPTERS,
) -> dict:
    """为一本参考书建人物写作档案（幂等；失败只留痕，不阻断）。"""
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise ValueError(f"语料 {novel_id} 不存在")
    existing = db.scalars(
        select(StyleCharacterProfile).where(StyleCharacterProfile.novel_id == novel_id)
    ).all()
    if existing and not force:
        return {"novel_id": novel_id, "profiles": len(existing), "built": False}

    cards = db.scalars(
        select(StyleVoiceCard)
        .where(
            StyleVoiceCard.novel_id == novel_id,
            StyleVoiceCard.status == "active",
        )
        .order_by(StyleVoiceCard.id)
    ).all()
    names = [str(c.name or "").strip() for c in cards if str(c.name or "").strip()]
    if not names:
        return {"novel_id": novel_id, "profiles": 0, "built": False,
                "reason": "no_voice_cards"}

    chapters = _chapter_texts(db, novel_id, max_chapters=max_chapters)
    if not chapters:
        return {"novel_id": novel_id, "profiles": 0, "built": False,
                "reason": "no_chapters"}

    from app.style.character_profile import (
        build_character_profile_prompt,
        normalize_character_profile,
    )
    from app.style.narrative import _parse_extract_result

    profiles: list[dict] = []
    failures = 0
    for name in names[:max_characters]:
        excerpts, windows, numbers = _excerpts_for(chapters, name)
        if not excerpts:
            continue
        try:
            system, user = build_character_profile_prompt(
                name, excerpts, novel_title=str(novel.title or ""))
            raw = provider.chat(system, user) if provider is not None else ""
            parsed = _parse_extract_result(raw or "")
            if not isinstance(parsed, dict):
                continue
            parsed = _unwrap_payload(parsed, name)
            if not parsed:
                continue
            # sources=None ⇒ 非严格分支：直接取模型直出的六字段（见模块 docstring）。
            profile = normalize_character_profile(parsed, name)
            if not _has_content(profile):
                continue
            profile["evidence_status"] = PROFILE_EVIDENCE_STATUS
            profile["novel_id"] = novel_id
            profile["source_windows"] = windows
            profile["source_chapters"] = numbers
            profiles.append(profile)
        except Exception as exc:  # noqa: BLE001 —— 单角色失败跳过，不阻断整本
            failures += 1
            log.warning("人物写作档案抽取失败 novel=%s name=%s: %s",
                        novel_id, name, exc)

    db.execute(delete(StyleCharacterProfile).where(
        StyleCharacterProfile.novel_id == novel_id))
    written = 0
    for item in profiles:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        card_id = "cp_" + hashlib.sha1(
            f"{novel_id}:{name}".encode("utf-8")).hexdigest()[:18]
        identity = str(item.get("身份") or "").strip()
        db.add(StyleCharacterProfile(
            novel_id=novel_id,
            card_id=card_id,
            name=name,
            role=identity[:64] or None,
            profile=item,
            source={
                "kind": "model_direct_fields_no_claims",
                "chapters": item.get("source_chapters") or [],
                "evidence_status": item.get("evidence_status"),
            },
            status="active",
        ))
        written += 1
    db.commit()
    return {
        "novel_id": novel_id,
        "profiles": written,
        "built": True,
        "candidates": len(names),
        "failed": failures,
    }


def _project_character_names(project: Project) -> set[str]:
    names: set[str] = set()
    bible = getattr(project, "plot_bible", None)
    if isinstance(bible, dict):
        for item in (bible.get("characters") or []):
            if isinstance(item, dict) and str(item.get("name") or "").strip():
                names.add(str(item["name"]).strip())
    return names


def _clip(text: object, limit: int = ITEM_MAX_CHARS) -> str:
    s = str(text or "").strip().rstrip("。．.；;，,")
    return s if len(s) <= limit else s[:limit] + "…"


def _render_one(item: dict) -> str:
    """把一份档案渲染成短标签块（刻意不写成整段设定文档，避免被照抄）。"""
    parts: list[str] = []
    name = str(item.get("name") or "").strip() or "未知角色"
    ident = _clip(item.get("身份"), 90)
    parts.append(f"{name}（{ident}）" if ident else name)
    parts.append("模型归纳，非逐句原文证据")

    speech = _clip(item.get("说话方式"), 140)
    if speech:
        parts.append(f"说话：{speech}")

    def _items(field: str, limit: int = MAX_LIST_ITEMS) -> list[str]:
        raw = item.get(field)
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            return []
        return [_clip(x) for x in raw if str(x or "").strip()][:limit]

    actions = _items("行为倾向")
    if actions:
        parts.append("行为：" + "；".join(actions))
    bottom = _items("性格底线", 3)
    if bottom:
        parts.append("底线：" + "；".join(bottom))

    relations = item.get("关系网")
    if isinstance(relations, dict) and relations:
        rel_parts: list[str] = []
        for person, rel in list(relations.items())[:MAX_RELATIONS]:
            if not isinstance(rel, dict):
                rel = {}
            address = _clip(rel.get("称呼"), 40)
            attitude = _clip(rel.get("态度"), 40)
            label = str(person).strip()
            detail: list[str] = []
            if address:
                detail.append(f"称呼「{address}」")
            if attitude:
                detail.append(attitude)
            if label:
                rel_parts.append(f"{label}({'，'.join(detail)})" if detail else label)
        if rel_parts:
            parts.append("关系：" + "；".join(rel_parts))

    history = _items("关键经历", 3)
    if history:
        parts.append("经历：" + "；".join(history))

    out = "。".join(p for p in parts if p)
    if len(out) > MAX_ONE_CHARACTER_CHARS:
        out = out[:MAX_ONE_CHARACTER_CHARS].rstrip("；;，, ") + "…"
    return out


def render_character_profiles_block(
    db: Session,
    project: Project,
    *,
    max_chars: int = MAX_BLOCK_CHARS,
) -> str:
    """按项目人物注入人物写作档案；渲染失败/无匹配返回空串。

    只给「项目人物与参考书角色同名」的角色——与旧 L2 `_character_profile_block`
    同规则；不把参考书人名、情节带进原创正文。
    """
    ids: list[int] = []
    for raw in (getattr(project, "reference_novel_ids", None) or []):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not ids:
        return ""
    wanted = _project_character_names(project)
    if not wanted:
        return ""
    rows = db.scalars(
        select(StyleCharacterProfile)
        .where(
            StyleCharacterProfile.novel_id.in_(ids),
            StyleCharacterProfile.status == "active",
        )
        .order_by(StyleCharacterProfile.novel_id, StyleCharacterProfile.id)
    ).all()
    if not rows:
        return ""
    blocks: list[str] = []
    for row in rows:
        name = str(row.name or "").strip()
        if not name or name not in wanted:
            continue
        item = dict(row.profile or {})
        item.setdefault("name", name)
        try:
            text = _render_one(item)
        except Exception as exc:  # noqa: BLE001 —— 单角色渲染失败跳过
            log.warning("人物写作档案渲染失败 novel=%s name=%s: %s",
                        row.novel_id, name, exc)
            continue
        if text:
            blocks.append(text)
        if len(blocks) >= 4:
            break
    if not blocks:
        return ""
    header = "【参考书人物写作档案（模型归纳的行为逻辑，只借写法不照搬人名/情节）】"
    body = "\n".join(f"- {block}" for block in blocks)
    if len(body) > max_chars:
        body = body[:max_chars].rsplit("\n", 1)[0]
    return f"{header}\n{body}"
