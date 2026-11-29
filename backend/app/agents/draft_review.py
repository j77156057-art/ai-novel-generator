"""草稿提交后的联合校验：机器规则先行，模型只做语义复核，只出报告。

硬约束：

- **不改正文、不阻断入库**：提交已完成后才跑，报告写 `chapter_draft_reviews`；
- 没有段契约/没有模型渠道时如实记 `not_run`，不伪造「通过」。

与整段验收（`body_acceptance`）的分工：那套依赖 pending 验收与封闭清单覆盖，
草稿提交未必具备；这里只在报告里附上「未跑整段验收」的说明，不代跑。
"""

from __future__ import annotations

import json
from typing import Any

_REVIEW_SYSTEM = (
    "你是中文小说的一致性审校。只根据给定的大纲/设定与作者正文，"
    "判断正文是否偏离原定构思、角色是否 OOC、关键物品/人物是否缺失。"
    "只输出一个 JSON 对象："
    '{"verdict":"ok|warn|conflict","issues":[{"severity":"info|warn|error",'
    '"message":"一句话问题","quote":"原文片段"}]}。'
    "不要改正文，不要输出 JSON 以外的任何文字。"
)


def _rule_issues(db: Any, project: Any, text: str) -> tuple[list[dict], dict]:
    """零 LLM 的确定性检查：只报可复现的问题。"""
    from app.style import stylometry
    from app.style.consistency import hanzi_count

    issues: list[dict] = []
    checks: dict[str, Any] = {"chars": len(text), "hanzi": hanzi_count(text)}

    from app.generation.repetition import analyze_repetition

    rep = analyze_repetition(text)
    verdict = getattr(rep, "verdict", None)
    reason = getattr(rep, "reason_text", "") or ""
    checks["repetition"] = verdict
    if verdict not in ("ok", None):
        issues.append({
            "severity": "warn",
            # `verdict` 是内部枚举（degenerate / skipped_short），没有可读原因时
            # 只说结论，不把枚举摊给作者。
            "message": f"复读检测：{reason or '疑似复读'}",
        })

    coll = stylometry.dialogue_colloquial_report(text)
    checks["colloquial"] = coll.get("verdict")
    if coll.get("bookish_total"):
        issues.append({
            "severity": "warn",
            "message": f"台词里有书面连接词 {coll['bookish_total']} 处",
        })

    nar = stylometry.narrative_repetition_report(text)
    if nar.get("subject_ba_max", 0) >= 8:
        issues.append({
            "severity": "warn",
            "message": f"「主语+把」句式 {nar['subject_ba_max']} 次，偏流水账",
        })
    if nar.get("backstory_total", 0) >= 5:
        issues.append({
            "severity": "info",
            "message": f"道具来历插叙 {nar['backstory_total']} 处",
        })

    # 角色是否出现 / 是否说了禁用词（只按字面，不做语义判定）。
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    chars = [c for c in (bible.get("characters") or []) if isinstance(c, dict)]
    present = [c for c in chars if str(c.get("name") or "").strip()
               and str(c["name"]).strip() in text]
    checks["characters_total"] = len(chars)
    checks["characters_present"] = len(present)
    absent = [
        str(c.get("name")) for c in chars
        if str(c.get("name") or "").strip() and str(c["name"]).strip() not in text
    ]
    if text and absent and len(present) < max(1, len(chars) // 2):
        issues.append({
            "severity": "info",
            "message": f"本章还没出现这些角色：{'、'.join(absent[:6])}",
        })
    for char in chars:
        card = char.get("card") if isinstance(char.get("card"), dict) else {}
        voice = card.get("声纹") if isinstance(card.get("声纹"), dict) else {}
        for word in (voice.get("禁用词") or [])[:4]:
            word = str(word or "").strip()
            if len(word) >= 2 and word in text:
                issues.append({
                    "severity": "warn",
                    "message": f"角色 {char.get('name')} 的禁用词「{word}」出现在正文里",
                })
    return issues, checks


def _model_issues(
    db: Any, project: Any, text: str, chapter_range: str | None = None,
) -> tuple[list[dict], bool]:
    """模型语义复核；没有渠道/解析失败时返回空列表 + False。"""
    try:
        from app.llm.provider import LocalFallbackLLMProvider, get_llm_provider

        provider = get_llm_provider()
        if provider is None or isinstance(provider, LocalFallbackLLMProvider):
            return [], False
        from app.generation.prompts import chapter_outline_entry

        # 用**本段真实章号**取大纲条目：写死 1 会让第 5 章拿第 1 章的大纲去判，
        # 报出来的「偏离原定构思」全是假的。
        from app.generation.engine import _chapter_ordinal

        chapter = _chapter_ordinal(chapter_range) or 1
        outline = chapter_outline_entry(getattr(project, "outline", None), chapter) or ""
        # 圣经按字段优先级压缩：`json.dumps(...)[:4000]` 会断在字符串中间，
        # 模型收到坏 JSON（实测 7233 字的圣经截到 4000 就解析失败）。
        from app.generation.bible_brief import compact_bible

        bible = compact_bible(project.plot_bible, max_chars=4000)
        user = (
            f"大纲：{outline or '（未填写）'}\n\n"
            f"设定：{bible}\n\n"
            f"作者正文：\n{text[:6000]}"
        )
        raw = provider.chat(_REVIEW_SYSTEM, user)
    except Exception:  # noqa: BLE001 —— 模型不可用不阻断报告
        return [], False
    raw = str(raw or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        raw = raw.split("\n", 1)[-1] if "\n" in raw else raw
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return [], True
    issues: list[dict] = []
    for item in (data.get("issues") or [])[:20]:
        if not isinstance(item, dict):
            continue
        message = str(item.get("message") or "").strip()
        if not message:
            continue
        issues.append({
            "severity": str(item.get("severity") or "warn"),
            "message": message,
            "quote": str(item.get("quote") or "")[:160],
            "source": "model",
        })
    return issues, True


def run_draft_review(review_id: int) -> None:
    """后台任务：跑校验并写报告（独立 session，绝不改正文）。"""
    from app.db import SessionLocal
    from app.models import ChapterDraftReview, Generation, Project

    db = SessionLocal()
    try:
        review = db.get(ChapterDraftReview, int(review_id))
        if review is None:
            return
        project = db.get(Project, review.project_id)
        gen = db.get(Generation, review.generation_id) if review.generation_id else None
        if project is None or gen is None:
            review.status = "failed"
            review.verdict = "not_run"
            db.commit()
            return
        text = str(gen.text or "")
        rule_issues, checks = _rule_issues(db, project, text)
        model_issues, model_used = _model_issues(
            db, project, text, getattr(gen, "chapter_range", None)
        )
        issues = rule_issues + model_issues
        has_error = any(i.get("severity") == "error" for i in issues)
        has_warn = any(i.get("severity") == "warn" for i in issues)
        verdict = "conflict" if has_error else ("warn" if has_warn else "ok")
        report = {
            "checks": checks,
            "issues": issues,
            "note": "只报告、不阻断；正文已入库。整段验收仍走正文审查的独立动作。",
        }
        review.status = "done"
        review.verdict = verdict
        review.report_json = json.dumps(report, ensure_ascii=False)
        review.model_participated = model_used
        gen.review_json = review.report_json
        db.commit()

        # 习惯档案在报告落库后刷新：失败不影响报告。
        try:
            from app.generation.draft_assist import refresh_user_habit_profile

            refresh_user_habit_profile(db, project)
        except Exception:  # noqa: BLE001
            db.rollback()
    finally:
        db.close()
