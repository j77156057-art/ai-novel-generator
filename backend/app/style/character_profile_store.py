"""新引擎人物写作档案：书级存储（`StyleCharacterProfile`）+ 渲染。

背景：旧引擎的 L2 人物档案由 `style_narrative.characters` 提供（抽取入口在
`style/narrative.py::_extract_character_profiles`，渲染在
`style/character_profile.py::render_character_profile`）。2026-12-30 切新引擎后，
新项目没有 `style_narrative`，人物档案整块缺失。

为什么不用旧 `_extract_character_profiles` 的严格路径
----------------------------------------------------

旧入口把模型输出过 `normalize_character_profile(..., sources=...)`，即
**Strict production path**：只接受模型给出的 `claims` 数组，并且每条 claim 要
能逐字命中原文、`status=observed`、`value in quote`，否则字段一律置空。

2026-12-30 实测（《云边有个小卖部》，真实 provider `deepseek-v4.1-flash-1214`）：
模型给出了高质量的六字段档案（身份 / 说话方式 / 9 条「情境→反应」行为倾向 /
5 条否定式底线 / 七字段关系网 / 关键经历），但**没有 `claims` 数组**。
结果是 `style_narrative.characters` 和新的 `StyleCharacterProfile` 里六个字段
**全为空**（真实库 project 6 的 8 个角色同样为空——这是长期存在的空壳，不是
本轮引入的回归）。

所以本模块直接走 `normalize_character_profile(parsed, name)` 的**非严格分支**
（`sources=None`），取模型直出的六字段，并把 `evidence_status` 标成
`model_claimed_unverified`（明确：模型归纳、非逐句原文证据）。渲染块同样明确
标注，避免被当成「事实台账」。

- 生成：候选角色取 `StyleVoiceCard`（声纹卡，角色名已归一化）；
- 存储：`StyleCharacterProfile`（书级、跨项目复用），**不写旧 `style_narrative`**；
- 渲染：只给「项目人物与参考书角色同名」的角色注入（与旧 L2 同规则），
  避免把参考书人名/情节带进原创正文。
"""
from __future__ import annotations

import hashlib
import logging
import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    NovelChunk,
    Project,
    RawNovel,
    StyleCharacterProfile,
    StyleVoiceCard,
)

log = logging.getLogger(__name__)

#: 每本书最多建几份人物档案（逐角色一次调用，控制成本）。
MAX_PROFILES_PER_NOVEL = 6
#: 读取章节上限（只取前 N 章，与 pipeline 其他步骤抽样口径一致）。
MAX_CHAPTERS = 300
#: 单角色最多看几章（推断质量取决于证据量：从 6 章扩到 12 章）。
MAX_SOURCE_CHAPTERS = 12
#: 单角色 prompt 的原文预算（字符）：从 6000 扩到 18000。
EXCERPT_BUDGET = 18000
#: 每章最多取几个窗口（名字在章内首/尾等多处出现时取多个）。
WINDOWS_PER_CHAPTER = 2
#: 单角色最多窗口数。
MAX_WINDOWS = 16
#: 角色名前后取多大的局部窗口。
WINDOW_LEFT = 450
WINDOW_RIGHT = 750
#: 渲染块上限。
MAX_BLOCK_CHARS = 2400
#: 渲染时单角色上限。
MAX_ONE_CHARACTER_CHARS = 700
#: deep 档案（全量出场 map-reduce）允许更大的注入预算：
#: 每角色 1600 字、整块 4800 字，否则深度证据会被和 lite 一样的截断吃掉。
DEEP_MAX_BLOCK_CHARS = 4800
DEEP_MAX_ONE_CHARACTER_CHARS = 1600
DEEP_MAX_LIST_ITEMS = 8
DEEP_ITEM_MAX_CHARS = 80
DEEP_MAX_RELATIONS = 5
DEEP_SPEECH_CHARS = 240
#: 渲染时每类条目取几条 / 每条截多少字。
MAX_LIST_ITEMS = 4
ITEM_MAX_CHARS = 60
MAX_RELATIONS = 3

#: 模型直出、未经逐句原文核验的档案状态。渲染层显式接受该状态并加标注。
PROFILE_EVIDENCE_STATUS = "model_claimed_unverified"
#: 部分字段有逐句 claim 时的状态。
PROFILE_EVIDENCE_PARTIAL = "model_claimed_partially_verified"
#: 字段名/经历章号可定位、但无逐句引文时的状态。
PROFILE_EVIDENCE_GROUNDED = "model_claimed_grounded_names"
#: 六字段全部有逐句 claim 时的状态。
PROFILE_EVIDENCE_VERIFIED = "model_claimed_fields_verified"


def _chapter_texts(db: Session, novel_id: int, *, max_chapters: int) -> list[tuple[int, str]]:
    """按章合并 chunk 文本（有界：只取前 `max_chapters` 章）。"""
    rows = db.execute(
        select(NovelChunk.chapter_no, NovelChunk.text)
        .where(
            NovelChunk.novel_id == novel_id,
            NovelChunk.chapter_no <= max_chapters,
        )
        .order_by(NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.id)
    ).all()
    by_chapter: dict[int, list[str]] = {}
    for chapter, text in rows:
        if not str(text or "").strip():
            continue
        by_chapter.setdefault(int(chapter), []).append(str(text))
    return [(ch, "\n".join(parts)) for ch, parts in sorted(by_chapter.items())]


def _excerpts_for(
    chapters: list[tuple[int, str]], name: str,
) -> tuple[list[str], list[dict], list[int]]:
    """取角色出场最多的章 + 每章多个名字附近窗口，预算 18K 字。

    推断质量取决于证据量：旧口径每章只取名字附近一个窗口、总预算 6K 字，
    对长篇主角（例如全本提及上千次）严重不足，模型只能把局部行为概括成
    稳定性格。新口径扩大章数、每章最多 2 个窗口（章内首/尾各一），
    最多 16 个窗口，用预算控制成本。
    """
    from app.style.character_extract import _find_character_chapters

    selected = _find_character_chapters(chapters, name, max_chapters=MAX_SOURCE_CHAPTERS)
    excerpts: list[str] = []
    windows: list[dict] = []
    numbers: list[int] = []
    budget = EXCERPT_BUDGET
    for chapter_no, text in selected:
        if budget <= 0 or len(windows) >= MAX_WINDOWS:
            break
        positions = [m.start() for m in re.finditer(re.escape(name), text)]
        if not positions:
            continue
        # 章内首/尾两个位置（相距足够远才取两个，避免同一段重复）。
        picked_pos = positions[:1]
        if (WINDOWS_PER_CHAPTER > 1 and len(positions) > 1
                and positions[-1] - positions[0] > WINDOW_RIGHT):
            picked_pos.append(positions[-1])
        for pos in picked_pos:
            if budget <= 0 or len(windows) >= MAX_WINDOWS:
                break
            left = max(0, pos - WINDOW_LEFT)
            right = min(len(text), pos + WINDOW_RIGHT)
            excerpt = text[left:right]
            if not excerpt:
                continue
            if len(excerpt) > budget:
                excerpt = excerpt[:budget]
            excerpts.append(f"[第{chapter_no}章]\n{excerpt}")
            windows.append({"chapter": int(chapter_no), "start": left,
                            "end": left + len(excerpt), "quote": excerpt})
            numbers.append(int(chapter_no))
            budget -= len(excerpt)
    return excerpts, windows, numbers


def _evidence_stats(
    chapters: list[tuple[int, str]], name: str,
    windows: list[dict], excerpts: list[str],
) -> dict:
    """角色证据量：提及次数 / 覆盖章数 / 窗口数 / 送入 prompt 的字数。"""
    mentions = 0
    chapters_with_name = 0
    for _, text in chapters:
        count = text.count(name)
        if count:
            chapters_with_name += 1
            mentions += count
    chars = sum(len(item) for item in excerpts)
    if mentions >= 30 and len(windows) >= 8 and chars >= 8000:
        level = "rich"
    elif mentions >= 10 and len(windows) >= 4 and chars >= 3000:
        level = "medium"
    else:
        level = "thin"
    return {"mentions": mentions, "chapters_with_name": chapters_with_name,
            "windows": len(windows), "chars": chars, "level": level}


def _unwrap_payload(parsed: dict, name: str) -> dict:
    """兼容模型把档案包在 `characters` 列表或 `{name: {...}}` 里。"""
    inner = parsed.get("characters")
    if isinstance(inner, list):
        found = next(
            (item for item in inner
             if isinstance(item, dict) and str(item.get("name") or "").strip() == name),
            None,
        )
        return dict(found) if isinstance(found, dict) else {}
    inner = parsed.get(name)
    if isinstance(inner, dict):
        out = dict(inner)
        out.setdefault("name", name)
        return out
    return parsed


def _has_content(profile: dict) -> bool:
    from app.style.character_profile import CHARACTER_FIELDS

    return any(profile.get(field) for field in CHARACTER_FIELDS)


def _norm(text: object) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _field_evidence(
    parsed: dict, excerpts: list[tuple[int, str]], chapter_numbers: list[int],
) -> tuple[dict, set[str]]:
    """字段级证据：模型 claims 逐条定位；关系人名/经历章号做确定性兜底。

    返回 (field_evidence, verified_fields)。
    - `verified`：claims 的 quote 能在对应章节片段里逐字定位；
    - `observed_names`：关系网的所有人名的确在原文出现（但不证明关系描述）；
    - `chapter_located`：关键经历里「第N章」确实是被抽取的章节；
    - `inferred`：没有可核验依据。
    """
    from app.style.character_profile import CHARACTER_FIELDS

    evidence: dict[str, dict] = {
        field: {"status": "inferred", "quotes": [], "chapters": []}
        for field in CHARACTER_FIELDS
    }
    verified: set[str] = set()
    claims = parsed.get("claims")
    for claim in claims if isinstance(claims, list) else []:
        if not isinstance(claim, dict):
            continue
        field = str(claim.get("field") or "").strip()
        quote = str(claim.get("quote") or "").strip()
        if field not in CHARACTER_FIELDS or len(quote) < 4:
            continue
        target = _norm(quote)
        for chapter_no, text in excerpts:
            if target and target in _norm(text):
                evidence[field] = {
                    "status": "verified",
                    "quotes": [quote[:120]],
                    "chapters": [int(chapter_no)],
                }
                verified.add(field)
                break

    relations = parsed.get("关系网")
    if isinstance(relations, dict) and relations:
        keys = [str(k).strip() for k in relations if str(k).strip()]
        text_all = _norm("\n".join(text for _, text in excerpts))
        grounded = [k for k in keys if k in text_all]
        evidence["关系网"] = {
            "status": "observed_names" if keys and len(grounded) == len(keys) else "inferred",
            "quotes": [],
            "chapters": [],
            "relations_total": len(keys),
            "relations_grounded": len(grounded),
        }

    history = parsed.get("关键经历")
    if isinstance(history, list):
        located: list[int] = []
        for item in history:
            match = re.search(r"第\s*(\d+)\s*章", str(item or ""))
            if match and int(match.group(1)) in chapter_numbers:
                located.append(int(match.group(1)))
        if located:
            evidence["关键经历"] = {
                "status": "chapter_located", "quotes": [],
                "chapters": sorted(set(located)),
            }
    return evidence, verified


def build_character_profiles_for_novel(
    db: Session,
    novel_id: int,
    *,
    force: bool = False,
    provider=None,
    max_characters: int = MAX_PROFILES_PER_NOVEL,
    max_chapters: int = MAX_CHAPTERS,
) -> dict:
    """为一本参考书建人物写作档案（幂等；失败只留痕，不阻断）。"""
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise ValueError(f"语料 {novel_id} 不存在")
    existing = db.scalars(
        select(StyleCharacterProfile).where(StyleCharacterProfile.novel_id == novel_id)
    ).all()
    if existing and not force:
        return {"novel_id": novel_id, "profiles": len(existing), "built": False}

    cards = db.scalars(
        select(StyleVoiceCard)
        .where(
            StyleVoiceCard.novel_id == novel_id,
            StyleVoiceCard.status == "active",
        )
        .order_by(StyleVoiceCard.id)
    ).all()
    names = [str(c.name or "").strip() for c in cards if str(c.name or "").strip()]
    if not names:
        return {"novel_id": novel_id, "profiles": 0, "built": False,
                "reason": "no_voice_cards"}

    chapters = _chapter_texts(db, novel_id, max_chapters=max_chapters)
    if not chapters:
        return {"novel_id": novel_id, "profiles": 0, "built": False,
                "reason": "no_chapters"}

    from app.style.character_profile import (
        build_character_profile_prompt,
        normalize_character_profile,
    )
    from app.style.llm_json import _parse_extract_result

    profiles: list[dict] = []
    failures = 0
    for name in names[:max_characters]:
        excerpts, windows, numbers = _excerpts_for(chapters, name)
        if not excerpts:
            continue
        stats = _evidence_stats(chapters, name, windows, excerpts)
        try:
            system, user = build_character_profile_prompt(
                name, excerpts, novel_title=str(novel.title or ""),
                evidence_note=(
                    f"证据量：该角色在全本提及 {stats['mentions']} 次、"
                    f"覆盖 {stats['chapters_with_name']} 章；以下提供 "
                    f"{stats['windows']} 个原文窗口（约 {stats['chars']} 字）。"
                    "可以基于这些证据推断，但每个字段尽量给出 claims。"
                ),
            )
            raw = provider.chat(system, user) if provider is not None else ""
            parsed = _parse_extract_result(raw or "")
            if not isinstance(parsed, dict):
                continue
            parsed = _unwrap_payload(parsed, name)
            if not parsed:
                continue
            # sources=None ⇒ 非严格分支：直接取模型直出的六字段（见模块 docstring）。
            profile = normalize_character_profile(parsed, name)
            if not _has_content(profile):
                continue
            from app.style.character_profile import CHARACTER_FIELDS

            field_evidence, verified_fields = _field_evidence(
                parsed, list(zip(numbers, excerpts)), numbers)
            profile["field_evidence"] = field_evidence
            if len(verified_fields) == len(CHARACTER_FIELDS):
                status = PROFILE_EVIDENCE_VERIFIED
            elif verified_fields:
                status = PROFILE_EVIDENCE_PARTIAL
            elif any(
                str(item.get("status")) in ("observed_names", "chapter_located")
                for item in field_evidence.values()
            ):
                status = PROFILE_EVIDENCE_GROUNDED
            else:
                status = PROFILE_EVIDENCE_STATUS
            profile["evidence_status"] = status
            profile["novel_id"] = novel_id
            profile["source_windows"] = windows
            profile["source_chapters"] = numbers
            profile["evidence_stats"] = stats
            profiles.append(profile)
        except Exception as exc:  # noqa: BLE001 —— 单角色失败跳过，不阻断整本
            failures += 1
            log.warning("人物写作档案抽取失败 novel=%s name=%s: %s",
                        novel_id, name, exc)

    db.execute(delete(StyleCharacterProfile).where(
        StyleCharacterProfile.novel_id == novel_id))
    written = 0
    for item in profiles:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        card_id = "cp_" + hashlib.sha1(
            f"{novel_id}:{name}".encode("utf-8")).hexdigest()[:18]
        identity = str(item.get("身份") or "").strip()
        db.add(StyleCharacterProfile(
            novel_id=novel_id,
            card_id=card_id,
            name=name,
            role=identity[:64] or None,
            profile=item,
            source={
                "kind": "fields_with_field_evidence",
                "chapters": item.get("source_chapters") or [],
                "evidence_status": item.get("evidence_status"),
                "evidence_level": (item.get("evidence_stats") or {}).get("level"),
                "evidence_stats": item.get("evidence_stats"),
                "field_verified": sum(
                    1 for ev in (item.get("field_evidence") or {}).values()
                    if str(ev.get("status")) in (
                        "verified", "observed_names", "chapter_located")
                ),
            },
            status="active",
        ))
        written += 1
    db.commit()
    return {
        "novel_id": novel_id,
        "profiles": written,
        "built": True,
        "candidates": len(names),
        "failed": failures,
    }


def _project_character_names(project: Project) -> set[str]:
    names: set[str] = set()
    bible = getattr(project, "plot_bible", None)
    if isinstance(bible, dict):
        for item in (bible.get("characters") or []):
            if isinstance(item, dict) and str(item.get("name") or "").strip():
                names.add(str(item["name"]).strip())
    return names


def _mapped_reference_names(project: Project) -> dict[str, str]:
    """参考角色名 → 项目角色名（来自项目 character_map）。"""
    raw = getattr(project, "character_map", None)
    if not isinstance(raw, dict):
        return {}
    project_names = _project_character_names(project)
    out: dict[str, str] = {}
    for project_name, ref_name in raw.items():
        project_name = str(project_name or "").strip()
        ref_name = str(ref_name or "").strip()
        if project_name in project_names and ref_name:
            out.setdefault(ref_name, project_name)
    return out


def _clip(text: object, limit: int = ITEM_MAX_CHARS) -> str:
    s = str(text or "").strip().rstrip("。．.；;，,")
    return s if len(s) <= limit else s[:limit] + "…"


def _render_one(item: dict) -> str:
    """把一份档案渲染成短标签块（刻意不写成整段设定文档，避免被照抄）。"""
    field_evidence = item.get("field_evidence") or {}
    stats = item.get("evidence_stats") or {}
    is_deep = (item.get("depth") == "deep"
               or str(stats.get("level") or "") == "deep")
    item_limit = DEEP_ITEM_MAX_CHARS if is_deep else ITEM_MAX_CHARS
    list_limit = DEEP_MAX_LIST_ITEMS if is_deep else MAX_LIST_ITEMS
    relation_limit = DEEP_MAX_RELATIONS if is_deep else MAX_RELATIONS
    speech_limit = DEEP_SPEECH_CHARS if is_deep else 140
    one_char_limit = (DEEP_MAX_ONE_CHARACTER_CHARS if is_deep
                      else MAX_ONE_CHARACTER_CHARS)

    def _mark(field: str) -> str:
        status = str((field_evidence.get(field) or {}).get("status") or "inferred")
        # claim 定位成功、或有已验证观察引文 → 不加「推断」标记；
        # 仅人名/章号可定位、或纯推断 → 仍加标记。
        if status in ("verified", "observed_extracts"):
            return ""
        level = str((stats.get("level") or ""))
        return "〔推断·深度证据〕" if level == "deep" else "〔推断〕"

    parts: list[str] = []
    name = str(item.get("name") or "").strip() or "未知角色"
    ident = _clip(item.get("身份"), 90 if not is_deep else 160)
    parts.append(f"{name}（{ident}{_mark('身份')}）" if ident else name)
    mapped_from = str(item.get("_mapped_from") or "").strip()
    if mapped_from:
        parts.append(f"（对应参考角色：{mapped_from}，只借行为逻辑）")
    level_cn = {"rich": "证据充足", "medium": "证据中等",
                "thin": "证据不足",
                "deep": "深度画像"}.get(str(stats.get("level")), "")
    evidence_text = ""
    if stats:
        evidence_text = (
            f"证据：{stats.get('windows', 0)} 窗口/"
            f"{stats.get('chapters_with_name', 0)} 章/"
            f"提及 {stats.get('mentions', 0)} 次"
        )
        if level_cn:
            evidence_text += f"（{level_cn}）"
    parts.append("模型归纳"
                 + (f"；{evidence_text}" if evidence_text else "")
                 + "；〔推断〕字段无逐句证据")

    speech = _clip(item.get("说话方式"), speech_limit)
    if speech:
        parts.append(f"说话{_mark('说话方式')}：{speech}")

    def _items(field: str, limit: int | None = None) -> list[str]:
        raw = item.get(field)
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            return []
        return [_clip(x, item_limit) for x in raw
                if str(x or "").strip()][:list_limit if limit is None else limit]

    actions = _items("行为倾向")
    if actions:
        parts.append("行为" + _mark("行为倾向") + "：" + "；".join(actions))
    bottom = _items("性格底线", 6 if is_deep else 3)
    if bottom:
        parts.append("底线" + _mark("性格底线") + "：" + "；".join(bottom))

    relations = item.get("关系网")
    if isinstance(relations, dict) and relations:
        rel_parts: list[str] = []
        for person, rel in list(relations.items())[:relation_limit]:
            if not isinstance(rel, dict):
                rel = {}
            address = _clip(rel.get("称呼"), 40 if not is_deep else 60)
            attitude = _clip(rel.get("态度"), 40 if not is_deep else item_limit)
            label = str(person).strip()
            detail: list[str] = []
            if address:
                detail.append(f"称呼「{address}」")
            if attitude:
                detail.append(attitude)
            if label:
                rel_parts.append(f"{label}({'，'.join(detail)})" if detail else label)
        if rel_parts:
            parts.append("关系" + _mark("关系网") + "：" + "；".join(rel_parts))

    history = _items("关键经历", 6 if is_deep else 3)
    if history:
        parts.append("经历" + _mark("关键经历") + "：" + "；".join(history))

    out = "。".join(p for p in parts if p)
    if len(out) > one_char_limit:
        out = out[:one_char_limit].rstrip("；;，, ") + "…"
    return out


def render_character_profiles_block(
    db: Session,
    project: Project,
    *,
    max_chars: int = MAX_BLOCK_CHARS,
) -> str:
    """按项目人物注入人物写作档案；渲染失败/无匹配返回空串。

    只给「项目人物与参考书角色同名」的角色——与旧 L2 `_character_profile_block`
    同规则；不把参考书人名、情节带进原创正文。
    """
    ids: list[int] = []
    for raw in (getattr(project, "reference_novel_ids", None) or []):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not ids:
        return ""
    wanted = _project_character_names(project)
    mapped = _mapped_reference_names(project)
    if not wanted and not mapped:
        return ""
    rows = db.scalars(
        select(StyleCharacterProfile)
        .where(
            StyleCharacterProfile.novel_id.in_(ids),
            StyleCharacterProfile.status == "active",
        )
        .order_by(StyleCharacterProfile.novel_id, StyleCharacterProfile.id)
    ).all()
    if not rows:
        return ""
    blocks: list[str] = []
    deep_any = False
    for row in rows:
        name = str(row.name or "").strip()
        if not name:
            continue
        if name not in wanted and name not in mapped:
            continue
        item = dict(row.profile or {})
        label = mapped.get(name)
        if label:
            item["name"] = label
            item["_mapped_from"] = name
        else:
            item.setdefault("name", name)
        if ((getattr(row, "depth", None) or item.get("depth")) == "deep"
                or str((item.get("evidence_stats") or {}).get("level")) == "deep"):
            deep_any = True
        try:
            text = _render_one(item)
        except Exception as exc:  # noqa: BLE001 —— 单角色渲染失败跳过
            log.warning("人物写作档案渲染失败 novel=%s name=%s: %s",
                        row.novel_id, name, exc)
            continue
        if text:
            blocks.append(text)
        if len(blocks) >= 4:
            break
    if not blocks:
        return ""
    header = "【参考书人物写作档案（模型归纳的行为逻辑，只借写法不照搬人名/情节）】"
    body = "\n".join(f"- {block}" for block in blocks)
    budget = max(max_chars, DEEP_MAX_BLOCK_CHARS) if deep_any else max_chars
    if len(body) > budget:
        body = body[:budget].rsplit("\n", 1)[0]
    return f"{header}\n{body}"


def render_reference_character_block(
    db: Session,
    project: Project,
    character: str,
    *,
    max_chars: int = DEEP_MAX_ONE_CHARACTER_CHARS,
) -> str:
    """角色对话用：只渲染**该角色**在参考书里的人物档案（deep 优先）。

    为什么单独一个入口：`render_character_profiles_block` 是给「写正文」用的——
    它会注入项目里的多个人物，并在块头写「只借写法不照搬人名/情节」。
    角色扮演是**正以这个角色的身份说话**，需要的是他本人的档案，不是
    「项目角色借用参考角色写法」；两者口径不同，不能共用同一个过滤。

    `character` 可以是参考角色名（直接命中档案），也可以是项目角色名
    （有 `character_map` 时按映射找到对应参考角色）。
    """
    ids: list[int] = []
    for raw in (getattr(project, "reference_novel_ids", None) or []):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    name = str(character or "").strip()
    if not ids or not name:
        return ""
    # `_mapped_reference_names` 返回「参考角色名 → 项目角色名」，这里要反向查。
    mapped = _mapped_reference_names(project)
    ref_name = {proj: ref for ref, proj in mapped.items()}.get(name, name)
    rows = db.scalars(
        select(StyleCharacterProfile)
        .where(
            StyleCharacterProfile.novel_id.in_(ids),
            StyleCharacterProfile.status == "active",
        )
        .order_by(StyleCharacterProfile.id)
    ).all()
    candidates = []
    for row in rows:
        if str(row.name or "").strip() != ref_name:
            continue
        item = dict(row.profile or {})
        is_deep = (
            (getattr(row, "depth", None) or item.get("depth")) == "deep"
            or str((item.get("evidence_stats") or {}).get("level")) == "deep"
        )
        candidates.append((0 if is_deep else 1, row.id, item))
    if not candidates:
        return ""
    candidates.sort(key=lambda it: (it[0], it[1]))
    item = dict(candidates[0][2])
    item.setdefault("name", name)
    try:
        text = _render_one(item)
    except Exception as exc:  # noqa: BLE001 —— 单角色渲染失败返回空块
        log.warning("角色对话人物档案渲染失败: %s", exc)
        return ""
    header = f"【参考书人物档案：{name}（只借行为逻辑，不搬原文情节）】"
    block = f"{header}\n- {text}"
    return block if len(block) <= max_chars else block[:max_chars].rstrip() + "…"
