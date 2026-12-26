"""角色剧场。一次成功的回合只新增一条记录，前序与其他分支不可变。"""
import json
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.dialog.snapshot import text_hash
from app.db import get_db
from app.generation import play_world
from app.generation import theatre as stage
from app.llm.provider import get_assistant_provider, LocalFallbackLLMProvider
from app.models import AssistantMessage as Message, Project
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/projects/{pid}/theatre", tags=["theatre"])
ModeDeclaration = stage.ModeDeclaration
TabletopDeclaration = stage.TabletopDeclaration


class Turn(StrictRequest):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    parent_id: int | None = Field(default=None, gt=0)
    opening: stage.Opening | None = None
    event: stage.OptionalText = ""
    player: stage.Name | None = None
    move: stage.Action | None = None
    declare: stage.ModeDeclaration | None = None

    @model_validator(mode="after")
    def valid(self):
        if bool(self.parent_id) == bool(self.opening):
            raise ValueError("开新场与续演只能选一种")
        if bool(self.player) != bool(self.move):
            raise ValueError("代入角色时请亲自决定行动")
        return self


class Plans(stage.PlanRequest):
    source: int = Field(gt=0, strict=True)


class CheckPreviewRequest(StrictRequest):
    """只读的成功概率预告（upgrade2 / U-C / UC7）：不掷骰、不写库。"""

    actor: str = Field(min_length=1, max_length=80)
    attribute: str | None = None
    skill: str | None = None


def rows(pid):
    return select(Message).where(Message.project_id == pid, Message.kind == stage.KIND)


def plan_rows(pid):
    return select(Message).where(Message.project_id == pid, Message.kind == "theatre_plan")


def batches(pid, source):
    return plan_rows(pid).where(Message.payload["source_id"].as_integer() == source).order_by(Message.id.desc())


def project(db, pid):
    book = db.get(Project, pid)
    if not book:
        raise HTTPException(404, "找不到这部作品")
    return book


def summary(row, chapter=None):
    data = row.payload
    return dict(id=row.id, parent_id=data["path"][-1] if data["path"] else None,
                root=data["path"][0] if data["path"] else row.id, number=len(data["path"])+1,
                place=row.text, hook=data["round"]["hook"], end=data["round"]["end"],
                chapter=chapter if chapter is not None else data.get("chapter"),
                mode=data.get("mode", "scene"),
                previous_id=data.get("scene", {}).get("previous", {}).get("id"))


def engine_status() -> dict[str, object]:
    """Expose the actual theatre provider without ever exposing credentials."""
    provider = get_assistant_provider()
    fallback = isinstance(provider, LocalFallbackLLMProvider)
    return {
        "label": "本地模板" if fallback else str(getattr(provider, "label", "未知模型")),
        "model": "local-template" if fallback else str(getattr(provider, "model", "") or "未标注模型"),
        "provider": "local" if fallback else str(getattr(provider, "provider_name", "") or getattr(provider, "label", "")),
        "is_fallback": fallback,
        "ready": not fallback,
    }


@router.get("")
def lobby(pid: int, before: int | None = None, db: Session = Depends(get_db)):
    book = project(db, pid)
    cards, places = stage.roster(db, book)
    stmt = rows(pid)
    if before:
        stmt = stmt.where(Message.id < before)
    recent = db.scalars(stmt.order_by(Message.id.desc()).limit(31)).all()
    root_ids = {
        (row.payload.get("path") or [row.id])[0]
        for row in recent[:30]
        if isinstance(row.payload, dict)
    }
    roots = db.scalars(rows(pid).where(Message.id.in_(root_ids))).all() if root_ids else []
    chapters = {
        row.id: (row.payload.get("scene") or {}).get("chapter")
        for row in roots
        if isinstance(row.payload, dict)
    }
    return dict(title=book.title, short=book.work_type == "short", cards=cards, places=places,
                card_inventory=stage.card_inventory(db, book),
                engine=engine_status(),
                limit=stage.LIMIT, history=[
                    summary(r, chapters.get((r.payload.get("path") or [r.id])[0]))
                    for r in recent[:30]
                ],
                before=recent[29].id if len(recent) > 30 else None)


def branch(db, pid, row):
    if row is None:
        raise HTTPException(404, "找不到这段排演")
    ids = row.payload["path"]
    chain = db.scalars(rows(pid).where(Message.id.in_(ids)).order_by(Message.id)).all() if ids else []
    if [r.id for r in chain] != ids:
        raise HTTPException(409, "这段排演缺少前序记录")
    chain.append(row)
    scene = chain[0].payload["scene"]
    rounds = [dict(id=r.id, **r.payload["round"]) for r in chain]
    plan_row = db.scalar(batches(pid, row.id).limit(1))
    plans = (plan_row.payload.get("plans") or []) if plan_row else []
    # B8：状态面板读引擎投影，不再由前端自行折叠（消除前后端两套口径）。
    # 老行没有 world_state → 用同一条分支的回合重算；纯函数 ⇒ detail() 幂等。
    stored = row.payload.get("world_state")
    world = play_world.from_payload(stored) if (
        isinstance(stored, dict)
        and stored.get("version") == play_world.WORLD_STATE_VERSION) else (
        stage.world_of(scene, rounds))
    return dict(scene=scene, summary=summary(row, scene.get("chapter")), rounds=rounds,
                recollections=stage.recollections(scene, rounds), plans=plans,
                world_state=play_world.to_payload(world))


@router.post("/plans")
def plans(pid: int, body: Plans, db: Session = Depends(get_db)):
    project(db, pid)
    source = db.scalar(rows(pid).where(Message.id == body.source))
    if source is None:
        raise HTTPException(404, "找不到要观察的排演")
    key = "theatre-plan:" + body.request_id
    signature = text_hash(body.model_dump_json())
    old = db.scalar(plan_rows(pid).where(Message.dedupe_key == key))
    if old:
        if old.payload.get("signature") != signature:
            raise HTTPException(409, "这次请求编号已用于另一份计划")
        return {"source": body.source, "plans": old.payload.get("plans") or []}
    performance = branch(db, pid, source)
    scene, rounds = performance["scene"], performance["rounds"]
    if body.horizon < scene["chapter"]:
        raise HTTPException(422, "计划截止章不能早于排演所在章。")
    if any(c["secret"] and c["secret"] in body.focus for c in scene["cast"]):
        raise HTTPException(422, "公开关注点中含有角色的私密交代，请改写。")
    provider = get_assistant_provider()
    if not provider or isinstance(provider, LocalFallbackLLMProvider):
        raise HTTPException(503, "请先配置助手模型后再观察幕后计划。")
    # 计划可能触发数次远程推理，不在调用期间占用数据库会话锁。
    db.rollback()
    cast = scene["cast"]
    generated = []
    for seat in cast:
        plan = stage.make_plan(provider, scene, rounds, seat, body.horizon, body.focus)
        identity = text_hash(json.dumps([body.source, plan], sort_keys=True, ensure_ascii=False))
        generated.append(dict(plan, id=identity))
    project(db, pid)
    db.add(Message(project_id=pid, kind="theatre_plan", role="assistant", text=scene["place"],
                   dedupe_key=key, payload={"signature": signature, "source_id": body.source,
                                            "plans": generated}))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        old = db.scalar(plan_rows(pid).where(Message.dedupe_key == key))
        if old and old.payload.get("signature") == signature:
            return {"source": body.source, "plans": old.payload.get("plans") or []}
        raise HTTPException(409, "这份幕后计划已由另一请求生成。")
    return {"source": body.source, "plans": generated}


@router.get("/{tid}")
def detail(pid: int, tid: int, db: Session = Depends(get_db)):
    project(db, pid)
    return branch(db, pid, db.scalar(rows(pid).where(Message.id == tid)))


@router.post("/{tid}/preview-check")
def preview_check(pid: int, tid: int, body: CheckPreviewRequest,
                  db: Session = Depends(get_db)):
    """只读：返回 `{difficulty, modifier, need, probability, risk}`（UC7）。"""
    project(db, pid)
    data = detail(pid, tid, db)
    scene, rounds = data["scene"], data["rounds"]
    from app.generation.rulesets import tabletop as rules

    cards = scene.get("engine_cards") or []
    ruleset = rules.load_rules(cards)
    world = stage.world_of(scene, rounds)
    seat = next((c for c in scene.get("cast") or [] if c.get("name") == body.actor), None)
    state = rules.load_actor_state(seat, cards, prior=world)
    return rules.preview_check(
        actor=body.actor, actor_state=state, rules=ruleset,
        attribute=body.attribute, skill=body.skill,
        dc_offset=rules.difficulty_offset(scene.get("difficulty")),
    )


@router.get("/{tid}/check-options")
def check_options(pid: int, tid: int, actor: str = Query(min_length=1, max_length=80),
                  db: Session = Depends(get_db)):
    """只读：跑团检定可选属性/技能与当前有效值；不掷骰、不写库。"""
    project(db, pid)
    data = detail(pid, tid, db)
    scene, rounds = data["scene"], data["rounds"]
    from app.generation.rulesets import tabletop as rules

    cards = scene.get("engine_cards") or []
    ruleset = rules.load_rules(cards)
    world = stage.world_of(scene, rounds)
    seat = next((c for c in scene.get("cast") or [] if c.get("name") == actor), None)
    state = rules.load_actor_state(seat, cards, prior=world)
    raw_tier = scene.get("difficulty") or "default"
    tier = raw_tier if raw_tier in rules.DIFFICULTY_OFFSETS else "default"
    offset = rules.difficulty_offset(tier)
    options = rules.check_options(
        actor=actor, actor_state=state, rules=ruleset, dc_offset=offset)
    return {
        "actor": actor,
        "known_actor": seat is not None,
        "rules_source": options["rules_source"],
        "default_attribute": options["default_attribute"],
        "default_skill": options["default_skill"],
        "difficulty_tier": tier,
        "difficulty_offset": offset,
        "attributes": options["attributes"],
        "skills": options["skills"],
    }


@router.post("")
def play(pid: int, body: Turn, db: Session = Depends(get_db)):
    book = project(db, pid)
    # 旧版请求的哈希不含 continuity，升级后仍能幂等重放。
    exclude = {}
    if body.declare is None:
        exclude["declare"] = True
    if body.opening:
        opening_exclude = {}
        if body.opening.mode == "scene":
            opening_exclude["mode"] = True
        # Z11：`difficulty` 的默认值不进幂等签名 → 老客户端重放旧请求不会 409。
        if body.opening.difficulty == "default":
            opening_exclude["difficulty"] = True
        if not body.opening.continuity:
            opening_exclude["continuity"] = True
        elif not body.opening.continuity.plan_ids:
            opening_exclude["continuity"] = {"plan_ids"}
        exclude["opening"] = opening_exclude
    signature = text_hash(body.model_dump_json(exclude=exclude))
    key = "theatre:" + body.request_id

    def existing():
        row = db.scalar(rows(pid).where(Message.dedupe_key == key))
        if row and row.payload["signature"] != signature:
            raise HTTPException(409, "这次请求已用于另一轮排演")
        return branch(db, pid, row) if row else None

    saved = existing()
    if saved:
        return saved
    if body.opening:
        scene, rounds = stage.freeze(db, book, body.opening), []
        if selection := body.opening.continuity:
            previous = detail(pid, selection.source, db)
            # 重演可能引用更早的一版，只在同书、同一回合的存档中查找。
            missing = set(selection.plan_ids) - {p["id"] for p in previous["plans"]}
            if missing:
                for batch in db.scalars(batches(pid, selection.source).execution_options(yield_per=20)):
                    for plan in batch.payload["plans"]:
                        if plan["id"] in missing:
                            previous["plans"].append(plan)
                            missing.remove(plan["id"])
                    if not missing:
                        break
            stage.inherit(scene, previous, selection)
    else:
        parent = detail(pid, body.parent_id, db)
        scene, rounds = parent["scene"], parent["rounds"]
    stage.validate_declaration(scene, rounds, body.player, body.declare)
    # 不在多次模型调用期间占用数据库连接。
    db.rollback()
    provider = get_assistant_provider()
    if not provider or isinstance(provider, LocalFallbackLLMProvider):
        raise HTTPException(503, "请在模型设置里配置助手模型后再开演。")
    try:
        result = stage.advance(
            provider, scene, rounds, body.event, body.player, body.move,
            declare=body.declare)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    project(db, pid)
    data = dict(signature=signature, path=[r["id"] for r in rounds], round=result,
                chapter=scene.get("chapter"), mode=scene.get("mode","scene"))
    if not rounds:
        data["scene"] = scene
    row = Message(project_id=pid, kind=stage.KIND, role="assistant", text=scene["place"],
                  dedupe_key=key, payload=data)
    db.add(row)
    try:
        # B2 + B9：注入与校验同源。先 flush 拿自增主键，再把本回合的世界状态
        # 与被丢弃条目写回 payload（JSON 列，flush 后可直接换对象再 commit）。
        # ⚠️ 不能原地改 `data`：SQLAlchemy 的 JSON 列按**值相等**判断脏，
        # 原地改会让 committed_state 一起变，UPDATE 静默不发出。
        db.flush()
        world = stage.world_of(scene, rounds)
        # B16：本回合的移动声明要与 changes 一起折进世界状态（无 move 时不出键）。
        turn_payload = {"id": row.id, "changes": result.get("changes") or []}
        if isinstance(result.get("move"), dict):
            turn_payload["move"] = result["move"]
        world = play_world.apply_turn(
            world, turn_payload, scene=scene, secrets=stage.seat_secrets(scene))
        row.payload = {
            **data,
            "round": {**result, "dropped": [
                play_world.ledger_payload(item) for item in world.dropped]},
            "world_state": play_world.to_payload(world),
        }
        db.commit()
    except IntegrityError:
        db.rollback()
        saved = existing()
        if saved:
            return saved
        raise
    return branch(db, pid, row)
