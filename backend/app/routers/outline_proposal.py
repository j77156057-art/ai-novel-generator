# -*- coding: utf-8 -*-
"""大纲两段式 · 提案态端点（C3 / C4 / C8）。

## 六个端点

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/outline-proposals` | 出提案。两条路径：`{request_id, message}` 服务端调模型（闸 4 完整版）；`{request_id, answer, overview, volumes}` agent 已产出、服务端只校验（闸 4 降级） |
| GET | `/outline-proposals` | 历史列表（新→旧） |
| POST | `/outline-proposals/{id}/accept` | 同意并深入（`deep=true` 走 `/story-room/deep`，`false` 走快速粗纲） |
| POST | `/outline-proposals/{id}/revise` | 改一改 → 新提案，旧提案 `superseded`，**仍不构造细节** |
| POST | `/outline-proposals/{id}/reject` | 先不要 → `rejected` |
| PUT | `/outline-proposals/{id}` | 作者手改简介/走向（Q6），改完仍 `pending` |

## 纪律（V3）

**确认前不写 `project.outline`、不写 `story_active`**。提案只落
`AssistantMessage(kind="outline_proposal")`。只有 `accept` 才动大纲。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.dialog.snapshot import text_hash
from app.db import get_db
from app.generation import outline_proposal as proposal_lib
from app.generation import story_plan as story
from app.models import AssistantMessage, OutlineRun, Project
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/projects/{pid}/outline-proposals",
                   tags=["outline-proposal"])

DEDUPE_PREFIX = "outline-proposal:"
LIST_LIMIT = 20


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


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


def _project(db: Session, pid: int) -> Project:
    book = db.get(Project, pid)
    if book is None:
        raise HTTPException(404, "这个项目不存在（可能已被删除）")
    return book


def rows(db: Session, pid: int):
    return select(AssistantMessage).where(
        AssistantMessage.project_id == pid,
        AssistantMessage.kind == proposal_lib.KIND,
    )


def _row(db: Session, pid: int, oid: int) -> AssistantMessage:
    row = db.scalar(rows(db, pid).where(AssistantMessage.id == oid))
    if row is None:
        raise HTTPException(404, "找不到这份提案")
    return row


def _out(row: AssistantMessage) -> dict:
    data = row.payload if isinstance(row.payload, dict) else {}
    return {
        "id": row.id,
        "status": data.get("status") or "pending",
        "answer": data.get("answer") or "",
        "overview": data.get("overview") or {},
        "volumes": data.get("volumes") or [],
        "violations": data.get("violations") or [],
        "attempts": data.get("attempts") or 0,
        "truncated": bool(data.get("truncated")),
        "chars": data.get("chars") or 0,
        "synthesized_timeline": bool(data.get("synthesized_timeline")),
        "parent_proposal_id": data.get("parent_proposal_id"),
        "source": data.get("source") or "http",
        "base_fingerprint": data.get("base_fingerprint") or "",
        "created_at": data.get("created_at"),
    }


#: 「在飞」的深入构造状态（`OutlineRun` 状态机 pending → running → success | failed）。
IN_FLIGHT_STATUSES = ("pending", "running")


def _in_flight_run(db: Session, pid: int, oid: int) -> bool:
    """本提案是否已有在飞的深入构造 job（B4-O1；`deep=true` 与 `deep=false` 都挡）。

    `status` 要等深入构造**成功之后**才置 `accepted`（这样 job 失败时提案仍是
    `pending`，作者可重试）。代价是窗口内提案还是 `pending` —— 连点两次 accept
    会排第二个 `OutlineRun`。所以这里按「本项目的在飞 run 里有没有指向本提案的」
    兜一层。

    只查 `pending` / `running`：`failed` 的 run 不在飞，重试会正常新建
    （不然失败一次就永久卡死）。
    `result_json` 是 Text 列的 JSON 字符串，`json.dumps` 默认带空格 —— 不用 LIKE
    硬匹配，取出来 `json.loads` 比 `proposal_id`（在飞 run 数量很少）。
    """
    runs = db.scalars(select(OutlineRun).where(
        OutlineRun.project_id == pid,
        OutlineRun.status.in_(IN_FLIGHT_STATUSES),
    )).all()
    for run in runs:
        try:
            data = json.loads(run.result_json or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("proposal_id") == oid:
            return True
    return False


def _fingerprint(db: Session, project: Project) -> str:
    return story.fingerprint(project, story.active_row(db, project.id))


def _context(project: Project, message: str, previous: dict | None = None) -> dict:
    """给模型的资料。**不含**任何章级细节（那是下一段的事）。"""
    context = {
        "作品": [project.title, project.genre, project.style, project.premise,
                 project.target_length],
        "已有设定": str(project.plot_bible or "")[:4000],
        "已有大纲": str(project.outline or "")[:2000],
        "作者要求": (message or "").strip(),
    }
    if previous:
        context["上一版提案"] = {
            "answer": previous.get("answer"),
            "overview": previous.get("overview"),
            "volumes": previous.get("volumes"),
        }
    return context


def _persist(db: Session, pid: int, *, signature: str, fingerprint: str,
             proposal: proposal_lib.Proposal, info: dict, parent_id: int | None,
             source: str, request_id: str) -> AssistantMessage:
    payload = {
        "signature": signature,
        "status": "pending",
        "base_fingerprint": fingerprint,
        "answer": proposal.answer,
        "overview": proposal.overview.model_dump(),
        "volumes": [volume.model_dump() for volume in proposal.volumes],
        "violations": list(info.get("violations") or []),
        "attempts": int(info.get("attempts") or 0),
        "truncated": bool(info.get("truncated")),
        "chars": int(info.get("chars") or 0),
        # U3：时间线骨架由分卷走向合成，不是模型产出——必须标注。
        "synthesized_timeline": True,
        "parent_proposal_id": parent_id,
        "source": source,
        "created_at": _now(),
    }
    row = AssistantMessage(
        project_id=pid, kind=proposal_lib.KIND, role="assistant",
        text=proposal.answer[:4000],
        dedupe_key=DEDUPE_PREFIX + request_id,
        payload=payload,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


class CreateBody(StrictRequest):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    message: str = Field(default="", max_length=3000)
    parent_id: int | None = Field(default=None, gt=0)
    # agent 工具路径：模型已经产出提案，服务端只做校验（闸 4 降级）。
    answer: str | None = None
    overview: dict | None = None
    volumes: list | None = None


class AcceptBody(StrictRequest):
    base_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    deep: bool = Field(default=True, strict=True)


class ReviseBody(StrictRequest):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    message: str = Field(min_length=1, max_length=3000)


class EditBody(StrictRequest):
    overview: dict
    volumes: list


@router.get("")
def list_proposals(pid: int, db: Session = Depends(get_db)):
    """提案历史（新→旧）。"""
    _project(db, pid)
    found = db.scalars(
        rows(db, pid).order_by(AssistantMessage.id.desc()).limit(LIST_LIMIT)).all()
    return {"proposals": [_out(row) for row in found]}


@router.post("")
def create_proposal(pid: int, body: CreateBody, db: Session = Depends(get_db),
                    request: Request = None):
    """出提案。**不写 `project.outline`、不写 `story_active`**（V3）。"""
    _same_origin(request)
    project = _project(db, pid)
    signature = text_hash(body.model_dump_json())
    key = DEDUPE_PREFIX + body.request_id
    existing = db.scalar(rows(db, pid).where(AssistantMessage.dedupe_key == key))
    if existing is not None:
        if (existing.payload or {}).get("signature") != signature:
            raise HTTPException(409, "这次请求编号已用于另一份提案")
        return {"proposal": _out(existing)}

    fingerprint = _fingerprint(db, project)
    agent_side = body.answer is not None and body.overview is not None \
        and body.volumes is not None

    if agent_side:
        # 闸 4 降级（ARCH §4.5.3）：模型本身就是调用者，无法在工具内再调模型
        # 重试 → 服务端校验，违规则**拒绝建卡**并把 violations 回灌给 agent。
        try:
            proposal = proposal_lib.parse_proposal(json.dumps({
                "answer": body.answer, "overview": body.overview,
                "volumes": body.volumes,
            }, ensure_ascii=False))
        except ValueError as exc:
            raise HTTPException(422, f"提案不符合格式或字数上限：{exc}")
        violations = proposal_lib.scan_detail_leak(proposal)
        if violations:
            raise HTTPException(
                422, "提案越界写了章级细节：" + "、".join(violations[:3]))
        info = {"attempts": 1, "violations": [], "truncated": False,
                "chars": proposal_lib.proposal_chars(proposal), "note": ""}
        source = "agent"
    else:
        from app.llm.provider import LocalFallbackLLMProvider, get_assistant_provider

        provider = get_assistant_provider()
        if not provider or isinstance(provider, LocalFallbackLLMProvider):
            raise HTTPException(503, "请在模型设置里配置助手模型后再出提案。")
        previous = None
        if body.parent_id:
            previous = _row(db, pid, body.parent_id).payload
        try:
            proposal, info = proposal_lib.generate(
                provider, _context(project, body.message, previous))
        except ValueError as exc:
            raise HTTPException(502, f"模型返回的提案不符合规则：{exc}")
        source = "http"

    try:
        row = _persist(db, pid, signature=signature, fingerprint=fingerprint,
                       proposal=proposal, info=info, parent_id=body.parent_id,
                       source=source, request_id=body.request_id)
    except IntegrityError:
        db.rollback()
        existing = db.scalar(rows(db, pid).where(AssistantMessage.dedupe_key == key))
        if existing is not None and (existing.payload or {}).get("signature") == signature:
            return {"proposal": _out(existing)}
        raise HTTPException(409, "这份提案已由另一次请求生成。")
    return {"proposal": _out(row)}


@router.post("/{oid}/accept")
def accept_proposal(pid: int, oid: int, body: AcceptBody,
                    background: BackgroundTasks, db: Session = Depends(get_db),
                    request: Request = None):
    """同意并深入。`deep=true` 走 `/story-room/deep`（不重复调 architecture），
    `deep=false` 走快速粗纲（直接把分卷走向写进 `project.outline`）。"""
    _same_origin(request)
    project = _project(db, pid)
    row = _row(db, pid, oid)
    data = dict(row.payload) if isinstance(row.payload, dict) else {}
    if data.get("status") != "pending":
        raise HTTPException(409, "这份提案已经处理过，请重新出提案。")
    fingerprint = _fingerprint(db, project)
    if data.get("base_fingerprint") != fingerprint:
        raise HTTPException(409, "提案已过期（作品资料已变化），请重新出提案。")
    if body.base_fingerprint != fingerprint:
        raise HTTPException(409, "提案已过期（作品资料已变化），请重新出提案。")

    # B4-O1：有在飞的深入构造时，**这份提案暂时不可再操作**——`deep=true` 不能
    # 再排第二个 job，`deep=false` 也不能插队（否则同一份提案会被「接受」两次、
    # 两种模式并存，作者看到两份不一致的大纲来源）。
    if _in_flight_run(db, pid, oid):
        raise HTTPException(409, "这份提案的深入构造正在进行中，请等待它完成。")

    if body.deep:
        # C10-a（U3）：提案态的分卷级门禁。`block` → 409 且**提案仍 pending**
        # （不消费它，作者还能改一改再确认）。`warn` / `pass` 放行并留回执。
        # `deep=false`（快速粗纲）不拦 —— 门禁的意义在「深入」。
        try:
            candidate = proposal_lib.Proposal.model_validate({
                "answer": data.get("answer") or "",
                "overview": data.get("overview") or {},
                "volumes": data.get("volumes") or [],
            })
        except ValueError:
            candidate = None
        if candidate is not None:
            gate = proposal_lib.proposal_gate(candidate)
            if gate["status"] == "block":
                raise HTTPException(
                    409, "提案未通过门禁：" + "；".join(gate["blocking"][:3]))
            data["gate"] = {**gate, "generated_at": _now()}
            row.payload = data
            db.commit()
            db.refresh(row)

    if not body.deep:
        # 快速粗纲：把分卷走向写成大纲条目（不跑多 Agent 深入构造）。
        project.outline = [
            f"第{volume['start']}-{volume['end']}章《{volume['title']}》：{volume['goal']}"
            for volume in (data.get("volumes") or [])
        ]
        data["status"] = "accepted"
        data["accepted_at"] = _now()
        data["accepted_mode"] = "quick"
        row.payload = data
        db.commit()
        db.refresh(row)
        return {"proposal": _out(row), "job": None}

    request_id = uuid4().hex
    request_data = {
        "base": fingerprint, "request_id": request_id, "parent_id": None,
        "message": "按已确认的提案展开全书总纲。", "mode": "draft",
        "section": None, "plan": None, "restart": False,
    }
    signature = text_hash("deep:" + json.dumps(
        request_data, sort_keys=True, ensure_ascii=False))
    run = OutlineRun(
        project_id=pid, chapters=None, force=True, status="pending",
        stage="story_plan:queued",
        result_json=json.dumps({
            "kind": "story_plan", "request": request_data,
            "signature": signature, "artifacts": {}, "proposal_id": oid,
        }, ensure_ascii=False),
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    from app.routers.story_plan import deep_plan_job_to_dict, run_deep_story_plan_job

    background.add_task(run_deep_story_plan_job, run.id, pid)
    return {"proposal": _out(row), "job": deep_plan_job_to_dict(run)}


@router.post("/{oid}/revise")
def revise_proposal(pid: int, oid: int, body: ReviseBody,
                    db: Session = Depends(get_db), request: Request = None):
    """改一改：旧提案置 `superseded`，出一份新提案（**仍不构造细节**，V6）。"""
    _same_origin(request)
    project = _project(db, pid)
    row = _row(db, pid, oid)
    data = dict(row.payload) if isinstance(row.payload, dict) else {}
    if data.get("status") != "pending":
        raise HTTPException(409, "这份提案已经处理过，请重新出提案。")

    key = DEDUPE_PREFIX + body.request_id
    existing = db.scalar(rows(db, pid).where(AssistantMessage.dedupe_key == key))
    if existing is not None:
        return {"proposal": _out(existing), "previous": _out(row)}

    from app.llm.provider import LocalFallbackLLMProvider, get_assistant_provider

    provider = get_assistant_provider()
    if not provider or isinstance(provider, LocalFallbackLLMProvider):
        raise HTTPException(503, "请在模型设置里配置助手模型后再改提案。")
    try:
        proposal, info = proposal_lib.generate(
            provider, _context(project, body.message, data))
    except ValueError as exc:
        raise HTTPException(502, f"模型返回的提案不符合规则：{exc}")

    data["status"] = "superseded"
    data["superseded_at"] = _now()
    row.payload = data
    db.commit()

    signature = text_hash(body.model_dump_json())
    fresh = _persist(db, pid, signature=signature,
                     fingerprint=_fingerprint(db, project), proposal=proposal,
                     info=info, parent_id=oid, source="http",
                     request_id=body.request_id)
    db.refresh(row)
    return {"proposal": _out(fresh), "previous": _out(row)}


@router.post("/{oid}/reject")
def reject_proposal(pid: int, oid: int, db: Session = Depends(get_db),
                    request: Request = None):
    """先不要：留痕，不改大纲。"""
    _same_origin(request)
    _project(db, pid)
    row = _row(db, pid, oid)
    data = dict(row.payload) if isinstance(row.payload, dict) else {}
    if data.get("status") == "pending":
        data["status"] = "rejected"
        data["rejected_at"] = _now()
        row.payload = data
        db.commit()
        db.refresh(row)
    return {"proposal": _out(row)}


@router.put("/{oid}")
def edit_proposal(pid: int, oid: int, body: EditBody,
                  db: Session = Depends(get_db), request: Request = None):
    """作者手改简介/走向（Q6）。改完仍 `pending`，仍不写大纲。"""
    _same_origin(request)
    _project(db, pid)
    row = _row(db, pid, oid)
    data = dict(row.payload) if isinstance(row.payload, dict) else {}
    if data.get("status") != "pending":
        raise HTTPException(409, "这份提案已经处理过，不能再改。")
    try:
        proposal = proposal_lib.parse_proposal(json.dumps({
            "answer": data.get("answer") or "",
            "overview": body.overview,
            "volumes": body.volumes,
        }, ensure_ascii=False))
    except ValueError as exc:
        raise HTTPException(422, f"改后的提案不符合格式或字数上限：{exc}")
    violations = proposal_lib.scan_detail_leak(proposal)
    if violations:
        raise HTTPException(422, "提案越界写了章级细节：" + "、".join(violations[:3]))
    data["overview"] = proposal.overview.model_dump()
    data["volumes"] = [volume.model_dump() for volume in proposal.volumes]
    data["chars"] = proposal_lib.proposal_chars(proposal)
    data["edited_at"] = _now()
    row.payload = data
    db.commit()
    db.refresh(row)
    return {"proposal": _out(row)}
