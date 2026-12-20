"""分角色合演的单次授权。推荐只能由模型产生，客户端不能指定演员、预算或替换章节。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import json
import logging
import secrets
from typing import Literal

from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.ai_detection.plot_progress import digest
from app.config import settings
from app.generation import ensemble
from app.generation.plot_design import Record
from app.generation.prompts import chapter_outline_entry, character_display_name, filter_available_characters, merged_constraint_items
from app.llm.provider import OpenAICompatibleChatProvider
from app.models import AgentRun, Generation, Project, StoryCard

TTL = timedelta(minutes=10)
TASK = "chapter_ensemble_offer"
EXPIRED = "合演建议已失效或使用过，正文、设定或模型可能发生变化。请重新发起写作。"


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Decision(Record):
    offer_id: int = Field(gt=0)
    token: str = Field(pattern=r"^[0-9a-f]{64}$")
    choice: Literal["approve_once", "standard", "cancel"]


@dataclass(frozen=True)
class Permit:
    offer_id: int
    project_id: int
    chapter: int
    model: str
    actors: tuple[str, ...]
    scene: str = field(repr=False)
    source: str
    nonce: str = field(repr=False)


def _fingerprint(value):
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _cards(db, project_id):
    return db.scalars(select(StoryCard).where(
        StoryCard.project_id == project_id, StoryCard.enabled.is_(True)
    ).order_by(StoryCard.id).execution_options(populate_existing=True)).all()


def _binding(db, project, provider, story_cards, chapter):
    """以实际写手的资料、渠道和模型链为准。密钥不参与序列化。"""
    from app.generation.engine import _projected_character_cards

    # 正式组装会从已定稿章节补齐首登与性别。建议阶段只计算同一投影，取消不会修改角色卡。
    persona = _projected_character_cards(db, project, chapter) or project.plot_bible
    return _fingerprint(dict(
        project=project.id, persona=persona, premise=project.premise, outline=project.outline,
        title=project.title, refs=project.reference_novel_ids, length=project.generation_length,
        style=project.style, genre=project.genre, continuation=project.continuation_novel_id,
        model=[provider.label, provider.model, provider.base_url, provider._model_chain()],
        cards=[[c.id, c.title, c.kind, c.fields] for c in story_cards],
        history=history_signature(db, project.id),
    ))


def _context(db, project, body, plan, theatre, provider):
    from app.generation.engine import _appeared_character_names, is_short_project
    from app.kg.queries import get_reminders

    chapter = plan["chapter"]
    if (not settings.ensemble_proposals_enabled or not chapter or plan["chapter_end"] != chapter
            or body.fast or is_short_project(project)
            or not isinstance(provider, OpenAICompatibleChatProvider)):
        return None
    outline = chapter_outline_entry(project.outline, chapter)
    scene = ensemble.scene_brief("\n".join(str(t).strip() for t in (
        body.instruction, body.chapter_opening, outline, project.premise if chapter == 1 else None,
        (theatre or {}).get("scene", {}).get("conflict"),
    ) if t), 4800)
    if not scene:
        return None
    reminders = get_reminders(db, project.id, source="generated")
    cards, _ = merged_constraint_items(reminders, project.plot_bible)
    known = _appeared_character_names(db, project, reminders, up_to_chapter=chapter)
    eligible, _ = filter_available_characters(cards, chapter=chapter, chapter_context=outline, appeared_names=known)
    declared = isinstance(project.plot_bible, dict) and "characters" in project.plot_bible
    cast = {character_display_name(c, chapter) for c in eligible} if declared or cards else None
    story_cards = _cards(db, project.id)
    if cast is None:
        names = [c.title for c in story_cards if c.kind == "character"]
        names.extend(c["name"] for c in (theatre or {}).get("characters", []) if c.get("name"))
        cast = set(names) if names else None
    binding = _binding(db, project, provider, story_cards, chapter)
    source = _fingerprint(dict(
        params=body.model_dump(exclude={"ensemble_decision"}), chapter=chapter, theatre=theatre,
        binding=binding, timeline=project.plot_timeline, persona=project.plot_bible,
        roster=sorted(cast) if cast is not None else None,
    ))
    return scene, cast, source, binding


def history_signature(db, project_id):
    rows = db.execute(select(Generation.id, Generation.chapter_range, Generation.segment_no, Generation.text,
                             Generation.quality_json).where(Generation.project_id == project_id)
                      .order_by(Generation.id))
    return _fingerprint([[row.id, row.chapter_range, row.segment_no, digest(row.text or ""),
                          digest(row.quality_json or "")] for row in rows])


def propose(db, project, body, plan, theatre, provider):
    try:
        context = _context(db, project, body, plan, theatre, provider)
        if not context:
            return dict(status="standard")
        scene, cast, source, _ = context
        selected = ensemble.choose(provider, scene, cast)
    except Exception:
        logging.getLogger(__name__).warning("合演建议暂不可用 project=%s", project.id)
        return dict(status="unavailable")
    if not selected:
        return dict(status="standard")
    token = secrets.token_hex(32)
    started = now()
    model = provider.model
    chapter = plan["chapter"]
    limit = ensemble.budget(len(selected.actors))
    record = dict(chapter=chapter, actors=selected.actors, budget=limit)
    encoded = json.dumps(dict(record, source=source), ensure_ascii=False)
    run = AgentRun(project_id=project.id, role="assistant", model=model, status="offered", task_type=TASK,
                   request_hash=_fingerprint([token, encoded]), started_at=started, note="建议本章分角色合演",
                   payload_json=encoded)
    db.add(run)
    db.flush()
    offer_id = run.id
    db.commit()
    return dict(status="offered", token=token, offer_id=offer_id, **record, model=model,
                reason=selected.reason, expires_at=(started + TTL).isoformat() + "Z")


def consume(db, project, body, plan, theatre, provider):
    decision = body.ensemble_decision
    if not decision:
        return None
    run = db.get(AgentRun, decision.offer_id, populate_existing=True)
    instant = now()
    if (not run or run.project_id != project.id or run.task_type != TASK or run.status != "offered"
            or not instant - TTL < run.started_at <= instant or run.cancel_requested
            or not secrets.compare_digest(run.request_hash, _fingerprint([decision.token, run.payload_json]))):
        raise ValueError(EXPIRED)
    approved = decision.choice == "approve_once"
    permit = None
    if approved:
        context = _context(db, project, body, plan, theatre, provider)
        payload = json.loads(run.payload_json)
        if not context or run.model != provider.model or payload.get("source") != context[2]:
            raise ValueError(EXPIRED)
        scene, _, _, binding = context
        actors = tuple(payload["actors"])
        if payload["budget"] != ensemble.budget(len(actors)):
            raise ValueError(EXPIRED)
        permit = Permit(run.id, project.id, plan["chapter"], run.model, actors, scene,
                        binding, secrets.token_hex(32))
    # 失去竞争的第二个请求不能沿用同一份许可；消费与正文事务分开，中断也不退回。
    result = db.execute(update(AgentRun).where(
        AgentRun.id == run.id, AgentRun.task_type == TASK, AgentRun.status == "offered",
        AgentRun.project_id == project.id, AgentRun.request_hash == run.request_hash,
        AgentRun.payload_json == run.payload_json, AgentRun.cancel_requested.is_(False),
        AgentRun.started_at == run.started_at,
    ).values(status="approved" if approved else "declined", finished_at=None if approved else instant,
             request_hash=_fingerprint(asdict(permit)) if permit else run.request_hash,
             idempotency_key=_stop_key(project.id, decision) if approved else None,
             note="作者仅授权本章一次合演" if approved else "作者未授权合演"))
    if result.rowcount != 1:
        db.rollback()
        raise ValueError(EXPIRED)
    db.commit()
    return permit


def claim(db, project, prep, permit):
    """从消费到开演可能经历长时间的普通写前准备。核对最终上下文，再原子开演一次。"""
    if (not settings.ensemble_proposals_enabled or permit.project_id != project.id or permit.chapter != prep.chapter
            or not isinstance(prep.provider, OpenAICompatibleChatProvider)
            or permit.model != prep.provider.model):
        raise ValueError(EXPIRED)
    allowed = prep.ctx.get("constraints", {}).get("characters") or []
    if (allowed or (isinstance(project.plot_bible, dict) and "characters" in project.plot_bible)):
        if set(permit.actors) - set(allowed):
            raise ValueError(EXPIRED)
    with Session(db.get_bind()) as audit:
        current = audit.get(Project, permit.project_id)
        if not current or permit.source != _binding(audit, current, prep.provider, _cards(audit, current.id),
                                                    permit.chapter):
            raise ValueError(EXPIRED)
        instant = now()
        result = audit.execute(_run(permit).where(
            AgentRun.status == "approved", AgentRun.cancel_requested.is_(False),
        ).values(status="running", lease_at=instant, note="本章合演已开始"))
        if result.rowcount != 1:
            raise ValueError(EXPIRED)
        audit.commit()


def _run(permit):
    return update(AgentRun).where(
        AgentRun.id == permit.offer_id, AgentRun.task_type == TASK, AgentRun.project_id == permit.project_id,
        AgentRun.model == permit.model, AgentRun.request_hash == _fingerprint(asdict(permit)),
    )


def _total(calls, key):
    values = [c[key] for c in calls if type(c.get(key)) is int]
    return sum(values) if values else None


def usage_summary(run):
    """诊断页只暴露计量，包含进程中断时最后一个尚未得到回报的请求。"""
    if run.task_type != TASK:
        return None
    from app.agent_run_meta import payload

    data = payload(run)
    calls = data.get("calls")
    if not isinstance(calls, list):
        calls = []
    count = sum(isinstance(row, dict) and type(row.get("input_tokens")) is int
                and type(row.get("output_tokens")) is int for row in calls)
    stages = [str(row.get("stage"))[:120] for row in calls
              if isinstance(row, dict) and row.get("stage")]
    resume = data.get("resume")
    resume_available = (
        run.status == "failed" and run.error_code == "interrupted"
        and isinstance(resume, list) and bool(resume)
        and all(isinstance(item, dict) and isinstance(item.get("result"), dict) for item in resume)
    )
    return dict(requests=len(calls), reported=count, input_tokens=run.input_tokens, output_tokens=run.output_tokens,
                active=run.status in ("approved", "running") and data.get("status", "running") == "running",
                current_stage=stages[-1] if stages else None,
                completed_stages=list(dict.fromkeys(stages)),
                resume_calls=len(resume) if isinstance(resume, list) else 0,
                resume_available=resume_available)


def _stop_key(project_id, decision):
    return _fingerprint(["stop", project_id, decision.offer_id, decision.token])


def dismiss(db, project, body):
    """点击关闭或中途离开。只能撤销这次建议，无法改变其权限。"""
    decision = body.ensemble_decision
    if not decision or decision.choice != "cancel":
        raise ValueError(EXPIRED)
    try:
        consume(db, project, body, None, None, None)
        return "declined"
    except ValueError:
        # 可能刚提交授权而后台还在准备。凭原令牌撤回，不能凭 ID 取消其他任务。
        run = db.get(AgentRun, decision.offer_id, populate_existing=True)
        if (not run or run.project_id != project.id or run.task_type != TASK
                or not secrets.compare_digest(run.idempotency_key or "", _stop_key(project.id, decision))
                or not request_stop(db, run)):
            raise ValueError(EXPIRED) from None
        return "cancel_requested"


def request_stop(db, run):
    """取消与下一次调用共用同一条记录。在途的请求可能已计费，必须保留其回报。"""
    if not (usage_summary(run) or {}).get("active"):
        return False
    # 确认之后到真正开演之间，写手可能仍在准备。这里撤销许可使 claim 无法成功。
    row = db.execute(update(AgentRun).where(
        AgentRun.id == run.id, AgentRun.task_type == TASK, AgentRun.status == "approved",
    ).values(cancel_requested=True, status="failed", finished_at=now(), error_code="cancelled", idempotency_key=None,
             note="合演开始前已取消", error_message="本次未发起合演请求"))
    if not row.rowcount:
        # 刚从 approved 切换到 running 时也要取消，不接受已交给写手的任务。
        db.refresh(run)
        if not usage_summary(run)["active"]:
            db.rollback()
            return False
        row = db.execute(update(AgentRun).where(
            AgentRun.id == run.id, AgentRun.task_type == TASK, AgentRun.status == "running",
            AgentRun.payload_json == run.payload_json,
        ).values(cancel_requested=True))
    db.commit()
    db.refresh(run)
    return row.rowcount == 1


def checkpoint(bind, permit, calls, status="running", resume=None):
    """独立事务记下每次调用前后的用量。正文回滚、断流均不抹掉已经发生的消耗。"""
    record = dict(chapter=permit.chapter, budget=ensemble.budget(len(permit.actors)), status=status,
                  calls=[{k: v for k, v in row.items() if k != "actor"} for row in calls],
                  resume=list(resume or []))
    with Session(bind) as audit:
        statement = _run(permit).where(AgentRun.status == "running")
        if calls and calls[-1]["status"] == "pending":
            if not settings.ensemble_proposals_enabled:
                raise ValueError(EXPIRED)
            statement = statement.where(AgentRun.cancel_requested.is_(False))
        result = audit.execute(statement.values(
            payload_json=json.dumps(record, ensure_ascii=False), lease_at=now(),
            input_tokens=_total(calls, "input_tokens"), output_tokens=_total(calls, "output_tokens"),
            duration_ms=_total(calls, "ms"), note=f"第{permit.chapter}章合演 · 已发起 {len(calls)} 次请求"))
        if result.rowcount != 1:
            raise ValueError(EXPIRED)
        cancel = audit.scalar(select(AgentRun.cancel_requested).where(AgentRun.id == permit.offer_id))
        audit.commit()
        if cancel or not settings.ensemble_proposals_enabled:
            raise ValueError("合演已取消")


def finish(bind, permit, *, saved=False):
    """仅终结当前单次授权，不接受恢复、重放或再授权。不能用审计异常覆盖已保存的正文。"""
    if not permit:
        return
    try:
        with Session(bind) as audit:
            row = audit.get(AgentRun, permit.offer_id)
            report = json.loads(row.payload_json)
            issue = None
            if not saved:
                issue = ("cancelled", "本次写作取消，已发出的请求仍可能计费") if row.cancel_requested else (
                    "interrupted", "本次写作中断，未收到保存完成通知")
            elif report.get("status") == "fallback":
                issue = ("fallback", "合演中止，已保存普通写作的正文")
            n = len(report.get("calls", []))
            status = "failed" if issue else "success"
            audit.execute(_run(permit).where(AgentRun.status.in_(["approved", "running"])).values(
                status=status, finished_at=now(), idempotency_key=None, note=f"第{permit.chapter}章合演 · {n} 次额外请求",
                error_code=issue[0] if issue else None, error_message=issue[1] if issue else None))
            audit.commit()
    except Exception:
        logging.getLogger(__name__).warning("合演回执未能完结 run=%s", permit.offer_id)
