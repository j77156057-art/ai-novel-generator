# -*- coding: utf-8 -*-
"""章纲质检命令行工具（只读）。

用法（仓库根目录）：
    python -m backend.tools.outline_qa similarity --project 50
    python -m backend.tools.outline_qa audit --project 50 --from 35 --to 134
    python -m backend.tools.outline_qa dedup --project 50 --audit <audit.json>
    python -m backend.tools.outline_qa timeline --project 50 --check
    python -m backend.tools.outline_qa characters --project 50
    python -m backend.tools.outline_qa titles --project 50
    python -m backend.tools.outline_qa gate --project 50
    python -m backend.tools.outline_qa restore --project 50 --backup <快照.json> --confirm

所有命令默认只读；需要写库的归一化/去重能力在后续 C4/C3 中显式加 `--apply`。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.environ.setdefault(
    "DATABASE_URL", f"sqlite:///{(BACKEND / 'novel_dev.db').as_posix()}")

from app.db import SessionLocal  # noqa: E402
from app.models import Project  # noqa: E402
from app.outline_qa import (  # noqa: E402
    AuditCache,
    DEFAULT_BACKUP_KEEP,
    audit_outline,
    check_characters,
    check_timeline,
    check_titles,
    evaluate_gate,
    find_adjacent_duplicates,
    normalize_timeline,
    plan_dedup,
    title_stats,
)

EXIT_PASS = 0
EXIT_WARN = 1
EXIT_BLOCK = 2


def _load_project_data(project_id: int) -> tuple[list[str], dict, str]:
    db = SessionLocal()
    try:
        project = db.get(Project, project_id)
        if project is None:
            raise SystemExit(f"项目不存在：{project_id}")
        outline = project.outline if isinstance(project.outline, list) else []
        bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
        return [str(item) for item in outline], bible, str(project.title or "")
    finally:
        db.close()


def _load_project(project_id: int) -> tuple[list[str], dict]:
    outline, bible, _ = _load_project_data(project_id)
    return outline, bible


def _characters(bible: dict) -> list[dict]:
    agent = bible.get("outline_agent") if isinstance(bible.get("outline_agent"), dict) else {}
    top = [item for item in (bible.get("characters") or []) if isinstance(item, dict)]
    agent_cards = [
        item for item in (agent.get("characters") or []) if isinstance(item, dict)
    ]
    return top if len(top) >= len(agent_cards) else agent_cards


def _timeline(bible: dict) -> list[dict]:
    agent = bible.get("outline_agent") if isinstance(bible.get("outline_agent"), dict) else {}
    return [item for item in (agent.get("timeline") or []) if isinstance(item, dict)]


def _names(characters: list[dict]) -> list[str]:
    names: list[str] = []
    for card in characters:
        names.append(str(card.get("name") or ""))
        raw = card.get("aliases") or card.get("alias") or []
        if isinstance(raw, str):
            names.append(raw)
        elif isinstance(raw, (list, tuple, set)):
            names.extend(str(item) for item in raw)
    return [name.strip() for name in names if name and name.strip()]


def _resolve_range(outline: list[str], args) -> tuple[int, int]:
    start = args.from_ch or 1
    end = args.to_ch or len(outline)
    if start < 1 or end < start or end > len(outline):
        raise SystemExit(f"章节范围无效：{start}-{end}（共 {len(outline)} 章）")
    return start, end


def _in_range(issue, start: int, end: int) -> bool:
    return issue.chapter == 0 or start <= issue.chapter <= end


def _write_json(path: str, payload: dict) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"JSON：{target}")


def _payload(command: str, project_id: int, issues, metrics: dict) -> dict:
    return {
        "command": command,
        "project_id": project_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "issues": [issue.to_dict() for issue in issues],
        "metrics": metrics,
    }


def _print_issues(issues, limit: int = 20) -> None:
    if not issues:
        print("问题：0")
        return
    print(f"问题：{len(issues)}")
    for issue in issues[:limit]:
        chapter = "全书" if not issue.chapter else f"第{issue.chapter}章"
        print(f"  - {chapter} [{issue.severity}] {issue.reason}")
    if len(issues) > limit:
        print(f"  ... 另有 {len(issues) - limit} 条")


def cmd_similarity(args) -> int:
    outline, bible = _load_project(args.project)
    start, end = _resolve_range(outline, args)
    names = _names(_characters(bible))
    issues = [
        issue for issue in find_adjacent_duplicates(
            outline, threshold=args.threshold, stopwords=names)
        if start <= issue.chapter <= end
    ]
    _print_issues(issues)
    metrics = {"threshold": args.threshold, "range": [start, end]}
    if args.json_path:
        _write_json(args.json_path, _payload(
            "similarity", args.project, issues, metrics))
    return EXIT_WARN if issues else EXIT_PASS


def cmd_timeline(args) -> int:
    outline, bible = _load_project(args.project)
    start, end = _resolve_range(outline, args)
    timeline = _timeline(bible)
    issues = [
        issue for issue in check_timeline(timeline)
        if _in_range(issue, start, end)
    ]
    print(f"时间线条目：{len(timeline)}")
    _print_issues(issues)
    metrics = {"timeline": len(timeline), "range": [start, end]}
    if args.normalize_preview:
        _, changed = normalize_timeline(timeline)
        metrics["normalize_preview"] = changed
        print(f"归一化预览：将改动 {changed} 个标签（未写库）")

    applied = None
    if args.apply:
        from .timeline_io import apply_timeline_to_db

        backup_dir = args.backup_dir or str(BACKEND / "backups" / "outline-qa")
        db = SessionLocal()
        try:
            applied = apply_timeline_to_db(
                db, args.project, backup_dir=backup_dir,
                keep_backups=args.keep_backups)
        finally:
            db.close()
        metrics["apply"] = applied
        if applied.get("applied"):
            print(f"已写库：改动 {applied['changed']} 个标签；"
                  f"备份：{applied.get('backup')}")
        else:
            print("无需写库：时间线已经是单调递增。")

    if args.json_path:
        _write_json(args.json_path, _payload(
            "timeline", args.project, issues, metrics))
    if args.apply:
        return EXIT_PASS
    return EXIT_WARN if issues else EXIT_PASS


def cmd_characters(args) -> int:
    outline, bible = _load_project(args.project)
    start, end = _resolve_range(outline, args)
    characters = _characters(bible)
    candidates = [
        item.strip() for item in (args.candidates or "").split(",") if item.strip()
    ] or None
    issues = [
        issue for issue in check_characters(
            characters, candidates=candidates, outline=outline,
            min_mentions=args.min_mentions, scan_names=args.scan)
        if _in_range(issue, start, end)
    ]
    print(f"人物：{len(characters)}")
    _print_issues(issues)
    metrics = {"characters": len(characters), "range": [start, end]}
    if args.json_path:
        _write_json(args.json_path, _payload(
            "characters", args.project, issues, metrics))
    return EXIT_WARN if issues else EXIT_PASS


def cmd_titles(args) -> int:
    outline, _ = _load_project(args.project)
    start, end = _resolve_range(outline, args)
    issues = [
        issue for issue in check_titles(
            outline, max_repeat=args.max_repeat,
            max_duplicate_types=args.max_duplicate_types)
        if _in_range(issue, start, end)
    ]
    stats = title_stats(outline, max_repeat=args.max_repeat)
    print("标题统计：" + json.dumps(stats, ensure_ascii=False))
    _print_issues(issues)
    metrics = {"titles": stats, "range": [start, end]}
    if args.json_path:
        _write_json(args.json_path, _payload(
            "titles", args.project, issues, metrics))
    return EXIT_WARN if issues else EXIT_PASS


def cmd_gate(args) -> int:
    outline, bible = _load_project(args.project)
    characters = _characters(bible)
    candidates = [
        item.strip() for item in (args.candidates or "").split(",") if item.strip()
    ] or None
    prefix_outline = None
    if args.prefix_backup:
        data = json.loads(Path(args.prefix_backup).read_text(encoding="utf-8"))
        prefix_outline = data.get("outline") if isinstance(data, dict) else data
        if not isinstance(prefix_outline, list):
            raise SystemExit("--prefix-backup 需要包含 outline 数组的 JSON")
    result = evaluate_gate(
        outline, _timeline(bible), characters,
        prefix_outline=prefix_outline,
        threshold=args.threshold,
        stopwords=_names(characters),
        candidates=candidates,
        min_mentions=args.min_mentions,
        scan_names=args.scan,
        max_repeat=args.max_repeat,
        max_duplicate_types=args.max_duplicate_types,
    )
    print(f"门禁结果：{result.status}")
    print("检查：" + json.dumps(result.checks, ensure_ascii=False))
    if result.blocking:
        for reason in result.blocking:
            print(f"  BLOCK：{reason}")
    else:
        print("  BLOCK：无")
    for reason in result.warnings:
        print(f"  WARN：{reason}")
    _print_issues(result.issues)
    if args.json_path:
        payload = result.to_dict()
        payload.update({
            "command": "gate",
            "project_id": args.project,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        })
        _write_json(args.json_path, payload)
    return {"pass": EXIT_PASS, "warn": EXIT_WARN, "block": EXIT_BLOCK}[result.status]


def cmd_restore(args) -> int:
    from .restore_io import restore_from_backup

    backup_dir = args.backup_dir or str(BACKEND / "backups" / "outline-qa")
    db = SessionLocal()
    try:
        result = restore_from_backup(
            db, args.project, args.backup,
            backup_dir=backup_dir,
            confirm=args.confirm,
            keep_backups=args.keep_backups,
        )
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False))
    if not result.get("restored"):
        print("dry-run：未写库；加 --confirm 才会恢复。")
    return EXIT_PASS


def cmd_audit(args) -> int:
    outline, bible, title = _load_project_data(args.project)
    start, end = _resolve_range(outline, args)
    severities = tuple(
        item.strip() for item in (args.severity or "").split(",") if item.strip()
    )
    if not severities or not set(severities) <= {"high", "medium", "low"}:
        raise SystemExit("--severity 只接受 high,medium,low")
    characters = _characters(bible)
    cache = AuditCache(args.cache) if args.cache else None

    from app.llm.registry import get_provider_registry
    from app.routers.settings import load_persisted_llm_config

    db = SessionLocal()
    try:
        load_persisted_llm_config(db)
        provider = get_provider_registry().get("assistant")
    finally:
        db.close()

    result = audit_outline(
        provider, title, outline,
        start=start, end=end,
        characters=characters,
        chunk_size=args.chunk_size,
        overlap=args.overlap,
        severities=severities,
        cache=cache,
        retries=args.retries,
    )
    if cache:
        cache.save()
    issues = result["issues"]
    _print_issues(issues)
    print(
        f"分块：{result['chunks']}，模型调用：{result['calls']}，"
        f"缓存命中：{result['cached_chunks']}（{result['cache_hit_rate']:.0%}），"
        f"失败：{len(result['failed_chunks'])}，"
        f"tokens：{result['prompt_tokens']}/{result['completion_tokens']}，"
        f"耗时：{result['elapsed_seconds']}s"
    )
    metrics = {
        "range": [start, end],
        "chunks": result["chunks"],
        "cached_chunks": result["cached_chunks"],
        "failed_chunks": result["failed_chunks"],
        "calls": result["calls"],
        "prompt_tokens": result["prompt_tokens"],
        "completion_tokens": result["completion_tokens"],
        "total_tokens": result["total_tokens"],
        "model": result["model"],
        "elapsed_seconds": result["elapsed_seconds"],
        "cache_hit_rate": result["cache_hit_rate"],
        "severity": list(severities),
    }
    if args.json_path:
        _write_json(args.json_path, _payload(
            "audit", args.project, issues, metrics))
    if result["failed_chunks"] and not issues:
        return EXIT_BLOCK
    return EXIT_WARN if issues else EXIT_PASS


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _load_audit_issues(path: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    issues = data.get("issues") if isinstance(data, dict) else None
    if issues is None and isinstance(data, dict):
        result = data.get("result")
        if isinstance(result, dict):
            issues = result.get("issues")
    if not isinstance(issues, list):
        raise SystemExit("--audit 需要包含 issues 数组的 JSON")
    return [item for item in issues if isinstance(item, dict)]


def _load_prefix_outline(path: str) -> list[str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    prefix = data.get("outline") if isinstance(data, dict) else data
    if not isinstance(prefix, list):
        raise SystemExit("--prefix-backup 需要包含 outline 数组的 JSON")
    return [str(item) for item in prefix]


def _load_plan_proposals(path: str) -> dict[int, dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = data.get("proposals") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise SystemExit("--plan-json 需要包含 proposals 数组的 JSON")
    proposals: dict[int, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        chapter = _as_int(row.get("chapter"))
        summary = str(row.get("summary") or "").strip()
        if chapter is None or chapter < 1 or not summary:
            continue
        proposals[chapter] = {
            "title": str(row.get("title") or "").strip(),
            "summary": summary,
        }
    return proposals


def cmd_dedup(args) -> int:
    outline, bible, title = _load_project_data(args.project)
    issues = _load_audit_issues(args.audit)
    characters = _characters(bible)

    if args.plan_json:
        proposals = _load_plan_proposals(args.plan_json)
        plan = {
            "targets": [{"chapter": chapter} for chapter in sorted(proposals)],
            "proposals": proposals,
            "chunks": 0,
            "failed_batches": [],
        }
    else:
        from app.llm.registry import get_provider_registry
        from app.routers.settings import load_persisted_llm_config

        db = SessionLocal()
        try:
            load_persisted_llm_config(db)
            provider = get_provider_registry().get("assistant")
        finally:
            db.close()

        plan = plan_dedup(
            provider, title, outline, characters, issues,
            batch_size=args.batch,
            max_chapters=args.max_chapters,
            context=args.context,
        )
    proposals = plan["proposals"]
    print(
        f"目标章：{len(plan['targets'])}，提案：{len(proposals)}，"
        f"分块：{plan['chunks']}，失败批次：{len(plan['failed_batches'])}，"
        f"模型调用：{plan.get('calls', 0)}，"
        f"tokens：{plan.get('prompt_tokens', 0)}/{plan.get('completion_tokens', 0)}，"
        f"耗时：{plan.get('elapsed_seconds', 0)}s"
    )
    for chapter, proposal in sorted(proposals.items()):
        print(f"  第{chapter}章《{proposal['title'] or '沿用旧题'}》："
              f"{proposal['summary'][:80]}")

    applied: dict = {}
    mode = "apply" if args.apply else "dry-run"
    if args.apply:
        from .dedup_io import apply_dedup_to_db

        prefix = _load_prefix_outline(args.prefix_backup) if args.prefix_backup else None
        backup_dir = args.backup_dir or str(BACKEND / "backups" / "outline-qa")
        db = SessionLocal()
        try:
            applied = apply_dedup_to_db(
                db, args.project, proposals,
                backup_dir=backup_dir, prefix_outline=prefix,
                keep_backups=args.keep_backups)
        finally:
            db.close()
        print(f"已应用：{len(applied.get('applied') or [])} 章；"
              f"跳过：{len(applied.get('skipped') or [])}；"
              f"备份：{applied.get('backup')}")
    else:
        print("dry-run：未写库；加 --apply 才会落库。")

    payload = {
        "command": "dedup",
        "project_id": args.project,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "targets": [target["chapter"] for target in plan["targets"]],
        "proposals": [
            {"chapter": chapter, **proposal}
            for chapter, proposal in sorted(proposals.items())
        ],
        "chunks": plan["chunks"],
        "failed_batches": plan["failed_batches"],
        "calls": plan.get("calls", 0),
        "prompt_tokens": plan.get("prompt_tokens", 0),
        "completion_tokens": plan.get("completion_tokens", 0),
        "total_tokens": plan.get("total_tokens", 0),
        "model": plan.get("model", ""),
        "elapsed_seconds": plan.get("elapsed_seconds", 0.0),
        "result": applied,
    }
    if args.json_path:
        _write_json(args.json_path, payload)

    if args.apply:
        return EXIT_PASS if applied.get("applied") else EXIT_WARN
    if plan["targets"] and not proposals:
        return EXIT_WARN
    return EXIT_PASS


def _add_common(parser, *, ranges: bool = True) -> None:
    parser.add_argument("--project", type=int, required=True, help="项目 ID")
    parser.add_argument("--json", dest="json_path", help="报告输出 JSON 路径")
    if ranges:
        parser.add_argument("--from", dest="from_ch", type=int, default=1,
                            help="起始章（含）")
        parser.add_argument("--to", dest="to_ch", type=int, default=None,
                            help="结束章（含）")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="outline-qa", description="章纲确定性质检（只读）")
    subparsers = parser.add_subparsers(dest="command", required=True)

    similarity = subparsers.add_parser("similarity", help="相邻章文本相似度")
    _add_common(similarity)
    similarity.add_argument("--threshold", type=float, default=0.4)
    similarity.set_defaults(func=cmd_similarity)

    audit = subparsers.add_parser("audit", help="语义审计（调用模型，只读）")
    _add_common(audit)
    audit.add_argument("--severity", default="high,medium")
    audit.add_argument("--chunk-size", type=int, default=100)
    audit.add_argument("--overlap", type=int, default=5)
    audit.add_argument("--cache", help="审计缓存 JSON 路径")
    audit.add_argument("--retries", type=int, default=1)
    audit.set_defaults(func=cmd_audit)

    dedup = subparsers.add_parser(
        "dedup", help="按审计清单改写（默认 dry-run）")
    _add_common(dedup, ranges=False)
    dedup.add_argument("--audit", required=True,
                       help="C2 审计输出的 JSON（含 issues 数组）")
    dedup.add_argument("--plan-json",
                       help="复用已审过的 proposals JSON，不重新调用模型")
    dedup.add_argument("--batch", type=int, default=15)
    dedup.add_argument("--max-chapters", type=int, default=60)
    dedup.add_argument("--context", type=int, default=3)
    dedup.add_argument("--prefix-backup",
                       help="包含 outline 数组的备份 JSON；校验并保护前缀")
    dedup.add_argument("--backup-dir",
                       help="回滚快照目录；默认 backend/backups/outline-qa")
    dedup.add_argument("--keep-backups", type=int, default=DEFAULT_BACKUP_KEEP,
                       help="每个项目保留最近 N 份快照；0 = 不清理")
    mode = dedup.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="显式写库")
    mode.add_argument("--dry-run", action="store_true", help="只出提案（默认）")
    dedup.set_defaults(func=cmd_dedup)

    timeline = subparsers.add_parser("timeline", help="时间线回退检查")
    _add_common(timeline)
    timeline.add_argument("--check", action="store_true", help="只检查（默认行为）")
    timeline_mode = timeline.add_mutually_exclusive_group()
    timeline_mode.add_argument("--normalize-preview", action="store_true",
                               help="预览归一化会改动多少标签（不写库）")
    timeline_mode.add_argument("--apply", action="store_true",
                               help="显式写库（先备份）")
    timeline.add_argument("--backup-dir",
                          help="回滚快照目录；默认 backend/backups/outline-qa")
    timeline.add_argument("--keep-backups", type=int, default=DEFAULT_BACKUP_KEEP,
                          help="每个项目保留最近 N 份快照；0 = 不清理")
    timeline.set_defaults(func=cmd_timeline)

    characters = subparsers.add_parser("characters", help="人物档案检查")
    _add_common(characters)
    characters.add_argument("--candidates", default="",
                            help="额外扫描的候选名字，逗号分隔")
    characters.add_argument("--min-mentions", type=int, default=3)
    characters.add_argument("--scan", action="store_true",
                            help="自动扫描章纲中高频但未登记的名字")
    characters.set_defaults(func=cmd_characters)

    titles = subparsers.add_parser("titles", help="标题唯一性检查")
    _add_common(titles)
    titles.add_argument("--max-repeat", type=int, default=3)
    titles.add_argument("--max-duplicate-types", type=int, default=5)
    titles.set_defaults(func=cmd_titles)

    gate = subparsers.add_parser("gate", help="组合门禁：pass / warn / block")
    _add_common(gate, ranges=False)
    gate.add_argument("--threshold", type=float, default=0.4)
    gate.add_argument("--candidates", default="")
    gate.add_argument("--min-mentions", type=int, default=3)
    gate.add_argument("--scan", action="store_true",
                      help="自动扫描章纲中高频但未登记的名字")
    gate.add_argument("--max-repeat", type=int, default=3)
    gate.add_argument("--max-duplicate-types", type=int, default=5)
    gate.add_argument("--prefix-backup",
                      help="包含 outline 数组的备份 JSON；校验前缀不变")
    gate.set_defaults(func=cmd_gate)

    restore = subparsers.add_parser(
        "restore", help="从快照回滚章纲与 plot_bible（默认 dry-run）")
    _add_common(restore, ranges=False)
    restore.add_argument("--backup", required=True, help="快照 JSON 路径")
    restore.add_argument("--backup-dir",
                         help="恢复前快照目录；默认 backend/backups/outline-qa")
    restore.add_argument("--keep-backups", type=int, default=DEFAULT_BACKUP_KEEP,
                         help="每个项目保留最近 N 份快照；0 = 不清理")
    restore.add_argument("--confirm", action="store_true", help="确认写库")
    restore.set_defaults(func=cmd_restore)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 —— CLI 不吞异常，但要给出可读信息
        print(f"错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_BLOCK
