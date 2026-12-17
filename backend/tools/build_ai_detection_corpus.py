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
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.ai_detection.report import build_corpus_report, write_report


def _reference_group(title: str) -> str:
    return "dragon" if "龙族" in title else "romance" if any(
        key in title for key in ("白日梦我", "霸总", "医妃", "暗恋", "喜欢")
    ) else "unassigned"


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


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _read_downloads(folder: Path | None, archive: Path | None,
                    reference_titles: set[str]) -> list[dict]:
    books = []
    if folder is not None and folder.exists():
        for path in sorted(folder.glob("*.txt"), key=lambda item: item.name):
            if path.stat().st_size < 100_000:
                continue
            title = path.stem
            books.append({"id": f"download:{title}", "title": title,
                          "genre": None, "reference": title in reference_titles,
                          "reference_group": _reference_group(title),
                          "text": _read_text(path)})
    if archive and archive.exists():
        with zipfile.ZipFile(archive) as zipped:
            for info in zipped.infolist():
                if info.is_dir() or not info.filename.lower().endswith(".txt"):
                    continue
                # 该批量下载压缩包的文件名按 GBK 写入 ZIP，却没有 UTF-8 标志。
                # zipfile 按 CP437 读出后逆转为原始字节，再用 GBK 解码。
                try:
                    member = info.filename.encode("cp437").decode("gbk")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    member = info.filename
                title = Path(member.replace("\\", "/")).stem
                if info.file_size < 100_000:
                    continue
                raw = zipped.read(info)
                content = None
                for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
                    try:
                        content = raw.decode(encoding)
                        break
                    except UnicodeDecodeError:
                        continue
                books.append({"id": f"archive:{title}", "title": title,
                              "genre": None, "reference": title in reference_titles,
                              "reference_group": _reference_group(title),
                              "text": content if content is not None else raw.decode("utf-8", errors="replace")})
    return books


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--db", default=str(Path(__file__).resolve().parents[1] / "novel_dev.db")
    )
    parser.add_argument(
        "--output", default="experiments/ai_flavor_engine/latest"
    )
    parser.add_argument("--source-dir", help="可选的本地 TXT 目录，只读取 >=100KB 的文件")
    parser.add_argument("--archive", help="可选的小说 ZIP，直接在内存中读取 TXT，不解压原文件")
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
    books = _read_books(db_path, titles) if db_path.exists() else []
    if args.source_dir or args.archive:
        books.extend(_read_downloads(
            Path(args.source_dir).expanduser() if args.source_dir else None,
            Path(args.archive).expanduser() if args.archive else None,
            titles,
        ))
    # 同名副本以较长文本为准，避免把下载副本与导入数据库的同一本书重复加权。
    deduped = {}
    for book in books:
        current = deduped.get(book["title"])
        if current is None or len(book["text"]) > len(current["text"]):
            deduped[book["title"]] = book
    books = list(deduped.values())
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
