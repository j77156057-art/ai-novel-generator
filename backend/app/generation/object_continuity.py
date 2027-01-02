# -*- coding: utf-8 -*-
"""物件连续性检查（P2，**只报告、不阻断、不改正文**）。

## 检什么

在 P0（KG 物品身份归并）与 P1（物品持有单一账本）之后，普通项目生成时仍可能出现
「物件归属/动作」层面的软冲突。本模块是**确定性、零模型调用**的轻量检查，只把命中
写进 `quality["object_continuity"]` 与 `warnings`，**不参与 `passed`、不触发重写**：

1. ``possible_holder_conflict``：正文中某句提到账本物品，同时出现**非账本持有者**的
   角色，且该角色以「把/将/递给/交给/塞进/拿着…」等动作处置该物件、句中没有出现
   账本持有者（避免把「甲把信还给乙」这类合法转交误报）——提示人工核对是否写歪归属。
2. ``object_action_restart``：正文中「物件 + 处置动作」的句子与**前两段**里同一物件的
   句子高度重合（归一化后最长公共子串 ≥ 12 字或 10-gram Jaccard ≥ 0.45）——提示
   「线索重启」（上一段已经做过的事，本段又写了一遍）。
3. ``ledger_conflicts``：账本内部记录的旧持有者冲突（`item_ledger` 的
   ``conflicts``），结构化列出但不刷告警（设定卡/账本已注明「另有旧记录」）。

全部为启发式「提示」，`severity="info"`、`mode="report"`；不冒充语义裁判。

## 口径

- 物品以 ``item_identity.group_items`` 归并后的组为准（别名/曾用名都参与匹配）；
- 角色名来自项目剧情圣经 ``characters`` 与 KG ``kind="character"`` 实体；
- 对照文本取同项目 ``generations`` 中早于当前段的最近 2 段（`text` 非空）；
- 没有物品实体/没有账本行时返回 ``checked_items=0``，调用方不写 quality 键。
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from app.kg.item_ledger import build_item_ledger

VERSION = "object-continuity-v1"
MAX_ISSUES = 12

#: 处置/转移类动词（判断「谁在动这个物件」）。
_ACTION_VERBS = (
    "把", "将", "拿", "攥", "握", "抱", "揣", "收", "藏", "塞", "放", "递",
    "交", "还", "借", "抢", "夺", "装", "掏", "拆", "撕", "打开", "拉",
)
#: 位置/容器词（判断「物件在谁的容器/手里」）。
_PLACE_WORDS = (
    "箱", "包", "袋", "抽屉", "口袋", "手", "怀", "侧袋", "书包", "行李",
    "柜", "桌", "床", "窗台", "兜",
)

_SENT_SPLIT = re.compile(r"[。！？!?…\n]+")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text or "") if s and s.strip()]


def _known_characters(db: Any, project: Any) -> list[str]:
    """项目人物名（剧情圣经 + KG 角色实体）；只用于判断「非持有者在场」。"""
    names: list[str] = []
    bible = getattr(project, "plot_bible", None)
    if isinstance(bible, dict):
        for char in bible.get("characters") or []:
            if isinstance(char, dict):
                name = str(char.get("name") or "").strip()
                if name:
                    names.append(name)
    try:
        from sqlalchemy import select

        from app.models import KgEntity
        from app.kg.book_scope import prompt_scope_book_ids, scope_sql_values
        from sqlalchemy import func

        scope = scope_sql_values(prompt_scope_book_ids(project))
        rows = db.scalars(
            select(KgEntity).where(
                KgEntity.project_id == getattr(project, "id", None),
                KgEntity.kind == "character",
                func.coalesce(KgEntity.novel_id, -1).in_(scope),
            )
        ).all()
        for row in rows:
            name = str(row.canonical_name or "").strip()
            if name:
                names.append(name)
    except Exception:  # noqa: BLE001 —— 角色名单是增强，失败只用剧情圣经
        pass
    out: list[str] = []
    for name in names:
        if name and name not in out:
            out.append(name)
    return out


def _prior_texts(db: Any, project: Any, current_seg: int | None,
                 explicit: Iterable[str] | None = None) -> list[str]:
    if explicit is not None:
        return [str(t) for t in explicit if t]
    if current_seg is None or db is None:
        return []
    try:
        from sqlalchemy import select

        from app.models import Generation

        rows = db.scalars(
            select(Generation.text)
            .where(
                Generation.project_id == getattr(project, "id", None),
                Generation.segment_no.in_((int(current_seg) - 2, int(current_seg) - 1)),
                Generation.text.is_not(None),
            )
            .order_by(Generation.segment_no.desc())
        ).all()
        return [str(t) for t in rows if t]
    except Exception:  # noqa: BLE001
        return []


def _lcs_len(a: str, b: str) -> int:
    """两串的最长公共子串长度（滚动数组）。"""
    if not a or not b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = [0] * (len(b) + 1)
    best = 0
    for ch in a:
        cur = [0] * (len(b) + 1)
        for j, other in enumerate(b, 1):
            if ch == other:
                v = prev[j - 1] + 1
                cur[j] = v
                if v > best:
                    best = v
        prev = cur
    return best


def _norm(s: str) -> str:
    return re.sub(r"[\s，。、；：！？“”‘’「」『』（）()【】\[\]—…·,.!?:;\"']+", "", s or "")


def _grams(s: str, n: int = 10) -> set[str]:
    return {s[i:i + n] for i in range(0, max(0, len(s) - n + 1))}


def _mentions(sentence: str, names: Iterable[str]) -> list[str]:
    return [name for name in names if name and name in sentence]


def _holder_conflict_pattern(sentence: str, other: str, item_names: list[str]) -> bool:
    """非持有者是否在「处置/占有」该物件（句中没有账本持有者时才调用）。"""
    for item in item_names:
        if item not in sentence:
            continue
        # 1) other 之后紧跟 把/将/拿/塞/放/递/交给 … item（同一声明式短句，中间不跨逗号）
        #    要求 other 到动词之间不出现标点：避免「趁许南转身去关阳台门，把信封…」
        #    这类「other 只是状语、真正动作人是别人」的误报。
        for verb in _ACTION_VERBS:
            for m in re.finditer(re.escape(other), sentence):
                segment = sentence[m.start():]
                between = re.match(r"^[^，,；;。！？!?]{0,8}?" + re.escape(verb), segment)
                if not between:
                    continue
                after = segment[between.end():between.end() + 30]
                if item in after:
                    return True
        # 2) other 的 (箱子/包/手/侧袋…) … item
        m = re.search(re.escape(other) + r"的[^。；，]{0,10}?(?:" + "|".join(_PLACE_WORDS) + r")", sentence)
        if m:
            tail = sentence[m.start():]
            if item in tail or any(item in tail for item in item_names):
                return True
        # 3) item 在 other 的/手里/包里/箱里
        for m in re.finditer(re.escape(other), sentence):
            window = sentence[max(0, m.start() - 10):m.start() + len(other) + 10]
            if item in window and ("在" in window or "归" in window or "是" in window):
                # 只认「item 在 other ...」的相对顺序：item 出现在 other 之前
                if sentence.find(item) < m.start():
                    return True
    return False


def _has_action(sentence: str, item_names: Iterable[str]) -> bool:
    if not any(name in sentence for name in item_names):
        return False
    return any(verb in sentence for verb in _ACTION_VERBS)


def check_object_continuity(
    db: Any,
    project: Any,
    text: str,
    *,
    current_seg: int | None = None,
    prior_texts: Iterable[str] | None = None,
) -> dict[str, Any]:
    """返回物件连续性报告（只读、零模型调用、绝不抛异常给调用方之外的路径）。"""
    report: dict[str, Any] = {
        "version": VERSION,
        "mode": "report",
        "checked_items": 0,
        "issues": [],
        "ledger_conflicts": [],
        "passed": True,
    }
    try:
        rows = build_item_ledger(db, project, [], current_seg=current_seg)
    except Exception:  # noqa: BLE001 —— 账本读不到就只报「未检查」
        return report
    if not rows:
        return report

    report["checked_items"] = len(rows)
    sentences = _sentences(text or "")
    characters = _known_characters(db, project)
    prior = _prior_texts(db, project, current_seg, prior_texts)
    prior_sentences: list[tuple[str, str]] = []
    for ptext in prior:
        for s in _sentences(ptext):
            prior_sentences.append((s, _norm(s)))

    issues: list[dict[str, Any]] = []
    for row in rows:
        name = str(row.get("name") or "").strip()
        names = [n for n in dict.fromkeys([name, *(row.get("names") or [])]) if n]
        owner = str(row.get("owner") or "").strip()
        if not names:
            continue
        if row.get("conflicts"):
            report["ledger_conflicts"].append({
                "item": name, "owner": owner,
                "conflicts": list(row.get("conflicts") or []),
            })
        if not owner:
            continue
        for sentence in sentences:
            mentioned = [n for n in names if n in sentence]
            if not mentioned:
                continue
            # 1) 非持有者处置该物件（句中未出现账本持有者）
            if owner not in sentence:
                for other in characters:
                    if other == owner or other not in sentence:
                        continue
                    if _holder_conflict_pattern(sentence, other, mentioned):
                        issues.append({
                            "code": "possible_holder_conflict",
                            "severity": "info",
                            "item": name,
                            "ledger_owner": owner,
                            "other": other,
                            "segment_no": current_seg,
                            "evidence": sentence[:160],
                            "message": (
                                f"「{name}」账本持有者为 {owner}，本句出现 {other} 处置该物件"
                                "（疑似归属/位置漂移，请人工核对）"
                            ),
                        })
                        break
            # 2) 与前两段「物件+动作」句子高度重合 → 线索重启
            if _has_action(sentence, mentioned):
                cur_norm = _norm(sentence)
                cur_grams = _grams(cur_norm) if len(cur_norm) >= 10 else set()
                for ps, pn in prior_sentences:
                    if not any(n in ps for n in mentioned):
                        continue
                    common = _lcs_len(cur_norm, pn)
                    jac = (
                        len(cur_grams & _grams(pn)) / max(1, len(cur_grams | _grams(pn)))
                        if cur_grams and len(pn) >= 10 else 0.0
                    )
                    if common >= 12 or jac >= 0.45:
                        issues.append({
                            "code": "object_action_restart",
                            "severity": "info",
                            "item": name,
                            "ledger_owner": owner,
                            "segment_no": current_seg,
                            "evidence": sentence[:160],
                            "prior_evidence": ps[:160],
                            "similarity": {"lcs": common, "jaccard": round(jac, 3)},
                            "message": (
                                f"「{name}」相关动作与上一段高度重合（疑似把已写过的物件动作再写一遍）"
                            ),
                        })
                        break
            if len(issues) >= MAX_ISSUES:
                break
        if len(issues) >= MAX_ISSUES:
            break

    report["issues"] = issues
    report["passed"] = not issues
    return report
