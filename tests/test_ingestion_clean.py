"""语料清洗接入导入链测试（第 8 步交付 2）。

覆盖：
  (a) `clean_novel_text` 能剔除水印、报告含检出串/次数/删字数/**≥2 条原文样本**；
  (b) 清洗**确定性**：同一输入两次结果逐字节相同；
  (c) 无污染文本原样返回、报告标记 cleaned=False；
  (d) `ingest_text` 把报告持久化到 `RawNovel.clean_report`，且**入库分片已无残留水印**。
"""

from __future__ import annotations

import json
import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402

from app.ingestion.clean import build_clean_report, clean_novel_text  # noqa: E402

# 水印被焊在每句句末（紧跟「。」），重复 90 次 → 满足位置分布判据。
# 前缀**刻意变化**（说道/想着/笑道…）：判据在「前缀恒定」时会把前缀也算进注入内容
# （见 corpus_health._dedupe_nested 的设计），那会误删正文的「说道」。变化前缀能让
# 去嵌套正确收敛到核心串「测试水印」。
_WM = "测试水印"
# 前缀末字**两两不同**：否则「X测试水印」会因恒定前缀被去嵌套并入注入串，误删正文。
# 取 12 种（> DEFAULT_MIN_NESTING_BREADTH=8）：真水印表现为「被粘到多种前导字上」，
# 前导字种类数须不低于 breadth 下限才会被检出。
_TAILS = ("说道", "点头", "微笑", "叹气", "皱眉", "转身",
          "沉吟", "开口", "出手", "抬眼", "喃喃", "低语")
_DIRTY = "".join(f"第{i}章 正文内容若干{_TAILS[i % 12]}{_WM}。" for i in range(90))
# 干净文本：重复次数 < min_count(60)，天然不可能被检出。
_CLEAN = "".join(f"第{i}章 正文内容若干{_TAILS[i % 12]}结束。" for i in range(30))
# 供入库测试用：**不带**「第X章」行首标记，否则 parse_txt 会把整行当章标题、body 为空。
_DIRTY_BODY = "".join(f"正文内容若干{_TAILS[i % 12]}{_WM}。" for i in range(90))
_CLEAN_BODY = "".join(f"正文内容若干{_TAILS[i % 12]}结束。" for i in range(30))


@pytest.fixture(autouse=True)
def _fresh_db():
    """每个用例重建表（engine 已被 conftest 隔离到临时库）。"""
    import app.models  # noqa: F401  确保模型注册到 Base.metadata，create_all 才建表
    from app.db import Base, engine

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture
def db():
    from app.db import SessionLocal

    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


# ====================================================================
# (a) 检出与剔除
# ====================================================================


def test_clean_detects_and_strips_watermark():
    cleaned, report = clean_novel_text(_DIRTY)

    assert _WM not in cleaned, "水印未被剔除"
    assert report["cleaned"] is True
    assert report["removed_chars"] == len(_DIRTY) - len(cleaned)
    assert report["removed_chars"] > 0
    assert report["chars_in"] == len(_DIRTY)
    assert report["chars_out"] == len(cleaned)

    mark = report["marks"][0]
    assert mark["text"] == _WM
    assert mark["count"] == 90
    assert mark["final"] == 90
    assert mark["final_ratio"] >= 0.9
    # 留痕：每串至少 2 条**原始上下文**样本，供人复核
    assert len(mark["samples"]) >= 2
    for s in mark["samples"]:
        assert _WM in s


def test_report_is_json_serializable():
    _, report = clean_novel_text(_DIRTY)
    dumped = json.dumps(report, ensure_ascii=False)
    assert _WM in dumped
    assert "removed_chars" in dumped


def test_clean_does_not_touch_normal_phrases():
    """正常高频短语（句中、不焊句末）不被误删。"""
    normal = "他点了点头，说道：“好。”\n" * 90
    cleaned, report = clean_novel_text(normal)
    assert cleaned == normal
    assert report["cleaned"] is False
    assert report["removed_chars"] == 0


# ====================================================================
# (b) 确定性
# ====================================================================


def test_clean_is_deterministic():
    c1, r1 = clean_novel_text(_DIRTY)
    c2, r2 = clean_novel_text(_DIRTY)
    assert c1 == c2
    assert json.dumps(r1, ensure_ascii=False, sort_keys=True) == json.dumps(
        r2, ensure_ascii=False, sort_keys=True
    )


# ====================================================================
# (c) 无污染
# ====================================================================


def test_clean_report_flags_no_pollution():
    cleaned, report = clean_novel_text(_CLEAN)
    assert cleaned == _CLEAN
    assert report["cleaned"] is False
    assert report["marks"] == []
    assert report["detected_count"] == 0


def test_build_clean_report_shapes():
    r = build_clean_report(_DIRTY, _DIRTY, [])
    assert set(r) >= {
        "version", "cleaned", "chars_in", "chars_out",
        "removed_chars", "removed_ratio", "detected_count", "marks",
        "rejected_count", "rejected_candidates", "thresholds",
        "site_residue", "site_marker_lines",
    }


# ====================================================================
# (c'') 站点噪声：整行标记 + 精确区间
# ====================================================================


def test_site_marker_lines_are_dropped_and_counted():
    """含站点标记的**整行**不进入库语料，删掉的条数写进报告。"""
    text = "\n".join([
        "第一章 开端",
        "他推门而入，屋里没有人。",
        "请记住本站地址，最快更新无弹窗。",
        "他坐下，倒了一杯茶。",
        "求收藏求推荐票，谢谢支持。",
        "夜色渐深，他终于开口说话。",
        "本章完",
        "第二章 转折",
        "第二天清晨，雨停了。",
    ])
    cleaned, report = clean_novel_text(text)

    assert report["site_marker_lines"] == 3
    assert report["cleaned"] is True
    for marker in ("最快更新", "求推荐票", "本章完"):
        assert marker not in cleaned
    # 正文行一个字都不动
    for keep in ("他推门而入，屋里没有人。", "他坐下，倒了一杯茶。", "第二天清晨，雨停了。"):
        assert keep in cleaned


def test_site_residue_spans_are_removed_at_ingest():
    """有边界的域名 token 只删区间，同一行的正文保留（不整行丢）。"""
    text = "他说完这句话便转身离去。wap..info\n第二天他回来了。"
    cleaned, report = clean_novel_text(text)

    assert "..info" not in cleaned
    assert report["site_residue"]["removed_count"] == 1
    # 整行没被 site marker 连带删掉：删区间后行内正文仍在
    assert "他说完这句话便转身离去。" in cleaned
    assert "第二天他回来了。" in cleaned


# ====================================================================
# (c') P0 回归：正常对白问句不得被当成水印（刻度标点口径）
# ====================================================================


# 大量正常问句对白：全都以『？』收尾。旧口径（任意句末标点并集）会把『？』计入
# 分子 → 误判为水印删掉；标定口径只看『。』 → 比例 0，必须零命中。
_QUESTIONS = ("怎么办", "没事吧", "怎么了", "是吗", "对吧")
_DIALOGUE = "".join(f"“{_QUESTIONS[i % 5]}？”" for i in range(400))


def test_normal_dialogue_questions_not_flagged():
    from app.corpus_health import find_repeated_watermarks, scan_watermarks

    hits = find_repeated_watermarks(_DIALOGUE)
    assert hits == [], f"正常问句被误判为水印：{[h['text'] for h in hits]}"

    # 被拒候选里应能看到它们 + 拒绝原因（不静默丢弃）
    scan = scan_watermarks(_DIALOGUE)
    rejected = {r["text"]: r for r in scan["rejected"]}
    for q in ("怎么办", "没事吧", "怎么了"):
        assert q in rejected, f"{q} 未出现在被拒候选里"
        assert "『。』" in rejected[q]["reason"]
        assert rejected[q]["final_ratio"] == 0.0


def test_clean_keeps_dialogue_questions_intact():
    cleaned, report = clean_novel_text(_DIALOGUE)
    assert cleaned == _DIALOGUE, "清洗删掉了正常对白问句"
    assert report["removed_chars"] == 0
    assert report["cleaned"] is False
    assert report["rejected_count"] >= 3


# ====================================================================
# (d) 入库链路接入
# ====================================================================


def test_ingest_persists_report_and_clean_chunks(db):
    from app.ingestion.store import ingest_text
    from app.models import NovelChunk, RawNovel

    res = ingest_text(db, _DIRTY_BODY, title="脏文本.txt", platform="upload")

    novel = db.get(RawNovel, res["novel_id"])
    assert novel is not None
    report = novel.clean_report
    assert isinstance(report, dict)
    assert report["cleaned"] is True
    assert report["marks"][0]["text"] == _WM
    assert len(report["marks"][0]["samples"]) >= 2

    # 入库的分片里**不应**再有水印
    chunks = db.query(NovelChunk).filter(NovelChunk.novel_id == novel.id).all()
    assert chunks, "未入库任何分片"
    joined = "\n".join(c.text for c in chunks)
    assert _WM not in joined, "入库分片里仍残留水印 —— 清洗没有接进导入链"


def test_ingest_response_carries_report(db):
    from app.ingestion.store import ingest_text

    res = ingest_text(db, _DIRTY_BODY, title="脏文本2.txt", platform="upload")
    assert isinstance(res["clean_report"], dict)
    assert res["clean_report"]["removed_chars"] > 0


def test_ingest_clean_text_marks_not_cleaned(db):
    from app.ingestion.store import ingest_text
    from app.models import RawNovel

    res = ingest_text(db, _CLEAN_BODY, title="干净.txt", platform="upload")
    novel = db.get(RawNovel, res["novel_id"])
    assert novel.clean_report["cleaned"] is False


# ====================================================================
# (e) cleaned 语义：按**实际文本变化**判定，不由「检出过什么」反推
# ====================================================================


def test_cleaned_follows_actual_text_change_not_detection():
    """`cleaned` 必须与 `removed_chars` 同源。

    旧口径按 marks/dup/cross/site 反推，两个方向都会错：
    - 漏报：文本变了却报 cleaned=False；
    - 误报：检出了水印但一处都没删，文本一字未动却报 cleaned=True。
    """
    # 干净文本：文本没变 ⇒ cleaned=False（不能因为「跑过清洗」就报 True）。
    same = "第一段正文。\n\n第二段正文。"
    cleaned, report = clean_novel_text(same)
    assert cleaned == same
    assert report["cleaned"] is False
    assert report["removed_chars"] == 0

    # 真的删了字 ⇒ cleaned=True，且 removed_chars 与文本差一致。
    cleaned2, report2 = clean_novel_text(_DIRTY)
    assert cleaned2 != _DIRTY
    assert report2["cleaned"] is True
    assert report2["removed_chars"] == len(_DIRTY) - len(cleaned2)


def test_paragraph_cleaning_preserves_untouched_bytes():
    """段落级清洗只删被判罚的段落，其余字符（含换行格式）逐字节保留。

    旧实现把段落取出来再用统一分隔符重拼，等于顺手改了清洗之外的格式：
    - `\\n\\n\\n` 被压成 `\\n\\n`；
    - CRLF 文本更糟 —— `"\\n\\n" not in text` 成立，分隔符退化成 `"\\n"`，
      `\\r\\n\\r\\n` 被压成 `\\r\\n`，**两个段落合并成一行**；
    - 即使一段都没删，也会重拼全文。
    """
    from app.ingestion.clean import (
        strip_cross_novel_paragraphs,
        strip_duplicate_paragraphs,
    )

    # 三连换行：没有重复段可删 ⇒ 文本必须一字不动。
    triple = "第一段正文。\n\n\n第二段正文。"
    assert strip_duplicate_paragraphs(triple)[0] == triple
    assert strip_cross_novel_paragraphs(triple)[0] == triple

    # CRLF：段落分隔必须保留，不能被压成单换行（那会把两段并成一行）。
    crlf = "第一段正文。\r\n\r\n第二段正文。"
    assert strip_duplicate_paragraphs(crlf)[0] == crlf
    assert strip_cross_novel_paragraphs(crlf)[0] == crlf

    # 真删重复段时，未删部分的字节（含 CRLF 与三连换行）原样保留。
    p = "这是一段足够长的正文段落，用来测试整段重复的识别与保留策略是否生效。"
    uniques = [
        f"第{i}段唯一的正文内容，长度也足够长，用来把重复占比压到局部水平不会超过阈值。"
        for i in range(10)
    ]
    text = "\r\n\r\n".join(uniques + [p, p, p])
    cleaned, report = strip_duplicate_paragraphs(text)
    assert report["removed_paragraphs"] == 2
    assert cleaned.count(p) == 1
    # 分隔符仍是 CRLF 双换行，没有被改写成 \n
    assert "\r\n\r\n" in cleaned
    for u in uniques:
        assert u in cleaned


def test_build_clean_report_cleaned_is_text_diff():
    """等长替换也算清洗过：判据是「文本变了」，不是「字数少了」。"""
    assert build_clean_report("甲", "乙", [])["cleaned"] is True
    assert build_clean_report("正文", "正文", [])["cleaned"] is False


def test_ingest_report_totals_match_final_text(db):
    """入库报告的字数口径必须对齐**最终入库文本**。

    清洗分两段：`clean_novel_text`（水印/站点/跨书/去重）之后，入库侧还会跑
    一次重复广告删除。报告在第一段结束时就生成了，第二段删的字不会自动进去 ——
    实测「报告说删了 799 字，实际入库少了 1308 字」。
    """
    from app.ingestion.store import ingest_text
    from app.models import NovelChunk, RawNovel

    # 广告行重复 40 次（≥ min_count=30），正文每段都不同 ⇒ 只有广告阶段会删字。
    ad = "ps：先更后改，稍后补上完整章节内容"
    bodies = [
        f"第{i}段：他推门而入，屋里没有人，只有第{i}盏灯还亮着，影子在墙上晃。"
        for i in range(40)
    ]
    text = "\n\n".join(f"{ad}\n{b}" for b in bodies)

    res = ingest_text(db, text, title="广告书.txt", platform="upload")
    novel = db.get(RawNovel, res["novel_id"])
    report = novel.clean_report

    chunks = db.query(NovelChunk).filter(NovelChunk.novel_id == novel.id).all()
    joined = "\n".join(c.text for c in chunks)

    assert report["chars_in"] == len(text)
    assert report["removed_chars"] == len(text) - report["chars_out"]
    assert report["cleaned"] is True
    # 广告确实被删掉了，且报告承认了这笔删除
    assert ad not in joined
    assert report["repeated_ads"]["removed_chars"] > 0
    # 报告口径与最终文本一致（分片会切分/去重叠，故只比「不超过」与「已删干净」）
    assert report["chars_out"] <= len(joined) + 1
