"""新引擎人物写作档案：书级存储（`StyleCharacterProfile`）+ 渲染。

背景：旧引擎的 L2 人物档案由 `style_narrative.characters` 提供（抽取入口在
`style/narrative.py::_extract_character_profiles`，渲染在
`style/character_profile.py::render_character_profile`）。2026-12-30 切新引擎后，
新项目没有 `style_narrative`，人物档案整块缺失。

本模块复用旧抽取/渲染（proven），只换入口与存储：

- 生成：从已建好的 `StyleVoiceCard`（声纹卡，角色名已归一化）取候选角色，
  在 `corpus_pipeline` 里逐角色抽一次（复用 `_extract_character_profiles`）；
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
#: 读取章节上限：只取前 N 章做人物档案（与 pipeline 其他步骤的抽样口径一致）。
MAX_CHAPTERS = 300
#: 渲染块上限。
MAX_BLOCK_CHARS = 2400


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

    from app.style.narrative import _extract_character_profiles

    profiles = _extract_character_profiles(
        provider, chapters, names,
        novel_id=novel_id, novel_title=str(novel.title or ""),
        max_characters=max_characters,
    )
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
                "kind": "engine_extract",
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
    }


def _project_character_names(project: Project) -> set[str]:
    names: set[str] = set()
    bible = getattr(project, "plot_bible", None)
    if isinstance(bible, dict):
        for item in (bible.get("characters") or []):
            if isinstance(item, dict) and str(item.get("name") or "").strip():
                names.add(str(item["name"]).strip())
    return names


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
    from app.style.character_profile import render_character_profile

    blocks: list[str] = []
    for row in rows:
        name = str(row.name or "").strip()
        if not name or name not in wanted:
            continue
        item = dict(row.profile or {})
        item.setdefault("name", name)
        try:
            text = render_character_profile(
                item, relation_depth="brief", with_evidence=False,
                max_chars=max_chars,
            )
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
    header = "【参考书人物写作档案（只借行为逻辑与说话方式，不照搬人名/情节）】"
    body = "\n".join(f"- {block}" for block in blocks)
    if len(body) > max_chars:
        body = body[:max_chars].rsplit("\n", 1)[0]
    return f"{header}\n{body}"
