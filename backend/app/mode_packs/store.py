# -*- coding: utf-8 -*-
"""模式包与「模式包局」的文件存储。

设计取舍（MVP）：
- 不改 `models.py` / `db.py`：模式包与局存档是本地运行数据，放独立目录，
  默认 `backend/data/mode_packs/`（已 .gitignore），测试可指向临时目录。
- 每个包一个 JSON（`packs/{id}.json`）；每局一个 JSON（`sessions/p{pid}/s{id}.json`）。
- 写入走临时文件 + `os.replace`；包 id / 项目 id 严格校验，避免路径穿越。
- 局存档内嵌生成时的 `pack_snapshot`：之后改包/重生成不会改到已有存档的运行规则。
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.mode_packs.demo import DEMO_PACK_ID, build_xiuxian_pack
from app.mode_packs.migrations import MigrationError, migrate_pack_payload
from app.mode_packs.schema import PACK_ID_PATTERN
from app.mode_packs.simulate import simulate_pack
from app.mode_packs.validation import validate_pack_dict

_PACK_ID = re.compile(PACK_ID_PATTERN)
_WRITE_LOCK = threading.RLock()


class PackStoreError(RuntimeError):
    """存储层错误（IO/JSON/非法 id）；路由层转成可读的 500/404。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _default_root() -> Path:
    # 延迟 import，方便单测在导入 app.config 前改环境；也让本模块可独立使用。
    from app.config import settings

    raw = str(getattr(settings, "mode_pack_dir", "") or "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[2] / "data" / "mode_packs"


def _atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_name(
        f".{path.name}.tmp-{os.getpid()}-{threading.get_ident()}"
    )
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _migrate_record(data: dict[str, Any]) -> dict[str, Any]:
    """读取时把旧版本 pack 迁移到当前 schema（内存中；不自动改写磁盘上的历史文件）。"""
    record = dict(data)
    pack = record.get("pack")
    if isinstance(pack, dict):
        try:
            record["pack"] = migrate_pack_payload(pack)
        except MigrationError:
            # 未知/未来版本不在读取时吞掉：留给后续操作/校验返回可读错误。
            pass
    return record


def _pack_summary(record: dict[str, Any]) -> dict[str, Any]:
    pack = record.get("pack") or {}
    return {
        "id": str(pack.get("id") or record.get("id") or ""),
        "name": str(pack.get("name") or ""),
        "description": str(pack.get("description") or ""),
        "glyph": str(pack.get("glyph") or "✦"),
        "accent": str(pack.get("accent") or "#166953"),
        "status": record.get("status") or "draft",
        "builtin": bool(record.get("builtin")),
        "revision": int(record.get("revision") or 1),
        "attribute_count": len(pack.get("attributes") or []),
        "derived_count": len(pack.get("derived") or []),
        "action_count": len(pack.get("actions") or []),
        "ending_count": len(pack.get("endings") or []),
        "turn_label": (pack.get("turn") or {}).get("label") or "回合",
        "max_turns": (pack.get("turn") or {}).get("max_turns") or 0,
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "enabled_at": record.get("enabled_at"),
    }


class ModePackStore:
    def __init__(self, root: str | Path | None = None):
        self.root = Path(root) if root is not None else _default_root()
        self.packs_dir = self.root / "packs"
        self.sessions_dir = self.root / "sessions"

    # ── 路径与基础读写 ──────────────────────────────────────────────────────
    def _pack_path(self, pack_id: str) -> Path:
        if not isinstance(pack_id, str) or not _PACK_ID.match(pack_id):
            raise PackStoreError(f"非法的模式包 id：{pack_id!r}")
        return self.packs_dir / f"{pack_id}.json"

    def _session_dir(self, pid: int) -> Path:
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            raise PackStoreError(f"非法的项目 id：{pid!r}")
        return self.sessions_dir / f"p{pid}"

    def _session_path(self, pid: int, sid: int) -> Path:
        if not isinstance(sid, int) or isinstance(sid, bool) or sid <= 0:
            raise PackStoreError(f"非法的局 id：{sid!r}")
        return self._session_dir(pid) / f"s{sid}.json"

    # ── 模式包 ──────────────────────────────────────────────────────────────
    def list_records(self) -> list[dict[str, Any]]:
        self.ensure_seeded()
        records: list[dict[str, Any]] = []
        if not self.packs_dir.exists():
            return records
        for path in sorted(self.packs_dir.glob("*.json")):
            try:
                data = _read_json(path)
            except (OSError, ValueError) as exc:
                raise PackStoreError(f"读取模式包失败：{path.name}：{exc}") from exc
            if isinstance(data, dict) and isinstance(data.get("pack"), dict):
                records.append(_migrate_record(data))
        # 内置示范置顶；其余按最近更新倒序。
        builtin = [r for r in records if r.get("builtin")]
        custom = sorted(
            [r for r in records if not r.get("builtin")],
            key=lambda r: (str(r.get("updated_at") or ""), int(r.get("revision") or 0)),
            reverse=True,
        )
        return builtin + custom

    def get_record(self, pack_id: str) -> dict[str, Any] | None:
        try:
            path = self._pack_path(pack_id)
        except PackStoreError:
            return None
        if not path.exists():
            return None
        try:
            data = _read_json(path)
        except (OSError, ValueError) as exc:
            raise PackStoreError(f"读取模式包失败：{pack_id}：{exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("pack"), dict):
            raise PackStoreError(f"模式包文件损坏：{pack_id}")
        return _migrate_record(data)

    def put_record(self, record: dict[str, Any]) -> dict[str, Any]:
        pack = record.get("pack")
        if not isinstance(pack, dict):
            raise PackStoreError("record.pack 缺失")
        try:
            pack = migrate_pack_payload(pack)
        except MigrationError as exc:
            raise PackStoreError(f"模式包版本无法写入：{exc}") from exc
        pack_id = str(pack.get("id") or record.get("id") or "")
        path = self._pack_path(pack_id)
        record = dict(record)
        record["id"] = pack_id
        record["pack"] = pack
        if not record.get("created_at"):
            record["created_at"] = _now()
        record["updated_at"] = record.get("updated_at") or _now()
        with _WRITE_LOCK:
            _atomic_write(path, record)
        return record

    def delete_record(self, pack_id: str) -> bool:
        path = self._pack_path(pack_id)
        with _WRITE_LOCK:
            if not path.exists():
                return False
            path.unlink()
        return True

    def unique_pack_id(self, proposed: str, *, exclude: str | None = None) -> str:
        base = re.sub(r"[^a-z0-9-]+", "-", str(proposed or "").lower()).strip("-")
        if not base or not base[0].isalpha():
            base = "mode-pack" + (f"-{base}" if base else "")
        base = base[:40]
        candidate = base
        n = 2
        while True:
            if candidate != exclude and self.get_record(candidate) is None:
                return candidate
            suffix = f"-{n}"
            candidate = base[:48 - len(suffix)] + suffix
            n += 1

    def ensure_seeded(self) -> None:
        """首次使用时种入内置修仙示范包（已启用，可停用/修改）。"""
        self.packs_dir.mkdir(parents=True, exist_ok=True)
        with _WRITE_LOCK:
            existing = self.get_record(DEMO_PACK_ID)
            if existing is not None:
                return
            raw = build_xiuxian_pack()
            validation = validate_pack_dict(raw)
            if not validation.ok or validation.pack is None:
                raise PackStoreError(
                    "内置修仙模式包校验失败：" + "；".join(validation.errors[:5])
                )
            simulation = simulate_pack(validation.pack, runs=12)
            now = _now()
            record = {
                "id": DEMO_PACK_ID,
                "revision": 1,
                "status": "enabled" if simulation.get("ok") else "draft",
                "builtin": True,
                "created_at": now,
                "updated_at": now,
                "enabled_at": now if simulation.get("ok") else None,
                "generation": {
                    "source": "builtin",
                    "prompt": "内置示范：修仙宗门模拟器",
                    "attempts": 0,
                    "repaired": False,
                    "notes": [
                        "内置 ModePack v2 示范；24 基础属性 + 6 派生属性；"
                        "2 个自定义面板（只读指标）；未声明脚本/网络/文件权限。"
                    ],
                    "created_at": now,
                },
                "validation": {
                    "ok": True,
                    "errors": [],
                    "warnings": validation.warnings,
                    "validated_at": now,
                },
                "simulation": simulation,
                "pack": validation.pack.model_dump(),
            }
            _atomic_write(self._pack_path(DEMO_PACK_ID), record)

    def list_enabled(self) -> list[dict[str, Any]]:
        return [
            _pack_summary(record) for record in self.list_records()
            if record.get("status") == "enabled"
        ]

    # ── 模式包局存档 ────────────────────────────────────────────────────────
    def list_sessions(self, pid: int) -> list[dict[str, Any]]:
        directory = self._session_dir(pid)
        if not directory.exists():
            return []
        out: list[dict[str, Any]] = []
        for path in sorted(directory.glob("s*.json"), key=lambda p: _sid_from_name(p.name)):
            try:
                data = _read_json(path)
            except (OSError, ValueError) as exc:
                raise PackStoreError(f"读取模式包存档失败：{path.name}：{exc}") from exc
            if isinstance(data, dict):
                out.append(data)
        return out

    def next_session_id(self, pid: int) -> int:
        directory = self._session_dir(pid)
        if not directory.exists():
            return 1
        nums: list[int] = []
        for path in directory.glob("s*.json"):
            try:
                nums.append(_sid_from_name(path.name))
            except ValueError:
                continue
        return max(nums, default=0) + 1

    def get_session(self, pid: int, sid: int) -> dict[str, Any] | None:
        path = self._session_path(pid, sid)
        if not path.exists():
            return None
        try:
            data = _read_json(path)
        except (OSError, ValueError) as exc:
            raise PackStoreError(f"读取模式包存档失败：{exc}") from exc
        return data if isinstance(data, dict) else None

    def put_session(self, pid: int, session: dict[str, Any]) -> dict[str, Any]:
        sid = int(session.get("id") or 0)
        path = self._session_path(pid, sid)
        with _WRITE_LOCK:
            _atomic_write(path, session)
        return session


def _sid_from_name(name: str) -> int:
    m = re.fullmatch(r"s(\d+)\.json", name)
    if not m:
        raise ValueError(f"不是存档文件名：{name}")
    return int(m.group(1))


def session_summary(session: dict[str, Any]) -> dict[str, Any]:
    pack = session.get("pack_snapshot") if isinstance(session.get("pack_snapshot"), dict) else {}
    state = session.get("state") if isinstance(session.get("state"), dict) else {}
    ending = state.get("ending") if isinstance(state.get("ending"), dict) else None
    status = str(state.get("status") or "active")
    turn = int(state.get("turn") or 1)
    return {
        "id": int(session.get("id") or 0),
        "project_id": int(session.get("project_id") or 0),
        "pack_id": str(session.get("pack_id") or ""),
        "pack_revision": int(session.get("pack_revision") or 1),
        "pack_name": str(pack.get("name") or session.get("pack_name") or ""),
        "pack_glyph": str(pack.get("glyph") or "✦"),
        "pack_accent": str(pack.get("accent") or "#166953"),
        "title": str(session.get("title") or pack.get("name") or "模式包试玩"),
        "status": status,
        "turn": turn,
        # 以开局快照里的回合定义为准（例如修仙包是「年」，不是通用「回合」）。
        "max_turns": int((pack.get("turn") or {}).get("max_turns") or session.get("max_turns") or 0),
        "turn_label": str((pack.get("turn") or {}).get("label") or session.get("turn_label") or "回合"),
        "ending": ending,
        "event_count": len(state.get("log") or []),
        "created_at": session.get("created_at"),
        "updated_at": session.get("updated_at"),
        "preview": bool(session.get("preview")),
    }


__all__ = ["PackStoreError", "ModePackStore", "session_summary"]
