"""已写正文的连续性简报：给章纲/大纲规划前置“已发生事实 + 时间推进”。

为什么不在规划侧重新造一套账本：`continuity_guard.build_ledger` 已经能确定性
抽取人物关系、金额、物件、规则、时间锚点与上一章结尾。这里只做两件事：
1. 把台账里真正有内容的行渲染出来（空台账不占提示词）；
2. 附上已写最后一章的结尾原文，让规划看到“押金已交/今天是截止日”这类
   不能重开的事实与时间状态。

失败/无已写章节一律返回空串，不阻断章纲或大纲生成。
"""
from __future__ import annotations

from typing import Any

#: 简报硬上限，避免把大纲提示词撑爆。
DEFAULT_MAX_CHARS = 3000
DEFAULT_TAIL_CHARS = 700
_BRIEF_HEADER = "【已写正文的连续性硬事实与时间推进（必须遵守；不得重开已发生事件）】"
_BRIEF_FOOTER = (
    "- 章纲时间必须顺承最后一章结尾；写“第二天/次日”时明确相对哪一天；"
    "已交的钱、已完成的约定、已离场的人物不要重新安排。"
)


def written_continuity_brief(
    db: Any,
    project: Any,
    *,
    before_chapter: int | None = None,
    max_chars: int = DEFAULT_MAX_CHARS,
    tail_chars: int = DEFAULT_TAIL_CHARS,
) -> str:
    """把已写章节折成规划用简报；无已写章节/读取失败返回空串。"""
    if db is None or not hasattr(db, "execute"):
        return ""
    try:
        from app.generation.continuity_guard import render_ledger_block
        from app.generation.engine import _continuity_ledger

        ledger, last_text = _continuity_ledger(
            db, project, chapter=before_chapter)
    except Exception:  # noqa: BLE001 —— 简报是增强，失败不阻断规划
        return ""
    if not ledger:
        return ""
    fact_lines: list[str] = []
    try:
        rendered = render_ledger_block(ledger, max_lines=12)
        fact_lines = [line for line in rendered.splitlines() if line.startswith("- ")]
    except Exception:  # noqa: BLE001
        fact_lines = []
    last_text = str(last_text or "").strip()
    if not fact_lines and not last_text:
        return ""

    chapter_no = max((int(n) for n in (ledger.get("chapters") or [0])), default=0)
    tail = last_text[-max(0, int(tail_chars)):] if last_text else ""
    header = _BRIEF_HEADER
    footer = _BRIEF_FOOTER
    tail_block = (
        f"【已写正文最后一章结尾（第{chapter_no}章，逐字；承接与时间以此为准）】\n{tail}"
        if tail else ""
    )
    facts_block = "\n".join(fact_lines)
    budget = max(200, int(max_chars) - len(header) - len(footer) - len(tail_block) - 8)
    if len(facts_block) > budget:
        facts_block = facts_block[:budget].rsplit("\n", 1)[0]
    parts = [header]
    if facts_block:
        parts.append("【已写正文已发生事实（台账）】\n" + facts_block)
    if tail_block:
        parts.append(tail_block)
    body = "\n".join(parts)
    body_budget = max(0, int(max_chars) - len(footer) - 1)
    if len(body) > body_budget:
        # 极端情况下（facts 预算仍不够）保尾：截断前半，保留结尾与规则。
        body = body[-body_budget:] if body_budget else ""
    return (body.rstrip() + "\n" + footer) if body else footer
