# -*- coding: utf-8 -*-
"""蒸馏产物打包：把已有结构化档案整理成可提交的 md 数据包。

设计纪律（2026-12-05 多 Agent 分化）：
- **文件系统是唯一真相**：`artifacts/{project_id}/distill/v{n}/` 下的 md 与
  `manifest.json` 为准；`DistillArtifact` 表只存版本、路径、manifest 与审核回执。
- **不新增 LLM 调用**：数据源全是已经花过额度算出来的产物——
  `book_digests`（timeline / characters / reactions）→ 总纲 / 时间线 / 人物卡；
  `project.style_narrative`（13 维规则 + 禁忌）→ 文风规则 / 证据索引；
  `project.outline` → 小纲。
- 缺失就如实写「（缺失）」，交给审核 Agent 判 MISSING_DATA，不伪造内容。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.models import BookDigest, DistillArtifact, Project
from app.style.narrative import FORBIDDEN_DIMENSIONS, NARRATIVE_DIMENSIONS

#: 包根目录：项目根/artifacts（可用 ARTIFACT_DIR 覆盖，便于部署到外置盘）。
ARTIFACT_ROOT = Path(__file__).resolve().parents[3] / "artifacts"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _safe_name(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]', "_", str(name or "")).strip()
    return cleaned or "未命名"


def _active_digest(db, novel_id: int | None):
    if novel_id is None:
        return None
    return db.scalars(
        select(BookDigest)
        .where(BookDigest.novel_id == novel_id, BookDigest.status == "active")
        .order_by(BookDigest.created_at.desc())
    ).first()


def _narrative_rules(narrative) -> list[tuple[str, str, int | None]]:
    """`style_narrative` → [(维度, 规则文本, 章节号)]。

    真实档案形状是 `{"rules": {维度: [条目]}, ...}`；旧/精简形状是扁平
    `{维度: [条目]}`。不先取 `rules` 子键，几千条规则会被静默漏掉
    （实测文风规则.md 只剩 65 字节）。
    """
    out: list[tuple[str, str, int | None]] = []
    if not isinstance(narrative, dict):
        return out
    source = narrative.get("rules")
    if not isinstance(source, dict):
        source = narrative
    for dim, items in source.items():
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, str):
                out.append((str(dim), item, None))
            elif isinstance(item, dict):
                text = item.get("rule") or item.get("text") or item.get("value")
                if text:
                    chapter = item.get("evidence_chapter_no") or item.get("chapter_no")
                    out.append((str(dim), str(text), chapter))
    return out


def _reverse_outline_lines(timeline) -> list[str]:
    """从摘要时间线按章归纳出**参考书的逆向小纲**。

    不用 `project.outline`——那是当前项目自己的大纲，不是参考语料。
    每章取最多 3 条关键事件，保持章节顺序。
    """
    by_chapter: dict[int, list[str]] = {}
    for row in timeline or []:
        chapter = row.get("chapter_no")
        text = _timeline_line(row)
        if chapter is None or not text:
            continue
        try:
            key = int(chapter)
        except (TypeError, ValueError):
            continue
        by_chapter.setdefault(key, []).append(text)
    lines: list[str] = []
    for chapter in sorted(by_chapter):
        # 事件本身自带句号，拼进同一行前先剥掉，避免出现「。；」双标点。
        events = [t.rstrip("。！？!?；;，,、") for t in by_chapter[chapter][:3]]
        events = [t for t in events if t]
        if events:
            lines.append(f"第{chapter}章：" + "；".join(events) + "。")
    return lines


def _timeline_line(row: dict) -> str:
    return row.get("event") or row.get("summary") or row.get("text") or ""


#: 可安全并入主名的称谓后缀。**不含**姐姐/哥哥/父亲等亲属词——
#: 「路远的姐姐」是另一个人，不能并进「路远」。
_ALIAS_SUFFIXES = frozenset({
    "师兄", "师姐", "师弟", "师妹", "长老", "族长", "道长", "道人",
    "学姐", "学妹", "老师", "先生", "女士", "前辈", "大人", "仙子",
    "大仙", "姑娘", "公子", "夫人", "老板", "师父", "师傅",
})


def _character_canon(characters) -> dict[str, str]:
    """别名 → 主名映射：只认「X」与「X+称谓」这种前缀关系。"""
    names = sorted({c.get("name") for c in characters if c.get("name")}, key=len)
    canon: dict[str, str] = {}
    for name in names:
        for short in names:
            if short == name or len(short) >= len(name) or not name.startswith(short):
                continue
            if name[len(short):] in _ALIAS_SUFFIXES:
                canon[name] = short
                break
    return canon


def _merge_characters(characters) -> tuple[list[dict], dict[str, str]]:
    """合并同一角色的别名卡，保留信息更全的一条。"""
    canon = _character_canon(characters)
    merged: dict[str, dict] = {}
    order: list[str] = []
    for item in characters:
        name = item.get("name")
        key = canon.get(name, name)
        if key not in merged:
            # 主名强制用 key：先出现的可能是别名条（宁清师兄），不能让它当卡名。
            merged[key] = {**item, "name": key}
            order.append(key)
        else:
            for field in ("role", "arc"):
                if not merged[key].get(field) and item.get(field):
                    merged[key][field] = item[field]
    return [merged[key] for key in order], canon


def pack_distill_artifact(
    db,
    project: Project,
    *,
    novel_id: int | None = None,
    run_id: int | None = None,
) -> DistillArtifact:
    """把项目现有蒸馏产物打包成带版本号与 manifest 的 md 数据包。"""
    digest = _active_digest(db, novel_id)
    payload = (digest.payload or {}) if digest is not None else {}
    timeline = list(payload.get("timeline") or [])
    characters = list(payload.get("characters") or [])
    characters_raw = len(characters)
    characters, canon = _merge_characters(characters)
    reactions = list(payload.get("reactions") or [])
    rules = _narrative_rules(project.style_narrative)
    reverse_outline = _reverse_outline_lines(timeline)

    prev = db.scalars(
        select(DistillArtifact.version)
        .where(DistillArtifact.project_id == project.id)
        .order_by(DistillArtifact.version.desc())
    ).first()
    version = int(prev or 0) + 1
    root = ARTIFACT_ROOT / str(project.id) / "distill" / f"v{version}"
    (root / "人物卡").mkdir(parents=True, exist_ok=True)

    files_meta: list[dict] = []

    def _write(rel: str, content: str) -> None:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        files_meta.append({
            "path": rel,
            "chars": len(content),
            "evidence_refs": len(re.findall(r"第\d+章", content)),
        })

    # —— 总纲：主线时间线 + 主要人物 + 小纲摘要 ——
    master = [
        "# 总纲",
        "",
        f"> 来源：raw_novel #{novel_id} · 蒸馏任务 #{run_id} · v{version}",
        "",
        "## 主线时间线",
    ]
    if timeline:
        for row in timeline:
            chapter = row.get("chapter_no")
            when = row.get("in_story_time") or ""
            prefix = f"第{chapter}章" + (f"（{when}）" if when else "")
            master.append(f"- {prefix}：{_timeline_line(row)}")
    else:
        master.append("- （缺失：book_digest.timeline 为空）")
    master += ["", "## 主要人物"]
    if characters:
        for item in characters:
            master.append(
                f"- **{item.get('name') or '未命名'}**（{item.get('role') or ''}）："
                f"{item.get('arc') or ''}"
            )
    else:
        master.append("- （缺失：book_digest.characters 为空）")
    master += ["", "## 逆向小纲（参考书按章归纳）"]
    if reverse_outline:
        # 总纲只放前 20 章概览，完整版在 小纲.md。
        master.extend(f"- {line}" for line in reverse_outline[:20])
        if len(reverse_outline) > 20:
            master.append(f"- ……其余 {len(reverse_outline) - 20} 章见 小纲.md")
    else:
        master.append("- （缺失：book_digest.timeline 为空，无法生成逆向小纲）")
    _write("总纲.md", "\n".join(master))

    # —— 时间线 ——
    tl = ["# 时间线", "", "| 序号 | 章节 | 故事内时间 | 事件 |", "|---|---|---|---|"]
    for row in timeline:
        tl.append(
            f"| {row.get('seq', '')} | {row.get('chapter_no', '')} | "
            f"{row.get('in_story_time', '')} | {_timeline_line(row)} |"
        )
    if not timeline:
        tl.append("| - | - | - | （缺失） |")
    _write("时间线.md", "\n".join(tl))

    # —— 逆向小纲（参考书章节事实归纳，不是项目大纲） ——
    if reverse_outline:
        _write("小纲.md", "\n".join(
            ["# 逆向小纲", "",
             "> 来源：参考书事实时间线按章归纳，不是项目自己的大纲。", ""]
            + [f"- {line}" for line in reverse_outline]))
    else:
        _write("小纲.md",
               "# 逆向小纲\n\n（缺失：book_digest.timeline 为空，无法生成）\n")

    # —— 人物卡 ——
    seen: set[str] = set()
    for item in characters:
        name = item.get("name") or "未命名"
        safe = _safe_name(name)
        if safe in seen:
            continue
        seen.add(safe)
        body = [
            "---",
            f"name: {name}",
            f"role: {item.get('role') or ''}",
            "---",
            "",
            f"# {name}",
            "",
            "## 身份",
            item.get("role") or "（缺失）",
            "",
            "## 弧线",
            item.get("arc") or "（缺失）",
            "",
            "## 反应模式",
        ]
        rows = [
            r for r in reactions
            if canon.get(r.get("character"), r.get("character")) == name
        ]
        if rows:
            for row in rows:
                body.append(
                    f"- 触发：{row.get('trigger') or ''} → 反应："
                    f"{row.get('reaction') or row.get('response') or ''}"
                )
        else:
            body.append("- （缺失）")
        _write(f"人物卡/{safe}.md", "\n".join(body))

    # —— 文风规则 ——
    by_dim: dict[str, list[tuple[str, int | None]]] = {}
    for dim, rule, chapter in rules:
        by_dim.setdefault(dim, []).append((rule, chapter))
    style_md = ["# 文风规则", ""]
    max_per_dim = 300
    for dim in list(NARRATIVE_DIMENSIONS) + list(FORBIDDEN_DIMENSIONS):
        items = by_dim.get(dim)
        if not items:
            continue
        style_md.append(f"## {dim}（{len(items)} 条）")
        for rule, chapter in items[:max_per_dim]:
            suffix = f"〔第{chapter}章〕" if chapter else ""
            style_md.append(f"- {rule}{suffix}")
        if len(items) > max_per_dim:
            style_md.append(f"- （其余 {len(items) - max_per_dim} 条见蒸馏档案）")
        style_md.append("")
    if len(style_md) <= 2:
        style_md.append("- （缺失：project.style_narrative 为空）")
    _write("文风规则.md", "\n".join(style_md))

    # —— 证据索引 ——
    index = ["# 证据索引", "", "| 来源 | 位置 | 内容摘要 |", "|---|---|---|"]
    for dim, rule, chapter in rules[:800]:
        index.append(f"| {dim} | 第{chapter}章 | {rule[:60]} |")
    if len(rules) > 800:
        index.append(f"| —— | —— | 其余 {len(rules) - 800} 条规则见蒸馏档案 |")
    for row in timeline:
        index.append(
            f"| 时间线 | 第{row.get('chapter_no', '')}章 | "
            f"{_timeline_line(row)[:60]} |"
        )
    _write("证据索引.md", "\n".join(index))

    manifest = {
        "schema": "distill_artifact_v1",
        "version": version,
        "project_id": project.id,
        "novel_id": novel_id,
        "distill_run_id": run_id,
        "created_at": _utcnow().isoformat(),
        "source": {
            "digest_id": getattr(digest, "id", None),
            "narrative_rules": len(rules),
            "timeline": len(timeline),
            "characters": len(characters),
            "characters_raw": characters_raw,
            "reactions": len(reactions),
            "reverse_outline": len(reverse_outline),
        },
        "files": files_meta,
    }
    manifest_path = root / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    row = DistillArtifact(
        project_id=project.id,
        distill_run_id=run_id,
        novel_id=novel_id,
        version=version,
        path=str(root),
        manifest_path=str(manifest_path),
        manifest=manifest,
        status="reviewing",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row
