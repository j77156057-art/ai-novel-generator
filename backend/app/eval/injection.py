# -*- coding: utf-8 -*-
"""把项目级镜头档案渲染成生成提示块。

镜头档案是**并行**产物：旧 `style_narrative` 继续提供统计、角色声音、禁忌词；
这里只负责回答「这一章该从哪些角度审场景」。两者都不互相覆盖。

块刻意保持短（默认 ≤1800 字）：镜头是提问，不是规则清单；塞太多会退化成
新的维度堆。默认只取判别力最高的 4 个镜头 + 8 张模式卡。
"""
from __future__ import annotations

from typing import Any

DEFAULT_MAX_LENSES = 4
DEFAULT_MAX_PATTERNS = 8
DEFAULT_MAX_CHARS = 1800


def _clip(text: Any, limit: int) -> str:
    value = str(text or "").strip()
    return value if len(value) <= limit else value[:limit].rstrip() + "…"


def render_lens_block(
    payload: dict | None,
    *,
    max_lenses: int = DEFAULT_MAX_LENSES,
    max_patterns: int = DEFAULT_MAX_PATTERNS,
    max_chars: int = DEFAULT_MAX_CHARS,
    used_lenses: list[dict] | None = None,
) -> str:
    """返回可直接拼进 system prompt 的中文块；空档案返回空串。"""
    if not isinstance(payload, dict):
        return ""
    lenses = [
        item for item in (payload.get("lenses") or [])
        if isinstance(item, dict)
        and str(item.get("name") or "").strip()
        and item.get("status", "active") == "active"
    ]
    patterns = [
        item for item in (payload.get("patterns") or [])
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    ]
    if not lenses and not patterns:
        return ""

    lenses.sort(key=lambda item: float(item.get("win_rate") or 0), reverse=True)
    lines = [
        "【镜头档案：从参考书写法归纳的观察角度，不是剧情】",
        "写场景时至少用下面 2 个镜头自检；镜头是提问，不要求每章全部命中，"
        "更不要照搬参考书的人物、地名、情节或专有名词。",
    ]
    for index, lens in enumerate(lenses[:max_lenses], start=1):
        if used_lenses is not None:
            # 自进化反馈：记录本次真正进 prompt 的镜头，段末按闸门结果调胜率。
            used_lenses.append({
                "id": str(lens.get("id") or ""),
                "name": str(lens.get("name") or ""),
            })
        name = _clip(lens.get("name"), 40)
        level = _clip(lens.get("meta_level"), 20)
        question = _clip(lens.get("question"), 120)
        signals = [
            _clip(item, 60) for item in (lens.get("signals") or [])
            if str(item or "").strip()
        ][:3]
        lines.append(f"{index}. {name}（{level}）")
        if question:
            lines.append(f"   问：{question}")
        if signals:
            lines.append(f"   信号：{'；'.join(signals)}")

    if patterns:
        lines.append("【可复用模式（只借写法，不搬内容）】")
        for pattern in patterns[:max_patterns]:
            name = _clip(pattern.get("name"), 30)
            function = _clip(pattern.get("function"), 90)
            lines.append(f"- {name}：{function}")

    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[:max_chars].rstrip() + "…"
