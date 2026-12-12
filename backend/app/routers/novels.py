"""小说/语料相关路由：上传、种子、列表、分片查看、自动蒸馏。"""

from datetime import datetime, timezone

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
)
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.ingestion.encoding import EncodingDetectionError, decode_text
from app.ingestion.queue import queue_corpus_pipeline
from app.ingestion.seed import run_seed
from app.ingestion.store import ingest_text
from app.models import NovelChunk, RawNovel
from app.retrieval.search import hybrid_search
from app.schemas import ChunkOut, NovelOut, SearchHit, UploadResult

router = APIRouter(prefix="/api/novels", tags=["novels"])


class ProcessCorpusRequest(BaseModel):
    """语料自动蒸馏参数；默认跑全套。"""

    force: bool = False
    run_dimensions: bool = True
    run_rules: bool = True
    fill_scene_types: bool = True
    max_fill: int = 3
    fill_dimensions: bool = True
    max_dimension_fills: int = 2
    fill_beats: bool = True
    auto_adopt_dimensions: bool = True
    auto_split: bool = True
    max_splits: int = 2


def _queue_if_enabled(
    background: BackgroundTasks, result: dict, *, options: dict | None = None,
) -> None:
    """自动蒸馏开关打开、且不是复用已有语料时，排队后台处理。"""
    if not settings.auto_process_corpus:
        return
    if result.get("deduplicated"):
        return
    queue_corpus_pipeline(background, int(result["novel_id"]), options or {})


@router.post("/{novel_id}/process")
def process_novel(
    novel_id: int,
    body: ProcessCorpusRequest,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """手动触发一本语料的自动蒸馏（后台执行，立即返回 queued）。"""
    from app.style.corpus_pipeline import pipeline_status

    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail="语料不存在")
    status = pipeline_status(db, novel_id)
    if not body.force and status.get("status") in ("queued", "running"):
        return {"status": "already_running", **status}
    novel.pipeline_json = {
        **(novel.pipeline_json or {}),
        "status": "queued",
        "queued_at": datetime.now(timezone.utc).isoformat(),
    }
    db.commit()
    queue_corpus_pipeline(background, novel_id, body.model_dump())
    return {"status": "queued", "novel_id": novel_id}


@router.get("/{novel_id}/pipeline")
def get_pipeline(novel_id: int, db: Session = Depends(get_db)) -> dict:
    """读语料自动蒸馏状态（前端轮询 / agent 查询）。"""
    from app.style.corpus_pipeline import pipeline_status

    try:
        return pipeline_status(db, novel_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{novel_id}/dimension-gaps")
def get_dimension_gaps(novel_id: int, db: Session = Depends(get_db)) -> dict:
    """列出这本书的维度缺口（只读，不调模型）。

    维度来自 `active_dimensions(db)`（内置 + 已采纳），按本书 active 卡数
    找不足；`_SKIP_DIMS`（角色声音/文笔审计等）不参与。
    """
    from app.style.rule_induction import dimension_gaps

    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail="语料不存在")
    return {"novel_id": novel_id, "gaps": dimension_gaps(db, novel_id)}


@router.post("/upload", response_model=UploadResult)
def upload(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    # 混书剔除默认关闭：检测结论只报不删，剔除必须由调用方显式选择。
    drop_foreign_blocks: bool = Form(False),
    db: Session = Depends(get_db),
) -> dict:
    # 直传入口保留（与本项目 main 的**刻意分歧**）：用户的既有工作流依赖
    # 「贴文本 → 直接入库」。但直传**不走捷径**：下面照样过 decode_text 的
    # 编码识别、`ingest_text` 的清洗（水印剔除）与混书检测；混书防护由
    # `drop_foreign_blocks` 承担（默认只报不删 → status=imported_review）。
    # main 关闭它的理由是「绕过清洗预览/抽检审核/蒸馏审查」，其中清洗与
    # 混书检测在直传路径里本来就有；抽检与蒸馏属于助理链的后续步骤，
    # 用户选择直传即选择跳过后续步骤，不是绕过本次入库的清理。
    data = file.file.read(settings.upload_max_bytes + 1)
    if len(data) > settings.upload_max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"文件太大（上限 {settings.upload_max_bytes // (1024 * 1024)} MB）",
        )
    # 不再硬编码 utf-8：GBK / GB18030 的国内网文 txt 会被自动识别并正确解码。
    # 全部候选都失败时 decode_text 抛 EncodingDetectionError，这里转成 400 +
    # 具体原因（含文件名与各候选失败原因），不做静默兜底。
    try:
        text, detected = decode_text(data, filename=file.filename)
    except EncodingDetectionError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    result = ingest_text(
        db,
        text,
        title=file.filename,
        platform="upload",
        drop_foreign_blocks=drop_foreign_blocks,
    )
    # 把检出编码一并回显，便于追溯「这本是按什么编码读的」。
    result["detected_encoding"] = detected
    _queue_if_enabled(background, result)
    return result


@router.post("/seed", response_model=list[UploadResult])
def seed(
    background: BackgroundTasks,
    db: Session = Depends(get_db),
) -> list[dict]:
    # SEED_DIR 缺失时给 400 + 具体路径，而不是 200 []（后者会被误读成"成功导入 0 本"）。
    try:
        results = run_seed(db)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    for result in results:
        _queue_if_enabled(background, result)
    return results


@router.get("", response_model=list[NovelOut])
def list_novels(db: Session = Depends(get_db)) -> list[NovelOut]:
    """语料列表。带出每本的**最大章节号**。

    界面上的「原文边界」要回答「故事进行到第几章」，用户得先知道这本书
    一共有多少章；没有这个数，输入框就没有上界（只能等后端 400 才知道填错）。
    """
    novels = db.scalars(select(RawNovel).order_by(RawNovel.id)).all()
    maxes = dict(
        db.execute(
            select(NovelChunk.novel_id, func.max(NovelChunk.chapter_no)).group_by(
                NovelChunk.novel_id
            )
        ).all()
    )
    out: list[NovelOut] = []
    for novel in novels:
        item = NovelOut.model_validate(novel)
        item.max_chapter_no = int(maxes.get(novel.id) or 0)
        out.append(item)
    return out


@router.get("/{novel_id}/chunks", response_model=list[ChunkOut])
def list_chunks(novel_id: int, db: Session = Depends(get_db)) -> list[NovelChunk]:
    return db.scalars(
        select(NovelChunk)
        .where(NovelChunk.novel_id == novel_id)
        .order_by(NovelChunk.chapter_no, NovelChunk.idx)
    ).all()


@router.get("/{novel_id}/search", response_model=list[SearchHit])
def search(
    novel_id: int, q: str, k: int = 10, db: Session = Depends(get_db)
) -> list[dict]:
    if db.get(RawNovel, novel_id) is None:
        raise HTTPException(status_code=404, detail="这本语料不存在（可能已被删除）")
    return hybrid_search(db, novel_id, q, k=k)
