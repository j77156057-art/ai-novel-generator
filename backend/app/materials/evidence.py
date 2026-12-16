"""Small, deterministic HTML evidence extractor for researched material.

This module intentionally has no network or model dependency.  It turns a fetched
HTML document into a bounded, reviewable text projection.  The projection is safe
to place in a prompt as evidence because navigation, scripts, forms, and other
page chrome are never included.
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
from datetime import datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit


MAX_TEXT_CHARS = 120_000
MAX_EXCERPT_CHARS = 1_600
MAX_EVIDENCE_PASSAGES = 4
MAX_EVIDENCE_PASSAGE_CHARS = 420
MAX_EVIDENCE_QUERY_CHARS = 280
MAX_HTML_CHARS = 1_000_000
EVIDENCE_VERSION = "web-evidence-v1"
_BLOCK_TAGS = {"h1", "h2", "h3", "p", "li", "blockquote"}
_IGNORED_TAGS = {
    "script", "style", "nav", "footer", "header", "form", "svg", "noscript",
    "template", "aside", "button", "iframe", "object", "embed", "video",
    "audio", "canvas", "textarea", "select", "option",
}
_SPACE_RE = re.compile(r"\s+")
_QUERY_RUN_RE = re.compile(r"[A-Za-z0-9]{2,}|[\u4e00-\u9fff]{2,}")
_CJK_RUN_RE = re.compile(r"^[\u4e00-\u9fff]+$")
_HIDDEN_STYLE_RE = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)
_QUERY_STOPWORDS = {
    "什么", "怎么", "如何", "为什么", "相关", "方面", "资料", "信息", "研究",
    "背景", "情况", "小说", "故事", "可以", "有关", "一个", "一些", "他们",
}


def normalize_text(value: str | None) -> str:
    """Collapse HTML whitespace while preserving readable punctuation spacing."""
    return _SPACE_RE.sub(" ", str(value or "")).strip()


def _clip(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: max(0, limit)]


def _search_terms(value: str) -> set[str]:
    """Create small deterministic terms for locating query-relevant paragraphs."""
    terms: set[str] = set()
    for match in _QUERY_RUN_RE.finditer(normalize_text(value)):
        token = match.group(0).lower()
        if _CJK_RUN_RE.fullmatch(token):
            if token in _QUERY_STOPWORDS:
                continue
            if len(token) == 2:
                terms.add(token)
            else:
                terms.update(token[index : index + 2] for index in range(len(token) - 1))
        else:
            terms.add(token)
    return terms


def _relevant_passages(
    blocks: list[str], query: str, *, limit: int = MAX_EVIDENCE_PASSAGES,
) -> list[dict[str, Any]]:
    """Rank semantic page blocks against a research query without retaining a page.

    CJK bigrams give useful recall without a segmentation dependency. The score is
    only a locator hint, never a claim of factual support or source reliability.
    """
    query_terms = _search_terms(query)
    if not query_terms:
        return []
    ranked: list[tuple[float, int, str]] = []
    for index, block in enumerate(blocks, 1):
        terms = _search_terms(block)
        hits = query_terms & terms
        if not hits:
            continue
        coverage = len(hits) / max(1, len(query_terms))
        density = len(hits) / max(1, len(terms))
        score = min(1.0, coverage * 0.82 + density * 0.18)
        ranked.append((score, index, block))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [
        {
            "index": index,
            "score": round(score, 3),
            "text": _clip(block, MAX_EVIDENCE_PASSAGE_CHARS),
        }
        for score, index, block in ranked[: max(1, min(limit, MAX_EVIDENCE_PASSAGES))]
    ]


class _EvidenceParser(HTMLParser):
    def __init__(self, body_limit: int) -> None:
        super().__init__(convert_charrefs=True)
        self.body_limit = body_limit
        self.body_chars = 0
        self.truncated = False
        self.title_parts: list[str] = []
        self.description = ""
        self._title_depth = 0
        self._suppressed_tags: list[str] = []
        self._block_tag: str | None = None
        self._block_parts: list[str] = []
        self.blocks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attrs_map = {str(k).lower(): str(v or "") for k, v in attrs}
        if tag in _IGNORED_TAGS:
            self._suppressed_tags.append(tag)
            return
        hidden = (
            "hidden" in attrs_map
            or attrs_map.get("aria-hidden", "").strip().lower() == "true"
            or bool(_HIDDEN_STYLE_RE.search(attrs_map.get("style", "")))
        )
        if hidden:
            self._suppressed_tags.append(tag)
            return
        if self._suppressed_tags:
            self._suppressed_tags.append(tag)
            return
        if tag == "title":
            self._title_depth += 1
        elif tag in _BLOCK_TAGS and self._block_tag is None:
            self._block_tag = tag
            self._block_parts = []
        elif tag == "meta":
            name = attrs_map.get("name", "").lower()
            prop = attrs_map.get("property", "").lower()
            if not self.description and name in {"description", "og:description"}:
                self.description = normalize_text(attrs_map.get("content", ""))
            elif not self.description and prop == "og:description":
                self.description = normalize_text(attrs_map.get("content", ""))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        for index in range(len(self._suppressed_tags) - 1, -1, -1):
            if self._suppressed_tags[index] == tag:
                self._suppressed_tags.pop(index)
                return
        if self._suppressed_tags:
            return
        if tag == "title" and self._title_depth:
            self._title_depth -= 1
        if self._block_tag == tag:
            text = normalize_text("".join(self._block_parts))
            if text:
                self.blocks.append(text)
            self._block_tag = None
            self._block_parts = []

    def handle_data(self, data: str) -> None:
        if self._suppressed_tags:
            return
        if self._title_depth:
            self.title_parts.append(data)
        if self._block_tag:
            remaining = self.body_limit - self.body_chars
            if remaining > 0:
                chunk = data[:remaining]
                self._block_parts.append(chunk)
                self.body_chars += len(chunk)
                if len(chunk) < len(data):
                    self.truncated = True
            elif data:
                self.truncated = True


def extract_document(
    html: str | None,
    *,
    max_chars: int = MAX_TEXT_CHARS,
    excerpt_chars: int = MAX_EXCERPT_CHARS,
    query: str = "",
) -> dict[str, Any]:
    """Return bounded evidence metadata from an HTML page.

    The body is assembled only from semantic blocks.  ``sha256`` fingerprints the
    exact normalized and bounded body returned in ``text``.  No page metadata or
    rejected HTML element is included in that hash.
    """
    max_chars = max(0, min(int(max_chars), MAX_TEXT_CHARS))
    excerpt_chars = max(0, min(int(excerpt_chars), MAX_EXCERPT_CHARS))
    parser = _EvidenceParser(max_chars)
    try:
        source = str(html or "")
        if len(source) > MAX_HTML_CHARS:
            source = source[:MAX_HTML_CHARS]
            parser.truncated = True
        parser.feed(source)
        parser.close()
    except Exception:  # malformed HTML should never break a research worker
        pass
    title = normalize_text("".join(parser.title_parts))
    text = normalize_text("\n".join(parser.blocks))
    text = _clip(text, max_chars)
    passages = _relevant_passages(parser.blocks, query)
    excerpt = (
        _clip("\n".join(item["text"] for item in passages), excerpt_chars)
        if passages else _clip(text, excerpt_chars)
    )
    normalized_query = _clip(normalize_text(query), MAX_EVIDENCE_QUERY_CHARS)
    if passages:
        evidence_status = "matched_passages"
    elif not text:
        evidence_status = "no_page_text"
    elif normalized_query:
        evidence_status = "no_relevant_passage"
    else:
        evidence_status = "query_unavailable"
    return {
        "title": _clip(title, 500),
        "description": _clip(parser.description, 800),
        "query": normalized_query,
        "text": text,
        "excerpt": excerpt,
        "passages": passages,
        "evidence_status": evidence_status,
        "chars": len(text),
        "truncated": parser.truncated,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def build_evidence_metadata(
    document: dict[str, Any], *, source_url: str, fetched_at: str,
) -> dict[str, Any] | None:
    """Package a page projection with a stable source URL and capture time."""
    if not isinstance(document, dict):
        return None
    try:
        parsed = urlsplit(str(source_url or ""))
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").rstrip(".").lower()
        port = parsed.port or (443 if scheme == "https" else 80)
        if (
            scheme not in {"http", "https"}
            or not host
            or parsed.username is not None
            or parsed.password is not None
            or "\\" in parsed.netloc
            or port != (443 if scheme == "https" else 80)
            or len(source_url) > 2048
            or host == "localhost"
            or host.endswith((".localhost", ".local", ".internal"))
        ):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            if "." not in host:
                return None
        digest = str(document.get("sha256") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            return None
        chars = document.get("chars")
        if type(chars) is not int or chars < 0 or chars > MAX_TEXT_CHARS:
            return None
        excerpt = str(document.get("excerpt") or "")
        title = str(document.get("title") or "")
        description = str(document.get("description") or "")
        query = _clip(
            normalize_text(str(document.get("query") or "")),
            MAX_EVIDENCE_QUERY_CHARS,
        )
        raw_passages = document.get("passages")
        passages: list[dict[str, Any]] = []
        if isinstance(raw_passages, list):
            for item in raw_passages[:MAX_EVIDENCE_PASSAGES]:
                if not isinstance(item, dict):
                    continue
                index = item.get("index")
                score = item.get("score")
                passage_text = normalize_text(str(item.get("text") or ""))
                if type(index) is not int or index < 1 or not passage_text:
                    continue
                if not isinstance(score, (int, float)) or not 0 <= score <= 1:
                    continue
                passages.append({
                    "index": index,
                    "score": round(float(score), 3),
                    "text": _clip(passage_text, MAX_EVIDENCE_PASSAGE_CHARS),
                })
        captured = str(fetched_at or "").strip()
        if not captured or len(captured) > 64:
            return None
        instant = datetime.fromisoformat(captured.replace("Z", "+00:00"))
        if instant.tzinfo is None or instant.utcoffset() is None:
            return None
        # This status describes retrieval coverage only. A matched paragraph is
        # still not proof that it supports a claim or that the source is reliable.
        chars = int(chars)
        if passages:
            evidence_status = "matched_passages"
        elif chars <= 0:
            evidence_status = "no_page_text"
        elif query:
            evidence_status = "no_relevant_passage"
        else:
            evidence_status = "query_unavailable"
        return {
            "version": EVIDENCE_VERSION,
            "source_url": str(source_url),
            "fetched_at": captured,
            "title": _clip(title, 500),
            "description": _clip(description, 800),
            "query": query,
            "evidence_status": evidence_status,
            "excerpt": _clip(excerpt, MAX_EXCERPT_CHARS),
            "passages": passages,
            "sha256": digest,
            "chars": chars,
            "truncated": bool(document.get("truncated")),
        }
    except (TypeError, ValueError):
        return None


def validate_evidence_metadata(value: Any) -> dict[str, Any] | None:
    """Validate and bound evidence metadata before saving or prompt injection."""
    if not isinstance(value, dict) or value.get("version") != EVIDENCE_VERSION:
        return None
    metadata = build_evidence_metadata(
        {
            "title": value.get("title"),
            "description": value.get("description"),
            "query": value.get("query"),
            "excerpt": value.get("excerpt"),
            "passages": value.get("passages"),
            "sha256": value.get("sha256"),
            "chars": value.get("chars"),
            "truncated": value.get("truncated"),
        },
        source_url=value.get("source_url", ""),
        fetched_at=value.get("fetched_at", ""),
    )
    if metadata is None or type(value.get("truncated")) is not bool:
        return None
    return metadata
