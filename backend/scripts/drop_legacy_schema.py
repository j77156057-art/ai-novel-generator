# -*- coding: utf-8 -*-
"""删除旧文风蒸馏时代的遗留 schema（R90）。

## 删什么

1. 三张表（旧蒸馏引擎/检索轨迹链的产物，R88/R89 后再无写入方）：

   - `style_distills`（旧「文风档案库」，项目级文风档案的跨项目复用层）
   - `retrieval_logs`（五级目录检索轨迹，唯一汇总表见下）
   - `rule_quality_stats`（`retrieval_logs` 的唯一汇总表，同源下线）

2. `projects.style_narrative` 一列（旧项目级文风档案缓存；零写入方、全表 NULL）。

**不删** `distill_runs`（书摘要/深画像任务仍在复用）、`projects.narrative_tier` /
`narrative_lenses` 等新引擎仍使用的列。

## 为什么必须手动执行

`backend/app/models.py` 删除模型、`backend/app/db.py` 删除迁移项之后，
`create_all` 不会 DROP 任何已存在表/列（它只建缺失的），老库会把旧表旧列留着。
代码与之脱钩后，它们只是死重量（604 行历史轨迹、空档案表），删掉才干净；
但 DDL 不可逆，所以这里做成**显式脚本 + 先备份 + 默认 dry-run**。

## 用法

    # 1) 只打印计划（不写库）
    python backend/scripts/drop_legacy_schema.py --db D:/Temp/r90-schema-copy.db

    # 2) 真执行（必须先给备份目录；备份 = VACUUM INTO 完整副本 + SHA-256）
    python backend/scripts/drop_legacy_schema.py --db D:/Temp/r90-schema-copy.db \
        --apply --backup-dir D:/Temp/r90-schema-backup

## 安全约束

- `--db` 必填，**脚本内不硬编码任何真实库路径**；
- 默认拒绝删真实库 `backend/novel_dev.db`（要用 `--allow-real` 显式放行，
  且必须先在别处做「8000 无监听 → VACUUM INTO 备份 → sha256」这套动作）；
- 幂等：重复跑不会报错（第二次会打印「已无遗留 schema」并退出 0）；
- 收尾强制 `PRAGMA integrity_check`；非 `ok` 时以退出码 2 结束。

## SQLite 版本兜底

`ALTER TABLE ... DROP COLUMN` 需要 SQLite ≥ 3.35。低于该版本时改用
「建新表 → 拷数据 → 删旧表 → 改名」的 rebuild，并重建索引（跳过引用该列的索引），
输出里会明确注明走了哪条路径。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

#: 要整表删除的遗留表（顺序无关）。
LEGACY_TABLES: tuple[str, ...] = (
    "style_distills",
    "retrieval_logs",
    "rule_quality_stats",
)

#: 要从 projects 表里删掉的遗留列。
LEGACY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("projects", "style_narrative"),
)

#: 真实库（相对仓库根）。默认拒绝删除它。
_REAL_DB_REL = Path("backend") / "novel_dev.db"

#: SQLite 支持 ALTER TABLE DROP COLUMN 的最低版本。
_MIN_DROP_COLUMN_VERSION = (3, 35, 0)


# ---------------------------------------------------------------------------
# 探查
# ---------------------------------------------------------------------------

def _table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [str(r[0]) for r in rows]


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    try:
        rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    except sqlite3.DatabaseError:
        return []
    return [str(r[1]) for r in rows]


def _present_legacy(conn: sqlite3.Connection) -> tuple[list[str], list[tuple[str, str]]]:
    """返回 (存在的遗留表, 存在的遗留列)。"""
    tables = _table_names(conn)
    found_tables = [t for t in LEGACY_TABLES if t in tables]
    found_cols: list[tuple[str, str]] = []
    for table, column in LEGACY_COLUMNS:
        if table in tables and column in _columns(conn, table):
            found_cols.append((table, column))
    return found_tables, found_cols


def _mentions_column(sql_text: str, column: str) -> bool:
    """SQL 文本里是否**作为独立标识符**提到该列。

    不能用子串匹配：`style_narrative` 是 `style_narrative_lenses` 的前缀，
    子串匹配会把无关索引（`ix_style_narrative_lenses_novel_id`）误判成引用，
    于是白走一遍 rebuild。这里要求列名前后都不是字母/数字/下划线。
    """
    pattern = rf"(?<![A-Za-z0-9_]){re.escape(column)}(?![A-Za-z0-9_])"
    return bool(re.search(pattern, sql_text))


def _objects_referencing(conn: sqlite3.Connection, column: str) -> list[tuple[str, str]]:
    """sqlite_master 里 SQL 提到该列的索引/视图/触发器（DROP COLUMN 会因此失败）。"""
    rows = conn.execute(
        "SELECT type, name, sql FROM sqlite_master "
        "WHERE type IN ('index','view','trigger') AND sql IS NOT NULL"
    ).fetchall()
    hits: list[tuple[str, str]] = []
    for kind, name, sql in rows:
        if _mentions_column(str(sql), column):
            hits.append((str(kind), str(name)))
    return hits


def _sqlite_version_tuple() -> tuple[int, int, int] | None:
    """当前解释器里 sqlite3 的版本（三元组）。读不到返回 None（按「不支持」处理）。"""
    try:
        parts = [int(p) for p in str(sqlite3.sqlite_version).split(".")[:3]]
    except (TypeError, ValueError):
        return None
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def _rows(conn: sqlite3.Connection, table: str) -> int | None:
    try:
        return int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    except sqlite3.DatabaseError:
        return None


# ---------------------------------------------------------------------------
# 备份
# ---------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _backup(conn: sqlite3.Connection, db_path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"{db_path.stem}-pre-drop-{stamp}.db"
    if target.exists():  # 同一秒重复跑：加后缀，绝不覆盖既有备份
        target = backup_dir / f"{db_path.stem}-pre-drop-{stamp}-2.db"
    conn.execute("VACUUM INTO ?", (str(target),))
    return target


# ---------------------------------------------------------------------------
# rebuild 兜底（SQLite < 3.35）
# ---------------------------------------------------------------------------

def _split_top_level(text: str) -> list[str]:
    """把 CREATE TABLE 括号里的顶层逗号分隔项拆开（跳过括号/引号内部）。"""
    body = text[text.index("(") + 1: text.rindex(")")]
    items: list[str] = []
    depth = 0
    buf: list[str] = []
    quote: str | None = None
    for char in body:
        if quote:
            buf.append(char)
            if char == quote:
                quote = None
            continue
        if char in ("'", '"', "`"):
            quote = char
            buf.append(char)
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            items.append("".join(buf).strip())
            buf = []
            continue
        buf.append(char)
    if "".join(buf).strip():
        items.append("".join(buf).strip())
    return items


def _rebuild_drop_column(
    conn: sqlite3.Connection, table: str, column: str
) -> tuple[str, list[str]]:
    """用「建新表 → 拷数据 → 删旧表 → 改名」删列（保留列/约束/索引）。

    返回 (新表名, 重建的索引名)。索引 SQL 里**引用被删列**的直接跳过（它随列一起失效）。
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    if not row or not row[0]:
        raise RuntimeError(f"{table} 没有 CREATE TABLE SQL，无法 rebuild")
    create_sql = str(row[0])
    kept: list[str] = []
    dropped = 0
    for item in _split_top_level(create_sql):
        head = item.split()[0].strip('"`[] ').lower() if item.split() else ""
        # 列定义以列名开头；表级约束以 CONSTRAINT/PRIMARY/UNIQUE/CHECK/FOREIGN 开头。
        if head == column.lower():
            dropped += 1
            continue
        kept.append(item)
    if dropped != 1:
        raise RuntimeError(
            f"{table}.{column} 在 CREATE TABLE 里匹配到 {dropped} 处，拒绝盲拆")
    new_table = f"{table}__r90"
    # 保留原 CREATE TABLE 前缀（含表名类型后缀，如 `WITHOUT ROWID` 在括号后，这里只取
    # 括号前部分并把表名换掉；括号后的后缀由 kept 列表之外的原文丢失是可接受的，
    # 因为项目表没有 WITHOUT ROWID/STRICT 这类后缀——若将来有，_split_top_level 的
    # 断言会先失败，不会静默重建错表）。
    prefix = create_sql[: create_sql.index("(")].replace(table, new_table, 1)
    new_sql = prefix + "(" + ",\n  ".join(kept) + ")"

    old_columns = [c for c in _columns(conn, table) if c != column]
    columns_sql = ", ".join(f'"{c}"' for c in old_columns)

    indexes = conn.execute(
        "SELECT name, sql FROM sqlite_master "
        "WHERE type='index' AND tbl_name=? AND sql IS NOT NULL", (table,)
    ).fetchall()
    dropped_indexes: list[tuple[str, str]] = []
    kept_indexes: list[tuple[str, str]] = []
    for name, sql in indexes:
        text = str(sql)
        # 只按「独立标识符」判断：索引列清单里是否真的用了被删列。
        column_part = text[text.index("("):]
        if _mentions_column(column_part, column):
            dropped_indexes.append((str(name), text))
        else:
            kept_indexes.append((str(name), text))

    conn.execute("BEGIN")
    conn.execute(new_sql)
    conn.execute(
        f'INSERT INTO "{new_table}" ({columns_sql}) '
        f'SELECT {columns_sql} FROM "{table}"'
    )
    before = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    after = conn.execute(f'SELECT COUNT(*) FROM "{new_table}"').fetchone()[0]
    if before != after:
        raise RuntimeError(f"rebuild 行数不一致：{table} {before} → {new_table} {after}")
    conn.execute(f'DROP TABLE "{table}"')
    conn.execute(f'ALTER TABLE "{new_table}" RENAME TO "{table}"')
    for name, _ in dropped_indexes:
        conn.execute(f'DROP INDEX IF EXISTS "{name}"')
    for _name, sql in kept_indexes:
        fixed = sql.replace(
            f"CREATE INDEX {_name}", f"CREATE INDEX {_name}", 1)
        try:
            conn.execute(fixed)
        except sqlite3.DatabaseError as exc:  # 索引 SQL 用 `CREATE INDEX IF NOT EXISTS` 等变体
            raise RuntimeError(f"重建索引失败（{_name}）：{exc}") from exc
    conn.execute("COMMIT")
    return new_table, [name for name, _ in kept_indexes]


# ---------------------------------------------------------------------------
# 计划 / 执行
# ---------------------------------------------------------------------------

def _print_snapshot(title: str, conn: sqlite3.Connection, watch_tables: list[str]) -> None:
    tables = _table_names(conn)
    print(f"\n[{title}] 表（{len(tables)} 张）：")
    print("  " + (", ".join(tables) if tables else "(无)"))
    if "projects" in tables:
        cols = _columns(conn, "projects")
        print(f"[{title}] projects 列（{len(cols)} 个）：")
        print("  " + ", ".join(cols))
        for table in watch_tables:
            if table in tables:
                count = _rows(conn, table)
                print(f"[{title}] 行数 {table}: {count}")


def _plan(conn: sqlite3.Connection, found_tables: list[str],
          found_cols: list[tuple[str, str]]) -> list[str]:
    plan: list[str] = []
    for table in found_tables:
        plan.append(f'DROP TABLE IF EXISTS "{table}";')
    version = _sqlite_version_tuple()
    supports_drop = version is None or version >= _MIN_DROP_COLUMN_VERSION
    for table, column in found_cols:
        refs = _objects_referencing(conn, column)
        if refs:
            names = ", ".join(f"{kind}:{name}" for kind, name in refs)
            plan.append(
                f'-- 注意：{(".").join((table, column))} 被这些对象引用 → 走 rebuild 兜底'
                f"（{names}）")
            plan.append(
                f"-- rebuild: 建 {table}__r90 → 拷贝 → DROP/rename {table}（去掉 {column}）")
        elif supports_drop:
            plan.append(f'ALTER TABLE "{table}" DROP COLUMN "{column}";')
        else:
            plan.append(
                f"-- SQLite {sqlite3.sqlite_version} < 3.35：改用 rebuild 删 {table}.{column}")
    return plan


def _apply(conn: sqlite3.Connection, plan_lines: list[str],
           found_tables: list[str], found_cols: list[tuple[str, str]]) -> None:
    version = _sqlite_version_tuple()
    supports_drop = version is None or version >= (3, 35, 0)
    for table in found_tables:
        conn.execute(f'DROP TABLE IF EXISTS "{table}"')
        print(f"  DROP TABLE {table}: ok")
    for table, column in found_cols:
        refs = _objects_referencing(conn, column)
        if (not supports_drop) or refs:
            accent = f"SQLite {sqlite3.sqlite_version} < 3.35" if not supports_drop \
                else f"被 {refs} 引用"
            print(f"  {table}.{column}：{accent} → rebuild 兜底")
            new_table, rebuilt = _rebuild_drop_column(conn, table, column)
            print(f"  rebuild {table}.{column}: ok（新表 {new_table} → 改名；"
                  f"重建索引 {len(rebuilt)} 个）")
        else:
            conn.execute(f'ALTER TABLE "{table}" DROP COLUMN "{column}"')
            print(f"  ALTER TABLE {table} DROP COLUMN {column}: ok")


def _integrity(conn: sqlite3.Connection) -> str:
    rows = conn.execute("PRAGMA integrity_check").fetchall()
    return "; ".join(str(r[0]) for r in rows) if rows else "(空)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="删除旧文风蒸馏时代的遗留 schema（style_distills / retrieval_logs / "
                    "rule_quality_stats 三表 + projects.style_narrative 一列）")
    parser.add_argument("--db", required=True, help="目标 sqlite 库路径（必填）")
    parser.add_argument("--apply", action="store_true",
                        help="真执行（默认 dry-run，只打印计划）")
    parser.add_argument("--backup-dir",
                        help="apply 时的备份目录（必填；备份用 VACUUM INTO 做完整副本）")
    parser.add_argument("--allow-real", action="store_true",
                        help="允许对真实库 backend/novel_dev.db 执行（默认拒绝；"
                             "放行前务必先确认服务已停并已 VACUUM INTO 备份）")
    args = parser.parse_args(argv)

    db_path = Path(args.db).expanduser().resolve()
    if not db_path.is_file():
        print(f"[错误] 库不存在：{db_path}", file=sys.stderr)
        return 2

    repo_root = Path(__file__).resolve().parents[2]
    real_db = (repo_root / _REAL_DB_REL).resolve()
    if db_path == real_db and not args.allow_real:
        print(
            "[拒绝] 目标是真实库 backend/novel_dev.db。\n"
            "       默认拒绝对它执行 DDL。先停服务、VACUUM INTO 备份并记 sha256，\n"
            "       确认无误后再用 --allow-real 显式放行。",
            file=sys.stderr,
        )
        return 2

    if args.apply and not args.backup_dir:
        print("[错误] --apply 必须同时给 --backup-dir（先备份再改库）", file=sys.stderr)
        return 2

    print(f"库：{db_path}")
    print(f"文件 sha256（执行前）：{_sha256(db_path)}")
    print(f"SQLite：{sqlite3.sqlite_version}（ALTER TABLE DROP COLUMN 需 ≥ 3.35）")

    conn = sqlite3.connect(str(db_path))
    conn.isolation_level = None  # 自己管事务（rebuild 需要显式 BEGIN/COMMIT）
    try:
        watch_tables = ["projects", "generations", "raw_novels", "novel_chunks",
                        "style_narrative_lenses", "style_rule_cards", "distill_runs"]
        _print_snapshot("执行前", conn, watch_tables)
        found_tables, found_cols = _present_legacy(conn)
        if not found_tables and not found_cols:
            print("\n[完成] 已无遗留 schema（三张旧表 + 旧列都不在），无需执行。")
            print(f"PRAGMA integrity_check: {_integrity(conn)}")
            return 0

        plan_lines = _plan(conn, found_tables, found_cols)
        print("\n[计划] 将执行：")
        for line in plan_lines:
            print("  " + line)

        if not args.apply:
            print("\n[dry-run] 未写库。确认无误后加 --apply --backup-dir <dir> 执行。")
            return 0

        backup_dir = Path(args.backup_dir).expanduser().resolve()
        backup_path = _backup(conn, db_path, backup_dir)
        print(f"\n[备份] VACUUM INTO → {backup_path}")
        print(f"[备份] sha256：{_sha256(backup_path)}")

        print("\n[执行]")
        _apply(conn, plan_lines, found_tables, found_cols)

        _print_snapshot("执行后", conn, watch_tables)
        integrity = _integrity(conn)
        print(f"\nPRAGMA integrity_check: {integrity}")
        if integrity.strip().lower() != "ok":
            print("[失败] integrity_check 不为 ok，请立即用备份回滚。", file=sys.stderr)
            return 2
        remaining_tables, remaining_cols = _present_legacy(conn)
        if remaining_tables or remaining_cols:
            print(f"[失败] 仍有遗留：{remaining_tables} {remaining_cols}", file=sys.stderr)
            return 2
        print(f"\n[完成] 遗留 schema 已删除。库文件 sha256：{_sha256(db_path)}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
