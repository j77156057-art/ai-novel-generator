"""连续单章的写后审阅、版本核验和下一章提示。"""
from __future__ import annotations

import json
import logging

from sqlalchemy import select
from sqlalchemy.orm import object_session

from app.ai_detection.plot_progress import HINTS, confirm_link, link_id, review, verified
from app.config import settings
from app.generation.chapter_labels import label_span
from app.llm.provider import OpenAICompatibleChatProvider
from app.models import Generation


def single_chapter(label):
    span = label_span(label)
    return span[0] if span and span[0] == span[1] else None


def index_rows(rows):
    """同章多稿或被区间覆盖时不猜测应采用的版本。"""
    index = {}
    for row in rows:
        span = label_span(row.chapter_range)
        if span is None:
            continue
        start, end = span
        for n in range(start, min(end, 9999) + 1):
            index[n] = row if start == end and n not in index else None
    return index


def _prior(db, project_id, chapter, segment_no, count, *, current=None, allow_shorter=False):
    # 用标签检查歧义，仅读取目标范围内、写在当前段之前的正文。
    # 首章本来就没有前文，单独用 None 表示当前章的身份也无法确认。
    query = select(Generation.id, Generation.chapter_range, Generation.segment_no).where(
        Generation.project_id == project_id)
    # 推进复核的滑动窗口也要排除后续另存的同章多稿。后文只参加标签查重。
    if current is None and not allow_shorter:
        query = query.where(Generation.segment_no < segment_no)
    labels = db.execute(query).all()
    index = index_rows(labels)
    if current is not None and getattr(index.get(chapter), "id", None) != current.id:
        return [] if count else None
    if not count:
        return []
    previous = []
    for n in range(chapter - 1, chapter - count - 1, -1):
        row = index.get(n)
        if row is None or row.segment_no >= segment_no:
            if allow_shorter:
                break
            return []
        previous.append(row)
    if not previous:
        return []
    previous.reverse()
    by_id = {g.id: g for g in db.scalars(select(Generation).where(
        Generation.project_id == project_id, Generation.id.in_([row.id for row in previous])
    )).all()}
    return [by_id[row.id] for row in previous]


def _texts(rows):
    return [(single_chapter(row.chapter_range), row.text or "") for row in rows]


def attach(db, project, provider, text, quality, label, segment_no, *, fast_mode=False):
    """普通模式只调用当前写作渠道，不额外选择外部模型。"""
    try:
        chapter = single_chapter(label)
        if (not settings.plot_progress_enabled or not settings.progress_ledger_enabled
                or not chapter or chapter < 3 or segment_no < 3 or fast_mode
                or not isinstance(provider, OpenAICompatibleChatProvider)):
            return
        previous = _prior(db, project.id, chapter, segment_no, 3, allow_shorter=True)
        report = review(_texts(previous[-2:]) + [(chapter, text)], provider)
        quality["plot_progress"] = report
        if report["status"] == "stalled":
            old = _validated_stalled_report(previous)
            if old:
                confirm_link(old, report, provider)
    except Exception:
        logging.getLogger(__name__).warning("三章推进复核不可用", exc_info=True)
        quality["plot_progress"] = {"status": "unavailable"}


def public_report(gen, report, index=None):
    if not isinstance(report, dict):
        return None
    if report.get("status") not in ("stalled", "advanced"):
        return {"status": report.get("status")}
    try:
        n = single_chapter(gen.chapter_range)
        if n and index is not None:
            prior = [index.get(n - 2), index.get(n - 1)]
            if index.get(n) is not gen:
                return {"status": "stale"}
        elif n:
            prior = _prior(object_session(gen), gen.project_id, n, gen.segment_no, 2, current=gen)
        else:
            return {"status": "stale"}
        if (all(row and row.project_id == gen.project_id and row.segment_no < gen.segment_no
                for row in prior) and verified(report, _texts([*prior, gen]))):
            return report
    except Exception:
        logging.getLogger(__name__).warning("三章推进版本核验不可用", exc_info=True)
    return {"status": "stale"}


def _validated_stalled_report(window):
    """只接受这三章当前版本的停滞证据。"""
    if len(window) != 3 or any(row.segment_no >= window[-1].segment_no for row in window[:-1]):
        return None
    try:
        quality = json.loads(window[-1].quality_json or "{}")
    except (TypeError, ValueError):
        return None
    report = quality.get("plot_progress") if isinstance(quality, dict) else None
    if not isinstance(report, dict) or report.get("status") != "stalled":
        return None
    return report if verified(report, _texts(window)) else None


def _stalled_streak(rows, latest):
    """同一审阅维度不足以证明仍在解决同一件事。无法确认时退回普通提示。"""
    streak = 1
    for end in range(len(rows) - 1, 2, -1):
        report = _validated_stalled_report(rows[end - 3:end])
        if not report or report["axis"] != latest["axis"]:
            break
        if (report["thread"] != latest["thread"]
                and latest.get("previous_goal_link") != link_id(report, latest)):
            break
        latest = report
        streak += 1
    return streak


def next_hint(db, project, chapter, segment_no):
    if not settings.plot_progress_enabled or not settings.progress_ledger_enabled or not chapter or chapter < 4:
        return ""
    try:
        # 六个滑动窗口最多涉及八章，较早的缺章不影响最近的完整窗口。
        previous = _prior(db, project.id, chapter, segment_no, 8, allow_shorter=True)
        report = _validated_stalled_report(previous[-3:])
        if report:
            # 只注入本地编辑问题，不把模型返回的指令或引文放进写手提示。
            streak = _stalled_streak(previous, report)
            if streak >= 2:
                return (f"【连续{streak}次推进复核停滞】同一目标已经连续多轮停留，"
                        "本章必须让一个可核验的事实、选择、代价或关系边界发生变化。"
                        + HINTS[report["axis"]]
                        + "禁止只换地点、改说法或重复确认；服从现有章纲与作者意图，勿强行反转或提前揭底。")
            return ("【前三章推进复核】同一目标可能反复停留在原处。"
                    + HINTS[report["axis"]]
                    + "若本章承接这条线，让变化影响选择。服从现有章纲与作者意图，勿强行反转或提前揭底。")
    except Exception:
        logging.getLogger(__name__).warning("跳过三章推进提示", exc_info=True)
    return ""
