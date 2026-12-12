"""入库：解析 → 清洗 → 切分 → 填 embedding → 写 raw_novels + novel_chunks。

清洗阶段（第 8 步接入）：解析之前先剔除盗版站注入的 SEO 水印，并把清洗报告
持久化到 `RawNovel.clean_report`。此前 `corpus_health` 只在拟合文体档案时被调用，
导入链路完全不清洗 —— 脏文本直接进 `novel_chunks` 污染检索召回。详见
`app/ingestion/clean.py`。
"""

import json
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.ingest_clean import detect_foreign_blocks_report, fingerprint
from app.config import settings
from app.corpus_health import find_foreign_blocks, strip_foreign_blocks, strip_repeated_ads
from app.db import IS_SQLITE
from app.embeddings.provider import get_embedding_provider
from app.ingestion.chunk import chunk_text
from app.ingestion.clean import clean_novel_text
from app.ingestion.parse_txt import parse_txt
from app.models import NovelChunk, RawNovel

#: 入库时文本级确定性扫描的**抽样**分片数上限。
#:
#: 为什么抽样、为什么放这里（第 10 步的接入点选择）：
#: - 入库要快、要可离线复现，**绝不**在入库里调模型（错字/断字的语义复核由
#:   用户在助手页按需触发 `POST /api/assistant/clean-corpus`）；
#: - 但「这份语料大概有多少待复核的可疑点」这个数，入库时顺手算出来对用户有用
#:   （否则要等用户主动跑清洗才知道脏不脏）；
#: - 一本 500 万字小说有上千分片，全量扫会拖慢导入，故**抽样**前 N 片做计数，
#:   并在报告里**显式标注 sampled=true**（不静默少算、不假装全量）。
#: 取 200：约当 20 万字样本，低频字/重复字的频率已稳定，耗时可控。
TEXT_CLEAN_SAMPLE_CHUNKS = 200


def _emb_value(vec: list[float] | None):
    """sqlite 退化为 JSON 字符串；PG 直接存 list（pgvector 接受）。"""
    if vec is None:
        return None
    return json.dumps(vec) if IS_SQLITE else vec


def _sync_report_totals(report: dict, raw_text: str, final_text: str) -> None:
    """把报告顶层的字数口径对齐到**最终入库文本**。

    清洗分两段跑：`clean_novel_text` 内部多阶段（水印/站点/跨书/去重），
    入库侧再跑一次重复广告。报告在第一段结束时就生成了，第二段删的字
    不会自动进报告 —— 实测「报告说删了 799 字，实际入库少了 1308 字」。
    下游（上传响应、`load_corpus` 打印、前端「已清洗」标签）读的都是这几个
    字段，所以必须按最终文本重算，而不是留着中间态。
    """
    chars_in = len(raw_text)
    chars_out = len(final_text)
    removed = chars_in - chars_out
    report["chars_in"] = chars_in
    report["chars_out"] = chars_out
    report["removed_chars"] = removed
    report["removed_ratio"] = round(removed / chars_in, 6) if chars_in else 0.0
    report["cleaned"] = final_text != raw_text


def ingest_text(
    db: Session,
    text: str,
    title: str | None = None,
    platform: str | None = None,
    source_url: str | None = None,
    chapter_meta: list[dict] | None = None,
    commit_batch: int = 200,
    drop_foreign_blocks: bool = False,
) -> dict:
    """解析 → 切分 → 填 embedding → 写 raw_novels + novel_chunks。

    commit_batch：每累计多少分片提交一次。大部头（百万字级语料）在单个事务里
    攒几千个待写对象会触发 MemoryError（SQLAlchemy identity map 持有全部
    ORM 实例直到 commit），故按批提交；SQLAlchemy flush 后对象已转为
    persistent，expire 掉引用即可释放。

    清洗（第 8 步）：在解析之前先剔除水印，保证**入库的分片就是干净的**；
    清洗报告（含检出串、次数、删字数、原文样本）写入 `novel.clean_report`，
    可通过 API 读到。清洗是确定性的，同一输入两次结果逐字节相同。

    drop_foreign_blocks（默认 False）：盗版站「单本下载」经常把好几本书拼进
    一个 txt，检测结果**只报不删**；只有调用方显式置 True 才剔除检出的异书块。
    检出但未剔除 ⇒ `status="imported_review"`（待人工确认），不假装这份语料干净。
    """
    # —— 混书体检：在清洗/解析之前，对**原文**检测（清洗会删字，区间对不上）——
    foreign_blocks = find_foreign_blocks(text)
    foreign_report = detect_foreign_blocks_report(text, foreign_blocks)
    if drop_foreign_blocks and foreign_report.get("detected"):
        text, strip_report = strip_foreign_blocks(text, foreign_blocks)
        foreign_report = {
            **foreign_report,
            "dropped": True,
            "removed_chars": strip_report.get("removed", 0),
            "text_fingerprint_after": fingerprint(text),
        }

    # —— 内容指纹：同一份文本重复上传时直接复用，不重复清洗/切分/embedding ——
    content_hash = fingerprint(text)
    existing = db.scalars(
        select(RawNovel).where(RawNovel.content_hash == content_hash)
    ).first()
    if existing is not None:
        chapter_count = db.scalar(
            select(func.count(func.distinct(NovelChunk.chapter_no))).where(
                NovelChunk.novel_id == existing.id
            )
        ) or 0
        chunk_count = db.scalar(
            select(func.count(NovelChunk.id)).where(
                NovelChunk.novel_id == existing.id
            )
        ) or 0
        return {
            "novel_id": existing.id,
            "title": existing.title,
            "status": existing.status,
            "chapters": int(chapter_count),
            "chunks": int(chunk_count),
            "parse_failed": [],
            "clean_report": existing.clean_report,
            # 复用已有语料：调用方据此跳过重复清洗与重复建卡。
            "deduplicated": True,
            "needs_clean": not bool(existing.clean_report),
            "pipeline": existing.pipeline_json,
        }

    novel = RawNovel(
        title=title,
        platform=platform,
        source_url=source_url,
        content_hash=content_hash,
        pipeline_json={
            "status": "cleaned",
            "version": "corpus-pipeline-1",
            "fingerprint": content_hash,
            "cleaned_at": datetime.now(timezone.utc).isoformat(),
        },
        # 检出混书但没有剔除 ⇒ 这份语料需要人复核，不能当成「已导入干净语料」。
        status=(
            "imported_review"
            if foreign_report.get("detected") and not foreign_report.get("dropped")
            else "imported"
        ),
    )
    db.add(novel)
    db.flush()

    # —— 清洗阶段：水印 → 跨书污染 → 整段重复 → 段级广告 ——
    # `clean_novel_text` 内部顺序固定（跨书污染依赖「同段重复 N 次」的信号，
    # 必须先于去重），报告含 marks / duplicate_paragraphs / cross_novel 三块。
    cleaned_text, clean_report = clean_novel_text(text)
    clean_report = {**(clean_report or {}), "foreign_blocks": foreign_report}
    novel.clean_report = clean_report

    # v2.245 第二步清洗：通用「重复段」广告识别。
    # scan_watermarks 抓不到段首广告（final_ratio 判据 0% 全漏），
    # 网文参考书乙真链路 v2.238 因这些广告留下 rejected=1056 的废规则。
    # 用更保守的 min_count=30（默认 15）—— 通用结构判据可能误伤 5-15 频次段的合法性。
    # 报告合并到 clean_report，方便事后审计。
    cleaned_text, ads_rep = strip_repeated_ads(cleaned_text, min_count=30)
    if ads_rep["ads"]:
        novel.clean_report = {
            **(novel.clean_report or {}),
            "repeated_ads": {
                "removed_chars": ads_rep["removed"],
                "templates": [
                    {"text": ad["text"], "count": ad["count"]}
                    for ad in ads_rep["ads"][:20]
                ],
            },
        }
    # 报告顶层字数按**最终文本**重算：上面这一步删的字不在 `clean_novel_text`
    # 的报告里，不重算就会出现「报告说删了 799 字、实际少了 1308 字」。
    # 只在文本解析路径同步：章元数据路径的分片来自逐章 body，与整篇
    # `cleaned_text` 不是同一份文本，按它重算反而会给出错的字数。
    if chapter_meta is None:
        _sync_report_totals(novel.clean_report, text, cleaned_text)

    parse_report: dict = {}
    if chapter_meta is not None:
        # 章元数据路径：body 已由上游解析，这里用**同一批**检出串清洗各章 body，
        # 保证与文本解析路径的清洗口径一致（正文里其余内容一律不动）。
        chapters = [
            {**ch, "body": clean_novel_text(ch.get("body", "") or "")[0]}
            for ch in chapter_meta
        ]
    else:
        chapters = parse_txt(content=cleaned_text, report=parse_report)
        if parse_report.get("parse_failed"):
            # 解析层拦下的 HTML/服务器错误页：留痕到 clean_report，可经 API 复核
            novel.clean_report = {
                **(novel.clean_report or {}),
                "parse_failed": {
                    "count": parse_report["parse_failed_count"],
                    "samples": parse_report["parse_failed"],
                },
            }
    pieces: list[tuple[int | None, int, str]] = []
    for ch in chapters:
        for i, piece in enumerate(
            chunk_text(ch["body"], settings.chunk_size, settings.chunk_overlap)
        ):
            pieces.append((ch.get("chapter_no"), i, piece))

    # —— 文本级确定性扫描（第 10 步）：只计数、不调模型、不改正文 ——
    # 把「本语料待复核的可疑点数量」写进清洗报告，供用户在助手页按需触发
    # clean-corpus 做语义复核。抽样（见常量说明），并显式标注是否抽样。
    from app.agents.text_clean import summarize as _text_clean_summarize

    text_scan = _text_clean_summarize(
        [p[2] for p in pieces], sample_cap=TEXT_CLEAN_SAMPLE_CHUNKS
    )
    novel.clean_report = {**(novel.clean_report or {}), "text_clean": text_scan}

    # 批量 embedding（一次请求多段，省 token/延迟）
    embeddings: list[list[float] | None] = [None] * len(pieces)
    if pieces:
        try:
            vecs = get_embedding_provider().embed([p[2] for p in pieces])
            embeddings = vecs
        except Exception as exc:  # noqa: BLE001 - 嵌入失败不阻断入库
            print(f"[warn] embedding 失败，跳过向量填充：{exc}")

    for idx, ((chapter_no, i, piece), vec) in enumerate(
        zip(pieces, embeddings), start=1
    ):
        db.add(
            NovelChunk(
                novel_id=novel.id,
                chapter_no=chapter_no,
                idx=i,
                text=piece,
                embedding=_emb_value(vec),
            )
        )
        if commit_batch and idx % commit_batch == 0:
            db.commit()
            db.refresh(novel)

    db.commit()
    return {
        "novel_id": novel.id,
        "title": title,
        # imported / imported_review（检出混书但未剔除 ⇒ 待人工确认）
        "status": novel.status,
        "chapters": len(chapters),
        "chunks": len(pieces),
        # 解析层判为 HTML/服务器错误页并丢弃的章节（正常语料为空列表）
        "parse_failed": parse_report.get("parse_failed", []),
        # 清洗报告随导入结果一并回显（上传响应 / load_corpus 打印都用它）。
        "clean_report": novel.clean_report,
        "deduplicated": False,
        "needs_clean": False,
        "pipeline": novel.pipeline_json,
    }
