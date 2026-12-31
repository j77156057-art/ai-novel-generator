"""项目 + 知识图谱路由：建项目 → 分步更新 → 建图谱 → 查询角色/坑 → 生成前提醒 → 导出txt。"""

import json
import logging
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, load_only

from app import preflight as preflight_service
from app.db import get_db
from app.exporting import (
    CHAPTER_RE,
    MSG_BLOCK_PREFIX,
    MSG_NO_BODY,
    MSG_PROJECT_MISSING,
    build_body,
    content_disposition,
    export_headers,
    load_generations,
    non_empty,
    plain_txt,
    render_epub,
    render_markdown,
    render_txt,
    resolve_ai_label,
)
from app.generation.engine import _style_info
from app.kg.build import build_graph
from app.kg.queries import get_character, get_graph, get_reminders
from app.models import (
    AuthorRun,
    DistillRun,
    Generation,
    NovelChunk,
    OutlineRun,
    Project,
    RawNovel,
    StyleDistill,
    StyleCharacterProfile,
    StyleNarrativeLens,
    StylePlotStructure,
    StyleRuleCard,
    StyleSceneType,
    StyleVoiceCard,
)
from app.schemas import (
    ProjectCreate,
    ProjectOut,
    ProjectPatch,
    ProjectSummaryOut,
    StrictRequest,
)
from app.style.jobs import (
    create_distill_run,
    distill_run_to_dict,
    find_active_run,
    run_distill_job,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _reject_legacy_write(action: str) -> None:
    """Phase 3：旧引擎冻结时拒绝新的旧产物写入口（历史读取不受影响）。"""
    try:
        from app.config import settings

        frozen = bool(getattr(settings, "legacy_engine_frozen", False))
    except Exception:  # noqa: BLE001 —— 配置不可读时按未冻结
        frozen = False
    if frozen:
        raise HTTPException(
            status_code=409,
            detail=(f"旧蒸馏引擎已冻结（{action}）：历史档案仍可读；"
                    "新项目请用「参考书分析」（corpus_pipeline）再生成。"),
        )


def _legacy_engine_guard() -> None:
    """FastAPI 依赖版本：旧引擎写入口统一 409（Phase 3 冻结）。"""
    _reject_legacy_write("旧引擎写入口")


class DistillStartRequest(StrictRequest):
    """`POST /api/projects/{id}/distill` 的请求体。

    继承 `StrictRequest`（未知字段 422）：拼错 `tier` 写成 `tiers` 会被立刻拒掉，
    而不是静默按默认档位跑一整套 40 分钟的提炼——那是最贵的一种「静默无效」。
    """

    #: 档位 key（full/balanced/fast）。不给则沿用项目上已存的 `narrative_tier`，
    #: 那也没有则用默认完整档。
    tier: str | None = None
    #: True = 同档位也强制重算（忽略指纹缓存）。
    force: bool = False
    #: 产物种类：narrative=旧叙事档案（默认）；narrative_lens=并行镜头档案。
    #: 两者共用 DistillRun / 进度 / 回执，但写不同字段、互不覆盖。
    kind: str = "narrative"


class StyleDistillApplyRequest(StrictRequest):

    """`POST /api/projects/{id}/style-distills/apply` 的请求体。

    把文风档案库里某条已提炼档案**应用到本项目**。继承 `StrictRequest`：拼错字段名会被
    立刻 422，而不是静默当成「空 body」把 distill_id 当 0 去查。
    """

    #: 要应用的蒸馏库条目 id（来自 `GET /api/projects/style-distills` 列表）。
    distill_id: int


class StyleEngineRunRequest(StrictRequest):
    """`POST /api/projects/{id}/style-engine/run` 的请求体。

    2026-12-30 切默认（Phase 2）：参考书分析不再有「提炼档位」，只剩
    「对哪本书跑 / 是否强制重跑」。`novel_id` 不传 = 项目引用的全部参考书。
    """

    #: 只跑某一本（必须已在项目 reference_novel_ids 里）；不传 = 全部。
    novel_id: int | None = None
    #: True = 忽略指纹缓存强制重跑（已 done 的书默认跳过）。
    force: bool = False


class CharacterDeepRequest(StrictRequest):
    """`POST /api/projects/{id}/character-profiles/deep` 的请求体。

    深度画像按需触发（全量出场 map-reduce，15–60 分钟），不在 pipeline 内跑；
    用户/agent 可指定角色与人数，控制成本。
    """

    #: 要深度画像的角色名（必须来自该书声纹卡）；不传 = 主角/女主优先取前 N。
    characters: list[str] | None = None
    #: 最多做几个角色（1–6）。
    max_characters: int = 3
    #: 每角色最多几个 map 组（1–16），组数越大覆盖越多、成本越高。
    max_groups: int = 8
    #: 目标书；不传 = 项目引用的第一本。
    novel_id: int | None = None
    #: True = 忽略已有任务/已完成产物，强制重跑。
    force: bool = False


class CharacterMapRequest(StrictRequest):
    """`PUT /api/projects/{id}/character-map` 的请求体。

    项目人物 → 参考书角色的手动映射：不同名时声纹卡/人物档案默认不注入，
    映射后按参考角色的写法借「怎么说话、会怎么做」，但不把参考书人名带进正文。
    """

    mapping: dict[str, str] = {}


class PlanExtensionRequest(StrictRequest):
    """`POST /api/projects/{id}/plan-extension` 的请求体。"""

    #: 追加几个剧情点（服务端会再夹到 [1, MAX_EXTEND_COUNT]）。
    count: int = 1


class FullOutlineRequest(StrictRequest):
    """`POST /api/projects/{id}/outline/full` 的请求体。"""

    #: 计划章节数；空 = 按 target_length / generation_length 推算。
    chapters: int | None = None
    #: 已有大纲时是否覆盖（默认 False，不静默冲掉作者已确认的规划）。
    force: bool = False
    #: 保留现有章纲，只补后面的章（长篇扩写模式）。
    keep_existing: bool = False
    #: 状态先行分块生成（先规划每章 states，再写 summary，逐块硬校验）。
    state_first: bool = True
    #: 每块章数；默认 10，与 10 章审计块对齐。
    block_size: int = 10
    #: 单块最多重写次数；0 = 不重写。
    max_retries: int = 1
    #: 本段创作要求（卷目标、白名单、节奏要求等）。
    guidance: str | None = None
    #: 本段禁写词（后期元素提前出现时会被校验拦下）。
    forbidden_terms: list[str] | None = None
    #: 区间重生成：只替换 [replace_start, replace_end]，前后章逐字保留。
    replace_start: int | None = None
    replace_end: int | None = None
    #: 每 10 章块的质量目标（如 {"power": 2}）；空 = 用平台默认值。
    quality_targets: dict[str, int] | None = None


class ArtifactReworkRequest(StrictRequest):
    """`POST /api/projects/{id}/artifacts/rework` 的请求体。"""

    #: 指定数据包；空 = 取该项目最新一版。
    artifact_id: int | None = None


class AuthorRunRequest(StrictRequest):
    """`POST /api/projects/{id}/author/run` 的请求体。"""

    #: 章标签（如「第3章」）；空 = 按「下一章」推导（短篇为段模式）。
    chapter_range: str | None = None
    #: 单章字数预算；空 = 项目默认 generation_length。
    max_chars: int | None = None
    #: 大纲类失败是否自动重规划（默认开）。
    auto_rework: bool = True
    #: 自动重规划轮数上限（默认 1）。
    max_rework_rounds: int = 1


@router.post("/{project_id}/plan-extension")
def extend_project_plan(
    project_id: int,
    body: PlanExtensionRequest,
    db: Session = Depends(get_db),
) -> dict:
    """扩展规划：在保存权威允许的范围内追加剧情点并冻结新段契约。

    与 agent 的 `extend_plan` 动作共用同一个服务函数（`plan_extension.extend_plan`）；
    规划没写完 / 没有保存权威 / 章号模式 / 模型不合格时返回可读的 400，不静默追加。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    from app.agents.plan_extension import extend_plan
    from app.llm.registry import get_provider_registry

    provider = get_provider_registry().get("assistant")
    result = extend_plan(db, proj, provider, count=body.count)
    if result.get("status") != "extended":
        raise HTTPException(
            status_code=400,
            detail=str(result.get("message") or "扩展规划失败"),
        )
    return result


@router.post("/{project_id}/outline/full")
def generate_full_outline_endpoint(
    project_id: int,
    body: FullOutlineRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """大纲 Agent：一次性生成全书大纲 / 人物 / 事件 / 时间线（异步任务）。

    模型调用是分钟级长任务，这里只登记 `OutlineRun` 并立刻返回 job_id；
    前端轮询 `GET .../outline/jobs/{job_id}` 看进度与结果。

    已有大纲且未 `force`/`keep_existing` → 直接 `skipped`，不建任务、不浪费额度。
    """
    from app.agents.outline_jobs import (
        create_outline_run,
        run_outline_job,
    )

    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    outline = proj.outline if isinstance(proj.outline, list) else []
    range_mode = body.replace_start is not None or body.replace_end is not None
    if range_mode:
        if body.replace_start is None or body.replace_end is None:
            raise HTTPException(
                status_code=400,
                detail="replace_start 和 replace_end 必须同时提供",
            )
        if body.replace_start < 1 or body.replace_end < body.replace_start:
            raise HTTPException(status_code=400, detail="区间无效")
        if not body.state_first:
            raise HTTPException(
                status_code=400,
                detail="区间重生成需要 state_first=true",
            )
        if not outline:
            raise HTTPException(status_code=400, detail="项目还没有大纲")
        if body.replace_end > len(outline):
            raise HTTPException(
                status_code=400,
                detail=f"区间超出当前章数 {len(outline)}",
            )
    if (
        outline
        and not body.force
        and not body.keep_existing
        and not range_mode
    ):
        return {"status": "skipped", "chapters": len(outline)}

    run = create_outline_run(db, project_id, body.chapters, body.force)
    background_tasks.add_task(
        run_outline_job, run.id, project_id, body.chapters, body.force,
        body.keep_existing, body.state_first, body.block_size,
        body.max_retries, body.guidance, body.forbidden_terms,
        body.replace_start, body.replace_end, body.quality_targets,
    )
    return {"status": "pending", "job_id": run.id}


@router.get("/{project_id}/outline/jobs/{job_id}")
def get_outline_job(
    project_id: int,
    job_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """轮询全量大纲任务的状态与结果。"""
    from app.agents.outline_jobs import outline_run_to_dict

    run = db.get(OutlineRun, job_id)
    if run is None or run.project_id != project_id or (run.stage or "").startswith("story_plan:"):
        raise HTTPException(status_code=404, detail="任务不存在")
    return outline_run_to_dict(run)


@router.get("/{project_id}/story-plan")
def get_story_plan(
    project_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """全书剧情计划：预算 / 弧线 / 单元 / 账本，只读。

    章纲页用它展示「1000 章被拆成多少弧、当前写到哪」，也方便人工核对
    模型有没有把全书剧情压缩成一小段反复拖。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    bible = proj.plot_bible if isinstance(proj.plot_bible, dict) else {}
    plan = (
        bible.get("story_plan")
        if isinstance(bible.get("story_plan"), dict) else None
    )
    budget = (
        bible.get("story_budget")
        if isinstance(bible.get("story_budget"), dict) else None
    )
    agent = (
        bible.get("outline_agent")
        if isinstance(bible.get("outline_agent"), dict) else {}
    )
    return {
        "budget": budget,
        "plan": plan,
        "outline_chapters": len(proj.outline or []),
        "plot_state": agent.get("plot_state"),
    }


@router.post("/{project_id}/author/run")
def run_author_endpoint(
    project_id: int,
    body: AuthorRunRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """作者 Agent：大纲 → 写手 → 助理终审（异步任务）。

    编排是分钟级长任务（写手一章实测 20 分钟），这里只登记 `AuthorRun`
    并立刻返回 job_id；前端轮询 `GET .../author/jobs/{job_id}`。

    与 `/generate` 的区别：那条只跑写手，这条会先确保章纲存在、写完后
    再由助理终审，并把三段结论一起回传。
    """
    from app.agents.author_jobs import create_author_run, run_author_job

    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    run = create_author_run(db, project_id, body.chapter_range, body.max_chars)
    background_tasks.add_task(
        run_author_job,
        run.id,
        project_id,
        body.chapter_range,
        body.max_chars,
        body.auto_rework,
        body.max_rework_rounds,
    )
    return {"status": "pending", "job_id": run.id}


@router.get("/{project_id}/author/jobs/{job_id}")
def get_author_job(
    project_id: int,
    job_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """轮询作者编排任务的状态与结果。"""
    from app.agents.author_jobs import author_run_to_dict

    run = db.get(AuthorRun, job_id)
    if run is None or run.project_id != project_id:
        raise HTTPException(status_code=404, detail="任务不存在")
    return author_run_to_dict(run)


@router.get("/{project_id}/assistant-reviews")
def list_assistant_reviews(
    project_id: int,
    limit: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict:
    """助理终审历史（最新在前）。

    回答「这章为什么被判 fail、要返修哪里」：每行带问题清单与返修建议，
    与 `generations` 通过 `generation_id` 关联。
    """
    from app.models import AssistantReview

    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    rows = db.scalars(
        select(AssistantReview)
        .where(AssistantReview.project_id == project_id)
        .order_by(AssistantReview.id.desc())
        .limit(limit)
    ).all()

    def _load(raw: str | None):
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None

    return {
        "items": [
            {
                "id": row.id,
                "generation_id": row.generation_id,
                "segment_no": row.segment_no,
                "chapter_range": row.chapter_range,
                "verdict": row.verdict,
                "score": row.score,
                "issues": _load(row.issues_json) or [],
                "rework": _load(row.rework_json),
                "round_no": row.round_no,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    }


@router.post("/{project_id}/artifacts/rework",
             dependencies=[Depends(_legacy_engine_guard)])
def rework_distill_artifact(
    project_id: int,
    body: ArtifactReworkRequest,
    db: Session = Depends(get_db),
) -> dict:
    """按审核回执里的维度问题，对蒸馏数据包做定向重蒸 + 重新审核。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    from app.agents.artifact_review import execute_artifact_rework
    from app.models import DistillArtifact
    from app.style.narrative import resolve_distill_provider

    artifact = None
    if body.artifact_id is not None:
        artifact = db.get(DistillArtifact, body.artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="数据包不存在")
        if artifact.project_id != project_id:
            raise HTTPException(status_code=400, detail="数据包不属于这个项目")

    result = execute_artifact_rework(
        db, proj, resolve_distill_provider(), artifact=artifact)
    if result.get("status") == "failed":
        raise HTTPException(
            status_code=400, detail=result.get("rerun", {}).get("reason") or "返修失败")
    return result


@router.post("", response_model=ProjectOut)
def create_project(body: ProjectCreate, db: Session = Depends(get_db)) -> Project:
    if body.work_type not in ("serial", "short"):
        raise HTTPException(
            status_code=400,
            detail="作品形态只能是「连载」或「短篇」",
        )
    _validate_story_authority({"story_authority": body.story_authority})
    proj = Project(
        title=body.title,
        target_length=body.target_length,
        mode=body.mode,
        style_dims=body.style_dims,
        outline=body.outline,
        status="created",
        genre=body.genre,
        style=body.style,
        premise=body.premise,
        reference_novel_ids=body.reference_novel_ids,
        generation_length=body.generation_length,
        work_type=body.work_type,
        story_authority=body.story_authority or "generated_branch",
        reference_cutoffs=body.reference_cutoffs,
    )
    db.add(proj)
    db.commit()
    db.refresh(proj)
    return proj


@router.get("", response_model=list[ProjectSummaryOut])
def list_projects(db: Session = Depends(get_db)) -> list[Project]:
    """列出全部项目（服务端为单一事实来源；前端不再依赖 localStorage 缓存）。

    只返回书卡/导航需要的小字段：``plot_bible`` / ``outline`` /
    ``style_narrative`` 等重字段会随项目数线性膨胀（50 项目 ≈ 89MB），
    列表带它们会把首屏拖到几十秒。需要完整资料请走 ``GET /{project_id}``。
    """
    # 只加载列表字段：plot_bible / outline / style_narrative 单条就能有几十万
    # 字符，全选出来再被响应模型丢掉，等于每次进书架都把 89MB JSON 读进内存。
    projects = list(
        db.scalars(
            select(Project)
            .options(load_only(
                Project.id,
                Project.title,
                Project.target_length,
                Project.mode,
                Project.status,
                Project.created_at,
                Project.genre,
                Project.style,
                Project.premise,
                Project.reference_novel_ids,
                Project.generation_length,
                Project.work_type,
                Project.continuation_novel_id,
                Project.narrative_tier,
            ))
            .order_by(Project.id.desc())
        ).all()
    )
    # 段数一次聚合算完：原来按项目逐条 count 是 N+1，项目多时列表要等好几秒。
    counts = dict(
        db.execute(
            select(Generation.project_id, func.count(Generation.id))
            .group_by(Generation.project_id)
        ).all()
    )
    for p in projects:
        p.segment_count = counts.get(p.id, 0)
    return projects


@router.get("/narrative-tiers")
def narrative_tiers() -> dict:
    """列出全部提炼档位（前端选档用）。

    静态元数据，不碰 DB。

    **必须声明在 `/{project_id}` 之前**：FastAPI 按声明顺序匹配路由，
    `project_id: int` 会把 "narrative-tiers" 拒成 422，静态段就永远匹配不到。
    """
    from app.style.narrative import DEFAULT_TIER, list_tiers

    return {"default": DEFAULT_TIER, "tiers": list_tiers()}


# ====================================================================
# 文风维度自发现（2026-12-07）
# ====================================================================
#
# 用户口径：「不可能我这边一天天加维度进去，应该升级成平台能自己把控」。
# 这组端点就是那个「自己把控」的入口：
#   POST /dimension-candidates/discover  从语料自由发现候选维度
#   POST /dimension-candidates/{id}/verify  双对比验证
#   POST /dimension-candidates/{id}/adopt   采纳（进蒸馏维度）
#   POST /dimension-candidates/{id}/reject  人工拒绝
#   GET  /dimension-candidates            列出候选
#
# 全部声明在 `/{project_id}` 之前，理由同上（静态段优先匹配）。


class DimensionDiscoverRequest(StrictRequest):
    project_id: int
    #: 最多读多少章语料做发现（默认 20，够看出模式又不至于太贵）。
    max_chapters: int = 20


class RuleInductionRequest(BaseModel):
    """P2 规则归纳请求：默认用项目第一本参考书。"""

    novel_id: int | None = None
    max_pairs: int | None = None
    #: 默认后台跑；同步只留给脚本/调试（长书会超时）。
    background: bool = True


@router.post("/{project_id}/rule-induction")
def run_project_rule_induction(
    project_id: int,
    body: RuleInductionRequest,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """对项目参考书跑一次规则归纳（读者打分 → 正负例 → 归纳 → 留出验证）。

    默认后台任务：立即返回 `{status:"queued"}`，前端轮询
    `GET /{project_id}/rule-induction/status`。`background=false` 保留同步行为。
    对数按书长自动缩放（短书 5、长书 9–20），单次上限 120 条。
    """
    from app.llm.provider import LocalFallbackLLMProvider, get_llm_provider
    from app.style.rule_induction import (
        induction_scale,
        run_induction,
        save_induction_state,
    )
    from app.style.story_map import load_story_map

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    novel_id = body.novel_id
    if novel_id is None:
        ids = list(project.reference_novel_ids or [])
        novel_id = ids[0] if ids else None
    if not novel_id:
        raise HTTPException(status_code=422, detail="项目没有参考语料，无法归纳规则")
    provider = get_llm_provider()
    if isinstance(provider, LocalFallbackLLMProvider):
        raise HTTPException(status_code=503, detail="没有可用的 LLM 渠道，无法归纳")
    if body.background:
        from app.ingestion.queue import queue_rule_induction

        queue_rule_induction(
            background, project_id, int(novel_id), body.max_pairs,
        )
        return {
            "status": "queued",
            "novel_id": int(novel_id),
            "max_pairs": body.max_pairs,
        }

    chapters = len(
        (load_story_map(db, int(novel_id)) or {}).get("chapters") or []
    )
    n, default_pairs = induction_scale(chapters)
    pairs = max(1, min(int(body.max_pairs or default_pairs), 20))
    n = max(6, n if body.max_pairs is None else pairs + 1, pairs + 1)
    save_induction_state(
        db, int(novel_id),
        status="running",
        project_id=project_id,
        chapters=chapters,
        max_pairs=pairs,
        n_high=n,
        started_at=datetime.now(timezone.utc).isoformat(),
        finished_at=None,
        error=None,
        result=None,
    )
    try:
        result = run_induction(
            db, project, int(novel_id), provider,
            max_pairs=pairs, n_high=n, n_low=n,
        )
    except ValueError as exc:
        save_induction_state(
            db, int(novel_id),
            status="failed",
            error=str(exc),
            finished_at=datetime.now(timezone.utc).isoformat(),
        )
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    save_induction_state(
        db, int(novel_id),
        status="done",
        finished_at=datetime.now(timezone.utc).isoformat(),
        result={
            key: result.get(key)
            for key in (
                "rules", "passed", "precision", "written",
                "pairs", "scene_types", "focus_dims",
            )
        },
    )
    return {**result, "status": "done"}


@router.get("/{project_id}/rule-induction/status")
def get_project_rule_induction_status(
    project_id: int,
    novel_id: int | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """查规则归纳后台任务状态（done/failed/running/not_started）。"""
    from app.style.rule_induction import induction_status

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    ids = [int(novel_id)] if novel_id else [
        int(value) for value in (project.reference_novel_ids or [])
        if str(value).strip().isdigit()
    ]
    return {
        "novels": [
            {"novel_id": nid, "status": induction_status(db, nid)}
            for nid in ids
        ]
    }


class VoiceCardRequest(BaseModel):
    """人物声纹卡建卡请求：默认给项目所有参考书建卡。"""

    novel_id: int | None = None
    force: bool = False


@router.post("/{project_id}/voice-cards")
def build_project_voice_cards(
    project_id: int,
    body: VoiceCardRequest,
    db: Session = Depends(get_db),
) -> dict:
    """从参考书抽人物声纹卡（确定性抽台词 + LLM 标属性/写习惯）。

    同步接口：一本 200 万字的书约几十秒；建好后生成时只读不扫全本。
    """
    from app.llm.provider import LocalFallbackLLMProvider, get_llm_provider
    from app.style.voice_cards import build_voice_cards_for_project

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    provider = get_llm_provider()
    if isinstance(provider, LocalFallbackLLMProvider):
        provider = None
    try:
        return build_voice_cards_for_project(
            db, project, novel_id=body.novel_id, force=bool(body.force),
            provider=provider,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{project_id}/voice-cards")
def list_project_voice_cards(
    project_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """列出项目参考书已建好的声纹卡（调试/前端展示用）。"""
    from app.style.voice_cards import list_voice_cards

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return {"cards": list_voice_cards(db, project)}


class SceneTypeRequest(BaseModel):
    """场景类型发现请求：默认用项目第一本参考书。"""

    novel_id: int | None = None
    force: bool = False


@router.post("/{project_id}/scene-types/discover")
def discover_project_scene_types(
    project_id: int,
    body: SceneTypeRequest,
    db: Session = Depends(get_db),
) -> dict:
    """让模型读参考书的故事底图，归纳这本书自己的场景类型。

    同步接口：一次 LLM 调用 + BM25 覆盖率验证；结果写 `style_scene_types`。
    """
    from app.llm.provider import LocalFallbackLLMProvider, get_llm_provider
    from app.style.scene_types import ensure_scene_types

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    novel_id = body.novel_id
    if novel_id is None:
        ids = list(project.reference_novel_ids or [])
        novel_id = ids[0] if ids else None
    if not novel_id:
        raise HTTPException(status_code=422, detail="项目没有参考语料，无法发现场景类型")
    provider = get_llm_provider()
    if isinstance(provider, LocalFallbackLLMProvider):
        raise HTTPException(status_code=503, detail="没有可用的 LLM 渠道，无法发现")
    types = ensure_scene_types(
        db, int(novel_id), provider, force=bool(body.force),
    )
    return {
        "novel_id": int(novel_id),
        "types": [
            {
                "name": item.name,
                "definition": item.definition,
                "cues": item.cues or [],
                "examples": item.examples or [],
                "source": item.source or {},
            }
            for item in types
        ],
    }


@router.post("/{project_id}/scene-types/prune")
def prune_project_scene_types(
    project_id: int,
    novel_id: int | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """按生成端 hit/miss 反馈淘汰低频场景类型（status→weak，不删数据）。

    没有使用反馈、或类型没有 active 卡时不动；0 卡的洞走定向补卡。
    """
    from app.style.scene_types import prune_scene_types_by_usage

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    ids = [int(novel_id)] if novel_id else [
        int(value) for value in (project.reference_novel_ids or [])
        if str(value).strip().isdigit()
    ]
    return {
        "novels": [
            {"novel_id": nid, "retired": prune_scene_types_by_usage(db, nid)}
            for nid in ids
        ]
    }


@router.get("/{project_id}/scene-types")
def list_project_scene_types(
    project_id: int,
    novel_id: int | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """列出项目参考书已发现的场景类型。"""
    from app.style.scene_types import load_scene_types

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    ids = [int(novel_id)] if novel_id else [
        int(value) for value in (project.reference_novel_ids or [])
        if str(value).strip().isdigit()
    ]
    out = []
    for nid in ids:
        for item in load_scene_types(db, nid):
            out.append({
                "novel_id": nid,
                "name": item.name,
                "definition": item.definition,
                "cues": item.cues or [],
                "examples": item.examples or [],
                "source": item.source or {},
            })
    return {"types": out}


@router.get("/dimension-candidates")
def list_dimension_candidates(
    status: str | None = None,
    limit: int = 100,
    db: Session = Depends(get_db),
) -> dict:
    """列出平台自动发现的维度候选。"""
    from app.style.dimension_discovery import candidate_to_dict, list_candidates

    rows = list_candidates(db, status=status, limit=limit)
    return {"candidates": [candidate_to_dict(r) for r in rows]}


@router.post("/dimension-candidates/discover")
def discover_dimension_candidates(
    body: DimensionDiscoverRequest,
    db: Session = Depends(get_db),
) -> dict:
    """从项目参考语料自由发现候选维度（同步，读少量章节）。

    发现是「读几章 → 提候选」，不是全量蒸馏，所以同步返回即可。
    产出落 `style_dimension_candidates`，状态 `candidate`（或相似度闸直接
    `rejected`）。
    """
    from app.style.dimension_discovery import DimensionDiscoveryError, run_discovery

    try:
        return run_discovery(
            db, body.project_id,
            max_chapters=body.max_chapters, max_novels=3,
        )
    except DimensionDiscoveryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/dimension-candidates/{candidate_id}/verify")
def verify_dimension_candidate(
    candidate_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """双对比验证一个候选维度（Rubrics on Trial 的核心思想）。

    局部对：违反它 vs 满足它，看能否区分；
    替代对：换一种同样正确的写法，看它是否仍必要。
    两对都通过才标 `verified`。
    """
    from app.style.dimension_discovery import DimensionDiscoveryError, run_verification

    try:
        return run_verification(db, candidate_id)
    except DimensionDiscoveryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/dimension-candidates/{candidate_id}/adopt")
def adopt_dimension_candidate(
    candidate_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """采纳一个已验证的候选维度（进蒸馏维度）。"""
    from app.style.dimension_discovery import DimensionDiscoveryError, decide_candidate

    try:
        return decide_candidate(db, candidate_id, "adopt")
    except DimensionDiscoveryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/dimension-candidates/{candidate_id}/reject")
def reject_dimension_candidate(
    candidate_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """人工拒绝一个候选维度（留痕，不删）。"""
    from app.style.dimension_discovery import DimensionDiscoveryError, decide_candidate

    try:
        return decide_candidate(db, candidate_id, "reject")
    except DimensionDiscoveryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


# ====================================================================
# 参考书分析（新蒸馏引擎，Phase 2 默认路径）
# ====================================================================


@router.get("/{project_id}/style-engine/status")
def style_engine_status(
    project_id: int,
    db: Session = Depends(get_db),
) -> dict:
    """项目参考书的新引擎分析状态：每本书的 pipeline 状态 / 卡数 / 场景类型。

    2026-12-30 切默认（Phase 2）：生成依赖 `corpus_pipeline` 产物；前端据此显示
    「分析中 / 已就绪 / 需重试」，不再暴露旧叙事蒸馏的「提炼档位」。
    """
    from app.style.corpus_pipeline import corpus_engine_ready, pipeline_status
    from app.style.rule_cards import BOOK_CARD_PROJECT_ID
    from app.config import settings

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    ids: list[int] = []
    for raw in (project.reference_novel_ids or []):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    cards = db.query(StyleRuleCard).filter(
        StyleRuleCard.project_id == BOOK_CARD_PROJECT_ID).all()
    novels = []
    for nid in ids:
        novel = db.get(RawNovel, nid)
        if novel is None:
            continue
        state = pipeline_status(db, nid)
        book_cards = [
            c for c in cards
            if isinstance(c.source, dict)
            and int(c.source.get("novel_id") or 0) == nid
        ]
        chapters = db.query(func.max(NovelChunk.chapter_no)).filter(
            NovelChunk.novel_id == nid).scalar() or 0
        scenes = db.query(func.count(StyleSceneType.id)).filter(
            StyleSceneType.novel_id == nid,
            StyleSceneType.status == "active",
        ).scalar() or 0
        voices = db.query(func.count(StyleVoiceCard.id)).filter(
            StyleVoiceCard.novel_id == nid,
            StyleVoiceCard.status == "active",
        ).scalar() or 0
        voice_names = [
            str(row.name).strip()
            for row in db.query(StyleVoiceCard).filter(
                StyleVoiceCard.novel_id == nid,
                StyleVoiceCard.status == "active",
            ).order_by(StyleVoiceCard.id).all()
            if str(row.name or "").strip()
        ]
        profiles = db.query(func.count(StyleCharacterProfile.id)).filter(
            StyleCharacterProfile.novel_id == nid,
            StyleCharacterProfile.status == "active",
        ).scalar() or 0
        profile_names = [
            str(row.name).strip()
            for row in db.query(StyleCharacterProfile).filter(
                StyleCharacterProfile.novel_id == nid,
                StyleCharacterProfile.status == "active",
            ).order_by(StyleCharacterProfile.id).all()
            if str(row.name or "").strip()
        ]
        deep_profiles = db.query(func.count(StyleCharacterProfile.id)).filter(
            StyleCharacterProfile.novel_id == nid,
            StyleCharacterProfile.status == "active",
            StyleCharacterProfile.depth == "deep",
        ).scalar() or 0
        lens_row = db.query(StyleNarrativeLens).filter(
            StyleNarrativeLens.novel_id == nid,
            StyleNarrativeLens.status == "active",
        ).first()
        lens_payload = (lens_row.payload if lens_row is not None
                        and isinstance(lens_row.payload, dict) else {})
        lenses = sum(
            1 for item in (lens_payload.get("lenses") or [])
            if isinstance(item, dict) and item.get("status", "active") == "active"
        )
        structure_row = db.query(StylePlotStructure).filter(
            StylePlotStructure.novel_id == nid,
            StylePlotStructure.status == "active",
        ).first()
        structure_payload = (structure_row.payload if structure_row is not None
                             and isinstance(structure_row.payload, dict) else {})
        structure_cards = len(structure_payload.get("cards") or [])
        structure_stats = len(structure_payload.get("stats") or [])
        novels.append({
            "novel_id": nid,
            "title": novel.title,
            "chapters": int(chapters),
            "status": state.get("status"),
            "error": state.get("error"),
            "cards": len(book_cards),
            "cards_active": sum(1 for c in book_cards if c.status == "active"),
            "scene_types": int(scenes),
            "voice_cards": int(voices),
            "voice_card_names": voice_names,
            "character_profiles": int(profiles),
            "character_profiles_deep": int(deep_profiles),
            "profile_names": profile_names,
            "narrative_lenses": int(lenses),
            "plot_structure_cards": int(structure_cards),
            "plot_structure_stats": int(structure_stats),
            "usage": state.get("usage"),
            "finished_at": state.get("finished_at"),
        })
    return {
        "project_id": project.id,
        "novel_ids": ids,
        "engine_ready": corpus_engine_ready(db, project),
        "legacy_frozen": bool(getattr(settings, "legacy_engine_frozen", False)),
        "character_map": (
            dict(project.character_map)
            if isinstance(project.character_map, dict) else {}
        ),
        "novels": novels,
    }


@router.post("/{project_id}/style-engine/run")
def style_engine_run(
    project_id: int,
    body: StyleEngineRunRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """触发（或重新触发）参考书的新引擎分析：入队 `corpus_pipeline`，立即返回。

    不传 `novel_id` 就对项目引用的全部参考书入队；`force=False` 时已 done 的书
    会在后台按指纹跳过（不重复烧模型）。
    """
    from app.ingestion.queue import queue_corpus_pipeline

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    ids: list[int] = []
    for raw in (project.reference_novel_ids or []):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if body.novel_id is not None:
        if int(body.novel_id) not in ids:
            raise HTTPException(
                status_code=400,
                detail="这本书不在项目的参考语料里，请先在项目设置里加进去",
            )
        ids = [int(body.novel_id)]
    if not ids:
        raise HTTPException(
            status_code=400, detail="项目还没选参考语料，先去「语料库」选一本")
    for nid in ids:
        queue_corpus_pipeline(background_tasks, nid, {"force": bool(body.force)})
    return {"status": "queued", "novel_ids": ids, "force": bool(body.force)}


# ====================================================================
# 文风蒸馏后台任务（进度条的三条端点）
# ====================================================================
#
# 为什么整块声明在 `/{project_id}` 之前：FastAPI 按**声明顺序**匹配路由。
# `narrative-tiers` 是踩过的实例（被 `project_id: int` 拒成 422），这三条的
# 路径里虽然带 `{project_id}`，但 `/{project_id}` 是**静态一截**的 GET，
# 一旦将来有人在它前面/后面改了路径参数类型，遮蔽关系就会变。统一把带
# 静态子段的路由压在裸 `/{project_id}` 之前，是最省心的排法。
#
# 为什么蒸馏必须有后台任务：833 章语料跑完整档实测 42 分钟，HTTP 请求挂不住。
# 这里只登记 `DistillRun` 并立刻返回 job_id，真正的蒸馏由 BackgroundTasks
# 在线程池里跑（见 app/style/jobs.py）。


@router.post("/{project_id}/distill",
             dependencies=[Depends(_legacy_engine_guard)])
def start_distill(
    project_id: int,
    body: DistillStartRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """提交一次文风提炼：**立即返回** job_id，提炼在后台跑。

    前端拿 job_id 轮询 `GET .../distill/jobs/{job_id}` 看进度。这样即便用户
    关掉页面、刷新、切到别的步骤，提炼也不中断、进度也不丢。

    并发防重：项目上已有 pending/running 任务且不 force 时，直接复用那条
    （返回它的 job_id，`reused: True`），不重复烧一遍 LLM。**不分档位**——
    两个后台线程共写同一 `project.style_narrative` 会互相覆盖（后完成的
    盖掉先完成的，可能旧档盖新档）且争抢 SQLite 写锁；想换档位重算，
    等当前任务终态后再提交（或对旧任务无感知时直接重提，force 另算）。

    缓存命中预测：不 force 时若本次会直接复用「项目已存档案」或「文风档案库」，
    返回 `from_cache: True` 与 `cache_source`（"project" / "library"）。
    前端据此如实提示「秒级复用、未重新调用模型」，避免「一秒提炼完却没解释」。
    预测时算出的 `content_hash` 会传给后台任务，同一条链路不重复全量加语料。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    kind = (body.kind or "narrative").strip()
    if kind not in ("narrative", "narrative_lens"):
        raise HTTPException(
            status_code=400,
            detail="kind 只能是 narrative 或 narrative_lens",
        )

    from app.style.narrative import resolve_tier, tier_with_sampling

    # 档位优先级：本次显式传的 > 项目已存的偏好 > 默认完整档。
    # 非法档位在这里就 400 —— 不让它变成一个跑 40 分钟才失败的后台任务。
    try:
        cfg = resolve_tier(body.tier or getattr(proj, "narrative_tier", None))
        # 采样章数覆盖（助理在对话里改的 200 章 / 全本）必须叠在这里，
        # 否则缓存预测会按旧采样算指纹，误报「命中缓存」。
        cfg = tier_with_sampling(cfg, getattr(proj, "narrative_sample_chapters", None))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 选档是旧叙事蒸馏的项目级偏好：存下来，之后不带 tier 的调用也按它来。
    # 镜头蒸馏不写这个偏好，避免「跑一次镜头把旧蒸馏档位改了」。
    if kind == "narrative" and proj.narrative_tier != cfg.key:
        proj.narrative_tier = cfg.key
        db.commit()

    # —— 缓存命中预测（不调模型，秒级返回）——
    # 在登记任务之前就判断：本次蒸馏会不会直接复用「项目已存档案」或「蒸馏库」，
    # 把这件事如实回给前端。否则前端只会看到 reused:False → 误以为「已提交后台运行中」，
    # 实际后台 0.3s 就 replay 完缓存，用户感知就是「一秒蒸馏完了却没解释」。
    # 预测里算出的 content_hash 顺手传给后台任务（P2-2）：同一条提交链路
    # 「预测算一次 + 后台再算一次」全量加载语料是重复劳动。
    from_cache = False
    cache_source = None
    content_hash = None
    if not body.force and kind == "narrative":
        ids = [int(i) for i in (proj.reference_novel_ids or [])]
        if ids:
            from app.style.narrative import (
                corpus_content_hash,
                find_style_distill,
                narrative_fingerprint,
            )

            want = narrative_fingerprint(ids, cfg, db)
            cached = proj.style_narrative or {}
            if isinstance(cached, dict) and cached.get("fingerprint") == want:
                from_cache = True
                cache_source = "project"
            else:
                content_hash = corpus_content_hash(ids, db)
                existing = find_style_distill(
                    db, ids, cfg.key, want["tier_signature"], content_hash
                )
                if existing is not None:
                    from_cache = True
                    cache_source = "library"

    if not body.force:
        # 并发防重：项目上已有未终态任务就直接复用它的 job_id（不分档位）。
        # 同档位才复用是旧契约——换档位放行会让两个后台线程共写
        # project.style_narrative 互相覆盖 + 写锁竞争（P2-1 修复）。
        active = find_active_run(db, project_id, kind=kind)
        if active is not None:
            return {
                "job_id": active.id,
                "status": active.status,
                "tier": active.tier,
                "kind": active.kind,
                "reused": True,
                "from_cache": False,
                "cache_source": None,
            }

    run = create_distill_run(db, project_id, cfg.key, kind=kind)
    if kind == "narrative_lens":
        from app.style.lens_jobs import run_lens_distill_job

        background_tasks.add_task(
            run_lens_distill_job, run.id, project_id, cfg.key, body.force
        )
    else:
        background_tasks.add_task(
            run_distill_job, run.id, project_id, cfg.key, body.force, content_hash
        )
    return {
        "job_id": run.id,
        "status": run.status,
        "tier": run.tier,
        "kind": run.kind,
        "reused": False,
        "from_cache": from_cache,
        "cache_source": cache_source,
    }


@router.post("/{project_id}/distill/resume",
             dependencies=[Depends(_legacy_engine_guard)])
def resume_distill(
    project_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """从断点继续一次被中断的提炼（**不自动续跑**，由用户点「继续提炼」触发）。

    与 `POST /{id}/distill` 的差别只有两点：

    1. 明确带 `resume=True` —— 复用 `distill_chunks` 里已完成的片，
       已完成的片不会再调一次 LLM；
    2. `force` 永远是 False —— 续跑的意义就是接着上次，而不是清空重算。

    为什么不做「服务重启后自动续跑」：那等于无人值守地烧 LLM 费用；如果中断
    是确定性的（某片必炸），会变成「重启→续跑→再崩」的循环，且用户毫不知情。
    留痕（failed + interrupted 回执）+ 一键继续，既不丢结果也不失控。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    if not (proj.reference_novel_ids or []):
        raise HTTPException(status_code=400, detail="项目未选参考语料，无法续跑")

    from app.style.narrative import resolve_tier, tier_with_sampling

    try:
        cfg = resolve_tier(getattr(proj, "narrative_tier", None))
        cfg = tier_with_sampling(cfg, getattr(proj, "narrative_sample_chapters", None))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 续跑前先算一份增量摘要（零调用）：前端能立刻看到会复用多少片、重跑多少片。
    incremental = None
    try:
        from app.style.incremental import incremental_summary, plan_incremental

        incremental = incremental_summary(plan_incremental(db, proj))
    except Exception:  # noqa: BLE001 —— 计划失败不影响续跑
        incremental = None

    # 已有未终态任务：直接复用，不重复起线程（同 start_distill 的并发防重口径）。
    active = find_active_run(db, project_id)
    if active is not None:
        return {
            "job_id": active.id,
            "status": active.status,
            "tier": active.tier,
            "reused": True,
            "from_cache": False,
            "cache_source": None,
            "incremental": incremental,
        }

    run = create_distill_run(db, project_id, cfg.key)
    background_tasks.add_task(
        run_distill_job, run.id, project_id, cfg.key, False, None, True
    )
    return {
        "job_id": run.id,
        "status": run.status,
        "tier": run.tier,
        "reused": False,
        "from_cache": False,
        "cache_source": None,
        "incremental": incremental,
    }


@router.get("/{project_id}/distill/plan")
def preview_distill_plan(project_id: int, db: Session = Depends(get_db)) -> dict:
    """预览「继续提炼」的增量口径：复用多少片、待跑多少片、要不要重算 aux。

    只读且**零 LLM 调用**：前端在用户点按钮之前就能把账算给用户看，
    避免「点下去才发现其实一片都不用跑」或反过来。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    if not (proj.reference_novel_ids or []):
        raise HTTPException(status_code=400, detail="项目未选参考语料，无法规划提炼")

    from app.style.narrative import resolve_tier, tier_with_sampling

    try:
        cfg = resolve_tier(getattr(proj, "narrative_tier", None))
        cfg = tier_with_sampling(cfg, getattr(proj, "narrative_sample_chapters", None))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    from app.style.incremental import incremental_summary, plan_incremental

    return {
        "tier": cfg.key,
        "tier_name": cfg.name,
        **incremental_summary(plan_incremental(db, proj)),
    }


@router.get("/{project_id}/lenses")
def get_lens_archive(project_id: int, db: Session = Depends(get_db)) -> dict:
    """读项目的镜头档案（并行产物）；没跑过时返回空结构。

    只读、零模型调用：前端用它渲染 active 镜头、问题/信号、胜率与模式卡。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    payload = proj.narrative_lenses if isinstance(proj.narrative_lenses, dict) else {}
    lenses = [
        {
            key: item.get(key) for key in (
                "id", "name", "status", "meta_level", "question", "signals",
                "source_book", "coverage", "usage", "win_rate",
            )
        }
        for item in (payload.get("lenses") or [])
        if isinstance(item, dict)
    ]
    # 模式卡只回摘要：证据/例句是蒸馏侧留痕，列表页用不上，全量返回会把
    # 响应撑到几十 KB（项目 6 实测 46.8KB）。
    patterns = [
        {
            key: item.get(key) for key in (
                "id", "name", "function", "status", "source_book", "coverage",
            )
        }
        for item in (payload.get("patterns") or [])
        if isinstance(item, dict)
    ]
    return {
        "version": payload.get("version"),
        "built_at": payload.get("built_at"),
        "tier": payload.get("tier"),
        "books": payload.get("books") or [],
        "patterns": patterns,
        "lenses": lenses,
        "active": [
            item for item in lenses if item.get("status") == "active"
        ],
    }


@router.get("/{project_id}/distill/jobs")
def list_distill_jobs(
    project_id: int,
    limit: int = Query(default=5, ge=1, le=50),
    db: Session = Depends(get_db),
) -> dict:
    """列出该项目最近的提炼任务（id 降序），供前端「回到页面续上进度」。

    前端进工作台时拉最近一条：若它还是 pending/running，就接着轮询，
    用户于是看到「刚才那次提炼还在跑、跑到第几片」，而不是一条空白。
    """
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    rows = (
        db.scalars(
            select(DistillRun)
            .where(DistillRun.project_id == project_id)
            .order_by(DistillRun.id.desc())
            .limit(limit)
        )
        .all()
    )
    return {"items": [distill_run_to_dict(r) for r in rows]}


@router.get("/{project_id}/distill/jobs/{job_id}")
def get_distill_job(
    project_id: int, job_id: int, db: Session = Depends(get_db)
) -> dict:
    """单条提炼任务的状态（进度条轮询的就是它）。

    `project_id` 参与校验：job_id 猜错不该看到别的项目在跑什么。
    """
    run = db.get(DistillRun, job_id)
    if run is None or run.project_id != project_id:
        raise HTTPException(status_code=404, detail="提炼任务不存在")
    return distill_run_to_dict(run)


@router.get("/{project_id}/tool-invocations")
def list_project_tool_invocations(
    project_id: int,
    run_id: int | None = None,
    tool_name: str | None = None,
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> dict:
    """项目最近的工具调用记录（子 Agent 执行记录，只读）。

    与助手工具 `list_subagent_runs` 同源：右侧栏刷新后仍能看到历史输出，
    不必依赖前端内存。按项目隔离，可按轮次 / 工具过滤。
    """
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.agents.subagent_history import list_invocations

    return list_invocations(
        db, project_id, run_id=run_id, tool_name=tool_name, limit=limit,
    )


# ====================================================================
# 文风蒸馏库（跨项目复用）
# ====================================================================
#
# 为什么整块声明在 `/{project_id}` 之前：与上面的蒸馏三端点同理由 ——
# FastAPI 按声明顺序匹配，静态子段路由压在裸 `/{project_id}` 之前最省心，
# 不会出现「被 int 路径参数吞掉」的遮蔽。
#
# 复用判据见 app.style.narrative.find_style_distill / _persist_style_distill 的注释：
# 四键 (source_ids_hash, tier, tier_signature, content_hash) + active 态。


def _tier_name(key: str | None) -> str | None:
    """档位 key → 可读名（完整 / 平衡 / 快速），用于文风档案库里「标清楚提炼档位」。

    库行只存 tier key，展示时再解析；解析失败（未知 key）回落原 key，不报错。
    """
    if not key:
        return None
    try:
        from app.style.narrative import resolve_tier

        return resolve_tier(key).name
    except Exception:
        return key


def _sd_summary(row: StyleDistill) -> dict:
    """文风档案库条目 → 列表用的摘要（**不含** style_narrative 全文与 rules）。"""
    return {
        "id": row.id,
        "source_ids": row.source_ids,
        "tier": row.tier,
        # 蒸馏程度的可读名：完整 / 平衡 / 快速。前端直接展示，不必再映射。
        "tier_name": _tier_name(row.tier),
        "tier_signature": row.tier_signature,
        "content_hash": row.content_hash,
        "narrative_version": row.narrative_version,
        "status": row.status,
        "n_chapters": row.n_chapters,
        "rule_count": row.rule_count,
        "rejected": row.rejected,
        "created_by_project_id": row.created_by_project_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "applied_at": row.applied_at.isoformat() if row.applied_at else None,
    }


def _sd_detail(row: StyleDistill) -> dict:
    """文风档案库条目 → 详情（含 style_narrative 全文）。"""
    d = _sd_summary(row)
    d["style_narrative"] = row.style_narrative
    return d


@router.get("/style-distills")
def list_style_distills(
    status: str = Query(default="active", pattern="^(active|archived|all)$"),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict:
    """列出文风档案库里**可复用**的文风档案（默认只给 active）。

    列表**省略** style_narrative 全文与 rules：那份 JSON 有几万字符，列表场景用不到，
    只在 `GET /style-distills/{id}` 详情里返回。前端据此渲染「已有提炼档案」列表 + 应用按钮。
    """
    stmt = select(StyleDistill)
    if status == "active":
        stmt = stmt.where(StyleDistill.status == "active")
    elif status == "archived":
        stmt = stmt.where(StyleDistill.status == "archived")
    rows = db.scalars(
        stmt.order_by(StyleDistill.id.desc()).limit(limit)
    ).all()
    return {"items": [_sd_summary(r) for r in rows]}


@router.get("/style-distills/{distill_id}")
def get_style_distill(distill_id: int, db: Session = Depends(get_db)) -> dict:
    """单条文风档案库条目详情（含 style_narrative 全文）。"""
    row = db.get(StyleDistill, distill_id)
    if row is None:
        raise HTTPException(status_code=404, detail="文风档案库条目不存在")
    return _sd_detail(row)


@router.post("/style-distills/{distill_id}/archive")
def archive_style_distill(distill_id: int, db: Session = Depends(get_db)) -> dict:
    """归档一条文风档案库条目：不再出现在「可复用」列表，但保留供历史查阅。

    归档后同输入再提炼会新建一行（而非悄悄覆盖），保证用户「我想重新提炼」的意图生效。
    """
    row = db.get(StyleDistill, distill_id)
    if row is None:
        raise HTTPException(status_code=404, detail="文风档案库条目不存在")
    if row.status == "archived":
        return _sd_summary(row)  # 幂等：已是 archived 直接返回
    row.status = "archived"
    db.commit()
    return _sd_summary(row)


@router.post("/{project_id}/style-distills/apply", response_model=ProjectOut,
             dependencies=[Depends(_legacy_engine_guard)])
def apply_style_distill(
    project_id: int,
    body: StyleDistillApplyRequest,
    db: Session = Depends(get_db),
) -> Project:
    """把文风档案库里某条已提炼档案**应用到本项目**。

    应用 = 把条目的 style_narrative 复制进 `project.style_narrative`（生成链路用的单槽缓存），
    并把项目的 `narrative_tier` 同步成该条目所用档位，使「指纹」对齐、应用后不会立刻被
    `project_narrative` 当成失效而重写。条目的 `applied_at` 同步刷新（命中复用也算一次使用）。

    这是「提炼一次、多个项目复用」的落点：项目 A 提炼完入库，项目 B 在「文风档案库」里点一下
    应用，立刻拿到 A 的文风档案，省掉 B 自己的 42 分钟 LLM。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    entry = db.get(StyleDistill, body.distill_id)
    if entry is None or entry.status != "active":
        raise HTTPException(status_code=404, detail="文风档案库条目不存在或已归档")

    from app.style.narrative import narrative_fingerprint, resolve_tier

    cfg = resolve_tier(entry.tier)
    ids = [int(i) for i in (proj.reference_novel_ids or [])]
    # 指纹按「本项目当前语料 + 该条目档位」算，确保应用后对本项目保持 sticky，
    # 不会在下次生成时被 project_narrative 判失效而重算。
    fp = narrative_fingerprint(ids, cfg, db) if ids else {
        "source_ids": [], "narrative_version": entry.narrative_version,
        "tier": cfg.key, "tier_signature": entry.tier_signature,
    }
    applied = dict(entry.style_narrative) if isinstance(entry.style_narrative, dict) else {}
    applied["fingerprint"] = fp
    proj.style_narrative = applied
    proj.narrative_tier = cfg.key
    entry.applied_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(proj)
    return proj


# 注意路由顺序：`/{project_id}` 是动态段，会吞掉后面定义的静态路径
# （`/character-templates` 曾被它匹配成 project_id="character-templates" 而 422）。
# 所以所有 `/projects/<静态名>` 的集合路由都必须定义在 `/{project_id}` 之前。
@router.get("/character-templates")
def list_character_templates(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict:
    """列出库里的**人物塑造模板**产物（新的在前）。

    每条产物的 `id` 自带档位（`full:9a3f1166f4e6:1f2a3b4c`）：
    哪一档、哪次档位配置、哪一版语料 —— 一眼就看出来，不用再翻表。
    """
    from app.style.character_template import list_templates
    items = []
    for row in list_templates(db, limit=limit):
        items.append({
            "id": row.id,
            "tier": row.tier,
            "tier_signature": row.tier_signature,
            "source_ids": row.source_ids,
            "content_hash": row.content_hash,
            "rule_count": len(row.rules or []),
            "n_chunks": row.n_chunks,
            "rejected": row.rejected,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "applied_at": row.applied_at.isoformat() if row.applied_at else None,
        })
    return {"items": items}


@router.get("/character-templates/{template_id}")
def get_character_template(
    template_id: str, db: Session = Depends(get_db)
) -> dict:
    """单条人物模板详情（含规则全文）。

    列表只给条数（列表页不需要几十条规则）；点开某条时再取详情。
    `template_id` 里的 `:` 是合法的路径字符，前端做 URL 编码即可。
    """
    from app.models import CharacterTemplate

    row = db.get(CharacterTemplate, template_id)
    if row is None:
        raise HTTPException(status_code=404, detail="模板产物不存在")
    return {
        "id": row.id,
        "tier": row.tier,
        "tier_signature": row.tier_signature,
        "source_ids": row.source_ids,
        "content_hash": row.content_hash,
        "rule_count": len(row.rules or []),
        "n_chunks": row.n_chunks,
        "rejected": row.rejected,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "applied_at": row.applied_at.isoformat() if row.applied_at else None,
        "rules": [str(r) for r in (row.rules or []) if str(r).strip()],
    }


@router.get("/{project_id}", response_model=ProjectOut)
def get_project(project_id: int, db: Session = Depends(get_db)) -> Project:
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return proj


@router.get("/{project_id}/style-profile/fingerprint")
def get_style_profile_fingerprint(project_id: int, db: Session = Depends(get_db)) -> dict:
    """文体档案的「量尺/规格书」对齐状态（只读，不重蒸）。

    `state=stale` 表示档案来自旧版测量口径，**仍然可用**，只是数值与新尺不可比；
    要不要重蒸由用户决定（重蒸走既有的提炼/apply 端点，不在这里自动发生）。
    """
    from app.style.pipeline import profile_fingerprint_state

    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return profile_fingerprint_state(
        db, proj, unit_chars=int(proj.generation_length or 4000)
    )


#: 两个「书」字段的人话名。校验报错时直接用，避免前端只看到裸字段名。
_BOOK_FIELD_LABELS = {
    "active_novel_id": "事实来源书",
    "continuation_novel_id": "续写书",
}


def _normalize_novel_ids(raw) -> set[int]:
    """把 ``reference_novel_ids`` 归一成 int 集合（脏值跳过，不抛）。"""
    out: set[int] = set()
    for x in (raw or []):
        try:
            out.add(int(x))
        except (TypeError, ValueError):
            continue
    return out


def _validate_story_authority(updates: dict) -> None:
    """校验 ``story_authority``（故事权威层）。

    只有两个合法值，且**不允许 null**——它是可见性策略的输入：
    - ``generated_branch``：写自己的故事，参考书只是写法参考（整本可见）；
    - ``reference_anchor``：续写锚定，参考书就是用户要接的那本（有边界要防）。

    写成 null 会让 `resolve_profile` 退回按 `continuation_novel_id` 推导，
    而那个字段在向导续写分支里可能没写——两条口径不一致就会出现
    「界面选了续写、生成却按原创走」的静默漂移。所以这里直接拒。
    """
    if "story_authority" not in updates:
        return
    value = updates["story_authority"]
    if value not in ("generated_branch", "reference_anchor"):
        raise HTTPException(
            status_code=400,
            detail="故事来源只能是「原创」或「续写锚定」，不能为空",
        )


def _validate_reference_cutoffs(db: Session, proj: Project, updates: dict) -> None:
    """校验 PATCH 里的 ``reference_cutoffs``（原文边界）。

    边界是**可见性规则**，写错会直接导致剧透或素材被整本挡掉，所以逐条查：

    1. 形状必须是 ``[{"novel_id": int, "chapter": int}]``，多键/少键/非整数都拒；
    2. ``chapter >= 1``，同一本书只能出现一次；
    3. 书必须在本次 PATCH 后的 ``reference_novel_ids`` 内；
    4. 该章必须真的存在于 ``novel_chunks``（不存在的章 = 边界落在空处）。

    ``None`` = 清空边界（放行）。同一次 PATCH 若也改了 ``reference_novel_ids``，
    按**新值**判断——与 ``_validate_book_fields`` 同一口径。
    """
    from app.models import NovelChunk, RawNovel

    if "reference_cutoffs" not in updates:
        return
    cutoffs = updates["reference_cutoffs"]
    if cutoffs is None:
        return
    if not isinstance(cutoffs, list):
        raise HTTPException(status_code=400, detail="阅读边界必须是列表")
    scope = set(_normalize_novel_ids(
        updates.get("reference_novel_ids", proj.reference_novel_ids)))
    seen: set[int] = set()
    for item in cutoffs:
        if not isinstance(item, dict) or set(item) != {"novel_id", "chapter"}:
            raise HTTPException(
                status_code=400,
                detail="每条阅读边界必须恰好包含「书」与「章」两项",
            )
        nid, ch = item.get("novel_id"), item.get("chapter")
        if type(nid) is not int or type(ch) is not int or ch < 1:
            raise HTTPException(
                status_code=400,
                detail="阅读边界的书与章必须是正整数",
            )
        if nid in seen:
            raise HTTPException(
                status_code=400,
                detail="同一本书只能设一条阅读边界",
            )
        if db.get(RawNovel, nid) is None:
            raise HTTPException(status_code=400, detail="边界指定的书不存在（可能已被删除）")
        if nid not in scope:
            raise HTTPException(
                status_code=400,
                detail="边界指定的书不在本项目的参考语料内",
            )
        exists = db.scalar(
            select(NovelChunk.id).where(
                NovelChunk.novel_id == nid, NovelChunk.chapter_no == ch
            ).limit(1)
        )
        if exists is None:
            raise HTTPException(
                status_code=400,
                detail=f"边界指定的书没有第 {ch} 章",
            )
        seen.add(nid)


def _validate_book_fields(db: Session, proj: Project, updates: dict) -> None:
    """校验 PATCH 里的 ``active_novel_id`` / ``continuation_novel_id``。

    规则（对应报告 §H）：

    1. ``None`` = 清空回 NULL，放行（原创/不按书过滤的合法状态）；
    2. 书必须存在（``raw_novels`` 有这一行）；
    3. 书必须在本项目的可写范围内——即 ``reference_novel_ids``；同一次 PATCH 里
       若也改了 ``reference_novel_ids``，按**新值**判断。列表为空 = 没有可写的书，
       此时指定任何书都拒。

    两个字段各查各的，互不依赖（可以只设续写书，也可以只设事实来源书）。
    """
    from app.models import RawNovel

    scope = _normalize_novel_ids(
        updates.get("reference_novel_ids", proj.reference_novel_ids))
    for field, label in _BOOK_FIELD_LABELS.items():
        if field not in updates:
            continue
        value = updates[field]
        if value is None:
            continue  # 清空
        if db.get(RawNovel, value) is None:
            raise HTTPException(
                status_code=400,
                detail=f"{label}指定的书不存在（可能已被删除）",
            )
        if value not in scope:
            raise HTTPException(
                status_code=400,
                detail=f"{label}指定的书不在本项目的可写范围内",
            )


@router.patch("/{project_id}", response_model=ProjectOut)
def patch_project(
    project_id: int,
    body: ProjectPatch,
    response: Response,
    db: Session = Depends(get_db),
) -> Project:
    """分步更新项目字段（向导每步调一次）。

    `narrative_tier` 在这里做校验（而不是靠 pydantic），有两个原因：
    1. 想回**400 + 中文可读文案**（"未知提炼档位 'xxx'，可选：…"），
       pydantic 的 Literal/validator 只会给 422 + 英文结构化错误；
    2. 这是**唯一会写入非法档位的入口**（`build-narrative` 那条路自己已经校验过）。
       漏在这里的后果：项目被存成不存在的档位，当场不报错，要等到之后
       提炼时才炸，那时已经无从追溯是谁写进去的。

    校验放在 setattr **之前**，所以非法档位时整条 patch 都不落库——不部分写入。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    updates = body.model_dump(exclude_unset=True)
    if "work_type" in updates:
        value = str(updates["work_type"] or "").strip()
        if value not in ("serial", "short"):
            raise HTTPException(
                status_code=400,
                detail="作品形态只能是「连载」或「短篇」",
            )
        updates["work_type"] = value
    if "narrative_tier" in updates:
        from app.style.narrative import resolve_tier

        tier = updates["narrative_tier"]
        # null = 清空偏好（回到默认完整档），不是非法值，必须放行。
        if tier is not None:
            try:
                # 归一化后写回：大写/带空白的输入也存成规范 key，
                # 免得库里出现 'FAST' 这种 resolve_tier 认不出的值。
                updates["narrative_tier"] = resolve_tier(tier).key
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    _validate_book_fields(db, proj, updates)
    _validate_story_authority(updates)
    _validate_reference_cutoffs(db, proj, updates)
    if isinstance(updates.get("plot_bible"), dict):
        # 老 PATCH 路径也要告警（B2）：ProjectOut 契约不动，告警放响应头。
        # 主编辑路径是 POST /bible/apply（回执里直接带 warnings），这里只是
        # 防止向导/老客户端写进无效键后完全无声。
        from app.kg.bible import validate_bible_keys

        warnings = validate_bible_keys(updates["plot_bible"])
        if warnings:
            logger.warning(
                "project %s 的 plot_bible 含不会被使用的键：%s",
                project_id,
                [w["path"] for w in warnings],
            )
            response.headers["X-Bible-Warnings"] = quote(
                json.dumps(warnings, ensure_ascii=False)
            )
            response.headers["X-Bible-Warnings-Count"] = str(len(warnings))
    # 自动提炼要判断「之前有没有参考语料」：setattr 之后旧值就没了，先留一份。
    old_refs = list(proj.reference_novel_ids or [])
    old_genre = proj.genre
    for field, value in updates.items():
        setattr(proj, field, value)
    db.commit()
    db.refresh(proj)
    _maybe_auto_distill(db, proj, updates, old_refs)
    # 工作台/项目设置里直接改题材，同样要补方法包调研——否则这个入口永远
    # 拿不到专属方法包，只有走过向导的题材才有。
    new_genre = str(proj.genre or "").strip()
    if new_genre and new_genre != str(old_genre or "").strip():
        try:
            from app.methods import auto as pack_auto

            pack_auto.maybe_start(db, proj, new_genre, reason="project-patch")
        except Exception:  # noqa: BLE001 —— 自动调研是增强，不能拖垮项目更新
            logger.warning(
                "项目改题材后流派方法包调研启动失败 project=%s", proj.id)
    return proj


def _maybe_auto_distill(db: Session, proj: Project, updates: dict,
                        old_refs: list) -> None:
    """项目首次选定参考语料时，自动排队一次文风提炼。

    为什么放在这里而不是上传语料时：提炼很贵（833 章实测 42 分钟），
    上传时触发等于「传一本就烧一次」，而用户可能只是先存着。
    选定参考语料才是「这本书要学它」的明确信号。

    只在 `reference_novel_ids` **从空变成非空**时触发一次：
    - 已有档案 / 已有在跑任务 → 不重复起（`find_active_run` 防重）；
    - 换参考书（非空 → 另一个非空）不自动触发：那是用户主动换档，
      让他自己决定要不要重提炼，避免一次 PATCH 烧掉 40 分钟。
    """
    from app.config import settings

    if bool(getattr(settings, "legacy_engine_frozen", False)):
        return
    if not bool(getattr(settings, "auto_distill_on_reference", True)):
        return
    if "reference_novel_ids" not in updates:
        return
    new_ids = [int(i) for i in (proj.reference_novel_ids or [])]
    if not new_ids:
        return
    # 只在「之前没有参考语料」时自动触发；换书不触发。
    if old_refs:
        return
    if proj.style_narrative:
        return
    try:
        from app.style.jobs import create_distill_run, find_active_run, run_distill_job
        from app.style.narrative import resolve_tier, tier_with_sampling

        if find_active_run(db, proj.id) is not None:
            return
        cfg = tier_with_sampling(
            resolve_tier(getattr(proj, "narrative_tier", None)),
            getattr(proj, "narrative_sample_chapters", None),
        )
        run = create_distill_run(db, proj.id, cfg.key)
        # 同步跑：PATCH 是轻量请求，但提炼是长任务。这里用线程池而不是
        # BackgroundTasks —— 后者绑定在响应生命周期上，PATCH 返回即取消。
        import threading

        threading.Thread(
            target=run_distill_job,
            args=(run.id, proj.id, cfg.key, False, None),
            daemon=True,
            name=f"auto-distill-{proj.id}",
        ).start()
        logger.info("项目 %s 选定参考语料，已自动排队提炼 job=%s", proj.id, run.id)
    except Exception:  # noqa: BLE001 —— 自动提炼是增强，失败不阻断 PATCH
        logger.warning("自动排队提炼失败（不影响本次保存）", exc_info=True)


#: 删除项目时**不**按 project_id 清理的表：这些表里的 project_id 是「来源标记」，
#: 不是归属关系，删项目不该连带删掉跨项目复用的产物。
#:
#: - `style_distills.created_by_project_id`：文风档案库是跨项目复用的，
#:   删掉创建它的项目不该让别的项目失去可复用档案。
#: - `character_templates.created_by_project_id`：同上。
#: - `edit_proposals` / `versions` / `ai_flavor_memories` / `retrieval_logs`：
#:   project_id 可空，是审计/日志类记录，保留供追溯。
_KEEP_ON_PROJECT_DELETE = frozenset({
    "style_distills",
    "character_templates",
    "edit_proposals",
    "versions",
    "ai_flavor_memories",
    "retrieval_logs",
})


def _project_scoped_tables() -> list[str]:
    """运行时反射出所有带 `project_id` 列的表名（排除跨项目复用表）。

    为什么反射而不是硬编码：模型有 40+ 张表带 project_id，硬编码一份清单
    必然随模型演进漂移——新加的表会被漏删，留下孤儿行。
    """
    from app.db import Base

    out: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name in _KEEP_ON_PROJECT_DELETE:
            continue
        if "project_id" in table.columns:
            out.append(table.name)
    return out


@router.delete("/{project_id}")
def delete_project(project_id: int, db: Session = Depends(get_db)) -> dict:
    """删除项目及其全部归属数据。

    ## 为什么必须显式清理

    模型里没有定义 `cascade="all, delete-orphan"`，SQLite 也不强制外键，
    所以删 `projects` 一行不会带走任何子表数据——留下 40+ 张表的孤儿行，
    下次同 id 复用（SQLite 自增可能回填）时会读到别人的数据。

    ## 清理范围

    反射 `Base.metadata` 里所有带 `project_id` 的表，逐张按 project_id 删。
    跨项目复用的产物（文风档案库 / 人物模板库 / 审计日志）**保留**，
    见 `_KEEP_ON_PROJECT_DELETE`。

    ## 不可撤销

    正文、草稿、图谱、素材、助手会话全部一并删除，没有回收站。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    from sqlalchemy import delete as sql_delete

    from app.db import Base

    deleted: dict[str, int] = {}
    for name in _project_scoped_tables():
        table = Base.metadata.tables[name]
        result = db.execute(
            sql_delete(table).where(table.c.project_id == project_id)
        )
        if result.rowcount:
            deleted[name] = result.rowcount

    db.delete(proj)
    db.commit()
    logger.info("删除项目 %s（%s），清理 %s 张表", project_id, proj.title, len(deleted))
    return {
        "deleted": True,
        "project_id": project_id,
        "title": proj.title,
        "tables": deleted,
    }


# --------------------------------------------------------------------------- #
# plot_bible 级联协议（kg-cascade-protocol-design，2026-10-15）
# --------------------------------------------------------------------------- #
# PATCH /projects/{id} 走老路径（兼容性）；新增 POST /projects/{id}/bible/apply
# 走新路径——写 revision + 算 diff + 扫 KG 冲突 + 覆盖 bible。前端从
# apply 响应里直接拿到 conflicts（toast 一次性展开，不需新 tab）。
# 理由：Pydantic 响应模型 ProjectOut 序列化对前端已稳定，新增字段会破契约。

class BibleApplyRequest(BaseModel):
    """plot_bible 改写请求（带审计与冲突扫描的新路径）。"""

    bible: dict
    note: str | None = None  # 备注（"为什么改"留痕）


class CharacterRenameRequest(StrictRequest):
    """`POST /api/projects/{id}/bible/characters/rename` 的请求体。

    继承 `StrictRequest`（未知字段 422）：把 `new_name` 拼成 `newname` 会被
    立刻拒掉，而不是静默用空名去改名。
    """

    old_name: str
    new_name: str
    note: str | None = None


class CharacterAddRequest(StrictRequest):
    """`POST /api/projects/{id}/bible/characters/add` 的请求体。

    `card` 原样走 `validate_bible_keys` 的封闭表——键不在支持清单里直接 400，
    而不是写进去以后静默失效。
    """

    card: dict
    note: str | None = None


class CharacterRemoveRequest(StrictRequest):
    """`POST /api/projects/{id}/bible/characters/remove` 的请求体。"""

    name: str
    note: str | None = None


class CharacterRealmRequest(StrictRequest):
    """`POST /api/projects/{id}/bible/characters/realm` 的请求体。"""

    name: str
    realm: str
    note: str | None = None


@router.post("/{project_id}/bible/apply")
def apply_bible_revision(
    project_id: int, body: BibleApplyRequest, db: Session = Depends(get_db)
) -> dict:
    """改 plot_bible（级联协议新路径）：写 revision + 算 diff + 扫 KG 冲突 + 覆盖。

    与 PATCH /projects/{id} 的区别：
    - 走新路径会**留下版本快照**（kg_bible_revisions），事后可查
    - 改完立即扫 KG，把"bible 声明 vs KG 已有事实"的字面矛盾**一起返回**，
      前端在 toast 里展开给用户判断（忽略 / 去豁免 / 撤回）
    - 不自动改 KG——已 commit 段是历史事实，不能重写

    老项目无 revision 行（迁移不补历史）：首次 apply 记 rev_no=1。
    """
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.kg.bible import apply_bible_revision as _apply

    try:
        r = _apply(db, project_id, body.bible, note=body.note)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return r


@router.post("/{project_id}/bible/characters/rename")
def rename_bible_character(
    project_id: int, body: CharacterRenameRequest, db: Session = Depends(get_db)
) -> dict:
    """角色改名：影响面判定 + bible / KG 实体联动。

    拒绝也返回 200（`ok=false`）：这是业务判定结果，不是请求错误——回执里带
    命中段号 / 次数 / 原因 / 替代路径，前端直接展开给用户看。

    参数非法、目标角色不存在、图谱撞名走 400。
    """
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.kg.character_rename import rename_character

    try:
        return rename_character(
            db, project_id, body.old_name, body.new_name, note=body.note
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/bible/characters/add")
def add_bible_character(
    project_id: int, body: CharacterAddRequest, db: Session = Depends(get_db)
) -> dict:
    """加角色：写 `plot_bible.characters[]`，新卡必须过封闭键表。

    新角色没有正文出场（total=0），后续改名无条件允许。
    """
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.kg.character_edit import add_character

    try:
        return add_character(db, project_id, body.card, note=body.note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/bible/characters/remove")
def remove_bible_character(
    project_id: int, body: CharacterRemoveRequest, db: Session = Depends(get_db)
) -> dict:
    """删角色：从清册移除；删到空时保留 `characters=[]`（B3 的空清册语义）。"""
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.kg.character_edit import remove_character

    try:
        return remove_character(db, project_id, body.name, note=body.note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/bible/characters/realm")
def set_bible_character_realm(
    project_id: int, body: CharacterRealmRequest, db: Session = Depends(get_db)
) -> dict:
    """改境界：写 `characters[].境界`（或 `修炼.当前境界`），走 power 块注入。"""
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.kg.character_edit import set_character_realm

    try:
        return set_character_realm(
            db, project_id, body.name, body.realm, note=body.note
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}/bible/revisions")
def list_bible_revisions(
    project_id: int,
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> dict:
    """plot_bible 改写历史（按 revision_no 倒序，新的在前）。

    列表不返回 bible_json 全量（按 KB 级别，列表会变慢）；要看具体某版
    的全量 bible 走 PATCH 后端点的 proj 响应，或后端新加的 detail 端点
    （本轮不做——审计先于回看）。"""
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.kg.bible import list_bible_revisions as _list

    return {"revisions": _list(db, project_id, limit)}


@router.post("/{project_id}/build-kg")
def build_kg(
    project_id: int,
    novel_id: int | None = Query(default=None),
    all_corpora: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> dict:
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return build_graph(db, project_id, novel_id, all_corpora=all_corpora)


@router.post("/{project_id}/build-narrative",
             dependencies=[Depends(_legacy_engine_guard)])
def build_narrative(
    project_id: int,
    force: bool = Query(default=False),
    max_chapters: int = Query(default=30),
    tier: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """提炼叙事档案（LLM 从参考语料提炼 L2/L3叙事规则，附证据账本）。

    ⚠️ **同步阻塞端点，前端不要接**：完整档在 833 章语料上实测 42 分钟，
    HTTP 请求挂不了这么久（代理超时 / 页面白屏 / 刷新即丢）。前端入口是
    `POST /api/projects/{id}/distill`（后台任务 + job_id 轮询 + 断点续跑），
    两者最终都调 `project_narrative`，产出完全一致。

    保留本端点只为「脚本 / 一次性离线提炼」这类能等 42 分钟的场景；
    全仓目前**零调用方**（前端、测试、脚本都没有）。动作目录里的
    `narrative_rebuild` 已把 frontend_entry 指向 `/distill` 那条路。

    幂等：已存且指纹一致（source_ids + narrative_version + **tier**）则直接返回缓存。

    Args:
        tier: 提炼档位（full/balanced/fast）。不给则沿用项目上存的
            `narrative_tier`；那也没有则用默认完整档。
            显式传入合法档位会**顺带存进项目**（项目级偏好，见下）。

    tier 与 force 的区别：force 是「同档位重算一遍」，tier 是「换档位重算」。
    换档必然重算——指纹里含tier（见 narrative_fingerprint），不重算就会静默
    返回上一档的缓存。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    ids = [int(i) for i in (proj.reference_novel_ids or [])]
    if not ids:
        raise HTTPException(status_code=400, detail="项目未选参考语料，无法提炼叙事档案")

    from app.style.narrative import project_narrative, resolve_tier

    if tier:
        try:
            cfg = resolve_tier(tier)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # 选档是项目级偏好：存下来，后续不带 tier 参数的调用也按它来。
        if proj.narrative_tier != cfg.key:
            proj.narrative_tier = cfg.key
            db.commit()

    profile = project_narrative(db, proj, force=force, max_chapters=max_chapters)
    if profile is None:
        raise HTTPException(status_code=500, detail="叙事档案提炼失败")
    return {
        "version": profile.get("version"),
        "source_ids": profile.get("source_ids"),
        "tier": profile.get("tier"),
        "tier_name": profile.get("tier_name"),
        "n_chapters": profile.get("n_chapters"),
        "rejected": profile.get("rejected"),
        "rule_count": sum(len(v) for v in (profile.get("rules") or {}).values()),
        "dimensions": {
            dim: len(items)
            for dim, items in (profile.get("rules") or {}).items()
            if items
        },
    }


@router.get("/{project_id}/kg")
def kg(
    project_id: int,
    # 前端按 `?type=` 传（与 KgNode.type 同名）；参数名带下划线是 Python 侧
    # 避免遮蔽内置 type，必须给 alias，否则 FastAPI 只认 `type_`，`type` 被静默忽略。
    type_: str = Query(default="all", alias="type"),
    source: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return get_graph(db, project_id, type_, source=source)


@router.get("/{project_id}/kg/character/{name}")
def character(project_id: int, name: str, db: Session = Depends(get_db)) -> dict:
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    result = get_character(db, project_id, name)
    if result is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    return result


@router.get("/{project_id}/reminders")
def reminders(
    project_id: int,
    source: str = Query(default="generated"),
    db: Session = Depends(get_db),
) -> dict:
    """生成前提醒（未填坑 / 角色约束）。

    `source` 与 /kg 对齐，但**默认值刻意不同**：/kg 默认 `None`＝全量图谱（供浏览），
    这里默认 `"generated"`＝本次创作自己的图谱。原因是这两个端点服务的目标相反：

    - 提醒会注入提示词去约束**接下来写什么**，参考语料的角色/悬念与之无关，
      混进来就是污染（P0-1 修的就是这个：默认不限 source 时林黛玉会进生成约束）；
    - 图谱是给人看的，默认看全部才符合「先建图再浏览」的心智。

    要查参考语料那一侧的提醒，显式传 `?source=novel:{id}`。
    """
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    # top_k=None：人工查阅的 API 要完整列出全部角色/伏笔；封顶只发生在生成路径
    # （app.kg.queries.get_reminders 的默认 REMINDER_TOP_K），避免每轮注入随账本膨胀。
    return get_reminders(db, project_id, source=source, top_k=None)


# 导出引擎与本文件的同名再导出（既有测试 from app.routers.projects import _export_body）。
# 章标题识别与正文装配的唯一定义在 app.exporting；本模块只做路由薄壳。
_EXPORT_CHAPTER_RE = CHAPTER_RE
_export_body = build_body


@router.get("/{project_id}/export-txt")
def export_txt(project_id: int, db: Session = Depends(get_db)) -> PlainTextResponse:
    """把所有已生成段落拼接成一份 txt 文档，直接触发浏览器下载。

    响应体由 exporting.plain_txt 装配（与改造前逐字节一致）；404/400 语义不变。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail=MSG_PROJECT_MISSING)
    gens = load_generations(db, project_id)
    if not non_empty(gens):
        raise HTTPException(status_code=400, detail=MSG_NO_BODY)
    return PlainTextResponse(
        plain_txt(proj, gens),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": content_disposition(proj.title, "txt")},
    )


#: 导出格式白名单（手写解析，保证 detail 是中文）。
_EXPORT_FORMATS = {"txt", "md", "epub"}


def _parse_bool_flag(raw: str | None, default: bool, name: str) -> bool:
    """解析 true/false/1/0（去空白、转小写）；其余一律 422 中文提示。"""
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in {"true", "1"}:
        return True
    if value in {"false", "0"}:
        return False
    raise HTTPException(status_code=422, detail=f"{name} 只接受 true / false")


@router.get("/{project_id}/preflight")
def preflight_endpoint(project_id: int, db: Session = Depends(get_db)) -> dict:
    """发布前检查（只读、零 LLM）：5 项检查的聚合报告；除 404 外恒 200。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail=MSG_PROJECT_MISSING)
    gens = load_generations(db, project_id)
    return preflight_service.build_report(db, proj, gens)


@router.get("/{project_id}/export")
def export_book(
    project_id: int,
    fmt: str | None = Query(None, alias="format"),
    ai_label: str | None = None,
    force: str | None = None,
    db: Session = Depends(get_db),
) -> Response:
    """统一成品导出（txt / md / epub），AI 标识可开关，block 时 409（可 force 越闸）。

    判定顺序即优先级：参数 422 → 项目 404 → 无正文 400 → preflight block 409 →
    渲染 200。只读：不写库、不落导出记录、不调 LLM。
    """
    # 1) 参数解析（先于查库，非法参数不产生任何副作用）
    format_name = "txt" if fmt is None else fmt.strip().lower()
    if format_name not in _EXPORT_FORMATS:
        raise HTTPException(status_code=422, detail="导出格式只接受 txt / md / epub")
    ai_flag = _parse_bool_flag(ai_label, True, "ai_label")
    force_flag = _parse_bool_flag(force, False, "force")

    # 2) 项目是否存在
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail=MSG_PROJECT_MISSING)

    # 3) 无任何非空正文 → 400（先于 preflight，force 也不放过）
    gens = load_generations(db, project_id)
    if not non_empty(gens):
        raise HTTPException(status_code=400, detail=MSG_NO_BODY)

    # 4-5) 发布前检查：block 且未 force → 409（detail 取首条 block 检查的 message）
    report = preflight_service.build_report(db, proj, gens)
    if report["status"] == "block" and not force_flag:
        block = next(
            (c for c in report["checks"] if c.get("status") == "block"), None
        )
        message = str((block or {}).get("message") or "")
        raise HTTPException(
            status_code=409, detail=f"{MSG_BLOCK_PREFIX}{message}"
        )

    # 6) AI 标识三态
    ai_state = resolve_ai_label(ai_flag, gens)

    # 7) 渲染 + 响应头
    if format_name == "md":
        content: str | bytes = render_markdown(proj, gens, ai_label=ai_state)
        media_type = "text/markdown; charset=utf-8"
    elif format_name == "epub":
        content = render_epub(proj, gens, ai_label=ai_state)
        media_type = "application/epub+zip"
    else:
        content = render_txt(proj, gens, ai_label=ai_state)
        media_type = "text/plain; charset=utf-8"
    headers = export_headers(
        proj,
        ext=format_name,
        fmt=format_name,
        ai_label=ai_state,
        preflight_status=report["status"],
    )
    return Response(content=content, media_type=media_type, headers=headers)


# ====================================================================
# 批 5 前置：设定层端点（角色模板 / 角色卡 / 战力 / 修炼 / 背景 / 规模）
# 来源：freeze/main-cb05a45:backend/app/routers/projects.py
# ====================================================================

# ====================================================================
# 人物塑造模板（独立产物，按档位分开存放）
# ====================================================================


class CharacterTemplateRequest(StrictRequest):
    """`POST /api/projects/{id}/character-template` 的请求体。"""

    #: 档位 key（full/balanced/fast）。不给则沿用项目上已存的 `narrative_tier`。
    tier: str | None = None
    #: True = 同档位也强制重抽（忽略「库里已有」的复用）。
    force: bool = False


class CharacterTemplateApplyRequest(StrictRequest):
    """`POST /api/projects/{id}/character-templates/apply` 的请求体。"""

    #: 要应用的模板产物 id（形如 `full:9a3f1166f4e6:1f2a3b4c`，**自带档位**）。
    template_id: str


def _project_characters_for_map(db: Session, project: Project) -> list[str]:
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    names = []
    for item in (bible.get("characters") or []):
        if isinstance(item, dict) and str(item.get("name") or "").strip():
            names.append(str(item["name"]).strip())
    return names


def _reference_characters_for_map(db: Session, novel_ids: list[int]) -> list[dict]:
    """参考书可映射角色：声纹卡 + 人物档案里的名字（去重）。"""
    out: dict[tuple[int, str], dict] = {}
    for row in db.query(StyleVoiceCard).filter(
        StyleVoiceCard.novel_id.in_(novel_ids),
        StyleVoiceCard.status == "active",
    ).order_by(StyleVoiceCard.novel_id, StyleVoiceCard.id).all():
        name = str(row.name or "").strip()
        if name:
            out.setdefault((int(row.novel_id), name), {
                "novel_id": int(row.novel_id), "name": name,
                "role": row.role, "source": "voice_card",
            })
    for row in db.query(StyleCharacterProfile).filter(
        StyleCharacterProfile.novel_id.in_(novel_ids),
        StyleCharacterProfile.status == "active",
    ).order_by(StyleCharacterProfile.novel_id, StyleCharacterProfile.id).all():
        name = str(row.name or "").strip()
        if not name:
            continue
        key = (int(row.novel_id), name)
        if key in out:
            continue
        out[key] = {
            "novel_id": int(row.novel_id), "name": name,
            "role": getattr(row, "role", None), "source": "profile",
        }
    return sorted(out.values(), key=lambda item: (item["novel_id"], item["name"]))


@router.get("/{project_id}/character-map")
def get_character_map(project_id: int, db: Session = Depends(get_db)) -> dict:
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    ids = [int(x) for x in (proj.reference_novel_ids or [])]
    return {
        "mapping": dict(proj.character_map) if isinstance(proj.character_map, dict) else {},
        "project_characters": _project_characters_for_map(db, proj),
        "reference_characters": _reference_characters_for_map(db, ids) if ids else [],
    }


@router.put("/{project_id}/character-map")
def save_character_map(
    project_id: int, body: CharacterMapRequest,
    db: Session = Depends(get_db),
) -> dict:
    """保存项目人物→参考书角色映射；未知人名直接 400，不静默存坏映射。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    project_names = set(_project_characters_for_map(db, proj))
    ids = [int(x) for x in (proj.reference_novel_ids or [])]
    refs = _reference_characters_for_map(db, ids) if ids else []
    ref_names = {item["name"] for item in refs}
    cleaned: dict[str, str] = {}
    for project_name, ref_name in (body.mapping or {}).items():
        project_name = str(project_name or "").strip()
        ref_name = str(ref_name or "").strip()
        if not project_name or not ref_name:
            continue
        if project_name not in project_names:
            raise HTTPException(status_code=400,
                                detail=f"项目里没有人物「{project_name}」")
        if ref_name not in ref_names:
            raise HTTPException(status_code=400,
                                detail=f"参考书里没有角色「{ref_name}」")
        cleaned[project_name] = ref_name
    proj.character_map = cleaned or None
    db.commit()
    db.refresh(proj)
    return {"mapping": cleaned}


@router.post("/{project_id}/character-profiles/deep")
def start_character_deep(
    project_id: int,
    body: CharacterDeepRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """按需触发人物深度画像（全量出场 map-reduce，后台任务）。

    产品口径：不在 corpus_pipeline 内同步跑（15–60 分钟），由用户/agent 指定
    角色与人数后单独触发；pipeline 产出的 lite 档案立即可用，deep 完成后覆盖。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    ids = [int(x) for x in (proj.reference_novel_ids or [])]
    if not ids:
        raise HTTPException(status_code=409, detail="项目未选参考语料，无法做人物深度画像")
    novel_id = int(body.novel_id or ids[0])
    if novel_id not in ids:
        raise HTTPException(status_code=400, detail="novel_id 不在本项目的参考语料里")
    from app.style.character_deep import (
        MAX_CHARACTERS_LIMIT, MAX_GROUPS_LIMIT, estimate_cost, select_characters,
    )

    max_characters = max(1, min(int(body.max_characters or 3),
                                MAX_CHARACTERS_LIMIT))
    max_groups = max(1, min(int(body.max_groups or 8), MAX_GROUPS_LIMIT))
    selected, invalid = select_characters(
        db, novel_id, body.characters, max_characters=max_characters)
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=f"这些角色不在这本书的声纹卡里：{', '.join(invalid)}",
        )
    if not selected:
        raise HTTPException(status_code=409, detail="没有可用角色（声纹卡为空）")

    active = db.query(DistillRun).filter(
        DistillRun.novel_id == novel_id,
        DistillRun.kind == "character_deep",
        DistillRun.status.in_(("pending", "running")),
    ).order_by(DistillRun.id.desc()).first()
    if active is not None and not body.force:
        return {
            "job_id": active.id, "status": active.status, "kind": active.kind,
            "novel_id": novel_id, "characters": selected, "reused": True,
            "estimate": estimate_cost(len(selected), max_groups),
        }

    run = create_distill_run(
        db, project_id, "deep", kind="character_deep",
        scope={"characters": selected, "max_characters": max_characters,
               "max_groups": max_groups},
        novel_id=novel_id,
    )
    estimate = estimate_cost(len(selected), max_groups)
    run.expected_minutes = int(estimate["minutes_serial"])
    db.commit()
    from app.style.character_deep_jobs import run_character_deep_job

    background_tasks.add_task(run_character_deep_job, run.id)
    return {
        "job_id": run.id, "status": run.status, "kind": run.kind,
        "novel_id": novel_id, "characters": selected, "reused": False,
        "estimate": estimate,
    }


@router.get("/{project_id}/character-profiles/deep")
def character_deep_status(project_id: int, db: Session = Depends(get_db)) -> dict:
    """深度画像状态：lite/deep 份数 + 最近一条深度任务（可轮询 job_id）。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    ids = [int(x) for x in (proj.reference_novel_ids or [])]
    lite = deep = 0
    if ids:
        rows = db.query(StyleCharacterProfile).filter(
            StyleCharacterProfile.novel_id.in_(ids),
            StyleCharacterProfile.status == "active",
        ).all()
        deep = sum(1 for row in rows if (getattr(row, "depth", None) or "lite") == "deep")
        lite = len(rows) - deep
    latest = db.query(DistillRun).filter(
        DistillRun.project_id == project_id,
        DistillRun.kind == "character_deep",
    ).order_by(DistillRun.id.desc()).first()
    return {
        "profiles": {"lite": lite, "deep": deep},
        "job": distill_run_to_dict(latest) if latest is not None else None,
    }


@router.post("/{project_id}/character-template",
             dependencies=[Depends(_legacy_engine_guard)])
def start_character_template(
    project_id: int,
    body: CharacterTemplateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """提炼**人物塑造模板**：**立即返回** job_id，抽取在后台跑。

    与叙事提炼分开的原因：叙事档案一次完整档要 42 分钟，而模板只要每片
    一次调用（约 1/8 的量）。**抽模板不必重蒸整本档案** —— 旧档案照旧有效。

    库里已有同一档的模板产物时直接复用（`from_cache: True`），不重抽。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    if not (proj.reference_novel_ids or []):
        raise HTTPException(status_code=409, detail="项目未选参考语料，无法提炼模板")

    from app.style.narrative import resolve_tier
    try:
        cfg = resolve_tier(body.tier or getattr(proj, "narrative_tier", None))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 复用预测：库里已有这一档的模板吗？
    from_cache = False
    if not body.force:
        from app.style.narrative import (_source_ids_hash, _tier_signature,
                                        corpus_content_hash)
        from app.style.character_template import find_template
        ids = [int(i) for i in (proj.reference_novel_ids or [])]
        content_hash = corpus_content_hash(ids, db)
        existing = find_template(
            db, tier=cfg.key, tier_signature=_tier_signature(cfg),
            content_hash=content_hash)
        from_cache = existing is not None

    if not body.force:
        active = find_active_run(db, project_id, kind="character_template")
        if active is not None and active.tier == cfg.key:
            return {"job_id": active.id, "status": active.status, "tier": active.tier,
                    "kind": "character_template", "reused": True,
                    "from_cache": from_cache, "cache_source": "library" if from_cache else None}

    run = create_distill_run(db, project_id, cfg.key, kind="character_template")
    background_tasks.add_task(run_distill_job, run.id, project_id, cfg.key, body.force)
    return {
        "job_id": run.id,
        "status": run.status,
        "tier": run.tier,
        "kind": "character_template",
        "reused": False,
        "from_cache": from_cache,
        "cache_source": "library" if from_cache else None,
    }


@router.post("/{project_id}/character-templates/apply", response_model=ProjectOut,
             dependencies=[Depends(_legacy_engine_guard)])
def apply_character_template(
    project_id: int,
    body: CharacterTemplateApplyRequest,
    db: Session = Depends(get_db),
) -> Project:
    """把库里某条**人物塑造模板**应用到本项目（只记引用，不改正文）。"""
    from app.models import CharacterTemplate
    from app.style.character_template import apply_template
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    row = db.get(CharacterTemplate, body.template_id)
    if row is None:
        raise HTTPException(status_code=404, detail="模板产物不存在")
    apply_template(db, proj, row)
    return proj


@router.delete("/{project_id}/character-template", response_model=ProjectOut)
def clear_character_template(
    project_id: int, db: Session = Depends(get_db)
) -> Project:
    """取消应用人物模板：只清项目引用，**不删模板库产物、不改正文**。

    与 apply 对称：应用只是记了一个引用，取消应用同样只清引用。
    没有这个入口时，用户想换一档只能直接改库（界面只能再应用另一条）。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    proj.character_template_id = None
    db.commit()
    db.refresh(proj)
    return proj


# ====================================================================
# 角色卡：身份 / 能力（武器·功法·能力）/ 声纹 / 关系（2026-10-29）
# ====================================================================
#
# 用户诉求：「没有记录角色使用的武器、功法、什么能力」+「新建角色时 AI 自动
# 添加性格、行为、关系、口头禅」+「不要千篇一律」。
#
# 纪律（与 persona 一致）：
# 1. **人写的归人**：用户保存的卡标 `来源=user`，任何自动流程不覆盖；
# 2. **AI 只建议**：生成结果只返回、不落库，采纳由人点；
# 3. **不编造**：从正文抽卡时武器/功法/能力的名称必须能在正文里查到。

class CardSaveRequest(StrictRequest):
    """`POST /api/projects/{id}/character-cards` 的请求体。"""

    name: str
    card: dict


class CardGenerateRequest(StrictRequest):
    """`POST /api/projects/{id}/character-cards/generate`（单角色补全）的请求体。"""

    name: str
    card: dict = {}
    note: str = ""


class CardsBatchRequest(StrictRequest):
    """`POST /api/projects/{id}/character-cards/batch`（批量新建）的请求体。"""

    #: 要新建的角色（名字，或「名字：一句话设定」）。
    wants: list[str]
    note: str = ""


def _bible_of(proj) -> dict:
    import json as _json

    bible = proj.plot_bible
    if isinstance(bible, str):
        try:
            bible = _json.loads(bible)
        except Exception:  # noqa: BLE001
            bible = {}
    return bible if isinstance(bible, dict) else {}


def _story_of(proj) -> dict:
    return {
        "title": proj.title or "",
        "genre": getattr(proj, "genre", "") or "",
        "style": getattr(proj, "style", "") or "",
        "premise": getattr(proj, "premise", "") or "",
    }


def _existing_voices(bible: dict) -> dict:
    """已有角色的声纹签名（批量生成时用来避让）。"""
    from app.generation.character_card import voice_signature

    out = {}
    for c in (bible.get("characters") or []):
        if not isinstance(c, dict) or not c.get("name"):
            continue
        card = c.get("card")
        if isinstance(card, dict):
            sig = voice_signature(card)
            if sig:
                out[str(c["name"])] = sig
    return out


@router.get("/{project_id}/character-cards")
def list_character_cards(project_id: int, db: Session = Depends(get_db)) -> dict:
    """列出本项目所有角色的卡（含 persona，方便界面一次拿全）。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    bible = _bible_of(proj)
    out = []
    for c in (bible.get("characters") or []):
        if not isinstance(c, dict) or not c.get("name"):
            continue
        card = c.get("card") if isinstance(c.get("card"), dict) else {}
        persona = c.get("persona") if isinstance(c.get("persona"), dict) else {}
        out.append({
            "name": c.get("name"),
            "role": c.get("role") or "",
            "motivation": c.get("motivation") or "",
            "card": card,
            "card_source": card.get("来源") or "",
            "persona": persona,
            "persona_source": persona.get("来源") or "",
        })
    # 声纹撞车（界面提示「这几个人说话太像」，用来引导用户去改）
    from app.generation.character_card import voice_collisions

    cards = {item["name"]: item["card"] for item in out if item["card"]}
    return {"characters": out, "voice_collisions": voice_collisions(cards)}


@router.post("/{project_id}/character-cards")
def save_character_card(
    project_id: int, body: CardSaveRequest, db: Session = Depends(get_db)
) -> dict:
    """保存**用户编辑过**的角色卡（只动 card，不碰 name/role/motivation/persona）。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="角色名不能为空")

    from app.generation.character_card import SOURCE_USER, normalize_card

    card = normalize_card(body.card or {})
    card["来源"] = SOURCE_USER  # 人写的，任何自动流程不覆盖

    _upsert_card_field(db, proj, name, lambda _card: card)
    return {"ok": True, "name": name, "card": card}


@router.post("/{project_id}/character-cards/generate")
def generate_character_card(
    project_id: int, body: CardGenerateRequest, db: Session = Depends(get_db)
) -> dict:
    """给**一个已有角色**补全卡（AI 只建议，不落库）。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="角色名不能为空")

    from app.generation.character_card_gen import complete_card, style_reference

    provider = _provider_or_none()
    if provider is None:
        raise HTTPException(status_code=503, detail="还没有配置可用的模型渠道")

    bible = _bible_of(proj)
    char = {"name": name}
    for c in (bible.get("characters") or []):
        if isinstance(c, dict) and str(c.get("name") or "").strip() == name:
            char = dict(c)
            break
    story = _story_of(proj)
    char.setdefault("_title", story["title"])
    char.setdefault("_genre", story["genre"])
    char.setdefault("_premise", story["premise"])

    result = _model_call(
        "补全角色卡",
        lambda: complete_card(provider, char, body.card or char.get("card") or {},
                              body.note or "", raise_errors=True,
                              style_ref=style_reference(
                                  getattr(proj, "style_narrative", None))),
    )
    if not result:
        return {"ok": False, "detail": "AI 没给出可用结果（可重试或改写要求）"}
    return {
        "ok": True,
        "name": name,
        "补充": result.get("补充") or {},
        "说明": result.get("说明") or "",
        "voice_collisions": _collisions_with(result.get("补充") or {}, name, bible),
    }


@router.post("/{project_id}/character-cards/batch")
def generate_character_cards_batch(
    project_id: int, body: CardsBatchRequest, db: Session = Depends(get_db)
) -> dict:
    """**批量**生成新角色的卡（互相避让；撞了就重写）。

    生成结果**不落库** —— 由用户在界面上逐个采纳。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    wants = [str(w).strip() for w in (body.wants or []) if str(w).strip()]
    if not wants:
        raise HTTPException(status_code=400, detail="至少写一个想要的角色")

    from app.generation.character_card_gen import generate_cards, style_reference

    provider = _provider_or_none()
    if provider is None:
        raise HTTPException(status_code=503, detail="还没有配置可用的模型渠道")

    bible = _bible_of(proj)
    result = _model_call(
        "批量生成角色卡",
        lambda: generate_cards(provider, _story_of(proj), wants,
                               already=_existing_voices(bible), note=body.note or "",
                               style_ref=style_reference(
                                   getattr(proj, "style_narrative", None)),
                               raise_errors=True),
    )
    return {
        "ok": bool(result.get("角色")),
        "角色": result.get("角色") or {},
        "冲突": result.get("冲突") or [],
        "轮次": result.get("轮次") or 0,
    }


def _collisions_with(card: dict, name: str, bible: dict) -> list:
    """新卡与既有角色的声纹撞车（只看有卡的那些）。"""
    from app.generation.character_card import voice_collisions

    cards = {}
    for c in (bible.get("characters") or []):
        if not isinstance(c, dict) or not c.get("name"):
            continue
        if str(c["name"]) == name:
            continue
        if isinstance(c.get("card"), dict) and c["card"]:
            cards[str(c["name"])] = c["card"]
    if not cards or not card:
        return []
    cards[name] = card
    return [x for x in voice_collisions(cards) if name in x.get("人物", [])]


def _provider_or_none():
    """取当前 LLM provider（取不到就 None —— 端点回 503，不抛栈）。

    入口与 persona 端点一致（`app.llm.provider.get_llm_provider`），
    不另造一套取法（否则提示词/渠道配置会分叉）。
    """
    try:
        from app.llm.provider import get_llm_provider

        return get_llm_provider()
    except Exception:  # noqa: BLE001 —— 渠道没配只是这个端点不可用
        return None

#: 渠道失败 → 给人看的话。**判断顺序有意义**：先认限流，再认鉴权，最后才认超时
#: （「HTTP Error 429」里没有 timeout 字样，但反过来会误伤）。
_MODEL_FAILURE_HINTS = (
    ("429", "模型渠道限流或额度已用尽"),
    ("too many requests", "模型渠道限流或额度已用尽"),
    ("freeusagelimit", "模型渠道额度已用尽"),
    ("insufficient", "模型渠道额度已用尽"),
    ("quota", "模型渠道额度已用尽"),
    ("401", "模型渠道鉴权失败"),
    ("403", "模型渠道鉴权失败"),
    ("unauthorized", "模型渠道鉴权失败"),
    ("timed out", "模型渠道超时"),
    ("timeout", "模型渠道超时"),
)


def _model_failure_detail(what: str, exc: BaseException) -> str:
    """把渠道异常翻成一句**能照着做**的话。

    界面上不放整段栈（看不懂），但也不吞掉原话 —— 原话是判断「重试还是充值」
    的唯一线索，截到 200 字放进末尾。
    """
    raw = " ".join(str(exc or "").split())
    low = raw.lower()
    why = next((text for needle, text in _MODEL_FAILURE_HINTS if needle in low), "")
    if not why:
        why = "模型渠道调用失败"
    if len(raw) > 200:
        raw = raw[:200] + "…"
    head = f"{what}没做成：{why}。"
    return head + (f"渠道原话：{raw}" if raw else "")


def _model_call(what: str, fn):
    """跑一次模型调用；渠道异常换成 502 + 可读原因。

    为什么不是 500：500 的含义是「本站写错了」，而渠道限流/超时/欠费是**外部
    状态**，人应该看到「等会儿再试」还是「去配额度」。`what` 用**这件事的名字**
    （如「生成修炼体系」），它直接进界面。
    """
    try:
        return fn()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 —— 渠道故障不是本站 bug，要说清原因
        raise HTTPException(
            status_code=502, detail=_model_failure_detail(what, exc)
        ) from exc


# ====================================================================
# 修炼体系 / 档位分层 / 角色修炼档案（2026-10-29）
# ====================================================================
#
# 用户诉求：「涉及到武侠的、修仙的，还有其他乱七八糟的修炼体系的，
# 那么这个要不要做去角色卡，那么主角目前的境界，以后的境界，
# 还有中途的修炼等级，还有其他各式各样配角和路人甲的等级……
# 角色有什么修炼天赋……修炼遇到了叉，掉了境界，或者为了活命燃烧了寿命，
# 或者是去了什么洞府得到了提升这种动态的路线，怎么规划」
#
# 三条纪律（与角色卡一致）：
# 1. **体系不写死**：用户自己定义阶梯（武侠修仙都能填）；
# 2. **分层群像**：路人只记档位（「筑基期散修」），主角与主要配角才逐个精确记；
# 3. **AI 只建议**：体系/路线生成结果不落库，人点采纳才写。

class PowerSystemRequest(StrictRequest):
    """`POST /api/projects/{id}/power-system` 的请求体。"""

    #: 体系（单个或多个）。空 dict 表示清空。
    power_system: dict = {}
    #: 档位分层（群像）。
    tiers: list = []


class DungeonsRequest(StrictRequest):
    """`POST /api/projects/{id}/dungeons` 的请求体。

    副本存在 `plot_bible["dungeons"]`（数组，零迁移）。空数组表示清空。
    """

    dungeons: list = []


class PowerSystemGenerateRequest(StrictRequest):
    """`POST /api/projects/{id}/power-system/generate` 的请求体。"""

    genre: str = ""
    tone: str = ""
    note: str = ""
    #: 作者指定的体系类型（细分型 / 序列型 / 粗放型）；空 = 让 AI 自己定。
    #:
    #: 为什么要有：类型一直是**模型自己说的** —— 实测要「粗放型」时，
    #: 模型给了一套细分阶梯并自判「细分型」。作者能说清要哪种时，
    #: 就该由作者说了算（不合就带原因重试）。
    system_type: str = ""


class TierGenerateRequest(StrictRequest):
    """`POST /api/projects/{id}/power-system/tiers/generate` 的请求体。"""

    note: str = ""
    #: 页面里**尚未保存**的体系草稿。给了就用它生成分层，不必先落库；
    #: 没给才回退到项目已保存的体系（兼容旧调用）。
    systems: list = []


class CultivationSaveRequest(StrictRequest):
    """`POST /api/projects/{id}/cultivation` 的请求体。"""

    name: str
    #: 修炼档案（当前境界/天赋/瓶颈/路线/代价…）。
    profile: dict = {}


class RoutePlanRequest(StrictRequest):
    """`POST /api/projects/{id}/cultivation/plan` 的请求体。"""

    name: str
    note: str = ""
    #: 页面里**尚未保存**的修炼档案草稿；给了就用它规划，不必先保存。
    profile: dict = {}
    #: 页面里**尚未保存**的体系草稿；给了就用它，不必先落库。
    systems: list = []


def _mark_bible_dirty(proj, bible: dict) -> None:
    """JSON 列必须显式标脏（2026-10-28 踩过：赋值后 UPDATE 不一定发出）。"""
    from sqlalchemy.orm.attributes import flag_modified

    proj.plot_bible = bible
    flag_modified(proj, "plot_bible")


def _upsert_card_field(db: Session, proj, name: str, apply) -> None:
    """按角色名找到剧情圣经里的角色，把一个字段写进它的 `card` 后落库。

    角色不存在就新建一个空壳（role/motivation 留空，与旧行为一致）。
    `apply(card) -> card` 只负责算新 card，外层 name/role/motivation 不动。
    """
    bible = _bible_of(proj)
    chars = bible.get("characters")
    if not isinstance(chars, list):
        chars = []
    for c in chars:
        if isinstance(c, dict) and str(c.get("name") or "").strip() == name:
            card = c.get("card") if isinstance(c.get("card"), dict) else {}
            c["card"] = apply(card)
            break
    else:
        chars.append({"name": name, "role": "", "motivation": "", "card": apply({})})
    bible["characters"] = chars
    _mark_bible_dirty(proj, bible)
    db.commit()


@router.get("/{project_id}/power-system")
def get_power_system(project_id: int, db: Session = Depends(get_db)) -> dict:
    """取本项目的修炼体系与档位分层。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    bible = _bible_of(proj)
    from app.generation.cultivation import normalize_tiers
    from app.generation.power_system import systems_of

    return {
        "power_system": {"体系": systems_of(bible)},
        "tiers": normalize_tiers(bible.get("tier_layers") or []),
    }


@router.post("/{project_id}/power-system")
def save_power_system(
    project_id: int, body: PowerSystemRequest, db: Session = Depends(get_db)
) -> dict:
    """保存**用户编辑过**的修炼体系与档位分层。

    档位层里若用了体系里没有的档位名 ⇒ **丢掉那一层**
    （否则分层群像会出现「体系里没有的档次」，写作时没法对照）。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    from app.generation.cultivation import normalize_tiers
    from app.generation.power_system import normalize_power_system, systems_of

    bible = _bible_of(proj)
    if body.power_system:
        bible["power_system"] = normalize_power_system(body.power_system)
    else:
        bible.pop("power_system", None)

    tiers = normalize_tiers(body.tiers)
    systems = systems_of(bible)
    if systems:
        from app.generation.power_system_gen import filter_tiers_by_bands

        tiers = filter_tiers_by_bands(tiers, systems[0])
    if tiers:
        bible["tier_layers"] = tiers
    else:
        bible.pop("tier_layers", None)

    from sqlalchemy.orm.attributes import flag_modified

    proj.plot_bible = bible
    flag_modified(proj, "plot_bible")
    db.commit()
    return {"ok": True, "power_system": bible.get("power_system") or {},
            "tiers": bible.get("tier_layers") or []}


@router.get("/{project_id}/dungeons")
def get_dungeons(project_id: int, db: Session = Depends(get_db)) -> dict:
    """取本项目的副本表（无限流 / 规则怪谈这类结构题材）。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.generation.dungeons import dungeons_of

    return {"dungeons": dungeons_of(_bible_of(proj))}


@router.post("/{project_id}/dungeons")
def save_dungeons(
    project_id: int, body: DungeonsRequest, db: Session = Depends(get_db)
) -> dict:
    """保存**用户编辑过**的副本表。

    归一化口径与生成侧一致（`dungeons.normalize`）：脏条目跳过、seq 排序、
    字段压成字符串。空数组表示清空该键。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    from app.generation.dungeons import normalize

    bible = _bible_of(proj)
    items = normalize(body.dungeons)
    if items:
        bible["dungeons"] = items
    else:
        bible.pop("dungeons", None)
        bible.pop("副本", None)

    from sqlalchemy.orm.attributes import flag_modified

    proj.plot_bible = bible
    flag_modified(proj, "plot_bible")
    db.commit()
    return {"ok": True, "dungeons": bible.get("dungeons") or []}


@router.post("/{project_id}/power-system/generate")
def generate_power_system(
    project_id: int, body: PowerSystemGenerateRequest, db: Session = Depends(get_db)
) -> dict:
    """AI 生成一套修炼体系（**只建议，不落库**）。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    provider = _provider_or_none()
    if provider is None:
        raise HTTPException(status_code=503, detail="还没有配置可用的模型渠道")

    from app.generation.power_system_gen import (
        _SYSTEM_PROMPT, build_system_prompt, parse_systems, retry_instructions,
        system_quality_issues, type_mismatch_issues,
    )

    want_type = (body.system_type or "").strip()
    prompt = build_system_prompt(body.genre or getattr(proj, "genre", "") or "",
                                 body.tone or getattr(proj, "style", "") or "",
                                 body.note or "", want_type)
    # ⚠️ system 段必须是 `_SYSTEM_PROMPT`（含三型说明、硬要求、输出 JSON 的格式）——
    # 之前这里只发了一行「你在为一本中文小说设计修炼体系。」，
    # **那份写着全部要求的提示词定义了却从没发出去** ⇒ 模型不知道要输出 JSON、
    # 不知道三型怎么选、也不知道档位怎么分层（实测因此回表格、回标题、
    # 把类型猜错、把细分摊平成 90 行）。
    raw = _model_call("生成修炼体系", lambda: provider.chat(_SYSTEM_PROMPT, prompt))
    systems = parse_systems(raw)
    issues = system_quality_issues(systems)
    issues += type_mismatch_issues(systems, want_type)
    if issues:
        # 解析不出来 **或** 解析出来的不像一套体系 ⇒ 带一句硬要求 + **具体错在哪**
        # 重试一次。
        #
        # 实测同一天多种形态：`#### 1. 开脉境` 标题 + 正文、Markdown 表格、
        # 有序列表；App 自己的 MiniMax 通道还回过**层级被摊平**的一版
        # （29 个境界，名字是「初期/中期/大圆满」反复出现）。
        # 解析器追不完，但**回灌一句硬要求 + 指出上一版错在哪**通常一次就够 ——
        # 这是「门槛 + 让执行方自己改」，比无限加形态支持稳。
        raw = _model_call(
            "生成修炼体系（重试）",
            lambda: provider.chat(system=_SYSTEM_PROMPT,
                                  user=prompt + retry_instructions(issues, want_type)),
        )
        systems = parse_systems(raw)
        issues = system_quality_issues(systems)
        issues += type_mismatch_issues(systems, want_type)
    if issues:
        # 失败时把**模型原文**带出去：只说「认不出」等于让人干瞪眼，
        # 看到原文才知道是模型写歪了、还是解析器没认出来（这两者的修法完全不同）。
        return {"ok": False,
                "detail": "AI 回了内容但认不出是一套体系：" + "；".join(issues[:3])
                          + "（已按格式要求重试一次）",
                "原文": (raw or "")[:2000]}
    return {"ok": True, "体系": systems}


class BackgroundSaveRequest(StrictRequest):
    """`POST /api/projects/{id}/background` 的请求体。"""

    #: 作者写的背景组（可空 —— 空表示清空这一块）。
    background: dict = {}


class BackgroundGenerateRequest(StrictRequest):
    """`POST /api/projects/{id}/background/generate` 的请求体。"""

    #: 作者给 AI 的额外要求（可选，如「硬规则里加上灵石稀缺」）。
    note: str = ""


@router.get("/{project_id}/background")
def get_background(project_id: int, db: Session = Depends(get_db)) -> dict:
    """取本项目的世界背景与硬规则。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.generation.background import background_of

    return {"background": background_of(_bible_of(proj))}


@router.post("/{project_id}/background")
def save_background(
    project_id: int, body: BackgroundSaveRequest, db: Session = Depends(get_db)
) -> dict:
    """保存**作者写**的世界背景与硬规则。

    写进 `plot_bible["background"]`（与体系/角色卡同一条路：
    合并进现有 bible 再整体写回 + `flag_modified` 标脏）。

    传空组 ⇒ 清空这一块（提示词里那一整块会消失）。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    from app.generation.background import normalize_background
    from sqlalchemy.orm.attributes import flag_modified

    bible = _bible_of(proj)
    normalized = normalize_background(body.background)
    if normalized:
        bible["background"] = normalized
    else:
        bible.pop("background", None)
    proj.plot_bible = bible
    flag_modified(proj, "plot_bible")
    db.commit()
    return {"ok": True, "background": normalized}


@router.post("/{project_id}/background/generate")
def generate_background(
    project_id: int, body: BackgroundGenerateRequest, db: Session = Depends(get_db)
) -> dict:
    """AI 补一份世界背景与硬规则（**只建议，不落库**）。

    纪律与体系、角色卡一致：AI 的东西要人点「采纳」才写进去。
    老项目（合成圣经时模型没给 background）用这条补上。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    provider = _provider_or_none()
    if provider is None:
        raise HTTPException(status_code=503, detail="还没有配置可用的模型渠道")

    from app.generation.background import normalize_background
    from app.generation.model_json import safe_json as _safe_json

    bible = _bible_of(proj)
    premise = str(proj.premise or "")
    synopsis = str(bible.get("synopsis") or "")
    parts = []
    if proj.genre or proj.style:
        parts.append(f"类型：{proj.genre or ''}\n文风：{proj.style or ''}")
    if premise:
        parts.append(f"小说大概内容（用户写的，其中可能混有剧情走向，"
                     f"**只从中提取世界设定，不要保留走向**）：\n{premise[:800]}")
    if synopsis:
        parts.append(f"故事梗概（同样只取其中的世界设定）：\n{synopsis[:600]}")
    if body.note.strip():
        parts.append(f"作者的额外要求：\n{body.note.strip()[:400]}")
    if not parts:
        return {"ok": False, "detail": "还没有可参考的信息（先填小说大概内容或故事梗概）"}

    sys_p = (
        "你是网文世界观编辑。根据给的信息，写出这个故事的「世界背景」。\n"
        "要写的是**世界长什么样**，不是**故事往哪走**。\n"
        "输出 JSON：\n"
        '{"一句话世界": "这个世界的根本处境（80字内）", '
        '"硬规则": ["世界不可违背的规则", "..."], '
        '"势力与地点": ["名称——它是什么", "..."]}\n'
        "硬规则给 2-5 条（世界的硬约束：什么不可能、什么有代价、什么稀缺）；"
        "势力与地点给 2-6 个（已有或可合理存在的关键地点与势力）。\n"
        "**禁止**写主角命运、剧情走向、结局、章节安排 —— 那些不属于背景。"
    )
    raw = _model_call("生成世界背景", lambda: provider.chat(sys_p, "\n\n".join(parts)))
    parsed = _safe_json(raw)
    normalized = normalize_background(parsed if isinstance(parsed, dict) else None)
    # 闸门：一句话世界 + 至少一条硬规则。少了就是「这不是背景组」，
    # 别让一个空壳子覆盖作者已经写好的内容。
    if not normalized.get("一句话世界") or not normalized.get("硬规则"):
        return {"ok": False,
                "detail": "AI 回了内容但不像一组世界背景（一句话世界 + 硬规则都要有）",
                "原文": (raw or "")[:2000]}
    return {"ok": True, "background": normalized}


@router.post("/{project_id}/power-system/tiers/generate")
def generate_tiers(
    project_id: int, body: TierGenerateRequest, db: Session = Depends(get_db)
) -> dict:
    """AI 生成档位分层（群像用；**只建议，不落库**）。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    provider = _provider_or_none()
    if provider is None:
        raise HTTPException(status_code=503, detail="还没有配置可用的模型渠道")

    from app.generation.power_system import normalize_power_system, systems_of
    from app.generation.power_system_gen import (
        build_tier_prompt, filter_tiers_by_bands, parse_tiers,
    )

    bible = _bible_of(proj)
    # 优先用页面传入的草稿：用户刚生成/手写完体系还没保存时，
    # 「生成档位分层」也应该能直接基于它工作，而不是报「还没有修炼体系」。
    systems = normalize_power_system({"体系": body.systems})["体系"] if body.systems else []
    if not systems:
        systems = systems_of(bible)
    if not systems:
        raise HTTPException(
            status_code=400,
            detail="页面和项目里都还没有体系：先「AI 生成体系」或手写一套，再生成分层",
        )
    prompt = build_tier_prompt(systems[0]) + (f"\n\n{body.note}" if body.note else "")
    raw = _model_call("生成档位分层", lambda: provider.chat("你为群像设计档位分层。", prompt))
    tiers = filter_tiers_by_bands(parse_tiers(raw), systems[0])
    if not tiers:
        return {"ok": False, "detail": "AI 没给出可用分层（可重试或改要求）"}
    return {"ok": True, "档位层": tiers}


@router.post("/{project_id}/cultivation")
def save_cultivation(
    project_id: int, body: CultivationSaveRequest, db: Session = Depends(get_db)
) -> dict:
    """保存某个角色的**修炼档案**（当前境界/天赋/瓶颈/路线/代价）。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="角色名不能为空")

    from app.generation.cultivation import attach_profile, normalize_profile

    profile = normalize_profile(body.profile)
    _upsert_card_field(db, proj, name, lambda card: attach_profile(card, profile))
    return {"ok": True, "name": name}


@router.post("/{project_id}/cultivation/plan")
def plan_cultivation_route(
    project_id: int, body: RoutePlanRequest, db: Session = Depends(get_db)
) -> dict:
    """AI 规划某个角色的修炼路线（**只建议，不落库**）。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    provider = _provider_or_none()
    if provider is None:
        raise HTTPException(status_code=503, detail="还没有配置可用的模型渠道")

    from app.generation.cultivation import (
        derive_situation, normalize_profile, plan_route, profile_of,
    )
    from app.generation.power_system import normalize_power_system, systems_of

    bible = _bible_of(proj)
    # 优先用页面草稿：体系/档案都还没保存时也能规划，不再报「还没有」。
    systems = normalize_power_system({"体系": body.systems})["体系"] if body.systems else []
    if not systems:
        systems = systems_of(bible)
    if not systems:
        raise HTTPException(
            status_code=400,
            detail="页面和项目里都还没有体系：先在「体系与分层」生成或保存一套，再规划路线",
        )

    name = (body.name or "").strip()
    # 角色卡是路线与「天赋/来历」的事实来源：即使档案还没保存，也带上卡片摘要。
    char_card: dict = {}
    saved_profile: dict = {}
    for c in (bible.get("characters") or []):
        if isinstance(c, dict) and str(c.get("name") or "").strip() == name:
            char_card = c.get("card") if isinstance(c.get("card"), dict) else {}
            saved_profile = profile_of(char_card)
            break
    profile = normalize_profile(body.profile) if body.profile else saved_profile
    # 允许空白档案：模型会按体系给出一个合理起点，结果仍是草稿。

    prompt_profile = dict(profile)
    brief = {
        k: char_card.get(k)
        for k in ("身份", "能力", "声纹", "量级")
        if isinstance(char_card, dict) and char_card.get(k)
    }
    if brief:
        prompt_profile["角色资料"] = brief

    route = _model_call(
        "规划修炼路线",
        lambda: plan_route(provider, prompt_profile, systems[0], raise_errors=True),
    )
    if not route:
        return {"ok": False, "detail": "AI 没给出可用路线（可重试或改要求）"}
    merged = {**profile, **route}
    return {
        "ok": True,
        "路线": route,
        "处境": derive_situation(merged, systems),
    }

class ScaleSaveRequest(StrictRequest):
    """`POST /api/projects/{id}/scale` 的请求体。"""

    name: str
    #: 量级信息（量级档 / 出手规模 / 压制）。
    scale: dict = {}


class ScaleGenerateRequest(StrictRequest):
    """`POST /api/projects/{id}/scale/generate` 的请求体。"""

    name: str
    note: str = ""


@router.get("/{project_id}/scale")
def get_scales(project_id: int, db: Session = Depends(get_db)) -> dict:
    """列出本项目所有角色的量级。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    bible = _bible_of(proj)
    from app.generation.power_scale import resolve_scale
    from app.generation.power_system import systems_of

    systems = systems_of(bible)
    out = []
    for c in (bible.get("characters") or []):
        if not isinstance(c, dict) or not c.get("name"):
            continue
        card = c.get("card") if isinstance(c.get("card"), dict) else {}
        out.append({
            "name": c.get("name"),
            "role": c.get("role") or "",
            "scale": resolve_scale(card, systems),
        })
    return {"characters": out}


@router.post("/{project_id}/scale")
def save_scale(
    project_id: int, body: ScaleSaveRequest, db: Session = Depends(get_db)
) -> dict:
    """保存某个角色的**量级**（存在角色卡的 `card.量级` 下）。"""
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="角色名不能为空")

    from app.generation.power_scale import normalize_scale

    scale = normalize_scale(body.scale)
    _upsert_card_field(db, proj, name, lambda card: {**card, "量级": scale})
    return {"ok": True, "name": name}


@router.post("/{project_id}/scale/generate")
def generate_scale(
    project_id: int, body: ScaleGenerateRequest, db: Session = Depends(get_db)
) -> dict:
    """AI 帮角色定量级（**只建议，不落库**）。

    量级是**相对标尺**，不是绝对数值：判据是「他出手能造成什么后果」。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    provider = _provider_or_none()
    if provider is None:
        raise HTTPException(status_code=503, detail="还没有配置可用的模型渠道")

    from app.generation.power_scale_gen import build_scale_prompt, parse_scale

    bible = _bible_of(proj)
    name = (body.name or "").strip()
    char = {}
    for c in (bible.get("characters") or []):
        if isinstance(c, dict) and str(c.get("name") or "").strip() == name:
            char = dict(c)
            break
    if not char:
        raise HTTPException(status_code=404, detail="这个角色不存在")

    prompt = build_scale_prompt(char, bible, note=body.note or "")
    raw = _model_call("给角色定量级",
                      lambda: provider.chat("你在为小说角色定「量级」。", prompt))
    scale = parse_scale(raw)
    if not scale:
        return {"ok": False, "detail": "AI 没给出可用量级（可重试或改要求）"}
    return {"ok": True, "量级": scale}



# =========================================================================== #
# 叙事档案 · 角色个性 / 禁忌修复（批 6 残部 + 批 7 前置）
# =========================================================================== #
# 这 5 条端点是 `style/*` 校正链与 `persona.py` 的生产读点，缺了就会留下一堆
# 「搬了没人读」的模块。`_narrative_block` 在本分支还没有【角色声音词典】维度，
# 因此不传 `include_voice`（体检/预览要渲染的是**本分支真会发出去的那份**文本）。
class StyleNarrativeRepairRequest(StrictRequest):
    """`POST /api/projects/{id}/style-narrative/repair` 的请求体。

    体检说「档案的禁用词与档案正文自相矛盾」，产品里却没地方让人动手 ——
    这个请求体就是那个地方。

    继承 `StrictRequest`：拼错字段名立刻 422，而不是静默按默认值改档案。
    """

    #: 要处理的禁用词（必须是档案禁用清单里的词）。
    word: str
    #: 修法：`remove_word`（删词，默认）/ `drop_rule`（删掉那条规则）/ `unban`（从清单里去掉）。
    mode: str = "remove_word"
    #: True = 只返回「将要改什么」，**不落库**（前端先给人看）。
    preview: bool = False


# ====================================================================
# 角色个性：人写 + AI 帮着完善（2026-10-28）
# ====================================================================


class PersonaSaveRequest(StrictRequest):
    """`POST /api/projects/{id}/style-narrative/personas` 的请求体。"""

    #: 角色名（要改的那个角色）。
    name: str
    #: 用户写的个性档案（四个字段的子集；给空串表示清空这个角色的个性）。
    persona: dict


class PersonaCompleteRequest(StrictRequest):
    """`POST /api/projects/{id}/style-narrative/personas/complete` 的请求体。"""

    #: 角色名。
    name: str
    #: 用户已经写好的部分（可选）——AI 只能在它**后面**补充。
    persona: dict = {}
    #: 用户的额外要求（可选，如「我想让他更冷一点」）。
    note: str = ""


@router.get("/{project_id}/style-narrative/personas")
def list_personas(project_id: int, db: Session = Depends(get_db)) -> dict:
    """列出本项目所有角色的个性档案（含来源标记）。

    来源：`model`=合成圣经时模型给的；`derived`=从已写正文反推的；
    `user`=用户自己写的（**受保护**：反推不会覆盖它）。
    """
    from app.generation.persona import list_project_personas

    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    payload = list_project_personas(proj)
    return {"items": payload["items"], "has_bible": payload["has_bible"]}


@router.post("/{project_id}/style-narrative/personas",
             dependencies=[Depends(_legacy_engine_guard)])
def save_persona(
    project_id: int, body: PersonaSaveRequest, db: Session = Depends(get_db)
) -> dict:
    """保存**用户写的**角色个性（只动 persona，不碰 name/role/motivation）。

    落库后标 `来源=user` ⇒ 之后的「从正文反推」不会覆盖它。
    """
    from app.generation.persona import save_persona as _save

    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    saved = _save(db, proj, body.name, body.persona or {})
    if not saved:
        raise HTTPException(status_code=404, detail="角色不存在，或没有可保存的内容")
    return {"ok": True, "name": body.name, "persona": saved}


@router.post("/{project_id}/style-narrative/personas/complete",
             dependencies=[Depends(_legacy_engine_guard)])
def complete_persona(
    project_id: int, body: PersonaCompleteRequest, db: Session = Depends(get_db)
) -> dict:
    """AI 帮着完善角色个性 —— **只返回建议，不落库**。

    人写的内容优先：模型被要求只能在用户已写的内容**后面**补充，不得推翻；
    要不要采纳由用户在界面上点。采纳时调 `POST .../style-narrative/personas` 落库。
    """
    from app.generation.persona import complete_persona as _complete
    from app.llm.provider import get_llm_provider

    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    bible = proj.plot_bible
    if isinstance(bible, str):
        try:
            import json as _json

            bible = _json.loads(bible)
        except Exception:  # noqa: BLE001
            bible = {}
    if not isinstance(bible, dict):
        bible = {}
    character = None
    for c in (bible.get("characters") or []):
        if isinstance(c, dict) and str(c.get("name") or "") == str(body.name or ""):
            character = c
            break
    if character is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    provider = get_llm_provider()
    result = _complete(provider, character, body.persona or {}, body.note or "")
    if not result:
        return {"ok": False, "note": "没能给出建议（模型不可用或限流）—— 你写的内容不受影响"}
    return {"ok": True, "name": body.name, **result}

@router.get("/{project_id}/style-narrative/conflicts")
def style_narrative_conflicts(project_id: int, db: Session = Depends(get_db)) -> dict:
    """查这个项目的文风档案里有没有「禁用词与正文自相矛盾」（**只读**）。

    给界面用的轻量版：不调模型、不写库，只把冲突列出来。
    具体判据在 `app.style.narrative_conflicts`，与助手工具共用同一份实现。
    """
    from app.style.narrative_conflicts import analyze_project_conflicts

    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return analyze_project_conflicts(proj)


@router.post("/{project_id}/style-narrative/repair",
             dependencies=[Depends(_legacy_engine_guard)])
def repair_style_narrative(
    project_id: int,
    body: StyleNarrativeRepairRequest,
    db: Session = Depends(get_db),
) -> dict:
    """修文风档案里的禁用词冲突：体检报了，就能当场改。

    ## 为什么要有这个入口

    体检（`agents/prompt_audit.py`）发现「档案的禁用词与档案正文自相矛盾」时，
    原来的建议是「从档案规则里删掉这些词，或从禁用清单里去掉」——
    但产品里**没有改档案规则的接口**：只能重新提炼（一轮 ≈ 42 分钟 LLM）或换档案。
    「被告知了原因，却没有地方自己动手」—— 这就是「开箱即用」最大的实际卡点。

    ## 改的是谁

    改**项目当前应用的档案**（`projects.style_narrative`），
    **不动蒸馏库条目** —— 库条目是全局共享的，替别人改档案不是用户该做的事。

    ## 留痕

    改动记进档案的 `repair_history`（模式、词、维度、**改前原文**）。
    改动是「删除」，所以改前的原文就是回退所需的全部信息 ——
    不必另存整份档案（几十万字）。

    ## 自证

    落库后**重跑一次体检**并把结果一起返回：修好了就没有 conflict 了，
    没修好看得出来。不想改只想看 ⇒ `preview=true`（不落库）。
    """
    from app.style.forbidden_usage import REPAIR_MODE_LABELS, REPAIR_MODES, plan_repair

    if body.mode not in REPAIR_MODES:
        raise HTTPException(
            status_code=400,
            detail="修复方式只能是：" + " / ".join(
                REPAIR_MODE_LABELS[m] for m in REPAIR_MODES
            ),
        )
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    narrative = proj.style_narrative
    if not isinstance(narrative, dict) or not narrative.get("rules"):
        raise HTTPException(
            status_code=400,
            detail="这个项目还没有文风档案（或档案里没有规则）—— 先提炼或从文风档案库应用一份",
        )

    plan = plan_repair(narrative, body.word, body.mode)
    if plan is None:
        raise HTTPException(
            status_code=404,
            detail=f"档案里找不到「{body.word}」—— 没什么可修（换个词，或先看体检报告）",
        )

    payload: dict = {
        "ok": True,
        "mode": plan.mode,
        "word": plan.word,
        "applied": False,
        "changes": plan.changes,
    }

    if body.preview:
        payload["preview"] = True
        payload["message"] = f"将要改动 {plan.affected} 处（还没保存）"
        return payload

    repaired = plan.narrative
    history = repaired.get("repair_history")
    if not isinstance(history, list):
        history = []
    history.append({
        "at": datetime.now(timezone.utc).isoformat(),
        "mode": plan.mode,
        "word": plan.word,
        "changes": [{"dimension": c.get("dimension", ""), "before": c.get("before", "")}
                    for c in plan.changes],
    })
    repaired["repair_history"] = history[-20:]  # 只留最近 20 次
    proj.style_narrative = repaired
    db.commit()
    db.refresh(proj)

    payload["applied"] = True
    payload["message"] = f"已改动 {plan.affected} 处，并重新体检"

    # —— 自证：重跑体检，把结果一起返回 ——
    try:
        from app.agents.prompt_audit import run_prompt_audit

        report, _stats = run_prompt_audit(db, proj)
        issues = []
        for i in report.issues:
            issues.append({
                "id": getattr(i, "id", ""),
                "severity": getattr(i, "severity", ""),
                "title": getattr(i, "title", ""),
                "rule": getattr(i, "rule", ""),
                "suggestion": getattr(i, "suggestion", ""),
            })
        payload["audit"] = {
            "issues": issues,
            "errors": sum(1 for i in issues if i["severity"] == "error"),
            "warnings": sum(1 for i in issues if i["severity"] == "warn"),
        }
    except Exception as exc:  # noqa: BLE001 —— 体检失败不该把已落库的修复说成失败
        payload["audit"] = {"issues": [], "errors": 0, "warnings": 0,
                            "error": "体检没跑成，请稍后重试"}
    return payload


# ====================================================================
# 工序链（批 9）：状态随时重新评估 + 推进留痕
# ====================================================================


class WorkflowLogRequest(BaseModel):
    """POST /api/projects/{id}/workflow/log 请求体。"""

    step_id: str
    action: str
    detail: str = ""
    proposal_id: int | None = None


@router.get("/{project_id}/workflow")
def get_workflow(project_id: int, db: Session = Depends(get_db)) -> dict:
    """工序链状态：助理 agent 现在到哪一步、该做什么、卡在哪儿。

    状态是**每次重新评估**出来的（查库 + 跑只读规则），不是日志里的一句话 ——
    正文改过、提炼重跑过、提案批了，状态都会跟着变。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.agents.workflow import get_or_create_run, state_to_dict

    run = get_or_create_run(db, proj)
    return state_to_dict(db, proj, run)


@router.post("/{project_id}/workflow/log")
def log_workflow(
    project_id: int,
    body: WorkflowLogRequest,
    db: Session = Depends(get_db),
) -> dict:
    """记一笔工序推进（agent 做完一步读工序、或提出了一条待批提案时调用）。

    **它不执行任何写操作** —— 写动作一律走 proposal 审批闸门；
    这里只留痕，好让「走到哪一步」可追溯、可断点续跑。
    """
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    from app.agents.workflow import STEP_BY_ID, record, state_to_dict

    if body.step_id not in STEP_BY_ID:
        raise HTTPException(status_code=422, detail="这一步不存在（可能已更新）")
    run = record(db, proj, step_id=body.step_id, action=body.action,
                 detail=body.detail, proposal_id=body.proposal_id)
    return state_to_dict(db, proj, run)
