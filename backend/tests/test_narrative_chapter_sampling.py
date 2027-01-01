"""验证章节加载与合并口径（`app/style/chapter_sampling.py`，新引擎共用层）。

2027-01-01 旧文风蒸馏引擎彻底删除时收缩：旧蒸馏的档位采样
（`sample_chapters_for_tier` / `_sample_chapters_v6` / `_sample_chapters_fixed`
/ `MIN_CHAPTERS_PER_CHUNK`）与漂移「首/尾 5 章」口径随 `app.style.narrative`
消失，对应 5 条用例（full 档读全本、比例采样、fixed 采样、对白章优先、
漂移首尾）删除。保留的 `_load_novel_chapters` / `_merge_rows_into_chapters`
仍在新引擎使用（`content_hash.py`、`digest.py`、`dimension_discovery.py`
都从这里取语料）。

覆盖：
- `_load_novel_chapters` 按 chapter_no + idx 排序，并把同章块拼回整章
- chapter_no 为空时退回 idx 作章号
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import Column, Integer, MetaData, Table, Text, create_engine
from sqlalchemy.orm import Session

from app.style.chapter_sampling import _load_novel_chapters, _merge_rows_into_chapters

FAILED = []
PASSED = []


def check(name, cond):
    if cond:
        PASSED.append(name)
    else:
        FAILED.append(name)
        print(f"  FAIL: {name}")


def _make_db():
    engine = create_engine("sqlite://")
    md = MetaData()
    Table(
        "novel_chunks",
        md,
        Column("id", Integer, primary_key=True),
        Column("novel_id", Integer, nullable=False),
        Column("chapter_no", Integer, nullable=True),
        Column("idx", Integer, nullable=False),
        Column("text", Text, nullable=False),
        # 与 app.models.NovelChunk 保持同列：`_load_novel_chapters` 用 ORM
        # `select(NovelChunk)`，模型新增 raw_text 后手建表少了这列会直接报
        # 「no such column: novel_chunks.raw_text」。这里只是补齐夹具列。
        Column("raw_text", Text, nullable=True),
        Column("embedding", Text, nullable=True),
    )
    md.create_all(engine)
    return engine, md


def test_loader_orders_and_aggregates():
    engine, md = _make_db()
    chunks = md.tables["novel_chunks"]
    # 故意按"乱序 id"插入：模拟 idx 每章从 0 重数、id 与阅读顺序不一致
    rows = [
        {"id": 1, "novel_id": 9, "chapter_no": 1, "idx": 1, "text": "一章第二块", "embedding": None},
        {"id": 2, "novel_id": 9, "chapter_no": 3, "idx": 0, "text": "三章第一块", "embedding": None},
        {"id": 3, "novel_id": 9, "chapter_no": 1, "idx": 0, "text": "一章第一块", "embedding": None},
        {"id": 4, "novel_id": 9, "chapter_no": 2, "idx": 0, "text": "二章第一块", "embedding": None},
        {"id": 5, "novel_id": 9, "chapter_no": 3, "idx": 2, "text": "三章第三块", "embedding": None},
        {"id": 6, "novel_id": 9, "chapter_no": 3, "idx": 1, "text": "三章第二块", "embedding": None},
    ]
    with engine.begin() as conn:
        conn.execute(chunks.insert(), rows)

    with Session(engine) as db:
        chapters = _load_novel_chapters(db, 9)

    check("返回 3 个真实章节", len(chapters) == 3)
    check("章节号严格递增", [c[0] for c in chapters] == [1, 2, 3])
    check("第 1 章按 idx 聚合", chapters[0][1] == "一章第一块\n\n一章第二块")
    check("第 2 章单块保留", chapters[1][1] == "二章第一块")
    check("第 3 章按 idx 聚合", chapters[2][1] == "三章第一块\n\n三章第二块\n\n三章第三块")
    engine.dispose()


def test_merge_without_chapter_no():
    class Row:
        def __init__(self, idx, text):
            self.chapter_no = None
            self.idx = idx
            self.text = text

    merged = _merge_rows_into_chapters([Row(1, "a"), Row(2, "b")])
    check("chapter_no 为空时退回 idx 作章号", merged == [(1, "a"), (2, "b")])


def main():
    test_loader_orders_and_aggregates()
    test_merge_without_chapter_no()

    print(f"\n结果：{len(PASSED)}/{len(PASSED) + len(FAILED)} 通过")
    if FAILED:
        print("失败项：")
        for f in FAILED:
            print("  -", f)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
