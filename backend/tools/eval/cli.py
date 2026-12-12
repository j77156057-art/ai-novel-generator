# -*- coding: utf-8 -*-
"""自适应叙事评估 CLI。

用法（仓库根目录）：
    python -m backend.tools.eval analyze --book <txt> --title <书名>
    python -m backend.tools.eval evolve --book <txt> --title <书名> --approve
    python -m backend.tools.eval list
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

#: 报告默认落在系统临时目录（不写死盘符，换机器/CI 都能用）。
_DEFAULT_OUT = Path(tempfile.gettempdir())

BACKEND = Path(__file__).resolve().parents[2]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.eval.analyzer import read_text, split_chapters  # noqa: E402
from app.eval.consolidation import consolidate  # noqa: E402
from app.eval.evolution import (  # noqa: E402
    adopt_profile,
    analyze_book,
    evolve_book,
    render_profile_markdown,
)
from app.eval.lens_registry import LensRegistry  # noqa: E402
from app.eval.schemas import BookProfile  # noqa: E402


def _provider():
    from app.db import SessionLocal
    from app.routers.settings import load_persisted_llm_config
    from app.llm.registry import get_provider_registry

    db = SessionLocal()
    try:
        load_persisted_llm_config(db)
    finally:
        db.close()
    return get_provider_registry().get("assistant")


def cmd_analyze(args) -> int:
    text = read_text(args.book)
    provider = _provider()
    profile, usage = analyze_book(
        provider, text, args.title or Path(args.book).stem,
        key_limit=args.key_chapters,
        max_patterns=args.max_patterns,
        max_lenses=args.max_lenses,
    )
    out = Path(args.out) if args.out else _DEFAULT_OUT / f"{profile.title}-eval.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_profile_markdown(profile), encoding="utf-8")
    json_path = out.with_suffix(".json")
    json_path.write_text(
        json.dumps(profile.to_dict(), ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"模式：{len(profile.patterns)}；候选镜头：{len(profile.lenses)}")
    print(f"高信号章：{profile.key_chapters}")
    print(f"调用：{usage['calls']}；tokens：{usage['prompt_tokens']}/{usage['completion_tokens']}")
    print(f"报告：{out}")
    print(f"JSON：{json_path}")
    return 0


def cmd_evolve(args) -> int:
    text = read_text(args.book)
    provider = _provider()
    registry = LensRegistry(args.registry)
    result = evolve_book(
        provider, text, args.title or Path(args.book).stem, registry,
        approve=args.approve,
        key_limit=args.key_chapters,
        max_patterns=args.max_patterns,
        max_lenses=args.max_lenses,
    )
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


def cmd_adopt(args) -> int:
    payload = json.loads(Path(args.profile).read_text(encoding="utf-8"))
    profile = BookProfile.from_dict(payload)
    registry = LensRegistry(args.registry)
    result = adopt_profile(
        profile, registry, approve=args.approve)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


def cmd_consolidate(args) -> int:
    profiles = [
        BookProfile.from_dict(
            json.loads(Path(path).read_text(encoding="utf-8")))
        for path in args.profile
    ]
    texts: dict[str, str] = {}
    for path in args.book:
        item = Path(path)
        texts[item.stem] = read_text(path)

    books: dict[str, tuple[list, list[int]]] = {}
    for profile in profiles:
        text = texts.get(profile.title)
        if text is None:
            for stem, candidate in texts.items():
                if profile.title in stem or stem in profile.title:
                    text = candidate
                    break
        if text is None:
            print(f"跳过验证：找不到《{profile.title}》对应的 --book",
                  file=sys.stderr)
            continue
        books[profile.title] = (split_chapters(text), profile.key_chapters)
    if len(books) < 2:
        print("至少需要两本可验证的书（--profile 与 --book 对应）",
              file=sys.stderr)
        return 2

    provider = _provider()
    registry = LensRegistry(args.registry)
    out = Path(args.out) if args.out else (
        _DEFAULT_OUT / "crossbook-lenses.md")
    if registry.path.resolve() == out.with_suffix(".json").resolve():
        print("--registry 不能与 --out 的 .json 同路径（报告会覆盖 Registry）",
              file=sys.stderr)
        return 2
    result = consolidate(
        provider, profiles, books, registry,
        approve=args.approve,
        max_lenses=args.max_lenses,
        per_book=args.per_book,
    )
    if "error" in result:
        print(result["error"], file=sys.stderr)
        return 1

    patterns = {}
    for profile in profiles:
        for pattern in profile.patterns:
            patterns.setdefault(pattern.name, pattern)
    merged = BookProfile(
        title="跨书镜头：" + " / ".join(item.title for item in profiles),
        chapters=sum(item.chapters for item in profiles),
        chars=sum(item.chars for item in profiles),
        patterns=list(patterns.values()),
        lenses=result["lenses"],
        notes=[
            f"支持书：{'、'.join(item.title for item in profiles)}",
            f"每条镜头至少 {2} 本书支持",
            f"调用：{result['usage']['calls']}",
            f"采纳：{len(result['adopted'])}；候选：{len(result['candidates'])}；"
            f"拒绝：{len(result['rejected'])}",
        ],
    )
    out = Path(args.out) if args.out else (
        _DEFAULT_OUT / "crossbook-lenses.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_profile_markdown(merged), encoding="utf-8")
    json_path = out.with_suffix(".json")
    json_path.write_text(json.dumps({
        "profiles": [item.title for item in profiles],
        "adopted": result["adopted"],
        "candidates": result["candidates"],
        "rejected": result["rejected"],
        "usage": result["usage"],
        "profile": merged.to_dict(),
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"跨书镜头：{len(merged.lenses)}；采纳 {len(result['adopted'])}"
          f"；候选 {len(result['candidates'])}；拒绝 {len(result['rejected'])}")
    for lens in merged.lenses:
        print(f"- {lens.name}｜win={lens.win_rate}｜覆盖={lens.coverage}"
              f"｜{lens.book_win_rates}")
    print(f"调用：{result['usage']['calls']}；"
          f"tokens：{result['usage']['prompt_tokens']}/"
          f"{result['usage']['completion_tokens']}")
    print(f"报告：{out}")
    print(f"JSON：{json_path}")
    return 0


def cmd_report(args) -> int:
    """把 Registry 的累计状态渲染成一份可读报告（不调用模型）。"""
    registry = LensRegistry(args.registry)
    registry.load()
    profile = BookProfile(
        title=args.title or "Lens Registry",
        chapters=0,
        chars=0,
        patterns=registry.patterns,
        lenses=registry.lenses,
        notes=[
            f"active：{len(registry.active_lenses())}",
            f"candidate：{len(registry.candidate_lenses())}",
            f"rejected：{len([x for x in registry.lenses if x.status == 'rejected'])}",
            f"patterns：{len(registry.patterns)}",
        ],
    )
    out = Path(args.out) if args.out else (
        _DEFAULT_OUT / "lens-registry.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_profile_markdown(profile), encoding="utf-8")
    print(f"报告：{out}")
    return 0


def cmd_list(args) -> int:
    registry = LensRegistry(args.registry)
    print("=== active lenses ===")
    for lens in registry.active_lenses():
        print(f"- {lens.name}｜{lens.meta_level}｜win={lens.win_rate}｜{lens.question}")
    print("=== candidate lenses ===")
    for lens in registry.candidate_lenses():
        print(f"- {lens.name}｜{lens.meta_level}｜win={lens.win_rate}｜{lens.question}")
    rejected = [item for item in registry.lenses if item.status == "rejected"]
    print("=== rejected lenses ===")
    for lens in rejected:
        print(f"- {lens.name}｜win={lens.win_rate}｜"
              f"{'；'.join(lens.rejection_reasons)}")
    print("=== patterns ===")
    for pattern in registry.patterns:
        print(f"- {pattern.name}｜{pattern.function[:60]}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eval", description="自适应叙事评估")
    sub = parser.add_subparsers(dest="command", required=True)

    analyze = sub.add_parser("analyze", help="分析一本书，产出模式与候选镜头")
    analyze.add_argument("--book", required=True)
    analyze.add_argument("--title", default="")
    analyze.add_argument("--out", default="")
    analyze.add_argument("--key-chapters", type=int, default=12)
    analyze.add_argument("--max-patterns", type=int, default=20)
    analyze.add_argument("--max-lenses", type=int, default=5)
    analyze.set_defaults(func=cmd_analyze)

    evolve = sub.add_parser("evolve", help="分析并写入 Lens Registry")
    evolve.add_argument("--book", required=True)
    evolve.add_argument("--title", default="")
    evolve.add_argument("--registry", default="")
    evolve.add_argument("--approve", action="store_true",
                        help="通过门禁的镜头直接设为 active（默认 candidate）")
    evolve.add_argument("--key-chapters", type=int, default=12)
    evolve.add_argument("--max-patterns", type=int, default=20)
    evolve.add_argument("--max-lenses", type=int, default=5)
    evolve.set_defaults(func=cmd_evolve)

    listing = sub.add_parser("list", help="查看 Registry")
    listing.add_argument("--registry", default="")
    listing.set_defaults(func=cmd_list)

    adopt = sub.add_parser("adopt", help="从 analyze 的 JSON 采纳镜头/模式")
    adopt.add_argument("--profile", required=True)
    adopt.add_argument("--registry", default="")
    adopt.add_argument("--approve", action="store_true",
                       help="通过门禁的镜头直接设为 active")
    adopt.set_defaults(func=cmd_adopt)

    merge = sub.add_parser(
        "consolidate", help="跨书归纳镜头，逐书验证后写入 Registry")
    merge.add_argument("--profile", action="append", required=True,
                       help="analyze 产出的 JSON，可重复传多本")
    merge.add_argument("--book", action="append", required=True,
                       help="与 profile 对应的 txt，可重复传多本")
    merge.add_argument("--registry", default="")
    merge.add_argument("--out", default="")
    merge.add_argument("--max-lenses", type=int, default=3)
    merge.add_argument("--per-book", type=int, default=3,
                       help="每本书验证几对章节")
    merge.add_argument("--approve", action="store_true",
                       help="通过门禁的镜头直接设为 active")
    merge.set_defaults(func=cmd_consolidate)

    report = sub.add_parser("report", help="把 Registry 累计状态渲染成报告")
    report.add_argument("--registry", default="")
    report.add_argument("--out", default="")
    report.add_argument("--title", default="")
    report.set_defaults(func=cmd_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
