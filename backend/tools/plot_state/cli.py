# -*- coding: utf-8 -*-
"""剧情状态审计命令行。

用法（仓库根目录）：
    python -m backend.tools.plot_state audit --project 50
    python -m backend.tools.plot_state check --project 50
    python -m backend.tools.plot_state audit-json --outline <提案.json>

`audit` 只报告；`check` 按契约返回非 0。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.environ.setdefault(
    "DATABASE_URL", f"sqlite:///{(BACKEND / 'novel_dev.db').as_posix()}")

from app.db import SessionLocal  # noqa: E402
from app.models import Project  # noqa: E402
from app.plot_state import (  # noqa: E402
    CATEGORY_LABELS,
    audit_blocks,
    audit_events,
    audit_outline,
    find_procedural_runs,
)

EXIT_PASS = 0
EXIT_WARN = 1


def _load_project(project_id: int) -> list[str]:
    db = SessionLocal()
    try:
        project = db.get(Project, project_id)
        if project is None:
            raise SystemExit(f"项目不存在：{project_id}")
        return [str(item) for item in (project.outline or [])]
    finally:
        db.close()


def _load_json_events(path: str) -> list[dict] | None:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("events"), list):
        return [row for row in data["events"] if isinstance(row, dict)]
    return None


def _load_json_texts(path: str) -> list[str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("outline"), list):
        return [str(item) for item in data["outline"]]
    if isinstance(data, dict) and isinstance(data.get("events"), list):
        return [
            f"第{row.get('chapter')}章《{row.get('title') or ''}》："
            f"{row.get('summary') or ''}"
            for row in data["events"] if isinstance(row, dict)
        ]
    if isinstance(data, list):
        return [str(item) for item in data]
    raise SystemExit("JSON 需要包含 outline 数组或 events 数组")


def _print_report(report) -> None:
    summary = report.summary()
    print(f"章数：{summary['total']}")
    print(f"平均状态类别/章：{summary['avg_categories']}")
    print(f"平均核心状态/章：{summary['avg_core_categories']}")
    print(f"0 状态变化：{summary['zero']}（{summary['zero_pct']}%）")
    print(f"≥3 类状态：{summary['ge3']}（{summary['ge3_pct']}%）")
    print(f"含核心状态：{summary['core']}（{summary['core_pct']}%）")
    print(f"流程章（仅资源/期限/地点）：{summary['procedural_only']}（{summary['procedural_pct']}%）")
    print("类别覆盖率：")
    for label, value in summary["rates"].items():
        print(f"  {label}: {value}%")
    runs = find_procedural_runs(report)
    if runs:
        print("连续流程章：")
        for run in runs[:10]:
            print(f"  第{run['start']}–{run['end']}章（{run['length']} 章）")


def cmd_audit(args) -> int:
    outline = _load_project(args.project)
    report = audit_outline(outline)
    _print_report(report)
    if args.json:
        Path(args.json).write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"JSON：{args.json}")
    return EXIT_PASS


def cmd_audit_json(args) -> int:
    events = _load_json_events(args.outline)
    report = (
        audit_events(events) if events is not None
        else audit_outline(_load_json_texts(args.outline))
    )
    _print_report(report)
    if args.json:
        Path(args.json).write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"JSON：{args.json}")
    return EXIT_PASS


def _evaluate_check(report, args) -> int:
    _print_report(report)
    runs = find_procedural_runs(report)
    problems: list[str] = []
    if report.avg_categories < args.min_avg:
        problems.append(f"平均状态类别 {report.avg_categories} < {args.min_avg}")
    if report.avg_core_categories < args.min_core_avg:
        problems.append(
            f"平均核心状态 {report.avg_core_categories} < {args.min_core_avg}")
    if report.core_pct < args.min_core:
        problems.append(f"核心状态覆盖 {report.core_pct}% < {args.min_core}%")
    if report.zero_pct > args.max_zero:
        problems.append(f"0 状态章 {report.zero_pct}% > {args.max_zero}%")
    if report.procedural_pct > args.max_procedural:
        problems.append(f"流程章 {report.procedural_pct}% > {args.max_procedural}%")
    if runs:
        problems.append(f"存在 {len(runs)} 段连续流程章")
    if getattr(args, "strict_blocks", False):
        blocks = audit_blocks(report)
        failed = [block for block in blocks if not block["ok"]]
        if failed:
            problems.append(f"{len(failed)}/{len(blocks)} 个 10 章块未达标")
            for block in failed[:5]:
                print(
                    f"  块 {block['start']}-{block['end']}："
                    + "；".join(block["failures"])
                )
    if problems:
        print("CHECK：不通过")
        for problem in problems:
            print(f"  - {problem}")
        return EXIT_WARN
    print("CHECK：通过")
    return EXIT_PASS


def cmd_check(args) -> int:
    outline = _load_project(args.project)
    return _evaluate_check(audit_outline(outline), args)


def cmd_check_json(args) -> int:
    events = _load_json_events(args.outline)
    report = (
        audit_events(events) if events is not None
        else audit_outline(_load_json_texts(args.outline))
    )
    return _evaluate_check(report, args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="plot-state", description="剧情状态审计")
    subparsers = parser.add_subparsers(dest="command", required=True)

    audit = subparsers.add_parser("audit", help="审计项目章纲（只读）")
    audit.add_argument("--project", type=int, required=True)
    audit.add_argument("--json", help="报告输出 JSON")
    audit.set_defaults(func=cmd_audit)

    audit_json = subparsers.add_parser("audit-json", help="审计提案 JSON（只读）")
    audit_json.add_argument("--outline", required=True, help="含 outline/events 的 JSON")
    audit_json.add_argument("--json", help="报告输出 JSON")
    audit_json.set_defaults(func=cmd_audit_json)

    check = subparsers.add_parser("check", help="按契约检查项目章纲")
    check.add_argument("--project", type=int, required=True)
    _add_check_args(check)
    check.set_defaults(func=cmd_check)

    check_json = subparsers.add_parser("check-json", help="按契约检查提案 JSON")
    check_json.add_argument("--outline", required=True, help="含 outline/events 的 JSON")
    _add_check_args(check_json)
    check_json.set_defaults(func=cmd_check_json)
    return parser


def _add_check_args(parser) -> None:
    parser.add_argument("--min-avg", type=float, default=3.0)
    parser.add_argument("--min-core-avg", type=float, default=2.0)
    parser.add_argument("--min-core", type=float, default=60.0)
    parser.add_argument("--max-zero", type=float, default=10.0)
    parser.add_argument("--max-procedural", type=float, default=20.0)
    parser.add_argument("--strict-blocks", action="store_true",
                        help="额外检查每 10 章的关系/知识/目标/反转配额")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_WARN
