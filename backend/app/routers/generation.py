"""M4 生成环路由：续写单段 / 续写多段 / 流式续写 / 生成前预览(plan) / 查看已生成段。

端点：
- POST /api/generate            续写一段（同步，等整段返回）
- POST /api/generate-loop       连续续写多段
- POST /api/generate-stream     流式续写（SSE，长文首字即显）
- POST /api/generate-plan       仅组装上下文与提示词（不调 LLM），供生成前漂移预检
- GET  /api/generations/{pid}   列出某项目已生成的全部段落
- PATCH /api/generations/{pid}/{generation_id}  手动改一段正文并重算总结/图谱
- POST /api/generations/{pid}/{gid}/coherence-ack  确认一条一致性 finding
- GET  /api/projects/{pid}/generation-status  轻量进度（段数/最新段·章/是否在生成）
- GET  /api/projects/{pid}/segments/{no}/snapshot  取某段生成时的提示词/权威快照
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import Field, BaseModel  # noqa: F401 - 供类型标注/未来扩展保留
from typing import Literal
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

import json as _json
import logging

from app.config import settings
from app.ai_detection import replanning
from app.db import get_db
from app.generation import chapter_labels
from app.generation import chapter_evidence, chapter_state, literary_editor, plan_progress, plot_progress, recall_revision, world_memory, world_state
from app.generation import character_memory, edit_review, ensemble, ensemble_consent
from app.generation.summary_tree import summary_data
from app.generation import (
    build_context,
    generate_loop,
    generate_next_segment,
)
from app.generation.engine import _apply_gate_limits, _catalog_skeleton, _character_template_block, _narrative_entity_names, _style_info, _style_narrative, _style_profile, _style_source_ids, _next_segment_no, current_node_prompt, is_short_project, short_part_sizes, preflight_timeline_gate, _timeline_progress, _chapter_ordinal, _authorial_prompt_block, _authorial_gate_waiver
from app.generation.continuity_guard import ContinuityBlocked
from app.generation.narrative_runtime import NarrativeRuntimeBlocked
from app.generation.length_guard import LengthBlocked
from app.generation.outline_notice import build_notice
from app.generation.writing_gate import WritingGateBlocked, run_writing_gate
from app.generation.prompts import build_system_prompt, build_user_prompt, chapter_outline_entry, tone_directive
from app.generation.repetition import parse_quality
from app.generation.story_cards import render_for_project as _render_story_cards
from app.generation.story_plan import writer_brief
from app.creative_feedback import feedback_context, text_version
from app.models import Generation, Project
from app.schemas import StrictRequest
from app.llm.metering import BudgetExceededError, usage_scope

router = APIRouter(prefix="/api", tags=["generation"])

_logger = logging.getLogger(__name__)


class WritingRequest(StrictRequest):
    instruction: str | None = Field(default=None, max_length=16000)
    expected_chapter: int | None = Field(default=None, strict=True, ge=1, le=9999)
    project_id: int
    novel_ids: list[int] | None = None  # 缺省用 project.reference_novel_ids
    max_chars: int | None = None  # 缺省用 project.generation_length
    # 章号/章区间：`"44"` 或 `"44-46"`。缺省由 `chapter_labels.resolve` 推导
    # （库内最大章号 +1），前端不改也能出章。
    chapter_range: str | None = None
    # 快速模式：写手关思考、重写轮限 1 次、跳过归属/声纹/对白下限等模型校正。
    # 只保留确定性的并段/段数/引号/字数守卫，质量略粗、单章更快。
    fast: bool = False
    # 章前作者选择/确认的开场方式；空串/None 时提示词与旧版逐字节一致。
    chapter_opening: str | None = None
    # 伏笔节奏：off=不注入台账 / auto=按规划器现算 / manual=按台账作者设置。
    foreshadow_mode: str = "auto"
    # 仅续写时可选引用同作品内一条角色剧场分支的公开状态。
    theatre_round_id: int | None = Field(default=None, gt=0, strict=True)


class GenerateBody(WritingRequest):
    ensemble_decision: ensemble_consent.Decision | None = None
    # 诊断中心交回的安全合演快照。只接受服务端签发的任务 ID，不能由客户端
    # 选择演员、预算或注入任意阶段结果。
    resume_run_id: int | None = Field(default=None, gt=0, strict=True)


class GenerateLoopBody(StrictRequest):
    project_id: int
    novel_ids: list[int] | None = None
    # 默认 1（历史值为 3，此处刻意下调并留痕）：引擎的设计是「一次长段」而非多段短循环
    # ——短循环会把前情/大纲反复塞进上下文，既压低提示词缓存命中率又易触发会话压缩
    #（见 engine.generate_next_segment 的 docstring）。要连写多段请调用方显式给数，
    # 缺省不该悄悄替用户连生成 3 段、还让他以为只写了一段。
    segments: int = 1
    max_chars: int | None = None
    chapter_range: str | None = None


class GeneratePlanBody(StrictRequest):
    project_id: int
    novel_ids: list[int] | None = None


class RegenerateBody(StrictRequest):
    instruction: str | None = Field(default=None, max_length=16000)
    project_id: int
    segment_no: int
    novel_ids: list[int] | None = None
    max_chars: int | None = None
    # 只是「改标签」：重写不改章号，所以这里允许指向已存在的章。
    chapter_range: str | None = None
    # 伏笔节奏：off=不注入台账 / auto=按规划器现算 / manual=按台账作者设置。
    foreshadow_mode: str = "auto"
    # 快速模式：跳过复述/对白下限等模型校正，重写轮限 1 次；
    # 只保留确定性并段/段数/引号/字数守卫（与 /generate-stream 同口径）。
    fast: bool = False
    # 作者选择的角色剧场状态，作为本次重写的公开场景参照。
    theatre_round_id: int | None = Field(default=None, gt=0, strict=True)


class UpdateGenerationTextBody(StrictRequest):
    """手动改正文。新客户端提交开始编辑时的版本，旧客户端仍可仅发正文。"""

    text: str
    expected_text_version: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def _edit_text(gen, body):
    text = body.text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise HTTPException(status_code=400, detail="正文不能为空")
    if len(text) > 200_000:
        raise HTTPException(status_code=400, detail="正文过长（上限 200000 字）")
    if body.expected_text_version and text_version(gen.text or "") != body.expected_text_version:
        raise HTTPException(status_code=409, detail=_EDIT_CONFLICT)
    current = (gen.text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return text, text != current


_EDIT_CONFLICT = "正文已在别处修改。请先复制你的修改，再重新打开最新版对照。"


class CoherenceAckBody(StrictRequest):
    """确认一条一致性 finding（`review_required` 的「确认后放行」）。

    `key` 是 finding 的稳定标识（`check@段落`，见 `coherence.Finding.key`）。
    `acknowledged=False` 可撤销确认。
    """

    key: str
    acknowledged: bool = True


class ContinuityDecisionBody(StrictRequest):
    """作者对一条跨章连续性 finding 的裁决。"""

    key: str = Field(min_length=1, max_length=100)
    decision: Literal["accepted", "revise", "rejected"]
    note: str = Field(default="", max_length=1000)
    expected_text_version: str = Field(pattern=r"^[a-f0-9]{64}$")


def _require_project(db: Session, project_id: int) -> Project:
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return proj


def _foreshadow_mode(value: str | None) -> str:
    """伏笔节奏开关：只接受 off / auto / manual，其余 422。"""
    mode = str(value or "auto").strip().lower()
    if mode not in ("off", "auto", "manual"):
        raise HTTPException(
            status_code=422,
            detail="伏笔节奏只接受「关闭 / 自动 / 手动」",
        )
    return mode


def _begin_generation(project_id: int, *, ensemble=False) -> None:
    """同一项目禁止并发生成（B4）：拿不到租约就 409，不静默排队。

    段模式没有章号可去重，双击「生成」会各起一次模型调用并各落一段；
    流式入口的请求早已返回 200，更拦不住。租约在 finally 里释放，
    残留租约按 TTL 过期（见 `app.generation.inflight`）。
    """
    from app.generation.inflight import AUTHOR_LEASE_SECONDS, try_begin

    if not try_begin(project_id, ttl=AUTHOR_LEASE_SECONDS if ensemble else None):
        raise HTTPException(
            status_code=409,
            detail="该项目已有生成在进行中；请等当前生成结束后再试"
                   "（同一项目不允许并发生成）",
        )


def _end_generation(project_id: int) -> None:
    from app.generation.inflight import end

    end(project_id)


def _resolve_novel_ids(proj: Project, override: list[int] | None) -> list[int]:
    if override:
        return override
    return list(proj.reference_novel_ids or [])


def _planning_notice(proj: Project) -> dict | None:
    """预检用的规划缺口（不受 `planning_guard_mode` 影响，始终只报告）。"""
    from app.generation.planning_guard import planning_block

    return planning_block(proj)


def _require_planning_ready(proj: Project) -> None:
    """规划就绪闸（P0）：`block` 模式下规划不完整直接 409。

    `report`（默认）不拦，缺口通过 `/generate-plan` 的 `planning` 字段暴露。
    """
    mode = str(getattr(settings, "planning_guard_mode", "report") or "report").lower()
    if mode != "block":
        return
    from app.generation.planning_guard import planning_block

    block = planning_block(proj)
    if block:
        raise HTTPException(status_code=409, detail=block)


def _require_workflow_ready(db: Session, proj: Project) -> None:
    """生成前的**工序链闸门**：流程没过就别生成（别绕过流程）。

    拦的是具体缺口（不是「项目没资料」那种自由生成）：

    - 有待批的写回建议 → 正文要改完才能继续生成；
    - 文风档案没真进到提示词里（提示词体检有 error）→ 生成出来也是白写。

    自由生成（没选参考语料、没有文风档案）一律放行 ——
    闸门拦的是「流程没走完」，不是「用户没准备」。
    """
    _require_planning_ready(proj)
    from app.agents.workflow import generation_block
    block = generation_block(db, proj)
    if block:
        raise HTTPException(status_code=409, detail=block)


def _chapter_plan(
    db: Session, proj: Project, raw: str | None, *, allow_existing: bool = False
) -> dict:
    """章号入参 → 章标签；非法/撞章一律 400，不静默改数。"""
    try:
        return chapter_labels.resolve(db, proj, raw, allow_existing=allow_existing)
    except chapter_labels.ChapterRangeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _to_generation_out(gen: Generation, preview: int | None = None, *, index=None, active=None, ledger=None) -> dict:
    """段落出参。`preview=N` 时 text 只回前 N 字符（带省略号），chars 仍是真实字数。

    长书（几十万字）每次列表都回全部正文，前端只为拿卡片 150 字预览时尤其浪费；
    预览是服务端截断，调用方无需再判断长度。
    """
    raw_text = gen.text or ""
    quality = parse_quality(gen.quality_json)
    chapter_state.present(gen, quality, ledger, preview=preview is not None)
    if "literary_review" in quality:
        quality["literary_review"] = literary_editor.public_report(quality["literary_review"], raw_text)
    if "plot_progress" in quality:
        quality["plot_progress"] = plot_progress.public_report(gen, quality["plot_progress"], index)
    if "cross_chapter" in quality:
        quality["cross_chapter"] = plot_progress.public_cross_chapter_report(
            gen, quality["cross_chapter"], index)
    if "plan_progress" in quality:
        quality["plan_progress"] = plan_progress.public_report(gen, quality["plan_progress"], index, active)
    if "chapter_evidence" in quality:
        quality["chapter_evidence"] = chapter_evidence.public_report(gen, quality["chapter_evidence"], index, active)
    if "world_state" in quality:
        quality["world_state"] = world_state.public_report(gen, quality["world_state"], index)
    if "world_recall" in quality:
        quality["world_recall"] = world_memory.public_refs(gen, quality["world_recall"], index)
    if "recall_revision" in quality:
        quality["recall_revision"] = recall_revision.public_report(gen, quality, index)
    if preview is None:
        shown_text = gen.text
    else:
        limit = max(1, min(int(preview), 2000))
        shown_text = (
            raw_text if len(raw_text) <= limit else raw_text[:limit] + "…"
        )
    return {
        "id": gen.id,
        "project_id": gen.project_id,
        "segment_no": gen.segment_no,
        "chapter_range": gen.chapter_range,
        "text": shown_text,
        "text_version": text_version(raw_text),
        "review_targets": edit_review.pending(gen) if preview is None else [],
        # 真实字符数：预览模式也能正确显示字数，不必依赖被截断的 text。
        "chars": len(raw_text),
        "summary": gen.summary,
        # 复读闸门结论。`NULL` → verdict="undetected"（未检测），**不是**「正常」。
        "quality": quality,
        # 本章素材脚注（真正拼进 prompt 的具体素材快照）。NULL / 坏 JSON →
        # 空数组：本列落地前的历史行与「本章没用素材」同形，界面都不显示脚注。
        "materials": _load_materials(gen.materials_json),
    }


def _load_materials(raw: str | None) -> list[dict]:
    """读回 `materials_json`；NULL / 坏 JSON 一律返回空数组（不编造脚注）。"""
    if not raw:
        return []
    try:
        value = _json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _check_destination(db, project, body, plan):
    if body.expected_chapter is None:
        return
    if (plan["chapter"] != body.expected_chapter or plan["chapter_end"] != body.expected_chapter
            or chapter_labels.next_chapter_number(db, project.id) != body.expected_chapter):
        raise HTTPException(409, "正文进度已变化，请回到剧场重新核对目标章节。")


def _selected_theatre_context(
    db: Session, project: Project, round_id: int | None, target_chapter: int | None,
) -> dict | None:
    """Resolve an author-selected performance into a validated public snapshot."""
    if round_id is None:
        return None
    from app.generation.theatre import writer_snapshot

    snapshot = writer_snapshot(db, project.id, round_id)
    scene = snapshot.get("scene") or {}
    scene_chapter = scene.get("chapter")
    if (
        target_chapter is not None
        and type(scene_chapter) is int
        and scene_chapter > target_chapter
    ):
        raise HTTPException(409, "不能把未来章节的排演状态写进较早章节。")
    return snapshot


def _latest_theatre_context(
    db: Session, project: Project, target_chapter: int | None,
) -> dict | None:
    """Resolve the newest usable public文游 projection for正文 generation.

    文游 is an auxiliary layer of writing, so callers that do not explicitly pick a
    branch still receive the latest already-recorded public experience.  The
    projection is rebuilt through ``writer_snapshot`` and invalid or future branches
    are skipped.  This keeps private plans, secrets, and sibling choices out of the
    writer context without making the author wire a round id by hand.
    """
    from app.generation.theatre import KIND, writer_snapshot
    from app.models import AssistantMessage

    rows = db.scalars(
        select(AssistantMessage).where(
            AssistantMessage.project_id == project.id,
            AssistantMessage.kind == KIND,
        ).order_by(AssistantMessage.id.desc()).limit(80)
    ).all()
    for row in rows:
        try:
            snapshot = writer_snapshot(db, project.id, row.id)
            scene = snapshot.get("scene") or {}
            chapter = scene.get("chapter")
            if (
                target_chapter is not None
                and type(chapter) is int
                and chapter > target_chapter
            ):
                continue
            return snapshot
        except Exception:  # noqa: BLE001 — stale or malformed history must not block writing
            continue
    return None


def _resolve_theatre_context(
    db: Session, project: Project, round_id: int | None, target_chapter: int | None,
) -> dict | None:
    """Use an explicit branch when supplied, otherwise auto attach public state."""
    if round_id is not None:
        return _selected_theatre_context(db, project, round_id, target_chapter)
    return _latest_theatre_context(db, project, target_chapter)


def _same_origin(request: Request):
    """跨站网页不能用本地开放的 CORS 发起高成本操作。无浏览器标头的本地 API 仍需单次凭据。"""
    if request is None:
        return
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if ((site is not None and site != "same-origin")
            or (not site and origin and origin != f"{request.url.scheme}://{request.url.netloc}")):
        raise HTTPException(403, "请在当前写作台内确认本次操作。")


def _preflight(db, project, plan, provider):
    timeline_written, chapter_based = _timeline_progress(db, project)
    chapter = _chapter_ordinal(plan["label"])
    if chapter is None and chapter_based:
        chapter = timeline_written + 1
    preflight_timeline_gate(project, timeline_written, provider, db,
                            chapter=chapter, chapter_based=chapter_based)


def _ensure_budget(db: Session, project_id: int | None = None) -> None:
    """阶段 B · 预算护栏：写生成前检查预算（未设预算 → 不查汇总、不拦）。

    - 超限且启用拦截 → HTTP 402 + 结构化 detail（``error=budget_exceeded``）；
    - 未设预算 / 未超限 / 仅提醒 → 直接放行（默认零影响）；
    - 读配置或汇总失败 → 告警并放行（预算系统是旁路控制，不拖垮生成）。

    阶段 B 扩展：传入 ``project_id`` 时同时检查该项目的日/月上限（与全局上限
    同时生效；项目超限的 scope 为 ``project_daily`` / ``project_monthly``）。
    """
    from app.llm import metering

    try:
        status = metering.budget_status(db, project_id=project_id)
    except Exception:  # noqa: BLE001 - 预算检查失败不阻断生成
        _logger.warning("预算检查失败，已放行本次生成请求", exc_info=True)
        return
    if status.get("blocked"):
        raise HTTPException(
            status_code=402, detail=metering.budget_error_payload(status),
        )


def _scoped_stream(events, *, project_id: int, source: str):
    """把流式事件生成器包成「每次 next() 单独套 usage_scope」的生成器。

    为什么不能整个 for 循环外一层 ``with usage_scope(...)``：SSE 生成器由
    Starlette 在线程池里逐次 ``next()`` 推进，各次可能落在不同线程/不同
    Context。ContextVar 的 token 必须在创建它的同一个 Context 里 ``reset``，
    否则会抛「Token was created in a different Context」把整条流打断（实测
    阶段 B 扩展首轮门禁 6 条流式用例因此失败）。这里把 set/reset 收在单次
    ``next()`` 内部：模型调用都在 ``next(events)`` 里发生、看得到上下文；
    ``yield`` 放在 with 之外，token 不会跨 yield 存活。
    """
    while True:
        with usage_scope(project_id=project_id, source=source):
            try:
                event = next(events)
            except StopIteration:
                return
        yield event


@router.post("/generation/ensemble-proposal")
def ensemble_proposal(body: WritingRequest, db: Session = Depends(get_db), request: Request = None):
    """单章写前判断。无论是否有提议，这个端点都不能执行合演。"""
    from app.generation.engine import _require_distill_ready
    from app.llm.provider import OpenAICompatibleChatProvider, get_llm_provider

    _same_origin(request)
    project = _require_project(db, body.project_id)
    _require_workflow_ready(db, project)
    _foreshadow_mode(body.foreshadow_mode)
    if body.fast or is_short_project(project) or not settings.ensemble_proposals_enabled:
        return {"status": "standard"}
    plan = _chapter_plan(db, project, body.chapter_range)
    _check_destination(db, project, body, plan)
    provider = get_llm_provider()
    if (not plan["chapter"] or plan["chapter"] != plan["chapter_end"]
            or not isinstance(provider, OpenAICompatibleChatProvider)):
        return {"status": "standard"}
    _begin_generation(body.project_id)
    try:
        # 与正式写作共用已有的时间线规划与存档。先解决缺计划/缺档案，再询问是否付费。
        _require_distill_ready(db, project)
        _preflight(db, project, plan, provider)
        theatre = _resolve_theatre_context(db, project, body.theatre_round_id, plan["chapter"])
        return ensemble_consent.propose(db, project, body, plan, theatre, provider)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    finally:
        _end_generation(body.project_id)


def _authorize(db, project, body, plan, theatre):
    from app.llm.provider import get_llm_provider

    if body.resume_run_id is not None:
        if body.ensemble_decision:
            raise HTTPException(409, "续跑合演不能同时提交新的授权决定")
        try:
            permit = ensemble_consent.resume(db, project, body, plan, theatre, get_llm_provider())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ensemble_permit": permit}
    if not body.ensemble_decision:
        return {}
    try:
        permit = ensemble_consent.consume(db, project, body, plan, theatre, get_llm_provider())
    except ValueError as exc:
        raise HTTPException(409, ensemble_consent.EXPIRED) from exc
    if body.ensemble_decision.choice == "cancel":
        raise HTTPException(409, "本次写作已取消")
    return {"ensemble_permit": permit} if permit else {}


@router.post("/generation/ensemble-dismiss")
def dismiss_ensemble(body: GenerateBody, db: Session = Depends(get_db), request: Request = None):
    _same_origin(request)
    if not body.ensemble_decision or body.ensemble_decision.choice != "cancel":
        raise HTTPException(422, "仅接受取消操作")
    project = _require_project(db, body.project_id)
    try:
        return {"status": ensemble_consent.dismiss(db, project, body)}
    except ValueError as exc:
        raise HTTPException(409, ensemble_consent.EXPIRED) from exc


@router.post("/generate")
def generate(body: GenerateBody, db: Session = Depends(get_db), request: Request = None) -> dict:
    if body.ensemble_decision:
        _same_origin(request)
    proj = _require_project(db, body.project_id)
    _require_workflow_ready(db, proj)
    novel_ids = _resolve_novel_ids(proj, body.novel_ids)
    # 章号：入参优先，缺省推导；冲突/越界在调模型前就 400（不烧额度）。
    # 短篇不分配章号（跳过大纲/章节/时间线），整篇按段模式落库。
    short = is_short_project(proj)
    plan = (
        {"label": None, "chapter": None, "chapter_end": None}
        if short else _chapter_plan(db, proj, body.chapter_range)
    )
    _check_destination(db, proj, body, plan)
    theatre_context = _resolve_theatre_context(
        db, proj, body.theatre_round_id, plan["chapter"],
    )
    # 阶段 B：预算护栏（调模型前拦截；未设预算 / 未超限 → 直接放行）。
    _ensure_budget(db, proj.id)
    foreshadow_mode = _foreshadow_mode(body.foreshadow_mode)
    _begin_generation(proj.id, ensemble=bool(body.resume_run_id or
                                             (body.ensemble_decision and body.ensemble_decision.choice == "approve_once")))
    approved = {}
    saved = False
    try:
        approved = _authorize(db, proj, body, plan, theatre_context)
        # 阶段 B 扩展：本次生成内的真实 LLM 调用都归到当前项目（按项目用量/预算结算）。
        with usage_scope(project_id=proj.id, source="generate"):
            result = generate_next_segment(
                db, proj, novel_ids=novel_ids, max_chars=body.max_chars,
                chapter_range=plan["label"], fast_mode=body.fast,
                chapter_opening=body.chapter_opening,
                foreshadow_mode=foreshadow_mode,
                theatre_context=theatre_context,
                **approved,
                **({"instruction": body.instruction} if body.instruction else {}),
            )
        saved = True
    except (LengthBlocked, chapter_labels.ChapterIdentityError,
            ContinuityBlocked, NarrativeRuntimeBlocked) as exc:
        # 两条生成侧硬判据：章身份解析失败 / 压缩后仍超篇幅上限 → 不落正文。
        # 422 带 blocked 明细（哪一段、原文、实测与上限），不是 500。
        raise HTTPException(status_code=422, detail=exc.to_dict()) from exc
    except ValueError as exc:
        # 档案预检失败（未蒸馏）等可操作错误：409 + 明确指引，
        # 而不是 500 或把请求挂死在同步蒸馏上
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except BudgetExceededError as exc:
        # 阶段 B：provider 层预算护栏（并发生成绕过入口检查时兜底）→ 402。
        raise HTTPException(status_code=402, detail=exc.as_dict()) from exc
    except RuntimeError as exc:
        # 模型渠道把超时/断连包成 RuntimeError（见 llm/provider.py）。不要回
        # 500——页面只会显示 Internal Server Error，作者不知道「没写进去、
        # 能不能重试」。明确成 503 + retryable。
        detail = str(exc)
        if isinstance(exc, ensemble.Interrupted):
            raise HTTPException(status_code=409, detail=detail) from exc
        if "chat 调用失败" in detail or "timed out" in detail.lower():
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "llm_unavailable",
                    "message": ("模型渠道超时或断开，本次没有写入正文；"
                                "等一两分钟再点生成，连续失败请换渠道。"),
                    "retryable": True,
                },
            ) from exc
        raise
    finally:
        # 用入参 project_id 而不是 proj.id：会话一旦进入 PendingRollback，
        # 访问 proj 的过期属性会再抛异常，把真实错误掩盖成 500。
        try:
            if approved:
                if not saved:
                    db.rollback()
                ensemble_consent.finish(db.get_bind(), approved.get("ensemble_permit"), saved=saved)
        finally:
            _end_generation(body.project_id)
    # 写正文后质量不达标、且该流派仍无专属方法包 → 后台补一次调研（只出草稿）。
    # 同一流派只补一次，失败只记日志，绝不影响本次已落库的正文。
    try:
        from app.methods import auto as pack_auto

        seg = result.get("segment_no")
        pack_auto.maybe_start_after_quality(db, proj, [int(seg)] if seg else [])
    except Exception:  # noqa: BLE001 —— 自动调研是增强，不能拖垮生成
        logging.getLogger(__name__).warning(
            "写后流派方法包调研启动失败 project=%s", proj.id)
    return {
        **_to_generation_out(_last_generation(db, proj.id)),
        # 落库仍是 200：复读只标记不拒绝（D7）。
        "repetition": result.get("repetition"),
        "length": result.get("length"),
        "summary_style": result.get("summary_style"),
        "structure_check": result.get("structure_check"),
        # 对白口语 / 叙述句式体检（只报告）：与流式 done 同键。
        "dialogue_colloquial": result.get("dialogue_colloquial"),
        "literary_review": result.get("literary_review"),
        "narrative_repetition": result.get("narrative_repetition"),
        "warnings": result.get("warnings") or [],
        # 本章实际收到的章纲：缺纲/校验跳过显式回执，blocking 恒为 False。
        # 短篇没有章纲，回执整个省略。
        "outline": None if short else build_notice(
            db, proj, plan["chapter"], plan["chapter_end"]),
        "debug": {
            "system_prompt": result["system_prompt"],
            "user_prompt": result["user_prompt"],
            "constraints": result["constraints"],
            "rag_context": result["rag_context"],
        },
    }


def _maybe_research_after_stream(db: Session, project_id: int, segment_no) -> None:
    """流式 done 之后：质量不达标 + 该流派仍无专属包 → 后台补一次调研。

    `segment_no` 缺失（老引擎/异常事件）时直接跳过，不猜段号。
    """
    try:
        seg = int(segment_no) if segment_no is not None else 0
    except (TypeError, ValueError):
        return
    if not seg:
        return
    try:
        from app.methods import auto as pack_auto

        proj = db.get(Project, project_id)
        if proj is None:
            return
        pack_auto.maybe_start_after_quality(db, proj, [seg])
    except Exception:  # noqa: BLE001 —— 自动调研是增强，不能拖垮已完成的流
        logging.getLogger(__name__).warning(
            "流式写后流派方法包调研启动失败 project=%s seg=%s", project_id, seg)


@router.post("/generate-stream")
def generate_stream(body: GenerateBody, db: Session = Depends(get_db), request: Request = None):
    """流式续写：SSE(text/event-stream) 逐块下发，长文首字即显、不干等。

    生成器内部持有独立 session——StreamingResponse 跑在线程池，避免跨线程复用
    依赖注入的 session（SQLAlchemy Session 非线程安全）。
    """
    if body.ensemble_decision:
        _same_origin(request)
    proj = _require_project(db, body.project_id)
    _require_workflow_ready(db, proj)
    novel_ids = _resolve_novel_ids(proj, body.novel_ids)
    short = is_short_project(proj)
    plan = (
        {"label": None, "chapter": None, "chapter_end": None}
        if short else _chapter_plan(db, proj, body.chapter_range)
    )
    _check_destination(db, proj, body, plan)
    theatre_context = _resolve_theatre_context(
        db, proj, body.theatre_round_id, plan["chapter"],
    )
    # 阶段 B：预算护栏（开流前 402，而不是 200 后再发 SSE error）。
    _ensure_budget(db, proj.id)
    # 开流前校验：非法值要在 200 之前回 422，不能等 SSE 起来才报错。
    foreshadow_mode = _foreshadow_mode(body.foreshadow_mode)
    # 开流前预检时间线写前闸门：一旦返回 StreamingResponse，生成器里抛的 409
    # 只能被吞成 SSE error 事件，前端拿不到状态码与结构化 detail，三种一键
    # 修复按钮就不会出现（浏览器实测：HTTP 200 + data:{"type":"error",...}）。
    # 短篇不走时间线，跳过这层预检。
    from app.llm.provider import get_llm_provider

    if not short and not (body.ensemble_decision and body.ensemble_decision.choice == "cancel"):
        _preflight(db, proj, plan, get_llm_provider())
    # 在请求线程里先算好：SSE 生成器跑在线程池，不跨线程复用这个 session。
    outline_notice = (
        None if short
        else build_notice(db, proj, plan["chapter"], plan["chapter_end"])
    )
    # 生成器在依赖会话关闭后才迭代；commit 会 expire 全部字段，连 proj.id
    # 都会触发 DetachedInstanceError，所以这里先取出纯值。
    project_id = proj.id
    _begin_generation(project_id, ensemble=bool(body.resume_run_id or
                                               (body.ensemble_decision and body.ensemble_decision.choice == "approve_once")))
    try:
        approved = _authorize(db, proj, body, plan, theatre_context)
    except Exception:
        _end_generation(project_id)
        raise

    def event_stream():
        from app.db import SessionLocal
        from app.generation.engine import generate_next_segment_stream

        sdb = SessionLocal()
        saved = False
        try:
            p = sdb.get(Project, project_id)
            if body.expected_chapter is not None:
                _check_destination(sdb, p, body, plan)
            # 阶段 B 扩展：流式生成器由线程池逐次 next() 推进，每次 next 单独套上下文
            # （跨 yield 持有 ContextVar token 会在另一个 Context 里 reset 报错）。
            for ev in _scoped_stream(
                generate_next_segment_stream(
                    sdb, p, novel_ids=novel_ids, max_chars=body.max_chars,
                    chapter_range=plan["label"], fast_mode=body.fast,
                    chapter_opening=body.chapter_opening,
                    foreshadow_mode=foreshadow_mode,
                    theatre_context=theatre_context,
                    **approved,
                    **({"instruction": body.instruction} if body.instruction else {}),
                ),
                project_id=project_id,
                source="generate-stream",
            ):
                if ev.get("type") == "done":
                    saved = True
                    ev = {**ev, "outline": outline_notice}
                    _maybe_research_after_stream(sdb, project_id, ev.get("segment_no"))
                yield f"data: {_json.dumps(ev, ensure_ascii=False)}\n\n"
        except (LengthBlocked, chapter_labels.ChapterIdentityError,
                ContinuityBlocked, NarrativeRuntimeBlocked) as exc:
            # 阻断也按 SSE 事件下发：前端能拿到 blocked 明细，而不是只看到断流。
            yield f"data: {_json.dumps({'type': 'error', 'message': str(exc), **exc.to_dict()}, ensure_ascii=False)}\n\n"
        except Exception as exc:  # noqa: BLE001 - 把异常也作为 SSE 事件下发，前端可提示
            yield f"data: {_json.dumps({'type': 'error', 'message': str(exc)}, ensure_ascii=False)}\n\n"
        finally:
            bind = sdb.get_bind() if approved else None
            sdb.close()
            if approved:
                ensemble_consent.finish(bind, approved["ensemble_permit"], saved=saved)
            _end_generation(project_id)

    try:
        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )
    except Exception:
        if approved:
            ensemble_consent.finish(db.get_bind(), approved["ensemble_permit"])
        _end_generation(project_id)
        raise


@router.post("/regenerate-stream")
def regenerate_stream(body: RegenerateBody, db: Session = Depends(get_db)):
    """重生成单段（流式 SSE）：与 /generate-stream 同协议，额外带 segment_no。

    章标签：**重写不推导新章号**。不传时保留目标段原标签（原本是 `段N` 就仍是
    `段N`）——重写不产生新内容，「本次章号 = 库内最大章号 +1」会把这个旧段悄悄
    挪到未来章节上，破坏按章号的趋势与台账；传了才改，且允许指向已存在的章
    （重写本身就是声明重写）。
    """
    proj = _require_project(db, body.project_id)
    novel_ids = _resolve_novel_ids(proj, body.novel_ids)
    # 阶段 B：预算护栏（重写同样消耗 writer 额度；开流前 402）。
    _ensure_budget(db, proj.id)
    # 开流前校验：非法值要在 200 之前回 422，不能等 SSE 起来才报错。
    foreshadow_mode = _foreshadow_mode(body.foreshadow_mode)
    target = _generation_by_no(db, proj.id, body.segment_no)
    if target is None:
        raise HTTPException(status_code=404, detail="这一段不存在（可能已被删除）")
    if body.chapter_range:
        plan = _chapter_plan(db, proj, body.chapter_range, allow_existing=True)
        label = plan["label"]
        span = (plan["chapter"], plan["chapter_end"])
    else:
        label = None  # 引擎保留原标签
        span = chapter_labels.label_span(target.chapter_range)
    # 没有章号（标签是「段N」）就不涉及章纲，回执整个省略，前端按缺省处理。
    outline_notice = build_notice(db, proj, span[0], span[1]) if span else None
    if body.theatre_round_id is not None and span is None:
        raise HTTPException(409, "目标段没有章节标记，无法校验排演状态的先后顺序。")
    theatre_context = _resolve_theatre_context(
        db, proj, body.theatre_round_id, span[0] if span else None,
    )
    # 流式响应期间依赖会话已关闭：先取出纯值，生成器里绝不再读 ORM 属性
    # （commit 会 expire 全部字段，访问 proj.id 也会触发 DetachedInstanceError）。
    project_id = proj.id
    _begin_generation(project_id)

    # 两段式写入第一段：调模型前先写 pending 快照（与助手重写同一条链路）。
    # 工作台的重写此前不建快照，导致「撤销/回滚」只对助手重写可用。
    from app.agents.dialog.snapshot import SnapshotBusy, begin_snapshot

    try:
        snapshot = begin_snapshot(db, proj, target,
                                  **({"instruction": body.instruction} if body.instruction else {}))
    except SnapshotBusy as exc:
        _end_generation(project_id)
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    # 生成器里不再碰 ORM 对象：流式响应期间依赖会话可能已关闭，先取出纯值。
    snapshot_id = snapshot.id
    expected_before = snapshot.before_text

    def event_stream():
        from app.db import SessionLocal
        from app.generation.engine import regenerate_segment_stream

        sdb = SessionLocal()
        try:
            p = sdb.get(Project, project_id)
            for ev in _scoped_stream(
                regenerate_segment_stream(
                    sdb, p, body.segment_no, novel_ids=novel_ids, max_chars=body.max_chars,
                    chapter_label=label,
                    snapshot_id=snapshot_id,
                    expected_before=expected_before,
                    foreshadow_mode=foreshadow_mode,
                    theatre_context=theatre_context,
                    **({"instruction": body.instruction} if body.instruction else {}),
                    fast_mode=body.fast,
                ),
                project_id=project_id,
                source="regenerate-stream",
            ):
                if outline_notice is not None and ev.get("type") == "done":
                    ev = {**ev, "outline": outline_notice}
                yield f"data: {_json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as exc:  # noqa: BLE001 - 异常也作为 SSE 事件下发
            from app.agents.dialog.snapshot import fail_snapshot

            fail_snapshot(sdb, snapshot_id, type(exc).__name__)
            payload = {"type": "error", "message": str(exc)}
            if isinstance(exc, (ContinuityBlocked, NarrativeRuntimeBlocked)):
                # 连续性阻断同样带结构化明细：哪条冲突、原文、台账要求。
                payload.update(exc.to_dict())
            yield f"data: {_json.dumps(payload, ensure_ascii=False)}\n\n"
        finally:
            sdb.close()
            _end_generation(project_id)

    try:
        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )
    except Exception:
        _end_generation(project_id)
        raise


@router.post("/generate-loop")
def generate_loop_endpoint(body: GenerateLoopBody, db: Session = Depends(get_db)) -> dict:
    proj = _require_project(db, body.project_id)
    _require_workflow_ready(db, proj)
    # 阶段 B：预算护栏（多段连写一次可能烧掉大量额度；开写前先看预算）。
    _ensure_budget(db, proj.id)
    novel_ids = _resolve_novel_ids(proj, body.novel_ids)
    short = is_short_project(proj)
    # 逐段章标签：一次解析完整段（区间入参按段展开），引擎只收标签不推导章号。
    # 短篇没有章节：一次生成就是完整一篇，不解析章号、不产生章纲回执。
    if short:
        plans = []
        outline_notices = []
    else:
        try:
            plans = chapter_labels.resolve_many(db, proj, body.chapter_range, body.segments)
        except chapter_labels.ChapterRangeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # 在写库前算：回执描述的是「每段生成时实际拿到的章纲」，不是生成后的状态。
        outline_notices = [
            build_notice(db, proj, plan["chapter"], plan["chapter_end"]) for plan in plans
        ]
    _begin_generation(proj.id)
    try:
        with usage_scope(project_id=proj.id, source="generate-loop"):
            results = generate_loop(
                db, proj, novel_ids=novel_ids,
                segments=1 if short else body.segments, max_chars=body.max_chars,
                chapter_labels=[p["label"] for p in plans],
            )
    except WritingGateBlocked as exc:
        raise HTTPException(status_code=409, detail=exc.to_dict()) from exc
    except (LengthBlocked, chapter_labels.ChapterIdentityError,
            ContinuityBlocked, NarrativeRuntimeBlocked) as exc:
        # 前几段已按序落库，阻断段不落；回执里带 blocked 明细与段号。
        raise HTTPException(status_code=422, detail=exc.to_dict()) from exc
    except ValueError as exc:
        # 档案预检失败（未蒸馏）→ 409 + 指引，不挂死、不 500
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except BudgetExceededError as exc:
        # 阶段 B：中途耗尽预算（provider 层护栏）→ 402 + 结构化 detail。
        raise HTTPException(status_code=402, detail=exc.as_dict()) from exc
    finally:
        # 用入参 project_id 而不是 proj.id：会话一旦进入 PendingRollback，
        # 访问 proj 的过期属性会再抛异常，把真实错误掩盖成 500。
        _end_generation(body.project_id)
    watermarks = [r.get("watermark") for r in results if r.get("watermark")]
    return {
        "segments": [
            {**_to_generation_out(_generation_by_no(db, proj.id, r["segment_no"])),
             "summary": r["summary"],
             "repetition": r.get("repetition"),
             "length": r.get("length"),
             "summary_style": r.get("summary_style"),
             "dialogue_colloquial": r.get("dialogue_colloquial"),
             "literary_review": r.get("literary_review"),
             "narrative_repetition": r.get("narrative_repetition"),
             "warnings": r.get("warnings") or [],
             "outline": outline_notices[index] if index < len(outline_notices) else None,
             "watermark": r.get("watermark")}
            for index, r in enumerate(results)
        ],
        "last_system_prompt": results[-1]["system_prompt"],
        "constraints": results[-1]["constraints"],
        # 水位检查 block 时已写章节保留，后续段不再生成。
        "blocked": any(bool(r.get("watermark_blocked")) for r in results),
        "watermark": watermarks[-1] if watermarks else None,
    }


@router.post("/generate-plan")
def generate_plan(body: GeneratePlanBody, db: Session = Depends(get_db)) -> dict:
    """只组装上下文与提示词，不调用 LLM——生成前漂移预检与人工审阅。"""
    proj = _require_project(db, body.project_id)
    novel_ids = _resolve_novel_ids(proj, body.novel_ids)
    short = is_short_project(proj)
    # 预检页展示「下一次生成会拿到哪一章的章纲」；推导规则与真实生成同源。
    # 短篇没有章纲，预检也按段模式展示。
    plan = (
        {"label": None, "chapter": None, "chapter_end": None}
        if short else _chapter_plan(db, proj, None)
    )
    ctx = build_context(db, proj, novel_ids=novel_ids)
    chapter = plan["chapter"]
    chapter_brief = "" if short else writer_brief(db, proj.id, chapter)
    if chapter_brief:
        ctx["constraints"]["plotholes"] = []
    node_prompt = None
    if not short:
        timeline_written, chapter_based = _timeline_progress(db, proj)
        # Only preview the available plan. The actual writer still checks the
        # timeline gate and can plan missing nodes before dispatching a draft.
        node_prompt = current_node_prompt(
            proj, timeline_written, chapter=chapter, chapter_based=chapter_based,
            chapter_scoped=bool(chapter_brief),
        )
    profile = _style_profile(db, proj)
    # 闸门带必须在拼提示**之前**写入：对白字占比的硬下限（v23）与极短纯对白段
    # 上限都写在 system 里。不写这一句，预检页会把常量表的 6% 当成真实下限，
    # 与实际下发的那份提示不一致。
    _apply_gate_limits(
        db, proj, seg_no=_next_segment_no(db, proj.id),
        authorial_waiver=_authorial_gate_waiver(db, proj, chapter),
    )
    # 短篇：预检的下一段字数与「是不是最后一部分」按真实分段计划算。
    short_idx, short_total, short_max, short_final = 0, 1, (proj.generation_length or 4000), True
    if short:
        sizes = short_part_sizes(proj) or [short_max]
        short_total = len(sizes)
        short_idx = min(_next_segment_no(db, proj.id) - 1, short_total - 1)
        short_max = sizes[short_idx]
        short_final = short_idx >= short_total - 1
    system = build_system_prompt(
        proj.title, ctx["reminders"], _style_info(proj), proj.plot_bible,
        profile, _style_narrative(db, proj),
        # 预检必须与真实生成同口径：基调块已上移到 system，漏了它预检看到的
        # 就不是实际下发的那份提示词。
        tone_block=tone_directive(proj.premise),
        style_source_ids=_style_source_ids(proj),
        # 预检必须与真实生成同口径：首段裁剪/角色卡遮蔽/压缩趋势降权都在这里生效。
        is_opening=not ctx["prior_blocks"] and not ctx["prior_summaries"],
        catalog_skeleton=None if short else _catalog_skeleton(db, proj),
        max_chars=short_max,
        character_template_block=_character_template_block(db, proj),
        narrative_entity_names=_narrative_entity_names(db, proj),
        work_type=getattr(proj, "work_type", "serial"),
        short_part=(short_idx + 1, short_total) if short else None,
        is_final=short_final,
        has_chapter_plan=bool(chapter_brief),
    )
    preview_story_cards = _render_story_cards(db, proj.id)
    preview_outline = None if short else chapter_outline_entry(proj.outline, chapter)
    # Phase B：预检必须与真实 Writer 同口径展示作者确认的软焦点层；
    # 无生效合约时不注入、响应不多键（旧行为不变）。
    preview_authorial_block, preview_authorial_trace = _authorial_prompt_block(
        db, proj, chapter,
        {
            "pending_foreshadowing": len(str(ctx.get("foreshadow_block") or "")),
            "object_holding_state": len(str(ctx.get("item_holding_block") or "")),
            "story_cards": len(str(preview_story_cards or "")),
            "required_chapter_nodes": len(str(chapter_brief or "")) + len(str(preview_outline or "")),
            "cast_and_knowledge_scope": len(str(ctx.get("constraints") or {})),
            "canon_world_facts": len(str(ctx.get("kg_slice") or "")),
        },
    )
    user = build_user_prompt(
        ctx["prior_summaries"], ctx["rag_context"], None if short else proj.outline,
        short_max, proj.plot_bible, proj.premise,
        prior_blocks=ctx["prior_blocks"],
        style_exemplars=ctx.get("style_exemplars"),
        rag_has_forbidden=ctx.get("rag_has_forbidden", False),
        # 预检页必须与真实生成同源：漏了这块，人工审阅看到的 prompt 就不是实际下发的那份
        kg_slice=ctx.get("kg_slice") or None,
        item_holding_block=ctx.get("item_holding_block") or None,
        # 预检是**只读**路径：不传 db/provider，既不落库也不因缺计划调模型。
        # 缺计划/预算耗尽时把状态写进提示块（由 build_node_prompt 渲染），
        # 真正的生成入口才用 409 暂停。
        node_prompt=node_prompt,
        chapter_plan=chapter_brief,
        # 预检必须与真实生成同源：设定卡的增删改要能在这里直接看到效果。
        story_cards_block=preview_story_cards,
        authorial_contract_block=preview_authorial_block,
        author_preferences=feedback_context(db, proj.id)[0],
        foreshadow_block=ctx.get("foreshadow_block"),
        # v21：本章大纲点名的角色约束也要出现在预检里。
        chapter_outline=preview_outline,
        work_type=getattr(proj, "work_type", "serial"),
        short_part=(short_idx + 1, short_total) if short else None,
        is_final=short_final,
    )
    response = {
        "reminders": ctx["reminders"],
        "constraints": ctx["constraints"],
        "prior_summaries": ctx["prior_summaries"],
        # 预检页要能看见「真正下发的那份前情」有多长、丢了哪些卷 —— 否则前情被裁了
        # 用户完全无从察觉，只会在读到后面时觉得「它怎么忘了」
        "prior_blocks": ctx["prior_blocks"],
        "prior_report": ctx["prior_report"],
        "rag_context": ctx["rag_context"],
        # Phase 0.5：回传这次检索实际用的查询词（目标侧 + 衔接侧）。
        # 零成本（串本就在内存里），让「新查询词 vs 上一段摘要」的 A/B 不必跑生成。
        "rag_query": ctx.get("rag_query", ""),
        "style_exemplars": ctx["style_exemplars"],
        "system_prompt": system,
        "user_prompt": user,
        # 文风档案的预检摘要。这里刻意**不回传整份档案**（含 20 个特征的分布，
        # JSON 有 6.8KB）：前端要回答的问题是「下发的是哪份档案、它可不可信」，
        # 而不是复现统计。完整档案在 raw_novels.style_profile / projects.style_profile。
        "style_profile": _style_profile_digest(proj, profile),
        # 规则哨兵的预检摘要：哪几条硬冲突规则**当前真的会响**。
        # 必须显式说明 `item_owner_conflict` 默认沉默 —— 否则界面看上去像四条都在跑，
        # 用户会以为「没报错=没问题」，而实际是那条规则根本没参与。
        "sentinel": _sentinel_digest(proj),
        # 先看章纲：缺纲、空条目与被跳过的检查都会在这里，不藏在 prompt 里。
        "outline": None if short else build_notice(
            db, proj, plan["chapter"], plan["chapter_end"]),
        # 预检页同时暴露规划缺口（占位节点/上次规划失败），
        # 即使 `planning_guard_mode=report` 也能提前看到「这一章没有真实剧情点」。
        "planning": _planning_notice(proj),
        # 写作前门禁预览：只读，不写 last_gate；block 时预检页应直接提示。
        "writing_gate": run_writing_gate(
            db, proj, stage="preview", persist=False),
    }
    if preview_authorial_trace is not None:
        response["authorial_context"] = preview_authorial_trace
    return response


def _sentinel_digest(project: Project) -> dict:
    """哨兵的预检摘要：规则清单 + 本书的境界阶梯来源。"""
    from app.kg.sentinel import _active_rules, realm_order_from_project

    ladder = realm_order_from_project(project)
    # 未配置 = 不注入、不判定（与 power_prompt._realm_order_line 同口径）
    from_bible = bool(ladder)
    return {
        "rules": _active_rules(),
        "realm_systems": len(ladder),
        "realm_words": sum(len(g) for g in ladder),
        "realm_from_project": from_bible,
        "note": (
            "境界阶梯取自项目设定里的「力量体系」"
            if from_bible else
            "项目设定里还没有境界阶梯，不做境界判定（不注入、不抽境界事件）；"
            "要启用请先在「力量体系」里配好阶梯"
        ),
    }


def _style_profile_digest(project: Project, profile: dict | None) -> dict | None:
    """文体档案的预检摘要（够判断可信度，不含逐特征分布）。"""
    if not profile:
        return {
            "available": False,
            "reason": (
                "未选参考语料，自由生成——不注入文风档案"
                if not (project.reference_novel_ids or [])
                else "参考语料不足或拟合失败，本次已降级为不注入"
            ),
        }
    from app.style.stylometry import describe

    from app.style import health_summary
    from app.style.pipeline import DIGEST_MARK_FIELDS

    health = profile.get("corpus_health") or {}
    # 逐字段挑，不做 `**m` 展开：档案是落库的 JSON，手工改过或来自更早的
    # PIPELINE_SCHEMA 时字段可能缺，缺字段不能让预检接口整个 500。
    # 形状正确性由指纹里的 schema 保证（见 pipeline.PIPELINE_SCHEMA）。
    marks = [
        {f: (k if f == "novel" else m.get(f)) for f in DIGEST_MARK_FIELDS}
        for k, v in health.items()
        for m in (v.get("marks") or [])
    ]
    return {
        "available": True,
        "label": profile.get("label") or "",
        "unit_chars": profile.get("unit_chars"),
        "n_units": profile.get("n_units"),
        "n_train": profile.get("n_train"),
        "n_holdout": profile.get("n_holdout"),
        "cleaned": bool(profile.get("clean")),
        "source_chars": profile.get("source_chars"),
        "removed_chars": sum(v.get("removed", 0) for v in health.values()),
        "health_line": health_summary(profile),
        "marks": marks,
        "holdout_p90": (profile.get("holdout") or {}).get("mean_abs_z", {}).get("p90"),
        "text": describe(profile),
    }


@router.get("/alerts/{project_id}")
def list_alerts(project_id: int, db: Session = Depends(get_db)) -> dict:
    """规则哨兵的历史告警（按段号倒序）。

    告警**落库**才谈得上复核 —— 只放在单次生成响应里的告警，
    用户当时没看就永远丢了，也就没法回答「上次那条到底是不是误报」。
    这里只读；哨兵的判定在生成时完成，本端点不做任何重新判定。
    """
    from app.kg.sentinel import _active_rules, load_findings

    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    items = load_findings(db, project_id)
    return {
        "items": items,
        "count": len(items),
        "by_severity": {
            s: sum(1 for i in items if i["severity"] == s) for s in ("err", "warn")
        },
        # 规则清单随告警一起下发：只看告警列表会以为「没告警=没问题」，
        # 而实际有规则是默认沉默的（见 _active_rules 的说明）
        "rules": _active_rules(),
    }


@router.get("/generations/{project_id}")
def list_generations(
    project_id: int, preview: int | None = None, db: Session = Depends(get_db)
) -> list[dict]:
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    gens = db.scalars(
        select(Generation)
        .where(Generation.project_id == project_id)
        .order_by(Generation.segment_no)
    ).all()
    has_plan = any(key in (g.quality_json or "") for g in gens
                   for key in ('"plan_progress"', '"chapter_evidence"'))
    active = plan_progress.active_plan(db, project_id) if has_plan else None
    needs_index = has_plan or any(
        key in (g.quality_json or "")
        for key in ('"world_state"', '"plot_progress"', '"world_recall"', '"chapter_state"')
        for g in gens)
    index = plot_progress.index_rows(gens) if needs_index else None
    ledger = (chapter_state.replay(db, project_id, index=index)
              if any('"chapter_state"' in (g.quality_json or "") for g in gens) else None)
    return [_to_generation_out(g, preview=preview, index=index, active=active, ledger=ledger) for g in gens]


class PlanChoiceBody(StrictRequest):
    target_id: int = Field(strict=True, ge=1)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    choice: replanning.Choice


@router.put("/generations/{project_id}/{generation_id}/chapter-replan-choice")
def choose_chapter_replan(project_id: int, generation_id: int, body: PlanChoiceBody,
                          db: Session = Depends(get_db)):
    """Store an explicit author choice for a rejected chapter goal's next direction."""
    from app.routers.story_plan import book

    book(db, project_id, lock=True)
    gen = db.scalar(select(Generation).where(
        Generation.project_id == project_id, Generation.id == generation_id
    ).with_for_update().execution_options(populate_existing=True))
    if gen is None:
        raise HTTPException(404, "找不到该稿件")
    stale = HTTPException(409, "正文或大纲已变化，重规划候选已失效，请刷新后重审")
    if db.scalar(select(Generation.id).where(
            Generation.project_id == project_id, Generation.segment_no > gen.segment_no).limit(1)) is not None:
        raise stale
    raw = gen.quality_json
    quality = parse_quality(raw)
    report = quality.get("chapter_evidence")
    public = chapter_evidence.public_report(gen, report) if isinstance(report, dict) else {"status": "stale"}
    repl = public.get("replanning") or {}
    if (body.target_id != 1 or repl.get("status") != "ready"
            or not isinstance(repl.get("proposal"), dict)
            or repl["proposal"].get("revision") != body.revision):
        raise stale
    try:
        selection = chapter_evidence.set_replanning_choice(gen, body.choice, body.revision)
    except (ValueError, TypeError):
        db.rollback()
        raise stale
    with db.no_autoflush:
        updated = db.execute(update(Generation).where(
            Generation.id == generation_id, Generation.project_id == project_id,
            Generation.quality_json == raw,
        ).values(quality_json=gen.quality_json))
    if updated.rowcount != 1:
        db.rollback()
        raise stale
    db.commit()
    db.refresh(gen)
    return {"generation_id": generation_id, "choice": selection,
            "quality": _to_generation_out(gen)["quality"]}


class StateRebuildBody(StrictRequest):
    expected_text_version: str = Field(pattern=r"^[a-f0-9]{64}$")
    # 连续补录仍然逐章提交，重开页面后从第一个缺口继续。
    connected_chapter: int | None = Field(default=None, ge=1, le=9999, strict=True)


@router.post("/generations/{project_id}/{generation_id}/chapter-state")
def rebuild_chapter_state(project_id: int, generation_id: int, body: StateRebuildBody,
                          db: Session = Depends(get_db), request: Request = None):
    """只为所选单章补录，不改正文、摘要和其他审校字段。"""
    from app.llm.provider import OpenAICompatibleChatProvider, get_llm_provider

    _same_origin(request)
    project = _require_project(db, project_id)
    gen = db.get(Generation, generation_id)
    if not gen or gen.project_id != project_id:
        raise HTTPException(404, "找不到该章")
    chapter = plot_progress.single_chapter(gen.chapter_range)
    if not chapter or is_short_project(project):
        raise HTTPException(422, "只能为单章正文补录状态")
    provider = get_llm_provider()
    if not chapter_state.enabled() or not isinstance(provider, OpenAICompatibleChatProvider):
        raise HTTPException(409, "需启用连续性检查并配置可用的写作模型")
    _begin_generation(project_id)
    try:
        index = plot_progress.index_rows(db.scalars(select(Generation).where(
            Generation.project_id == project_id).execution_options(populate_existing=True)).all())
        if index.get(chapter) is not gen:
            raise HTTPException(409, "本章有多个版本或被章节区间覆盖，无法确定原文")
        if (text_version(gen.text or "") != body.expected_text_version
                or (body.connected_chapter is not None and chapter != body.connected_chapter)):
            raise HTTPException(409, _EDIT_CONFLICT)
        text, raw, segment, label = gen.text, gen.quality_json, gen.segment_no, gen.chapter_range
        try:
            quality = _json.loads(raw or "{}")
            if not isinstance(quality, dict):
                raise ValueError
            blocked = chapter_state.blocked(quality, chapter)
        except (ValueError, AttributeError, TypeError, RecursionError) as exc:
            raise HTTPException(409, "无法安全读取原审校记录，未覆盖") from exc
        if blocked:
            raise HTTPException(409, "请先处理本章已标记的连续性冲突或截断")
        before = chapter_state.replay(db, project_id, before=chapter, segment=segment, index=index)
        if any(n < chapter and row is not None and row.segment_no >= segment for n, row in index.items()):
            raise HTTPException(409, "章节顺序与正文段落不符")
        if body.connected_chapter and before.last_gap:
            raise HTTPException(409, f"第{before.last_gap}章仍未核实，已暂停连续补录")
        if chapter_state.KEY in quality:
            # 前一章补录后原有版本链可能已经重新吻合。不要再次调用模型或覆盖有效记录。
            current = before.fork()
            current.advance(chapter, gen)
            existing = current.reports.get(generation_id)
            if existing and existing["status"] == "recorded":
                return existing
        try:
            report = chapter_state.extract(provider, before, text, chapter, segment)
        except Exception as exc:
            raise HTTPException(503, "模型未能完成补录，可稍后再试") from exc
        if report["status"] != "recorded":
            detail = report.get("reason") or "仍有冲突或缺少可核验的原文"
            if report.get("previous_event"):
                raise HTTPException(409, {"message": detail + "。原记录保持不变。",
                                          "previous_event": report["previous_event"]})
            raise HTTPException(409, detail + "，原记录保持不变")
        db.expire_all()
        rows = db.scalars(select(Generation).where(Generation.project_id == project_id)
                          .with_for_update().execution_options(populate_existing=True)).all()
        latest = plot_progress.index_rows(rows)
        if (latest.get(chapter) is not gen or
                chapter_state.replay(db, project_id, before=chapter, segment=segment, index=latest).chain != before.chain):
            raise HTTPException(409, "补录期间前文已变化，请重新核对")
        quality[chapter_state.KEY] = report
        result = db.execute(update(Generation).where(
            Generation.id == generation_id, Generation.project_id == project_id, Generation.text == text,
            Generation.chapter_range == label, Generation.segment_no == segment, Generation.quality_json == raw,
        ).values(quality_json=_json.dumps(quality, ensure_ascii=False)))
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(409, _EDIT_CONFLICT)
        db.commit()
        db.refresh(gen)
        return _to_generation_out(gen)["quality"]["chapter_state"]
    finally:
        _end_generation(project_id)


@router.put("/generations/{project_id}/{generation_id}/plan-choice")
def choose_plan(project_id: int, generation_id: int, body: PlanChoiceBody, db: Session = Depends(get_db)):
    """只改续写偏好。与启用总纲共用项目锁，版本过期时拒绝写入。"""
    from app.routers.story_plan import book

    book(db, project_id, lock=True)
    gen = db.scalar(select(Generation).where(
        Generation.project_id == project_id, Generation.id == generation_id
    ).with_for_update().execution_options(populate_existing=True))
    if gen is None:
        raise HTTPException(404, "找不到该稿件")
    stale = HTTPException(409, "正文、总纲或处理方向已变化，请刷新后重新核对")
    if db.scalar(select(Generation.id).where(
        Generation.project_id == project_id, Generation.segment_no > gen.segment_no
    ).limit(1)) is not None:
        raise HTTPException(409, "后续正文已生成，历史方案仅供讨论")
    raw = gen.quality_json
    report = parse_quality(raw).get("plan_progress")
    if not report:
        raise stale
    checked = plan_progress.public_report(gen, report)
    proposal = next((i.get("proposal") for i in checked.get("items", [])
                     if i["id"] == body.target_id), None)
    if not proposal or proposal["revision"] != body.revision:
        raise stale
    if body.choice != proposal["choice"]:
        quality = _json.loads(raw)
        choices = quality["plan_progress"].setdefault("choices", {})
        key = str(body.target_id)
        choices[key] = {"choice": body.choice, "serial": choices.get(key, {}).get("serial", 0) + 1}
        result = db.execute(update(Generation).where(
            Generation.id == generation_id, Generation.project_id == project_id,
            Generation.quality_json == raw
        ).values(quality_json=_json.dumps(quality, ensure_ascii=False)))
        if result.rowcount != 1:
            db.rollback()
            raise stale
    db.commit()
    return _to_generation_out(gen)


@router.get("/generations/{project_id}/{generation_id}/sentences")
def list_generation_sentences(
    project_id: int, generation_id: int, db: Session = Depends(get_db)
) -> dict:
    """章节正文的句子区间：前端选句/改句用它，不自己复制切句规则。"""
    gen = db.get(Generation, generation_id)
    if gen is None or gen.project_id != project_id:
        raise HTTPException(status_code=404, detail="这一段正文不存在（可能已被删除）")
    from app.generation.patch import split_sentences

    spans = split_sentences(gen.text or "")
    return {
        "generation_id": gen.id,
        "segment_no": gen.segment_no,
        "chapter_range": gen.chapter_range,
        "count": len(spans),
        "items": [
            {"index": index, **span}
            for index, span in enumerate(spans, 1)
        ],
    }


@router.patch("/generations/{project_id}/{generation_id}")
def update_generation_text(
    project_id: int,
    generation_id: int,
    body: UpdateGenerationTextBody,
    db: Session = Depends(get_db),
) -> dict:
    """用户手动编辑一段正文（不调模型改字，但会重算配套数据）。

    语义边界：
    - 只改 `text`。段号 / 章身份都不动：改字不应改变「这是第几段、对应
      哪一章」的身份。
    - 旧质检清空，仅保留新版本待查的关联段。复读、文风、结构结论都是对**旧正文**算的，
      改完必须回到「未检测」，不能把旧结论冒充成新正文的结论。
    - 正文落库后立即做配套重算（见 `_resync_after_manual_edit`）：
      剧情总结、L1/L2/L3 摘要树、v2.6 KG replay、v3 批抽重入队。
      任何一步失败都不回滚正文，但会把失败原因随响应带回，界面可见。
    """
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    gen = db.get(Generation, generation_id)
    if gen is None or gen.project_id != project_id:
        raise HTTPException(status_code=404, detail="这一段正文不存在（可能已被删除）")
    text, changed = _edit_text(gen, body)
    if not changed:
        # 没改动就不重算：省一次摘要调用，也不把已有 quality 结论清掉
        return {
            **_to_generation_out(gen),
            "cascade": {
                "skipped": True,
                "summary": True,
                "tree": True,
                "kg": True,
                "v3_enqueued": False,
                "errors": [],
            },
        }
    review_metadata = edit_review.metadata(db, gen, text)
    # 读后到提交前仍可能被别的窗口修改。条件更新同时使旧稿的质检、脚注失效。
    result = db.execute(update(Generation).where(
        Generation.id == generation_id, Generation.project_id == project_id,
        Generation.text == gen.text,
    ).values(text=text, quality_json=review_metadata, materials_json=None, review_json=None)
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail=_EDIT_CONFLICT)
    db.commit()
    db.refresh(gen)

    cascade = _resync_after_manual_edit(db, project, gen, text)
    return {**_to_generation_out(gen), "cascade": cascade}


@router.post("/generations/{project_id}/{generation_id}/impact-preview")
def preview_generation_impact(
    project_id: int,
    generation_id: int,
    body: UpdateGenerationTextBody,
    db: Session = Depends(get_db),
) -> dict:
    """保存前只读预览，列出当前人物状态链中需要复核的后续段落。"""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    gen = db.get(Generation, generation_id)
    if gen is None or gen.project_id != project_id:
        raise HTTPException(status_code=404, detail="这一段正文不存在（可能已被删除）")
    text, changed = _edit_text(gen, body)
    impact = character_memory.decision_impact(db, gen, text) if changed else dict(
        chains=[], foreshadows=[], affected_segments=[], affected_count=0, coverage="unchanged")
    current = text_version(gen.text or "")
    return dict(impact, generation_id=gen.id, segment_no=gen.segment_no, changed=changed,
                current_text_version=current, proposed_text_version=text_version(text) if changed else current)


@router.post("/generations/{project_id}/{generation_id}/coherence-ack")
def acknowledge_coherence_finding(
    project_id: int,
    generation_id: int,
    body: CoherenceAckBody,
    db: Session = Depends(get_db),
) -> dict:
    """确认（或撤销确认）一条一致性 finding。

    `review_required` 档的语义是「需要作者看一眼再放行」。此前这一档既不拦、
    也没有放行入口，只存在于数据里。本端点把「已确认」记进
    `quality_json.coherence.acknowledged`（finding 稳定键的数组），界面据此
    把该条置灰、不再提醒。

    **只记录，不改正文、不改任何生成行为**：确认是作者的判断，不是系统的
    自动放行。正文改了（`quality_json` 被清空）确认记录随之失效——这是对的，
    新正文需要重新看。
    """
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    gen = db.get(Generation, generation_id)
    if gen is None or gen.project_id != project_id:
        raise HTTPException(status_code=404, detail="这一段正文不存在（可能已被删除）")
    key = str(body.key or "").strip()
    if not key:
        raise HTTPException(status_code=422, detail="key 不能为空")

    quality = _json.loads(gen.quality_json or "{}")
    if not isinstance(quality, dict):
        quality = {}
    coherence = quality.get("coherence")
    if not isinstance(coherence, dict):
        raise HTTPException(
            status_code=409,
            detail="这一段没有一致性报告（未检测或已因改字清空），无法确认",
        )
    known = {
        str(f.get("key") or "")
        for f in (coherence.get("findings") or [])
        if isinstance(f, dict)
    }
    if key not in known:
        raise HTTPException(
            status_code=404,
            detail=f"这一段没有这条一致性记录：{key}",
        )

    acked = [
        str(k) for k in (coherence.get("acknowledged") or []) if str(k).strip()
    ]
    if body.acknowledged:
        if key not in acked:
            acked.append(key)
    else:
        acked = [k for k in acked if k != key]
    coherence["acknowledged"] = acked
    quality["coherence"] = coherence
    gen.quality_json = _json.dumps(quality, ensure_ascii=False)
    db.commit()
    db.refresh(gen)
    return _to_generation_out(gen)


@router.post("/generations/{project_id}/{generation_id}/continuity-decision")
def decide_continuity_finding(
    project_id: int,
    generation_id: int,
    body: ContinuityDecisionBody,
    db: Session = Depends(get_db),
) -> dict:
    """保存作者对跨章 finding 的裁决，并为返修裁决返回定向讨论提示。"""
    project = _require_project(db, project_id)
    gen = db.scalar(select(Generation).where(
        Generation.project_id == project_id, Generation.id == generation_id,
    ).with_for_update().execution_options(populate_existing=True))
    if gen is None:
        raise HTTPException(status_code=404, detail="这一段正文不存在（可能已被删除）")
    current_version = text_version(gen.text or "")
    if current_version != body.expected_text_version:
        raise HTTPException(status_code=409, detail="正文已更新，请刷新后重新裁决")
    raw = gen.quality_json or "{}"
    quality = parse_quality(raw)
    report = quality.get("chapter_evidence")
    public = chapter_evidence.public_report(gen, report) if isinstance(report, dict) else {"status": "stale"}
    continuity = public.get("continuity_review") if isinstance(public, dict) else None
    if not isinstance(continuity, dict) or not isinstance(continuity.get("checks"), list):
        raise HTTPException(status_code=409, detail="这一段没有可用的跨章连续性报告")
    if not any(isinstance(item, dict) and item.get("id") == body.key
               for item in continuity["checks"]):
        raise HTTPException(status_code=404, detail="这一段没有这条跨章连续性记录")
    try:
        with db.no_autoflush:
            result = chapter_evidence.set_continuity_decision(
                gen, body.key, body.decision, body.note,
            )
            updated = db.execute(update(Generation).where(
                Generation.id == generation_id,
                Generation.project_id == project_id,
                Generation.text == gen.text,
                Generation.quality_json == raw,
            ).values(quality_json=gen.quality_json).execution_options(synchronize_session=False))
    except KeyError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail="这一段没有这条跨章连续性记录") from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="审校报告已更新，请刷新后重新裁决")
    db.commit()
    db.refresh(gen)
    return {
        "generation_id": generation_id,
        "key": body.key,
        "decision": result["decision"],
        "repair_prompt": result["repair_prompt"],
        "quality": _to_generation_out(gen)["quality"],
    }


def _resync_after_manual_edit(db: Session, project: Project, gen: Generation, text: str) -> dict:
    """手动改字后的配套重算：剧情总结 → 摘要树 → KG（v2.6 + v3）。

    顺序不能换：KG replay 与摘要树都从 `Generation` 表读正文/摘要，
    所以正文必须先 commit（本函数只在 commit 之后调用）。

    每一步独立兜底：正文已经落库，任何配套步骤失败都不能把保存变成失败。
    失败原因收进 `errors[]` 随响应下发，前端如实展示。
    """
    out: dict = {
        "skipped": False,
        "summary": False,
        "tree": False,
        "kg": False,
        "kg_stats": None,
        "v3_enqueued": False,
        "v3_pending": None,
        "narrative_runtime": None,
        "errors": [],
    }

    # —— 0. 叙事运行时复核 ——
    # 所有会改写既有正文的入口共用此处，包括手动改稿和工作台采纳。
    # 作者已提交的正文不会因为规则启发式结果被撤销，只把报告附回质量数据。
    try:
        from app.generation.engine import attach_narrative_runtime_review

        runtime_report = attach_narrative_runtime_review(db, project, gen)
        if runtime_report is not None:
            out["narrative_runtime"] = runtime_report
    except Exception as exc:  # noqa: BLE001 — 复核不可用时仍保留已提交正文
        db.rollback()
        out["errors"].append(f"角色与场景复核失败：{str(exc)[:120]}")
        _logger.warning("手动改正文后叙事运行时复核失败: %s", exc)

    # —— 1. 剧情总结（L1）——
    # 摘要由模型重写；超长段先做首尾截断（模型上下文/超时都不该被一段吃掉）。
    # 模型失败时退回确定性的截断摘要，保证新正文至少有一份对应的摘要；
    # 只有在连兜底都失败时才保留旧摘要并跳过摘要树重建。
    provider = None
    try:
        from app.llm.provider import LLMProvider, get_llm_provider

        provider = get_llm_provider()
        #: 送给摘要模型的最大字符数（首尾各一半，中间省略）。
        limit = 24_000
        if len(text) > limit:
            half = limit // 2
            summary_input = text[:half] + "\n……（中间省略）……\n" + text[-half:]
        else:
            summary_input = text
        try:
            summary_text = (provider.summarize(summary_input) or "").strip()
        except Exception as exc:  # noqa: BLE001 —— 模型超时/限流：退回本地截断
            summary_text = (LLMProvider.summarize(provider, summary_input) or "").strip()
            out["errors"].append(f"剧情总结没调通，已改用截断原文：{str(exc)[:80]}")
            _logger.warning("手动改正文后摘要模型失败，改用截断兜底: %s", exc)
        if not summary_text:
            raise ValueError("模型返回了空摘要")
        merged = summary_data(gen.summary)
        merged["text"] = summary_text
        written = db.execute(update(Generation).where(
            Generation.id == gen.id, Generation.project_id == project.id, Generation.text == text,
        ).values(summary=merged).execution_options(synchronize_session=False))
        if written.rowcount != 1:
            db.rollback()
            out["errors"].append("正文又有更新，已停止旧稿的摘要和图谱重算。")
            return out
        db.commit()
        db.refresh(gen)
        out["summary"] = True
    except Exception as exc:  # noqa: BLE001 —— 配套失败不阻断正文保存
        db.rollback()
        provider = None
        out["errors"].append(f"剧情总结重算失败：{str(exc)[:120]}")
        _logger.warning("手动改正文后重算摘要失败: %s", exc)

    # —— 2. 摘要树（L2 卷 / L3 主线都基于 L1，必须整棵重建）——
    if provider is not None:
        try:
            from app.generation.engine import rebuild_summary_tree

            rebuild_summary_tree(db, project, provider)
            out["tree"] = True
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            out["errors"].append(f"摘要树重建失败：{str(exc)[:120]}")
            _logger.warning("手动改正文后重建摘要树失败: %s", exc)

    # —— 3. v2.6 KG：清空 generated 侧 + 按段 replay ——
    # 增量不可行（mentions 是累加值、坑状态是覆盖值），只能全量重放，
    # 与「重新生成」走同一个入口，避免两套口径。
    try:
        from app.kg.build import rebuild_generated_kg

        kg_stats = rebuild_generated_kg(db, project.id)
        out["kg"] = bool(kg_stats.get("complete", True))
        out["kg_stats"] = {
            "segments": kg_stats.get("segments"),
            "replayed": kg_stats.get("replayed"),
            "complete": kg_stats.get("complete"),
            "failed": kg_stats.get("failed") or [],
        }
        if not out["kg"]:
            out["errors"].append("图谱重建存在失败段")
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out["errors"].append(f"图谱重建失败：{str(exc)[:120]}")
        _logger.warning("手动改正文后重建图谱失败: %s", exc)

    # —— 4. v3 KG：本段按新正文重新入队（异步 worker 落库，旧版本保留可回溯）——
    try:
        from app.generation.engine import _chapter_ordinal, _enqueue_v3_extraction

        queued = _enqueue_v3_extraction(
            db,
            project,
            gen.segment_no,
            text,
            chapter=_chapter_ordinal(gen.chapter_range),
            rebuild=True,
        )
        out["v3_enqueued"] = bool(queued.get("enqueued"))
        out["v3_pending"] = queued.get("pending")
        if not out["v3_enqueued"]:
            out["errors"].append(f"v3 批抽入队失败：{queued.get('error') or '未知原因'}")
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out["errors"].append(f"v3 批抽入队失败：{str(exc)[:120]}")
        _logger.warning("手动改正文后 v3 批抽入队失败: %s", exc)

    return out


@router.get("/projects/{project_id}/generation-status")
def generation_status(project_id: int, db: Session = Depends(get_db)) -> dict:
    """生成进度（前端轮询用）：段数 / 最新段与章 / 是否正在生成。

    为什么单独开一个端点而不是复用 `/generations/{pid}`：后者会把全部段落
    正文一起返回（长篇 40+ 段、几百 KB），每 2 秒轮询一次等于反复搬整本
    书。这里只回对账需要的四个字段，让卡片能显示「已确认 → 已落库 → 完成」
    的轨迹，而不是干等一句「执行中…」。

    `running` 来自进程内租约（`app.generation.inflight`），反映所有**走租约**
    的入口：`/generate`、助手同步生成（`/api/assistant/invoke-generation`）、
    自动返修与作者编排。四者共用同一把项目级锁，不会并发写正文。
    """
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    from app.generation.inflight import is_in_flight

    last = _last_generation(db, project_id)
    count = db.scalar(
        select(func.count())
        .select_from(Generation)
        .where(Generation.project_id == project_id)
    )
    total_chars = db.scalar(
        select(func.coalesce(func.sum(func.length(Generation.text)), 0))
        .where(Generation.project_id == project_id)
    )
    return {
        "project_id": project_id,
        "count": int(count or 0),
        "total_chars": int(total_chars or 0),
        "last_segment_no": last.segment_no if last is not None else None,
        "last_chapter": last.chapter_range if last is not None else None,
        "running": is_in_flight(project_id),
    }


# --- 内部小工具：从库中取回刚写入的 Generation，保证响应与落库一致 ---

def _last_generation(db: Session, project_id: int) -> Generation:
    return db.scalars(
        select(Generation)
        .where(Generation.project_id == project_id)
        .order_by(Generation.segment_no.desc())
    ).first()


def _generation_by_no(db: Session, project_id: int, segment_no: int) -> Generation:
    return db.scalars(
        select(Generation).where(
            Generation.project_id == project_id, Generation.segment_no == segment_no
        )
    ).first()


def _load_snapshot(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        value = _json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


@router.get("/projects/{project_id}/segments/{segment_no}/snapshot")
def get_segment_snapshot(
    project_id: int, segment_no: int, db: Session = Depends(get_db)
) -> dict:
    """返回某段生成时的提示词与权威快照（B 子系统第二刀）。

    历史行（快照列落地前生成）返回 `prompt: null` 并在 `note` 说明原因，
    不伪造内容、不拿当前项目状态回填。
    """
    gen = _generation_by_no(db, project_id, segment_no)
    if gen is None:
        raise HTTPException(status_code=404, detail="该段不存在")

    prompt = _load_snapshot(gen.prompt_json)
    return {
        "project_id": project_id,
        "segment_no": segment_no,
        "chapter_range": gen.chapter_range,
        "prompt": prompt,
        "authority": _load_snapshot(gen.authority_json),
        "prompt_sha256": (prompt or {}).get("sha256"),
        "note": None if prompt else "该段生成于快照列落地前，没有提示词快照",
    }
