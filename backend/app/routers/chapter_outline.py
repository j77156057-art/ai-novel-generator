"""章纲写入/编辑端点（S2）：区间查看、单章保存、显式缺失、草稿应用、AI 起草。

存储仍是 ``projects.outline``（第 N 章 = 下标 N-1，缺失存空串）。本模块只做
「读 → 校验 → 写」的编排；校验口径全部在 ``app.generation.chapter_outline``，
测试不需要模型、不需要真实库。

两条硬约束：

1. **AI 起草永不直接生效**：``/draft`` 只返回候选与指纹，``/apply`` 必须
   ``confirm=true`` 且指纹与当前项目一致；
2. **不静默**：校验回执固定带 ``checks`` / ``skipped_checks``；缺章纲、
   时间标记缺失、权威为空都会出现在返回里，界面可直接展示。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.generation.chapter_outline import (
    chapter_status,
    normalize_outline,
    outline_after_entries,
    validate_chapter_range,
    validate_single_chapter,
)
from app.generation.outline_notice import (
    node_windows as _node_windows,
    validation_kwargs as _validation_kwargs,
    written_chapters as _written_chapters,
)
from app.generation.planning import model_json, source_fingerprint
from app.llm.provider import LocalFallbackLLMProvider
from app.models import Project
from app.routers.projects import _model_call, _provider_or_none
from app.schemas import StrictRequest

router = APIRouter(prefix="/api/projects", tags=["chapter-outline"])

#: 一次 AI 起草最多覆盖多少章。超过就让人拆批，避免一次提示塞进整本书。
MAX_DRAFT_CHAPTERS = 20

#: 起草端「没有真渠道」的拒绝文案：说清原因（无 key / 渠道不可用）和去哪配。
#: 不写死具体渠道名——`llm_provider` 可能被配置成任意值，原因统一是「取不到可用渠道」。
DRAFT_NO_CHANNEL = (
    "未配置可用的模型渠道：当前没有可用的 API Key，或所选渠道不可用。"
    "请到「模型设置」页选择渠道并填写 API Key 后重试；"
    "本地模板只用于离线开发，不会用来起草章纲。"
)

#: 短篇是「整篇一段」，没有章的概念。读接口返回空区间，写接口直接拒绝：
#: 否则会凭空多出一条「第 1 章」，前端显示成「已写 0 / 1」这种不存在的进度。
SHORT_WORK_NO_CHAPTERS = "短篇按整篇一段写，不分章，也没有章纲。"


def _is_short_work(project: Project) -> bool:
    """延迟导入 engine：它依赖重，模块加载期不拉（与 assistant_generation 同一写法）。"""
    from app.generation.engine import is_short_project
    return is_short_project(project)


def _reject_short_work(project: Project) -> None:
    if _is_short_work(project):
        raise HTTPException(status_code=409, detail=SHORT_WORK_NO_CHAPTERS)


class ChapterOutlineEntryIn(StrictRequest):
    """区间保存里的单章条目；``entry=None`` 表示显式缺省。"""

    chapter: int
    entry: str | None = None


class ChapterOutlinePut(StrictRequest):
    """单章保存。``confirm`` 缺省 False：必须显式确认才写。"""

    entry: str
    expected_fingerprint: str
    confirm: bool = False


class ChapterOutlineApply(StrictRequest):
    """区间保存 / 应用草稿。"""

    from_chapter: int
    to_chapter: int
    entries: list[ChapterOutlineEntryIn]
    expected_fingerprint: str
    confirm: bool = False
    #: True 才清空 plot_timeline（会丢 done/early_done）；默认不动。
    reset_timeline: bool = False


class ChapterOutlineDraft(StrictRequest):
    """AI 起草请求；只返回候选，不落库。"""

    from_chapter: int
    to_chapter: int
    direction: str | None = None


# ── 读取辅助 ────────────────────────────────────────────────────────────


def _project_or_404(db: Session, project_id: int) -> Project:
    proj = db.get(Project, project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="这个项目不存在（可能已被删除）")
    return proj


def _method_pack(db, project: Project, moment: str) -> str:
    """题材方法包（按时刻）；没有命中题材包时返回空串。

    内置包（md）+ 运行时自定义包（DB）一起合并。
    """
    try:
        from app.methods import custom
        from app.wizard_story import family_of_genre

        genre = str(getattr(project, "genre", "") or "")
        return custom.load_for(
            db, genre, moment, family=family_of_genre(genre)
        ) or ""
    except Exception:  # noqa: BLE001 —— 方法包是增强，取不到就不注入
        return ""


def _bible_text(project: Project) -> str:
    """剧情圣经 → 排纲提示文本（按字段优先级压缩，绝不从中间截断 JSON）。

    此前是 `json.dumps(...)[:5000]`：圣经超长时 JSON 断在字符串中间，模型收到
    坏 JSON；排在后面的 `dungeons` 整段丢失（实测 5 个副本只剩 2 个进提示词）。
    压缩口径见 `app.generation.bible_brief`：副本与角色优先保留，伏笔答案剥离。

    **副本从圣经里剔除**：副本由 `_dungeon_outline_block` 按本次区间单独注入。
    留在圣经里会重复一遍，还会把后续副本的规则提前交给模型（越章材料）。
    """
    try:
        from app.generation.bible_brief import compact_bible

        bible = dict(project.plot_bible or {})
        bible.pop("dungeons", None)
        bible.pop("副本", None)
        return compact_bible(bible)
    except Exception:  # noqa: BLE001 —— 压缩失败退回空串，按「没有圣经」处理
        return ""


def _dungeon_outline_block(project: Project, from_chapter: int, to_chapter: int) -> str:
    """本次起草区间涉及的副本 → 排纲提示块；没有副本时返回空串。

    排纲必须知道「这几章落在哪个副本里、副本的章节区间怎么划」，否则模型会
    把副本内容排串（同一副本的规则提前用完，或跨副本无缝衔接）。只给区间内
    的副本，不把全书副本表塞进来。
    """
    try:
        from app.generation.dungeons import dungeons_of

        items = dungeons_of(project.plot_bible)
    except Exception:  # noqa: BLE001 —— 副本结构不可用不影响起草
        return ""
    if not items:
        return ""
    covering = [
        d for d in items
        if (d.get("chapter_from") or 0) <= to_chapter
        and (from_chapter <= (d.get("chapter_to") or 10**6))
    ]
    if not covering:
        return ""
    lines: list[str] = []
    for item in covering:
        head = f"◆ 副本{item.get('seq') or '?'}：{item.get('title') or '未命名'}"
        span = ""
        if item.get("chapter_from") or item.get("chapter_to"):
            span = f"（第{item.get('chapter_from') or '?'}–{item.get('chapter_to') or '?'}章）"
        lines.append(head + span)
        for key, label in (
            ("background", "背景"), ("entry", "准入"), ("rules", "规则"),
            ("routes", "通路与死路"), ("settle", "结算"), ("cost", "代价继承"),
        ):
            value = item.get(key)
            if value:
                lines.append(f"  - {label}：{value}")
    return "\n".join(lines)


# 读取辅助（已写章数 / 节点区间 / KG 名 / 校验上下文）统一在
# app.generation.outline_notice，生成侧回执与本模块共用同一份口径。


def _raise_invalid(report: dict) -> None:
    """校验失败 → 422；整批不落库，错误逐条带回。"""
    raise HTTPException(
        status_code=422,
        detail={"error": "outline_invalid", "report": report},
    )


def _check_confirm(confirm: bool) -> None:
    if confirm is not True:
        raise HTTPException(
            status_code=409,
            detail={"error": "confirm_required",
                    "message": "写入章纲前需要先勾选确认"},
        )


def _check_fingerprint(project: Project, expected: str) -> None:
    current = source_fingerprint(project)
    if expected != current:
        raise HTTPException(
            status_code=409,
            detail={"error": "stale", "expected": current,
                    "message": "项目设定/章纲/时间线已变化，请重新读取后再保存"},
        )


def _missing_receipt(chapter: int) -> dict:
    """删除（显式标记缺失）的回执：操作成功，但逐项说明哪些检查因此跳过。"""
    return {
        "ok": True,
        "errors": [],
        "warnings": [],
        "checks": [{"rule": "outline_coverage", "status": "checked",
                    "detail": f"第 {chapter} 章已显式标记为缺失（空条目）"}],
        "skipped_checks": ["authority_terms:no_entry", "time_window:no_entry"],
    }


def _timeline_impact(before: list[str], after: list[str], reset: bool) -> dict:
    return {
        "outline_len_before": len(before),
        "outline_len_after": len(after),
        "chapter_ranges_recomputed": len(before) != len(after),
        "node_content_stale": before != after,
        "reset_timeline": reset,
        "note": (
            "节点章区间会按新大纲长度重算；节点标题/entry/exit 仍来自旧章纲。"
            "需要重规划请显式 reset_timeline=true（会清空已完成进度）。"
        ),
    }


# ── 端点 ────────────────────────────────────────────────────────────────


@router.get("/{project_id}/chapter-outline")
def list_chapter_outline(
    project_id: int,
    from_chapter: int = 1,
    to_chapter: int | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """按区间批量查看；缺失章显式返回 ``status="missing"`` 与 ``entry=null``。"""
    project = _project_or_404(db, project_id)
    if _is_short_work(project):
        # 短篇没有章：返回空区间，不凭空造一条「第 1 章」。
        return {
            "project_id": project.id,
            "outline_len": 0,
            "written_chapters": 0,
            "missing_chapters": [],
            "first_missing_chapter": None,
            "source_fingerprint": source_fingerprint(project),
            "entries": [],
            "checks": [{"rule": "outline_coverage", "status": "skipped",
                        "reason": "short_work"}],
            "skipped_checks": ["outline_coverage:short_work", "node_mapping:short_work"],
            "warnings": [],
        }
    if from_chapter < 1:
        raise HTTPException(status_code=422, detail="起始章号必须从第 1 章起")
    outline = normalize_outline(project.outline)
    written = _written_chapters(db, project_id)
    end = to_chapter if to_chapter is not None else max(len(outline), written, from_chapter)
    if end < from_chapter:
        raise HTTPException(status_code=422, detail="结束章号不能小于起始章号")
    windows = _node_windows(project)

    entries: list[dict] = []
    for chapter in range(from_chapter, end + 1):
        status = chapter_status(outline, chapter)
        # 已写正文却没章纲的章（历史 41–43 这类）按 missing 报，不按 beyond_end：
        # 「超出章纲范围」会被读成「还不需要章纲」，而这几章是确实缺了。
        if status == "beyond_end" and written and chapter <= written:
            status = "missing"
        node = next(
            (n for n in windows
             if n["chapter_start"] <= chapter <= n["chapter_end"]),
            None,
        )
        entries.append({
            "chapter": chapter,
            "entry": outline[chapter - 1] if status == "confirmed" else None,
            "status": status,
            "written": bool(written and chapter <= written),
            "node_id": node["node_id"] if node else None,
            "node_range": [node["chapter_start"], node["chapter_end"]] if node else None,
        })

    missing = [item["chapter"] for item in entries if item["status"] != "confirmed"]
    skipped: list[str] = []
    checks: list[dict] = [{
        "rule": "outline_coverage",
        "status": "failed" if missing else "checked",
        "detail": (f"第{'、'.join(str(c) for c in missing)}章无章纲（已显式标记）"
                   if missing else "区间内章纲齐全"),
    }]
    if not windows:
        skipped.append("node_mapping:no_timeline")
        checks.append({"rule": "node_mapping", "status": "skipped",
                       "reason": "no_timeline"})
    else:
        checks.append({"rule": "node_mapping", "status": "checked"})

    return {
        "project_id": project.id,
        "outline_len": len(outline),
        "written_chapters": written,
        "missing_chapters": missing,
        "first_missing_chapter": missing[0] if missing else None,
        "source_fingerprint": source_fingerprint(project),
        "entries": entries,
        "checks": checks,
        "skipped_checks": skipped,
        "warnings": [],
    }


@router.put("/{project_id}/chapter-outline/{chapter}")
def put_chapter_outline(
    project_id: int,
    chapter: int,
    body: ChapterOutlinePut,
    db: Session = Depends(get_db),
) -> dict:
    """编辑单章；写第 44 章时 41–43 的补空由 ``auto_filled_missing`` 显式回执。"""
    project = _project_or_404(db, project_id)
    _reject_short_work(project)
    if chapter < 1:
        raise HTTPException(status_code=422, detail="章号必须从第 1 章起")
    _check_confirm(body.confirm)
    _check_fingerprint(project, body.expected_fingerprint)

    before = normalize_outline(project.outline)
    report = validate_single_chapter(chapter, body.entry, **_validation_kwargs(db, project))
    if not report["ok"]:
        _raise_invalid(report)

    result = outline_after_entries(before, [{"chapter": chapter, "entry": body.entry}])
    project.outline = result["outline"]
    db.commit()
    db.refresh(project)

    after = normalize_outline(project.outline)
    return {
        "project_id": project.id,
        "entry": {
            "chapter": chapter,
            "entry": after[chapter - 1],
            "status": chapter_status(after, chapter),
        },
        "auto_filled_missing": result["auto_filled_missing"],
        "changed": result["changed"],
        "validation": report,
        "timeline_impact": _timeline_impact(before, after, reset=False),
        "source_fingerprint": source_fingerprint(project),
    }


@router.delete("/{project_id}/chapter-outline/{chapter}")
def delete_chapter_outline(
    project_id: int,
    chapter: int,
    expected_fingerprint: str = Query(...),
    db: Session = Depends(get_db),
) -> dict:
    """显式把某章标记为缺失（写空串）；这是「允许缺省」的唯一入口。"""
    project = _project_or_404(db, project_id)
    _reject_short_work(project)
    if chapter < 1:
        raise HTTPException(status_code=422, detail="章号必须从第 1 章起")
    _check_fingerprint(project, expected_fingerprint)

    before = normalize_outline(project.outline)
    if chapter > len(before):
        raise HTTPException(
            status_code=422,
            detail=f"第 {chapter} 章不在章纲范围内（当前 {len(before)} 章）",
        )
    report = _missing_receipt(chapter)
    result = outline_after_entries(before, [{"chapter": chapter, "entry": None}])
    project.outline = result["outline"]
    db.commit()
    db.refresh(project)

    after = normalize_outline(project.outline)
    return {
        "project_id": project.id,
        "entry": {"chapter": chapter, "entry": None, "status": "missing"},
        "changed": result["changed"],
        "validation": report,
        "timeline_impact": _timeline_impact(before, after, reset=False),
        "source_fingerprint": source_fingerprint(project),
    }


@router.post("/{project_id}/chapter-outline/apply")
def apply_chapter_outline(
    project_id: int,
    body: ChapterOutlineApply,
    db: Session = Depends(get_db),
) -> dict:
    """区间保存 / 应用草稿；必须 confirm 且指纹一致，校验失败整批不落库。"""
    project = _project_or_404(db, project_id)
    _reject_short_work(project)
    _check_confirm(body.confirm)
    _check_fingerprint(project, body.expected_fingerprint)

    before = normalize_outline(project.outline)
    entries = [item.model_dump() for item in body.entries]
    report = validate_chapter_range(
        entries,
        from_chapter=body.from_chapter,
        to_chapter=body.to_chapter,
        **_validation_kwargs(db, project),
    )
    if not report["ok"]:
        _raise_invalid(report)

    result = outline_after_entries(before, entries)
    project.outline = result["outline"]
    if body.reset_timeline:
        project.plot_timeline = None
    db.commit()
    db.refresh(project)

    after = normalize_outline(project.outline)
    return {
        "project_id": project.id,
        "from_chapter": body.from_chapter,
        "to_chapter": body.to_chapter,
        "auto_filled_missing": result["auto_filled_missing"],
        "changed": result["changed"],
        "validation": report,
        "timeline_impact": _timeline_impact(before, after, reset=body.reset_timeline),
        "source_fingerprint": source_fingerprint(project),
    }


_DRAFT_SYSTEM = """你是小说章纲编辑。为指定章节区间各写一条章纲，每条以
「第N章《标题》：事件」开头，事件要具体、可判定。
只使用给定 premise、剧情圣经、前文章纲、已写正文的连续性硬事实与时间推进里已经出现的人物、物件、地点；
不得新造关键物件。时间必须相对前一章向前推进，不得倒退（需要跨天时写「次日/第二天」）。
已写正文已发生的事实（已交的钱、已完成的约定、已离场的人物）不得重开；时间以最后一章结尾为准。
不写结局，不提前使用后续章节的材料。
严格只输出 JSON：{"entries": ["第N章《标题》：…", …]}，条数必须等于要求。"""

#: 多视角项目追加的章纲要求：每条必须标出本章视角人物。
_DRAFT_POV_RULE = """
这是**多视角**小说。每条章纲必须在标题后标注本章视角人物，格式：
「第N章《标题》【视角：人物名】：事件」。
- 视角人物只能从给定的视角人物名单里选，不要新造；
- 相邻章不要连续用同一个视角超过 3 章，让不同人物线交替推进；
- 事件必须写成「该视角人物能看到、能推断到」的内容，不要写他不可能知道的事。"""


def _parse_draft(raw: str, count: int) -> list[str]:
    data = json.loads(raw)
    items = data.get("entries") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("模型输出不是 entries 数组")
    if len(items) != count:
        raise ValueError(f"要求 {count} 条，模型给了 {len(items)} 条")
    out: list[str] = []
    for item in items:
        text = item.get("entry") if isinstance(item, dict) else item
        if not isinstance(text, str) or not text.strip():
            raise ValueError("存在空条目")
        out.append(text.strip())
    return out


@router.post("/{project_id}/chapter-outline/draft")
def draft_chapter_outline(
    project_id: int,
    body: ChapterOutlineDraft,
    db: Session = Depends(get_db),
) -> dict:
    """AI 起草一版章纲；**不写库**，返回草稿、指纹与预校验结果。"""
    project = _project_or_404(db, project_id)
    _reject_short_work(project)
    if body.from_chapter < 1 or body.to_chapter < body.from_chapter:
        raise HTTPException(status_code=422, detail="章号范围不合法")
    count = body.to_chapter - body.from_chapter + 1
    if count > MAX_DRAFT_CHAPTERS:
        raise HTTPException(
            status_code=422,
            detail=f"一次最多起草 {MAX_DRAFT_CHAPTERS} 章，当前 {count} 章",
        )

    provider = _provider_or_none()
    # `get_llm_provider()` 在没配 key 时不会返回 None——它兜底
    # `LocalFallbackLLMProvider`（确定性模板）。模板能回 JSON，但不是章纲，
    # 放它进来等于「界面看着起草成功、实际是占位文案」。所以两种都按不可用拒绝。
    if provider is None or isinstance(provider, LocalFallbackLLMProvider):
        raise HTTPException(status_code=503, detail=DRAFT_NO_CHANNEL)

    outline = normalize_outline(project.outline)
    prior_start = max(1, body.from_chapter - 30)
    prior_lines = [
        f"第{index}章：{outline[index - 1]}"
        for index in range(prior_start, body.from_chapter)
        if index <= len(outline) and outline[index - 1].strip()
    ]
    bible_text = _bible_text(project)
    # 已写正文的连续性硬事实与时间推进：章纲不能重开已交的钱/已完成的约定，
    # 也不能把“今天”当成永远不变的一天。无已写章节或读取失败返回空串。
    written_brief = ""
    try:
        from app.generation.continuity_brief import written_continuity_brief

        written_brief = written_continuity_brief(
            db, project, before_chapter=body.from_chapter)
    except Exception:  # noqa: BLE001 —— 简报是增强，不阻断起草
        written_brief = ""
    # 蒸馏档案：只借叙事节奏与对白手法，不让模型照搬参考书的情节/人名。
    digest = ""
    try:
        from app.generation.engine import _narrative_entity_names
        from app.style.narrative import narrative_digest

        digest = narrative_digest(
            getattr(project, "style_narrative", None),
            max_chars=2000,
            allowed_novel_ids=project.reference_novel_ids,
            entity_names=_narrative_entity_names(db, project),
        )
    except Exception:  # noqa: BLE001 —— 档案不可用不阻断起草
        digest = ""
    parts = [
        f"作品前提：{project.premise or '（未填写）'}",
        f"剧情圣经：{bible_text}",
    ]
    if written_brief:
        parts.append(written_brief)
    method_pack = _method_pack(db, project, "outline")
    if method_pack:
        parts.append(
            "—— 题材方法（这类故事怎么排纲，不是剧情；"
            "人物、地名、情节仍按本书设定） ——\n" + method_pack
        )
    dungeon_block = _dungeon_outline_block(
        project, body.from_chapter, body.to_chapter)
    if dungeon_block:
        parts.append(
            "—— 副本结构（作者设定；本次章纲必须落在对应副本的章节区间内，"
            "不要提前用后续副本的规则、道具或真相） ——\n" + dungeon_block
        )
    if digest:
        parts.append(
            "—— 蒸馏文风档案（学叙事节奏与对白手法，不要照搬情节、人名、专名） ——\n"
            + digest
        )
    try:
        from app.style.rule_cards import (
            build_cards_for_project,
            render_cards_block,
            retrieve_cards,
        )

        query = " ".join(
            part for part in (
                str(body.direction or ""),
                str(project.genre or ""),
                str(project.premise or "")[:200],
            ) if part
        ).strip()
        cards = retrieve_cards(db, project.id, query, k=6)
        if not cards:
            build_cards_for_project(db, project)
            cards = retrieve_cards(db, project.id, query, k=6)
        cards_block = render_cards_block(cards, max_chars=900)
        if cards_block:
            parts.append(cards_block)
    except Exception:  # noqa: BLE001 - 写法卡是增强，不阻断起草
        pass
    # 人物声纹卡：让章纲里的人物台词/反应按参考书的说话方式走。
    # 没有卡或映射不到人物时返回空串，提示词与加这一块之前一致。
    try:
        from app.style.voice_cards import render_voice_block_for_project

        voice_block = render_voice_block_for_project(
            db, project, query=str(body.direction or ""), max_chars=700
        )
        if voice_block:
            parts.append(voice_block)
    except Exception:  # noqa: BLE001 - 声纹卡是增强，不阻断起草
        pass
    parts.extend([
        "前文章纲：",
        "\n".join(prior_lines) or "（无）",
        f"请写第{body.from_chapter}–{body.to_chapter}章，共 {count} 条。",
        f"方向：{body.direction.strip()}" if body.direction and body.direction.strip() else "方向：顺承前文。",
    ])
    # 多视角项目：把视角人物名单交给模型，并要求每条章纲标注视角。
    draft_system = _DRAFT_SYSTEM
    try:
        from app.generation.pov import pov_characters

        pov_names = pov_characters(project.plot_bible)
    except Exception:  # noqa: BLE001 —— 视角名单取不到就按单视角起草
        pov_names = []
    if pov_names:
        draft_system = _DRAFT_SYSTEM + _DRAFT_POV_RULE
        parts.insert(
            2,
            "视角人物名单（章纲只能从这些人里选视角）：" + "、".join(pov_names),
        )
    user = "\n".join(parts)

    def build_call(feedback: str = ""):
        prompt = user
        if feedback:
            prompt = (
                f"{user}\n\n【上一次起草未通过校验，必须修正后重写】\n{feedback}"
                "\n要求：不要新造专名；引号里只放权威文本里已有的名词；"
                "描述性语句不要加引号。"
            )
        return model_json(provider, draft_system, prompt,
                          lambda raw: _parse_draft(raw, count), attempts=3)

    entries, failures = _model_call("起草章纲", build_call)
    if entries is None:
        raise HTTPException(
            status_code=502,
            detail={"error": "draft_failed", "attempts": failures},
        )

    def to_entries(texts: list[str]) -> list[dict]:
        return [
            {"chapter": body.from_chapter + index, "entry": text}
            for index, text in enumerate(texts)
        ]

    draft_entries = to_entries(entries)
    report = validate_chapter_range(
        draft_entries,
        from_chapter=body.from_chapter,
        to_chapter=body.to_chapter,
        **_validation_kwargs(db, project),
    )
    # 校验不过就带错误回灌一次：AI 起草的章纲里常有「引号包住普通描述」这类
    # 误报源，直接返回 ok=false 会让作者对着一个改不动的草稿页干瞪眼。
    # 重写一轮通常就能过；仍不过就如实返回，让作者手工改。
    if not report["ok"]:
        feedback = "；".join(
            str(e.get("message") or "") for e in (report.get("errors") or [])[:6]
        )
        retry, _ = _model_call("起草章纲（按校验反馈重写）",
                               lambda: build_call(feedback))
        if retry:
            retry_entries = to_entries(retry)
            retry_report = validate_chapter_range(
                retry_entries,
                from_chapter=body.from_chapter,
                to_chapter=body.to_chapter,
                **_validation_kwargs(db, project),
            )
            if retry_report["ok"]:
                draft_entries, report = retry_entries, retry_report
    return {
        "project_id": project.id,
        "status": "draft",
        "from_chapter": body.from_chapter,
        "to_chapter": body.to_chapter,
        "entries": draft_entries,
        "validation": report,
        "apply_requires_confirm": True,
        "source_fingerprint": source_fingerprint(project),
    }
