"""只读分析本地小说和历史生成正文。报告不含正文。"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.ai_detection.report import build_corpus_report, write_report
from app.ai_detection.replay import replay


FAVORITES = {"青梅暗恋我十年，还好我重生了", "你凭什么认为我会一直喜欢你呢", "云边有个小卖部"}
DRAGON = {
    "龙族Ⅰ·火之晨曦", "龙族Ⅱ·悼亡者之瞳", "龙族 IV ·奥丁之渊", "龙族Ⅴ：悼亡者的归来",
    "龙族前传·哀悼之翼", *(f"龙族Ⅲ·黑月之潮（{part}）" for part in "上中下"),
}


def _title(raw: str) -> str:
    title = raw.strip()
    return title[:-4].strip() if title.lower().endswith(".txt") else title


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("gb18030")


def _read_downloads(folder: Path | None, archive: Path | None):
    if folder:
        if not folder.is_dir():
            raise NotADirectoryError(folder)
        for path in sorted(folder.glob("*.txt")):
            if path.is_file() and path.stat().st_size >= 100_000:
                yield {"id": f"download:{path.stem}", "title": path.stem,
                       "text": _decode(path.read_bytes())}
    if archive:
        with zipfile.ZipFile(archive) as zipped:
            for info in zipped.infolist():
                if not info.filename.lower().endswith(".txt") or info.file_size < 100_000:
                    continue
                member = info.filename
                if not info.flag_bits & 0x800:
                    try:
                        member = member.encode("cp437").decode("gb18030")
                    except UnicodeError:
                        pass
                title = Path(member.replace("\\", "/")).stem
                yield {"id": f"archive:{title}", "title": title,
                       "text": _decode(zipped.read(info))}


def _read_books(con):
    for key, title, genre in con.execute("select id,title,genre from raw_novels order by id"):
        chunks = con.execute(
            "select text from novel_chunks where novel_id=? order by chapter_no,idx", (key,))
        yield {"id": key, "title": title, "genre": genre,
               "text": "\n".join(row[0] or "" for row in chunks)}


def prepare(books, references: set[str], catalog: dict) -> tuple[list[dict], list[dict]]:
    """按书名和显式别名归并。优先用原文件，避免分片重叠重复计数。"""
    selected, duplicates = {}, []
    for source in books:
        if not source["text"].strip():
            continue
        raw = _title(source["title"])
        title = catalog.get("aliases", {}).get(raw, raw)
        book = {**source, "title": title, "original_title": raw}
        # 同名时优先未经切片的文件，其次优先正名、较长的副本。
        rank = (isinstance(source["id"], str), raw == title, len(book["text"]))
        if title in selected:
            prev_rank, prev = selected[title]
            if prev_rank >= rank:
                duplicates.append({"title": title, "excluded": source["id"]})
                continue
            duplicates.append({"title": title, "excluded": prev["id"]})
        book["control"] = title in catalog.get("controls", [])
        book["reference"] = title in references and not book["control"]
        book["series_holdout"] = title in DRAGON
        book["reference_group"] = (
            "favorites" if title in FAVORITES else "dragon" if title in DRAGON else "custom"
        ) if book["reference"] else "unassigned"
        book["genre"] = catalog.get("genres", {}).get(title) or source.get("genre") or "未分组"
        selected[title] = rank, book
    return [book for _, book in selected.values()], duplicates


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path)
    parser.add_argument("--source-dir", type=Path, help="小说 TXT 目录，读取 ≥100KB 文件")
    parser.add_argument("--archive", type=Path, help="小说 ZIP，在内存中读取 TXT")
    parser.add_argument("--catalog", type=Path, help="题材、别名及非小说对照清单 JSON")
    parser.add_argument("--reference-title", action="append", help="重复传入以替换默认参考组")
    parser.add_argument("--replay", action="store_true", help="按等长片段复测，包括库中 ai 来源正文")
    parser.add_argument("--output", type=Path, default=BACKEND.parent / "experiments" /
                        "ai_flavor_engine" / datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    args = parser.parse_args()
    catalog = json.loads(args.catalog.read_text(encoding="utf-8-sig")) if args.catalog else {}
    titles = {catalog.get("aliases", {}).get(_title(t), _title(t))
              for t in (args.reference_title or FAVORITES | DRAGON)}
    books = list(_read_downloads(args.source_dir, args.archive))
    generated = []
    db_path = args.db or BACKEND / "novel_dev.db"
    if db_path.exists():
        with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            books.extend(_read_books(con))
            if args.replay:
                generated = con.execute(
                    "select p.genre, g.text from generations g join projects p on p.id=g.project_id "
                    "where g.source='ai' order by g.id").fetchall()
    elif args.db or not books or args.replay:
        parser.error("未找到书库，历史生成回放需要数据库")
    books, duplicates = prepare(books, titles, catalog)
    if not books:
        parser.error("没有可供分析的正文")
    target = args.output
    target.mkdir(parents=True, exist_ok=False)
    if args.replay:
        write_report(replay(books, generated), target / "replay.json")
    report = build_corpus_report(books)
    report["source"] = {
        "database": db_path.name if db_path.exists() else None, "mode": "read-only",
        "duplicates": duplicates,
        "reference_titles_requested": sorted(titles),
        "reference_titles_found": report["reference_selection"],
        "unmatched_reference_titles": sorted(titles - set(report["reference_selection"])),
    }
    write_report(report, target / "corpus-report.json")
    manifest = [
        {**{k: b[k] for k in ("id", "title", "genre", "reference", "reference_group", "control")},
         "chars": len(b["text"])} for b in books
    ]
    (target / "book-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(target), "books": len(books),
                      "references": report["reference_selection"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
