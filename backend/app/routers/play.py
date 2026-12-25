# -*- coding: utf-8 -*-
"""文游分区（B5）：session 存储 + 6 个 `/play/*` 端点。

## 为什么单独一个路由文件

`POST /api/projects/{pid}/theatre` **一行不改**（445 行既有测试依赖它的语义）。
分区形态是叠在它之上的一层：一场戏（`play_session`）指向一条排演分支的根行
（`theatre_turn.id`），分支与回合仍完全由既有 `/theatre` 承载。

## 零 DDL

session 落 `AssistantMessage(kind="play_session")` 的 payload（`models.py`
只有 `payload` 一个 JSON 列，没有新表、没有新列）。

## U1 实测结论（`assistant_store.list_messages`）

`list_messages` 用的是**黑名单**（`kind.notin_(...)`），不是白名单：新 kind 会被
当成对话记录读出来。因此两件事都做了：

1. 把 `play_session` 加进黑名单（`assistant_store.py`）——否则每建一局就会在
   助手聊天历史里多出一条「对话」；
2. 开新场**绝不自动建 session**：`POST /theatre` 不碰本模块。前端显式
   `POST /play/sessions` → `POST /theatre` → `POST /play/sessions/{sid}/bind`。

## genre ↔ mode（Q12 已定稿：既有 5 个 mode 值不变）

| genre | 允许的 mode | 中文名 |
| --- | --- | --- |
| `adventure` | `adventure` | 文字冒险 |
| `tabletop` | `tabletop` | 跑团 |
| `simulation` | `simulation` | 模拟经营 |
| `theatre` | `scene` / `tavern` | 角色剧场 |
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.dialog.snapshot import text_hash
from app.db import get_db
from app.generation import theatre as stage
from app.models import AssistantMessage as Message
from app.models import Project
from app.routers import theatre as theatre_router
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/projects/{pid}/play", tags=["play"])

KIND = "play_session"
DEDUPE_PREFIX = "play-session:"

#: 四款游戏的目录（顺序即前端分区页的展示顺序）。
GENRES: tuple[dict, ...] = (
    {
        "genre": "adventure", "label": "文字冒险", "modes": ("adventure",),
        "description": "一个场景、几次选择、明确的成败条件；每轮给出三个可尝试的动作。",
    },
    {
        "genre": "tabletop", "label": "跑团", "modes": ("tabletop",),
        "description": "按检定裁决行动，成败都有代价；道具与资源按数量记账。",
    },
    {
        "genre": "simulation", "label": "模拟经营", "modes": ("simulation",),
        "description": "六个时段推进一段经营，资源与时局逐轮变化。",
    },
    {
        "genre": "theatre", "label": "角色剧场", "modes": ("scene", "tavern"),
        "description": "多人同场，各演各的角色；只把公开可观察的变化写进世界状态。",
    },
)
_GENRE_BY_KEY = {item["genre"]: item for item in GENRES}
_GENRE_OF_MODE = {
    mode: item["genre"] for item in GENRES for mode in item["modes"]
}
DEFAULT_MODE = {
    item["genre"]: item["modes"][0] for item in GENRES
}


def genres() -> list[dict]:
    """分区首页的 4 款游戏目录（`modes` 转成列表，便于 JSON 序列化）。"""
    return [{**item, "modes": list(item["modes"])} for item in GENRES]


def sessions(db: Session, pid: int):
    return select(Message).where(
        Message.project_id == pid, Message.kind == KIND)


def _project(db: Session, pid: int) -> Project:
    book = db.get(Project, pid)
    if book is None:
        raise HTTPException(404, "找不到这部作品")
    return book


def _session_row(db: Session, pid: int, sid: int) -> Message:
    row = db.scalar(sessions(db, pid).where(Message.id == sid))
    if row is None:
        raise HTTPException(404, "找不到这一局")
    return row


def _same_origin(request: Request | None) -> None:
    """跨站网页不能用本地开放的 CORS 发起写操作。"""
    if request is None:
        return
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if ((site is not None and site != "same-origin")
            or (not site and origin
                and origin != f"{request.url.scheme}://{request.url.netloc}")):
        raise HTTPException(403, "请在当前写作台内确认本次操作。")


def _branch_rows(db: Session, pid: int, root_id: int) -> list[Message]:
    """`root_id` 这棵分支树上的全部 `theatre_turn` 行（含根自己）。"""
    stmt = (
        select(Message)
        .where(
            Message.project_id == pid,
            Message.kind == stage.KIND,
            or_(
                Message.id == root_id,
                # 根行的 `path` 为空列表，取下标 0 得到 NULL → 只有后代命中。
                Message.payload["path"][0].as_integer() == root_id,
            ),
        )
        .order_by(Message.id)
    )
    return list(db.scalars(stmt).all())


def _tree_stats(db: Session, pid: int, root_id: int | None) -> dict:
    if not root_id:
        return {"turn_count": 0, "last_turn_id": None}
    rows = _branch_rows(db, pid, root_id)
    return {"turn_count": len(rows),
            "last_turn_id": rows[-1].id if rows else None}


def _row_out(db: Session, pid: int, row: Message) -> dict:
    data = row.payload if isinstance(row.payload, dict) else {}
    root_id = data.get("root_id")
    stats = _tree_stats(db, pid, root_id)
    return {
        "id": row.id,
        "genre": data.get("genre") or _GENRE_OF_MODE.get(data.get("mode"), ""),
        "mode": data.get("mode") or "",
        "title": data.get("title") or "",
        "root_id": root_id,
        "status": data.get("status") or "active",
        "turn_count": stats["turn_count"],
        "last_turn_id": stats["last_turn_id"],
        "checkpoints": list(data.get("checkpoints") or []),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "sealed_at": data.get("sealed_at"),
    }


class CreateBody(StrictRequest):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    genre: str = Field(min_length=1, max_length=32)
    mode: str | None = Field(default=None, max_length=32)
    title: str | None = Field(default=None, max_length=120)


class CheckpointBody(StrictRequest):
    turn_id: int = Field(gt=0, strict=True)
    label: str = Field(default="", max_length=80)


class BindBody(StrictRequest):
    root_id: int = Field(gt=0, strict=True)


def _new_payload(body: CreateBody, genre: str, mode: str) -> dict:
    return {
        "genre": genre,
        "mode": mode,
        "title": (body.title or "").strip() or _GENRE_BY_KEY[genre]["label"],
        "root_id": None,
        "ruleset": {"source": "default"},
        "checkpoints": [],
        "status": "active",
        "sealed_at": None,
        # upgrade2 / U-C / UC8：会话级难度档（`default` 下 DC 偏移 0，行为不变）。
        "difficulty": "default",
    }


@router.get("/sessions")
def list_sessions(pid: int, db: Session = Depends(get_db)):
    """分区首页：4 款游戏 + 本项目已开的全部局（按开桌时间倒序）。"""
    _project(db, pid)
    rows = db.scalars(
        sessions(db, pid).order_by(Message.id.desc())).all()
    return {"sessions": [_row_out(db, pid, row) for row in rows],
            "genres": genres()}


@router.post("/sessions", status_code=201)
def create_session(pid: int, body: CreateBody, response: Response = None,
                   db: Session = Depends(get_db), request: Request = None):
    """开一局。幂等键 `play-session:<request_id>`；签名不符 → 409。

    首次创建 → 201；幂等重放 → **200**（B2-O2：重放不该再宣称「创建」）。
    """
    _same_origin(request)
    _project(db, pid)
    genre = body.genre.strip().lower()
    spec = _GENRE_BY_KEY.get(genre)
    if spec is None:
        raise HTTPException(422, "这款游戏不在分区里，请从分区首页选择。")
    mode = (body.mode or DEFAULT_MODE[genre]).strip().lower()
    if mode not in spec["modes"]:
        raise HTTPException(
            422, f"{spec['label']}只能用 {' / '.join(spec['modes'])} 模式开演。")

    signature = text_hash(body.model_dump_json())
    key = DEDUPE_PREFIX + body.request_id
    existing = db.scalar(sessions(db, pid).where(Message.dedupe_key == key))
    if existing is not None:
        if (existing.payload or {}).get("signature") != signature:
            raise HTTPException(409, "这次请求编号已用于另一局")
        if response is not None:
            response.status_code = 200
        return {"session": _row_out(db, pid, existing)}

    row = Message(
        project_id=pid, kind=KIND, role="assistant",
        text=str(body.title or spec["label"])[:120],
        dedupe_key=key,
        payload={"signature": signature, **_new_payload(body, genre, mode)},
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(sessions(db, pid).where(Message.dedupe_key == key))
        if existing is not None and (existing.payload or {}).get("signature") == signature:
            if response is not None:
                response.status_code = 200
            return {"session": _row_out(db, pid, existing)}
        raise HTTPException(409, "这一局已由另一次请求创建。")
    db.refresh(row)
    return {"session": _row_out(db, pid, row)}


@router.get("/sessions/{sid}")
def session_detail(pid: int, sid: int, db: Session = Depends(get_db)):
    """一局 + 它当前分支的完整排演（`performance` 形状 = 既有 `branch()`）。"""
    _project(db, pid)
    row = _session_row(db, pid, sid)
    data = row.payload if isinstance(row.payload, dict) else {}
    root_id = data.get("root_id")
    performance = None
    if root_id:
        stats = _tree_stats(db, pid, root_id)
        last_id = stats["last_turn_id"]
        last = db.scalar(select(Message).where(
            Message.project_id == pid, Message.kind == stage.KIND,
            Message.id == last_id)) if last_id else None
        if last is not None:
            performance = theatre_router.branch(db, pid, last)
            # B7：`world_state.checkpoint` 取「最近一个在本分支上」的存档点。
            path = set((last.payload or {}).get("path") or []) | {last.id}
            marks = [item for item in (data.get("checkpoints") or [])
                     if item.get("turn_id") in path]
            if marks and isinstance(performance.get("world_state"), dict):
                performance["world_state"] = {
                    **performance["world_state"],
                    "checkpoint": max(item["turn_id"] for item in marks),
                }
    return {"session": _row_out(db, pid, row), "performance": performance}


@router.post("/sessions/{sid}/bind")
def bind_root(pid: int, sid: int, body: BindBody, db: Session = Depends(get_db),
              request: Request = None):
    """把 `POST /theatre` 拿到的根行回填给这一局。

    校验该 `root_id` 是本项目的 `theatre_turn` **根行**（`path == []`），否则 409。
    """
    _same_origin(request)
    _project(db, pid)
    row = _session_row(db, pid, sid)
    data = dict(row.payload) if isinstance(row.payload, dict) else {}
    if data.get("root_id") is not None:
        if data["root_id"] == body.root_id:
            return {"session": _row_out(db, pid, row)}
        raise HTTPException(409, "这一局已经绑定到另一场排演。")
    if data.get("status") == "sealed":
        raise HTTPException(409, "这一局已封存，不能再绑定排演。")
    root = db.scalar(select(Message).where(
        Message.project_id == pid, Message.kind == stage.KIND,
        Message.id == body.root_id))
    if root is None:
        raise HTTPException(404, "找不到这段排演")
    if (root.payload or {}).get("path") not in ([], None):
        raise HTTPException(409, "只能绑定这场戏的根回合，不能绑到中间某一轮。")
    # B2-O1：一个根只能被一局占用。否则两局会指向同一场戏（`performance`
    # 完全相同、`mode` 还对不上），作者会以为「另开了一局」其实没有。
    taken = db.scalar(
        sessions(db, pid).where(
            Message.id != row.id,
            Message.payload["root_id"].as_integer() == root.id,
        ).limit(1)
    )
    if taken is not None:
        raise HTTPException(409, "这场排演已经属于另一局，请另开一场。")
    data["root_id"] = root.id
    row.payload = data
    db.commit()
    db.refresh(row)
    return {"session": _row_out(db, pid, row)}


@router.post("/sessions/{sid}/checkpoints")
def add_checkpoint(pid: int, sid: int, body: CheckpointBody,
                   db: Session = Depends(get_db), request: Request = None):
    """手动打一个存档点（B7）。`turn_id` 必须在本局的树里。"""
    _same_origin(request)
    _project(db, pid)
    row = _session_row(db, pid, sid)
    data = dict(row.payload) if isinstance(row.payload, dict) else {}
    if data.get("status") == "sealed":
        raise HTTPException(409, "这一局已封存，不能再打存档点。")
    root_id = data.get("root_id")
    if not root_id:
        raise HTTPException(409, "这一局还没有绑定排演，先开一场再存档。")
    known = {item.id for item in _branch_rows(db, pid, root_id)}
    if body.turn_id not in known:
        raise HTTPException(409, "这个回合不在这局的分支上。")
    marks = [item for item in (data.get("checkpoints") or [])
             if item.get("turn_id") != body.turn_id]
    marks.append({
        "turn_id": body.turn_id,
        "label": (body.label or "").strip(),
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    marks.sort(key=lambda item: item["turn_id"])
    data["checkpoints"] = marks
    row.payload = data
    db.commit()
    db.refresh(row)
    return {"session": _row_out(db, pid, row)}


@router.post("/sessions/{sid}/seal")
def seal_session(pid: int, sid: int, db: Session = Depends(get_db),
                 request: Request = None):
    """封存这一局（幂等）：封存后不能再开新回合、不能再打点或绑定。"""
    _same_origin(request)
    _project(db, pid)
    row = _session_row(db, pid, sid)
    data = dict(row.payload) if isinstance(row.payload, dict) else {}
    if data.get("status") != "sealed":
        data["status"] = "sealed"
        data["sealed_at"] = datetime.now(timezone.utc).isoformat()
        row.payload = data
        db.commit()
        db.refresh(row)
    return {"session": _row_out(db, pid, row)}


def count_sessions(db: Session, pid: int) -> int:
    """本项目的局数（供前端/统计用，不额外开端点）。"""
    return int(db.scalar(
        select(func.count()).select_from(Message).where(
            Message.project_id == pid, Message.kind == KIND)) or 0)
