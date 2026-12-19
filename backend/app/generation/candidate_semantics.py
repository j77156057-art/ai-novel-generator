"""候选正文的轻量剧情评审。

这层只使用当前章章纲、已有摘要和叙事运行时卡片，不调用模型，也不改正文。
它的用途是给 Best-of-N 一个剧情向的排序信号，避免候选池只奖励文风像、
却没有推进事件的稿子。所有指标都保留证据，供质量回执解释选择原因。
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable

_HANZI = re.compile(r"[\u4e00-\u9fff]+")
_STOP = set("的了是在有和就都而及与着或一个上中也你他她我它这那不没为要会能可到说走看把被从对里还又再")
_PROGRESS = re.compile(r"(?:决定|答应|拒绝|发现|拿到|失去|离开|抵达|开始|结束|突破|选择|揭开|承认|交换|签下|救出|杀死|失败|成功|改变|追上|赶到|找到|确认|交给|取出|打开|关闭)")
_PENDING = re.compile(r"(?:没(?:有|能)?|尚未|还未|不曾|能否|能不能|要不要|打算|准备|想要|试图|差点|差一点)(?:再|去|真的)?$")
_CONDITIONAL = re.compile(r"如果|假如|假使|(?<!主)要是|万一|说不定")


def _progress_hits(body: str) -> list[str]:
    """动作词只提供弱信号。转身、追问、假设和未完成的尝试不能单独证明推进。"""
    hits = []
    for sentence in re.split(r"(?<=[。！？!?；;\n])", body):
        if sentence.endswith(("?", "？")):
            continue
        hypothetical = False
        for clause in re.split(r"[，,：:]", sentence):
            if _CONDITIONAL.search(clause):
                hypothetical = True
                continue
            if hypothetical and re.match(r"(?:那(?:么)?|我(?:们)?|你(?:们)?|[他她]们?)?(?:就|便|也许|会|才|可[以能])", clause):
                continue
            for match in _PROGRESS.finditer(clause):
                if not _PENDING.search(clause[max(0, match.start() - 8):match.start()]):
                    hits.append(match[0])
    return hits


def _grams(text: str, size: int = 2) -> set[str]:
    out: set[str] = set()
    for run in _HANZI.findall(str(text or "")):
        for i in range(max(0, len(run) - size + 1)):
            gram = run[i:i + size]
            if sum(ch not in _STOP for ch in gram) >= max(1, size - 1):
                out.add(gram)
    return out


def _outline_entry(outline: Iterable[str] | None, chapter: int | None) -> str:
    if chapter is None or not isinstance(outline, (list, tuple)):
        return ""
    index = int(chapter) - 1
    if index < 0 or index >= len(outline):
        return ""
    return str(outline[index] or "")


def evaluate_candidate(
    text: str,
    *,
    outline: Iterable[str] | None = None,
    chapter: int | None = None,
    prior_texts: Iterable[str] | None = None,
    runtime_context: dict | None = None,
    runtime_prior: Iterable[str] | None = None,
    structure_checker: Callable[[str], dict] | None = None,
    runtime_report: dict | None = None,
) -> dict:
    """Return explainable plot/continuity signals for one candidate."""
    body = str(text or "").strip()
    entry = _outline_entry(outline, chapter)
    outline_terms = _grams(entry)
    text_terms = _grams(body)
    covered = sorted(outline_terms & text_terms)
    outline_coverage = len(covered) / len(outline_terms) if outline_terms else None
    structure = {}
    if entry and chapter is not None:
        try:
            from app.generation.structure_check import check_structure

            cards = (runtime_context or {}).get("characters") if isinstance(runtime_context, dict) else []
            structure = structure_checker(body) if structure_checker else check_structure(
                body,
                outline=list(outline or []),
                chapter=chapter,
                character_cards=cards if isinstance(cards, list) else [],
                mode="report",
            )
            beat = structure.get("beat") or {}
            if beat.get("status") == "checked":
                measured = beat.get("coverage")
                fallback = (beat.get("fallback") or {}).get("coverage")
                if isinstance(measured, (int, float)):
                    outline_coverage = float(measured)
                elif isinstance(fallback, (int, float)):
                    outline_coverage = float(fallback)
        except Exception:
            structure = {"status": "unavailable"}

    priors = [str(item or "") for item in (prior_texts or []) if str(item or "").strip()]
    prior_tail = "\n".join(priors[-2:])
    prior_terms = _grams(prior_tail)
    repeated = len(text_terms & prior_terms)
    repetition_ratio = repeated / max(1, len(text_terms)) if prior_terms else 0.0
    progress_hits = _progress_hits(body)
    progress_density = len(progress_hits) / max(1, len(_HANZI.findall(body)))

    runtime = runtime_report or {}
    if runtime_report is None and isinstance(runtime_context, dict) and body:
        try:
            from app.generation.narrative_runtime import check_narrative_runtime

            runtime = check_narrative_runtime(
                body, runtime_context, priors if runtime_prior is None else runtime_prior,
            )
        except Exception:
            runtime = {"status": "unavailable", "repair_reasons": []}
    runtime_penalty = {
        "pass": 0.0,
        "warn": 0.12,
        "repair": 0.45,
        "block": 1.0,
    }.get(str(runtime.get("status") or "pass"), 0.2)

    # 章纲结构检查可能已经发现了「覆盖不足」的阻断信号，但只把覆盖率
    # 作为连续值会让候选看起来像普通低分稿。显式加罚并保留原因，避免
    # Best-of-N 在所有稿都没有完成章纲时误报为稳定通过。
    structure_blocking = bool(structure.get("blocking")) if structure else False
    structure_blocking_reasons = list(structure.get("blocking_reasons") or []) if structure else []
    structure_penalty = 0.15 if structure_blocking else 0.0

    # 分数越低越好。剧情覆盖和推进不足会增加惩罚，单纯重复前情也会增加惩罚。
    plot_penalty = (1.0 - outline_coverage) if outline_coverage is not None else 0.0
    stagnation_penalty = max(0.0, repetition_ratio - 0.45)
    no_progress_penalty = 0.25 if body and progress_density == 0 else 0.0
    score = round(
        plot_penalty * 0.45
        + stagnation_penalty * 0.25
        + no_progress_penalty * 0.10
        + runtime_penalty * 0.20
        + structure_penalty,
        6,
    )
    return {
        "score": score,
        "outline_coverage": None if outline_coverage is None else round(outline_coverage, 4),
        "outline_terms": len(outline_terms),
        "covered_terms": covered[:12],
        "structure_status": (structure.get("beat") or {}).get("status") or structure.get("status"),
        "structure_basis": (structure.get("beat") or {}).get("basis") if structure else None,
        "structure_blocking": structure_blocking,
        "structure_blocking_reasons": structure_blocking_reasons[:6],
        "repetition_ratio": round(repetition_ratio, 4),
        "progress_density": round(progress_density, 6),
        "progress_hits": progress_hits[:12],
        "runtime_status": runtime.get("status", "unavailable") if runtime else "unavailable",
        "runtime_reasons": list(runtime.get("repair_reasons") or [])[:6] if runtime else [],
    }


def audit_selected_candidate(
    text: str,
    selection: dict | None,
    *,
    outline: Iterable[str] | None = None,
    chapter: int | None = None,
    prior_texts: Iterable[str] | None = None,
    runtime_context: dict | None = None,
    runtime_prior: Iterable[str] | None = None,
    structure_checker: Callable[[str], dict] | None = None,
    runtime_report: dict | None = None,
) -> dict:
    """Re-evaluate the selected draft after the full repair pipeline.

    Repairs can improve prose while accidentally removing the chapter beat.
    This audit reports that drift and never rewrites or blocks the final text.
    """
    if not isinstance(selection, dict) or not selection.get("enabled"):
        return {"status": "not_applicable", "reason": "candidate_pool_disabled"}
    candidates = selection.get("candidates") or []
    selected_rank = int(selection.get("selected_rank") or 1)
    selected = candidates[selected_rank - 1] if 0 < selected_rank <= len(candidates) else {}
    initial_semantic = selected.get("semantic") if isinstance(selected, dict) else {}
    if not isinstance(initial_semantic, dict) or not isinstance(initial_semantic.get("score"), (float, int)):
        return {"status": "unavailable", "reason": "missing_initial_score"}
    initial_score = initial_semantic["score"]
    final = evaluate_candidate(
        text,
        outline=outline,
        chapter=chapter,
        prior_texts=prior_texts,
        runtime_context=runtime_context,
        runtime_prior=runtime_prior,
        structure_checker=structure_checker,
        runtime_report=runtime_report,
    )
    # 将「修订后变差」与「原稿就有疑点」分开，避免对同一篇正文误报漂移。
    initial_coverage = initial_semantic.get("outline_coverage")
    final_coverage = final.get("outline_coverage")
    changes: list[str] = []
    issues: list[str] = []
    incomplete = (
        final["structure_status"] in {"error", "unavailable"}
        or initial_semantic.get("structure_status") in {"error", "unavailable"}
        or (runtime_context is not None and "unavailable" in {
            initial_semantic.get("runtime_status"), final["runtime_status"],
        })
    )
    if not incomplete:
        if final["score"] - initial_score > 0.20:
            changes.append("完整修订后剧情偏离分数明显上升")
        if isinstance(initial_coverage, (int, float)) and isinstance(final_coverage, (int, float)):
            if initial_coverage - final_coverage > 0.20:
                changes.append("完整修订后章纲覆盖率明显下降")
        if initial_semantic.get("structure_blocking") is False and final["structure_blocking"]:
            changes.append("修订后新增章纲结构疑点")
        if initial_semantic.get("runtime_status") in {"pass", "warn"} and final["runtime_status"] in {"repair", "block"}:
            changes.append("修订后新增角色或场景问题")
    if final["runtime_status"] in {"repair", "block"}:
        issues.extend(final["runtime_reasons"] or ["终稿角色或场景需要复核"])
    if final["structure_blocking"]:
        issues.append("终稿章纲结构检查仍未通过")
    if incomplete:
        issues.append("部分检查未完成，无法比较修订前后变化")
    if changes:
        status = "drifted"
    elif incomplete:
        status = "unavailable"
    elif issues:
        status = "needs_review"
    else:
        status = "improved" if final["score"] < initial_score else "stable"
    return {
        "status": status,
        "selected_rank": selected_rank,
        "initial_score": initial_score,
        "final_score": final.get("score"),
        "initial_outline_coverage": initial_coverage,
        "final_outline_coverage": final_coverage,
        "reasons": changes + issues,
        "drift_reasons": changes,
        "review_reasons": issues,
        "final_semantic": final,
        "disclaimer": "终审只提示修订造成的剧情信号变化，不替代作者审阅。",
    }
