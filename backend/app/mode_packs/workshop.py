# -*- coding: utf-8 -*-
"""模式工坊业务层：生成/校验/模拟/启用/停用与记录版本。

状态机（MVP）：
- draft：生成或修改后的待验证/待启用版本；只有 draft/disabled 能被继续修改；
- enabled：通过完整校验 + 自动模拟后启用，出现在文游入口；
- disabled：被作者停用；可重新校验并启用。
任何编辑（in-place）都会 revision+1 且回到 draft，避免「改完包后旧局/入口直接换规则」。
编辑内置示范包不覆盖内置包，而是 fork 出一个 draft 副本。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from app.mode_packs.author import AuthoringResult, author_mode_pack
from app.mode_packs.demo import DEMO_PACK_ID
from app.mode_packs.schema import PACK_ID_PATTERN, ModePack
from app.mode_packs.simulate import simulate_pack
from app.mode_packs.store import ModePackStore
from app.mode_packs.validation import validate_pack_dict


class WorkshopError(Exception):
    def __init__(self, status_code: int, message: str, *, detail: Any | None = None):
        super().__init__(message)
        self.status_code = int(status_code)
        self.message = message
        self.detail = detail if detail is not None else message


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validation_payload(ok: bool, errors: list[str], warnings: list[str]) -> dict[str, Any]:
    return {
        "ok": bool(ok), "errors": list(errors), "warnings": list(warnings),
        "validated_at": _now(),
    }


def _simulation_runs(value: Any, default: int = 12, maximum: int = 60) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(4, min(n, maximum))


def _authoring_payload(result: AuthoringResult) -> dict[str, Any]:
    return {
        "ok": result.ok,
        "source": result.source,
        "error": result.error,
        "attempts": result.attempts,
        "notes": result.notes,
        "usage": result.usage,
        "validation": result.validation,
        "simulation": result.simulation,
    }


def _generation_meta(result: AuthoringResult, prompt: str, *, created_at: str,
                     forked_from: str | None = None) -> dict[str, Any]:
    return {
        "source": result.source,
        "prompt": prompt,
        "attempts": result.attempts,
        "repaired": len(result.attempts) > 1 and result.ok,
        "notes": result.notes,
        "usage": result.usage,
        "forked_from": forked_from,
        "created_at": created_at,
    }


def _refresh_record_ids(store: ModePackStore, pack_dict: dict[str, Any],
                        *, editing: dict[str, Any] | None) -> tuple[dict[str, Any], str | None, bool]:
    """返回 (pack_dict, forked_from, changed_id)。保证新包 id/name 不与现有记录冲突。"""
    if editing is not None:
        existing_pack = editing.get("pack") or {}
        existing_id = str(editing.get("id") or existing_pack.get("id") or "")
        if editing.get("builtin"):
            new_id = store.unique_pack_id(f"{existing_id}-custom")
            pack_dict["id"] = new_id
            old_name = str(pack_dict.get("name") or existing_pack.get("name") or "")
            existing_names = {
                str((r.get("pack") or {}).get("name") or "")
                for r in store.list_records()
            }
            if old_name in existing_names or old_name == str(existing_pack.get("name") or ""):
                suffix = "（定制）"
                pack_dict["name"] = old_name[:48 - len(suffix)] + suffix
            return pack_dict, existing_id, True
        pack_dict["id"] = existing_id
        return pack_dict, None, False

    proposed = str(pack_dict.get("id") or "")
    unique_id = store.unique_pack_id(proposed)
    changed = unique_id != proposed
    pack_dict["id"] = unique_id
    if changed:
        existing_names = {
            str((r.get("pack") or {}).get("name") or "")
            for r in store.list_records()
        }
        name = str(pack_dict.get("name") or "自定义模式")
        if name in existing_names:
            suffix = " · 定制"
            pack_dict["name"] = name[:48 - len(suffix)] + suffix
    return pack_dict, None, changed


def generate_pack(
    store: ModePackStore,
    prompt: str,
    *,
    pack_id: str | None = None,
    base_revision: int | None = None,
    provider: Any = None,
    simulate_runs: int = 12,
    max_attempts: int = 3,
) -> dict[str, Any]:
    store.ensure_seeded()
    editing: dict[str, Any] | None = None
    prompt_text = str(prompt or "").strip()
    if pack_id:
        editing = store.get_record(pack_id)
        if editing is None:
            raise WorkshopError(404, f"找不到模式包 {pack_id}")
        if base_revision is None:
            raise WorkshopError(422, "编辑模式包必须提供 base_revision，避免覆盖别人的修改")
        if int(base_revision) != int(editing.get("revision") or 1):
            raise WorkshopError(
                409,
                f"模式包已被更新（当前 r{editing.get('revision')}），请先刷新再修改",
            )
        existing_pack = editing.get("pack")
        fixed_id = None
        if not editing.get("builtin"):
            fixed_id = str(editing.get("id"))
        result = author_mode_pack(
            prompt_text, existing_pack=existing_pack, provider=provider,
            max_attempts=max_attempts, simulate_runs=_simulation_runs(simulate_runs),
            mode_pack_id=fixed_id,
        )
    else:
        result = author_mode_pack(
            prompt_text, existing_pack=None, provider=provider,
            max_attempts=max_attempts, simulate_runs=_simulation_runs(simulate_runs),
        )

    if not result.ok or not isinstance(result.pack, dict):
        raise WorkshopError(
            422, result.error or "模式包生成/修改未通过校验",
            detail=_authoring_payload(result),
        )

    pack_dict = dict(result.pack)
    pack_dict, forked_from, _changed = _refresh_record_ids(store, pack_dict, editing=editing)
    # 改 id / 改 name 后复验一遍（语义校验不依赖 id，但保持「落盘前一定过最新校验」纪律）。
    validation = validate_pack_dict(pack_dict)
    if not validation.ok or validation.pack is None:
        result.ok = False
        result.error = "运行 ID/名称规整后校验失败：" + "；".join(validation.errors[:5])
        result.validation = {"ok": False, "errors": validation.errors, "warnings": validation.warnings}
        raise WorkshopError(422, result.error, detail=_authoring_payload(result))
    pack = validation.pack
    final_sim = result.simulation
    if not isinstance(final_sim, dict) or not final_sim.get("ok"):
        final_sim = simulate_pack(pack, runs=_simulation_runs(simulate_runs))
    if not final_sim.get("ok"):
        raise WorkshopError(
            422, "自动模拟未通过，模式包未保存",
            detail={
                **_authoring_payload(result),
                "validation": {"ok": True, "errors": [], "warnings": validation.warnings},
                "simulation": final_sim,
                "error": "自动模拟未通过（可能存在死路/越界/无法收束）",
            },
        )

    now = _now()
    in_place = editing is not None and not editing.get("builtin")
    if in_place:
        revision = int(editing.get("revision") or 1) + 1
        created_at = str(editing.get("created_at") or now)
    else:
        revision = 1
        created_at = now
    record: dict[str, Any] = {
        "id": pack.id,
        "revision": revision,
        "status": "draft",
        "builtin": False,
        "created_at": created_at,
        "updated_at": now,
        "enabled_at": None,
        "generation": _generation_meta(
            result, prompt_text, created_at=now, forked_from=forked_from
        ),
        "validation": _validation_payload(True, [], validation.warnings),
        "simulation": final_sim,
        "pack": pack.model_dump(),
    }
    saved = store.put_record(record)
    return {
        "ok": True,
        "created": not in_place,
        "edited": in_place,
        "forked": forked_from is not None,
        "forked_from": forked_from,
        "record": saved,
        "authoring": _authoring_payload(result),
    }


def _require(store: ModePackStore, pack_id: str) -> dict[str, Any]:
    record = store.get_record(pack_id)
    if record is None:
        raise WorkshopError(404, f"找不到模式包 {pack_id}")
    return record


def record_pack(record: dict[str, Any]) -> ModePack:
    validation = validate_pack_dict(record.get("pack") or {})
    if not validation.ok or validation.pack is None:
        raise WorkshopError(
            422, "模式包规则无法读取",
            detail={"validation": {"ok": False, "errors": validation.errors,
                                   "warnings": validation.warnings}},
        )
    return validation.pack


def validate_record(store: ModePackStore, pack_id: str, *, simulate_runs: int = 6) -> dict[str, Any]:
    record = _require(store, pack_id)
    validation = validate_pack_dict(record.get("pack"))
    now = _now()
    if not validation.ok or validation.pack is None:
        record["validation"] = _validation_payload(False, validation.errors, validation.warnings)
        record["updated_at"] = now
        store.put_record(record)
        return {
            "ok": False,
            "record": record,
            "validation": record["validation"],
            "simulation": None,
        }
    sim = simulate_pack(validation.pack, runs=_simulation_runs(simulate_runs))
    record["validation"] = _validation_payload(True, [], validation.warnings)
    record["simulation"] = sim
    record["updated_at"] = now
    store.put_record(record)
    return {
        "ok": bool(sim.get("ok")),
        "record": record,
        "validation": record["validation"],
        "simulation": sim,
    }


def simulate_record(store: ModePackStore, pack_id: str, *, runs: int = 24,
                    strategy: str = "mixed") -> dict[str, Any]:
    record = _require(store, pack_id)
    validation = validate_pack_dict(record.get("pack"))
    if not validation.ok or validation.pack is None:
        raise WorkshopError(
            422, "模式包校验未通过，无法模拟",
            detail={"validation": {"ok": False, "errors": validation.errors,
                                   "warnings": validation.warnings}},
        )
    try:
        sim = simulate_pack(validation.pack, runs=max(1, min(int(runs), 80)), strategy=strategy)
    except ValueError as exc:
        raise WorkshopError(422, str(exc)) from exc
    record["simulation"] = sim
    record["updated_at"] = _now()
    saved = store.put_record(record)
    return {"ok": bool(sim.get("ok")), "record": saved, "simulation": sim}


def enable_record(store: ModePackStore, pack_id: str, *, revision: int | None = None,
                  simulate_runs: int = 24) -> dict[str, Any]:
    record = _require(store, pack_id)
    if revision is not None and int(revision) != int(record.get("revision") or 1):
        raise WorkshopError(
            409, f"模式包已更新到 r{record.get('revision')}，请刷新预览后再启用",
        )
    validation = validate_pack_dict(record.get("pack"))
    if not validation.ok or validation.pack is None:
        record["validation"] = _validation_payload(False, validation.errors, validation.warnings)
        record["updated_at"] = _now()
        store.put_record(record)
        raise WorkshopError(
            422, "模式包校验未通过，不能启用",
            detail={"validation": record["validation"]},
        )
    sim = simulate_pack(validation.pack, runs=_simulation_runs(simulate_runs, default=24))
    if not sim.get("ok"):
        record["validation"] = _validation_payload(True, [], validation.warnings)
        record["simulation"] = sim
        record["updated_at"] = _now()
        store.put_record(record)
        raise WorkshopError(
            422, "自动模拟未通过，不能启用",
            detail={"validation": record["validation"], "simulation": sim},
        )
    now = _now()
    record["validation"] = _validation_payload(True, [], validation.warnings)
    record["simulation"] = sim
    record["validated_revision"] = int(record.get("revision") or 1)
    record["status"] = "enabled"
    record["enabled_at"] = now
    record["updated_at"] = now
    saved = store.put_record(record)
    return {"ok": True, "record": saved, "validation": saved["validation"], "simulation": sim}


def disable_record(store: ModePackStore, pack_id: str) -> dict[str, Any]:
    record = _require(store, pack_id)
    record["status"] = "disabled"
    record["enabled_at"] = None
    record["updated_at"] = _now()
    saved = store.put_record(record)
    return {"ok": True, "record": saved}


__all__ = [
    "WorkshopError", "generate_pack", "validate_record", "simulate_record",
    "enable_record", "disable_record", "record_pack", "DEMO_PACK_ID",
]
