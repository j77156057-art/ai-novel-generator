# -*- coding: utf-8 -*-
"""跨块连续性账本：人物状态、关键物件、关键规则。

块级生成只看最近十几章，容易把「已经被收走的人」又写回来，或把已经
用掉的物件再拿出来。本模块用确定性规则维护一份轻量账本：

- 人物：最近一次出现是「在场」还是「离场」（被收走/归零/死亡/消失）；
- 物件：伞骨、地图、母杯、代划券等最后一次出现的章号与片段；
- 规则：带「规矩/规则/不能/必须/只能」的短句。

账本存 ``project.plot_bible["continuity"]``，只做提示，不阻断生成。
"""
from __future__ import annotations

import re
from typing import Any

#: 人物离场信号（正则：支持「被收账人带走」这类中间插人名的写法）。
EXIT_PATTERNS = (
    r"被[^。；，]{0,10}带走",
    r"被[^。；，]{0,10}收走",
    r"归零",
    r"死了",
    r"死亡",
    r"消失",
    r"退场",
    r"不在了",
)
#: 人物在场信号。
PRESENT_WORDS = (
    "出现", "回来", "还活着", "赶到", "站在", "走进", "在场",
)
#: 人物做动作的信号（只看名字后面的 4 个字，避免把「老葛翻出老赵的印章」
#: 误判成老赵在场）。
ACTION_WORDS = (
    "说", "问", "答", "笑", "站", "走", "来", "递", "接", "拿",
    "看", "翻", "喝", "坐", "在", "点头", "摇头",
)
#: 名字前面是这些字时，人名是宾语/被替者（「老葛替老赵看店」），
#: 不能据此判定本人在场。
OBJECT_PREFIXES = (
    "替", "帮", "给", "让", "叫", "和", "跟", "与", "把", "被",
    "由", "对", "问", "找", "等", "看",
)
#: 需要追踪的关键物件。
OBJECTS = (
    "伞骨", "地图", "母杯", "代划券", "送行簿", "底账", "钥匙",
    "小票", "空杯", "旧杯", "收据本",
)
#: 规则句信号。
RULE_WORDS = ("规矩", "规则", "不能", "必须", "只能")
#: 人物/物件在账本里保留的章数窗口。
CHARACTER_WINDOW = 120
OBJECT_WINDOW = 60
#: 离场人物不按窗口丢弃：几百章后复出正是要防的事；只限制条数。
EXIT_MAX = 8
PRESENT_MAX = 8
MAX_RULES = 12


def empty_ledger() -> dict[str, Any]:
    return {"characters": {}, "objects": {}, "rules": []}


def _clip(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else str(value or "")
    return text[:limit]


def _is_attributive_reference(after: str) -> bool:
    """「老赵说的墙外入口」是引用旧话，不等于老赵本人到场。"""
    for word in ACTION_WORDS:
        if after.startswith(word) and after[len(word):len(word) + 1] == "的":
            return True
    return False


def update_ledger(
    ledger: dict | None,
    events: list[dict],
    characters: list[dict] | None,
    upto_chapter: int,
) -> dict:
    """用一批事件更新账本；返回新账本（不原地修改传入对象）。"""
    base = ledger if isinstance(ledger, dict) else {}
    data = {
        "characters": dict(base.get("characters") or {}),
        "objects": dict(base.get("objects") or {}),
        "rules": list(base.get("rules") or []),
    }
    names = [
        str(card.get("name") or "")
        for card in (characters or [])
        if isinstance(card, dict) and card.get("name")
    ]
    for event in events or []:
        if not isinstance(event, dict):
            continue
        try:
            chapter = int(event.get("chapter") or upto_chapter)
        except (TypeError, ValueError):
            chapter = upto_chapter
        summary = str(event.get("summary") or event.get("text") or "")
        if not summary:
            continue
        for name in names:
            positions = [
                matched.start()
                for matched in re.finditer(re.escape(name), summary)
            ]
            if not positions:
                continue
            # 取最后一次出现：同一章里“先被收走、后回来”应以后者为准。
            index = positions[-1]
            before = summary[max(0, index - 2): index]
            after = summary[index + len(name): index + len(name) + 20]
            if after.startswith("的"):
                # 「老赵的印章」「林甜甜的杯」是物件/杯账，不代表本人在场。
                continue
            if before.endswith(OBJECT_PREFIXES):
                # 「老葛替老赵看店」：老赵是宾语，不是本人在场。
                continue
            if _is_attributive_reference(after):
                # 「老赵说的墙外入口」：只是引用，不刷新在场状态。
                continue
            previous = data["characters"].get(name) or {}
            status = str(previous.get("status") or "在场")
            if any(re.search(pattern, after) for pattern in EXIT_PATTERNS):
                status = "离场"
            elif (
                any(word in after[:4] for word in ACTION_WORDS)
                or any(word in after for word in PRESENT_WORDS)
            ):
                status = "在场"
            else:
                # 只是被提及（回忆、旧物、别人转述），不改状态也不刷新章号。
                continue
            data["characters"][name] = {
                "status": status,
                "chapter": chapter,
            }
        for obj in OBJECTS:
            index = summary.find(obj)
            if index < 0:
                continue
            data["objects"][obj] = {
                "chapter": chapter,
                "snippet": _clip(
                    summary[max(0, index - 10): index + len(obj) + 24], 70),
            }
        if any(word in summary for word in RULE_WORDS):
            for sentence in re.split(r"[。；]", summary):
                if any(word in sentence for word in RULE_WORDS):
                    rule = _clip(sentence.strip(), 60)
                    if rule and rule not in data["rules"]:
                        data["rules"].append(rule)
                    break
    data["rules"] = data["rules"][-MAX_RULES:]
    return data


def render_ledger(
    ledger: dict | None,
    chapter_no: int,
    *,
    max_chars: int = 700,
) -> str:
    """渲染提示块；没有可用条目返回空串。"""
    if not isinstance(ledger, dict):
        return ""
    lines = ["【连续性账本（必须遵守；已离场人物不得无解释复出）】"]
    exited: list[tuple[int, str]] = []
    present: list[tuple[int, str]] = []
    for name, info in (ledger.get("characters") or {}).items():
        if not isinstance(info, dict):
            continue
        try:
            last = int(info.get("chapter") or 0)
        except (TypeError, ValueError):
            continue
        status = str(info.get("status") or "在场")
        entry = f"{name}：{status}（第{last}章）"
        if status == "离场":
            # 离场人物不按 120 章窗口丢弃，否则几百章后复出时账本已经忘了。
            exited.append((last, entry))
        elif chapter_no - last <= CHARACTER_WINDOW:
            present.append((last, entry))
    exited.sort(key=lambda item: item[0], reverse=True)
    present.sort(key=lambda item: item[0], reverse=True)
    characters = [
        entry for _, entry in (exited[:EXIT_MAX] + present[:PRESENT_MAX])
    ]
    if characters:
        lines.append("人物：" + "；".join(characters))
    objects = []
    for name, info in (ledger.get("objects") or {}).items():
        if not isinstance(info, dict):
            continue
        try:
            last = int(info.get("chapter") or 0)
        except (TypeError, ValueError):
            continue
        if chapter_no - last <= OBJECT_WINDOW:
            objects.append(
                f"{name}（第{last}章：{_clip(info.get('snippet'), 50)}）"
            )
    if objects:
        lines.append("物件：" + "；".join(objects[:8]))
    rules = [str(item) for item in (ledger.get("rules") or []) if item]
    if rules:
        lines.append("规则：" + "；".join(rules[-5:]))
    if len(lines) == 1:
        return ""
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[:max_chars].rstrip() + "…"
