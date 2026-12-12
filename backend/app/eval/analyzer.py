# -*- coding: utf-8 -*-
"""书级结构分析：切章、统计、信号选章。

这是“信号驱动”的前端：先花很少的成本把整本书变成可检索的结构，
再只把高信号章节交给 LLM 做模式挖掘。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from app.text_numbers import cn_number

CHAPTER_RE = re.compile(
    r"^\s*(第[零〇一二两三四五六七八九十百千万0-9]+[章回节话卷][^\n]{0,50})\s*$",
    re.M,
)
CLOUD_RE = re.compile(r"^\s*Chapter\s*(\d+)\s*([^\n]*)$", re.M)
QUOTE_RE = re.compile(r"[“「『\"]([^”」』\"]{2,})[”」』\"]")

EMOTION_WORDS = (
    "喜欢", "爱", "心动", "难过", "委屈", "眼泪", "哭", "笑", "沉默",
    "温柔", "想念", "思念", "拥抱", "吻", "害怕", "孤独", "遗憾", "错过",
    "暗恋", "告白", "分手", "吵架", "误会", "原谅", "心疼", "心跳", "呼吸",
    "目光", "眼神", "脸红",
)
EXTERNAL_WORDS = (
    "死", "杀", "钱", "公司", "合同", "官司", "警", "手术", "血", "打",
    "逃", "追", "爆炸", "枪", "绑架", "危机", "项目", "订单", "房价",
)
TITLE_SIGNALS = (
    "信", "雪", "雨", "烟花", "告白", "分手", "婚礼", "死", "重生",
    "秘密", "记得", "喜欢", "爱", "名字", "月光", "最后", "以后", "第一",
)
PAYOFF_WORDS = (
    "原来", "终于", "没想到", "后来", "那天", "多年前", "这一刻",
    "第一次", "最后一次", "早就", "其实",
)


@dataclass
class Chapter:
    number: int
    title: str
    text: str
    stats: dict = field(default_factory=dict)


def read_text(path: str | Path) -> str:
    path = Path(path)
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="ignore")


def _dialogue_ratio(text: str) -> float:
    dialogue = sum(len(item) for item in QUOTE_RE.findall(text))
    return round(dialogue / max(1, len(text)) * 100, 1)


def _density(text: str, words: tuple[str, ...]) -> float:
    return round(
        sum(text.count(word) for word in words) / max(1, len(text)) * 1000, 1)


def chapter_stats(text: str) -> dict:
    return {
        "chars": len(text),
        "dialogue_pct": _dialogue_ratio(text),
        "emotion_per_k": _density(text, EMOTION_WORDS),
        "external_per_k": _density(text, EXTERNAL_WORDS),
        "payoff_hits": sum(text.count(word) for word in PAYOFF_WORDS),
        "question_pct": round(
            (text.count("？") + text.count("?")) / max(1, len(text)) * 100, 2),
        "ellipsis_pct": round(
            (text.count("…") + text.count("...")) / max(1, len(text)) * 100, 2),
    }


def _looks_like_heading(title: str) -> bool:
    """过滤“第一节是必修课，……”这类正文句子，保留带空格的真正标题。

    真标题通常写成「第16章 狭路相逢，逃不掉……」；
    正文句子写成「第一节是必修课，……」——标记后没有空格，且很长。
    """
    title = str(title or "").strip()
    if not title or len(title) > 40:
        return False
    marker = re.search(
        r"第[零〇一二两三四五六七八九十百千万0-9]+[章回节话卷]", title)
    if marker is None:
        return False
    after = title[marker.end():]
    has_space = not after or after[0] in " \u3000\t"
    if has_space:
        return True
    return len(title) <= 20 and "。" not in title and "，" not in title


def split_chapters(text: str) -> list[Chapter]:
    # 先过滤掉“第一节是必修课……”这类正文句子，避免它们被当成章边界。
    head = [
        match for match in CHAPTER_RE.finditer(text)
        if _looks_like_heading(match.group(1))
    ]
    cloud = [] if head else list(CLOUD_RE.finditer(text))
    matches = head or cloud
    if not matches:
        body = text.strip()
        return [Chapter(1, "全文", body, chapter_stats(body))] if body else []

    chapters: list[Chapter] = []
    for index, match in enumerate(matches):
        title = match.group(1).strip()
        if cloud:
            number = int(match.group(1))
            title = f"Chapter {number} {match.group(2).strip()}".strip()
        else:
            raw = re.search(
                r"第([零〇一二两三四五六七八九十百千万0-9]+)[章回节话卷]", title)
            number = cn_number(raw.group(1)) if raw else None
            if number is None:
                continue
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if len(body) < (500 if cloud else 300):
            continue
        chapters.append(Chapter(number, title, body, chapter_stats(body)))
    return chapters


def chapters_from_pairs(
    pairs: list[tuple[int, str]],
    *,
    title_prefix: str = "第",
) -> list[Chapter]:
    """把「(章号, 正文)」列表直接转成 Chapter，跳过一次切章解析。

    平台侧从 `novel_chunks` 读出来的已经是按章拼好的正文，章号可信；
    再拼成整本书文本让 `split_chapters` 重切，既浪费又可能被正文里的
    「第X章」误伤。这个入口只做统计与包装。
    """
    out: list[Chapter] = []
    for number, text in pairs:
        body = str(text or "").strip()
        if not body:
            continue
        chapter_no = int(number)
        out.append(Chapter(
            chapter_no,
            f"{title_prefix}{chapter_no}章",
            body,
            chapter_stats(body),
        ))
    return out


def select_key_chapters(
    chapters: list[Chapter],
    *,
    limit: int = 12,
) -> list[Chapter]:
    """按信号打分选章：首尾、标题信号、高情绪/对白、回收词。"""
    if len(chapters) <= limit:
        return list(chapters)

    emotion_values = sorted(
        item.stats["emotion_per_k"] for item in chapters)
    median_emotion = emotion_values[len(emotion_values) // 2]

    scored: list[tuple[float, Chapter]] = []
    for index, chapter in enumerate(chapters):
        score = 1.0
        if index < 2 or index >= len(chapters) - 2:
            score += 10
        if any(word in chapter.title for word in TITLE_SIGNALS):
            score += 3
        score += min(5, chapter.stats["payoff_hits"])
        if chapter.stats["emotion_per_k"] >= median_emotion:
            score += 2
        if chapter.stats["dialogue_pct"] >= 30:
            score += 1
        if chapter.stats["chars"] >= 3000:
            score += 1
        scored.append((score, chapter))

    picked = {chapter.number for _, chapter in sorted(
        scored, key=lambda pair: pair[0], reverse=True)[:limit]}
    return [chapter for chapter in chapters if chapter.number in picked]


def book_stats(chapters: list[Chapter]) -> dict:
    total_chars = sum(item.stats["chars"] for item in chapters)
    dialogue = sum(
        item.stats["dialogue_pct"] * item.stats["chars"] for item in chapters
    ) / max(1, total_chars)
    emotion = sum(
        item.stats["emotion_per_k"] * item.stats["chars"] for item in chapters
    ) / max(1, total_chars)
    external = sum(
        item.stats["external_per_k"] * item.stats["chars"] for item in chapters
    ) / max(1, total_chars)
    title_types = {
        "关系/情感": sum(
            1 for item in chapters
            if any(word in item.title for word in ("喜欢", "爱", "告白", "婚", "吻", "抱"))),
        "氛围/景物": sum(
            1 for item in chapters
            if any(word in item.title for word in ("雪", "雨", "月光", "风", "夜", "云", "海", "花"))),
        "旧事/回忆": sum(
            1 for item in chapters
            if any(word in item.title for word in ("记得", "从前", "那年", "重生", "秘密", "信"))),
        "日常/轻松": sum(
            1 for item in chapters
            if any(word in item.title for word in ("吃", "饭", "糖", "粥", "睡", "休息", "酒店"))),
    }
    return {
        "chapters": len(chapters),
        "chars": total_chars,
        "avg_chars": round(total_chars / max(1, len(chapters)), 1),
        "dialogue_pct": round(dialogue, 1),
        "emotion_per_k": round(emotion, 1),
        "external_per_k": round(external, 1),
        "title_types": title_types,
    }
