"""文风档案「禁用词与正文自相矛盾」的只读体检。

路由 `GET /style-narrative/conflicts` 与助手工具 `get_style_conflicts` 共用
这一份实现：不调模型、不写库，只回答「有哪些冲突、会不会挡住生成」。
"""

from __future__ import annotations

from typing import Any


def analyze_project_conflicts(project: Any) -> dict:
    """按项目当前文风档案做冲突体检（只读）。

    Returns:
        `has_archive / conflicts / attributive / can_generate / note`。
        没有档案时返回空冲突并说明原因。
    """
    from app.generation.prompts import _narrative_block
    from app.style.forbidden_usage import analyze
    from app.style.narrative_dimensions import FORBIDDEN_SECTION_MARKER

    narrative = getattr(project, "style_narrative", None)
    if not isinstance(narrative, dict) or not narrative:
        return {
            "has_archive": False,
            "conflicts": [],
            "attributive": [],
            "can_generate": True,
            "note": "这个项目还没有文风档案 —— 先提炼一份，或从文风档案库应用一份。",
        }

    block = _narrative_block(narrative)
    rules_text = block.split(FORBIDDEN_SECTION_MARKER, 1)[0]
    analysis = analyze(narrative, rules_text)

    def _dump(usages: list) -> list[dict]:
        return [
            {
                "word": u.word,
                "dimension": u.dimension,
                "rule_dimension": u.rule_dimension,
                "context": u.context,
                "rule_text": u.rule_text,
            }
            for u in usages
        ]

    conflicts = _dump(analysis.conflicts)
    attributive = _dump(analysis.attributive)
    return {
        "has_archive": True,
        "conflicts": conflicts,
        "attributive": attributive,
        "can_generate": not conflicts,
        "note": (
            "档案正文在教模型用禁用清单里的转折词 —— 生成会被挡住。"
            if conflicts
            else (
                "档案正文里出现了禁用词，但用的是名词性写法 —— 不挡生成。"
                if attributive
                else "档案干净，没有禁用词冲突。"
            )
        ),
    }
