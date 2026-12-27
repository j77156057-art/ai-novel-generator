# -*- coding: utf-8 -*-
"""WritingPack 文件存储：内置模板播种 + 自定义包 + 按项目启停。

数据只写本地文件目录（默认 `backend/data/writing_packs`，已 .gitignore），不写数据库；
启用/停用是按项目记录的（`enabled_projects`），未启用任何写作包的项目行为不变。
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.writing_packs.demo import BUILTIN_PACK_IDS, builtin_packs
from app.writing_packs.schema import PACK_ID_PATTERN, PACK_ID_RE, SURFACES
from app.writing_packs.validation import validate_with_preview

_WRITE_LOCK = threading.RLock()
_SURFACE_ORDER = {"workflow": 0, "chapter_view": 1, "setting_panel": 2}


class WritingPackStoreError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _default_root() -> Path:
    from app.config import settings

    raw = str(getattr(settings, "writing_pack_dir", "") or "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[2] / "data" / "writing_packs"


def _atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _valid_id(pack_id: str) -> bool:
    return isinstance(pack_id, str) and bool(PACK_ID_RE.fullmatch(pack_id))


class WritingPackStore:
    def __init__(self, root: str | Path | None = None):
        self.root = Path(root) if root is not None else _default_root()
        self.packs_dir = self.root / "packs"

    def _path(self, pack_id: str) -> Path:
        if not _valid_id(pack_id):
            raise WritingPackStoreError(f"非法的写作包 id：{pack_id!r}")
        return self.packs_dir / f"{pack_id}.json"

    def new_id(self) -> str:
        return "writing-" + uuid.uuid4().hex[:8]

    def unique_pack_id(self, proposed: str) -> str:
        """规整为合法 id，并避免与已有记录冲突（追加 -2/-3…）。"""
        raw = str(proposed or "").strip().lower()
        raw = re.sub(r"[^a-z0-9-]+", "-", raw).strip("-")
        if not raw or not raw[0].isalpha():
            raw = "writing-" + raw if raw else self.new_id()
        raw = raw[:44]
        if not PACK_ID_RE.fullmatch(raw):
            raw = self.new_id()
        candidate = raw
        suffix = 2
        while self._path(candidate).exists():
            tail = f"-{suffix}"
            candidate = raw[: 48 - len(tail)] + tail
            suffix += 1
        return candidate

    def ensure_seeded(self) -> None:
        """播种三个内置模板（id 固定；已存在不覆盖用户文件）。默认不启用任何项目。"""
        now = _now()
        for pack in builtin_packs():
            pid = str(pack["id"])
            path = self._path(pid)
            if path.exists():
                continue
            checked = validate_with_preview(pack)
            if not checked["ok"]:
                raise WritingPackStoreError(f"内置写作包 {pid} 校验失败：{'；'.join(checked['errors'][:3])}")
            record = {
                "id": pid, "revision": 1, "builtin": True,
                "enabled_projects": [], "enabled_at": {},
                "created_at": now, "updated_at": now,
                "generation": {
                    "source": "builtin", "prompt": "", "attempts": [], "repaired": False,
                    "notes": ["内置写作包模板；默认不启用任何项目，需要作者手动启用"],
                    "usage": {}, "forked_from": None, "created_at": now,
                },
                "validation": {"ok": True, "errors": [], "warnings": checked["warnings"],
                               "validated_at": now},
                "preview": checked["preview"],
                "pack": pack,
            }
            with _WRITE_LOCK:
                _atomic_write(path, record)

    def put_record(self, record: dict[str, Any]) -> dict[str, Any]:
        record = dict(record)
        record["updated_at"] = record.get("updated_at") or _now()
        path = self._path(str(record.get("id") or ""))
        with _WRITE_LOCK:
            _atomic_write(path, record)
        return record

    def get_record(self, pack_id: str) -> dict[str, Any] | None:
        try:
            path = self._path(pack_id)
        except WritingPackStoreError:
            return None
        # 首次读取前播种内置模板（幂等；已存在不覆盖），避免"未先 list 就读不到内置包"。
        self.ensure_seeded()
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise WritingPackStoreError(f"读取写作包失败：{pack_id}：{exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("pack"), dict):
            raise WritingPackStoreError(f"写作包文件损坏：{pack_id}")
        data.setdefault("enabled_projects", [])
        data.setdefault("enabled_at", {})
        return data

    def list_records(self) -> list[dict[str, Any]]:
        self.ensure_seeded()
        if not self.packs_dir.exists():
            return []
        records: list[dict[str, Any]] = []
        for path in sorted(self.packs_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("id") and isinstance(data.get("pack"), dict):
                data.setdefault("enabled_projects", [])
                data.setdefault("enabled_at", {})
                records.append(data)
        records.sort(key=lambda r: (
            0 if r.get("builtin") else 1,
            _SURFACE_ORDER.get(str((r.get("pack") or {}).get("surface") or ""), 9),
            str(r.get("created_at") or ""),
            str(r.get("id") or ""),
        ))
        return records

    def list_active(self, project_id: int) -> list[dict[str, Any]]:
        """当前项目已启用的写作包；按启用时间/内置顺序稳定排序。"""
        try:
            pid = int(project_id)
        except (TypeError, ValueError):
            return []
        active = [
            rec for rec in self.list_records()
            if pid in [int(x) for x in (rec.get("enabled_projects") or []) if str(x).lstrip("-").isdigit()]
        ]
        active.sort(key=lambda r: (
            _SURFACE_ORDER.get(str((r.get("pack") or {}).get("surface") or ""), 9),
            str((r.get("enabled_at") or {}).get(str(pid)) or ""),
            str(r.get("id") or ""),
        ))
        return active

    def mark_enabled(self, pack_id: str, project_id: int) -> dict[str, Any]:
        record = self.get_record(pack_id)
        if record is None:
            raise WritingPackStoreError(f"找不到写作包 {pack_id}")
        pid = int(project_id)
        enabled = [int(x) for x in (record.get("enabled_projects") or [])]
        if pid not in enabled:
            enabled.append(pid)
        record["enabled_projects"] = sorted(enabled)
        record.setdefault("enabled_at", {})[str(pid)] = _now()
        record["updated_at"] = _now()
        return self.put_record(record)

    def mark_disabled(self, pack_id: str, project_id: int) -> dict[str, Any]:
        record = self.get_record(pack_id)
        if record is None:
            raise WritingPackStoreError(f"找不到写作包 {pack_id}")
        pid = int(project_id)
        record["enabled_projects"] = sorted(
            int(x) for x in (record.get("enabled_projects") or []) if int(x) != pid
        )
        enabled_at = record.get("enabled_at") or {}
        enabled_at.pop(str(pid), None)
        record["enabled_at"] = enabled_at
        record["updated_at"] = _now()
        return self.put_record(record)


__all__ = ["WritingPackStore", "WritingPackStoreError", "BUILTIN_PACK_IDS", "SURFACES"]
