# -*- coding: utf-8 -*-
"""自动返修：确定性修复 → 诊断 → 模型定向重写 → 验收 → 回滚/落库。

这是「让平台自己修」的编排层，不重复实现任何既有能力：

- 确定性修复：``app.style.deterministic_repair``（标点 / 双人同段 / 引号）；
- 诊断与指令：``app.style.repair.build_repair_plan``（含硬伤 + 文风指标）；
- 模型重写：``/api/assistant/invoke-generation`` 的服务函数（快照 / 回滚 /
  AgentRun 审计 / KG 重建都在那边）；
- 验收：``app.style.repair_accept.evaluate_repair``，不达标就回滚到改前。

所有步骤都按「确定性优先、模型其次、验收兜底」执行；确定性修复失败不影响
正文，模型失败只回传错误、已完成的确定性修复仍然保留。
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.generation.repetition import (
    analyze_length,
    analyze_repetition,
    analyze_summary_style,
    quality_payload,
)
from app.models import Generation, Project
from app.schemas import StrictRequest
from app.style.consistency import (
    active_gate_limits,
    generation_gate,
    merge_ultra_short_dialogue,
)
from app.style.deterministic_repair import (
    bible_character_names,
    deterministic_repair,
    normalize_pronoun_speaker,
)
from app.style.repair import build_repair_plan
from app.style.repair_accept import evaluate_repair, text_snapshot

logger = logging.getLogger("router.auto_repair")

router = APIRouter(prefix="/api/projects", tags=["auto-repair"])


class AutoRepairBody(StrictRequest):
    """自动返修请求。

    - ``apply_deterministic``：是否先落确定性修复（标点/拆段/引号）；
    - ``use_model``：确定性修复后仍有问题（口头禅/数字/文风偏离）时，
      是否调模型做定向重写。两项都关 = 只体检不动正文。
    """

    apply_deterministic: bool = True
    use_model: bool = True


def _max_chars(project: Project) -> int:
    value = getattr(project, "generation_length", None)
    try:
        return int(value) if value else 4000
    except (TypeError, ValueError):
        return 4000


def _stamp_quality(
    target: Generation,
    text: str,
    max_chars: int,
    extra: dict,
    gate_limits: dict[str, dict[str, float]] | None = None,
    *,
    db: Session | None = None,
    project: Project | None = None,
) -> None:
    """确定性路径没有经过引擎，这里补一份与引擎同口径的质量结论。

    `continuity_check` 必须重算：返修改了正文，旧结论已失效；而**不写**这个
    字段会让 `_quality_brief` 读到空 dict、把 `continuity_high` 记成 0——
    原本有 high 冲突的章返修后会被助理误判为「连续性没问题」。
    """
    from app.generation.engine import _chapter_length_cap_enabled

    quality = quality_payload(
        analyze_repetition(text),
        length=analyze_length(text, max_chars, is_rewrite=True),
        summary_style=analyze_summary_style(text),
    )
    # 与生成链路同口径：整章不卡字数时超字数只留痕，不判 passed=False。
    quality["style_gate"] = generation_gate(
        text, max_chars, gate_limits=gate_limits,
        enforce_length=_chapter_length_cap_enabled(),
    )
    if db is not None and project is not None:
        try:
            from app.generation.engine import _chapter_ordinal, _run_continuity_check

            chapter = _chapter_ordinal(target.chapter_range)
            check = _run_continuity_check(
                db, project, text, chapter,
                before_segment=target.segment_no,
            )
            if check is not None:
                quality["continuity_check"] = check
        except Exception as exc:  # noqa: BLE001 —— 连续性重算失败不阻断返修
            logger.warning("返修后连续性重算失败：%s", exc)
    quality["auto_repair"] = extra
    target.quality_json = json.dumps(quality, ensure_ascii=False)


@router.post("/{project_id}/segments/{segment_no}/auto-repair")
def auto_repair_segment(
    project_id: int,
    segment_no: int,
    body: AutoRepairBody | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """一键自动返修一段正文（HTTP 入口：自己占项目级生成租约）。"""
    from app.generation.inflight import end, try_begin

    if not try_begin(project_id):
        raise HTTPException(
            status_code=409,
            detail="该项目已有生成在进行中；请等当前生成结束后再试"
                   "（同一项目不允许并发生成）",
        )
    try:
        return run_auto_repair(project_id, segment_no, body, db)
    finally:
        end(project_id)


def run_auto_repair(
    project_id: int,
    segment_no: int,
    body: AutoRepairBody | None,
    db: Session,
) -> dict:
    """返修实现体：**不占租约**，调用方必须已持有项目级租约。

    两个调用方：HTTP 路由（上面那个，自己占租约）与作者编排的正文返修
    （`app.agents.author._auto_repair_body`，作者任务已持有租约）。
    """
    body = body or AutoRepairBody()
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")

    target = db.scalars(
        select(Generation).where(
            Generation.project_id == project_id,
            Generation.segment_no == segment_no,
        )
    ).first()
    if target is None:
        raise HTTPException(status_code=404, detail=f"第 {segment_no} 段不存在")

    max_chars = _max_chars(project)
    # 与生成链路同一套判罚带：有参考语料就现推，没有退回常量带。
    try:
        from app.generation.engine import _apply_gate_limits

        gate_limits = (_apply_gate_limits(db, project, seg_no=segment_no) or {}).get(
            "chapter_limits"
        )
    except Exception as exc:  # noqa: BLE001 —— 推导失败不阻断返修
        logger.warning("自动返修推导闸门带失败，用当前生效值：%s", exc)
        gate_limits = None
    if not gate_limits:
        gate_limits = active_gate_limits()
    before_text = target.text or ""
    from app.generation.engine import _chapter_length_cap_enabled

    enforce_length = _chapter_length_cap_enabled()
    before = text_snapshot(
        before_text, max_chars, gate_limits, enforce_length=enforce_length)

    # ---- 1. 确定性修复（不调模型）----
    det_text, det_info = deterministic_repair(before_text)
    # 称呼一致性：段首「对方/那人」在有唯一具名角色的场景里换回名字。
    det_text, pronoun = normalize_pronoun_speaker(
        det_text, bible_character_names(project))
    det_info["pronoun_speaker"] = pronoun
    if pronoun.get("changed"):
        det_info["changed"] = True
    # 极短纯对白段：按当前闸门上限确定性并段（超过上限才并，降到上限即停）。
    # 与生成链路同一规则，让存量段不用重写也能修掉硬违规。
    ultra_row = gate_limits.get("极短纯对白段占比") or {}
    try:
        ultra_max = float(ultra_row.get("max") or 0.0)
    except (TypeError, ValueError):
        ultra_max = 0.0
    det_text, ultra_info = merge_ultra_short_dialogue(
        det_text,
        names=bible_character_names(project),
        allow_dialogue_merge=getattr(project, "work_type", "") != "short",
        require_zero=ultra_max <= 0,
        force_ratio=ultra_max if ultra_max > 0 else None,
    )
    det_info["ultra_short_merge"] = ultra_info
    if ultra_info.get("merged"):
        det_info["changed"] = True
    deterministic_applied = False
    if det_info.get("changed") and body.apply_deterministic:
        target.text = det_text
        # 旧质量结论是对旧正文算的，先清空；下面会按最终正文重写。
        target.quality_json = None
        # 正文已被机械改写：上一版的素材脚注不再描述这段正文。
        target.materials_json = None
        db.commit()
        db.refresh(target)
        deterministic_applied = True
    base_text = det_text if deterministic_applied else before_text

    # ---- 2. 诊断（确定性修复之后再诊断，已修掉的不会重复下发）----
    plan = build_repair_plan(
        base_text,
        project.style_profile if isinstance(project.style_profile, dict) else None,
        project.style_narrative if isinstance(project.style_narrative, dict) else None,
    )

    # ---- 3. 模型定向重写（只改命中的问题）----
    model_info: dict | None = None
    acceptance: dict | None = None
    rolled_back = False
    after_text = base_text
    keep_engine_quality = False

    if body.use_model and plan.get("ok") and plan.get("instruction"):
        from app.routers.assistant_generation import (
            AssistantInvokeGenerationRequest,
            _invoke_generation_impl,
        )

        request = AssistantInvokeGenerationRequest(
            project_id=project_id,
            action="regenerate_segment",
            segment_no=segment_no,
            max_chars=max_chars,
            instruction=plan["instruction"],
        )
        try:
            # 租约已由上层持有（HTTP 路由或作者编排），这里不能再占一次。
            result = _invoke_generation_impl(request, db, hold_lease=False)
            if not isinstance(result, dict):
                model_info = {
                    "used": False,
                    "error": "返修指令被判为局部改写，需要补充修改范围，未执行",
                }
            elif result.get("status") == "needs_clarification":
                model_info = {
                    "used": False,
                    "error": "返修指令被判为局部改写，需要补充修改范围，未执行",
                }
            else:
                db.refresh(target)
                after_text = target.text or ""
                acceptance = evaluate_repair(
                    base_text, after_text, max_chars, gate_limits,
                    enforce_length=enforce_length,
                )
                model_info = {
                    "used": True,
                    "snapshot_id": result.get("snapshot_id"),
                    "chars": result.get("chars"),
                    "answer": result.get("answer"),
                }
                if acceptance["ok"]:
                    keep_engine_quality = True
                elif result.get("snapshot_id"):
                    # 模型改坏了：退回确定性修复后的版本，保留机械修复成果。
                    from app.agents.dialog.rollback import rollback_snapshot

                    try:
                        rollback_snapshot(
                            db, project, int(result["snapshot_id"]), mode="text_only"
                        )
                        db.refresh(target)
                        after_text = target.text or ""
                        rolled_back = True
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("自动返修回滚失败：%s", exc)
                        model_info["rollback_error"] = str(exc)
        except Exception as exc:  # noqa: BLE001 —— 模型失败不推翻已完成的确定性修复
            logger.warning("自动返修模型重写失败：%s", exc)
            model_info = {"used": False, "error": str(exc)}

    # ---- 4. 收尾：质量结论与最终正文同源 ----
    if not keep_engine_quality:
        db.refresh(target)
        _stamp_quality(
            target,
            target.text or base_text,
            max_chars,
            {
                "deterministic": det_info,
                "deterministic_applied": deterministic_applied,
                "model": model_info,
                "acceptance": acceptance,
                "rolled_back": rolled_back,
            },
            gate_limits,
            db=db,
            project=project,
        )
        db.commit()
        db.refresh(target)
        after_text = target.text or base_text

    after = text_snapshot(
        after_text, max_chars, gate_limits, enforce_length=enforce_length)
    return {
        "ok": True,
        "project_id": project_id,
        "segment_no": segment_no,
        "generation_id": target.id,
        "changed": after_text != before_text,
        "deterministic_applied": deterministic_applied,
        "before": before,
        "after": after,
        "deterministic": det_info,
        "plan": {
            "ok": bool(plan.get("ok")),
            "summary": plan.get("summary"),
            "reason": plan.get("reason"),
            "issues": plan.get("issues") or [],
        },
        "model": model_info,
        "acceptance": acceptance,
        "rolled_back": rolled_back,
        "text": after_text,
    }
