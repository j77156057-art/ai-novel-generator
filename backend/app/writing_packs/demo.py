# -*- coding: utf-8 -*-
"""内置写作包模板 + 离线示范模板（不调用真实模型时用，明确标注）。"""
from __future__ import annotations

import copy
import re

from app.writing_packs.schema import SCHEMA_VERSION

BUILTIN_PACK_IDS: tuple[str, ...] = (
    "suspense-workflow",
    "suspense-chapter-board",
    "character-motive-panel",
)


def _workflow_pack() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "id": "suspense-workflow",
        "name": "悬疑三幕工作流",
        "description": "给悬疑/推理创作加一套可对照的悬念埋设、线索与回收检查清单；只读提示，不改系统工序与生成管线。",
        "glyph": "流",
        "accent": "#5b4b8a",
        "surface": "workflow",
        "workflow": {
            "subtitle": "先立悬念，再埋线索，最后回收",
            "note": "启用后展示在助手「本次上下文」的工序链旁与创作工坊运行视图；只展示清单，不自动执行或改写工序状态。",
            "steps": [
                {
                    "id": "hook_promise", "label": "开篇立约",
                    "description": "第一章前确认核心悬念与公平线索。",
                    "checklist": [
                        "用一句话写清核心悬念（谁想知道什么、为什么不能立刻知道）",
                        "列出至少 3 条可回收线索，并标注首次出现的位置",
                        "明确读者与主角的信息差：读者是知道得更多，还是更少",
                    ],
                },
                {
                    "id": "clue_plant", "label": "线索埋设",
                    "description": "每一章都让悬念往前走半步。",
                    "checklist": [
                        "每章至少埋 1 条新线索或伏笔，避免只推进情绪",
                        "已埋伏笔登记到伏笔台账或设定卡，写明回收条件",
                        "章末留一个具体的问题或反转，而不是空泛的感叹",
                    ],
                },
                {
                    "id": "twist_payoff", "label": "收束与回收",
                    "description": "高潮前把主悬念的账算清。",
                    "checklist": [
                        "高潮前回收主悬念，并解释关键误导是怎么成立的",
                        "每条已登记伏笔标注回收章节，或写明放弃理由",
                        "反转必须能从正文已有线索推出，不新增未铺垫的巧合",
                    ],
                },
                {
                    "id": "revision_pass", "label": "修订复核",
                    "description": "通读时检查公平性与连续性。",
                    "checklist": [
                        "检查时间线与人物动机是否一致",
                        "通读相邻章末钩子，确保悬念连续且不重复",
                        "顺读一次：确认每个关键线索都在回收前出现过",
                    ],
                },
            ],
        },
    }


def _chapter_board_pack() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "id": "suspense-chapter-board",
        "name": "悬疑章板",
        "description": "把章纲、进度与正文/草稿字数排成一张只读章节视图；适合连载作者快速检查哪些章已落章纲、哪些章已写正文。",
        "glyph": "章",
        "accent": "#1f6b5c",
        "surface": "chapter_view",
        "chapter_view": {
            "title": "悬疑章板",
            "subtitle": "从章纲到正文的悬念推进一览",
            "columns": [
                {"id": "chapter", "label": "章", "source": "chapter_no", "hint": "章号"},
                {"id": "title", "label": "章名", "source": "chapter_title", "hint": "来自项目章纲"},
                {"id": "outline", "label": "章纲 / 悬念", "source": "chapter_outline", "hint": "章纲摘要"},
                {"id": "state", "label": "进度", "source": "chapter_status", "hint": "章纲与正文完成度"},
                {"id": "words", "label": "正文 / 草稿字数", "source": "word_count", "hint": "草稿 + 已生成正文"},
            ],
            "footnotes": [
                "章名与章纲来自项目章纲；字数统计草稿与已生成正文。",
                "只读视图，不修改章纲、草稿或正文。",
            ],
        },
    }


def _setting_panel_pack() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "id": "character-motive-panel",
        "name": "人物动机板",
        "description": "从项目剧情圣经与设定卡生成只读设定面板：故事梗概、人物动机、人物关系、待回收伏笔和设定卡。",
        "glyph": "设",
        "accent": "#8a5a2b",
        "surface": "setting_panel",
        "setting_panel": {
            "title": "人物动机板",
            "subtitle": "先看人物想要什么，再看线索指向哪里",
            "groups": [
                {"id": "synopsis", "title": "故事梗概", "source": "bible.synopsis",
                 "display": "list", "fields": [], "max_items": 1},
                {"id": "characters", "title": "人物与动机", "source": "bible.characters",
                 "display": "cards", "fields": ["role", "motivation"], "max_items": 8},
                {"id": "relations", "title": "人物关系", "source": "bible.relationships",
                 "display": "list", "fields": ["relation"], "max_items": 8},
                {"id": "foreshadowing", "title": "待回收伏笔", "source": "bible.foreshadowing",
                 "display": "chips", "fields": [], "max_items": 10},
                {"id": "cards", "title": "设定卡", "source": "story_cards",
                 "display": "cards", "fields": ["kind", "details"], "max_items": 6},
            ],
            "footnotes": [
                "只读展示作品现有的剧情圣经、关系与启用中的设定卡；不修改它们。",
                "未启用或已删除的设定卡不会出现在这里。",
            ],
        },
    }


def builtin_packs() -> list[dict]:
    return [_workflow_pack(), _chapter_board_pack(), _setting_panel_pack()]


_TEMPLATE_RULES: tuple[tuple[str, str], ...] = (
    ("chapter_view", r"章节视图|章节表|章板|章表|章节看板|逐章|伏笔视图"),
    ("setting_panel", r"设定面板|人物动机|人物关系|设定卡|设定视图|世界观|伏笔.*面板|动机板"),
    ("workflow", r"工作流|写作流程|工序|检查清单|检查表|清单|三幕|流程"),
)


class LocalComposeError(ValueError):
    """离线示范模板无法处理该需求（不伪造成功）。"""


def _quoted_or_colon(prompt: str) -> str:
    match = re.search(r"[「“\"]([^」”\"]{2,60})[」”\"]", prompt)
    if match:
        return match.group(1).strip()
    parts = re.split(r"[：:]", prompt)
    if len(parts) > 1 and parts[-1].strip():
        return parts[-1].strip()[:60]
    return ""


def compose_local(prompt: str, existing_pack: dict | None = None) -> tuple[dict, list[str]]:
    """按关键词选内置模板 / 编辑工作流检查清单；返回 (pack, notes)。"""
    text = str(prompt or "").strip()
    if existing_pack is not None:
        if not isinstance(existing_pack, dict):
            raise LocalComposeError("现有写作包不是对象，无法离线修改")
        surface = str(existing_pack.get("surface") or "")
        if surface != "workflow":
            raise LocalComposeError(
                "离线编辑示范只支持给「写作工作流」包追加检查项；章节视图/设定面板的修改请配置助手模型。"
            )
        pack = copy.deepcopy(existing_pack)
        workflow = pack.get("workflow") if isinstance(pack.get("workflow"), dict) else None
        steps = (workflow or {}).get("steps") or []
        if not steps:
            raise LocalComposeError("现有工作流包没有步骤，无法追加检查项")
        item = _quoted_or_colon(text)
        if not item or len(item) < 2:
            raise LocalComposeError(
                "离线编辑示范请用「」或冒号写出要新增的检查项，例如：给工作流加一条检查项「每个线索都要有回收」；其他修改请配置助手模型。"
            )
        item = item[:80]
        target = next((s for s in steps if len(s.get("checklist") or []) < 8), None)
        if target is None:
            raise LocalComposeError("每个工作流步骤的检查项都达到上限（8 条），无法再追加")
        target.setdefault("checklist", []).append(item)
        name = str(pack.get("name") or "工作流包")
        if "（定制" not in name:
            pack["name"] = name[: max(2, 40 - len("（定制）"))] + "（定制）"
        return pack, [
            "离线示范模板（未调用真实模型）",
            f"已为工作流步骤「{target.get('label')}」追加 1 条检查项：{item}",
        ]

    surface = ""
    for key, pattern in _TEMPLATE_RULES:
        if re.search(pattern, text):
            surface = key
            break
    if not surface:
        raise LocalComposeError(
            "离线示范模板目前只支持三类写作包需求：写作工作流/流程清单、章节视图/章板、设定面板/人物动机板；"
            "请换一种说法，或配置助手模型生成自定义写作包。"
        )
    by_surface = {p["surface"]: p for p in builtin_packs()}
    pack = copy.deepcopy(by_surface[surface])
    pack["name"] = pack["name"] + "（定制）"
    notes = ["离线示范模板（未调用真实模型）", f"按需求关键词选择「{surface}」模板并另存为自定义包"]
    return pack, notes


__all__ = ["BUILTIN_PACK_IDS", "builtin_packs", "LocalComposeError", "compose_local"]
