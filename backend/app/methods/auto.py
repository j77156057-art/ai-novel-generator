"""流派方法包**自动调研**：发现没有专属包时，agent 自己联网补一份草稿。

## 为什么需要

`app.methods.research` 已经能「联网检索 → 模型归纳 → 校验」，但它只挂在
`POST /api/genre-packs/research` 上，要用户自己跑到「项目资产 → 流派方法包」
页手动点。用户的原话是：

> agent 可不可以自己调取联网功能然后去生成包……agent 自己提取关键词，
> 发现这次生成的小说流派没有内置或者生成的流派不符合用户的意图，
> 自动开始调研并生成新包

所以这里补的是**触发**，不是研究能力本身。

## 两个触发点

1. `reason="genre"`：向导里题材答完（或对话里「帮我改题材」）时，
   内置包与已启用自定义包**都没有关键词命中**该流派 → 后台研究。
2. `reason="quality"`：首章落库后质量不达标（`quality.passed=False` 或
   复读判 `degenerate`），且该流派仍无专属包 → 再补一次。

## 三条纪律

- **只出草稿**：研究结果一律 `status="draft"`，不静默注入提示词。
  用户在对话里点「启用」才生效（`custom.set_status`）。
- **同流派只研究一次**：库里已有该流派的任何状态记录（draft/active/disabled）
  就不再重复烧模型；进程内再加一层在途/失败去重。
- **失败不打扰**：检索不可用、模型输出不合规都只记日志，不写对话、不报错。
  方法包是增强，不是生成的前提。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.methods import custom, research

logger = logging.getLogger(__name__)

#: 正在研究的流派（进程内去重，避免同一流派并发跑两遍）。
_INFLIGHT: set[str] = set()
#: 本进程内研究失败过的流派 → 失败时刻（monotonic 秒）。
#:
#: 只挡**短时间内的重复重试**，不是永久拉黑：同一个流派可能在「题材答完」
#: 时研究失败一次，用户写完第一章后质量不达标还会再触发一次。失败后立刻
#: 再跑一遍只会重复烧检索与模型，等够 `_RETRY_AFTER_SECONDS` 再放行。
_FAILED: dict[str, float] = {}
_RETRY_AFTER_SECONDS = 600.0
_LOCK = threading.Lock()

#: 后台线程开库用的会话工厂。None = 用 `app.db.SessionLocal`。
#: 抽成可替换的模块级变量，测试才能把研究结果写进自己的临时库。
_SESSION_FACTORY: Any = None


def _open_session() -> Session:
    if _SESSION_FACTORY is not None:
        return _SESSION_FACTORY()
    from app.db import SessionLocal

    return SessionLocal()


def has_dedicated_pack(db: Session, genre: str) -> bool:
    """该流派是否已有**关键词命中**的方法包（内置或已启用自定义）。

    只看 `match` 关键词命中，不看题材族弱信号：`loader._MIN_SCORE = 2` 而
    族只给 1 分，所以 `match_for` 返回非空就等于「有专属包」。
    """
    name = (genre or "").strip()
    if not name:
        return True  # 没填题材不算「缺包」，不该触发研究
    try:
        return bool(custom.match_for(db, name))
    except Exception:  # noqa: BLE001 —— 判不出来就当有，宁可不研究
        logger.warning("流派包匹配失败 genre=%s", name, exc_info=True)
        return True


def _already_known(db: Session, genre: str) -> bool:
    """库里是否已有该流派的记录（任何状态都算，避免重复研究）。

    两条判据都要查：模型给的 `id` 若是合法 slug（如 `farming`），落库的
    pack_id 就不是 `custom_<hash>`，只按 slug 会漏；标题是用户可见的流派名。
    """
    try:
        if custom.get(db, research.slug_for(genre)) is not None:
            return True
        return custom.find_by_title(db, genre) is not None
    except Exception:  # noqa: BLE001
        return False


def _existing_draft(db: Session, genre: str):
    """已有记录且仍是 draft 时返回该行；否则 None（已启用/停用都算用过）。"""
    row = None
    try:
        row = custom.get(db, research.slug_for(genre))
        if row is None:
            row = custom.find_by_title(db, genre)
    except Exception:  # noqa: BLE001
        return None
    if row is not None and row.status == "draft":
        return row
    return None


def needs_research(db: Session, genre: str) -> bool:
    """是否值得为这个流派自动研究一份方法包。"""
    name = (genre or "").strip()
    if not name:
        return False
    if has_dedicated_pack(db, name):
        return False
    return not _already_known(db, name)


def _mark_failed(genre: str) -> None:
    with _LOCK:
        _FAILED[genre] = time.monotonic()


def _recently_failed(genre: str) -> bool:
    """该流派是否在 `_RETRY_AFTER_SECONDS` 内刚失败过。"""
    with _LOCK:
        at = _FAILED.get(genre)
    if at is None:
        return False
    if time.monotonic() - at >= _RETRY_AFTER_SECONDS:
        with _LOCK:
            _FAILED.pop(genre, None)
        return False
    return True


def _run_research(genre: str, project_id: int | None) -> None:
    """后台线程体：研究 → 存草稿 → 写一条对话消息。自带会话，绝不碰请求会话。"""
    try:
        with _open_session() as db:
            result = research.research_genre_pack(db, genre)
            if not result.get("ok"):
                logger.info(
                    "流派方法包自动研究未成功 genre=%s：%s", genre, result.get("error")
                )
                _mark_failed(genre)
                return
            pack = result["pack"]
            row = custom.save(db, pack, status="draft")
            logger.info(
                "流派方法包草稿已生成 genre=%s id=%s 小节=%s 来源=%s",
                genre, pack.get("id"), len(pack.get("sections") or {}),
                len(pack.get("source_urls") or []),
            )
            if project_id:
                _record_draft_message(db, project_id, row)
    except Exception:  # noqa: BLE001 —— 自动研究失败绝不能影响主流程
        logger.warning("流派方法包自动研究异常 genre=%s", genre, exc_info=True)
        _mark_failed(genre)
    finally:
        with _LOCK:
            _INFLIGHT.discard(genre)


def _record_draft_message(db: Session, project_id: int, row: Any) -> None:
    """把「草稿已生成」写进该项目的对话流（前端据此渲染一键启用气泡）。

    只写消息、不改包状态：草稿要用户点「启用」才参与生成。
    """
    from app.assistant_store import record_message

    pack = custom.row_to_pack(row)
    sections = pack.get("sections") or {}
    urls = pack.get("source_urls") or []
    text = (
        f"我查了一下「{pack.get('title') or row.pack_id}」这个流派，"
        f"整理出一份写法方法包草稿（{len(sections)} 个小节"
        + (f"，{len(urls)} 条来源" if urls else "，没有检索到可引用的来源")
        + "）。启用后，构思、排纲、写正文都会按它来。"
    )
    record_message(
        db,
        project_id,
        role="assistant",
        kind="genre_pack_draft",
        text=text,
        payload={
            "pack_id": row.pack_id,
            "title": pack.get("title") or row.pack_id,
            "sections": list(sections.keys()),
            # 正文一起带上：对话里能直接展开读全文再决定启用，不用跳去
            # 「流派方法包」页。单包上限 6000 字，不会撑爆消息表。
            "bodies": {str(k): str(v) for k, v in sections.items()},
            "source_urls": urls[:10],
        },
        dedupe_key=f"genre_pack_draft:{row.pack_id}",
    )


def maybe_start(db: Session, project: Any, genre: str, *, reason: str = "genre") -> bool:
    """按需在后台启动一次流派研究；返回是否真的启动了。

    `reason` 只用于日志与后续排查（genre / quality），不影响行为。
    """
    if not bool(getattr(settings, "genre_pack_auto_research", True)):
        return False
    name = (genre or "").strip()
    if not name:
        return False
    with _LOCK:
        if name in _INFLIGHT:
            return False
    if _recently_failed(name):
        return False
    if not needs_research(db, name):
        # 库里已经有这个流派的草稿（可能是别的项目研究出来的）：不给本项目
        # 重复烧模型，但补一条「一键启用」提示——否则用同一流派的第二个项目
        # 永远看不到任何提示，只能自己去方法包页翻。
        draft = _existing_draft(db, name)
        if draft is not None and getattr(project, "id", None):
            try:
                _record_draft_message(db, int(project.id), draft)
            except Exception:  # noqa: BLE001 —— 提示是增强
                logger.warning("流派方法包草稿提示写入失败 genre=%s", name)
        return False
    with _LOCK:
        if name in _INFLIGHT:
            return False
        _INFLIGHT.add(name)
    logger.info(
        "开始自动研究流派方法包 genre=%s reason=%s project=%s",
        name, reason, getattr(project, "id", None),
    )
    threading.Thread(
        target=_run_research,
        args=(name, getattr(project, "id", None)),
        daemon=True,
        name=f"genre-pack-research-{name}",
    ).start()
    return True


def quality_failed(db: Session, project_id: int, segment_nos: list[int]) -> bool:
    """这些已落库段里是否有质量不达标的（`passed=False` 或复读退化）。

    **必须按 project 过滤**：`segment_no` 只在项目内唯一，项目 A 的第 1 段
    不合格不代表项目 B 的第 1 段也不合格。漏掉这一层会让任意项目在同一段号
    上误触发调研。
    """
    import json

    from sqlalchemy import select

    from app.models import Generation

    ids = [int(n) for n in segment_nos if n]
    if not ids or not project_id:
        return False
    rows = db.scalars(
        select(Generation).where(
            Generation.project_id == int(project_id),
            Generation.segment_no.in_(ids),
        )
    ).all()
    for row in rows:
        try:
            quality = json.loads(row.quality_json or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(quality, dict):
            continue
        if quality.get("passed") is False:
            return True
        repetition = quality.get("repetition") or {}
        if isinstance(repetition, dict) and repetition.get("verdict") == "degenerate":
            return True
    return False


def maybe_start_after_quality(
    db: Session, project: Any, segment_nos: list[int]
) -> bool:
    """写正文后质量不达标时补一次调研（同流派只补一次，靠 `_already_known`）。"""
    if not bool(getattr(settings, "genre_pack_research_on_quality", True)):
        return False
    genre = str(getattr(project, "genre", "") or "").strip()
    if not genre:
        return False
    if not quality_failed(db, int(getattr(project, "id", 0) or 0), segment_nos):
        return False
    return maybe_start(db, project, genre, reason="quality")


__all__ = [
    "has_dedicated_pack",
    "maybe_start",
    "maybe_start_after_quality",
    "needs_research",
    "quality_failed",
]
