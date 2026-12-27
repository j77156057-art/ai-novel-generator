# -*- coding: utf-8 -*-
"""「模式包局」：启用后的 ModePack 在具体项目里开局/行动/存档。

与旧 `/api/projects/{pid}/play/*` 完全分离：
- 旧 5 模式仍走 `play.py` / `theatre.py` / `AssistantMessage(kind="play_session")`；
- 模式包局走本模块 + `ModePackStore` 文件存档（`sessions/p{pid}/s{id}.json`），
  不改 `models.py`、不改旧路由/前端 TheatreView；
- 每局内嵌开局时的 `pack_snapshot`，因此后续改包/升级模式包不会改变已开局存档。
"""
from __future__ import annotations

import re
import threading
from datetime import datetime, timezone
from typing import Any

from app.mode_packs.engine import (
    ModeRuntimeError, initial_state, render_snapshot, resolve_action,
)
from app.mode_packs.migrations import MigrationError, migrate_pack_payload
from app.mode_packs.schema import ModePack
from app.mode_packs.store import ModePackStore, session_summary

_SESSION_LOCK = threading.RLock()
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_MAX_REQUESTS = 400


class PlayError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = int(status_code)
        self.message = message


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _require_request_id(request_id: Any) -> str:
    rid = str(request_id or "").strip()
    if not _REQUEST_ID.fullmatch(rid):
        raise PlayError(422, "request_id 必须是 8–64 位字母/数字/下划线/连字符")
    return rid


def _load_pack(record: dict[str, Any]) -> ModePack:
    try:
        return ModePack.model_validate(migrate_pack_payload(record.get("pack") or {}))
    except Exception as exc:  # noqa: BLE001
        raise PlayError(422, f"模式包规则无法读取：{exc}") from exc


def _session_pack(session: dict[str, Any]) -> ModePack:
    snapshot = session.get("pack_snapshot")
    if not isinstance(snapshot, dict):
        raise PlayError(422, "这一局缺少开局时的模式包快照，无法继续")
    try:
        # 旧存档的 pack_snapshot 可能是 mode-pack.v1：只在内存里迁移成当前 schema，
        # 不回写历史快照；旧局继续按当时规则与当前引擎（兼容）运行。
        return ModePack.model_validate(migrate_pack_payload(snapshot))
    except Exception as exc:  # noqa: BLE001
        raise PlayError(422, f"这一局的模式包快照无法读取：{exc}") from exc


def _snapshot_for(session: dict[str, Any]) -> dict[str, Any]:
    pack = _session_pack(session)
    state = session.get("state") if isinstance(session.get("state"), dict) else initial_state(pack)
    snap = render_snapshot(
        pack, state, session_id=int(session["id"]),
        pack_revision=int(session.get("pack_revision") or 1), pack_status="enabled",
    )
    snap["session_title"] = session.get("title") or pack.name
    snap["read_only"] = str(state.get("status") or "active") == "ended"
    return snap


def _view(session: dict[str, Any], *, replayed: bool = False) -> dict[str, Any]:
    return {
        "session": session_summary(session),
        "snapshot": _snapshot_for(session),
        "replayed": bool(replayed),
    }


def overview(store: ModePackStore, pid: int) -> dict[str, Any]:
    store.ensure_seeded()
    packs = store.list_enabled()
    sessions = [
        session_summary(item) for item in store.list_sessions(pid)
        if not item.get("preview")
    ]
    sessions.sort(key=lambda item: (int(item.get("id") or 0)), reverse=True)
    return {"packs": packs, "sessions": sessions}


def create_session(store: ModePackStore, pid: int, *, pack_id: str,
                   request_id: Any, title: str | None = None) -> tuple[dict[str, Any], int]:
    """返回 (view, http_status)。幂等重放返回 200，新建返回 201。"""
    rid = _require_request_id(request_id)
    store.ensure_seeded()
    pack_id = str(pack_id or "").strip()
    with _SESSION_LOCK:
        existing_sessions = store.list_sessions(pid)
        for item in existing_sessions:
            if item.get("create_request_id") == rid and not item.get("preview"):
                if str(item.get("pack_id")) != pack_id:
                    raise PlayError(409, "这次请求编号已用于另一款模式包")
                return _view(item, replayed=True), 200
        record = store.get_record(pack_id)
        if record is None:
            raise PlayError(404, f"找不到模式包 {pack_id}")
        if record.get("status") != "enabled":
            raise PlayError(409, "这款模式包尚未启用；请先到模式工坊完成校验并启用。")
        pack = _load_pack(record)
        sid = store.next_session_id(pid)
        state = initial_state(pack)
        now = _now()
        pretty_title = str(title or "").strip()[:80] or pack.name
        session: dict[str, Any] = {
            "id": sid,
            "project_id": int(pid),
            "pack_id": pack.id,
            "pack_revision": int(record.get("revision") or 1),
            "title": pretty_title,
            "create_request_id": rid,
            "seed": 20261227 + int(pid) * 1009 + int(sid) * 7919,
            "created_at": now,
            "updated_at": now,
            "requests": {},
            "last_event": None,
            "pack_snapshot": pack.model_dump(),
            "state": state,
        }
        saved = store.put_session(pid, session)
        return _view(saved), 201


def get_session(store: ModePackStore, pid: int, sid: int) -> dict[str, Any]:
    session = store.get_session(pid, sid)
    if session is None:
        raise PlayError(404, "找不到这一局模式包存档")
    return _view(session)


def apply_action(store: ModePackStore, pid: int, sid: int, *, action_id: str,
                 request_id: Any) -> dict[str, Any]:
    rid = _require_request_id(request_id)
    action_key = str(action_id or "").strip()
    if not action_key:
        raise PlayError(422, "缺少 action_id")
    with _SESSION_LOCK:
        session = store.get_session(pid, sid)
        if session is None:
            raise PlayError(404, "找不到这一局模式包存档")
        requests = dict(session.get("requests") or {})
        if rid in requests:
            if requests[rid] == action_key:
                return _view(session, replayed=True)
            raise PlayError(409, "这次请求编号已经用于另一个行动")
        pack = _session_pack(session)
        state = session.get("state") if isinstance(session.get("state"), dict) else initial_state(pack)
        if state.get("status") == "ended":
            raise PlayError(409, "这一局已经结束，不能再执行行动；可以另开一局。")
        seed = f"{session.get('seed')}:{session.get('id')}:{state.get('turn')}:{action_key}"
        try:
            result = resolve_action(pack, state, action_key, rng_seed=seed)
        except ModeRuntimeError as exc:
            raise PlayError(422, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 —— 规则异常返回可读错误，不让 500 裸露
            raise PlayError(422, f"规则运行时错误：{exc}") from exc
        session = dict(session)
        session["state"] = result["state"]
        session["last_event"] = result["event"]
        session["updated_at"] = _now()
        requests[rid] = action_key
        if len(requests) > _MAX_REQUESTS:
            # 只保留最近若干条，防止存档无限膨胀；进行中的双击重试只依赖最近请求。
            for old in list(requests)[: len(requests) - _MAX_REQUESTS]:
                requests.pop(old, None)
        session["requests"] = requests
        saved = store.put_session(pid, session)
        return _view(saved)


__all__ = [
    "PlayError", "overview", "create_session", "get_session", "apply_action",
]
