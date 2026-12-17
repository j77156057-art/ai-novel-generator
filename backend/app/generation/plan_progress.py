"""分阶段对照总纲，写前仅引用仍有效的已到期计划。"""
from __future__ import annotations

import json
import logging

from sqlalchemy.orm import object_session

from app.ai_detection import plan_progress as audit
from app.config import settings
from app.generation import plot_progress, story_plan
from app.llm.provider import OpenAICompatibleChatProvider

log = logging.getLogger(__name__)


def enabled():
    return settings.progress_ledger_enabled and settings.plot_progress_enabled and settings.plan_progress_enabled


def active_plan(db, pid):
    try:
        row = story_plan.active_row(db, pid)
        if row:
            return row.payload["turn"], story_plan.Plan.model_validate(row.payload["plan"])
    except Exception:
        log.warning("无法读取总纲版本 project=%s", pid)
    return None


def attach(db, project, provider, text, quality, label, segment_no, *, fast_mode=False):
    if fast_mode or not enabled() or not isinstance(provider, OpenAICompatibleChatProvider):
        return
    try:
        end = plot_progress.single_chapter(label)
        if not end or end < 2 or segment_no < 2:
            return
        active = active_plan(db, project.id)
        if not active:
            return
        turn, plan = active
        goals = audit.targets(plan, end)
        if not goals:
            return
        count = min(end, audit.WINDOW) - 1
        rows = plot_progress._prior(db, project.id, end, segment_no, count)
        texts = dict(plot_progress._texts(rows))
        if len(texts) != count:
            quality["plan_progress"] = {"status": "insufficient_history"}
            return
        texts[end] = text
        quality["plan_progress"] = audit.review(turn, goals, texts, provider)
    except Exception:
        log.warning("跳过总纲复核 project=%s", project.id)
        quality["plan_progress"] = {"status": "unavailable"}


def public_report(gen, report, index=None, active=None):
    if report.get("status") != "reviewed":
        return {"status": report.get("status")}
    stale = {"status": "stale"}
    try:
        end = plot_progress.single_chapter(gen.chapter_range)
        if not end:
            return stale
        count = min(end, audit.WINDOW) - 1
        if index is None:
            db = object_session(gen)
            active = active_plan(db, gen.project_id)
            prior = plot_progress._prior(db, gen.project_id, end, gen.segment_no, count, current=gen)
        else:
            if index.get(end) is not gen:
                return stale
            prior = [index.get(n) for n in range(end - count, end)]
        if (not active or len(prior) != count or any(
                not row or row.project_id != gen.project_id or row.segment_no >= gen.segment_no
                for row in prior)):
            return stale
        turn, plan = active
        return audit.present(report, turn, audit.targets(plan, end),
                             dict(plot_progress._texts([*prior, gen])))
    except Exception:
        log.warning("无法核对总纲审阅版本")
        return stale


def next_hint(db, project, chapter, segment_no):
    if not enabled() or not chapter or chapter < 3:
        return ""
    try:
        previous = plot_progress._prior(db, project.id, chapter, segment_no, 1)
        if not previous:
            return ""
        gen = previous[0]
        report = json.loads(gen.quality_json or "{}").get("plan_progress")
        if not isinstance(report, dict) or report.get("status") != "reviewed":
            return ""
        checked = public_report(gen, report)
        blocked = [item for item in checked.get("items", []) if item["status"] == "blocked"]
        if blocked:
            # 仅使用启用总纲中的原始目标，不拼接模型理由或原文。
            goals = [f"第{item['due']}章{item['kind']}：{item['goal'][:160]}" for item in blocked[:3]]
            return ("【总纲复核】以下计划可能仍受阻，不能当成既成事实。结合现有章纲和作者意图，"
                    "若仍相关，可让阻碍产生后果或安排合理推进，不强行补写或提前揭底。\n" + "\n".join(goals))
    except Exception:
        log.warning("跳过总纲复核提示 project=%s", project.id)
    return ""
