# -*- coding: utf-8 -*-
"""章首变化闸门：不允许每章都用时间词开头。

用户反馈（2026-12-10）：“文章开头可以是时间，但不能所有开头都是时间，这又不是日记。”

根因不在模型自由发挥，而在 `progress_ledger.advance_requirements` 的旧要求：
“本章第一个自然段**必须**写出时间锚点”。十章里九章于是从“第二天上午十点”起笔。

本模块做两件事：
1. `opening_variety_check`：当前章以时间词起笔，且前两章也以时间词起笔 → 标记；
2. `opening_rewrite_once`：只改开头 1–2 段，从动作/对白/物件/声音/人物状态切入，
   时间锚点保留但移到第二三句或第二段；不达标保留原稿。
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

_TIME_HEAD = re.compile(
    r"^(第[零〇一二两三四五六七八九十百\d]+[天日]|第二天|次日|翌日|隔天|转天|"
    r"当天|那天|这天|早上|早晨|清晨|上午|中午|下午|傍晚|晚上|夜里|半夜|凌晨|"
    r"黄昏|天刚|天还没|初夏|盛夏|入夏|六月|七月|八月|九月|暑假|开学|周末|星期)"
)
_TIME_FRAME = re.compile(
    r"(第[零〇一二两三四五六七八九十百\d]+[天日]|第二天|次日|翌日|三天后|两天后|"
    r"几天后|一个月后|半年后|一年后|当天|那天|这天)"
)
_TIME_CUE = re.compile(
    r"(第二天|次日|翌日|隔天|转天|当天|那天|这天|早上|早晨|清晨|上午|中午|下午|"
    r"傍晚|晚上|夜里|半夜|凌晨|黄昏|天刚|天还没|三天后|两天后|几天后|一周后|"
    r"半小时后|七月|八月|九月|初夏|盛夏|暑假)"
)
_CHAPTER_TITLE = re.compile(r"^\s*第[零一二三四五六七八九十百千万\d]+章")


def first_paragraph(text: str) -> str:
    for para in (text or "").split("\n"):
        para = para.strip()
        if not para or _CHAPTER_TITLE.match(para):
            continue
        return para
    return ""


def _is_time_opening(text: str) -> bool:
    head = first_paragraph(text)
    if not head:
        return False
    return bool(_TIME_HEAD.match(head) or _TIME_FRAME.search(head[:16]))


def opening_variety_check(text: str, prior_openings: list[str] | None = None) -> dict:
    """当前章是否又用时间词开头，且前两章也如此。"""
    prior = [p for p in (prior_openings or []) if p]
    prev_time = [_is_time_opening(p) for p in prior[-2:]]
    is_time = _is_time_opening(text)
    flagged = bool(is_time and len(prev_time) >= 2 and all(prev_time))
    return {
        "version": "opening-variety-v1",
        "flagged": flagged,
        "is_time": is_time,
        "prev_time": prev_time,
        "opening": first_paragraph(text)[:160],
    }


def _strip_thinking(text: str) -> str:
    if "<｜end▁of▁thinking｜>" in text:
        return text.rsplit("<｜end▁of▁thinking｜>", 1)[-1].strip()
    return (text or "").strip()


def opening_rewrite_once(
    provider,
    text: str,
    check: dict,
    max_chars: int | None,
) -> tuple[str, dict]:
    """只改开头 1–2 段：换一种切入方式，时间锚点保留但后移。"""
    if not check.get("flagged"):
        return text, {"applied": False, "reason": "章首变化足够"}
    if not (text or "").strip():
        return text, {"applied": False, "reason": "正文为空"}

    from app.style import stylometry

    # 只改开头 1–2 段，整章字数应贴着原文；不要把 max_chars 的硬上限压进来：
    # 原文本身可能已超过 2160（2392 字），再拿 2160 当 hi 会出现 lo>hi 的死区间。
    lo = max(1, int(len(text) * 0.92))
    hi = max(lo + 1, int(len(text) * 1.15))
    before_dialogue = stylometry.dialogue_char_count(text)
    before_paras = len(stylometry.paragraphs(text))
    opening = first_paragraph(text)

    user = f"""下面这段小说章节的开头，连续几章都用时间词起笔。请只改开头 1–2 段：

1. **不要用时间词开头**（第二天/次日/上午/下午/傍晚/七月底/夏天…都不行）；
2. 从动作、对白、物件、声音或人物状态切入；
3. 时间锚点必须保留，但放到这一两段的第二三句或第二段，不能丢；
4. 不改变情节、人物、对白内容；其余正文逐字保留；
5. 整章字数控制在 {lo}–{hi} 字；
6. 只输出完整正文，不要解释，不要标题，不要代码块。

【原开头】
{opening}

【正文】
{text}"""
    system = "你是中文小说编辑，只改章首切入方式，不改情节与对白。"

    try:
        prov = provider.variant(thinking_off=True, max_tokens=131072)
    except Exception:  # noqa: BLE001
        prov = provider

    last: dict = {"applied": False, "reason": "未执行"}
    for attempt in (1, 2):
        try:
            try:
                got = (prov.chat(system, user, temperature=0.3) or "").strip()
            except TypeError:
                got = (prov.chat(system, user) or "").strip()
        except Exception as exc:  # noqa: BLE001
            last = {"applied": False, "reason": f"调用失败 {type(exc).__name__}"}
            continue
        got = _strip_thinking(got)
        if not got:
            last = {"applied": False, "reason": "空输出"}
            continue
        if len(got) < lo or len(got) > hi:
            last = {"applied": False,
                    "reason": f"字数越界 {len(got)}（允许 {lo}–{hi}）"}
            continue
        after_paras = len(stylometry.paragraphs(got))
        if not (before_paras * 0.9 <= after_paras <= before_paras * 1.1):
            last = {"applied": False,
                    "reason": f"段数变化过大 {before_paras} → {after_paras}"}
            continue
        if stylometry.dialogue_char_count(got) < before_dialogue * 0.9:
            last = {"applied": False, "reason": "对白被删减"}
            continue
        new_head = first_paragraph(got)
        if _is_time_opening(got):
            last = {"applied": False, "reason": "新开头仍然是时间词"}
            continue
        # 时间锚点不能丢：前 3 段里仍要能找到时间线索。
        first_three = "\n".join(stylometry.paragraphs(got)[:3])
        if not _TIME_CUE.search(first_three):
            last = {"applied": False, "reason": "开头三段落里没有时间锚点"}
            continue
        return got, {
            "applied": True,
            "attempt": attempt,
            "before_opening": opening[:120],
            "after_opening": new_head[:120],
        }
    return text, last
