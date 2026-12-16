"""只读扫描 raw_novels，生成隐性 AI 味引擎的书库校准报告。

示例（默认读取 backend/novel_dev.db，结果只写 experiments）：
    python tools/build_ai_detection_corpus.py
    python tools/build_ai_detection_corpus.py --db path/to/copy.db --output experiments/ai_flavor_engine/run

脚本用 SQLite URI mode=ro 打开数据库，不执行建表、迁移或回填。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.ai_detection.report import build_corpus_report, write_report


def _read_books(db_path: Path, reference_titles: set[str]) -> list[dict]:
    uri = f"file:{db_path.resolve()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        books = []
        rows = con.execute(
            "select id,title,genre,tags from raw_novels order by id"
        ).fetchall()
        for novel_id, title, genre, tags in rows:
            chunks = con.execute(
                "select chapter_no,idx,text from novel_chunks "
                "where novel_id=? order by chapter_no,idx",
                (novel_id,),
            ).fetchall()
            books.append({
                "id": novel_id,
                "title": title,
                "genre": genre,
                "tags": tags,
                "reference": title in reference_titles,
                "text": "\n".join(row[2] or "" for row in chunks),
            })
        return books
    finally:
        con.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--db", default=str(Path(__file__).resolve().parents[1] / "novel_dev.db")
    )
    parser.add_argument(
        "--output", default="experiments/ai_flavor_engine/latest"
    )
    parser.add_argument(
        "--reference-title", action="append", default=[],
        help="可重复传入参考书名，缺省使用两本已标注言情书",
    )
    args = parser.parse_args()
    titles = set(args.reference_title or [
        "青梅暗恋我十年，还好我重生了",
        "你凭什么认为我会一直喜欢你呢",
    ])
    db_path = Path(args.db)
    books = _read_books(db_path, titles)
    report = build_corpus_report(books)
    report["source"] = {
        "database": str(db_path),
        "mode": "read-only",
        "reference_titles_requested": sorted(titles),
        "reference_titles_found": [book["title"] for book in books if book["reference"]],
        "unmatched_reference_titles": sorted(
            titles - {book["title"] for book in books}
        ),
    }
    target = Path(args.output)
    write_report(report, target / "corpus-report.json")
    (target / "book-manifest.json").write_text(
        json.dumps([
            {
                "id": book["id"],
                "title": book["title"],
                "genre": book["genre"],
                "reference": book["reference"],
                "chars": len(book["text"]),
            }
            for book in books
        ], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({
        "output": str(target),
        "books": len(books),
        "reference_titles_found": report["source"]["reference_titles_found"],
        "unmatched_reference_titles": report["source"]["unmatched_reference_titles"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
