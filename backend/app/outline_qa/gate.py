# -*- coding: utf-8 -*-
"""章纲质量门禁：把确定性检查组合成 pass / warn / block。

门禁只做确定性判断；语义审计（C2）未运行时显式标记 `semantic=not_run`，
不把“没查”伪装成“通过”。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.outline_qa.characters import check_characters
from app.outline_qa.schemas import QAIssue
from app.outline_qa.similarity import find_adjacent_duplicates
from app.outline_qa.timeline import check_timeline
from app.outline_qa.titles import check_titles, title_stats

_CHAPTER_RE = re.compile(r"第\s*(\d+)\s*章")

STATUS_PASS = "pass"
STATUS_WARN = "warn"
STATUS_BLOCK = "block"


@dataclass
class GateResult:
    """门禁回执。`blocking` / `warnings` 是给人看的原因列表。"""

    status: str
    checks: dict[str, Any] = field(default_factory=dict)
    issues: list[QAIssue] = field(default_factory=list)
    blocking: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "checks": self.checks,
            "issues": [issue.to_dict() for issue in self.issues],
            "blocking": self.blocking,
            "warnings": self.warnings,
        }


def _chapter_numbers(outline: list[str]) -> list[int]:
    numbers: list[int] = []
    for item in outline:
        matched = _CHAPTER_RE.search(str(item))
        if matched:
            numbers.append(int(matched.group(1)))
    return numbers


def evaluate_gate(
    outline: list[str],
    timeline: list[dict],
    characters: list[dict],
    *,
    prefix_outline: list[str] | None = None,
    threshold: float = 0.4,
    stopwords: list[str] | None = None,
    candidates: list[str] | None = None,
    min_mentions: int = 3,
    scan_names: bool = False,
    max_repeat: int = 3,
    max_duplicate_types: int = 5,
    require_start_at_one: bool = True,
    plan: dict | None = None,
) -> GateResult:
    """组合确定性检查并给出 pass / warn / block。

    `require_start_at_one=False` 用于写作接入：章纲可以是局部区间（如从第 43
    章开始），只要求章号连续，不要求必须从 1 开始。
    """
    outline = [str(item) for item in (outline or [])]
    timeline = [item for item in (timeline or []) if isinstance(item, dict)]
    characters = [item for item in (characters or []) if isinstance(item, dict)]

    numbers = _chapter_numbers(outline)
    if require_start_at_one:
        sequential = (
            len(numbers) == len(outline)
            and numbers == list(range(1, len(outline) + 1))
        )
    else:
        sequential = (
            bool(numbers)
            and len(numbers) == len(outline)
            and numbers == list(range(numbers[0], numbers[0] + len(numbers)))
        )
    empty = sum(1 for item in outline if not item.strip())
    prefix_ok: bool | None = None
    if prefix_outline is not None:
        prefix = [str(item) for item in prefix_outline]
        prefix_ok = outline[:len(prefix)] == prefix

    similarity_issues = find_adjacent_duplicates(
        outline, threshold=threshold, stopwords=stopwords or ())
    timeline_issues = check_timeline(timeline)
    character_issues = check_characters(
        characters, candidates=candidates, outline=outline,
        min_mentions=min_mentions, scan_names=scan_names)
    title_issues = check_titles(
        outline, max_repeat=max_repeat,
        max_duplicate_types=max_duplicate_types)
    issues = (
        similarity_issues + timeline_issues
        + character_issues + title_issues
    )

    blocking: list[str] = []
    warnings: list[str] = []
    if not outline:
        blocking.append("章纲为空")
    if empty:
        blocking.append(f"存在 {empty} 条空章纲")
    if not sequential:
        blocking.append("章号不是 1..N 连续")
    if prefix_ok is False:
        blocking.append("前缀章纲与备份不一致")
    if similarity_issues:
        blocking.append(
            f"存在 {len(similarity_issues)} 处相邻章文本相似度 ≥ {threshold}")
    if timeline_issues:
        blocking.append(f"存在 {len(timeline_issues)} 处时间线回退")
    if any(issue.severity in ("high", "medium") for issue in character_issues):
        blocking.append("人物档案存在中高严重度问题")
    if any(issue.severity == "high" for issue in title_issues):
        blocking.append("存在相邻同名标题")

    if any(issue.severity == "low" for issue in character_issues):
        warnings.append("人物成长弧线不完整")
    if any(issue.severity in ("medium", "low") for issue in title_issues):
        warnings.append("重复标题种数超过上限")

    # ── 结构两层（`plan=None` 走原路径，**一个键都不多**；upgrade2b T7.3）──
    # 通用结构层（S1–S9，任何 plan 都跑）与时间特化层（C1–C14，只认 time_model）
    # 是**同一个前提**：`plan is not None`。两者的「同源判定」由
    # `structure_consistency` 在有 time_model 时让位来保证 → `blocking` 不出现同 code 两条。
    structure_checks: dict | None = None
    time_checks: dict | None = None
    closure_checks: dict | None = None
    story_web_checks: dict | None = None
    if plan is not None:
        from app.outline_qa import structure_consistency

        sres = structure_consistency.structure_gate(plan)
        structure_checks = {"status": sres.status, "checks": sres.checks or {}}
        if sres.status == "block":
            for item in sres.violations:
                blocking.append(f"[{item.code}] {item.message}")
            structure_checks["violations"] = [item.code for item in sres.violations]
        elif sres.status == "skipped":
            structure_checks = {"status": "skipped"}

        from app.outline_qa import time_consistency

        result = time_consistency.time_gate(plan)
        time_checks = {"status": result.status, "checks": result.checks or {}}
        if result.status == "block":
            for item in result.violations:
                blocking.append(f"[{item.code}] {item.message}")
            time_checks["violations"] = [item.code for item in result.violations]
        elif result.status == "skipped":
            # 老 Plan（无 time_model）→ 只记一条，不进 blocking / warnings。
            time_checks = {"status": "skipped"}

        # closure v2：只认 plan 里显式的 dict closure；没有 closure 的 legacy
        # 计划不调用、不加键、不阻断。closure 不并入 structure/time 旧检查。
        if isinstance(plan, dict) and isinstance(plan.get("closure"), dict):
            from app.outline_qa import closure_consistency

            cres = closure_consistency.closure_gate(plan)
            closure_checks = {
                "status": cres.status,
                "checks": cres.checks or {},
                "plan_hash": cres.plan_hash,
                "semantic": cres.semantic,
            }
            if cres.status == "block":
                for item in cres.violations:
                    blocking.append(f"[{item.code}] {item.message}")
                closure_checks["violations"] = [item.code for item in cres.violations]
            elif cres.status == "skipped":
                closure_checks = {"status": "skipped"}

        # StoryWeb v3：只认 plan 里显式的 dict story_web；与 closure 分开记键，
        # 时间循环 × 恋爱等混合题材可以同时有 closure 与 story_web 两层检查。
        if isinstance(plan, dict) and isinstance(plan.get("story_web"), dict):
            from app.outline_qa import story_web_consistency

            wres = story_web_consistency.story_web_gate(plan)
            story_web_checks = {
                "status": wres.status,
                "checks": wres.checks or {},
                "plan_hash": wres.plan_hash,
                "semantic": wres.semantic,
            }
            if wres.status == "block":
                for item in wres.violations:
                    blocking.append(f"[{item.code}] {item.message}")
                story_web_checks["violations"] = [item.code for item in wres.violations]
            elif wres.status == "skipped":
                story_web_checks = {"status": "skipped"}

    if blocking:
        status = STATUS_BLOCK
    elif warnings:
        status = STATUS_WARN
    else:
        status = STATUS_PASS

    checks = {
        "chapters": {
            "total": len(outline),
            "sequential": sequential,
            "start_at_one": require_start_at_one,
            "empty": empty,
            "prefix_ok": prefix_ok,
        },
        "similarity": {
            "threshold": threshold,
            "issues": len(similarity_issues),
        },
        "timeline": {"issues": len(timeline_issues)},
        "characters": {
            "total": len(characters),
            "issues": len(character_issues),
        },
        "titles": title_stats(outline, max_repeat=max_repeat),
        "semantic": "not_run",
    }
    if structure_checks is not None:
        checks["structure"] = structure_checks
    if time_checks is not None:
        checks["time"] = time_checks
    if closure_checks is not None:
        checks["closure"] = closure_checks
    if story_web_checks is not None:
        checks["story_web"] = story_web_checks
    return GateResult(
        status=status,
        checks=checks,
        issues=issues,
        blocking=blocking,
        warnings=warnings,
    )
