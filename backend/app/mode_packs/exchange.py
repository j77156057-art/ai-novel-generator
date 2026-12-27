# -*- coding: utf-8 -*-
"""模式包导入 / 导出（mode-pack-export.v1）。

- 导出：只包含规则包本体（当前 schema）+ 最小来源信息；不含存档、文件路径、
  校验/模拟内部记录、内置标记或任何密钥。
- 导入：接受导出信封或裸 ModePack JSON；旧版本先迁移，再完整校验 + 自动模拟；
  一律存为草稿（不自动启用）；id 冲突自动另存副本，不覆盖已有包。
- 所有内容只当作数据：不执行脚本、不访问网络/文件、不受导入内容影响路径。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.mode_packs.migrations import MigrationError, migrate_pack_payload
from app.mode_packs.schema import SCHEMA_VERSION
from app.mode_packs.simulate import simulate_pack
from app.mode_packs.store import ModePackStore
from app.mode_packs.validation import validate_pack_dict

EXPORT_FORMAT = "mode-pack-export.v1"
#: 单次导入（信封或裸包 JSON）的序列化 UTF-8 上限；正常 30 属性模式包约 20–30 KB。
MAX_IMPORT_BYTES = 96 * 1024


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _workshop_error(status_code: int, message: str, detail: Any | None = None):
    # 延迟导入，避免 workshop ↔ exchange 循环依赖。
    from app.mode_packs.workshop import WorkshopError

    return WorkshopError(status_code, message, detail=detail)


def _simulation_runs(value: Any, default: int = 12, maximum: int = 40) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(4, min(n, maximum))


def export_filename(pack_id: str, revision: int) -> str:
    safe = "".join(ch for ch in str(pack_id or "") if ch.isalnum() or ch in "-_") or "mode-pack"
    return f"{safe}-r{max(1, int(revision or 1))}.mode-pack.json"


def build_export(store: ModePackStore, pack_id: str) -> dict[str, Any]:
    """返回导出信封；记录不存在 404，规则包当前不合法 422（导出前必须重新校验）。"""
    store.ensure_seeded()
    record = store.get_record(pack_id)
    if record is None:
        raise _workshop_error(404, f"找不到模式包 {pack_id}")
    raw = record.get("pack")
    if not isinstance(raw, dict):
        raise _workshop_error(422, "模式包记录损坏，无法导出")
    try:
        migrated = migrate_pack_payload(raw)
    except MigrationError as exc:
        raise _workshop_error(422, f"模式包版本无法导出：{exc}") from exc
    validation = validate_pack_dict(migrated)
    if not validation.ok or validation.pack is None:
        raise _workshop_error(
            422, "模式包当前未通过校验，无法导出",
            detail={
                "source": "export",
                "error": "模式包当前未通过校验，无法导出",
                "validation": {
                    "ok": False, "errors": list(validation.errors),
                    "warnings": list(validation.warnings),
                },
            },
        )
    pack = validation.pack.model_dump()
    return {
        "format": EXPORT_FORMAT,
        "exported_at": _now(),
        "source": {
            "id": str(record.get("id") or pack["id"]),
            "revision": int(record.get("revision") or 1),
            "name": str(pack.get("name") or ""),
        },
        "pack": pack,
    }


def _extract_payload(payload: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """从导出信封或裸包里取规则包；返回 (raw_pack, envelope_meta)。"""
    if not isinstance(payload, dict):
        raise _workshop_error(422, "导入内容必须是一个 JSON 对象")
    try:
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise _workshop_error(422, "导入内容无法序列化为 JSON") from exc
    if len(encoded) > MAX_IMPORT_BYTES:
        raise _workshop_error(
            413,
            f"导入内容过大（{len(encoded) // 1024} KB；上限 {MAX_IMPORT_BYTES // 1024} KB）",
        )
    if not payload:
        raise _workshop_error(422, "导入内容为空")
    meta: dict[str, Any] = {"format": None, "source_id": None,
                            "source_revision": None, "source_name": None}
    if "pack" in payload and isinstance(payload.get("pack"), dict):
        fmt = payload.get("format")
        if fmt is not None and fmt != EXPORT_FORMAT:
            raise _workshop_error(
                422, f"不支持的导出格式 {str(fmt)[:40]!r}（当前支持 {EXPORT_FORMAT}）"
            )
        # 带 pack 对象但 format 缺失：可能是裸包误用 pack 字段；仅当带有导出标记才当信封。
        if fmt == EXPORT_FORMAT or "exported_at" in payload or "source" in payload:
            if fmt != EXPORT_FORMAT:
                raise _workshop_error(
                    422, f"导出信封缺少或写错了 format（应为 {EXPORT_FORMAT}）"
                )
            source = payload.get("source") if isinstance(payload.get("source"), dict) else {}
            rev = source.get("revision")
            meta = {
                "format": fmt,
                "source_id": str(source.get("id") or "")[:48] or None,
                "source_revision": rev if isinstance(rev, int) and not isinstance(rev, bool) else None,
                "source_name": str(source.get("name") or "")[:80] or None,
            }
            return payload["pack"], meta
    return payload, meta


def import_pack(store: ModePackStore, payload: Any, *,
                simulate_runs: int = 12) -> dict[str, Any]:
    """导入为草稿：迁移 → 校验 → 自动模拟 → id 冲突副本 → 保存（不自动启用）。"""
    store.ensure_seeded()
    raw, meta = _extract_payload(payload)
    schema_before = raw.get("schema_version") if isinstance(raw, dict) else None
    try:
        migrated = migrate_pack_payload(raw)
    except MigrationError as exc:
        raise _workshop_error(
            422, f"模式包版本无法导入：{exc}",
            detail={
                "source": "import", "error": str(exc),
                "validation": {"ok": False, "errors": [str(exc)], "warnings": []},
            },
        ) from exc

    validation = validate_pack_dict(migrated)
    if not validation.ok or validation.pack is None:
        raise _workshop_error(
            422, "导入的模式包未通过校验",
            detail={
                "source": "import", "error": "导入的模式包未通过校验",
                "validation": {
                    "ok": False, "errors": list(validation.errors),
                    "warnings": list(validation.warnings),
                },
            },
        )
    pack_dict = validation.pack.model_dump()
    original_id = str(pack_dict["id"])
    unique_id = store.unique_pack_id(original_id)
    renamed = unique_id != original_id
    if renamed:
        pack_dict["id"] = unique_id
    existing_names = {
        str((row.get("pack") or {}).get("name") or "")
        for row in store.list_records()
    }
    original_name = str(pack_dict.get("name") or "导入模式")
    if renamed or original_name in existing_names:
        suffix = "（导入副本）"
        pack_dict["name"] = original_name[:48 - len(suffix)] + suffix
    # 改 id / name 后复验（并确保迁移后模型 dump 仍合 schema）。
    recheck = validate_pack_dict(pack_dict)
    if not recheck.ok or recheck.pack is None:
        raise _workshop_error(
            422, "导入的模式包在规整 id/名称后未通过校验",
            detail={
                "source": "import", "error": "导入的模式包在规整 id/名称后未通过校验",
                "validation": {
                    "ok": False, "errors": list(recheck.errors),
                    "warnings": list(recheck.warnings),
                },
            },
        )
    pack = recheck.pack
    runs = _simulation_runs(simulate_runs)
    simulation = simulate_pack(pack, runs=runs)
    if not simulation.get("ok"):
        raise _workshop_error(
            422, "导入的模式包未通过自动模拟，未保存",
            detail={
                "source": "import",
                "error": "导入的模式包未通过自动模拟（可能存在死路/越界/无法收束）",
                "validation": {"ok": True, "errors": [], "warnings": list(recheck.warnings)},
                "simulation": simulation,
            },
        )

    now = _now()
    notes: list[str] = [
        "从模式包导出文件导入：已重新校验并自动模拟；保存为草稿，未自动启用。"
    ]
    migrated_from: str | None = None
    if isinstance(schema_before, str) and schema_before != SCHEMA_VERSION:
        migrated_from = schema_before
        notes.append(
            f"已将规则包从 {schema_before} 迁移到 {SCHEMA_VERSION}（只补默认权限，不改数值与规则）。"
        )
    if renamed:
        notes.append(
            f"原 id「{original_id}」已存在，另存为「{unique_id}」；已有模式包保持不变。"
        )
    if pack_dict["name"] != original_name:
        notes.append(f"名称与现有模式包重名，已标记为「{pack_dict['name']}」。")
    imported_from = {
        "original_id": original_id,
        "original_name": original_name,
        "schema_version": str(schema_before or ""),
        "format": meta.get("format"),
        "source_id": meta.get("source_id"),
        "source_revision": meta.get("source_revision"),
        "source_name": meta.get("source_name"),
    }
    record: dict[str, Any] = {
        "id": pack.id,
        "revision": 1,
        "status": "draft",
        "builtin": False,
        "created_at": now,
        "updated_at": now,
        "enabled_at": None,
        "generation": {
            "source": "import",
            "prompt": f"导入模式包：{meta.get('source_id') or original_id}",
            "attempts": [{
                "attempt": 1, "ok": True, "phase": "import",
                "errors": [], "simulation_ok": True,
            }],
            "repaired": False,
            "notes": notes,
            "usage": {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "forked_from": None,
            "imported_from": imported_from,
            "created_at": now,
        },
        "validation": {
            "ok": True, "errors": [], "warnings": list(recheck.warnings),
            "validated_at": now,
        },
        "simulation": simulation,
        "pack": pack.model_dump(),
    }
    saved = store.put_record(record)
    notice = f"已导入为草稿「{saved['pack']['name']}」r1（校验与自动模拟通过）"
    if renamed:
        notice += "；原 id 已存在，已另存副本"
    if migrated_from:
        notice += f"；{migrated_from} 已迁移到 {SCHEMA_VERSION}"
    return {
        "ok": True,
        "record": saved,
        "created": True,
        "renamed": renamed,
        "original_id": original_id,
        "migrated_from": migrated_from,
        "notice": notice,
    }


__all__ = [
    "EXPORT_FORMAT", "MAX_IMPORT_BYTES", "build_export", "export_filename",
    "import_pack",
]
