# -*- coding: utf-8 -*-
"""相邻章纲的文本相似度检查。

只做确定性计算：不读库、不调模型。相似度用于快速定位“同一段话换说法”
之外的字面重复；语义重复交给审计器（`outline_qa.audit`，后续实现）。
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from app.outline_qa.schemas import QAIssue

#: 「第12章《标题》：」前缀，比较正文时去掉。
_OUTLINE_PREFIX_RE = re.compile(
    r"^第\s*\d+\s*章\s*(?:《[^》]*》)?\s*[：:]\s*"
)
#: 只保留中英文与数字，标点、空白不参与相似度。
_NON_WORD_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]+")

#: 默认使用 2-gram；中文双字片段对相邻章重复较敏感。
DEFAULT_NGRAM = 2
DEFAULT_THRESHOLD = 0.4


def outline_body(text: str) -> str:
    """去掉章号/标题前缀，返回概要正文。"""
    return _OUTLINE_PREFIX_RE.sub("", str(text or ""), count=1).strip()


def normalize_text(text: str, *, stopwords: Iterable[str] = ()) -> str:
    """正文归一化：去前缀、去停用词、去标点空白。"""
    body = outline_body(text)
    for word in stopwords:
        if word:
            body = body.replace(str(word), "")
    return _NON_WORD_RE.sub("", body)


def char_ngrams(
    text: str,
    n: int = DEFAULT_NGRAM,
    *,
    stopwords: Iterable[str] = (),
) -> set[str]:
    """返回字符 n-gram 集合。"""
    if n <= 0:
        raise ValueError("n 必须大于 0")
    norm = normalize_text(text, stopwords=stopwords)
    if len(norm) < n:
        return {norm} if norm else set()
    return {norm[i:i + n] for i in range(len(norm) - n + 1)}


def jaccard(
    a: str,
    b: str,
    *,
    n: int = DEFAULT_NGRAM,
    stopwords: Iterable[str] = (),
) -> float:
    """两段文本的字符 n-gram Jaccard 相似度，范围 0~1。"""
    grams_a = char_ngrams(a, n=n, stopwords=stopwords)
    grams_b = char_ngrams(b, n=n, stopwords=stopwords)
    if not grams_a or not grams_b:
        return 0.0
    return len(grams_a & grams_b) / len(grams_a | grams_b)


def adjacent_similarities(
    outline: Sequence[str],
    *,
    n: int = DEFAULT_NGRAM,
    stopwords: Iterable[str] = (),
) -> list[tuple[int, int, float]]:
    """逐对计算相邻章相似度，返回 `(前章, 后章, 分数)`。"""
    rows: list[tuple[int, int, float]] = []
    for index in range(len(outline) - 1):
        score = jaccard(
            outline[index], outline[index + 1], n=n, stopwords=stopwords)
        rows.append((index + 1, index + 2, round(score, 4)))
    return rows


def find_adjacent_duplicates(
    outline: Sequence[str],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    n: int = DEFAULT_NGRAM,
    stopwords: Iterable[str] = (),
) -> list[QAIssue]:
    """找出相似度达到阈值的相邻章，返回 `repetitive` 问题。"""
    issues: list[QAIssue] = []
    for chapter_a, chapter_b, score in adjacent_similarities(
        outline, n=n, stopwords=stopwords
    ):
        if score < threshold:
            continue
        if score >= 0.65:
            severity = "high"
        elif score >= 0.5:
            severity = "medium"
        else:
            severity = "low"
        issues.append(
            QAIssue(
                chapter=chapter_b,
                type="repetitive",
                severity=severity,
                reason=f"与第{chapter_a}章文本相似度 {score:.2f}",
                evidence=f"第{chapter_a}章 / 第{chapter_b}章",
                suggestion="检查是否同一事件换说法；必要时把后一章换到其他支线",
                meta={
                    "chapter_a": chapter_a,
                    "chapter_b": chapter_b,
                    "score": score,
                },
            )
        )
    return issues
