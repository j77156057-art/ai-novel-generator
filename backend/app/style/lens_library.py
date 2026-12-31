"""新引擎镜头档案：书级产物（`StyleNarrativeLens`）+ 项目级战绩 overlay。

## 与旧引擎的差异（Round46，2026-12-30）

旧实现：项目级、`lens_jobs` 全本分片分析（fast 档约 16 次调用，其中
`max_lenses*3` 次用于「高/低信号场景成对验证」）、写仓库文件
`backend/data/narrative_lenses.json`、渲染固定 4 镜头 + 8 模式卡。

新实现改为「书级 + 在线进化」：

1. **书级产物**：`novel_id` 一行，多项目复用，不重复付费；
2. **去掉离线成对验证**：每个候选镜头省 3 次调用。镜头初始胜率记 0.5（中性），
   生成后由 `apply_lens_usage` 按门禁结果更新；`usage>=8 且 win_rate<0.25`
   自动 retired（Round62 调参：旧 5 次/0.35 在 10 章长跑里退了 2/3 的镜头，
   相当于一失败就轮换）——判别力交给**真实生成反馈**，而不是小模型离线投票；
3. **不写仓库文件**：旧实现蒸馏时读写 `backend/data/narrative_lenses.json`，
   pipeline 里那样做会脏 git 且多进程冲突；这里只读该文件作为**跨书镜头池**
   （冷启动参考），不写回；
4. **不存原文例子**：旧注册表 examples 直接带参考书人物/情节，渲染等于把参考书
   内容喂给模型。这里只留 名称 / 功能 / 信号 / 提问；
5. **动态渲染**：按本章大纲与场景类型挑 2 个镜头 + 3 张模式卡，而不是固定 4+8；
6. **专名兜底**：用该书 `StyleVoiceCard` 的角色名做确定性替换（新引擎没有
   专名表），挡住「参考书人名出现在镜头文本」这种泄漏。

调用量：每本书 **4 次**（3 章挖模式 + 1 次发现镜头），对比旧 fast 档 16 次。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    Project,
    RawNovel,
    StyleNarrativeLens,
    StyleVoiceCard,
)

log = logging.getLogger(__name__)

#: 产物版本：结构变化时 +1，旧行会被判定为过期。
LENS_VERSION = 1
#: 每本书最多保留几张模式卡 / 几个镜头。
MAX_PATTERNS = 8
MAX_LENSES = 3
#: 抽样章数（每章一次模式挖掘调用）。
SAMPLE_CHAPTERS = 3
#: 单章塞进 prompt 的字数上限。
CHAPTER_EXCERPT_CHARS = 6000
#: 渲染默认条数（动态挑）。
RENDER_LENSES = 2
RENDER_PATTERNS = 3
#: 跨书镜头池（只读，作为冷启动参考）。
DEFAULT_POOL = Path(__file__).resolve().parents[2] / "data" / "narrative_lenses.json"
#: 角色名替换后的占位符。
NAME_PLACEHOLDER = "某角色"
#: 镜头退休阈值（Round62 调参）：旧值 5 次/0.35 在 10 章长跑里退了 2/3 的镜头，
#: 且一次失败就让胜率掉到 0.4，等于「一失败就轮换」。改为至少 8 次使用、
#: 胜率低于 0.25 才退休；未满样本的镜头在排序里仍有保底。
RETIRE_MIN_USAGE = 8
RETIRE_WIN_RATE = 0.25


def _chapter_texts(db: Session, novel_id: int, *, max_chapters: int = 300) -> list[tuple[int, str]]:
    from app.style.character_profile_store import _chapter_texts as _impl

    return _impl(db, novel_id, max_chapters=max_chapters)


def _character_names(db: Session, novel_id: int) -> list[str]:
    """该书声纹卡角色名（新引擎里唯一可靠的「这本书的人名」来源）。"""
    rows = db.scalars(
        select(StyleVoiceCard).where(
            StyleVoiceCard.novel_id == novel_id,
            StyleVoiceCard.status == "active",
        )
    ).all()
    return [str(r.name or "").strip() for r in rows if str(r.name or "").strip()]


def _scrub(text: object, names: list[str], title: str = "") -> str:
    """把参考书角色名/书名替换成占位符（确定性，不依赖专名表）。"""
    out = str(text or "").strip()
    for name in sorted(names, key=len, reverse=True):
        if len(name) >= 2 and name in out:
            out = out.replace(name, NAME_PLACEHOLDER)
    if title and len(title) >= 2 and title in out:
        out = out.replace(title, "本书")
    return out


def _sample_chapters(
    db: Session, novel_id: int, chapters: list[tuple[int, str]],
) -> list[tuple[int, str]]:
    """按 story_map 的节拍标签抽 3 章（情绪峰 / 对白密集 / 铺陈 各一，缺则补）。"""
    from app.style.story_map import load_story_map

    by_no = {ch: text for ch, text in chapters}
    picked: list[int] = []
    payload = load_story_map(db, novel_id) or {}
    wanted = ("情绪峰", "对白密集", "铺陈")
    beats = payload.get("beats") or []
    for beat in wanted:
        for row in beats:
            try:
                no = int(row.get("chapter_no") or 0)
            except (TypeError, ValueError):
                continue
            if row.get("beat") == beat and no in by_no and no not in picked:
                picked.append(no)
                break
    if len(picked) < SAMPLE_CHAPTERS:
        # 缺口按章长补（长章信息量更大）。
        for no, _text in sorted(
            ((no, text) for no, text in by_no.items() if no not in picked),
            key=lambda item: -len(item[1]),
        ):
            picked.append(no)
            if len(picked) >= SAMPLE_CHAPTERS:
                break
    return [(no, by_no[no][:CHAPTER_EXCERPT_CHARS]) for no in picked]


def _pool_names() -> list[str]:
    """跨书镜头池里的镜头名（冷启动时告诉模型「别重复造已有角度」）。"""
    try:
        data = json.loads(DEFAULT_POOL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [str(item.get("name") or "").strip() for item in (data.get("lenses") or [])
            if isinstance(item, dict) and str(item.get("name") or "").strip()]


def _sanitize_patterns(patterns: list[dict], names: list[str], title: str) -> list[dict]:
    out: list[dict] = []
    for item in patterns:
        if not isinstance(item, dict):
            continue
        name = _scrub(item.get("name"), names, title)
        function = _scrub(item.get("function"), names, title)
        if not name or not function:
            continue
        row = {
            "name": name[:40],
            "function": function[:200],
            "setup_signals": [_scrub(x, names, title)[:80]
                              for x in (item.get("setup_signals") or [])][:3],
            "escalation_signals": [_scrub(x, names, title)[:80]
                                   for x in (item.get("escalation_signals") or [])][:3],
            "payoff_signals": [_scrub(x, names, title)[:80]
                               for x in (item.get("payoff_signals") or [])][:3],
        }
        row["setup_signals"] = [x for x in row["setup_signals"] if x]
        row["escalation_signals"] = [x for x in row["escalation_signals"] if x]
        row["payoff_signals"] = [x for x in row["payoff_signals"] if x]
        if not (row["setup_signals"] or row["escalation_signals"] or row["payoff_signals"]):
            continue
        out.append(row)
    return out


def _sanitize_lenses(lenses: list[dict], names: list[str], title: str) -> list[dict]:
    out: list[dict] = []
    for item in lenses:
        if not isinstance(item, dict):
            continue
        name = _scrub(item.get("name"), names, title)
        question = _scrub(item.get("question"), names, title)
        signals = [_scrub(x, names, title)[:80] for x in (item.get("signals") or [])][:3]
        signals = [x for x in signals if x]
        if not name or not question or not signals:
            continue
        out.append({
            "id": str(item.get("id") or name)[:20],
            "name": name[:40],
            "meta_level": str(item.get("meta_level") or "structure")[:20],
            "question": question[:200],
            "signals": signals,
            "status": "active",
            "usage": 0,
            "win_rate": 0.5,  # 中性先验：判别力交给生成反馈（在线进化）
            "source": "book_library",
        })
    return out


def build_lenses_for_novel(
    db: Session,
    novel_id: int,
    *,
    force: bool = False,
    provider=None,
    max_patterns: int = MAX_PATTERNS,
    max_lenses: int = MAX_LENSES,
) -> dict:
    """为一本参考书建镜头档案（幂等；失败留痕，不阻断主产物）。

    调用量：抽样 3 章各 1 次模式挖掘 + 1 次镜头发现 = 4 次（无离线验证）。
    """
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise ValueError(f"语料 {novel_id} 不存在")
    existing = db.scalar(
        select(StyleNarrativeLens).where(StyleNarrativeLens.novel_id == novel_id)
    )
    if existing is not None and not force:
        payload = existing.payload if isinstance(existing.payload, dict) else {}
        return {"novel_id": novel_id, "built": False,
                "lenses": len(payload.get("lenses") or []),
                "patterns": len(payload.get("patterns") or [])}

    chapters = _chapter_texts(db, novel_id)
    if not chapters:
        return {"novel_id": novel_id, "built": False, "reason": "no_chapters"}
    sampled = _sample_chapters(db, novel_id, chapters)
    if not sampled:
        return {"novel_id": novel_id, "built": False, "reason": "no_sample"}

    from app.eval.analyzer import chapters_from_pairs
    from app.eval.lens_discovery import discover_lenses
    from app.eval.pattern_miner import mine_patterns

    names = _character_names(db, novel_id)
    title = str(novel.title or "")
    usage = {"calls": 0}
    try:
        chapter_objs = chapters_from_pairs(sampled)
        mined = mine_patterns(
            provider, chapter_objs,
            source_book=title,
            max_per_chapter=3,
            max_total=max_patterns,
        )
        usage["calls"] += int(mined.get("calls") or 0)
        patterns = _sanitize_patterns(
            [p.to_dict() if hasattr(p, "to_dict") else dict(p)
             for p in (mined.get("patterns") or [])],
            names, title,
        )
        if not patterns:
            raise ValueError("没有产出模式卡（模型不可用或返回格式不合法）")
        discovered = discover_lenses(
            provider, [p for p in (mined.get("patterns") or [])],
            existing_lenses=_pool_names(),
            source_book=title,
            key_chapter_count=len(sampled),
            max_lenses=max_lenses,
        )
        usage["calls"] += int(discovered.get("calls") or 0)
        lenses = _sanitize_lenses(
            [l.to_dict() if hasattr(l, "to_dict") else dict(l)
             for l in (discovered.get("lenses") or [])],
            names, title,
        )
    except Exception as exc:  # noqa: BLE001 —— 镜头档案是增强，不阻断主产物
        log.warning("镜头档案抽取失败 novel=%s: %s", novel_id, exc)
        return {"novel_id": novel_id, "built": False,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}"}

    payload = {
        "version": LENS_VERSION,
        "source_chapters": [no for no, _ in sampled],
        "patterns": patterns,
        "lenses": lenses,
        "strategy": "online_evolution_no_offline_verify",
        "usage": usage,
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    db.execute(delete(StyleNarrativeLens).where(
        StyleNarrativeLens.novel_id == novel_id))
    db.add(StyleNarrativeLens(
        novel_id=novel_id, payload=payload,
        signature={"version": LENS_VERSION, "chapters": [no for no, _ in sampled]},
        status="active",
    ))
    db.commit()
    return {"novel_id": novel_id, "built": True,
            "lenses": len(lenses), "patterns": len(patterns),
            "calls": usage["calls"], "chapters": [no for no, _ in sampled]}


def _project_ref_ids(project: Project) -> list[int]:
    ids: list[int] = []
    for raw in (getattr(project, "reference_novel_ids", None) or []):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    return ids


def _load_payloads(db: Session, project: Project) -> list[dict]:
    ids = _project_ref_ids(project)
    if not ids:
        return []
    rows = db.scalars(
        select(StyleNarrativeLens)
        .where(StyleNarrativeLens.novel_id.in_(ids),
               StyleNarrativeLens.status == "active")
        .order_by(StyleNarrativeLens.novel_id, StyleNarrativeLens.id)
    ).all()
    return [dict(row.payload or {}) for row in rows]


def _bigrams(text: str) -> set[str]:
    compact = re.sub(r"\s+", "", str(text or ""))
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


def _overlay_lenses(project: Project) -> dict[str, dict]:
    payload = getattr(project, "narrative_lenses", None)
    if not isinstance(payload, dict):
        return {}
    return {
        str(item.get("name") or ""): item
        for item in (payload.get("lenses") or [])
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    }


def render_lens_block_for_project(
    db: Session,
    project: Project,
    *,
    outline: str = "",
    genre: str = "",
    max_lenses: int = RENDER_LENSES,
    max_patterns: int = RENDER_PATTERNS,
    used_lenses: list[dict] | None = None,
) -> str:
    """新引擎镜头块：书级档案 + 项目 overlay，按本章大纲动态挑条目。

    历史遗留的完整项目级 JSON 档案（`projects.narrative_lenses` 里带
    `fingerprint`）已不再生成，也不会走这里；本函数只把该书级档案与
    项目战绩 overlay 合并渲染。
    """
    payloads = _load_payloads(db, project)
    if not payloads:
        return ""
    overlay = _overlay_lenses(project)

    patterns: dict[str, dict] = {}
    lenses: dict[str, dict] = {}
    for payload in payloads:
        for item in (payload.get("patterns") or []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            patterns.setdefault(name, dict(item))
        for item in (payload.get("lenses") or []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            row = dict(item)
            state = overlay.get(name) or {}
            if state:
                row["usage"] = state.get("usage", row.get("usage") or 0)
                row["win_rate"] = state.get("win_rate", row.get("win_rate") or 0.5)
                row["status"] = state.get("status", row.get("status") or "active")
            if row.get("status") == "retired":
                continue
            lenses.setdefault(name, row)
    if not lenses and not patterns:
        return ""

    context = " ".join(part for part in (outline, genre) if part).strip()
    grams = _bigrams(context)

    def _effective_win_rate(item: dict) -> float:
        """排序用的胜率先验（Round47）。

        旧口径直接比 `win_rate`：未用过的镜头默认 0.5，用过的失败一次降到 0.4，
        于是「新镜头 0.5 > 用过的 0.4」——实测第 5 章就把两个已用镜头换掉了，
        长跑会变成「一失败就换」的轮换。这里对未用镜头给 0.45（不确定先验），
        对已用但还没到退休阈值（usage<RETIRE_MIN_USAGE）的镜头给 0.5 保底，
        先让它们跑满样本。
        """
        usage = int(item.get("usage") or 0)
        rate = float(item.get("win_rate") or 0.5)
        if usage <= 0:
            return 0.45
        if usage < RETIRE_MIN_USAGE:
            return max(rate, 0.5)
        return rate

    def _rank(item: dict, key: str) -> tuple:
        text = " ".join(str(item.get(field) or "") for field in
                        ("name", "question", "signals", "function") if field in item)
        if isinstance(item.get("signals"), list):
            text += " " + " ".join(str(x) for x in item["signals"])
        return (-(len(grams & _bigrams(text))),
                -_effective_win_rate(item),
                -int(item.get("usage") or 0),
                key)

    picked_lenses = sorted(lenses.values(), key=lambda it: _rank(it, str(it.get("name"))))[:max_lenses]
    picked_patterns = sorted(patterns.values(), key=lambda it: _rank(it, str(it.get("name"))))[:max_patterns]
    if not picked_lenses and not picked_patterns:
        return ""
    from app.eval.injection import render_lens_block

    return render_lens_block(
        {"lenses": picked_lenses, "patterns": picked_patterns},
        max_lenses=max_lenses, max_patterns=max_patterns,
        used_lenses=used_lenses,
    )


def apply_lens_usage(
    db: Session, project: Project, used_lenses: list[dict], *, failed: bool,
) -> int:
    """新引擎项目的镜头战绩 overlay（写回 `projects.narrative_lenses`）。

    书级产物是共享的，不能按项目写胜率；这里只把「本项目用过哪些镜头、
    几次、失败时衰减多少」记在项目 JSON 里，供下次渲染排序与自动退休。
    """
    if not used_lenses:
        return 0
    payload = getattr(project, "narrative_lenses", None)
    payload = dict(payload) if isinstance(payload, dict) else {}
    lenses = [dict(item) for item in (payload.get("lenses") or [])
              if isinstance(item, dict)]
    by_name = {str(item.get("name") or ""): item for item in lenses}
    updated = 0
    for used in used_lenses:
        if not isinstance(used, dict):
            continue
        name = str(used.get("name") or "").strip()
        if not name:
            continue
        row = by_name.get(name)
        if row is None:
            row = {"name": name, "id": str(used.get("id") or name)[:20],
                   "usage": 0, "win_rate": 0.5, "status": "active",
                   "source": "generation_feedback"}
            lenses.append(row)
            by_name[name] = row
        row["usage"] = int(row.get("usage") or 0) + 1
        if failed:
            row["win_rate"] = round(0.8 * float(row.get("win_rate") or 0.5), 4)
        if (row["usage"] >= RETIRE_MIN_USAGE
                and float(row["win_rate"] or 0.0) < RETIRE_WIN_RATE):
            row["status"] = "retired"
        updated += 1
    payload["lenses"] = lenses
    payload["library"] = "book_overlay"
    project.narrative_lenses = payload
    db.commit()
    return updated
