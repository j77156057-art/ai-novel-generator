"""分号校正：参考语料几乎不用分号，生成侧却常拿它当逗号用。

2026-12-04 实测（项目 50 参考书 1169 万字 vs 第 21 章）：
- 参考：分号 0.07/千字，破折号 1.15/千字，逗号 48.67/千字；
- 第 21 章：分号 7.11/千字（约 100 倍），破折号 1.78/千字。

这里只做**确定性**改写：超过「每千字 1 处」的分号，按后接成分改成句号或逗号；
不改任何字词、不改情节。破折号只统计留痕，不改。
"""
from __future__ import annotations

SEMICOLON_CAP_PER_1K = 1.0

#: 分号后接这些人称/指代开头时，视为新句子，改句号；其余改成逗号。
_SUBJECT_STARTS = (
    "他", "她", "它", "我", "你", "您", "这", "那", "此", "其",
    "谁", "有人", "众人", "两人", "三个人", "对方",
)


def _starts_subject(segment: str, names: list[str] | None) -> bool:
    seg = segment.lstrip()
    if not seg:
        return False
    for name in sorted(names or [], key=len, reverse=True):
        if name and seg.startswith(name):
            return True
    if seg.startswith(_SUBJECT_STARTS):
        return True
    return seg[0].isdigit()


def _density(count: int, chars: int) -> float:
    return round(count * 1000.0 / chars, 2) if chars else 0.0


def normalize_semicolons(
    text: str,
    names: list[str] | None = None,
    cap_per_1k: float = SEMICOLON_CAP_PER_1K,
) -> tuple[str, dict]:
    """把超出上限的分号改成句号/逗号；返回 (新正文, 留痕)。"""
    chars = len(text or "")
    count_before = (text or "").count("；")
    info = {
        "applied": False,
        "count_before": count_before,
        "count_after": count_before,
        "density_before": _density(count_before, chars),
        "density_after": _density(count_before, chars),
        "dash_density": _density((text or "").count("——"), chars),
        "cap_per_1k": cap_per_1k,
        "converted_period": 0,
        "converted_comma": 0,
    }
    if not text or count_before == 0:
        return text, info
    cap = max(0, int(chars / 1000.0 * cap_per_1k))
    positions = [i for i, ch in enumerate(text) if ch == "；"]
    if len(positions) <= cap:
        return text, info

    keep = set(positions[:cap])
    out = list(text)
    period = comma = 0
    for pos in positions:
        if pos in keep:
            continue
        tail = text[pos + 1:]
        nxt = tail.lstrip()[:1]
        if nxt in ("“", "\"", "「", "『"):
            out[pos] = "。"
            period += 1
        elif _starts_subject(tail, names):
            out[pos] = "。"
            period += 1
        else:
            out[pos] = "，"
            comma += 1

    new = "".join(out)
    after = new.count("；")
    info.update({
        "applied": True,
        "count_after": after,
        "density_after": _density(after, chars),
        "converted_period": period,
        "converted_comma": comma,
    })
    return new, info
