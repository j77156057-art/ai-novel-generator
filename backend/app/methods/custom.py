"""自定义流派方法包：DB 存储 + 与内置包合并。

## 为什么需要

内置方法包是仓库里的 md 文件，新增流派要改代码仓库。但题材是开放集合，
作者（尤其小白）遇到没有的流派时不会自己写 md。这里让 agent 联网研究后
生成一份**同构**的方法包，人工确认后存进 DB，loader 下次自动合并。

## 与内置包的关系

- 内置包：`packs/*.md` + `_manifest.json`，只读。
- 自定义包：`genre_method_packs` 表，可增删启停。
- 两者同构：`match` / `families` / `moments` / `sections`，loader 一视同仁。
  区别只在自定义包把 `sections` 内联在 JSON 里，不读文件。

## 纪律

- **纯读优先**：`load_for` / `match_for` 只读库，不写、不调模型。
- **失败即空**：JSON 坏了、字段缺失一律跳过该条，不阻断生成。
- **只合并 active**：draft / disabled 不参与匹配，避免未确认的知识进提示词。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.methods import loader
from app.models import GenreMethodPack

#: 合法状态。
STATUSES: tuple[str, ...] = ("draft", "active", "disabled")


def _loads(raw: Any, default: Any) -> Any:
    if isinstance(raw, (list, dict)):
        return raw
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def row_to_pack(row: GenreMethodPack) -> dict[str, Any]:
    """DB 行 → loader 认的 manifest 形状（含内联 sections）。

    `qa_profile` 存在 sections 的保留键里，返回前剥离，避免污染提示词。
    """
    sections = _loads(row.sections_json, {})
    profile = None
    if isinstance(sections, dict):
        raw_profile = sections.pop("__qa_profile__", None)
        profile = (
            _loads(raw_profile, {}) if isinstance(raw_profile, str)
            else raw_profile
        )
    pack = {
        "id": row.pack_id,
        "title": row.title or row.pack_id,
        "match": _loads(row.match_json, []),
        "families": _loads(row.families_json, []),
        "moments": _loads(row.moments_json, {}),
        "sections": sections,
        "source_urls": _loads(row.source_urls_json, []),
        "custom": True,
    }
    if isinstance(profile, dict) and profile:
        pack["qa_profile"] = profile
    return pack


def row_to_dict(row: GenreMethodPack) -> dict[str, Any]:
    """DB 行 → API 返回（含状态与时间）。"""
    pack = row_to_pack(row)
    pack.update({
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    })
    return pack


def active_packs(db: Session) -> list[dict[str, Any]]:
    """全部启用中的自定义包（manifest 形状）。读失败返回空列表。"""
    try:
        rows = db.scalars(
            select(GenreMethodPack).where(GenreMethodPack.status == "active")
        ).all()
    except Exception:  # noqa: BLE001 —— 方法包是增强，读不到就当没有
        return []
    return [row_to_pack(row) for row in rows]


def load_for(
    db: Session,
    genre: str | None,
    moment: str,
    *,
    family: str | None = None,
    budget: int | None = None,
) -> str:
    """加载「内置 + 自定义」合并后的方法文本。"""
    return loader.load_method_pack(
        genre, moment, family=family, budget=budget, extra_packs=active_packs(db)
    )


def match_for(
    db: Session, genre: str | None, family: str | None = None
) -> list[dict[str, Any]]:
    """匹配「内置 + 自定义」包（供 `_wants_dungeons` 这类判据用）。"""
    return loader.match_packs(genre, family, extra_packs=active_packs(db))


def available(db: Session) -> list[dict[str, Any]]:
    """列出内置 + 自定义包（诊断 / 前端展示）。"""
    return loader.available_packs(extra_packs=active_packs(db))


def explain(
    db: Session, genre: str | None, moment: str, *, family: str | None = None
) -> dict[str, Any]:
    """解释这一刻的合并结果：用了哪些包、哪些小节被谁盖掉。"""
    return loader.explain_merge(
        genre, moment, family=family, extra_packs=active_packs(db)
    )


def list_all(db: Session) -> list[dict[str, Any]]:
    """列出全部自定义包（含 draft / disabled），按更新时间倒序。"""
    rows = db.scalars(
        select(GenreMethodPack).order_by(GenreMethodPack.updated_at.desc())
    ).all()
    return [row_to_dict(row) for row in rows]


def get(db: Session, pack_id: str) -> GenreMethodPack | None:
    return db.scalar(
        select(GenreMethodPack).where(GenreMethodPack.pack_id == pack_id)
    )


def find_by_title(db: Session, title: str) -> GenreMethodPack | None:
    """按流派名找一条记录（任何状态）。

    为什么需要：模型给的 `id` 若是合法 slug（如 `farming`），落库的 pack_id
    就不是 `custom_<hash>`，只按 slug 判「是否已研究过」会漏。标题是用户
    可见的流派名，按它兜一层。
    """
    name = (title or "").strip()
    if not name:
        return None
    return db.scalar(
        select(GenreMethodPack).where(GenreMethodPack.title == name)
    )


def save(db: Session, payload: dict[str, Any], *, status: str = "active") -> GenreMethodPack:
    """按 pack_id upsert 一条自定义包；返回落库后的行。"""
    pack_id = str(payload.get("id") or "").strip()
    if not pack_id:
        raise ValueError("方法包缺少 id")
    if status not in STATUSES:
        raise ValueError(f"未知状态 {status!r}")
    row = get(db, pack_id)
    if row is None:
        row = GenreMethodPack(pack_id=pack_id)
        db.add(row)
    row.title = str(payload.get("title") or pack_id)[:64]
    row.match_json = _dumps(list(payload.get("match") or []))
    row.families_json = _dumps(list(payload.get("families") or []))
    row.moments_json = _dumps(dict(payload.get("moments") or {}))
    sections = dict(payload.get("sections") or {})
    profile = payload.get("qa_profile")
    if isinstance(profile, dict) and profile:
        # 保留键：不进 moments，不会被 loader 渲染；row_to_pack 会剥离。
        sections["__qa_profile__"] = _dumps(profile)
    row.sections_json = _dumps(sections)
    row.source_urls_json = _dumps(list(payload.get("source_urls") or []))
    row.status = status
    db.commit()
    db.refresh(row)
    return row


def set_status(db: Session, pack_id: str, status: str) -> GenreMethodPack | None:
    if status not in STATUSES:
        raise ValueError(f"未知状态 {status!r}")
    row = get(db, pack_id)
    if row is None:
        return None
    row.status = status
    db.commit()
    db.refresh(row)
    return row


def delete(db: Session, pack_id: str) -> bool:
    row = get(db, pack_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


__all__ = [
    "STATUSES",
    "active_packs",
    "available",
    "delete",
    "explain",
    "find_by_title",
    "get",
    "list_all",
    "load_for",
    "match_for",
    "row_to_dict",
    "row_to_pack",
    "save",
    "set_status",
]
