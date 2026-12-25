"""叙事层信号：6 个可回归到文本证据的计数/比例。纯函数、零 LLM、零 DB。

治「句/段/节奏级信号看不出叙事层差异」——StoryScope 实测仅叙事特征即可
93.2% 分辨人/AI。本模块**不进 ai_flavor_catalog、不进 enforced、不触发重写**，
只作为 `quality["narrative_signals"]` 的报告（upgrade2 / U-D / UD3）。

六个信号（键名与 PRD §5.3 一致）：

| 键 | 类型 | 口径 |
| --- | --- | --- |
| `theme_statement` | int | 主题明示句数（判断模板 + 抽象名词同句） |
| `subplot_count` | int | 正文命中支线 `clue`/`evidence` 的条数（无支线定义 → 0） |
| `nonlinearity` | float | 时间跳转标记数 / 句数 |
| `body_emotion_ratio` | float | 生理反应/环境映射句数 / 情绪传达句数 |
| `moral_ambiguity` | float | 带代价的弧光检查点占比（无定义 → 0.0） |
| `fourth_wall` | int | 非对白句中的第二人称「你」次数 |

所有值都是 **int / float**，空白文本返回 6 个 0（不抛异常）。
`evidence` 给出每条信号最多 3 条可定位证据（`quote` + `start`/`end` 偏移）。
"""
from __future__ import annotations

import re
from typing import Any, Iterable

#: 六个信号名（顺序即返回顺序的稳定口径）。
SIGNAL_KEYS = ("theme_statement", "subplot_count", "nonlinearity",
               "body_emotion_ratio", "moral_ambiguity", "fourth_wall")

#: 每条信号最多留几条证据。
_EVIDENCE_MAX = 3

_SENTENCE_DELIM = re.compile(r"[。！？!?]+|\n+")

#: 主题**明示**模板：作者替读者下结论的句子。
_THEME_RE = re.compile(
    r"(这说明|这表明|正因如此|他终于明白|她终于明白|这个故事告诉我们|由此可见|"
    r"原来[^，。！？\n]{0,10}才是|这才是|这就是)"
)
#: 抽象名词：与判断模板同句时才算「明示主题」，不是情绪词。
_ABSTRACT_NOUNS = (
    "命运", "人性", "成长", "孤独", "自由", "意义", "真相", "希望",
    "救赎", "勇气", "宿命", "时间", "记忆", "人生", "灵魂", "代价",
)

#: 倒叙 / 时间跳转标记。
_TIME_SHIFT_RE = re.compile(
    r"(三年前|五年前|十年前|半年前|后来|许多年后|此前|那时|次日凌晨|回忆里|他想起|她想起)"
)
#: 情绪传达（直接说情绪）。
_EMOTION_RE = re.compile(
    r"(难过|高兴|愤怒|害怕|焦虑|紧张|委屈|失落|激动|痛苦|开心|生气|伤心|"
    r"兴奋|不安|愧疚|绝望|欣慰|恐惧|喜悦|悲伤)"
)
#: 生理反应（身体先于语言）。
_BODY_RE = re.compile(
    r"((?:手心|指尖|喉咙|胸口|呼吸|心跳|后背|额头|胃|膝盖|脸|耳朵|肩膀)"
    r"[^，。！？\n]{0,8}(?:发凉|发烫|收紧|一紧|发紧|加快|发麻|发白|发红|僵|抖)"
    r"|握紧|攥紧|屏住|深吸|咽了口|后退|低头)"
)
#: 环境映射（用景物承接情绪）。
_ENV_RE = re.compile(
    r"(雨|风|光|影子|灯|雾|云|雪|潮|热|冷|声音|寂静)[^，。！？\n]{0,10}"
    r"(像|仿佛|宛如|压在|落|铺|漫|盖|停|散)"
)
#: 引号里的对白：`fourth_wall` 只数**非对白**句里的「你」。
_QUOTE_RE = re.compile(r"“[^”]{0,200}”|「[^」]{0,200}」")


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_DELIM.split(text or "") if part.strip()]


def _spans(text: str, pattern: re.Pattern[str]) -> list[tuple[int, int]]:
    return [match.span() for match in pattern.finditer(text)]


def _evidence(key: str, text: str, spans: Iterable[tuple[int, int]]) -> list[dict]:
    """把命中位置折成 ≤3 条可定位证据（`quote` + 原文偏移）。"""
    out: list[dict] = []
    for start, end in spans:
        quote = text[start:end].strip()
        if not quote:
            continue
        out.append({"signal": key, "quote": quote[:120], "start": start, "end": end})
        if len(out) >= _EVIDENCE_MAX:
            break
    return out


def _theme_statements(text: str, sentences: list[str]) -> tuple[int, list[tuple[int, int]]]:
    hits = 0
    spans: list[tuple[int, int]] = []
    cursor = 0
    for sentence in sentences:
        index = text.find(sentence, cursor)
        if index < 0:
            index = text.find(sentence)
        if index >= 0:
            cursor = index + len(sentence)
        if _THEME_RE.search(sentence) and any(word in sentence for word in _ABSTRACT_NOUNS):
            hits += 1
            if index >= 0:
                spans.append((index, index + len(sentence)))
    return hits, spans


def _subplot_count(text: str, threads: Any) -> int:
    """正文命中支线 `clue`/`evidence` 的条数；没有支线定义 → 0。"""
    if not isinstance(threads, list):
        return 0
    hits = 0
    for thread in threads:
        if not isinstance(thread, dict):
            continue
        marks: list[str] = []
        clue = thread.get("clue")
        if isinstance(clue, str):
            marks.append(clue)
        evidence = thread.get("evidence")
        if isinstance(evidence, list):
            marks.extend(item for item in evidence if isinstance(item, str))
        if any(mark and mark in text for mark in marks):
            hits += 1
    return hits


def _nonlinearity(text: str, sentences: list[str]) -> tuple[float, list[tuple[int, int]]]:
    spans = _spans(text, _TIME_SHIFT_RE)
    if not sentences:
        return 0.0, spans
    return len(spans) / len(sentences), spans


def _body_emotion_ratio(
        text: str, sentences: list[str]) -> tuple[float, list[tuple[int, int]]]:
    body = [s for s in sentences if _BODY_RE.search(s) or _EMOTION_RE.search(s)]
    if not body:
        return 0.0, []
    numerator = [
        s for s in body
        if _BODY_RE.search(s) or (_EMOTION_RE.search(s) and _ENV_RE.search(s))
    ]
    spans: list[tuple[int, int]] = []
    cursor = 0
    for sentence in numerator:
        index = text.find(sentence, cursor)
        if index < 0:
            index = text.find(sentence)
        if index >= 0:
            cursor = index + len(sentence)
            spans.append((index, index + len(sentence)))
    return len(numerator) / len(body), spans


def _moral_ambiguity(arc_checkpoints: Any) -> tuple[float, list[dict]]:
    """带可见代价的弧光检查点占比（没有检查点定义 → 0.0）。"""
    if not isinstance(arc_checkpoints, list) or not arc_checkpoints:
        return 0.0, []
    items = [item for item in arc_checkpoints if isinstance(item, dict)]
    if not items:
        return 0.0, []
    costs = [item for item in items if str(item.get("cost") or "").strip()]
    return len(costs) / len(items), costs[:_EVIDENCE_MAX]


def _fourth_wall(text: str, sentences: list[str]) -> tuple[int, list[tuple[int, int]]]:
    """非对白句里的第二人称「你」：作者直接对读者说话。"""
    spans: list[tuple[int, int]] = []
    cursor = 0
    for sentence in sentences:
        index = text.find(sentence, cursor)
        if index < 0:
            index = text.find(sentence)
        if index >= 0:
            cursor = index + len(sentence)
        stripped = _QUOTE_RE.sub("", sentence)
        for match in re.finditer("你", stripped):
            if index >= 0:
                spans.append((index + match.start(), index + match.start() + 1))
    return len(spans), spans


def _unreached_checkpoints(
        arc_checkpoints: Any, text: str) -> list[dict]:
    """应触达未触达的弧光检查点：`evidence` 在正文里一条也找不到。

    只读 `outline` 传来的检查点定义（`chapter` / `evidence` / `choice`），
    没有定义就返回空列表（不猜）。
    """
    if not isinstance(arc_checkpoints, list):
        return []
    out: list[dict] = []
    for item in arc_checkpoints:
        if not isinstance(item, dict):
            continue
        chapter = item.get("chapter")
        marks = item.get("evidence")
        probe = [m for m in marks if isinstance(m, str) and m.strip()] \
            if isinstance(marks, list) else []
        if not probe:
            choice = item.get("choice")
            if isinstance(choice, str) and choice.strip():
                probe = [choice]
        if not probe or any(mark in text for mark in probe):
            continue
        out.append({
            "chapter": chapter if isinstance(chapter, int) else 0,
            "checkpoint": (probe[0])[:120],
            "reason": "检查点的正文证据在本次生成的正文中未出现",
        })
    return out


def analyze(text: str, *, outline: dict | None = None,
            threads: Any = None, arc_checkpoints: Any = None) -> dict:
    """算 6 个叙事层信号。

    Args:
        text: 待检正文（空白文本 → 6 个 0，不抛）。
        outline: 大纲 dict（提供 `threads` / `arc_checkpoints` 的备用来源）。
        threads: 支线定义列表（`story.Thread` 的 dict 形态）。
        arc_checkpoints: 弧光检查点定义列表。

    Returns:
        `{theme_statement, subplot_count, nonlinearity, body_emotion_ratio,
        moral_ambiguity, fourth_wall, evidence, unreached_checkpoints}`。
        六个信号值是 int/float；`evidence` 每条信号 ≤3 条。
    """
    source = text or ""
    sentences = _sentences(source)
    plan = outline if isinstance(outline, dict) else {}
    if threads is None:
        threads = plan.get("threads")
    if arc_checkpoints is None:
        arc_checkpoints = plan.get("arc_checkpoints")

    if not sentences:
        return {
            "theme_statement": 0,
            "subplot_count": 0,
            "nonlinearity": 0.0,
            "body_emotion_ratio": 0.0,
            "moral_ambiguity": 0.0,
            "fourth_wall": 0,
            "evidence": [],
            "unreached_checkpoints": [],
        }

    theme_hits, theme_spans = _theme_statements(source, sentences)
    nonlin_ratio, nonlin_spans = _nonlinearity(source, sentences)
    body_ratio, body_spans = _body_emotion_ratio(source, sentences)
    ambiguity, cost_items = _moral_ambiguity(arc_checkpoints)
    wall_hits, wall_spans = _fourth_wall(source, sentences)

    evidence: list[dict] = []
    evidence.extend(_evidence("theme_statement", source, theme_spans))
    evidence.extend(_evidence("nonlinearity", source, nonlin_spans))
    evidence.extend(_evidence("body_emotion_ratio", source, body_spans))
    evidence.extend(_evidence("fourth_wall", source, wall_spans))
    for item in cost_items:
        evidence.append({
            "signal": "moral_ambiguity",
            "quote": str(item.get("cost") or "")[:120],
            "chapter": item.get("chapter") if isinstance(item.get("chapter"), int) else 0,
        })

    return {
        "theme_statement": int(theme_hits),
        "subplot_count": int(_subplot_count(source, threads)),
        "nonlinearity": round(float(nonlin_ratio), 4),
        "body_emotion_ratio": round(float(body_ratio), 4),
        "moral_ambiguity": round(float(ambiguity), 4),
        "fourth_wall": int(wall_hits),
        "evidence": evidence,
        "unreached_checkpoints": _unreached_checkpoints(arc_checkpoints, source),
    }
