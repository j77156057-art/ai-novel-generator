"""作品级复核。按总纲版本、伏笔位置、原文哈希领取任务，服务重启后扫描补偿。"""
import logging
import threading
import time
from uuid import uuid4

from sqlalchemy import select

from app.generation import story_plan as story
from app.models import AssistantMessage

LEASE = 600
READER = "story_reader"
log = logging.getLogger(__name__)


def automation(active):
    return (active.payload.get("automation") or {}) if active else {}


def jobs_for(db, active):
    plan = story.Plan.model_validate(active.payload["plan"])
    texts = story.manuscripts(db, active.project_id, [t.resolve for t in plan.threads])
    return {str(i): story.review_key(active.payload["turn"], i, texts[t.resolve])
            for i, t in enumerate(plan.threads) if texts[t.resolve] and len(texts[t.resolve]) <= 30000}


def state(active, checks):
    config = automation(active)
    result = dict(enabled=bool(config.get("enabled")), revision=config.get("revision", 0))
    for check in checks:
        job = config.get("jobs", {}).get(check.pop("_key"))
        if check["review"]:
            check["task"] = "done"
        elif check["state"] in ("matched", "check") and result["enabled"]:
            check["task"] = job["status"] if job else "pending"
            if job:
                check["attempts"] = job["attempts"]
                check["error"] = job.get("error")
    return result


def update_jobs(active, jobs):
    active.payload = {**active.payload, "automation": {**automation(active), "jobs": jobs}}


def owns(active, tid, key, token):
    cfg = automation(active)
    return (cfg.get("enabled") and active.payload["turn"] == tid and
            cfg.get("jobs", {}).get(key, {}).get("token") == token)


def ready(job, now):
    if not job:
        return True
    return job["status"] in ("running", "waiting") and job["until"] <= now


def claim(db, pid):
    from app.routers.story_plan import book
    _, active = book(db, pid, lock=True)
    cfg = automation(active)
    if not cfg.get("enabled"):
        return
    possible = jobs_for(db, active)
    done = set(db.scalars(select(AssistantMessage.dedupe_key).where(
        AssistantMessage.project_id == pid, AssistantMessage.kind == story.REVIEW,
        AssistantMessage.dedupe_key.in_(list(possible.values())))))
    jobs = {key: v for key, v in cfg.get("jobs", {}).items() if key in possible.values() and key not in done}
    now = time.time()
    for index, key in possible.items():
        old = jobs.get(key, {})
        if key in done or not ready(old, now):
            continue
        token = uuid4().hex
        turn = active.payload["turn"]
        jobs[key] = dict(token=token, status="running", until=now+LEASE, attempts=old.get("attempts", 0)+1)
        update_jobs(active, jobs)
        db.commit()
        return turn, int(index), key, token


def process(factory, pid):
    from app.routers.story_plan import book, review_text
    from fastapi import HTTPException
    with factory() as db:
        active = story.active_row(db, pid)
        cfg = automation(active)
        if not cfg.get("enabled"):
            return False
        # 空闲时只读，不争用项目写锁。
        plan = story.Plan.model_validate(active.payload["plan"])
        checks = story.inspection(db, pid, active.payload["turn"], plan)
        if not any(c["state"] in ("matched", "check") and not c["review"] and
                   ready(cfg.get("jobs", {}).get(c["_key"]), time.time()) for c in checks):
            return False
        db.rollback()
        work = claim(db, pid)
        if not work:
            return False
        tid, index, key, token = work
        try:
            review_text(pid, tid, index, db, (key, token))
        except Exception as exc:
            db.rollback()
            _, active = book(db, pid, lock=True)
            if owns(active, tid, key, token):
                jobs = dict(automation(active)["jobs"])
                count = jobs[key]["attempts"]
                jobs[key] = dict(status="waiting" if count < 3 else "failed",
                                 until=time.time()+30*count, attempts=count,
                                 error="助手未配置" if isinstance(exc, HTTPException) and exc.status_code == 503
                                 else "未能取得有效原文证据")
                update_jobs(active, jobs)
                db.commit()
            log.warning("伏笔复核未完成 project=%s turn=%s index=%s error=%s",
                        pid, tid, index, type(exc).__name__)
        return True


def start(factory):
    stop = threading.Event()

    def run():
        while not stop.wait(8):
            try:
                with factory() as db:
                    ids = db.scalars(select(AssistantMessage.project_id).where(
                        AssistantMessage.kind == story.ACTIVE,
                        AssistantMessage.payload["automation"]["enabled"].as_boolean().is_(True))).all()
                for pid in ids:
                    if stop.is_set():
                        return
                    try:
                        process(factory, pid)
                    except Exception:
                        log.exception("作品复核任务读取失败 project=%s", pid)
            except Exception:
                log.exception("作品复核扫描失败")
    worker = threading.Thread(target=run, daemon=True, name="story-reviews")
    worker.start()

    def close():
        stop.set()
        worker.join(timeout=2)
    return close


def reader_summary(db, pid):
    from app.agents.dialog.snapshot import text_hash
    entries = db.scalars(select(AssistantMessage.payload).where(
        AssistantMessage.project_id == pid, AssistantMessage.kind == READER)).all()
    if not entries:
        return []
    texts = story.manuscripts(db, pid, {v["chapter"] for v in entries})
    versions = {n: text_hash(t) for n, t in texts.items() if t}
    stats = {}
    for entry in entries:
        chapter = entry["chapter"]
        if entry["version"] != versions.get(chapter):
            continue
        item = stats.setdefault(chapter, dict(chapter=chapter, count=0, anticipation=0,
                                              slow=0, right=0, fast=0, notes=[]))
        item["count"] += 1
        item["anticipation"] += entry["anticipation"]
        item[entry["pace"]] += 1
        if entry["note"] and len(item["notes"]) < 8:
            item["notes"].append(entry["note"])
    for item in stats.values():
        item["anticipation"] = round(item["anticipation"]/item["count"], 2)
    return sorted(stats.values(), key=lambda v: v["chapter"])
