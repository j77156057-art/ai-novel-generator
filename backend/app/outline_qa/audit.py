# -*- coding: utf-8 -*-
"""章纲语义审计（只读）。

定位：在确定性检查之外，找出「同一事件换说法」「整章无新信息」这类
语义重复。只读：不写数据库；调用方负责决定是否把问题交给 C3 去重。

成本控制：
- 分块审计，前后带上下文；
- 只保留 high / medium；
- 以「提示词内容哈希」为键缓存，内容未变不重复调用模型。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from app.outline_qa.schemas import QAIssue

PROMPT_VERSION = "audit-v1"
DEFAULT_CHUNK_SIZE = 100
DEFAULT_OVERLAP = 5
DEFAULT_SEVERITIES = ("high", "medium")

SYSTEM = (
    "你是网文责编，专门做「去水」审稿。宁缺毋滥：只有能指出具体重复/"
    "无推进证据时才标记。只输出 JSON，不要解释、不要 Markdown。"
)

_ALLOWED_TYPES = {
    "filler", "repetitive", "timeline", "character", "plot_hole",
    "semantic_duplicate",
}


def _parse_json_object(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON 对象")
    return json.loads(text[start:end + 1])


def build_audit_prompt(
    title: str,
    outline: list[str],
    start: int,
    end: int,
    characters: list[dict] | None = None,
    *,
    overlap: int = DEFAULT_OVERLAP,
    max_chars: int = 180,
) -> str:
    """拼一块审计提示词；只要求模型判断 start–end 内的问题。"""
    lo = max(1, start - overlap)
    hi = min(len(outline), end + overlap)
    lines = [
        f"{str(outline[index - 1])[:max_chars]}" for index in range(lo, hi + 1)
    ]
    names = "、".join(
        str(card.get("name") or "")
        for card in (characters or [])
        if isinstance(card, dict) and card.get("name")
    )
    return "\n".join([
        f"这是《{title}》第 {start}–{end} 章的章纲（前后各带 {overlap} 章做参照）。",
        f"主要人物：{names or '未提供'}。",
        "",
        "判定标准（只标记确实有证据的）：",
        "1. filler：本章没有推进主线、人物关系或世界观，只是原地解释/闲聊/重复已知信息。",
        "2. repetitive：与相邻章高度同构，例如连续多章都是「某人来报信→陈默追问→林甜甜解释」。",
        "3. semantic_duplicate：后一章与前一章讲同一事件/同一决定，只换了说法。",
        "4. timeline：本章时间与前后章矛盾或倒退。",
        "5. character：人物动机、称呼、关系与上下文矛盾。",
        "6. plot_hole：关键因果缺失或自相矛盾。",
        "",
        "只输出 high 或 medium，不要输出 low；只标记第 "
        f"{start}–{end} 章内的问题。",
        "",
        "输出 JSON：",
        '{"issues":[{"chapter":123,"type":"filler|repetitive|semantic_duplicate|'
        'timeline|character|plot_hole","severity":"high|medium",'
        '"reason":"具体证据，30 字内","fix":"一句话改法"}]}',
        "",
        "章纲：",
        *lines,
    ])


def parse_audit_issues(
    raw: str,
    start: int,
    end: int,
    *,
    severities: tuple[str, ...] = DEFAULT_SEVERITIES,
) -> list[QAIssue]:
    """解析模型回执，过滤越界章节、未知类型与低严重度。"""
    payload = _parse_json_object(raw)
    rows = payload.get("issues")
    issues: list[QAIssue] = []
    seen: set[tuple[int, str, str]] = set()
    for item in rows if isinstance(rows, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            chapter = int(item.get("chapter"))
        except (TypeError, ValueError):
            continue
        if chapter < start or chapter > end:
            continue
        issue_type = str(item.get("type") or "").strip()
        severity = str(item.get("severity") or "").strip()
        reason = str(item.get("reason") or "").strip()
        if issue_type not in _ALLOWED_TYPES:
            continue
        if severity not in severities:
            continue
        if not reason:
            continue
        key = (chapter, issue_type, reason)
        if key in seen:
            continue
        seen.add(key)
        issues.append(QAIssue(
            chapter=chapter,
            type=issue_type,
            severity=severity,
            reason=reason,
            evidence=str(item.get("evidence") or "").strip(),
            suggestion=str(item.get("fix") or "").strip(),
            source="llm",
        ))
    return issues


class AuditCache:
    """按提示词哈希缓存审计结果；`path=None` 时只在内存里生效。"""

    def __init__(self, path: str | None = None) -> None:
        self.path = Path(path) if path else None
        self.data: dict[str, list[dict]] = {}
        self.load()

    def load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(payload, dict):
            self.data = {
                str(key): value for key, value in payload.items()
                if isinstance(value, list)
            }

    def get(self, key: str) -> list[QAIssue] | None:
        rows = self.data.get(key)
        if rows is None:
            return None
        issues: list[QAIssue] = []
        for row in rows:
            try:
                issues.append(QAIssue(**row))
            except (TypeError, ValueError):
                continue
        return issues

    def set(self, key: str, issues: list[QAIssue]) -> None:
        self.data[key] = [issue.to_dict() for issue in issues]

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False), encoding="utf-8")


def _cache_key(prompt: str) -> str:
    blob = f"{PROMPT_VERSION}\n{prompt}".encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def audit_outline(
    provider,
    title: str,
    outline: list[str],
    *,
    start: int = 1,
    end: int | None = None,
    characters: list[dict] | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
    severities: tuple[str, ...] = DEFAULT_SEVERITIES,
    cache: AuditCache | None = None,
    retries: int = 1,
) -> dict[str, Any]:
    """分块审计章纲；只读，返回问题清单与分块统计。"""
    total = len(outline)
    end = total if end is None else min(end, total)
    if start < 1 or start > end:
        raise ValueError(f"章节范围无效：{start}-{end}")
    issues: list[QAIssue] = []
    failed_chunks: list[list[int]] = []
    chunks = 0
    cached_chunks = 0

    cursor = start
    while cursor <= end:
        chunk_end = min(end, cursor + chunk_size - 1)
        prompt = build_audit_prompt(
            title, outline, cursor, chunk_end, characters, overlap=overlap)
        key = _cache_key(prompt)
        cached = cache.get(key) if cache else None
        if cached is not None:
            issues.extend(cached)
            cached_chunks += 1
            chunks += 1
            cursor = chunk_end + 1
            continue

        parsed: list[QAIssue] = []
        succeeded = False
        for attempt in range(retries + 1):
            try:
                raw = provider.chat(SYSTEM, prompt)
                parsed = parse_audit_issues(
                    raw, cursor, chunk_end, severities=severities)
                succeeded = True
                break
            except Exception:  # noqa: BLE001 —— 单块失败不拖垮整轮
                if attempt >= retries:
                    failed_chunks.append([cursor, chunk_end])
        if succeeded and cache:
            cache.set(key, parsed)
        issues.extend(parsed)
        chunks += 1
        cursor = chunk_end + 1

    return {
        "issues": issues,
        "chunks": chunks,
        "cached_chunks": cached_chunks,
        "failed_chunks": failed_chunks,
    }
