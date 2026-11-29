"""作者草稿模式：自动保存、实时检查、三种补写、提交入库。

与 AI 生成的关系：

- 草稿不落 `generations`，直到用户点提交；
- 提交时写正文 + 段摘要 + 冻结段契约，但不自动跑 KG/摘要树/派生重建；
- 提交后的联合校验只出报告，不改正文、不阻断。

所有写正文的动作都要求 `revision` CAS，避免两个标签页互相覆盖。
"""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    ChapterDraft,
    ChapterDraftReview,
    Generation,
    GenerationSnapshot,
    Project,
    StoryCard,
    _utcnow,
)
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/projects", tags=["chapter-drafts"])


class DraftSaveIn(StrictRequest):
    text: str = ""
    revision: int = 0
    provenance: dict | None = None


class DraftCheckIn(StrictRequest):
    text: str = ""
    cursor: int | None = None


class DraftGhostIn(StrictRequest):
    text: str = ""
    cursor: int | None = None
    mode: str = "ai"
    #: 本次续写建议的字数上限；只能往小调（服务端有默认值与硬上限）。
    max_chars: int | None = None


class DraftSubmitIn(StrictRequest):
    text: str = ""
    revision: int = 0


def _require_project(db: Session, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return project


def _chapter_info(db: Session, project: Project, segment_no: int) -> tuple[str, int]:
    """本章标签与章号：已有段沿用原标签，否则按章节解析器推下一章。"""
    from app.generation.engine import _chapter_ordinal

    gen = db.scalar(
        select(Generation).where(
            Generation.project_id == project.id,
            Generation.segment_no == segment_no,
        )
    )
    if gen is not None and gen.chapter_range:
        chapter = _chapter_ordinal(gen.chapter_range) or segment_no
        return str(gen.chapter_range), int(chapter)
    try:
        from app.generation import chapter_labels

        plan = chapter_labels.resolve(db, project, None)
        return str(plan.get("label") or f"第{segment_no}章"), int(
            plan.get("chapter") or segment_no
        )
    except Exception:  # noqa: BLE001 —— 章号解析失败不阻断手写
        return f"第{segment_no}章", segment_no


def _draft_out(row: ChapterDraft | None, segment_no: int) -> dict:
    if row is None:
        return {
            "exists": False,
            "segment_no": segment_no,
            "text": "",
            "word_count": 0,
            "revision": 0,
            "status": "editing",
            "updated_at": None,
        }
    return {
        "exists": True,
        "id": row.id,
        "segment_no": row.segment_no,
        "chapter_no": row.chapter_no,
        "chapter_label": row.chapter_label,
        "text": row.text or "",
        "word_count": int(row.word_count or 0),
        "revision": int(row.revision or 0),
        "status": row.status,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _context(db: Session, project: Project, segment_no: int) -> dict:
    from app.generation.prompts import chapter_outline_entry
    from app.generation.draft_assist import load_user_habit

    label, chapter_no = _chapter_info(db, project, segment_no)
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    chars = []
    for char in (bible.get("characters") or []):
        if not isinstance(char, dict):
            continue
        card = char.get("card") if isinstance(char.get("card"), dict) else {}
        voice = card.get("声纹") if isinstance(card.get("声纹"), dict) else {}
        chars.append({
            "name": char.get("name"),
            "role": char.get("role"),
            "self_call": voice.get("自称"),
            "tone": voice.get("语气底色"),
            "banned": voice.get("禁用词") or [],
            "catchphrase": voice.get("口头禅") or [],
        })
    plotholes: list[dict] = []
    try:
        from app.kg.queries import get_reminders

        reminders = get_reminders(db, project.id)
        for item in (reminders.get("unresolved_plotholes") or [])[:12]:
            if isinstance(item, dict):
                plotholes.append({
                    "question": item.get("question"),
                    "source": item.get("source"),
                })
    except Exception:  # noqa: BLE001 —— 提醒读取失败不阻断写作
        pass
    items = [
        {"name": card.title, "kind": card.kind}
        for card in db.scalars(
            select(StoryCard).where(
                StoryCard.project_id == project.id,
                StoryCard.kind == "item",
                StoryCard.enabled.is_(True),
            )
        ).all()
    ]
    return {
        "segment_no": segment_no,
        "chapter_no": chapter_no,
        "chapter_label": label,
        "outline_entry": chapter_outline_entry(project.outline, chapter_no),
        "target_chars": int(project.generation_length or 3000),
        "characters": chars,
        "plotholes": plotholes,
        "items": items,
        "has_user_profile": load_user_habit(db, project.id) is not None,
        "has_generation": db.scalar(
            select(Generation.id).where(
                Generation.project_id == project.id,
                Generation.segment_no == segment_no,
            )
        ) is not None,
        "draft": _draft_out(
            db.scalar(select(ChapterDraft).where(
                ChapterDraft.project_id == project.id,
                ChapterDraft.segment_no == segment_no,
            )),
            segment_no,
        ),
    }


def _live_issues(db: Session, project: Project, text: str, chapter_no: int) -> dict:
    """实时检查：零 LLM，只返回可复现的问题与「该写什么」。"""
    from app.generation.prompts import chapter_outline_entry
    from app.style import stylometry

    issues: list[dict] = []
    count = len(text or "")
    if count < 200:
        return {
            "word_count": count,
            "issues": [],
            "beat": chapter_outline_entry(project.outline, chapter_no),
            "missing": [],
            "note": "正文还太短，先写出一段再体检。",
        }

    coll = stylometry.dialogue_colloquial_report(text)
    if coll.get("bookish_total"):
        issues.append({
            "kind": "bookish",
            "severity": "warn",
            "message": f"台词里有书面连接词 {coll['bookish_total']} 处",
            "insert_text": "",
        })
    nar = stylometry.narrative_repetition_report(text)
    if nar.get("subject_ba_max", 0) >= 6:
        issues.append({
            "kind": "subject_ba",
            "severity": "warn",
            "message": f"「主语+把」句式 {nar['subject_ba_max']} 次，读起来像流水账",
            "insert_text": "",
        })
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    chars = [c for c in (bible.get("characters") or []) if isinstance(c, dict)]
    missing = [
        str(c.get("name")) for c in chars
        if str(c.get("name") or "").strip() and str(c["name"]).strip() not in text
    ]
    for char in chars:
        card = char.get("card") if isinstance(char.get("card"), dict) else {}
        voice = card.get("声纹") if isinstance(card.get("声纹"), dict) else {}
        for word in (voice.get("禁用词") or [])[:4]:
            word = str(word or "").strip()
            if len(word) >= 2 and word in text:
                issues.append({
                    "kind": "ooc",
                    "severity": "warn",
                    "message": f"{char.get('name')} 的禁用词「{word}」出现了，注意别让人物走形",
                    "insert_text": "",
                })
    return {
        "word_count": count,
        "issues": issues,
        "beat": chapter_outline_entry(project.outline, chapter_no),
        "missing": missing[:8],
        "note": "",
    }


@router.get("/{project_id}/draft-context/{segment_no}")
def draft_context(
    project_id: int, segment_no: int, db: Session = Depends(get_db)
) -> dict:
    project = _require_project(db, project_id)
    return _context(db, project, segment_no)


@router.get("/{project_id}/drafts/{segment_no}")
def get_draft(
    project_id: int, segment_no: int, db: Session = Depends(get_db)
) -> dict:
    _require_project(db, project_id)
    row = db.scalar(select(ChapterDraft).where(
        ChapterDraft.project_id == project_id,
        ChapterDraft.segment_no == segment_no,
    ))
    return _draft_out(row, segment_no)


@router.put("/{project_id}/drafts/{segment_no}")
def save_draft(
    project_id: int, segment_no: int, body: DraftSaveIn,
    db: Session = Depends(get_db),
) -> dict:
    project = _require_project(db, project_id)
    row = db.scalar(select(ChapterDraft).where(
        ChapterDraft.project_id == project_id,
        ChapterDraft.segment_no == segment_no,
    ))
    if row is None:
        row = ChapterDraft(
            project_id=project_id, segment_no=segment_no,
            revision=0, status="editing",
        )
        db.add(row)
    elif int(body.revision) != int(row.revision or 0):
        raise HTTPException(
            status_code=409,
            detail={
                "message": "草稿已在别处更新，请重新载入后再保存。",
                "revision": int(row.revision or 0),
            },
        )
    label, chapter_no = _chapter_info(db, project, segment_no)
    row.chapter_label = label
    row.chapter_no = chapter_no
    row.text = body.text or ""
    row.word_count = len(row.text)
    row.revision = int(row.revision or 0) + 1
    row.provenance_json = (
        json.dumps(body.provenance, ensure_ascii=False)
        if body.provenance else row.provenance_json
    )
    row.updated_at = _utcnow()
    db.commit()
    db.refresh(row)
    return {
        "draft_id": row.id,
        "revision": row.revision,
        "word_count": row.word_count,
        "saved_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.post("/{project_id}/drafts/{segment_no}/live-check")
def live_check(
    project_id: int, segment_no: int, body: DraftCheckIn,
    db: Session = Depends(get_db),
) -> dict:
    project = _require_project(db, project_id)
    _label, chapter_no = _chapter_info(db, project, segment_no)
    return {
        "segment_no": segment_no,
        **_live_issues(db, project, body.text or "", chapter_no),
    }


def _strip_leading_break(text: str) -> str:
    """去掉补全开头的换行与段落缩进。

    行内补全必须紧贴作者最后那个字。模型仍会习惯性地「另起一段」——
    输出 `\\n` 或全角空格开头，前端渲染出来就成了新段落（实测踩过）。
    提示词已经明令禁止，这里再兜一道：只剥开头，不动正文内部。
    """
    body = text or ""
    while body and body[0] in "\r\n\u3000 \t":
        body = body[1:]
    return body


def _trim_ghost(text: str, limit: int) -> str:
    """把硬截断的续写收在句末：读起来是「写到这里」，不是「话没说完」。

    优先回退到句末标点；句末标点太靠前（< 60%）时退到分句标点，
    避免出现「拿手机拍」这种断在词中间的半句。
    """
    body = _strip_leading_break(text).strip()
    # 流式循环在 total >= limit 时 break，拼出来的长度**正好等于** limit，
    # 所以这里必须用 `<` 而不是 `<=`，否则句末回退永远走不到。
    if len(body) < limit:
        return body
    body = body[:limit]
    floor = int(limit * 0.6)
    cut = max(body.rfind(ch) for ch in "。！？…」”")
    if cut >= floor:
        return body[: cut + 1]
    clause = max(body.rfind(ch) for ch in "，；、：")
    if clause >= floor:
        return body[: clause + 1]
    return body


@router.post("/{project_id}/drafts/{segment_no}/ghost-stream")
def ghost_stream(
    project_id: int, segment_no: int, body: DraftGhostIn,
    db: Session = Depends(get_db),
):
    project = _require_project(db, project_id)
    _label, chapter_no = _chapter_info(db, project, segment_no)
    from app.generation.draft_assist import build_ghost_prompt, ghost_max_chars

    limit = ghost_max_chars(body.max_chars)
    system, user, used = build_ghost_prompt(
        db, project, body.text or "", body.mode or "ai",
        chapter_no=chapter_no, max_chars=limit,
    )

    def event_stream():
        from app.llm.provider import LocalFallbackLLMProvider, get_llm_provider

        provider = get_llm_provider()
        if provider is None or isinstance(provider, LocalFallbackLLMProvider):
            yield "data: " + json.dumps(
                {"type": "error", "message": "没有可用的模型渠道"}, ensure_ascii=False
            ) + "\n\n"
            return
        # 输出预算：中文约 1–1.5 token/字，再留一份给思考型模型的 reasoning。
        # 实测（2026-11-26，deepseek-v4.1-flash）：`thinking: disabled` 在这个渠道
        # **不生效**，reasoning 仍会吃掉 100–620 token；预算给 400 时出现过
        # 「reasoning 617 字、正文 6 字、finish_reason=length」的半截结果。
        # 所以预算按「正文 + 最坏情况思考」给足，真正的字数上限由下面的字符截断兜住。
        try:
            provider = provider.variant(
                thinking_off=True, max_tokens=max(1200, limit * 6)
            )
        except Exception:  # noqa: BLE001 —— 渠道不支持变体时退回原 provider
            pass

        def _collect() -> list[str]:
            """读一次流，返回正文片段（到 limit 就停，不再继续读）。"""
            parts: list[str] = []
            got = 0
            for chunk in provider.stream_chat(system, user):
                delta = chunk if isinstance(chunk, str) else (
                    chunk.get("text") or chunk.get("delta") or ""
                )
                if not delta:
                    continue
                text_delta = str(delta)
                if got + len(text_delta) > limit:
                    text_delta = text_delta[: max(0, limit - got)]
                if text_delta:
                    parts.append(text_delta)
                    got += len(text_delta)
                if got >= limit:
                    break
            return parts

        ghost_parts: list[str] = []
        try:
            ghost_parts = _collect()
            # 思考偶尔把预算吃光、正文一个字都没有：换一次更大的预算重试。
            # 只重试一次——再失败就如实报错，不无限烧 token。
            if not "".join(ghost_parts).strip():
                try:
                    provider = provider.variant(
                        thinking_off=True, max_tokens=max(2400, limit * 10)
                    )
                except Exception:  # noqa: BLE001
                    pass
                ghost_parts = _collect()
        except Exception as exc:  # noqa: BLE001
            yield "data: " + json.dumps(
                {"type": "error", "message": str(exc)}, ensure_ascii=False
            ) + "\n\n"
            return
        ghost_text = _trim_ghost("".join(ghost_parts), limit)
        if not ghost_text:
            yield "data: " + json.dumps(
                {"type": "error", "message": "模型这次没写出正文（思考占满了预算），请再试一次"},
                ensure_ascii=False,
            ) + "\n\n"
            return
        # 一次性下发完整建议：前端按 delta 逐字渲染没有意义（用户看不到打字机效果，
        # 反而多一层状态），直接给 done 更简单可靠。
        yield "data: " + json.dumps(
            {"type": "delta", "text": ghost_text}, ensure_ascii=False
        ) + "\n\n"
        yield "data: " + json.dumps(
            {
                "type": "done",
                "ghost": ghost_text,
                "profile_used": used,
                "max_chars": limit,
            },
            ensure_ascii=False,
        ) + "\n\n"

    return StreamingResponse(
        event_stream(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _write_snapshot(
    db: Session, project: Project, old: Generation, new_text: str,
    new_summary: Any, batch_id: str,
) -> None:
    from app.agents.dialog.snapshot import bible_hash, text_hash

    db.add(GenerationSnapshot(
        project_id=project.id,
        generation_id=old.id,
        segment_no=int(old.segment_no),
        batch_id=batch_id,
        operation="user_draft",
        status="applied",
        before_text=str(old.text or ""),
        after_text=new_text,
        before_summary=old.summary,
        after_summary=new_summary,
        # 手写提交会清空脚注（正文不是模型按素材写的）；快照记下原值，
        # 回滚时才能连脚注一起退回去。
        before_materials_json=old.materials_json,
        before_hash=text_hash(old.text),
        after_hash=text_hash(new_text),
        instruction="作者手写本章并提交",
        # 必须记下快照时点的设定指纹：回滚会拿它和当前 plot_bible 比对，
        # 留空（None）会让每次回滚都被判成「设定变过」而拒绝。
        bible_hash=bible_hash(project),
        finished_at=_utcnow(),
    ))


def _refresh_summary_after_submit(
    db: Session, project: Project, gen: Generation,
    segment_no: int, summary_text: str, *, overwrote: bool,
) -> None:
    """手写正文落库后，把摘要链对齐（不 commit，随主事务落）。

    为什么必须做：`Generation.summary` 只是**这一段**的摘要，前情注入读的是
    `project.summary_tree` / `project.summary`（`compose_prior` 走树）。只改
    `gen.summary` 会让下一次生成继续读到**旧正文的摘要**——手写内容等于没进前情。

    `overwrote=True`（覆盖了已有正文）时，再按「正文被改过」的既有口径打派生
    标记（与 `proposals.apply` 一致）：摘要树 L2/L3、KG、事实都过期了，需要走
    「派生重建」重算，重建前挡住生成。新写一段则与正常生成一致，只登记 L1，
    不打标记——否则每写一章都要先跑一次重建才能继续生成。
    """
    from app.generation.summary_tree import record_l1

    # 必须**深拷贝**：JSON 列只在整体赋值时判脏，浅拷贝后原地改内层 dict
    # 会被 SQLAlchemy 静默丢弃（engine._summary_tree 的注释记过这个坑）。
    tree = copy.deepcopy(project.summary_tree) if isinstance(
        project.summary_tree, dict
    ) else {}
    record_l1(tree, segment_no, summary_text)
    project.summary_tree = tree

    running = list(project.summary) if isinstance(project.summary, list) else []
    # 段号可能不是连续追加（改的是中间某段）：按段号定位替换，找不到才追加。
    if 0 < segment_no <= len(running):
        running[segment_no - 1] = summary_text
    else:
        running.append(summary_text)
    project.summary = running

    if not overwrote:
        return

    timeline = dict(project.plot_timeline or {})
    body_hash = hashlib.sha256(str(gen.text or "").encode("utf-8")).hexdigest()
    timeline.update(
        completion={}, done=[], last_judged_segment=0,
        body_revision_requires_review={
            "generation_id": int(gen.id),
            "segment_no": int(segment_no),
            "content_hash": body_hash,
        },
    )
    timeline.pop("derived_rebuild", None)
    timeline["derived_state"] = {
        "kg": "pending_rebuild",
        "facts": "pending_rebuild",
        "changed_generation_id": int(gen.id),
        "body_hash": body_hash,
    }
    project.plot_timeline = timeline


@router.post("/{project_id}/drafts/{segment_no}/submit")
def submit_draft(
    project_id: int, segment_no: int, body: DraftSubmitIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """提交手写正文：覆盖同段（留快照）或新写一段，摘要 + 段契约同事务。"""
    project = _require_project(db, project_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="正文为空，不能提交")
    draft = db.scalar(select(ChapterDraft).where(
        ChapterDraft.project_id == project_id,
        ChapterDraft.segment_no == segment_no,
    ))
    if draft is not None and int(body.revision) != int(draft.revision or 0):
        raise HTTPException(
            status_code=409,
            detail={
                "message": "草稿已在别处更新，请重新载入后再保存。",
                "revision": int(draft.revision or 0),
            },
        )
    label, chapter_no = _chapter_info(db, project, segment_no)

    from app.generation.engine import _record_segment_contract
    from app.llm.provider import get_llm_provider

    provider = get_llm_provider()
    # `Generation.summary` 的约定是 `{"text": ...}` 字典（摘要树、power meta、
    # 手动改正文后的重算都按 `.get("text")` / `dict(...)` 读）。provider.summarize
    # 返回的是**字符串**，直接落库会让 `rebuild_summary_tree` 抛
    # `'str' object has no attribute 'get'`，回滚/重建整条链都断。
    try:
        summary_text = provider.summarize(text) if provider is not None else ""
    except Exception:  # noqa: BLE001 —— 摘要失败不阻断正文入库
        summary_text = text[:120]
    summary = {"text": str(summary_text or "")}

    gen = db.scalar(select(Generation).where(
        Generation.project_id == project_id,
        Generation.segment_no == segment_no,
    ))
    batch_id = str(uuid.uuid4())
    overwrote = gen is not None
    if gen is not None:
        _write_snapshot(db, project, gen, text, summary, batch_id)
        gen.text = text
        gen.summary = summary
        gen.quality_json = None
        gen.review_json = None
        # 作者手写提交：正文不是模型按素材写的，上一版的素材脚注不再成立。
        gen.materials_json = None
        gen.source = "user"
        gen.draft_id = draft.id if draft is not None else None
        gen.chapter_range = label
    else:
        gen = Generation(
            project_id=project_id,
            segment_no=segment_no,
            chapter_range=label,
            text=text,
            summary=summary,
            source="user",
            draft_id=draft.id if draft is not None else None,
        )
        db.add(gen)
    db.flush()

    authority = json.dumps(
        {"premise": project.premise, "chapter": label}, ensure_ascii=False
    )
    try:
        _record_segment_contract(
            project, segment_no, label, None, authority, int(gen.id)
        )
    except Exception:  # noqa: BLE001 —— 契约失败不阻断正文（可稍后补）
        pass

    _refresh_summary_after_submit(
        db, project, gen, segment_no, summary["text"], overwrote=overwrote
    )

    if draft is not None:
        draft.status = "submitted"
        draft.submitted_generation_id = int(gen.id)
        draft.text = text
        draft.word_count = len(text)
        draft.updated_at = _utcnow()
    review = ChapterDraftReview(
        project_id=project_id,
        draft_id=draft.id if draft is not None else None,
        generation_id=int(gen.id),
        stage="submit",
        status="running",
        model_participated=False,
    )
    db.add(review)
    db.commit()
    db.refresh(gen)
    db.refresh(review)

    from app.agents.draft_review import run_draft_review

    background_tasks.add_task(run_draft_review, review.id)
    return {
        "generation_id": int(gen.id),
        "segment_no": int(gen.segment_no),
        "review_id": int(review.id),
        "status": "submitted",
    }


@router.get("/{project_id}/draft-reviews/{review_id}")
def get_draft_review(
    project_id: int, review_id: int, db: Session = Depends(get_db)
) -> dict:
    _require_project(db, project_id)
    row = db.get(ChapterDraftReview, review_id)
    if row is None or row.project_id != project_id:
        raise HTTPException(status_code=404, detail="校验报告不存在")
    report = None
    if row.report_json:
        try:
            report = json.loads(row.report_json)
        except (TypeError, ValueError):
            report = None
    return {
        "id": row.id,
        "status": row.status,
        "verdict": row.verdict,
        "model_participated": bool(row.model_participated),
        "report": report,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
