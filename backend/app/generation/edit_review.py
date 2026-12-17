"""手改前章后的关联复核。保存依赖指纹，不保留被删除的前章原文。"""
from __future__ import annotations

import json
import re
from collections import Counter

from pydantic import ValidationError
from sqlalchemy import select

from app.creative_feedback import text_version
from app.generation import character_memory, plot_fulfillment as pf, plot_progress
from app.models import Generation


def targets(db, source, text):
    # 连续手改时旧索引已清空，保留第一次保存记录的目标版本，禁止自动换成未经确认的新稿。
    carried = pending(source)
    if carried:
        return carried
    impact = character_memory.decision_impact(db, source, text)
    if not impact["affected_segments"]:
        return []
    topics = {n: set() for n in impact["affected_segments"]}
    for chain in impact["chains"]:
        for step in chain["affected"]:
            topics[step["segment"]].add(chain["owner"] + " · " +
                {"promise": "承诺", "belief": "判断", "relationship": "关系"}[chain["kind"]])
    for hook in impact["foreshadows"]:
        if hook["segment"]:
            topics[hook["segment"]].add("伏笔 · " + hook["title"])
    rows = db.execute(select(Generation.id, Generation.segment_no, Generation.chapter_range, Generation.text)
                      .where(Generation.project_id == source.project_id,
                             Generation.segment_no.in_(topics)).order_by(Generation.segment_no))
    return [dict(id=row.id, segment=row.segment_no, chapter=plot_progress.single_chapter(row.chapter_range),
                 version=text_version(row.text or ""), topics=sorted(topics[row.segment_no]))
            for row in rows if row.text]


def metadata(db, source, text):
    items = targets(db, source, text)
    if items:
        return json.dumps(dict(edit_review=dict(version=text_version(text), segment=source.segment_no,
                          chapter=plot_progress.single_chapter(source.chapter_range), targets=items)),
                          ensure_ascii=False)
    return None


def pending(source):
    if '"edit_review"' not in (source.quality_json or ""):
        return []
    try:
        data = json.loads(source.quality_json or "{}")["edit_review"]
        if (data["version"] == text_version(source.text or "") and data["segment"] == source.segment_no
                and data["chapter"] == plot_progress.single_chapter(source.chapter_range)
                and isinstance(data["targets"], list)):
            return [item for item in data["targets"] if isinstance(item, dict)
                    and all(type(item.get(k)) is int for k in ("id", "segment", "chapter"))
                    and isinstance(item.get("version"), str) and isinstance(item.get("topics"), list)
                    and all(isinstance(t, str) for t in item["topics"])]
    except (ValueError, TypeError, KeyError, RecursionError):
        pass
    return []


def fingerprint(gen):
    return dict(id=gen.id, segment=gen.segment_no, chapter=plot_progress.single_chapter(gen.chapter_range),
                version=text_version(gen.text or ""))


def valid_pair(db, pid, before, after):
    if not before.get("chapter") or not after.get("chapter") or before["chapter"] >= after["chapter"]:
        return False
    index = plot_progress.index_rows(db.execute(select(Generation.id, Generation.chapter_range)
                                               .where(Generation.project_id == pid)))
    for item in (before, after):
        row = index.get(item["chapter"])
        if not row or row.id != item["id"]:
            return False
        actual = db.execute(select(Generation.id, Generation.segment_no, Generation.chapter_range, Generation.text)
                            .where(Generation.project_id == pid, Generation.id == row.id)).one_or_none()
        if not actual or fingerprint(actual) != item:
            return False
    return before["segment"] < after["segment"]


def _new_repeat(before, after):
    """仅拦截返修新增的长句复用，忽略原稿已有的重复。"""
    def counts(text):
        text = re.sub(r"[\s，。！？、：；“”‘’…—]", "", text)
        return Counter(text[i:i+16] for i in range(len(text)-15))
    old = counts(before)
    return any(n > max(1, old[s]) for s, n in counts(after).items())


def inspect(provider, chapter, earlier, later, context):
    """只有双方原文可定位、两次判断一致的冲突才拟稿。"""
    previous = [(chapter, earlier)]
    evidence, conflict = pf._compare(provider, previous, later, pf._body(later), topics=context["topics"])
    if not conflict:
        return ("disputed" if evidence.get("disputed") else "clear"), None, None
    context = dict(context, previous=previous, author="只修正前章改稿引起的矛盾，保留本章其余选择和代价。"
                   "不要从其他段落搬用动作或对话，不用新道具替代消失的物件。")
    routes = pf._routes(provider, context, later, conflict, {})
    feedback = None
    for route in routes:
        try:
            trial = pf._candidate(provider, dict(context=context), later, {"continuity": conflict},
                                  len(later), None, route=route, feedback=feedback)
        except ValidationError:
            feedback = "上次格式有误。每个 quote 只摘6至12个连续原文字，replacement 写改后的完整段落。"
            if len(routes) == 1:
                routes.append(route)
            continue
        except pf.PatchRejected:
            continue
        if not trial:
            continue
        draft = trial[0]
        if _new_repeat(later, draft):
            feedback = "出现了新增的重复对白或动作，请检查相邻段落，不能把其他段的句子搬到修改段。"
            if len(routes) == 1:
                routes.append(route)
            continue
        verdict, remaining = pf._compare(provider, previous, draft, pf._body(draft), topics=context["topics"])
        if not remaining and not verdict.get("disputed"):
            return "pending", draft, conflict
    return "unresolved", None, conflict
