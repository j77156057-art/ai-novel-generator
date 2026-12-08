# -*- coding: utf-8 -*-
"""把旧的「平台名」文风换成具体文风描述（只改 ``projects.style``）。

背景：2026-12-08 ``6d53b79`` 已把文风选项从「番茄 / 起点 / 晋江 / 豆瓣阅读 /
知乎盐选」换成 12 个具体文风，但老项目仍存着旧渠道名：写作页直接显示
「番茄」，生成提示词也把渠道名当文风。本脚本做一次性数据迁移：

- 番茄（快节奏、强钩子、口语化）    → 明快爽利
- 起点（设定严谨、长线伏笔、热血）  → 热血燃向
- 晋江（情感细腻、人物内心）        → 温情治愈
- 豆瓣阅读（更文学、更克制）        → 冷峻克制
- 知乎盐选（短钩子加反转）          → 悬疑烧脑

约束：

- 只更新 style **正好等于**旧平台名的项目；其它值（含用户自定义文风）不碰；
- 幂等：没有旧值时什么都不写，不产生备份/快照；
- 只改 ``projects.style``，不删除、不改写正文 / 设定 / 生成历史。

用法::

    python apply_style_names.py                      # dry-run（默认）
    python apply_style_names.py --apply              # 备份 + 迁移 + 快照
    python apply_style_names.py --rollback <快照.json>
    python apply_style_names.py --db <副本> --backup-dir <目录>
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sqlite3
import sys
from datetime import datetime

HERE = pathlib.Path(__file__).resolve()
BACKEND = HERE.parents[2]
APP = BACKEND / "novel_dev.db"
BACKUP_DIR = BACKEND / "backups"
SNAP_DIR = HERE.parent / "snapshots"

TABLE = "projects"

#: 旧渠道名 → 具体文风。映射依据是旧 STYLE_HINTS 自带的调性描述，不是按平台标签硬猜。
MAPPING = {
    "番茄": "明快爽利",
    "起点": "热血燃向",
    "晋江": "温情治愈",
    "豆瓣阅读": "冷峻克制",
    "知乎盐选": "悬疑烧脑",
}


def _now_ts() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _backup(db: pathlib.Path, tag: str, backup_dir: pathlib.Path) -> pathlib.Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    dst = backup_dir / f"{db.stem}-full-{tag}-{_now_ts()}.db"
    con = sqlite3.connect(db)
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    out = sqlite3.connect(dst)
    with out:
        con.backup(out)
    out.close()
    con.close()
    return dst


def state(con: sqlite3.Connection) -> dict:
    rows = [
        {"id": int(pid), "title": title, "style": style}
        for pid, title, style in con.execute(
            f'SELECT id, title, style FROM "{TABLE}" ORDER BY id'
        )
    ]
    legacy = {old: 0 for old in MAPPING}
    for row in rows:
        if row["style"] in legacy:
            legacy[row["style"]] += 1
    return {"project_rows": len(rows), "legacy": legacy, "rows": rows}


def plan(con: sqlite3.Connection) -> list[dict]:
    """返回待迁移行：只包含 style 正好是旧平台名的项目。"""
    return [
        {"id": row["id"], "title": row["title"],
         "before": row["style"], "after": MAPPING[row["style"]]}
        for row in state(con)["rows"] if row["style"] in MAPPING
    ]


def apply(db: pathlib.Path, backup_dir: pathlib.Path,
          snap_dir: pathlib.Path) -> dict:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    before = state(con)
    todo = [
        {"id": row["id"], "title": row["title"],
         "before": row["style"], "after": MAPPING[row["style"]]}
        for row in before["rows"] if row["style"] in MAPPING
    ]
    if not todo:
        con.close()
        return {"applied": False, "rows": 0,
                "why": "没有旧平台文风，无需迁移"}

    before_bak = _backup(db, "style-names", backup_dir)
    with con:
        for item in todo:
            con.execute(
                f'UPDATE "{TABLE}" SET style=? WHERE id=? AND style=?',
                (item["after"], item["id"], item["before"]),
            )

    after = state(con)
    assert sum(after["legacy"].values()) == 0, f"迁移后仍有旧值：{after['legacy']}"
    assert after["project_rows"] == before["project_rows"]

    snap_dir.mkdir(parents=True, exist_ok=True)
    snap = snap_dir / f"style_names_{_now_ts()}.json"
    snap.write_text(json.dumps({
        "ts": _now_ts(), "db": str(db), "backup": str(before_bak),
        "mapping": MAPPING, "rows": todo,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    con.close()
    return {"applied": True, "rows": len(todo), "backup": str(before_bak),
            "snapshot": str(snap), "plan": todo}


def rollback(db: pathlib.Path, snapshot: pathlib.Path) -> dict:
    """按快照把「迁移后没被改过」的行还原成旧平台名。

    只还原 `当前值 == 映射后值` 的行：迁移后用户如果亲手改过文风，保持用户
    的选择，不拿旧渠道名覆盖。
    """
    data = json.loads(snapshot.read_text(encoding="utf-8"))
    rows = data.get("rows") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise SystemExit(f"快照格式不对：{snapshot}")

    con = sqlite3.connect(db)
    restored: list[dict] = []
    skipped: list[dict] = []
    with con:
        for item in rows:
            pid, old, new = item.get("id"), item.get("before"), item.get("after")
            if not isinstance(pid, int) or old not in MAPPING or new != MAPPING[old]:
                skipped.append({"id": pid, "why": "快照行不完整/映射不一致"})
                continue
            cur = con.execute(
                f'SELECT style FROM "{TABLE}" WHERE id=?', (pid,)
            ).fetchone()
            if cur is None:
                skipped.append({"id": pid, "why": "项目已不存在"})
                continue
            if cur[0] != new:
                skipped.append({"id": pid, "why": f"当前值 {cur[0]!r} 已被改过"})
                continue
            con.execute(
                f'UPDATE "{TABLE}" SET style=? WHERE id=?', (old, pid)
            )
            restored.append({"id": pid, "style": old})
    con.close()
    return {"restored": restored, "skipped": skipped}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--rollback", metavar="SNAPSHOT",
                    help="按快照还原（只还原迁移后没被改过的行）")
    ap.add_argument("--db", default=str(APP), help="novel_dev.db 路径（默认生产库）")
    ap.add_argument("--backup-dir", default=str(BACKUP_DIR))
    ap.add_argument("--snap-dir", default=str(SNAP_DIR))
    args = ap.parse_args()

    db = pathlib.Path(args.db)
    if args.rollback:
        out = rollback(db, pathlib.Path(args.rollback))
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    current = state(con)
    todo = plan(con)
    con.close()

    print(json.dumps({
        "db": str(db),
        "project_rows": current["project_rows"],
        "legacy": current["legacy"],
        "to_migrate": len(todo),
    }, ensure_ascii=False, indent=2))
    print("\n迁移计划:")
    print(json.dumps(todo, ensure_ascii=False, indent=2))

    if not args.apply:
        print("\n[dry-run] 未写库。加 --apply 执行。")
        return 0

    out = apply(db, pathlib.Path(args.backup_dir),
                pathlib.Path(args.snap_dir))
    print("\n结果:", json.dumps(
        {k: v for k, v in out.items() if k != "plan"},
        ensure_ascii=False, indent=2,
    ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
