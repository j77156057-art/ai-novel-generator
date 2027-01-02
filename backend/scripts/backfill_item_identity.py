# -*- coding: utf-8 -*-
"""道具卡身份回填 CLI：把 KG 归组的 owner / 合并说明写到既有 ``item`` 卡。

背景见 ``backend/app/kg/item_identity.py`` 与
``backend/app/generation/story_cards.py::resolve_item_cards``：同一个物件在 KG 里
被抽成多条实体（``信封`` / ``牛皮纸信封``）时，旧库已经有两张道具卡、提示词会
同时渲染两个持有者。本脚本按 ``--apply`` 把组口径 owner 回填到主卡。

## 跑法（backend 目录或仓库根都可以）

    # 预演（默认，只打印不写库）——目标库用副本，别对真实库预演
    set DATABASE_URL=sqlite:///D:/Temp/p0-copy.db
    python scripts/backfill_item_identity.py --project-id 51

    # 实际写入
    python scripts/backfill_item_identity.py --db D:/Temp/p0-copy.db --project-id 51 --apply

参数：

- ``--project-id``：只处理一个项目；不传 = 全部项目；
- ``--apply``：实际写入（默认 dry-run）；
- ``--allow-real``：允许把已知真实库（``novel_dev.db`` / ``novel_demo.db`` /
  ``live_dev.db``）当目标。默认拒绝，防止误对生产库写回填；
- ``--db``：SQLite 文件路径，脚本自己拼 ``sqlite:///`` URL 并覆盖
  ``DATABASE_URL``。脚本**不内置任何真实库默认路径**：既不给 ``--db`` 也没设
  ``DATABASE_URL`` 时直接报错退出，逼调用方显式指定目标。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

#: 已知真实库文件名：默认拒绝，需要 --allow-real 显式放行。
_REAL_DB_NAMES = frozenset({"novel_dev.db", "novel_demo.db", "live_dev.db"})

#: backend 目录：脚本从仓库根/backend 下跑都要能 `import app.*`。
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


def _sqlite_url(path: Path) -> str:
    """绝对路径 → SQLAlchemy sqlite URL（Windows 盘符写法同样适用）。"""
    return "sqlite:///" + path.as_posix()


def _url_to_path(url: str) -> Path | None:
    """sqlite URL → 绝对路径；非 sqlite / 内存库返回 ``None``。"""
    if not url or not url.startswith("sqlite"):
        return None
    rest = url[len("sqlite:"):]
    if rest.startswith("////"):
        raw = rest[3:]          # sqlite:////abs/path     -> /abs/path
    elif rest.startswith("///"):
        raw = rest[3:]          # sqlite:///C:/path.db    -> C:/path.db
    elif rest.startswith("//"):
        raw = rest[2:]
    else:
        raw = rest
    if raw in ("", "/", ":memory:") or raw.startswith(":memory:"):
        return None
    return Path(raw).expanduser().resolve()


def _resolve_database_url(args) -> tuple[str, Path]:
    """决定目标库 URL 与文件路径；不做真库判断（那是 `_guard_real_db` 的事）。"""
    if args.db is not None:
        path = args.db.expanduser().resolve()
        if not path.exists():
            raise ValueError(f"数据库文件不存在：{path}")
        return _sqlite_url(path), path

    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise ValueError(
            "没有目标库：请传 --db <sqlite 路径>，或先设置 DATABASE_URL。"
            "（脚本不带默认库路径，避免误对真实库执行）"
        )
    path = _url_to_path(url)
    if path is None:
        raise ValueError(f"只支持 sqlite 文件库，DATABASE_URL={url!r}")
    if not path.exists():
        raise ValueError(f"数据库文件不存在：{path}")
    return url, path


def _guard_real_db(path: Path, allow_real: bool) -> None:
    """已知真实库默认拒绝；--allow-real 才放行。"""
    if allow_real or path.name not in _REAL_DB_NAMES:
        return
    raise ValueError(
        f"目标 {path} 看起来是真实库（文件名 {path.name}）。\n"
        "回填请只对副本执行（先 VACUUM INTO 一份临时副本）；"
        "确需对真实库执行时显式加 --allow-real。"
    )


def _project_line(project) -> str:
    title = str(getattr(project, "title", "") or "").strip()
    return f"项目 {project.id}" + (f"（{title}）" if title else "")


def _print_project(project, result: dict) -> None:
    """打印一个项目的处置计划（每组一行；合并/变更组展开细节）。"""
    # 单一实体且没有既有卡的组只是「同步时本来就会建卡」的候选，全部打印会把
    # 全库预演刷成几千行；它们只计数，不逐条列。
    quiet_groups = [
        entry for entry in result["candidates"]
        if entry.get("main_card_id") is None
        and len(entry.get("entity_ids") or []) <= 1
        and not entry.get("merge_reason")
    ]
    quiet_ids = {id(entry) for entry in quiet_groups}
    print(
        f"{_project_line(project)}：组 {result['groups']} / 候选 {len(result['candidates'])} / "
        f"{'已更新' if not result['dry_run'] else '计划更新'} {result['updated'] if not result['dry_run'] else result['would_update']} 张 / "
        f"跳过 {result['skipped']} / 待人工确认禁用 {len(result['would_disable'])} 张"
        + (f" / 无卡单实体组 {len(quiet_groups)}（未逐条列出）" if quiet_groups else "")
    )
    disable_by_card = {
        item["card_id"]: item for item in result["would_disable"]
    }
    for entry in result["candidates"]:
        if id(entry) in quiet_ids:
            continue
        name = entry["canonical_name"]
        names = "、".join(entry["names"])
        main = entry.get("main_card_id")
        if main is None:
            print(f"  组[{name}] 成员={names} → 无可用主卡（{entry.get('reason', '')}）")
            continue
        state = "有更新" if entry["changed"] else "无变化"
        print(
            f"  组[{name}] 成员={names} ids={entry['entity_ids']} "
            f"归并={entry['merge_reason'] or '单实体'} "
            f"owner={entry['owner'] or '（空）'} → 主卡 #{main} {entry['main_card_title']}（{state}）"
        )
        if entry["owner_conflicts"]:
            print(
                f"      冲突持有者：{'、'.join(entry['owner_conflicts'])}"
                f"（主卡原 owner：{entry['owner_before'] or '（空）'}）"
            )
        if entry["notes_added"]:
            print(f"      备注追加：{'；'.join(entry['notes_added'])}")
        for duplicate_id in entry["duplicate_card_ids"]:
            detail = disable_by_card.get(duplicate_id)
            if detail:
                print(
                    f"      重复卡 #{duplicate_id} {detail['title']} —— "
                    f"待人工确认禁用（{detail['reason']}）"
                )
            else:
                print(f"      重复卡 #{duplicate_id} —— 保留（无系统导入标记）")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--project-id", type=int, default=None,
                        help="只处理这个项目；不传 = 全部项目")
    parser.add_argument("--apply", action="store_true",
                        help="实际写入（默认只预演）")
    parser.add_argument("--allow-real", action="store_true",
                        help="允许以已知真实库为目标（默认拒绝）")
    parser.add_argument("--db", type=Path, default=None,
                        help="SQLite 文件路径；给定时拼成 sqlite:/// URL")
    args = parser.parse_args(argv)

    try:
        url, path = _resolve_database_url(args)
        _guard_real_db(path, args.allow_real)
    except ValueError as exc:
        print(f"拒绝执行：{exc}", file=sys.stderr)
        return 2

    # 必须在 import app.db 之前覆盖：模块级 engine 在导入时就按该 URL 建好。
    os.environ["DATABASE_URL"] = url

    from app.db import SessionLocal, engine as app_engine
    from app.generation.story_cards import resolve_item_cards
    from app.models import Project

    bound = _url_to_path(str(app_engine.url))
    if bound != path:
        print(
            f"拒绝执行：app.db 的 engine 指向 {bound}，与目标 {path} 不一致"
            "（DATABASE_URL 没有在导入前生效？）",
            file=sys.stderr,
        )
        return 2

    db = SessionLocal()
    try:
        if args.project_id is not None:
            project = db.get(Project, args.project_id)
            if project is None:
                print(f"项目 {args.project_id} 不存在", file=sys.stderr)
                return 1
            projects = [project]
        else:
            projects = db.query(Project).order_by(Project.id.asc()).all()

        totals = {
            "projects": 0, "groups": 0, "candidates": 0, "updated": 0,
            "would_update": 0, "skipped": 0, "would_disable": 0,
        }
        for project in projects:
            result = resolve_item_cards(db, project, dry_run=not args.apply)
            if result["groups"] or result["candidates"]:
                _print_project(project, result)
            totals["projects"] += 1
            totals["groups"] += result["groups"]
            totals["candidates"] += len(result["candidates"])
            totals["updated"] += result["updated"]
            totals["would_update"] += result["would_update"]
            totals["skipped"] += result["skipped"]
            totals["would_disable"] += len(result["would_disable"])

        if args.apply:
            db.commit()
            print(
                f"已写入并提交：项目 {totals['projects']}，组 {totals['groups']}，"
                f"更新 {totals['updated']} 张卡，跳过 {totals['skipped']} 组，"
                f"待人工确认禁用 {totals['would_disable']} 张（本次未禁用任何卡）"
            )
        else:
            print(
                f"预演（未写入；加 --apply 落地）：项目 {totals['projects']}，"
                f"组 {totals['groups']}，计划更新 {totals['would_update']} 张卡，"
                f"跳过 {totals['skipped']} 组，"
                f"待人工确认禁用 {totals['would_disable']} 张（预演不改库）"
            )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
