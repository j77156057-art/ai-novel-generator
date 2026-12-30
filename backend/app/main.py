"""AI 小说生成器 · M1 数据层入口。"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import logging

from app.db import init_db, SessionLocal
from app import health as health_mod
from app.config import settings as app_settings
from app.log_redaction import install_secret_redaction
from app.security.auth import AuthMiddleware
from app.spa import mount_spa
from app.routers import auth as auth_router
from app.routers import novels
from app.routers import projects
from app.routers import generation
from app.routers import wizard
from app.routers import settings as settings_router
from app.routers import assistant as assistant_router
from app.routers import assistant_feedback as assistant_feedback_router
from app.routers import revision_studio
from app.routers import outline_room
from app.routers import story_plan
from app.routers import theatre
from app.routers import deslop as deslop_router
from app.routers import play as play_router
from app.routers import mode_packs as mode_packs_router
from app.routers import engine_workshop as engine_workshop_router
from app.routers import writing_packs as writing_packs_router
from app.routers import outline_proposal as outline_proposal_router
from app.routers import assistant_proposals as assistant_proposals_router
from app.routers import assistant_audit as assistant_audit_router
from app.routers import assistant_generation as assistant_generation_router
from app.routers import assistant_clean as assistant_clean_router
from app.routers import assistant_wizard as assistant_wizard_router
from app.routers import assistant_snapshot as assistant_snapshot_router
from app.routers import assistant_probe as assistant_probe_router
from app.routers import kg_v3 as kg_v3_router
from app.routers import digest as digest_router
from app.routers import roleplay as roleplay_router
from app.routers import assistant_action_proposals as assistant_action_proposals_router
from app.routers import assistant_attachments as assistant_attachments_router
from app.routers import assistant_memory as assistant_memory_router
from app.routers import chapter_outline as chapter_outline_router
from app.routers import drafts as drafts_router
from app.routers import rhythm as rhythm_router
from app.routers import timeline as timeline_router
from app.routers import story_cards as story_cards_router
from app.routers import foreshadow_ledger as foreshadow_ledger_router
from app.routers import style_repair as style_repair_router
from app.routers import auto_repair as auto_repair_router
from app.routers import writing_assist as writing_assist_router
from app.routers import materials as materials_router
from app.routers import web_search_settings as web_search_settings_router
from app.routers import genre_packs as genre_packs_router
from app.routers import outline_qa as outline_qa_router
from app.routers import diagnostics as diagnostics_router
from app.routers import story_graph as story_graph_router
from app.routers import usage as usage_router
from app.routers import eval_board as eval_board_router
from app.routers import authoriality as authoriality_router

# uvicorn 默认只配自己的 logger，不接管 root；不显式配置的话，模块里的
# logger.info（如向导里的角色增删）会被默认 WARNING 级别过滤掉，等于没记录。
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
# 日志兜底脱敏：厂商错误体可能回显 key，任何一处 logger 调用都可能把它带进
# 日志文件。逐个调用点去改不可维护，所以在 handler 层统一洗一遍。
install_secret_redaction()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # 启动时加载前端「模型设置」页持久化的 LLM 配置（覆盖 .env 默认值）
    with SessionLocal() as db:
        settings_router.load_persisted_llm_config(db)

    # —— LLM 路由启动记账（Round64）：把「实际生效」的渠道/模型打进日志 ——
    # 优先级：数据库「模型设置」> .env > providers.yaml 默认（见
    # `load_persisted_llm_config`）。以前只写 .env 的用户会误以为 env 生效，
    # 实际被数据库里的旧设置覆盖；启动时打一行，排障不用再猜。
    try:
        from app.config import settings as _llm_settings

        writer_cfg = _llm_settings.get_provider_config("writer")
        distiller_cfg = _llm_settings.get_provider_config("distiller")
        writer_label = "{}/{}".format(
            writer_cfg.get("provider") or _llm_settings.llm_provider or "local",
            writer_cfg.get("model") or _llm_settings.llm_model or "-",
        )
        # distiller 显式留空时 resolve_distill_provider 会回落 Writer，
        # 日志按回落后的真实链路写，避免「显示空 = 以为没模型」。
        if distiller_cfg.get("provider"):
            distiller_label = "{}/{}".format(
                distiller_cfg["provider"], distiller_cfg.get("model") or "-",
            )
        else:
            distiller_label = f"{writer_label}（未单独配置，回落 Writer）"
        logging.getLogger("app.llm").info(
            "启动 LLM 路由（数据库模型设置优先于 .env）：writer=%s；distiller=%s",
            writer_label, distiller_label,
        )
    except Exception as exc:  # noqa: BLE001 —— 记账失败不拖垮启动
        logging.getLogger(__name__).warning("LLM 路由启动记账失败（已忽略）：%s", exc)

    # —— 收割被中断的蒸馏后台任务 ——
    # 蒸馏跑在进程内的后台线程里（BackgroundTasks），服务重启/重载后线程没了、
    # 但它登记的 DistillRun 行还停在 running → 前端进度条永远转，且**零报错**。
    # 必须在 init_db() 之后（表要存在）、用独立 session（生命周期与请求无关）。
    # 放在自己的 try 里：收割失败不该拖垮整个启动（最坏结果是进度条又转起来）。
    try:
        from app.style.jobs import reap_stale_runs

        with SessionLocal() as db:
            reaped = reap_stale_runs(db)
        if reaped:
            logging.getLogger(__name__).info(
                "启动收割：%s 条蒸馏任务因服务重启被标记为失败", reaped
            )
    except Exception as exc:  # noqa: BLE001 —— 收割是增强，不是启动的前提
        logging.getLogger(__name__).warning("蒸馏任务启动收割失败（已忽略）：%s", exc)

    # —— KG 批抽启动恢复 ——
    # 批抽队列是内存态：进程退出后，上一进程 enqueue 的段只剩库里
    # status=running 的 AgentRun 行。启动时把 running 行按 Generation.text
    # 重新入队，否则它们会永远停在 running（以前只被统计成 stuck，捞不回来）。
    # 放在 init_db() 之后、用独立 session；失败不拖垮启动（恢复本身有日志留痕）。
    try:
        from app.kg.batch_worker import ensure_worker, recover_running
        from app.config import settings as _settings

        # 策略开关（默认关）：开 = 先「收割」再恢复 —— 上一进程遗留的 running 行
        # 直接标 failed（带 interrupted 标记）；关 = 交给 recover_running 重新入队。
        if getattr(_settings, "kg_reap_stale_on_startup", False):
            from app.kg.batch_worker import reap_stale_runs

            with SessionLocal() as db:
                reaped = reap_stale_runs(db)
            if reaped:
                logging.getLogger(__name__).warning(
                    "启动收割 KG 批抽：%s 条 running 行因服务重启被标记为失败", reaped
                )

        ensure_worker()
        with SessionLocal() as db:
            recovered = recover_running(db)
        if recovered["requeued"] or recovered["missing"]:
            logging.getLogger(__name__).warning(
                "启动恢复 KG 批抽：重入队 %s 段，正文缺失 %s 行",
                recovered["requeued"], len(recovered["missing"]),
            )
    except Exception as exc:  # noqa: BLE001 —— 恢复是增强，不是启动的前提
        logging.getLogger(__name__).warning("KG 批抽启动恢复失败（已忽略）：%s", exc)

    # —— canon 词表来源记账：启动时打一行「这批用哪份词表」 ——
    # 默认 legacy（行为不变）；cleaned 需要在 .env 里显式打开。
    # 读不到 cleaned 词表时 canon_source 自己降级 legacy 并 WARN，不会返回空表。
    try:
        from app.kg import canon_source
        from app.kg.shadow import canon_db

        canon_source.log_effective(
            logging.getLogger(__name__), path=canon_db(), prefix="启动 ",
        )
    except Exception as exc:  # noqa: BLE001 —— 记账失败不该拖垮启动
        logging.getLogger(__name__).warning("canon 来源记账失败（已忽略）：%s", exc)

    # —— 重写快照：收割「所有者已死」的在途行 ——
    # 多 worker 同时启动时，别的 worker 的 pending 还活着：只清 pid 不存在 /
    # 启动时刻对不上（pid 被复用）的行，绝不按「我刚启动」整批清。活着但
    # 心跳超时的行留给 409 + 显式接管（见 snapshot.py 模块 docstring）。
    # 顺手做一次保留策略清理（failed 超 24h）。
    try:
        from app.agents.dialog.snapshot import (
            purge_snapshots,
            reap_orphan_pending,
        )

        with SessionLocal() as db:
            reaped = reap_orphan_pending(db)
            purged = purge_snapshots(db)
        if reaped or purged["failed_deleted"] or purged["applied_deleted"]:
            logging.getLogger(__name__).info(
                "启动收割重写快照：无主 pending→failed %s 条，清理 failed %s / applied %s 条",
                reaped, purged["failed_deleted"], purged["applied_deleted"],
            )
    except Exception as exc:  # noqa: BLE001 —— 收割是增强，不是启动的前提
        logging.getLogger(__name__).warning("重写快照启动收割失败（已忽略）：%s", exc)
    # —— 素材调研后台 worker：启动恢复 ——
    # 与 KG 批抽同纪律：任务行在库里，线程重启后由心跳判断哪些要重捞；
    # 失败只告警，不拖垮启动（最坏结果是任务停在 queued，下次生成再触发）。
    try:
        from app.materials import worker as material_worker

        material_worker.ensure_worker()
        with SessionLocal() as db:
            recovered = material_worker.recover_running(db)
        if recovered["requeued"] or recovered["stale"]:
            logging.getLogger(__name__).info(
                "启动恢复素材调研：queued 重新入队 %s，过期 running 重排 %s",
                recovered["requeued"], recovered["stale"],
            )
    except Exception as exc:  # noqa: BLE001 —— 恢复失败不影响服务启动
        logging.getLogger(__name__).warning("素材调研 worker 启动失败（已忽略）：%s", exc)

    from app.generation.story_work import start as start_reviews
    stop_reviews = start_reviews(SessionLocal)
    try:
        yield
    finally:
        stop_reviews()
        # —— 停掉 KG 批抽线程 ——
        # 这三条线程（worker / 扫描 / 心跳）常驻，以前只起不停：同一进程里每进出
        # 一次 lifespan（服务重启、测试里的 `with TestClient(app)`）就多留一组
        # 消费者，持续从进程级内存队列取批，把别处刚排进去的队列抽空。停止放在
        # finally：启动期任何一步出错也不能把线程漏在后台。
        try:
            from app.kg.batch_worker import stop_worker

            stop_worker()
        except Exception as exc:  # noqa: BLE001 —— 停线程失败不掩盖退出本身
            logging.getLogger(__name__).warning(
                "停止 KG 批抽线程失败（已忽略）：%s", exc)
        try:
            from app.materials.worker import stop_worker as stop_material_worker

            stop_material_worker()
        except Exception as exc:  # noqa: BLE001 —— 停线程失败不掩盖退出本身
            logging.getLogger(__name__).warning(
                "停止素材调研线程失败（已忽略）：%s", exc)


app = FastAPI(title="AI 小说生成器 · M1–M4", lifespan=lifespan)


def _cors_origins() -> list[str]:
    """允许跨站携带 cookie 的来源（`APP_CORS_ORIGINS`，逗号分隔）。

    **留空 = 不放开跨站**：同源托管（前端产物由本进程发，或 Vite 代理 /api）时
    浏览器根本不发跨站请求，不需要 CORS。以前 `allow_origins=["*"]` 是「谁都能
    带着浏览器里的请求打进来」——私有化部署里这句必须收窄。
    """
    raw = str(getattr(app_settings, "app_cors_origins", "") or "")
    return [item.strip() for item in raw.split(",") if item.strip()]


_CORS_ORIGINS = _cors_origins()

# ⚠️ 中间件顺序：`add_middleware` 是 `insert(0)`，**后加的在外层**。
# 鉴权先加、CORS 后加 ⇒ 请求先过 CORS 再到鉴权：401 也会带上 CORS 头，
# 前端才能读到 `{"detail": "需要登录"}` 而不是一个被浏览器藏起来的错误。
app.add_middleware(AuthMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=bool(_CORS_ORIGINS),
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router.router)
app.include_router(novels.router)
app.include_router(projects.router)
app.include_router(generation.router)
app.include_router(kg_v3_router.router)
app.include_router(wizard.router)
app.include_router(settings_router.router)
app.include_router(assistant_router.router)
app.include_router(assistant_feedback_router.router)
app.include_router(revision_studio.router)
app.include_router(outline_room.router)
app.include_router(story_plan.router)
app.include_router(theatre.router)
app.include_router(deslop_router.router)
app.include_router(play_router.router)
app.include_router(mode_packs_router.router)
app.include_router(mode_packs_router.play_router)
app.include_router(engine_workshop_router.router)
app.include_router(writing_packs_router.router)
app.include_router(writing_packs_router.project_router)
app.include_router(outline_proposal_router.router)
# 第4 步：提案审批 / 应用 / 回滚。与 assistant_router 共用 /api/assistant 前缀，
# 两者路径无重叠（qa|diagnose vs proposals|versions|prompts）。
app.include_router(assistant_proposals_router.router)
# 第7 步：审核（audit-corpus|audit-kg|audit-generation）与调动生成
# （invoke-generation）。同样共用 /api/assistant 前缀，路径无重叠。
app.include_router(assistant_audit_router.router)
app.include_router(assistant_generation_router.router)
# 第10 步：语料正文清洗（clean-corpus —— 检测+模型复核，产出待批提案）。
app.include_router(assistant_clean_router.router)
# 对话式创作引导：/api/assistant/wizard/*（会话落库，复用既有蒸馏/大纲/生成链路）。
app.include_router(assistant_wizard_router.router)
# 重写快照的撤销入口：/api/assistant/snapshots/*（列表 / 单段回滚 / 整批回滚）。
app.include_router(assistant_snapshot_router.router)
# 模型能力实测：/api/assistant/probe-thinking + /probe-concurrency（只读，仅耗额度）。
app.include_router(assistant_probe_router.router)
# 全书摘要：项目级提交（POST /projects/{id}/digests）+ 书级查询/验收
# （GET /books/{novel_id}/digest[/verify]）。产物按书存，任务复用 distill_runs。
app.include_router(digest_router.router)
# 角色扮演：一问一答 + 角色名册 + 证据（批 8）。
app.include_router(roleplay_router.router)
# 助理动作提案审批（批 9）：/api/assistant/action-proposals/*。
app.include_router(assistant_action_proposals_router.router)
# 助理附件：/api/assistant/attachments/*（上传解析后交给附件对话）。
app.include_router(assistant_attachments_router.router)
# 助理长期记忆：/api/assistant/memories（查看 / 新增 / 删除）。
app.include_router(assistant_memory_router.router)
# 章纲写入/编辑：/api/projects/{id}/chapter-outline/*。
app.include_router(chapter_outline_router.router)
# 章纲质检：/api/projects/{id}/outline/qa/*（审计/去重/门禁/报告）。
app.include_router(outline_qa_router.router)
app.include_router(drafts_router.router)
# 时间线节点（B2）：/api/projects/{id}/timeline*。
app.include_router(timeline_router.router)
# 高潮密度蒸馏（B6）：/api/projects/{id}/rhythm/distill。
app.include_router(rhythm_router.router)
# 设定卡（人物/场景/道具）：/api/projects/{id}/story-cards，作者可增删改。
app.include_router(story_cards_router.router)
app.include_router(foreshadow_ledger_router.router)
app.include_router(style_repair_router.router)
app.include_router(auto_repair_router.router)
app.include_router(writing_assist_router.router)
app.include_router(materials_router.router)
app.include_router(web_search_settings_router.router)
# 自定义流派方法包：/api/genre-packs/*（研究草稿 / 保存 / 启停 / 删除）。
app.include_router(genre_packs_router.router)
app.include_router(diagnostics_router.router)
app.include_router(story_graph_router.router)
# 阶段 B · 成本看板：/api/usage/summary + /api/usage/config（Writer 计量与预算护栏）。
app.include_router(usage_router.router)
# 阶段 C · 评测/回归看板：/api/eval/runs（确定性指标 + 基线对比，不调模型）。
app.include_router(eval_board_router.router)
app.include_router(authoriality_router.router)


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.get("/healthz")
def healthz() -> dict:
    """进程是否旧于当前代码：`started_at >= build_time` 才是新代码。"""
    return health_mod.snapshot()


# 同源托管前端产物：**必须在所有 include_router 之后**注册（catch-all 会把
# 后面注册的路由吃掉）。产物目录不存在时不注册，开发/纯后端部署零变化。
mount_spa(app)
