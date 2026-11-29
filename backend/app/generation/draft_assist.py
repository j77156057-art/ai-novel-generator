"""草稿模式的 AI 续写与「作者本人写作习惯」档案。

三种补写模式共用一套提示骨架，只在「学谁」这一段不同：

- `distill`：参考书的统计档案 + 叙事规则（`project.style_profile/style_narrative`）；
- `user`：项目级的作者习惯档案（`user_habit_profiles`，键 `user:{project_id}`）；
- `ai`：不模仿任何既有文风，只按剧情圣经/章纲推进会写。

档案隔离：作者习惯只写 `user_habit_profiles`，**绝不写 `style_distills`**。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select

#: 补全提示只看正文末尾这么多字：太长会让模型复述而不是往下写。
GHOST_TAIL_CHARS = 1600
#: 单次补全的默认字数上限（≈1–2 行）。补全是**接着作者这句话写完**，
#: 不是代写一整段：写太长就成了续写，作者还得删掉大半。配置项可覆盖。
GHOST_DEFAULT_MAX_CHARS = 60
#: 允许的上限：前端可以要得更短，但不能超过这个值（防止一次烧掉整章预算）。
GHOST_HARD_MAX_CHARS = 120
#: 允许的下限：再短就补不出一个完整分句，模型只会吐半截词。
GHOST_MIN_MAX_CHARS = 20
#: 作者习惯档案的固定键前缀（与蒸馏档案的 source_ids 空间完全分开）。
USER_PROFILE_PREFIX = "user:"


def ghost_max_chars(requested: int | None = None) -> int:
    """本次行内补全的字数上限：配置默认值，前端只能往小调。"""
    from app.config import settings

    try:
        base = int(getattr(settings, "draft_ghost_max_chars", None)
                   or GHOST_DEFAULT_MAX_CHARS)
    except (TypeError, ValueError):
        base = GHOST_DEFAULT_MAX_CHARS
    base = max(GHOST_MIN_MAX_CHARS, min(base, GHOST_HARD_MAX_CHARS))
    if requested is None:
        return base
    try:
        want = int(requested)
    except (TypeError, ValueError):
        return base
    return max(GHOST_MIN_MAX_CHARS, min(want, base))


def user_profile_key(project_id: int) -> str:
    return f"{USER_PROFILE_PREFIX}{int(project_id)}"


def _narrative_text(project: Any) -> str:
    """参考书叙事规则 → 行内补全提示文本。

    此前是 `json.dumps(narrative)[:1800]`：叙事档案动辄几 MB（实测项目 5 有
    3.9 MB），截到 1800 字必然断在字符串中间，模型收到的是坏 JSON 片段。
    改用 `narrative_digest`——它按维度取最有代表性的一两条，输出的是**人话
    规则**而不是 JSON，天然不会截断损坏。
    """
    narrative = getattr(project, "style_narrative", None)
    if not isinstance(narrative, dict):
        return ""
    try:
        from app.style.narrative import narrative_digest

        return narrative_digest(
            narrative,
            max_chars=1800,
            allowed_novel_ids=getattr(project, "reference_novel_ids", None),
        )
    except Exception:  # noqa: BLE001 —— 档案脏数据不该阻断补全
        return ""


def _distill_style_block(project: Any) -> str:
    """参考书文风：统计档案 + 叙事规则（没有就返回空，不编造）。"""
    from app.style.stylometry import describe

    parts: list[str] = []
    profile = getattr(project, "style_profile", None)
    if isinstance(profile, dict):
        try:
            parts.append(describe(profile))
        except Exception:  # noqa: BLE001 —— 档案形状不完整时不阻断续写
            pass
    narrative = _narrative_text(project)
    if narrative:
        parts.append("参考书叙事规则（只学手法，不照搬情节）：\n" + narrative)
    return "\n\n".join(parts)


def load_user_habit(db: Any, project_id: int) -> Any | None:
    from app.models import UserHabitProfile

    return db.scalar(
        select(UserHabitProfile).where(
            UserHabitProfile.project_id == int(project_id),
            UserHabitProfile.profile_key == user_profile_key(project_id),
            UserHabitProfile.status == "active",
        )
    )


def habit_block(db: Any, project: Any) -> tuple[str, dict[str, Any]]:
    """把作者习惯档案渲染成提示块；没有档案时返回空串与 used=missing。"""
    row = load_user_habit(db, project.id)
    if row is None or not row.content_json:
        return "", {"kind": "user", "key": user_profile_key(project.id), "version": None}
    try:
        content = json.loads(row.content_json)
    except (TypeError, ValueError):
        content = {}
    features = content.get("features") if isinstance(content, dict) else {}
    lines: list[str] = ["作者本人写法的统计特征（贴近这些数字，不要模仿参考书）："]
    if isinstance(features, dict):
        for key, value in list(features.items())[:14]:
            if isinstance(value, (int, float)):
                lines.append(f"- {key}：{round(float(value), 3)}")
    rules = content.get("rules") if isinstance(content, dict) else None
    if isinstance(rules, list) and rules:
        lines.append("归纳出的写法：")
        lines.extend(f"- {str(x)}" for x in rules[:8])
    lines.append("只学这些可核对的习惯，不要复制作者写过的情节或原句。")
    return "\n".join(lines), {
        "kind": "user",
        "key": row.profile_key,
        "version": row.version,
    }


def build_ghost_prompt(
    db: Any, project: Any, text: str, mode: str,
    chapter_no: int | None = None,
    max_chars: int | None = None,
) -> tuple[str, str, dict[str, Any]]:
    """返回 (system, user, profile_used)。mode 不在三种内时按 pure AI 处理。"""
    mode = str(mode or "ai").strip().lower()
    if mode not in {"distill", "user", "ai"}:
        mode = "ai"

    style_used: dict[str, Any] = {"kind": mode, "key": None, "version": None}
    style_block = ""
    if mode == "distill":
        style_block = _distill_style_block(project)
        style_used = {"kind": "distill", "key": None, "version": None}
    elif mode == "user":
        style_block, style_used = habit_block(db, project)
        if not style_block:
            # 还没有作者习惯档案：退回纯 AI，并把原因如实告诉前端。
            style_used = {
                "kind": "ai",
                "key": user_profile_key(project.id),
                "version": None,
                "fallback": "no_user_profile",
            }

    from app.generation.prompts import chapter_outline_entry

    outline = chapter_outline_entry(
        getattr(project, "outline", None), int(chapter_no or 1)
    ) or ""
    tail = (text or "")[-GHOST_TAIL_CHARS:]
    limit = ghost_max_chars(max_chars)
    # 作者最后写到的位置：补全必须**从这里接着写**，而不是另起一段。
    last_line = (text or "").rstrip().splitlines()[-1] if (text or "").strip() else ""

    system = (
        "你是中文写作的**行内补全**助手（像代码编辑器的自动补全），不是续写作者。\n"
        "作者正在写正文，光标停在最后一句的末尾。你的任务是**接着这句话往下写完**，"
        "让补全内容与作者已写的那半句在语法和语义上连成一句/一段。\n"
        "硬性要求：\n"
        "1. 只输出**接续的文字**，不要重复作者已写的内容，不要加标题或 Markdown；\n"
        "2. **绝对不要以换行开头**，也不要输出段落缩进（全角空格）——补全必须紧贴"
        "作者最后那个字，拼上去要能直接读通；\n"
        "3. 如果作者停在半句，先把这个句子写完；写完这一句就停，不要另起新段落；\n"
        "4. 长度控制在 {lo}–{hi} 字（约 1–2 行），不要展开成完整场景；\n"
        "5. 保持同一视角、人称、时态与叙事节奏。\n"
        "只输出补全文字本身。"
    ).format(lo=max(20, limit // 2), hi=limit)
    parts = [
        f"作品前提：{getattr(project, 'premise', '') or '（未填写）'}",
        f"本章大纲：{outline or '（未填写）'}",
    ]
    if style_block:
        parts.append("【文风参考】\n" + style_block)
    else:
        parts.append("【文风参考】不模仿任何既有文风，按大纲自然推进。")
    parts.append("【已有正文末尾】\n" + (tail or "（正文还没开始）"))
    if last_line:
        parts.append(
            "【作者最后写到的位置（补全必须紧接在这句话后面）】\n" + last_line
            + "\n\n请从这句话的最后一个字后面接着写，不要换行、不要另起一段。"
        )
    parts.append("只输出接在最后那句话后面的补全文字，不要以换行开头。")
    return system, "\n\n".join(parts), style_used


def refresh_user_habit_profile(db: Any, project: Any) -> Any | None:
    """汇总 `generations.source='user'` 的正文，重算作者习惯档案（项目级）。

    只写 `user_habit_profiles`；不碰 `style_distills`。样本不足时不覆盖旧档案。
    """
    from app.models import Generation, UserHabitProfile

    rows = list(db.scalars(
        select(Generation)
        .where(Generation.project_id == project.id, Generation.source == "user")
        .order_by(Generation.id)
    ).all())
    texts = [str(r.text or "").strip() for r in rows]
    texts = [t for t in texts if len(t) >= 200]
    if not texts:
        return None

    from app.style import stylometry

    unit = int(getattr(project, "generation_length", None) or 3000)
    content: dict[str, Any] = {"kind": "user_habit", "unit_chars": unit}
    try:
        content["profile"] = stylometry.fit_profile(
            texts, unit_chars=unit, label="user"
        )
    except Exception:  # noqa: BLE001 —— 样本太少时不阻断提交
        content["profile"] = {}
    try:
        content["features"] = stylometry.features(
            "\n\n".join(texts), unit_chars=unit
        )
    except Exception:  # noqa: BLE001
        content["features"] = {}

    payload = json.dumps(content, ensure_ascii=False, sort_keys=True)
    source_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    key = user_profile_key(project.id)
    row = load_user_habit(db, project.id)
    if row is None:
        row = UserHabitProfile(
            project_id=project.id,
            profile_key=key,
            version=1,
        )
        db.add(row)
    elif row.source_hash == source_hash:
        return row
    else:
        row.version = int(row.version or 1) + 1
    row.content_json = payload
    row.source_generation_ids = [int(r.id) for r in rows]
    row.sample_chars = sum(len(t) for t in texts)
    row.source_hash = source_hash
    row.status = "active"
    from app.models import _utcnow

    row.updated_at = _utcnow()
    db.commit()
    db.refresh(row)
    return row
