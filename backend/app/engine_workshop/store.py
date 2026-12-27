# -*- coding: utf-8 -*-
"""引擎工坊的文件存储（提案记录；不触碰 SQLite / 真实库）。

- `proposals/<id>.json`：提案 + 补丁 + 门禁证据 + 审批记录（原子写）；
- `worktrees/<id>/`：运行期间的临时 git worktree（跑完由 service 清理）；
- `gates/<id>/`：门禁产生的临时 DB / pytest 临时目录（跑完清理）。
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

_ID_RE = re.compile(r"^ep-[a-z0-9]{6,16}$")
_WRITE_LOCK = threading.RLock()


class EngineWorkshopStoreError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _default_root() -> Path:
    from app.config import settings

    raw = str(getattr(settings, "engine_workshop_dir", "") or "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[2] / "data" / "engine_workshop"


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


class EngineWorkshopStore:
    def __init__(self, root: str | Path | None = None):
        self.root = Path(root) if root is not None else _default_root()
        self.proposals_dir = self.root / "proposals"
        self.worktrees_dir = self.root / "worktrees"
        self.gates_dir = self.root / "gates"

    def _path(self, proposal_id: str) -> Path:
        if not isinstance(proposal_id, str) or not _ID_RE.fullmatch(proposal_id):
            raise EngineWorkshopStoreError(f"非法的提案 id：{proposal_id!r}")
        return self.proposals_dir / f"{proposal_id}.json"

    def new_id(self) -> str:
        return "ep-" + uuid.uuid4().hex[:10]

    def put(self, record: dict[str, Any]) -> dict[str, Any]:
        record = dict(record)
        record["updated_at"] = record.get("updated_at") or _now()
        path = self._path(str(record.get("id") or ""))
        with _WRITE_LOCK:
            _atomic_write(path, record)
        return record

    def get(self, proposal_id: str) -> dict[str, Any] | None:
        try:
            path = self._path(proposal_id)
        except EngineWorkshopStoreError:
            return None
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EngineWorkshopStoreError(f"读取提案失败：{proposal_id}：{exc}") from exc
        if not isinstance(data, dict):
            raise EngineWorkshopStoreError(f"提案文件损坏：{proposal_id}")
        return data

    def list(self) -> list[dict[str, Any]]:
        if not self.proposals_dir.exists():
            return []
        out: list[dict[str, Any]] = []
        for path in sorted(self.proposals_dir.glob("ep-*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("id"):
                out.append(data)
        out.sort(key=lambda r: (str(r.get("updated_at") or ""), str(r.get("created_at") or "")), reverse=True)
        return out

    def delete(self, proposal_id: str) -> bool:
        path = self._path(proposal_id)
        with _WRITE_LOCK:
            if not path.exists():
                return False
            path.unlink()
        return True


__all__ = ["EngineWorkshopStore", "EngineWorkshopStoreError", "_now"]
