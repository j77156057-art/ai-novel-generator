# -*- coding: utf-8 -*-
"""语料入库后的自动蒸馏流水线。

用户口径（2026-12-11）：模型拿到语料后先清洗、打标签防止重复清洗，再用蒸馏
引擎自动生成维度卡/场景卡，不用后续人工补。

链路：

```
ingest_text（清洗 + content_hash 标签）
  → run_corpus_pipeline
    1. build_story_map          故事底图（确定性，零 LLM）
    2. ensure_scene_types       场景类型（模型发现 + BM25 验证）
    3. run_discovery_for_novels 维度候选 → 验证 → 自动采纳
    4. run_induction            书级规则卡（含场景 scope）
    5. fill_empty_scene_types   没有卡片的场景类型定向补卡
    6. fill_beat_cards         剧情节拍卡（5–7 步，高/低冲突场景验证）
    7. fill_empty_dimensions   其他维度缺口补卡（模型打分选正负例）
    8. prune_scene_types_by_usage 按生成端反馈淘汰低频类型（无反馈时不动）
    9. pipeline_json           状态落库，content_hash 不变则跳过
```

所有步骤失败都写 `pipeline_json.status=failed`，不静默；重新上传同一份文本
会复用已有语料（`ingest_text` 的 content_hash 去重），不会重复清洗。
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import NovelChunk, RawNovel, StyleRuleCard

logger = logging.getLogger(__name__)

#: 流水线版本；口径变化时递增，旧语料会被视为「需要重跑」。
PIPELINE_VERSION = "corpus-pipeline-1"
#: 就绪的最低规则精度（Phase 2）：低于该值的书即使 status=done 也不可用。
#: R71 实测 novel 12 precision=0.044（45 条只过 2 条），必须挡在生成之外。
MIN_RULE_PRECISION = 0.3

#: 这些状态视为「已排队/正在跑」，非 force 不重复启动。
BUSY_STATUSES = ("queued", "running")


def corpus_fingerprint(db: Session, novel: RawNovel) -> str:
    """语料内容指纹：优先用入库时算好的 content_hash，老语料按分片重算。"""
    if novel.content_hash:
        return str(novel.content_hash)
    digest = hashlib.sha256()
    rows = db.scalars(
        select(NovelChunk.text)
        .where(NovelChunk.novel_id == novel.id)
        .order_by(NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.id)
    ).yield_per(500)
    for text in rows:
        digest.update(str(text or "").encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()[:32]


def pipeline_status(db: Session, novel_id: int) -> dict:
    """读语料流水线状态；没有跑过返回 not_started。"""
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise ValueError(f"语料 {novel_id} 不存在")
    state = dict(novel.pipeline_json or {})
    state.setdefault("status", "not_started")
    state["novel_id"] = novel.id
    state["content_hash"] = novel.content_hash
    return state


def _save_state(db: Session, novel: RawNovel, **updates) -> dict:
    state = dict(novel.pipeline_json or {})
    state.update(updates)
    state["version"] = PIPELINE_VERSION
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    novel.pipeline_json = state
    db.commit()
    db.refresh(novel)
    return state


def _delete_scene_cards(db: Session, novel_id: int) -> int:
    """重新发现场景类型前清掉旧的定向补卡，避免引用已消失的类型。"""
    cards = db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id == 0,
            StyleRuleCard.card_id.like("scene_%"),
        )
    ).all()
    deleted = 0
    for card in cards:
        source = card.source if isinstance(card.source, dict) else {}
        try:
            card_novel = int(source.get("novel_id") or 0)
        except (TypeError, ValueError):
            card_novel = 0
        if card_novel == int(novel_id):
            db.delete(card)
            deleted += 1
    if deleted:
        db.commit()
    return deleted


def _purge_book_cards(db: Session, novel_id: int) -> int:
    """force 重跑前清掉该书的全部书级卡（手动卡除外），避免旧卡撞唯一键。

    2026-12-30 实测：已有分析结果的参考书 `force=True` 重跑时，
    旧 `weak` 节拍卡不会被各步骤的 force 清理覆盖，插入同 `card_id` 会撞
    `uq_rule_card_project_card` 唯一约束，整条 pipeline 失败。统一在这里
    按 `source.novel_id` 清掉所有书级卡（manual_ 卡是用户手建，保留）。
    """
    cards = db.scalars(
        select(StyleRuleCard).where(StyleRuleCard.project_id == 0)
    ).all()
    deleted = 0
    for card in cards:
        if card.card_id.startswith("manual_"):
            continue
        source = card.source if isinstance(card.source, dict) else {}
        try:
            card_novel = int(source.get("novel_id") or 0)
        except (TypeError, ValueError):
            card_novel = 0
        if card_novel == int(novel_id):
            db.delete(card)
            deleted += 1
    if deleted:
        db.commit()
    return deleted


def _active_cards_by_scene(db: Session, novel_id: int) -> dict[str, int]:
    cards = db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id == 0,
            StyleRuleCard.status == "active",
        )
    ).all()
    counts: dict[str, int] = {}
    for card in cards:
        source = card.source if isinstance(card.source, dict) else {}
        try:
            card_novel = int(source.get("novel_id") or 0)
        except (TypeError, ValueError):
            card_novel = 0
        if card_novel != int(novel_id):
            continue
        if not card.card_id.startswith(("ind_", "scene_")):
            continue
        for scene in ((card.scope or {}).get("scenes") or []):
            name = str(scene or "").strip()
            if name:
                counts[name] = counts.get(name, 0) + 1
    return counts


def _fill_empty_scene_types(
    db: Session, novel_id: int, provider, *, genre: str = "", max_fill: int = 3,
) -> list[dict]:
    """给「有场景、但没有 active 卡」的类型定向补卡，最多补 max_fill 个。"""
    from app.style.rule_induction import (
        _scene_type_scenes,
        induce_rules_for_scene_type,
    )
    from app.style.scene_types import load_scene_types

    types = load_scene_types(db, novel_id)
    counts = _active_cards_by_scene(db, novel_id)
    project = SimpleNamespace(id=0, genre=genre or "")
    filled: list[dict] = []
    for item in types:
        if counts.get(item.name):
            continue
        scenes = _scene_type_scenes(db, novel_id, item.name, types)
        if len(scenes) < 3:
            continue
        result = induce_rules_for_scene_type(
            db, project, novel_id, provider, item.name,
        )
        filled.append(result)
        if len(filled) >= max_fill:
            break
    return filled


def _run_corpus_pipeline_body(
    db: Session,
    novel_id: int,
    provider=None,
    *,
    force: bool = False,
    run_dimensions: bool = True,
    run_rules: bool = True,
    fill_scene_types: bool = True,
    max_fill: int = 3,
    fill_dimensions: bool = True,
    max_dimension_fills: int = 2,
    fill_beats: bool = True,
    auto_adopt_dimensions: bool = True,
    auto_split: bool = True,
    max_splits: int = 2,
    max_chapters: int = 20,
    run_voice_cards: bool = True,
    run_character_profiles: bool = True,
    run_lenses: bool = True,
    run_plot_structure: bool = True,
    run_forbidden: bool = True,
    enforce_card_evidence: bool = True,
) -> dict:
    """跑一本语料的自动蒸馏流水线（同步；调用方负责放到后台线程）。"""
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise ValueError(f"语料 {novel_id} 不存在")
    fingerprint = corpus_fingerprint(db, novel)
    if not novel.content_hash:
        novel.content_hash = fingerprint
        db.commit()
    state = dict(novel.pipeline_json or {})
    if (
        not force
        and state.get("fingerprint") == fingerprint
        and state.get("status") == "done"
    ):
        return {**state, "status": "skipped", "reason": "already_done"}
    # 手动 /process 会先把状态写 queued 再入队；queued 是「已受理、等本任务
    # 开始」，不是「已有别的任务在跑」。真正的并发在入口用 running 拦住。
    # 旧逻辑把 queued 也当 BUSY 返回 skipped，导致手动重跑/回填永远卡 queued。
    if not force and state.get("status") == "running":
        return {**state, "status": "skipped", "reason": "already_running"}

    if provider is None:
        from app.llm.routing import resolve_distill_provider

        provider = resolve_distill_provider()

    _save_state(
        db, novel,
        status="running",
        fingerprint=fingerprint,
        started_at=datetime.now(timezone.utc).isoformat(),
        error=None,
    )
    try:
        # —— 0. force 重跑：先清该书旧书级卡，避免旧 weak 卡撞唯一键 ——
        purged_cards = _purge_book_cards(db, novel_id) if force else 0
        if force:
            _save_state(db, novel, card_purge=purged_cards)

        # —— 1. 故事底图（确定性，零 LLM）——
        from app.style.story_map import build_story_map

        payload = build_story_map(db, novel_id)
        chapters = len(payload.get("chapters") or [])
        scenes = len(payload.get("scenes") or [])
        _save_state(
            db, novel,
            story_map={"chapters": chapters, "scenes": scenes},
        )

        # —— 1b. 书级笑点基线（确定性，零模型）——
        # R90 删掉项目级档案的 `audit_metrics` 后，生成侧
        # `_humor_rewrite_reason` 失去基准；这里把基线落进本书 pipeline_json，
        # 之后 `humor_baseline.for_project` 直接读回，不再每次从分片现算。
        # 失败只告警：基线是增强，不能阻断蒸馏流水线。
        try:
            from app.style.humor_baseline import from_chapters
            from app.style.rule_induction import _chapter_texts

            humor_baseline = from_chapters(_chapter_texts(db, novel_id))
            _save_state(db, novel, humor_baseline=humor_baseline)
        except Exception as exc:  # noqa: BLE001 —— 基线失败不影响主流程
            logger.warning("笑点基线计算失败 novel=%s: %s", novel_id, exc)

        # —— 2. 场景类型：重新发现，避免沿用旧题材的固定类型 ——
        from app.style.scene_types import ensure_scene_types

        if force or state.get("fingerprint") != fingerprint:
            _delete_scene_cards(db, novel_id)
        types = ensure_scene_types(db, novel_id, provider, force=True)
        splits: list[dict] = []
        if auto_split:
            try:
                from app.style.scene_types import (
                    auto_split_broad_types,
                    load_scene_types,
                )

                splits = auto_split_broad_types(
                    db, novel_id, provider, max_splits=max_splits,
                )
                types = load_scene_types(db, novel_id)
            except Exception as exc:  # noqa: BLE001 - 拆分是增强，不阻断主流程
                logger.warning("宽场景类型自动拆分失败 novel=%s: %s", novel_id, exc)
                splits = [{"error": f"{type(exc).__name__}: {str(exc)[:200]}"}]
        _save_state(
            db, novel,
            scene_types={
                "count": len(types),
                "names": [item.name for item in types],
                "splits": splits,
            },
        )

        # —— 3. 维度：发现 → 验证 → 自动采纳 ——
        dimensions: dict = {}
        if run_dimensions:
            try:
                from app.style.dimension_discovery import (
                    decide_candidate,
                    run_discovery_for_novels,
                    run_verification,
                )

                discovered = run_discovery_for_novels(
                    db, [novel_id],
                    max_chapters=max_chapters, max_novels=1,
                    provider=provider,
                )
                candidates = discovered.get("candidates") or []
                adopted: list[str] = []
                verified_count = 0
                for candidate in candidates:
                    if candidate.get("status") != "candidate":
                        continue
                    try:
                        verified = run_verification(
                            db, candidate["id"], provider=provider,
                        )
                    except Exception as exc:  # noqa: BLE001 - 单候选失败不阻断
                        logger.warning(
                            "维度验证失败 novel=%s candidate=%s: %s",
                            novel_id, candidate.get("id"), exc,
                        )
                        continue
                    if verified.get("status") == "verified":
                        verified_count += 1
                        if auto_adopt_dimensions:
                            decide_candidate(
                                db, candidate["id"], "adopt",
                                note="auto:corpus_pipeline",
                            )
                            adopted.append(str(verified.get("name") or ""))
                dimensions = {
                    "discovered": len(candidates),
                    "verified": verified_count,
                    "adopted": [name for name in adopted if name],
                }
            except Exception as exc:  # noqa: BLE001 - 维度是增强，不阻断场景/规则
                logger.warning("维度发现失败 novel=%s: %s", novel_id, exc)
                dimensions = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            _save_state(db, novel, dimensions=dimensions)

        # —— 4. 规则卡：按书长缩放对数 ——
        project = SimpleNamespace(id=0, genre=novel.genre or "")
        rules: dict = {}
        if run_rules:
            try:
                from app.style.rule_induction import run_induction

                n, pairs = (6, 5) if chapters <= 30 else (10, 9)
                result = run_induction(
                    db, project, novel_id, provider,
                    max_pairs=pairs, n_high=n, n_low=n,
                )
                rules = {
                    key: result.get(key)
                    for key in ("rules", "passed", "precision", "written")
                }
            except Exception as exc:  # noqa: BLE001 - 短书/语料不足时保留场景卡
                logger.warning("规则归纳失败 novel=%s: %s", novel_id, exc)
                rules = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            _save_state(db, novel, rules=rules)

        # —— 5. 空场景类型定向补卡 ——
        filled: list[dict] = []
        if fill_scene_types:
            try:
                filled = _fill_empty_scene_types(
                    db, novel_id, provider,
                    genre=novel.genre or "", max_fill=max_fill,
                )
            except Exception as exc:  # noqa: BLE001 - 补卡是增强，不阻断主产物
                logger.warning("空场景补卡失败 novel=%s: %s", novel_id, exc)
                filled = [{"error": f"{type(exc).__name__}: {str(exc)[:200]}"}]
            _save_state(db, novel, scene_fill=filled)

        # —— 6. 剧情节拍卡：专用 prompt 提取 5–7 步，再补其他维度缺口 ——
        beat_fill: dict = {}
        if fill_beats:
            try:
                from app.style.rule_induction import fill_beat_cards

                beat_fill = fill_beat_cards(
                    db, project, novel_id, provider,
                )
            except Exception as exc:  # noqa: BLE001 - 补卡是增强，不阻断主产物
                logger.warning("剧情节拍卡失败 novel=%s: %s", novel_id, exc)
                beat_fill = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            _save_state(db, novel, beat_fill=beat_fill)

        dimension_fill: list[dict] = []
        if fill_dimensions:
            try:
                from app.style.rule_induction import fill_empty_dimensions

                dimension_fill = fill_empty_dimensions(
                    db, project, novel_id, provider,
                    max_dims=max_dimension_fills,
                )
            except Exception as exc:  # noqa: BLE001 - 补卡是增强，不阻断主产物
                logger.warning("维度缺口补卡失败 novel=%s: %s", novel_id, exc)
                dimension_fill = [
                    {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
                ]
            _save_state(db, novel, dimension_fill=dimension_fill)

        # —— 6.5 规则卡证据门禁（P1）：无证据/不可定位的卡降级 weak ——
        card_evidence: dict = {}
        if enforce_card_evidence:
            try:
                from app.style.card_quality import enforce_card_evidence as _enforce

                card_evidence = _enforce(db, novel_id)
            except Exception as exc:  # noqa: BLE001 - 门禁失败不阻断主产物
                logger.warning("规则卡证据门禁失败 novel=%s: %s", novel_id, exc)
                card_evidence = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            _save_state(db, novel, card_evidence=card_evidence)

        # —— 7. 低频场景类型：按已有 hit/miss 反馈自动淘汰（没有反馈就跳过）——
        pruned: list[dict] = []
        try:
            from app.style.scene_types import prune_scene_types_by_usage

            pruned = prune_scene_types_by_usage(db, novel_id)
        except Exception as exc:  # noqa: BLE001 - 淘汰是增强，不阻断主产物
            logger.warning("低频场景类型淘汰失败 novel=%s: %s", novel_id, exc)
            pruned = [{"error": f"{type(exc).__name__}: {str(exc)[:200]}"}]
        _save_state(db, novel, scene_prune=pruned)

        # —— 8. 人物声纹卡（L2 声纹，2026-12-30 补）——
        # 旧引擎的人声纹由 `style_narrative.characters` 提供；新引擎此前只有
        # 规则卡与场景类型，缺少「人物怎么说话」。`StyleVoiceCard` 是独立可复用的
        # 书级产物（台词样本/口头禅/句长），生成时经 `_voice_card_block` 注入，
        # 与写法卡独立。失败不阻断主产物。
        voice_cards: dict = {}
        if run_voice_cards:
            try:
                from app.style.voice_cards import build_voice_cards_for_novel

                voice_cards = build_voice_cards_for_novel(
                    db, novel_id, force=force, provider=provider,
                )
            except Exception as exc:  # noqa: BLE001 - 声纹卡是增强，不阻断主产物
                logger.warning("人物声纹卡失败 novel=%s: %s", novel_id, exc)
                voice_cards = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            _save_state(db, novel, voice_cards=voice_cards)

        # —— 9. 人物写作档案（L2，2026-12-30 补）——
        # 旧引擎由 `style_narrative.characters` 提供；新引擎复用同一套抽取
        # （`_extract_character_profiles`），存独立表 `StyleCharacterProfile`，
        # 生成时按「项目人物同名」注入。角色名单取第 8 步的声纹卡（已归一化）。
        character_profiles: dict = {}
        if run_character_profiles:
            try:
                from app.style.character_profile_store import (
                    build_character_profiles_for_novel,
                )

                character_profiles = build_character_profiles_for_novel(
                    db, novel_id, force=force, provider=provider,
                )
            except Exception as exc:  # noqa: BLE001 - 人物档案是增强，不阻断主产物
                logger.warning("人物写作档案失败 novel=%s: %s", novel_id, exc)
                character_profiles = {
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                }
            _save_state(db, novel, character_profiles=character_profiles)

        # —— 10. 镜头档案（书级，2026-12-30 补）——
        # 旧引擎的镜头档案是项目级产物（`projects.narrative_lenses`），由项目自费
        # 跑全本蒸馏；新引擎改为书级复用 + 生成后在线进化（无离线成对验证）。
        narrative_lenses: dict = {}
        if run_lenses:
            try:
                from app.style.lens_library import build_lenses_for_novel

                narrative_lenses = build_lenses_for_novel(
                    db, novel_id, force=force, provider=provider,
                )
            except Exception as exc:  # noqa: BLE001 - 镜头档案是增强，不阻断主产物
                logger.warning("镜头档案失败 novel=%s: %s", novel_id, exc)
                narrative_lenses = {
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                }
            _save_state(db, novel, narrative_lenses=narrative_lenses)

        # —— 11. 章纲结构参考（书级，2026-12-30 补）——
        # 确定性节奏统计（story_map 标签，零调用）+ 1 次结构化编排卡；
        # 规划层 `plot_structure.for_project` 在项目没有旧 style_narrative 时读它。
        plot_structure: dict = {}
        if run_plot_structure:
            try:
                from app.style.structure_library import build_plot_structure_for_novel

                plot_structure = build_plot_structure_for_novel(
                    db, novel_id, force=force, provider=provider,
                )
            except Exception as exc:  # noqa: BLE001 - 结构参考是增强，不阻断主产物
                logger.warning("章纲结构参考失败 novel=%s: %s", novel_id, exc)
                plot_structure = {
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                }
            _save_state(db, novel, plot_structure=plot_structure)

        # —— 12. 反向禁忌（书级，2026-12-30 补）——
        # 旧引擎 `style_narrative.forbidden` 由旧蒸馏逐片产出；新引擎抽 3 章、
        # 一次调用产出四维禁忌词，生成侧由 `_style_forbidden` 统一取用。
        forbidden: dict = {}
        if run_forbidden:
            try:
                from app.style.forbidden_library import build_forbidden_for_novel

                forbidden = build_forbidden_for_novel(
                    db, novel_id, force=force, provider=provider,
                )
            except Exception as exc:  # noqa: BLE001 - 禁忌是增强，不阻断主产物
                logger.warning("反向禁忌失败 novel=%s: %s", novel_id, exc)
                forbidden = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            _save_state(db, novel, forbidden=forbidden)

        return _save_state(
            db, novel,
            status="done",
            fingerprint=fingerprint,
            finished_at=datetime.now(timezone.utc).isoformat(),
            error=None,
        )
    except Exception as exc:  # noqa: BLE001 - 失败必须落状态，不能静默
        db.rollback()
        novel = db.get(RawNovel, novel_id)
        if novel is not None:
            _save_state(
                db, novel,
                status="failed",
                error=f"{type(exc).__name__}: {str(exc)[:500]}",
                failed_at=datetime.now(timezone.utc).isoformat(),
            )
        raise


def _pipeline_usage(db: Session, source: str, started_at) -> dict:
    """按来源 + 起始时间聚合一本书 pipeline 期间的真实 LLM 用量。"""
    from sqlalchemy import func

    from app.models import LlmUsageEvent

    since = started_at.replace(tzinfo=None) if started_at.tzinfo else started_at
    row = db.query(
        func.count(LlmUsageEvent.id),
        func.coalesce(func.sum(LlmUsageEvent.total_tokens), 0),
    ).filter(
        LlmUsageEvent.source == source,
        LlmUsageEvent.created_at >= since,
    ).one()
    return {"calls": int(row[0] or 0), "total_tokens": int(row[1] or 0)}


def run_corpus_pipeline(
    db: Session,
    novel_id: int,
    provider=None,
    *,
    force: bool = False,
    run_dimensions: bool = True,
    run_rules: bool = True,
    fill_scene_types: bool = True,
    max_fill: int = 3,
    fill_dimensions: bool = True,
    max_dimension_fills: int = 2,
    fill_beats: bool = True,
    auto_adopt_dimensions: bool = True,
    auto_split: bool = True,
    max_splits: int = 2,
    max_chapters: int = 20,
    run_voice_cards: bool = True,
    run_character_profiles: bool = True,
    run_lenses: bool = True,
    run_plot_structure: bool = True,
    run_forbidden: bool = True,
    enforce_card_evidence: bool = True,
) -> dict:
    """公开入口：跑一本语料的自动蒸馏流水线，并记录真实模型用量。

    Round48：旧口径 `pipeline.usage` 恒 null（模型调用没有归属计量）。这里用
    `usage_scope(project_id=0, source="corpus_pipeline:<novel>")` 包住整轮，
    结束后按来源 + 起始时间聚合 `llm_usage_events`，写回
    `raw_novels.pipeline_json.usage`。计量是旁路：聚合失败不影响主流程。
    """
    from app.llm.metering import usage_scope

    started_at = datetime.now(timezone.utc)
    source = f"corpus_pipeline:{int(novel_id)}"
    with usage_scope(project_id=0, source=source):
        result = _run_corpus_pipeline_body(
            db, novel_id, provider, force=force,
            run_dimensions=run_dimensions, run_rules=run_rules,
            fill_scene_types=fill_scene_types, max_fill=max_fill,
            fill_dimensions=fill_dimensions,
            max_dimension_fills=max_dimension_fills,
            fill_beats=fill_beats, auto_adopt_dimensions=auto_adopt_dimensions,
            auto_split=auto_split, max_splits=max_splits,
            max_chapters=max_chapters, run_voice_cards=run_voice_cards,
            run_character_profiles=run_character_profiles,
            run_lenses=run_lenses, run_plot_structure=run_plot_structure,
            run_forbidden=run_forbidden,
            enforce_card_evidence=enforce_card_evidence,
        )
    payload = dict(result or {})
    try:
        payload["usage"] = _pipeline_usage(db, source, started_at)
    except Exception:  # noqa: BLE001 —— 计量是旁路，失败不影响结果
        logger.warning("pipeline 用量聚合失败 novel=%s", novel_id, exc_info=True)
        payload.setdefault("usage", None)
    if payload.get("status") == "done":
        try:
            novel = db.get(RawNovel, novel_id)
            if novel is not None:
                payload = _save_state(db, novel, usage=payload["usage"])
        except Exception:  # noqa: BLE001
            logger.warning("pipeline 用量写回失败 novel=%s", novel_id, exc_info=True)
    return payload


def corpus_engine_ready(db: Session, project) -> bool:
    """新蒸馏引擎是否已产出可供生成使用的书级规则卡。

    就绪判据：项目引用的至少一本书已跑完 `corpus_pipeline`，且该书有
    active 的 `project_id=0` 规则卡（`ind_`/`scene_`/`beat_`/`dim_`）。
    只看 pipeline_json.status=done 不够：单步失败也会标 done；只看「有卡」
    也可能拿到旧版本卡，所以两者同时满足。旧 `style_narrative` 仍是优先
    兼容路径（见 generation.engine._require_distill_ready）。
    """
    from app.models import RawNovel, StyleRuleCard

    ids: list[int] = []
    for value in (getattr(project, "reference_novel_ids", None) or []):
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            continue
    if not ids:
        return False
    ready_books: set[int] = set()
    for nid in ids:
        novel = db.get(RawNovel, nid)
        if novel is None:
            continue
        state = novel.pipeline_json if isinstance(novel.pipeline_json, dict) else {}
        if str(state.get("status") or "") not in ("done", "skipped"):
            continue
        # Phase 2：规则精度太低的书不算就绪（R71 novel 12 0.044）。
        precision = (state.get("rules") or {}).get("precision") \
            if isinstance(state.get("rules"), dict) else None
        try:
            if precision is not None and float(precision) < MIN_RULE_PRECISION:
                continue
        except (TypeError, ValueError):
            pass
        ready_books.add(nid)
    if not ready_books:
        return False
    cards = db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id == 0,
            StyleRuleCard.status == "active",
        )
    ).all()
    for card in cards:
        source = card.source if isinstance(card.source, dict) else {}
        try:
            nid = int(source.get("novel_id") or 0)
        except (TypeError, ValueError):
            continue
        if nid in ready_books:
            return True
    return False


def corpus_engine_preferred(db: Session, project) -> bool:
    """新引擎是否应**压过**旧 `style_narrative`（Phase 1 灰度）。

    条件：配置 `prefer_corpus_engine=true` **且** 项目的参考书达到
    `corpus_engine_ready`。默认 false：旧路径行为不变。
    """
    try:
        from app.config import settings
    except Exception:  # noqa: BLE001 —— 配置不可读时按旧路径
        return False
    if not bool(getattr(settings, "prefer_corpus_engine", False)):
        return False
    try:
        return corpus_engine_ready(db, project)
    except Exception:  # noqa: BLE001 —— 判据失败按旧路径
        return False
