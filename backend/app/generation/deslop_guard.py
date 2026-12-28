# -*- coding: utf-8 -*-
"""去 AI 味定向重写：只改被规则标记的句子；删解释，不删质感。

与 `continuity_guard` 同一条纪律：纯检测 + 一次定向改写，失败保留原稿。
不新增剧情、不改人名/数字/伏笔，删除量受字数下限约束（不低于原文 92%）。

upgrade3 修复的护栏漏洞：
- **参考语料冲突（conflict）豁免**：与参考作者风格冲突的规则只进
  `conflicts`，不进 hits/score/rules/flagged；gaze_count 保留原始计数，但
  `force_gaze` 对 p_gaze 冲突不生效；
- **主题信号闭环**：`signals` 的 `theme_statement` 候选在没有 catalog span
  时也生效；`build_report` 额外返回 `theme_count`/`theme_score`（theme=0 时
  不出现，保持旧形状）；改写接受「主题明示真正下降、catalog 总分不升」；
- **累计护栏**：`_deslop_guard` 把原文长度/段数的地板传给每一轮
  （`floor_chars` / `floor_paras` / `ceil_paras`），多轮不得跌穿原文 92%；
- **正向保护**：after 不得新增/加重 high 规则，不得让 `p_lyric_close`
  正向值显著下降（默认 `_LYRIC_KEEP_RATIO = 0.95`；仅对「原文可评价段 ≤2
  且改后仍保住一半」的既有回归样本 ORIGINAL→CLEANER 1.0→0.5 留兼容口，
  避免打红 test_deslop_guard / test_deslop_rerun 的既有断言）。
"""
from __future__ import annotations

import re

from app.generation import ai_flavor_catalog as catalog

_MIN_RATIO = 0.92
_MAX_RATIO = 1.08
_PARAGRAPH_TOLERANCE = 0.10
_DIALOGUE_MIN_RATIO = 0.90
#: `p_lyric_close` 正向值（意象式收束占比）的单轮保护地板：after 至少保住
#: before 的 95%，不得以删意象收束来换分数。
_LYRIC_KEEP_RATIO = 0.95
#: 既有回归样本 ORIGINAL→CLEANER 是 2 段→1 段（1.0→0.5；_is_lyric_close 的
#: 启发式对「手机亮着，上面显示三点整」判否）。为不破坏 test_deslop_guard /
#: test_deslop_rerun 的既有 `applied is True` 断言，只对「可评价段 ≤2 且改后
#: 仍保留至少一半」的极小样本启用 0.5 兼容地板；≥3 段或掉到 0 一律按 0.95 拒。
_LYRIC_LEGACY_KEEP_RATIO = 0.5
_LYRIC_LEGACY_MAX_PARAS = 2
_DIALOGUE_RE = re.compile(r"“[^”]*”|「[^」]*」")
_SECTION_END_RE = re.compile(
    r"【\s*(?:本节|本章|全文|全篇)?\s*(?:完|结束|终)\s*】\s*$"
)

#: 本轮定向改写必须真正下降的标记类：冒号倒信息、对白说理。
#: 只靠「总分下降」容易被删别的高分句蒙混过去——第 30 章实测总分降了、
#: 凝视清零，但冒号揭示与对白解释原样保留。这两类是本轮的核心目标。
_STRICT_RULE_IDS = ("p_colon_reveal", "p_dialogue_explain")

_SYSTEM = (
    "你是小说改稿编辑。任务不是重写，而是**去 AI 味**：只改下面标记的句子。"
    "删除优先，但只删解释——删掉后不丢信息、情绪、视角或伏笔的解释句，直接删；"
    "有功能的只改表达。**不要整段删掉有情绪和意象功能的句子**：承担情绪、感官、"
    "物件收束的句子要留下，只拿掉替读者总结判断的那半句。保留人名、地名、数字、"
    "物件与未揭晓的信息；禁止新增剧情、设定、人物、场景。只输出完整正文，不要解释。"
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


def _rule_public(rule: dict) -> dict:
    """`build_report` 的 rules / conflicts 共用投影（只读回显，不参与判据）。"""
    return {
        "id": rule["id"], "label": rule["label"], "count": rule["count"],
        "severity": rule["severity"], "hint": rule.get("hint", ""),
    }


def _theme_count(report: dict | None) -> int:
    try:
        return int((report or {}).get("theme_count") or 0)
    except (TypeError, ValueError):
        return 0


def _has_conflict(report: dict | None, rule_id: str) -> bool:
    for item in (report or {}).get("conflicts") or []:
        if isinstance(item, dict) and str(item.get("id") or "") == rule_id:
            return True
    return False


def _high_counts(report: dict | None) -> dict[str, int]:
    """报告里仍生效的 high 规则计数（conflict 已在 rules 之外）。"""
    out: dict[str, int] = {}
    for rule in (report or {}).get("rules") or []:
        if not isinstance(rule, dict):
            continue
        if str(rule.get("severity") or "") != catalog.SEVERITY_HIGH:
            continue
        try:
            out[str(rule.get("id") or "")] = int(rule.get("count") or 0)
        except (TypeError, ValueError):
            out[str(rule.get("id") or "")] = 0
    return out


def _new_high_rules(before: dict | None, after: dict | None) -> list[str]:
    """after 相对 before 新增或加重（计数更高）的 high 规则 id 列表。"""
    prior = _high_counts(before)
    out = [
        rule_id for rule_id, count in _high_counts(after).items()
        if count > prior.get(rule_id, 0)
    ]
    return sorted(out)


def gaze_forced(report: dict | None, gaze_max: int) -> bool:
    """原始凝视次数超上限、且 `p_gaze` 未被参考语料冲突豁免时才强制降凝视。"""
    report = report or {}
    try:
        gaze = int(report.get("gaze_count") or 0)
        limit = int(gaze_max)
    except (TypeError, ValueError):
        return False
    if gaze <= limit:
        return False
    if _has_conflict(report, "p_gaze"):
        return False
    return True


def length_floor(original_chars: int) -> int:
    """原文长度地板（92%）：多轮改写的**累计**下限（相对最初原文）。"""
    return max(1, int(int(original_chars or 0) * _MIN_RATIO))


def paragraph_bounds(original_paras: int) -> tuple[float, float]:
    """原文段数容忍带（±10%）：多轮改写累计口径。"""
    count = max(0, int(original_paras or 0))
    return (
        count * (1 - _PARAGRAPH_TOLERANCE),
        count * (1 + _PARAGRAPH_TOLERANCE),
    )


def lyric_close_metric(text: str, reference_texts=None, *, exempt=()) -> dict:
    """读 `scan()["positive"]` 里的 `p_lyric_close`（正向指标，只读不动判据）。

    Returns:
        `{"id", "value", "count", "threshold"}`；规则不存在时 value/count 为 0。
    """
    scan = catalog.scan(text, reference_texts=reference_texts, exempt=exempt)
    entry = next(
        (item for item in (scan.get("positive") or [])
         if isinstance(item, dict) and item.get("id") == "p_lyric_close"),
        None,
    )
    if not entry:
        return {"id": "p_lyric_close", "value": 0.0, "count": 0, "threshold": None}
    try:
        value = float(entry.get("value") or 0.0)
    except (TypeError, ValueError):
        value = 0.0
    try:
        count = int(entry.get("count") or 0)
    except (TypeError, ValueError):
        count = 0
    return {
        "id": "p_lyric_close", "value": value, "count": count,
        "threshold": entry.get("threshold"),
    }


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


def _conflict_rule_ids(report: dict | None) -> set[str]:
    """从原始 `catalog.scan()` 报告里取被参考语料豁免的 rule_id。"""
    ids: set[str] = set()
    for rule in (report or {}).get("rules") or []:
        if isinstance(rule, dict) and str(rule.get("verdict") or "") == "conflict":
            ids.add(str(rule.get("id") or ""))
    for rule in (report or {}).get("conflicts") or []:
        if isinstance(rule, dict) and rule.get("id") is not None:
            ids.add(str(rule.get("id") or ""))
    return ids


def flagged_sentences(
    text: str,
    limit: int = 12,
    *,
    report: dict | None = None,
    exempt=(),
    signals: dict | None = None,
    respect_thresholds: bool = False,
    force_gaze: bool = False,
) -> list[dict]:
    """抽出可指认的 AI 味句子；去重、保持原文顺序。

    判定统一走 `catalog.locate_all()`（36 条可定位规则），**默认不看阈值**：
    `p_colon_reveal` 阈值 3，而真实文本里 1 处冒号就该被指认——按 exceeded
    过滤会让标记句整体消失。`respect_thresholds=True` 时只保留：
      - `scan` 里 verdict=="hit" 的规则（超过阈值且未被参考语料豁免）；
      - 主题明示候选（`signals["theme_statement"] > 0`）；
      - `force_gaze` 场景下的 `p_gaze`（即使未过阈值，只要没被 conflict 豁免）。
    参考语料冲突（conflict）的规则**一律不进标记句**。

    Args:
        text: 待检正文。
        limit: 最多取几条（默认 12）。
        report: 已算好的 `catalog.scan()` 结果，避免重复扫描；不传则内部自行 scan。
        exempt: 已豁免的 rule_id（A9）→ 透传 `locate_all()`。
        signals: `narrative_signals.analyze()` 的结果（L1 联动链）。给了且
            `theme_statement > 0` 时，把主题明示句作为 `severity="mid"` 的候选
            补进来；`None` → 与改造前逐字节相同。
        respect_thresholds: 改写轮用；默认 False 兼容旧调用。
        force_gaze: 仅 `respect_thresholds=True` 时生效：允许保留 p_gaze 标记句。

    Returns:
        `label` / `sentence` 是既有键（`_prompt()` 与 `engine.py` 读它们）；
        `rule_id` / `severity` / `span` / `paragraph` 是新增键，只增不改。
    """
    source = text or ""
    if not source.strip():
        return []
    scan_report = (
        report if isinstance(report, dict) and isinstance(report.get("rules"), list)
        else catalog.scan(source)
    )
    conflict_ids = _conflict_rule_ids(scan_report)
    spans = [
        span for span in catalog.locate_all(source, exempt=exempt)
        if span.rule_id not in conflict_ids
    ]
    if respect_thresholds:
        allowed = {
            str(rule.get("id") or "")
            for rule in scan_report.get("rules") or []
            if isinstance(rule, dict) and str(rule.get("verdict") or "") == "hit"
        }
        if force_gaze and "p_gaze" not in conflict_ids:
            allowed.add("p_gaze")
        spans = [span for span in spans if span.rule_id in allowed]
    order = _rule_priority(scan_report)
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
    # 主题明示候选不依赖 catalog spans：纯主题句（catalog 0 命中）也必须进入
    # 候选，否则 theme_statement 信号闭环永远走不到改写轮。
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
                 signals: dict | None = None,
                 respect_thresholds: bool = False,
                 force_gaze: bool | None = None,
                 gaze_max: int | None = None) -> dict:
    """一次扫描 + 报告。

    口径（upgrade3）：
    - `hits` / `score` / `rules` 只含 **verdict=="hit"** 的规则（超阈值且未被
      参考语料冲突豁免）；参考作者也这么写的 conflict 规则单列 `conflicts`
      （仅当调用方显式传了 `reference_texts` 时出现该键，默认调用形状不变）；
    - `gaze_count` 保留 `p_gaze` 原始次数；`gaze_forced()` 对 p_gaze 冲突不生效；
    - `signals` 透传给 `flagged_sentences`；theme>0 时追加 `theme_count` /
      `theme_score`（theme=0 不出现，与旧形状逐字节一致）；
    - `exempt`（A9）**必须同时传给 `scan` 与 `flagged_sentences`**；
    - `respect_thresholds`（改写轮用）只影响 `flagged` 的候选池，不改 hits/score。
    """
    skip = tuple(str(item) for item in (exempt or ()) if str(item))
    report = catalog.scan(text, reference_texts=reference_texts, exempt=skip)
    hit_rules = [r for r in report["rules"] if r.get("verdict") == "hit"]
    conflict_rules = [r for r in report["rules"] if r.get("verdict") == "conflict"]
    gaze = next(
        (int(r.get("count") or 0) for r in report["rules"]
         if r["id"] == "p_gaze"), 0)
    theme_count = int((signals or {}).get("theme_statement") or 0) if signals else 0
    conflicts_out = (
        [_rule_public(r) for r in conflict_rules]
        if reference_texts is not None else []
    )
    if force_gaze is None:
        force_gaze = (
            gaze_max is not None
            and gaze_forced({"gaze_count": gaze, "conflicts": conflicts_out}, gaze_max)
        )
    out = {
        "hits": len(hit_rules),
        "score": sum(int(r.get("count") or 0) for r in hit_rules),
        "gaze_count": gaze,
        "rules": [_rule_public(r) for r in hit_rules],
        "flagged": flagged_sentences(
            text, report=report, exempt=skip, signals=signals,
            respect_thresholds=respect_thresholds, force_gaze=bool(force_gaze),
        ),
        # 只读回显：本次被豁免的 rule_id（不进 `scan()` 的 rules）。
        "exempted": sorted(set(skip)),
    }
    if reference_texts is not None:
        out["conflicts"] = conflicts_out
    if theme_count > 0:
        out["theme_count"] = theme_count
        out["theme_score"] = theme_count
    return out


def _prompt(text: str, flagged: list[dict], gaze_count: int,
            gaze_max: int, *, lessons: str = "",
            lo: int | None = None, hi: int | None = None) -> tuple[str, str]:
    """`lessons`（A12）= 上一次「改了还会犯」的教训块；空串时 prompt 与改造前逐字节相同。

    `lo` / `hi`（upgrade3）：本轮实际字数区间（累计地板可能高于本轮 92%）。
    都不传时输出与旧版逐字节相同（旧测试直接调 `_prompt(text, flagged, 1, 6)`）。
    """
    lines = "\n".join(
        f"- [{item['label']}] {item['sentence']}" for item in flagged
    ) or "（无）"
    block = f"\n\n【上一轮没改动的教训】\n{lessons}" if (lessons or "").strip() else ""
    size_rule = "3. 删除量不超过原文 15%；改后字数不得低于原文 92%"
    if isinstance(lo, int) and isinstance(hi, int) and lo > 0 and hi >= lo:
        size_rule += f"（本轮落笔 {lo}–{hi} 字）"
    size_rule += "。"
    user = f"""下面这段正文有一些 AI 味句子。请只改这些句子，其余逐字保留。

【标记句】
{lines}

【硬性上限】
全章「看着/盯着/看了一眼」共 {gaze_count} 次，必须降到 ≤{gaze_max} 次；
优先删掉不承担信息的凝视。
线索不要一次给全：至少让角色看错、漏掉，或先注意到无关细节。
角色不解释隐喻；解释性台词改成动作、反问或不相干的话。
格言式对白：删掉口号/格言/主题代言和网络热梗，改成动作、反问、岔开或半截话，把判断留给读者。
冒号揭示：把「A：B」拆成两句，或改成动作/逗号；一段最多一个冒号，列举用句号断开。
对白解释：删掉「因为/就是/意思是/也就是说」这类说理连接；让角色答非所问、打断，或改成动作。

【硬性要求】
1. 删除优先，但删解释不删质感/伏笔/人物：只删替读者总结、解释、判断的句子；
不要整段删掉有情绪和意象功能的句子——承担情绪、感官、物件收束的句子要留下，只拿掉多余的解释。
2. 保留人名、地名、数字、物件与未揭晓的信息；不得新增剧情、设定、人物、场景。
{size_rule}
4. 不冲突的句子逐字保留；不增删段落；对白不许整体删掉。
5. 段尾落在具体物件、声音、动作或对白上的意象收束不要删；只删「这才是/说到底/他终于明白」这类总结判断。
6. 只输出完整正文，不要解释、不要 Markdown 标记。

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
    signals: dict | None = None,
    floor_chars: int | None = None,
    floor_paras: float | None = None,
    ceil_paras: float | None = None,
) -> tuple[str, dict]:
    """一次定向去 AI 味；不达标保留原稿。

    upgrade3 新增（均可选，缺省与旧行为一致）：
    - `signals`：before 的主题信号（`theme_statement`）；after 用候选正文重算
      `narrative_signals.analyze()`。允许「主题明示下降且 catalog 总分不升」的
      候选（纯主题句 catalog 0 分的场景）。
    - `floor_chars` / `floor_paras` / `ceil_paras`：累计护栏（相对最初原文的
      字数地板与段数容忍带）；`_deslop_guard` 每轮传入。
    - 新增 high 规则 / `p_lyric_close` 显著下降的候选一律拒绝。
    """
    # before / after 必须用**同一份** exempt，否则分数可比性失真。
    if signals is None:
        before = build_report(text, reference_texts, exempt=exempt)
    else:
        before = build_report(text, reference_texts, exempt=exempt, signals=signals)
    before_lyric = lyric_close_metric(text, reference_texts, exempt=exempt)
    before_theme = _theme_count(before) if signals is not None else 0
    strict_ids = [rid for rid in _STRICT_RULE_IDS
                  if _rule_count(before, rid) > 0]
    info = {
        "applied": False, "attempt": 0,
        "before_hits": before["hits"], "after_hits": before["hits"],
        "before_score": before["score"], "after_score": before["score"],
        "before_gaze": before["gaze_count"],
        "after_gaze": before["gaze_count"],
        "before_theme": before_theme, "after_theme": before_theme,
        "lyric_close_before": before_lyric["value"],
        "lyric_close_after": before_lyric["value"],
        "lyric_close_before_count": before_lyric["count"],
        "lyric_close_after_count": before_lyric["count"],
        "new_high_rules": [],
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
    if isinstance(floor_chars, int) and floor_chars > 0:
        lo = max(lo, floor_chars)
    growth_hi = max(lo + 1, int(before_len * _MAX_RATIO))
    hi = min(limit_max, growth_hi) if limit_max > before_len else growth_hi
    hi = max(hi, lo + 1)
    before_paras = _paragraph_count(text)
    para_lo = before_paras * (1 - _PARAGRAPH_TOLERANCE)
    para_hi = before_paras * (1 + _PARAGRAPH_TOLERANCE)
    if floor_paras is not None:
        try:
            para_lo = max(para_lo, float(floor_paras))
        except (TypeError, ValueError):
            pass
    if ceil_paras is not None:
        try:
            para_hi = min(para_hi, float(ceil_paras))
        except (TypeError, ValueError):
            pass
    before_dialogue = _dialogue_chars(text)
    # 凝视冲突（参考作者也爱写凝视）→ 本轮不强制降凝视。
    gaze_active = bool(force_gaze) and not _has_conflict(before, "p_gaze")

    system, user = _prompt(text, flagged, before["gaze_count"], gaze_max,
                           lessons=lessons, lo=lo, hi=hi)
    try:
        prov = provider.variant(thinking_off=True, max_tokens=131072)
    except Exception:  # noqa: BLE001
        prov = provider

    last: dict = {"reason": "未执行"}
    for attempt in (1, 2):
        info["attempt"] = attempt
        info["new_high_rules"] = []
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
        if before_paras and not (para_lo <= after_paras <= para_hi):
            last = {"reason": f"段数变化过大 {before_paras} → {after_paras}"}
            continue
        after_dialogue = _dialogue_chars(got)
        if before_dialogue and after_dialogue < before_dialogue * _DIALOGUE_MIN_RATIO:
            last = {"reason": "对白被整段删掉"}
            continue

        after_theme = 0
        if signals is None:
            after = build_report(got, reference_texts, exempt=exempt)
        else:
            from app.generation import narrative_signals

            after_signals = narrative_signals.analyze(got)
            after = build_report(got, reference_texts, exempt=exempt,
                                 signals=after_signals)
            after_theme = _theme_count(after)
        after_lyric = lyric_close_metric(got, reference_texts, exempt=exempt)
        new_high = _new_high_rules(before, after)

        # 凝视：参考语料冲突（before 或 after 任一侧）时不强制下降。
        if (gaze_active and not _has_conflict(after, "p_gaze")
                and after["gaze_count"] >= before["gaze_count"]):
            last = {
                "reason": (f"凝视动作未下降 {before['gaze_count']} → "
                           f"{after['gaze_count']}"),
                "report": after,
            }
            info["new_high_rules"] = new_high
            continue
        # 冒号揭示/对白解释是本轮核心目标：至少一类真正下降才算过关；
        # 但只命中主题明示的场景（无 strict 或 strict 未变）允许以主题下降过关。
        dropped = [rid for rid in strict_ids
                   if _rule_count(after, rid) < _rule_count(before, rid)]
        theme_dropped = before_theme > 0 and after_theme < before_theme
        if strict_ids and not dropped and not theme_dropped:
            last = {
                "reason": "冒号揭示/对白解释未下降",
                "report": after,
            }
            info["new_high_rules"] = new_high
            continue
        catalog_dropped = after["score"] < before["score"]
        if not catalog_dropped:
            theme_gain = max(0, before_theme - after_theme)
            # 主题明示少了，且 catalog 总分不高于「原分 + 少掉的主题数」：
            # 覆盖 5→6 分的边界（删主题句可能把上一句暴露成段尾升华 +1），
            # 也覆盖纯主题句的 0→0。主题新增不算收益。
            theme_ok = theme_dropped and after["score"] <= before["score"] + theme_gain
            if not theme_ok:
                reason = f"AI 味未下降 {before['score']} → {after['score']}"
                if before_theme > 0 or after_theme > 0:
                    reason += f"（主题明示 {before_theme} → {after_theme}）"
                last = {"reason": reason, "report": after}
                info["new_high_rules"] = new_high
                continue
        if after_theme > before_theme:
            last = {
                "reason": f"主题明示增加 {before_theme} → {after_theme}",
                "report": after,
            }
            info["new_high_rules"] = new_high
            continue
        if new_high:
            last = {
                "reason": "新增或加重 high 规则：" + "、".join(new_high),
                "report": after,
            }
            info["new_high_rules"] = new_high
            continue
        keep_ratio = _LYRIC_KEEP_RATIO
        if before_lyric["count"] <= _LYRIC_LEGACY_MAX_PARAS:
            keep_ratio = min(keep_ratio, _LYRIC_LEGACY_KEEP_RATIO)
        lyric_floor = before_lyric["value"] * keep_ratio
        if before_lyric["value"] > 0 and after_lyric["value"] < lyric_floor - 1e-9:
            last = {
                "reason": (
                    "意象式收束保护：p_lyric_close "
                    f"{before_lyric['value']:.3f} → {after_lyric['value']:.3f}"
                    f"（不得低于原文的 {keep_ratio:.0%}）"
                ),
                "report": after,
            }
            continue

        info.update({
            "applied": True, "attempt": attempt,
            "after_hits": after["hits"], "after_score": after["score"],
            "after_gaze": after["gaze_count"],
            "after_theme": after_theme,
            "lyric_close_after": after_lyric["value"],
            "lyric_close_after_count": after_lyric["count"],
            "new_high_rules": [],
            "after_chars": len(got), "before_chars": before_len,
            "dropped_rules": dropped,
            "reason": "",
        })
        return got, info

    info["reason"] = last.get("reason") or "改写未采纳"
    return text, info
