"""书级反向禁忌：`StyleForbidden` + 新引擎取用接口。

## 与旧引擎的差异（Round47，2026-12-30）

旧实现：`style_narrative.forbidden` 由旧蒸馏按 chunk 逐片调模型产出
（`_build_forbidden_prompt` 每片一次），存进项目 JSON；消费点有 4 处：
重写提示词、重生成、RAG 撞禁忌标注、生成前检索证据。

新实现：**书级复用 + 抽样 3 章一次调用**，`StyleForbidden(novel_id)` 一行。
取用统一走 `engine._style_forbidden(db, project)`：旧档有就优先旧档，
否则读书级产物。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import Project, RawNovel, StyleForbidden, StyleVoiceCard

log = logging.getLogger(__name__)

#: 每维最多保留几条禁忌词。
MAX_WORDS_PER_DIM = 8
#: 单条词句上限。
MAX_WORD_CHARS = 40
#: 抽样章数 / 单章字数上限。
SAMPLE_CHAPTERS = 3
CHAPTER_EXCERPT_CHARS = 5000


def _chapters(db: Session, novel_id: int) -> list[tuple[int, str]]:
    from app.style.character_profile_store import _chapter_texts

    return _chapter_texts(db, novel_id, max_chapters=300)


def _sample(db: Session, novel_id: int) -> list[tuple[int, str]]:
    """抽样：优先按 story_map 节拍取（情绪峰/对白密集/铺陈各一），缺则按章长。"""
    chapters = _chapters(db, novel_id)
    if not chapters:
        return []
    from app.style.structure_library import _sample_chapters as _impl

    try:
        sampled = _impl(db, novel_id, {})
    except Exception:  # noqa: BLE001 —— 抽样失败退回简单口径
        sampled = []
    if sampled:
        return [(no, text[:CHAPTER_EXCERPT_CHARS]) for no, text in sampled]
    by_len = sorted(chapters, key=lambda item: -len(item[1]))[:SAMPLE_CHAPTERS]
    return [(no, text[:CHAPTER_EXCERPT_CHARS]) for no, text in by_len]


def _names_and_title(db: Session, novel_id: int) -> tuple[list[str], str]:
    rows = db.scalars(
        select(StyleVoiceCard).where(
            StyleVoiceCard.novel_id == novel_id,
            StyleVoiceCard.status == "active",
        )
    ).all()
    names = [str(row.name or "").strip() for row in rows if str(row.name or "").strip()]
    novel = db.get(RawNovel, novel_id)
    return names, str((novel.title if novel else "") or "")


def _clean_word(word: object, names: list[str], title: str) -> str:
    text = str(word or "").strip()
    if not text or len(text) > MAX_WORD_CHARS:
        return ""
    for name in names:
        if len(name) >= 2 and name in text:
            return ""  # 禁忌词里出现角色名 → 丢弃（模型误提人名）
    if title and len(title) >= 2 and title in text:
        return ""
    return text


def _corpus_text(db: Session, novel_id: int) -> str:
    """整本参考书正文（用于「这个作者从不使用」的逐词回查）。

    为什么必须用全本而不是抽样章：抽样只能证明「抽到的章没用」，不能证明
    「作者从不使用」；P0 门禁的口径是**整本语料出现次数必须为 0**。
    """
    from sqlalchemy import func

    from app.models import NovelChunk

    row = db.query(func.group_concat(NovelChunk.text, "")).filter(
        NovelChunk.novel_id == novel_id
    ).scalar()
    return str(row or "")


def build_forbidden_for_novel(
    db: Session, novel_id: int, *, force: bool = False, provider=None,
) -> dict:
    """为一本参考书建反向禁忌（幂等；失败留痕，不阻断主产物）。"""
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise ValueError(f"语料 {novel_id} 不存在")
    existing = db.scalar(
        select(StyleForbidden).where(StyleForbidden.novel_id == novel_id)
    )
    if existing is not None and not force:
        payload = existing.payload if isinstance(existing.payload, dict) else {}
        return {"novel_id": novel_id, "built": False,
                "dims": len(payload.get("dims") or {}),
                "words": sum(len(v) for v in (payload.get("dims") or {}).values())}
    if force:
        # force 重跑先清旧行：旧行可能是没有回查门禁时写入的假禁忌，
        # 即使本轮抽取失败也不应该把它留在库里继续注入。
        db.execute(delete(StyleForbidden).where(StyleForbidden.novel_id == novel_id))
        db.commit()

    sampled = _sample(db, novel_id)
    if not sampled:
        return {"novel_id": novel_id, "built": False, "reason": "no_chapters"}

    from app.style.narrative_dimensions import FORBIDDEN_DIMENSIONS
    from app.style.forbidden_prompts import _build_forbidden_prompt
    from app.style.llm_json import _parse_extract_result

    names, title = _names_and_title(db, novel_id)
    corpus = _corpus_text(db, novel_id)
    body = "\n\n".join(f"[第{no}章]\n{text}" for no, text in sampled)
    label = f"语料 {novel_id} 第 {', '.join(str(no) for no, _ in sampled)} 章"
    usage = {"calls": 0}
    try:
        system, user = _build_forbidden_prompt(body, label)
        raw = provider.chat(system, user) if provider is not None else ""
        usage["calls"] = 1
        parsed = _parse_extract_result(raw or "")
    except Exception as exc:  # noqa: BLE001 —— 禁忌是增强，不阻断主产物
        log.warning("反向禁忌抽取失败 novel=%s: %s", novel_id, exc)
        return {"novel_id": novel_id, "built": False,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}"}

    dims: dict[str, list[str]] = {}
    rejected: dict[str, list[dict]] = {}
    for dim in FORBIDDEN_DIMENSIONS:
        items = parsed.get(dim) if isinstance(parsed, dict) else None
        if not isinstance(items, list):
            continue
        words: list[str] = []
        dropped: list[dict] = []
        for item in items:
            word = _clean_word(item, names, title)
            if not word or word in words:
                continue
            # P0 门禁：全本语料出现次数 > 0 的词不是「作者的禁忌」，丢弃并留痕。
            occurrences = corpus.count(word)
            if occurrences:
                dropped.append({"word": word, "occurrences": occurrences})
                continue
            words.append(word)
            if len(words) >= MAX_WORDS_PER_DIM:
                break
        if words:
            dims[dim] = words
        if dropped:
            rejected[dim] = dropped
    if not dims:
        # force 重跑时也要清掉旧的（可能含假禁忌的）行，不留脏数据。
        db.execute(delete(StyleForbidden).where(StyleForbidden.novel_id == novel_id))
        db.commit()
        return {"novel_id": novel_id, "built": False,
                "reason": "no_verified_rules",
                "rejected_words": sum(len(v) for v in rejected.values()),
                "rejected": rejected, "calls": usage["calls"]}

    payload = {
        "dims": dims,
        "verified": True,
        "verification": {
            "rule": "word must not appear in full corpus (occurrences == 0)",
            "corpus_chars": len(corpus),
            "rejected": rejected,
        },
        "source_chapters": [no for no, _ in sampled],
        "usage": usage,
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    db.execute(delete(StyleForbidden).where(StyleForbidden.novel_id == novel_id))
    db.add(StyleForbidden(
        novel_id=novel_id, payload=payload,
        signature={"chapters": [no for no, _ in sampled]},
        status="active",
    ))
    db.commit()
    return {"novel_id": novel_id, "built": True, "dims": len(dims),
            "words": sum(len(v) for v in dims.values()),
            "rejected_words": sum(len(v) for v in rejected.values()),
            "rejected": rejected, "calls": usage["calls"]}


def forbidden_for_project(db: Session, project: Project) -> dict[str, list[str]]:
    """项目级合并：多本参考书的同维禁忌取并集（每维最多 MAX_WORDS_PER_DIM 条）。"""
    ids: list[int] = []
    for raw in (getattr(project, "reference_novel_ids", None) or []):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not ids:
        return {}
    rows = db.scalars(
        select(StyleForbidden)
        .where(StyleForbidden.novel_id.in_(ids), StyleForbidden.status == "active")
        .order_by(StyleForbidden.novel_id, StyleForbidden.id)
    ).all()
    merged: dict[str, list[str]] = {}
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        for dim, words in (payload.get("dims") or {}).items():
            if not isinstance(words, list):
                continue
            bucket = merged.setdefault(str(dim), [])
            for word in words:
                word = str(word or "").strip()
                if word and word not in bucket and len(bucket) < MAX_WORDS_PER_DIM:
                    bucket.append(word)
    return {dim: words for dim, words in merged.items() if words}


def humor_rules_for_project(db: Session, project: Project) -> list[str]:
    """新引擎幽默手法：从书级 `dim=幽默手法` 卡里取规则正文。

    旧引擎重写块只读 `style_narrative.rules["幽默手法"]`；新引擎没有旧档，
    但 pipeline 的 `dim_` 卡里可能已有「幽默手法」维度（真实库存在）。
    这里直接读 `project_id=0` 的书级卡，按来源书过滤，零模型成本。
    """
    from app.models import StyleRuleCard

    ids: list[int] = []
    for raw in (getattr(project, "reference_novel_ids", None) or []):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not ids:
        return []
    cards = db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id == 0,
            StyleRuleCard.dim == "幽默手法",
            StyleRuleCard.status == "active",
        ).order_by(StyleRuleCard.id)
    ).all()
    out: list[str] = []
    for card in cards:
        source = card.source if isinstance(card.source, dict) else {}
        try:
            nid = int(source.get("novel_id") or 0)
        except (TypeError, ValueError):
            continue
        if nid not in ids:
            continue
        text = str(card.text or "").strip()
        if text and text not in out:
            out.append(text)
        if len(out) >= 6:
            break
    return out
