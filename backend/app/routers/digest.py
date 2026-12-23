"""全书摘要（BookDigest）的端点：提交、查看、验收。

## 为什么摘要的「提交」是项目级，而产物是书级

- **产物按书存**（`book_digests`）：一本书的摘要与哪个项目无关，
  任何项目都能复用 —— 这正是它替代「整本进上下文」的价值所在；
- **提交挂在项目下**（`POST /api/projects/{id}/digests`）：后台任务表
  （`distill_runs`）的项目列是必填的，任务进度也天然属于「某个项目的操作」。

设计稿 §6 写的是 `POST /api/books/{novel_id}/digest`；实现改成项目级提交 +
书级查询，**效果完全一样**（提交时仍要指定是哪本书），但能复用既有的任务表与轮询。
文档已同步（设计记录）。

## 三个端点的分工

- `POST /api/projects/{id}/digests`：提交一次摘要（后台跑，立即返回 job_id）；
- `GET /api/books/{novel_id}/digest`：取这本书最新的摘要（含渲染文本）；
- `GET /api/books/{novel_id}/digest/verify`：取三项验收的结论
  （压缩比 / 主线覆盖 / 角色覆盖 / 证据缺失率）。

**没有摘要时返回 404** 而不是空对象：空对象会被前端当成「有摘要但没内容」，
而这两种情况要走的路完全不同（前者是「去跑一次」，后者是「内容坏了」）。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Project, RawNovel
from app.schemas import StrictRequest

router = APIRouter(prefix="/api", tags=["digest"])


class DigestStartRequest(StrictRequest):
    """`POST /api/projects/{id}/digests` 的请求体。

    继承 `StrictRequest`：拼错字段立刻 422，而不是静默按默认值跑一次
    分钟级的模型调用。
    """

    #: 要做摘要的语料（raw_novels.id）。
    novel_id: int
    #: 抽取档位：`auto`（按书大小与渠道能力自动选）/ `whole` / `retrieval`。
    mode: str = "auto"
    #: 压缩比目标（输出 ≤ 输入 / 该值）。默认 10:1。
    target_ratio: float = 10.0
    #: True = 忽略已有摘要强制重算。
    force: bool = False


class DigestRelationshipReviewRequest(StrictRequest):
    """作者对一个带双端证据的关系候选作出明确裁决。"""

    candidate_id: str
    decision: Literal["accepted", "rejected"]


@router.post("/projects/{project_id}/digests")
def start_digest(
    project_id: int,
    body: DigestStartRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """提交一次全书摘要：**立即返回** job_id，摘要在后台跑。

    摘要要读整本书、调模型、要几十秒到几分钟 ⇒ 必须走后台任务
    （与文风蒸馏同一套 `distill_runs` 表与轮询协议）。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    novel = db.get(RawNovel, body.novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail="这本语料不存在（可能已被删除）")

    from app.style.digest import MODE_AUTO, MODE_RETRIEVAL, MODE_WHOLE
    from app.style.jobs import create_distill_run, find_active_book_run

    if body.mode not in (MODE_AUTO, MODE_WHOLE, MODE_RETRIEVAL):
        raise HTTPException(
            status_code=400,
            detail="摘要方式不认识；可选：自动 / 整本 / 检索",
        )
    if not (1.0 <= body.target_ratio <= 100.0):
        raise HTTPException(status_code=400, detail="压缩比必须在 1~100 之间")

    # 并发防重：同一本书已有在跑的摘要就别再起一条（那是一次模型调用级别的开销）。
    active = find_active_book_run(db, body.novel_id)
    if active is not None and not body.force:
        return {
            "job_id": active.id,
            "status": active.status,
            "novel_id": body.novel_id,
            "reused": True,
        }

    run = create_distill_run(
        db, project_id, "full", kind="book_digest", novel_id=body.novel_id
    )
    background_tasks.add_task(
        _run_digest,
        run.id,
        project_id,
        body.novel_id,
        body.mode,
        body.target_ratio,
        body.force,
    )
    return {
        "job_id": run.id,
        "status": run.status,
        "novel_id": body.novel_id,
        "reused": False,
    }


def _run_digest(
    job_id: int,
    project_id: int,
    novel_id: int,
    mode: str,
    target_ratio: float,
    force: bool,
) -> None:
    """把后台任务丢给 `jobs.run_book_digest_job`（薄封装，便于测试替换）。"""
    from app.style.jobs import run_book_digest_job

    run_book_digest_job(job_id, project_id, novel_id, mode, target_ratio, force)


@router.get("/books/{novel_id}/digest")
def get_digest(novel_id: int, db: Session = Depends(get_db)) -> dict:
    """取这本书最新的摘要（含渲染后的文本）。

    没有摘要时 404 —— 空对象会被前端当成「有摘要但内容为空」。
    """
    from app.style.digest import digest_summary, latest_digest

    row = latest_digest(db, novel_id)
    if row is None:
        raise HTTPException(status_code=404, detail="这本书还没有摘要")
    out = digest_summary(row)
    out["payload"] = row.payload or {}
    out["text"] = row.text or ""
    return out


@router.get("/books/{novel_id}/digest/verify")
def get_digest_verify(novel_id: int, db: Session = Depends(get_db)) -> dict:
    """取三项验收的结论（压缩比 / 主线覆盖 / 角色覆盖 / 证据缺失率）。"""
    from app.style.digest import latest_digest

    row = latest_digest(db, novel_id)
    if row is None:
        raise HTTPException(status_code=404, detail="这本书还没有摘要")
    return {
        "novel_id": novel_id,
        "digest_id": row.id,
        "passed": bool((row.verify_json or {}).get("passed")),
        "checks": (row.verify_json or {}).get("checks") or {},
        "stats": row.stats_json or {},
    }


@router.patch("/books/{novel_id}/digest/reviews")
def review_digest_relationship(
    novel_id: int,
    body: DigestRelationshipReviewRequest,
    db: Session = Depends(get_db),
) -> dict:
    """记录作者对因果/伏笔候选的决定，供续写提示词只读取已接受项。"""
    from app.style.digest import latest_digest

    row = latest_digest(db, novel_id)
    if row is None:
        raise HTTPException(status_code=404, detail="这本书还没有摘要")
    payload = dict(row.payload or {})
    candidate = next((
        item
        for kind in ("causal_candidates", "foreshadowing_candidates")
        for item in payload.get(kind) or []
        if isinstance(item, dict) and item.get("candidate_id") == body.candidate_id
        and item.get("evidence_verified") is True
    ), None)
    if candidate is None:
        raise HTTPException(status_code=404, detail="候选不存在或缺少已核验的双端引文")

    reviews = dict(payload.get("relationship_reviews") or {})
    review = {
        "decision": body.decision,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    reviews[body.candidate_id] = review
    payload["relationship_reviews"] = reviews
    row.payload = payload
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {
        "novel_id": novel_id,
        "digest_id": row.id,
        "candidate_id": body.candidate_id,
        **review,
    }


@router.get("/books/{novel_id}/digests")
def list_digest_versions(
    novel_id: int,
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> dict:
    """这本书的摘要历史（active + archived，新的在前）。

    只回摘要字段（不带正文）；正文按需走单条详情，避免列表一次传几十份全文。
    """
    from sqlalchemy import select

    from app.models import BookDigest
    from app.style.digest import digest_summary

    rows = db.scalars(
        select(BookDigest)
        .where(
            BookDigest.novel_id == novel_id,
            BookDigest.status.in_(("active", "archived")),
        )
        .order_by(BookDigest.id.desc())
        .limit(limit)
    ).all()
    return {"items": [digest_summary(r) for r in rows]}


@router.get("/books/{novel_id}/digests/{digest_id}")
def get_digest_version(
    novel_id: int, digest_id: int, db: Session = Depends(get_db)
) -> dict:
    """单条摘要详情（含正文），供历史版本对比。"""
    from app.models import BookDigest
    from app.style.digest import digest_summary

    row = db.get(BookDigest, digest_id)
    if row is None or row.novel_id != novel_id:
        raise HTTPException(status_code=404, detail="摘要版本不存在")
    out = digest_summary(row)
    out["payload"] = row.payload or {}
    out["text"] = row.text or ""
    return out
