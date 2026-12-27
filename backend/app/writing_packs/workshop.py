# -*- coding: utf-8 -*-
"""创作工坊业务层：写作包生成/修改、校验+预览自检、按项目启用/停用、运行视图。"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from app.writing_packs.author import AuthoringResult, author_writing_pack
from app.writing_packs.runtime import (
    build_project_context, render_runtime,
)
from app.writing_packs.schema import PACK_ID_PATTERN, SURFACES
from app.writing_packs.store import WritingPackStore
from app.writing_packs.validation import validate_with_preview


class WritingPackError(Exception):
    def __init__(self, status_code: int, message: str, *, detail: Any | None = None):
        super().__init__(message)
        self.status_code = int(status_code)
        self.message = message
        self.detail = detail if detail is not None else message


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validation_payload(checked: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": bool(checked.get("ok")),
        "errors": list(checked.get("errors") or []),
        "warnings": list(checked.get("warnings") or []),
        "validated_at": _now(),
    }


def _generation_meta(result: AuthoringResult, prompt: str, *, created_at: str,
                     forked_from: str | None = None) -> dict[str, Any]:
    return {
        "source": result.source,
        "prompt": prompt,
        "attempts": result.attempts,
        "repaired": len(result.attempts) > 1 and result.ok,
        "notes": list(result.notes),
        "usage": dict(result.usage),
        "forked_from": forked_from,
        "created_at": created_at,
    }


def _require(store: WritingPackStore, pack_id: str) -> dict[str, Any]:
    record = store.get_record(pack_id)
    if record is None:
        raise WritingPackError(404, f"找不到写作包 {pack_id}")
    return record


def _unique_name(store: WritingPackStore, name: str, *, avoid: set[str] | None = None,
                 exclude_id: str | None = None) -> str:
    base = str(name or "自定义写作包").strip()[:40]
    existing = {
        str((r.get("pack") or {}).get("name") or "")
        for r in store.list_records()
        if str(r.get("id") or "") != str(exclude_id or "")
    }
    if avoid:
        existing |= avoid
    if base not in existing:
        return base
    suffix = "（定制）"
    candidate = base[: max(2, 40 - len(suffix))] + suffix
    n = 2
    while candidate in existing:
        tail = f"（定制 {n}）"
        candidate = base[: max(2, 40 - len(tail))] + tail
        n += 1
    return candidate


def generate_pack(
    store: WritingPackStore,
    prompt: str,
    *,
    pack_id: str | None = None,
    base_revision: int | None = None,
    provider: Any = None,
    max_attempts: int = 3,
) -> dict[str, Any]:
    store.ensure_seeded()
    prompt_text = str(prompt or "").strip()
    editing: dict[str, Any] | None = None
    forked_from: str | None = None
    in_place = False
    fixed_id: str | None = None
    if pack_id:
        editing = _require(store, pack_id)
        if base_revision is None:
            raise WritingPackError(422, "编辑写作包必须提供 base_revision，避免覆盖别人的修改")
        if int(base_revision) != int(editing.get("revision") or 1):
            raise WritingPackError(
                409, f"写作包已被更新（当前 r{editing.get('revision')}），请先刷新再修改",
            )
        if editing.get("builtin"):
            forked_from = str(pack_id)
            fixed_id = store.unique_pack_id(f"{pack_id}-custom")
        else:
            in_place = True
            fixed_id = str(editing.get("id"))
    result = author_writing_pack(
        prompt_text, existing_pack=(editing.get("pack") if editing else None),
        provider=provider, max_attempts=max(1, min(int(max_attempts), 4)),
        pack_id=fixed_id,
    )
    if not result.ok or not isinstance(result.pack, dict):
        raise WritingPackError(
            422, result.error or "写作包生成/修改未通过校验与预览自检",
            detail=result.as_dict(),
        )
    pack_dict = copy.deepcopy(result.pack)
    if in_place and editing is not None:
        pack_dict["id"] = str(editing["id"])
        name = _unique_name(
            store, str(pack_dict.get("name") or ""), exclude_id=str(editing["id"]),
        )
        pack_dict["name"] = name
    elif forked_from is not None and editing is not None:
        pack_dict["id"] = fixed_id
        old_name = str((editing.get("pack") or {}).get("name") or "")
        pack_dict["name"] = _unique_name(store, str(pack_dict.get("name") or old_name), avoid={old_name})
    else:
        proposed = str(pack_dict.get("id") or "")
        unique_id = store.unique_pack_id(proposed if proposed else "writing-custom")
        pack_dict["id"] = unique_id
        pack_dict["name"] = _unique_name(store, str(pack_dict.get("name") or "自定义写作包"))

    checked = validate_with_preview(pack_dict)
    if not checked["ok"] or checked.get("pack") is None:
        result.ok = False
        result.error = "规整 ID/名称后校验或预览自检失败：" + "；".join(checked["errors"][:5])
        result.validation = {"ok": False, "errors": checked["errors"], "warnings": checked["warnings"]}
        raise WritingPackError(422, result.error, detail=result.as_dict())
    pack_dict = checked["pack"]
    now = _now()
    if in_place and editing is not None:
        revision = int(editing.get("revision") or 1) + 1
        created_at = str(editing.get("created_at") or now)
    else:
        revision = 1
        created_at = now
    record: dict[str, Any] = {
        "id": pack_dict["id"],
        "revision": revision,
        "builtin": False,
        "enabled_projects": [],
        "enabled_at": {},
        "created_at": created_at,
        "updated_at": now,
        "generation": _generation_meta(result, prompt_text, created_at=now, forked_from=forked_from),
        "validation": _validation_payload(checked),
        "preview": checked["preview"],
        "pack": pack_dict,
    }
    saved = store.put_record(record)
    return {
        "ok": True,
        "created": not in_place,
        "edited": in_place,
        "forked": forked_from is not None,
        "forked_from": forked_from,
        "record": saved,
        "authoring": {
            **result.as_dict(),
            "validation": record["validation"],
            "preview": record["preview"],
        },
    }


def validate_record(store: WritingPackStore, pack_id: str) -> dict[str, Any]:
    record = _require(store, pack_id)
    checked = validate_with_preview(record.get("pack"))
    record["validation"] = _validation_payload(checked)
    record["preview"] = checked.get("preview")
    record["updated_at"] = _now()
    saved = store.put_record(record)
    return {
        "ok": bool(checked["ok"]),
        "record": saved,
        "validation": saved["validation"],
        "preview": checked.get("preview"),
    }


def enable_record(store: WritingPackStore, pack_id: str, project_id: int, *,
                  revision: int | None = None) -> dict[str, Any]:
    record = _require(store, pack_id)
    if revision is not None and int(revision) != int(record.get("revision") or 1):
        raise WritingPackError(409, f"写作包已更新到 r{record.get('revision')}，请刷新预览后再启用")
    pid = int(project_id)
    if pid < 1:
        raise WritingPackError(422, "project_id 不合法")
    checked = validate_with_preview(record.get("pack"))
    record["validation"] = _validation_payload(checked)
    record["preview"] = checked.get("preview")
    record["updated_at"] = _now()
    saved = store.put_record(record)
    if not checked["ok"]:
        raise WritingPackError(
            422, "写作包校验或预览自检未通过，不能启用",
            detail={"validation": saved["validation"], "preview": saved.get("preview"),
                    "errors": checked.get("errors") or []},
        )
    saved = store.mark_enabled(pack_id, pid)
    return {
        "ok": True, "record": saved, "validation": saved["validation"],
        "preview": saved.get("preview"),
    }


def disable_record(store: WritingPackStore, pack_id: str, project_id: int) -> dict[str, Any]:
    _require(store, pack_id)
    saved = store.mark_disabled(pack_id, int(project_id))
    return {"ok": True, "record": saved}


def runtime_for_project(store: WritingPackStore, db: Any, project: Any) -> dict[str, Any]:
    """只读运行视图：读取当前项目已启用的写作包 + 现有项目数据渲染，不写库。"""
    active = store.list_active(int(project.id))
    context = build_project_context(db, project)
    return render_runtime(int(project.id), str(project.title or ""), context, active)


__all__ = [
    "WritingPackError", "SURFACES", "PACK_ID_PATTERN", "generate_pack",
    "validate_record", "enable_record", "disable_record", "runtime_for_project",
]
