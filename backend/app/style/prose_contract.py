# -*- coding: utf-8 -*-
"""参考书语感合同：把蒸馏里的「文笔量化审计」变成可执行的硬指标。

为什么需要：
- 旧档案把实测句长/对白/省略号写成「观测分布，不是目标值」，模型会当成背景知识；
- 结果：参考书句长 25.5 字、短句≤5 字 5.8%，生成却仍是 19 字 / 11.7%，读起来更碎。
本模块只做两件事：从 `文笔量化审计` 规则里抽数字，渲染成短小的硬指标块。
"""
from __future__ import annotations

import re

_AUDIT_KEY = "文笔量化审计"


def _audit_text(style_narrative: dict | None) -> str:
    rules = (style_narrative or {}).get("rules") or {}
    rows = rules.get(_AUDIT_KEY)
    if not isinstance(rows, list):
        return ""
    parts: list[str] = []
    for row in rows:
        if isinstance(row, dict):
            parts.append(str(row.get("rule") or ""))
        else:
            parts.append(str(row or ""))
    return "\n".join(parts)


def _first(text: str, pattern: str) -> float | None:
    match = re.search(pattern, text)
    if not match:
        return None
    try:
        return float(match.group(1))
    except (TypeError, ValueError):
        return None


def extract_targets(style_narrative: dict | None) -> dict:
    """从审计规则里抽参考书数字；抽不到返回空 dict（不瞎编）。"""
    text = _audit_text(style_narrative)
    if not text:
        return {}
    # 优先取「全书 … 中位数」那行；没有就用第一个「句长 X 字」。
    median = ""
    for line in text.splitlines():
        if "中位数" in line:
            median = line
            break
    source = median or text
    sentence_values = [
        float(value) for value in re.findall(
            r"句长\s*([\d.]+)(?:±[\d.]+)?\s*字", source)
    ]
    targets = {
        "sentence_mean": (
            round(sum(sentence_values) / len(sentence_values), 1)
            if sentence_values else None
        ),
        "short5_pct": _first(source, r"短句\s*[(（]≤5\s*字[)）]\s*占(?:比)?\s*([\d.]+)%"),
        "dialogue_pct": _first(source, r"对白占正文\s*([\d.]+)%"),
        "question_per_k": _first(source, r"问号\s*([\d.]+)\s*/\s*千字"),
        "ellipsis_per_k": _first(source, r"省略号\s*([\d.]+)\s*/\s*千字"),
        "emotion_per_k": _first(source, r"情绪直陈\s*([\d.]+)\s*/\s*千字"),
        "action_per_k": _first(source, r"动作承载\s*([\d.]+)\s*/\s*千字"),
        # 段落节奏：参考书大量「一两句成段」，这是读起来像不像的关键，
        # 但旧渲染把这一项从提示里摘掉了（`include_short_para=False`）。
        "one_two_para_pct": _first(text, r"一两句短段占\s*([\d.]+)%"),
        "dialogue_start_pct": _first(text, r"对白开头段占\s*([\d.]+)%"),
    }
    return {key: value for key, value in targets.items() if value is not None}


def render_contract(style_narrative: dict | None) -> str:
    """把参考书数字渲染成短块；没有审计数据时返回空串（行为不变）。"""
    t = extract_targets(style_narrative)
    if not t:
        return ""
    lines = [
        "【语感硬指标（来自参考书实测，写完按此自检；不是泛泛建议）】",
    ]
    mean = t.get("sentence_mean")
    if mean:
        lines.append(
            f"- 句长均值：参考 {mean:.1f} 字，本篇不低于 {max(1, mean - 2):.0f} 字；"
            "连续短句要并成带逗号的长句。")
    short5 = t.get("short5_pct")
    if short5 is not None:
        cap = max(8.0, short5 * 1.4)
        lines.append(
            f"- 短句（≤5 字）：参考 {short5:.1f}%，本篇不超过 {cap:.1f}%；"
            "不要把每个动作都切成一句。")
    dialogue = t.get("dialogue_pct")
    if dialogue is not None:
        low = max(5.0, dialogue - 4)
        high = dialogue + 4
        lines.append(
            f"- 对白占正文：参考 {dialogue:.1f}%，本篇控制在 {low:.0f}–{high:.0f}%；"
            "对话不解释设定/规则，解释放叙述或让人物用动作带过。")
    # 段落节奏（一两句成段 / 对白开头段）暂不写进合同：实测把它写成
    # 「一个动作就分段」会让模型把句子也切碎，句长从 23.2 掉到 20.4、
    # 短句占比从 4.8% 涨到 13.9%，反而更像 AI 腔。字段保留在 extract_targets，
    # 等有更精确的「短段但长句」写法再启用。
    lines.append(
        "- 对白分段：每句对白单独成段；同一段里不要出现两个人的引语，"
        "也不要把对白和解释挤在一段。")
    lines.append(
        "- 少用比喻：只允许落在具体可见的物件/动作上；不要用比喻解释心理、"
        "关系或处境（如“像在报天气预报”“像站着说话不腰疼”），一段最多一个。")
    lines.append(
        "- 比喻要对得上：本体和喻体必须有共同点；想不出共同点就删掉，"
        "不要为了写景硬造与场景无关的喻体。")
    lines.append(
        "- 不解释潜台词：不要写“这话是冲着X说的，眼睛却看着Y”“他自己都觉得……”"
        "“眼睛里有一种说不清的东西”；把判断留给动作和下一句对白。")
    lines.append(
        "- 能一句写完的，不写三句：同一个信息不要用“动作+心理+比喻”重复三遍；"
        "删掉只为堆信息、不推动场景的成段回忆与环境清单；若一段短闲笔能落在具体"
        "物件、声音或感官上、带出情绪余味，可以留。")
    lines.append(
        "- 动作要接得上：人物站在哪、手里拿着什么、东西放在哪，前后一致；"
        "东西藏起来了，后文要写怎么拿出来。")
    lines.append(
        "- 视角守住：只写主角能看到、听到、推断到的；不要替别人下"
        "“她肯定听见了”“她装没听见”这种判断。")
    lines.append(
        "- 对白前先确认谁在场、上一句是谁问的；不要把 A 的问题或回答安到 B 头上。")
    lines.append(
        "- 段尾停在动作或一句对白上；也可以收在一个看得见的具体物件、声音或感官上"
        "（一处不解释的意象式收束是鼓励的抒情，不必点明含义）；不要用空泛比喻、"
        "景物套话或心理总结替读者下结论。")
    ellipsis = t.get("ellipsis_per_k")
    if ellipsis is not None:
        lines.append(
            f"- 省略号：参考 {ellipsis:.1f}/千字，本篇 "
            f"{max(0.3, ellipsis * 0.7):.1f}–{ellipsis * 1.4:.1f}/千字；"
            "破折号不超过 1/千字。")
    emotion = t.get("emotion_per_k")
    if emotion is not None:
        lines.append(
            f"- 情绪直陈：参考 {emotion:.1f}/千字，本篇不超过 "
            f"{max(0.5, emotion * 1.3):.1f}/千字；情绪优先用动作、物件和环境承载。")
    action = t.get("action_per_k")
    if action is not None:
        lines.append(
            f"- 动作承载：参考 {action:.1f}/千字，本篇不低于 "
            f"{max(0.3, action * 0.8):.1f}/千字。")
    return "\n".join(lines)
