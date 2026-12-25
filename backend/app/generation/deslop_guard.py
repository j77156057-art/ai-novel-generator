# -*- coding: utf-8 -*-
"""去 AI 味定向重写：只改被规则标记的句子，删除优先。

与 `continuity_guard` 同一条纪律：纯检测 + 一次定向改写，失败保留原稿。
不新增剧情、不改人名/数字/伏笔，删除量受字数下限约束（不低于原文 92%）。
"""
from __future__ import annotations

import re

from app.generation import ai_flavor_catalog as catalog

_MIN_RATIO = 0.92
_MAX_RATIO = 1.08
_PARAGRAPH_TOLERANCE = 0.10
_DIALOGUE_MIN_RATIO = 0.90
_DIALOGUE_RE = re.compile(r"“[^”]*”|「[^」]*」")
_SECTION_END_RE = re.compile(
    r"【\s*(?:本节|本章|全文|全篇)?\s*(?:完|结束|终)\s*】\s*$"
)

#: 本轮定向改写必须真正下降的标记类：冒号倒信息、对白说理。
#: 只靠「总分下降」容易被删别的高分句蒙混过去——第 30 章实测总分降了、
#: 凝视清零，但冒号揭示与对白解释原样保留。这两类是本轮的核心目标。
_STRICT_RULE_IDS = ("p_colon_reveal", "p_dialogue_explain")

_SYSTEM = (
    "你是小说改稿编辑。任务不是重写，而是**去 AI 味**：只改下面标记的句子，"
    "删除优先——删掉后不丢信息、情绪、视角或伏笔的，直接删；有功能的只改表达。"
    "保留人名、地名、数字、物件与未揭晓的信息；禁止新增剧情、设定、人物、场景。"
    "只输出完整正文，不要解释。"
)


def _sentences(text: str) -> list[str]:
    """按句末标点切句，再把被切出去的闭合引号**并回上一句**。

    单纯 `re.split` 会把 `…谁改的？”` 切成 `…谁改的？` + `”…`，闭合引号
    被甩到下一句开头，下一句于是「含引号」，冒号揭示/对白解释两条判定
    全部失效（第 30 章实测 flagged=0）。这里只做「残引号并回」，不跨段
    合并，避免把整段对白当成一个标记句。
    """
    raw = [s.strip() for s in re.split(r"(?<=[。！？!?])\s*", text or "")
           if s.strip()]
    out: list[str] = []
    for sentence in raw:
        if sentence[0] in "”」" and out:
            out[-1] += sentence[0]
            rest = sentence[1:].strip()
            if rest:
                out.append(rest)
        else:
            out.append(sentence)
    return out


def _paragraph_count(text: str) -> int:
    return len([p for p in (text or "").split("\n") if p.strip()])


def _dialogue_chars(text: str) -> int:
    return sum(len(m.group(0)) for m in _DIALOGUE_RE.finditer(text or ""))


def _rule_count(report: dict, rule_id: str) -> int:
    """某条规则在报告里的命中数；没超阈值（不在 rules 里）记为 0。"""
    for rule in report.get("rules") or []:
        if rule.get("id") == rule_id:
            return int(rule.get("count") or 0)
    return 0


def _strip_output(text: str) -> str:
    text = text or ""
    if " </think>" in text:
        text = text.rsplit(" </think>", 1)[-1]
    text = re.sub(r"^\s*【\s*(?:本章)?正文\s*】\s*\n*", "", text, count=1)
    return _SECTION_END_RE.sub("", text).strip()


def _rule_priority(report: dict | None) -> dict[str, tuple[int, int, str]]:
    """规则优先级：high 在前、命中数多的在前、id 兜底定序。

    只用于**排序**标记句，不改变任何判据（`hits` / `score` / `rules` 与改造前
    逐字节相同）。
    """
    order: dict[str, tuple[int, int, str]] = {}
    for rule in (report or {}).get("rules") or []:
        if not isinstance(rule, dict) or not rule.get("id"):
            continue
        severity = str(rule.get("severity") or "")
        rank = 0 if severity == catalog.SEVERITY_HIGH else 1
        try:
            count = int(rule.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
        order[str(rule["id"])] = (rank, -count, str(rule["id"]))
    return order


def flagged_sentences(text: str, limit: int = 12, *, report: dict | None = None,
                      exempt=(), signals: dict | None = None) -> list[dict]:
    """抽出可指认的 AI 味句子；去重、保持原文顺序。

    判定统一走 `catalog.locate_all()`（36 条可定位规则），**不看阈值**：
    `p_colon_reveal` 阈值 3，而真实文本里 1 处冒号就该被指认——按 exceeded
    过滤会让标记句整体消失。

    Args:
        text: 待检正文。
        limit: 最多取几条（默认 12）。
        report: 已算好的 `catalog.scan()` 结果，避免重复扫描；不传则内部自行 scan。
        exempt: 已豁免的 rule_id（A9）→ 透传 `locate_all()`。
        signals: `narrative_signals.analyze()` 的结果（L1 联动链）。给了且
            `theme_statement > 0` 时，把主题明示句作为 `severity="mid"` 的候选
            补进来；`None` → 与改造前逐字节相同。

    Returns:
        `label` / `sentence` 是既有键（`_prompt()` 与 `engine.py` 读它们）；
        `rule_id` / `severity` / `span` / `paragraph` 是新增键，只增不改。
    """
    source = text or ""
    if not source.strip():
        return []
    spans = catalog.locate_all(source, exempt=exempt)
    if not spans:
        return []
    order = _rule_priority(report if report is not None else catalog.scan(source))
    spans.sort(key=lambda s: (order.get(s.rule_id, (1, 0, s.rule_id)), s.span[0]))
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for span in spans:
        key = (span.sentence, span.rule_id)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "label": catalog.flag_label(span.rule_id),
            "rule_id": span.rule_id,
            "severity": span.severity,
            "sentence": span.sentence,
            "span": [span.span[0], span.span[1]],
            "paragraph": span.paragraph,
        })
        if len(out) >= limit:
            break
    out.sort(key=lambda item: item["span"][0])
    if signals and int(signals.get("theme_statement") or 0) > 0:
        out.extend(_theme_candidates(source, out, signals, seen))
        out.sort(key=lambda item: (item["span"][0], item["span"][1]))
        out = out[:max(limit, 1)]
    return out


def _theme_candidates(source: str, existing: list[dict], signals: dict,
                      seen: set[tuple[str, str]]) -> list[dict]:
    """`narrative_signals` 的主题明示证据 → flagged 候选（`severity="mid"`）。"""
    out: list[dict] = []
    for item in (signals.get("evidence") or []):
        if not isinstance(item, dict) or item.get("signal") != "theme_statement":
            continue
        quote = str(item.get("quote") or "").strip()
        if not quote or quote in {entry["sentence"] for entry in existing}:
            continue
        start = item.get("start")
        end = item.get("end")
        if not isinstance(start, int) or not isinstance(end, int):
            start = source.find(quote)
            if start < 0:
                continue
            end = start + len(quote)
        if (quote, "n_theme_statement") in seen:
            continue
        seen.add((quote, "n_theme_statement"))
        out.append({
            "label": "主题明示",
            "rule_id": "n_theme_statement",
            "severity": "mid",
            "sentence": quote,
            "span": [start, end],
            "paragraph": source.count("\n", 0, start),
        })
    return out


def build_report(text: str, reference_texts=None, *, exempt=(),
                 signals: dict | None = None) -> dict:
    """一次扫描 + 报告。

    `exempt`（A9）**必须同时传给 `scan` 与 `flagged_sentences`**——只传一处
    会让被豁免规则留在另一侧（例如 marked 句还在、但 rules 里没了），
    `deslop_rewrite_once` 的 before/after 就会按两套口径比分数。
    `signals`（L1）透传给 `flagged_sentences`；`None` → 与改造前逐字节相同。
    """
    skip = tuple(str(item) for item in (exempt or ()) if str(item))
    report = catalog.scan(text, reference_texts=reference_texts, exempt=skip)
    exceeded = [r for r in report["rules"] if r["exceeded"]]
    gaze = next(
        (int(r.get("count") or 0) for r in report["rules"]
         if r["id"] == "p_gaze"), 0)
    return {
        "hits": len(exceeded),
        "score": sum(int(r.get("count") or 0) for r in exceeded),
        "gaze_count": gaze,
        "rules": [
            {"id": r["id"], "label": r["label"], "count": r["count"],
             "severity": r["severity"], "hint": r["hint"]}
            for r in exceeded
        ],
        "flagged": flagged_sentences(text, report=report, exempt=skip,
                                     signals=signals),
        # 只读回显：本次被豁免的 rule_id（不进 `scan()` 的 rules）。
        "exempted": sorted(set(skip)),
    }


def _prompt(text: str, flagged: list[dict], gaze_count: int,
            gaze_max: int, *, lessons: str = "") -> tuple[str, str]:
    """`lessons`（A12）= 上一次「改了还会犯」的教训块；空串时 prompt 与改造前逐字节相同。"""
    lines = "\n".join(
        f"- [{item['label']}] {item['sentence']}" for item in flagged
    ) or "（无）"
    block = f"\n\n【上一轮没改动的教训】\n{lessons}" if (lessons or "").strip() else ""
    user = f"""下面这段正文有一些 AI 味句子。请只改这些句子，其余逐字保留。

【标记句】
{lines}

【硬性上限】
全章「看着/盯着/看了一眼」共 {gaze_count} 次，必须降到 ≤{gaze_max} 次；
优先删掉不承担信息的凝视。
线索不要一次给全：至少让角色看错、漏掉，或先注意到无关细节。
角色不解释隐喻；解释性台词改成动作、反问或不相干的话。
冒号揭示：把「A：B」拆成两句，或改成动作/逗号；一段最多一个冒号，列举用句号断开。
对白解释：删掉「因为/就是/意思是/也就是说」这类说理连接；让角色答非所问、打断，或改成动作。

【硬性要求】
1. 删除优先：删掉后不丢信息、情绪、视角或伏笔的，直接删；有功能的只改表达。
2. 保留人名、地名、数字、物件与未揭晓的信息；不得新增剧情、设定、人物、场景。
3. 删除量不超过原文 15%；改后字数不得低于原文 92%。
4. 不冲突的句子逐字保留；不增删段落；对白不许整体删掉。
5. 只输出完整正文，不要解释、不要 Markdown 标记。

【原文】
{text}{block}
"""
    return _SYSTEM, user


def deslop_rewrite_once(
    provider,
    text: str,
    flagged: list[dict],
    max_chars: int | None = None,
    *,
    reference_texts=None,
    force_gaze: bool = False,
    gaze_max: int = 6,
    exempt=(),
    lessons: str = "",
) -> tuple[str, dict]:
    """一次定向去 AI 味；不达标保留原稿。"""
    # before / after 必须用**同一份** exempt，否则分数可比性失真。
    before = build_report(text, reference_texts, exempt=exempt)
    strict_ids = [rid for rid in _STRICT_RULE_IDS
                  if _rule_count(before, rid) > 0]
    info = {
        "applied": False, "attempt": 0,
        "before_hits": before["hits"], "after_hits": before["hits"],
        "before_score": before["score"], "after_score": before["score"],
        "before_gaze": before["gaze_count"],
        "after_gaze": before["gaze_count"],
        "strict_ids": strict_ids, "dropped_rules": [],
        "reason": "",
    }
    if not text.strip():
        info["reason"] = "正文为空"
        return text, info
    if not flagged:
        info["reason"] = "没有可指认的标记句"
        return text, info

    try:
        from app.style.consistency import length_limits

        limit_max = int(length_limits(max_chars or len(text))["max"])
    except Exception:  # noqa: BLE001
        limit_max = max(len(text), 1)

    before_len = len(text)
    lo = max(1, int(before_len * _MIN_RATIO))
    growth_hi = max(lo + 1, int(before_len * _MAX_RATIO))
    hi = min(limit_max, growth_hi) if limit_max > before_len else growth_hi
    hi = max(hi, lo + 1)
    before_paras = _paragraph_count(text)
    before_dialogue = _dialogue_chars(text)

    system, user = _prompt(text, flagged, before["gaze_count"], gaze_max,
                           lessons=lessons)
    try:
        prov = provider.variant(thinking_off=True, max_tokens=131072)
    except Exception:  # noqa: BLE001
        prov = provider

    last: dict = {"reason": "未执行"}
    for attempt in (1, 2):
        info["attempt"] = attempt
        user_try = user if attempt == 1 else user + (
            f"\n\n【重试】上一次输出不合格（{last.get('reason')}）。"
            f"这次只改标记句，其余逐字保留；字数 {lo}–{hi}。"
        )
        try:
            try:
                got = (prov.chat(system, user_try, temperature=0.25) or "")
            except TypeError:
                got = (prov.chat(system, user_try) or "")
        except Exception as exc:  # noqa: BLE001
            last = {"reason": f"调用失败 {type(exc).__name__}"}
            continue

        got = _strip_output(got)
        if not got:
            last = {"reason": "空输出"}
            continue
        if not (lo <= len(got) <= hi):
            last = {"reason": f"字数越界 {len(got)}（允许 {lo}–{hi}）"}
            continue
        after_paras = _paragraph_count(got)
        if before_paras and not (
            before_paras * (1 - _PARAGRAPH_TOLERANCE)
            <= after_paras
            <= before_paras * (1 + _PARAGRAPH_TOLERANCE)
        ):
            last = {"reason": f"段数变化过大 {before_paras} → {after_paras}"}
            continue
        after_dialogue = _dialogue_chars(got)
        if before_dialogue and after_dialogue < before_dialogue * _DIALOGUE_MIN_RATIO:
            last = {"reason": "对白被整段删掉"}
            continue

        after = build_report(got, reference_texts, exempt=exempt)
        if force_gaze and after["gaze_count"] >= before["gaze_count"]:
            last = {
                "reason": (f"凝视动作未下降 {before['gaze_count']} → "
                           f"{after['gaze_count']}"),
                "report": after,
            }
            continue
        # 冒号揭示/对白解释是本轮核心目标：至少一类真正下降才算过关，
        # 不允许用删别的高分句来凑总分下降。
        dropped = [rid for rid in strict_ids
                   if _rule_count(after, rid) < _rule_count(before, rid)]
        if strict_ids and not dropped:
            last = {
                "reason": "冒号揭示/对白解释未下降",
                "report": after,
            }
            continue
        if after["score"] >= before["score"]:
            last = {
                "reason": f"AI 味未下降 {before['score']} → {after['score']}",
                "report": after,
            }
            continue

        info.update({
            "applied": True, "attempt": attempt,
            "after_hits": after["hits"], "after_score": after["score"],
            "after_gaze": after["gaze_count"],
            "after_chars": len(got), "before_chars": before_len,
            "dropped_rules": dropped,
            "reason": "",
        })
        return got, info

    info["reason"] = last.get("reason") or "改写未采纳"
    return text, info
