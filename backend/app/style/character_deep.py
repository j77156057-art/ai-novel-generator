"""人物深度画像：全量出场 map-reduce（证据优先，推断有据可查）。

## 与 lite 档案的区别

- lite（`character_profile_store.build_character_profiles_for_novel`）：每角色 1 次调用，
  抽样 12 章/18K 字，直接出六字段 + claims；
- deep（本模块）：把角色在全书出场的窗口切成 ≤max_groups 组，每组一次 **map** 调用只抽
  「可核验观察」（field + fact + 逐字 quote + 章号），quote 回原文定位后才进入 **reduce**；
  reduce 一次调用把已验证观察归纳成六字段画像，并给字段级 claims。

产物写 `StyleCharacterProfile`（`depth="deep"`），与 lite 同一行：深度完成后覆盖 lite，
jobs/UI 用 `depth` 区分。调用量 = 角色数 × (分组数 + 1)（无额外校验调用）。
"""
from __future__ import annotations

import hashlib
import contextvars
import logging
import os
import re
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor, as_completed

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    RawNovel,
    StyleCharacterProfile,
    StyleVoiceCard,
)

log = logging.getLogger(__name__)

#: 每个角色最多分几组（每组一次 map 调用）。
MAX_GROUPS_DEFAULT = 8
MAX_GROUPS_LIMIT = 16
#: map 并发（Round69）：窗口组并行跑，缩短深度画像墙钟。
#: 可用环境变量 `CHARACTER_DEEP_MAP_CONCURRENCY` 覆盖（1–6）。
DEFAULT_MAP_CONCURRENCY = 3
MAX_MAP_CONCURRENCY = 6
#: 每组目标字数。
GROUP_CHARS = 16000
#: 每个角色最多送入窗口数。
MAX_WINDOWS_PER_CHARACTER = 32
#: 单窗口前后文。
WINDOW_LEFT = 450
WINDOW_RIGHT = 750
#: 每角色最多建几份（默认/上限）。
MAX_CHARACTERS_DEFAULT = 3
MAX_CHARACTERS_LIMIT = 6
#: reduce 阶段最多喂多少条观察。
MAX_OBSERVATIONS = 120
#: 估算：一次调用平均 tokens（用于 UI 预估，非计量）。
EST_TOKENS_PER_CALL = 15000

QUOTE_MIN = 6
JSON_BLOCK = re.compile(r"```(?:json)?\s*\n(.*?)\n```", re.DOTALL)


@dataclass
class DeepResult:
    novel_id: int
    characters: list[str] = field(default_factory=list)
    profiles: int = 0
    calls: int = 0
    observations: int = 0
    rejected_observations: int = 0
    groups: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "novel_id": self.novel_id, "characters": self.characters,
            "profiles": self.profiles, "calls": self.calls,
            "observations": self.observations,
            "rejected_observations": self.rejected_observations,
            "groups": self.groups, "errors": self.errors,
        }


def _norm(text: object) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _parse_json(raw: str) -> dict:
    text = str(raw or "").strip()
    try:
        value = __import__("json").loads(text)
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        pass
    match = JSON_BLOCK.search(text)
    if match:
        try:
            value = __import__("json").loads(match.group(1))
            return value if isinstance(value, dict) else {}
        except (ValueError, TypeError):
            pass
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            value = __import__("json").loads(match.group(0))
            return value if isinstance(value, dict) else {}
        except (ValueError, TypeError):
            pass
    return {}


def corpus_chapters(db: Session, novel_id: int) -> list[tuple[int, str]]:
    from app.style.character_profile_store import _chapter_texts

    return _chapter_texts(db, novel_id, max_chapters=300)


def available_characters(db: Session, novel_id: int) -> list[str]:
    """声纹卡里的角色（已做姓名归一化），主角/女主优先。"""
    rows = db.scalars(
        select(StyleVoiceCard).where(
            StyleVoiceCard.novel_id == novel_id,
            StyleVoiceCard.status == "active",
        ).order_by(StyleVoiceCard.id)
    ).all()
    rank = {"主角": 0, "女主": 1, "男主": 1, "长辈": 2}
    ordered = sorted(
        rows,
        key=lambda row: (rank.get(str(row.role or "").strip(), 3), int(row.id)),
    )
    return [str(row.name or "").strip() for row in ordered
            if str(row.name or "").strip()]


def select_characters(
    db: Session, novel_id: int, characters: list[str] | None,
    *, max_characters: int = MAX_CHARACTERS_DEFAULT,
) -> tuple[list[str], list[str]]:
    """返回 (选中的角色, 非法角色名)。"""
    available = available_characters(db, novel_id)
    if characters:
        wanted = [str(x).strip() for x in characters if str(x or "").strip()]
        invalid = [x for x in wanted if x not in available]
        selected = [x for x in wanted if x in available]
        return selected, invalid
    return available[:max(1, int(max_characters))], []


def _windows_for_character(
    chapters: list[tuple[int, str]], name: str, *, max_windows: int,
) -> tuple[list[dict], dict]:
    """全书出场窗口：每章取名字附近首/尾窗口，按章均匀抽样到 max_windows。"""
    hits: list[tuple[int, str, list[int]]] = []
    mentions = 0
    for chapter_no, text in chapters:
        positions = [m.start() for m in re.finditer(re.escape(name), text)]
        if not positions:
            continue
        mentions += len(positions)
        hits.append((int(chapter_no), text, positions))
    if not hits:
        return [], {"mentions": 0, "chapters_with_name": 0}
    # 章数超过预算时均匀抽样，保证覆盖全书而不是只挑前几章。
    budget_chapters = max(1, max_windows // 2)
    if len(hits) > budget_chapters:
        step = max(1, len(hits) // budget_chapters)
        hits = hits[::step][:budget_chapters]
    windows: list[dict] = []
    for chapter_no, text, positions in hits:
        picked = positions[:1]
        if len(positions) > 1 and positions[-1] - positions[0] > WINDOW_RIGHT:
            picked.append(positions[-1])
        for pos in picked:
            if len(windows) >= max_windows:
                break
            left = max(0, pos - WINDOW_LEFT)
            right = min(len(text), pos + WINDOW_RIGHT)
            excerpt = text[left:right]
            if excerpt:
                windows.append({"chapter": chapter_no, "start": left,
                                "end": left + len(excerpt), "quote": excerpt})
        if len(windows) >= max_windows:
            break
    return windows, {"mentions": mentions,
                     "chapters_with_name": len(hits)}


def _group_windows(windows: list[dict], *, max_groups: int) -> list[list[dict]]:
    """把窗口按章合并成 ≤max_groups 组、每组 ≤GROUP_CHARS 字。"""
    groups: list[list[dict]] = []
    current: list[dict] = []
    size = 0
    for window in windows:
        length = len(window.get("quote") or "")
        if current and size + length > GROUP_CHARS:
            groups.append(current)
            current, size = [], 0
        current.append(window)
        size += length
    if current:
        groups.append(current)
    # 组数超过上限时均匀合并（保证每组仍有内容）。
    if len(groups) > max_groups:
        step = max(1, len(groups) // max_groups)
        merged: list[list[dict]] = []
        for index in range(0, len(groups), step):
            chunk = [w for group in groups[index:index + step] for w in group]
            merged.append(chunk)
        groups = merged[:max_groups]
    return groups


def _map_concurrency(group_count: int, override: int | None = None) -> int:
    """本次 map 并发数：环境变量/显式参数 → clamp 到 [1, 6] 且不超过组数。"""
    raw = os.environ.get("CHARACTER_DEEP_MAP_CONCURRENCY")
    try:
        workers = int(override if override is not None
                      else (raw if raw not in (None, "") else DEFAULT_MAP_CONCURRENCY))
    except (TypeError, ValueError):
        workers = DEFAULT_MAP_CONCURRENCY
    return max(1, min(workers, MAX_MAP_CONCURRENCY, max(1, int(group_count))))


def _run_map_groups(
    provider, name: str, groups: list[list[dict]], *,
    concurrency: int, tick,
) -> list[tuple[list[dict], int, str | None]]:
    """并发跑 map 组；返回按组序排列的 (accepted, rejected, error)。

    每个任务用 `contextvars.copy_context()` 包一层：provider 计量依赖
    contextvar 里的 project/source，不复制上下文的话线程池里的调用会
    记成 NULL 来源（R63/R64 刚修过的计费归属会再次丢失）。
    """
    results: dict[int, tuple[list[dict], int, str | None]] = {}

    def work(index: int, group: list[dict]) -> tuple[list[dict], int]:
        raw = provider.chat(*_map_prompt(name, group))
        parsed = _parse_json(raw)
        accepted, bad = _verify_observations(parsed, group, name)
        return accepted, bad

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures: dict = {}
        for index, group in enumerate(groups, start=1):
            ctx = contextvars.copy_context()
            futures[pool.submit(ctx.run, work, index, group)] = index
        for future in as_completed(futures):
            index = futures[future]
            try:
                accepted, bad = future.result()
            except Exception as exc:  # noqa: BLE001 - 单组失败继续
                results[index] = ([], 0, f"{name} map {index}: {type(exc).__name__}")
            else:
                results[index] = (accepted, bad, None)
            tick(f"{name}: map {index}/{len(groups)}")
    return [results[index] for index in sorted(results)]


MAP_SYSTEM = (
    "你是小说审读员。下面给出一个角色在若干章节的原文窗口。\n"
    "只做**观察抽取**，不要写性格结论、不要评价、不要总结。\n"
    "每条观察必须：\n"
    "1. field 是六字段之一：身份 / 说话方式 / 行为倾向 / 性格底线 / 关系网 / 关键经历；\n"
    "2. fact 是一句可核验的观察（谁在什么情境做了什么/说了什么）；\n"
    "3. quote 从给定窗口里**逐字复制** 6–80 字原文；\n"
    "4. chapter 是窗口标注的章号。\n"
    "输出 JSON：{\"observations\":[{\"field\":\"行为倾向\",\"fact\":\"…\",\"quote\":\"…\",\"chapter\":1}]}"
    "；没有就返回空数组。不要解释。"
)

REDUCE_SYSTEM = (
    "你是人物档案编辑。下面是一个角色在全书中的**已核验观察**（每条都有逐字引文和章号）。\n"
    "请归纳成六字段写作档案：身份 / 说话方式 / 行为倾向 / 性格底线 / 关系网 / 关键经历。\n"
    "要求：\n"
    "- 每个字段尽量给出 claims 数组：{field, quote, chapter}，quote 必须来自下面观察的引文；\n"
    "- 行为倾向写「情境→反应」，底线用否定式，关系网每人七字段；\n"
    "- 没有依据的字段留空或标注 inferred，不要编造；\n"
    "- 输出 JSON，顶层就是档案对象：**每个字段既要给内容，也要给 claims**。\n"
    "格式示例：{\"name\":\"角色\",\"身份\":\"一句话身份\",\"说话方式\":\"…\","
    "\"行为倾向\":[\"情境→反应\"],\"性格底线\":[\"不会…\"],"
    "\"关系网\":{\"对方\":{\"称呼\":\"…\",\"态度\":\"…\"}},"
    "\"关键经历\":[\"第N章：…\"],"
    "\"claims\":[{\"field\":\"行为倾向\",\"quote\":\"…\",\"chapter\":1}]}\n"
    "不要只输出 claims 而没有字段内容；没有依据的字段留空。"
)


def _map_prompt(name: str, group: list[dict]) -> tuple[str, str]:
    parts = [f"角色：{name}"]
    for window in group:
        parts.append(f"[第{window['chapter']}章]\n{window.get('quote') or ''}")
    return MAP_SYSTEM, "\n\n---\n\n".join(parts)


def _reduce_prompt(name: str, observations: list[dict]) -> tuple[str, str]:
    import json

    body = json.dumps({"character": name, "observations": observations[:MAX_OBSERVATIONS]},
                      ensure_ascii=False)
    return REDUCE_SYSTEM, body


def _verify_observations(
    parsed: dict, group: list[dict], name: str,
) -> tuple[list[dict], int]:
    from app.style.character_profile import CHARACTER_FIELDS

    by_chapter = {int(w["chapter"]): _norm(w.get("quote")) for w in group}
    all_text = "\n".join(_norm(w.get("quote")) for w in group)
    accepted: list[dict] = []
    rejected = 0
    for item in parsed.get("observations") or []:
        if not isinstance(item, dict):
            rejected += 1
            continue
        field = str(item.get("field") or "").strip()
        fact = str(item.get("fact") or "").strip()
        quote = str(item.get("quote") or "").strip()
        try:
            chapter = int(item.get("chapter") or 0)
        except (TypeError, ValueError):
            chapter = 0
        quote_n = _norm(quote)
        if (field not in CHARACTER_FIELDS or len(fact) < 4
                or len(quote_n) < QUOTE_MIN or chapter <= 0):
            rejected += 1
            continue
        located = quote_n in by_chapter.get(chapter, "") or (
            len(quote_n) >= QUOTE_MIN and quote_n in all_text)
        if not located:
            rejected += 1
            continue
        accepted.append({"field": field, "fact": fact[:200],
                         "quote": quote[:160], "chapter": chapter})
    return accepted, rejected


def _store_profile(
    db: Session, novel_id: int, name: str, profile: dict,
    source: dict | None = None,
) -> None:
    card_id = "cp_" + hashlib.sha1(
        f"{novel_id}:{name}".encode("utf-8")).hexdigest()[:18]
    row = db.scalar(
        select(StyleCharacterProfile).where(
            StyleCharacterProfile.novel_id == novel_id,
            StyleCharacterProfile.card_id == card_id,
        )
    )
    identity = str(profile.get("身份") or "").strip()
    if row is None:
        row = StyleCharacterProfile(
            novel_id=novel_id, card_id=card_id, name=name,
        )
        db.add(row)
    row.role = (identity[:64] or None)
    row.profile = profile
    if source is not None:
        row.source = source
    row.depth = "deep"
    row.status = "active"


def run_character_deep(
    db: Session, novel_id: int, *, characters: list[str] | None = None,
    max_characters: int = MAX_CHARACTERS_DEFAULT,
    max_groups: int = MAX_GROUPS_DEFAULT,
    provider=None, progress=None, map_concurrency: int | None = None,
) -> dict:
    """执行深度画像（同步；调用方负责后台线程）。返回 DeepResult 字典。"""
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        raise ValueError(f"语料 {novel_id} 不存在")
    max_characters = max(1, min(int(max_characters), MAX_CHARACTERS_LIMIT))
    max_groups = max(1, min(int(max_groups), MAX_GROUPS_LIMIT))
    if provider is None:
        from app.style.narrative import resolve_distill_provider

        provider = resolve_distill_provider()
    selected, invalid = select_characters(
        db, novel_id, characters, max_characters=max_characters)
    result = DeepResult(novel_id=novel_id, characters=selected)
    if invalid:
        result.errors.append(f"未知角色：{', '.join(invalid[:6])}")
    if not selected:
        return result.to_dict()
    chapters = corpus_chapters(db, novel_id)
    if not chapters:
        result.errors.append("语料没有可用章节")
        return result.to_dict()

    from app.style.character_profile import (
        normalize_character_profile,
    )
    from app.style.character_profile_store import (
        _evidence_stats, _field_evidence, _has_content,
    )

    total_steps = len(selected) * (max_groups + 1)
    step = 0

    def tick(stage: str) -> None:
        nonlocal step
        step += 1
        if progress is not None:
            try:
                progress(stage, step, total_steps)
            except Exception:  # noqa: BLE001 - 进度回写失败不阻断
                pass

    for name in selected:
        windows, stats = _windows_for_character(
            chapters, name, max_windows=MAX_WINDOWS_PER_CHARACTER)
        if not windows:
            result.errors.append(f"{name}: 没有出场窗口")
            continue
        groups = _group_windows(windows, max_groups=max_groups)
        if not groups:
            continue
        observations: list[dict] = []
        rejected = 0
        concurrency = _map_concurrency(len(groups), map_concurrency)
        for accepted, bad, error in _run_map_groups(
            provider, name, groups, concurrency=concurrency, tick=tick,
        ):
            if error:
                result.errors.append(error)
                continue
            observations.extend(accepted)
            rejected += bad
            result.calls += 1
        result.groups += len(groups)
        result.observations += len(observations)
        result.rejected_observations += rejected
        if not observations:
            result.errors.append(f"{name}: 没有通过验证的观察")
            continue
        tick(f"{name}: reduce")
        try:
            raw = provider.chat(*_reduce_prompt(name, observations))
        except Exception as exc:  # noqa: BLE001
            result.errors.append(f"{name} reduce: {type(exc).__name__}")
            continue
        result.calls += 1
        parsed = _parse_json(raw)
        parsed = _unwrap(parsed, name)
        if not parsed:
            result.errors.append(f"{name}: reduce 输出无法解析")
            continue
        wrapped_claims = parsed.pop("_claims", None)
        if isinstance(wrapped_claims, list) and wrapped_claims:
            parsed["claims"] = list(parsed.get("claims") or []) + wrapped_claims
        profile = normalize_character_profile(parsed, name)
        if not _has_content(profile):
            # reduce 只给了 claims、没给字段正文时，用已验证观察兜底。
            fallback = _compose_from_observations(name, observations)
            for field, value in fallback.items():
                if value and not profile.get(field):
                    profile[field] = value
        excerpts = [(w["chapter"], w.get("quote") or "") for w in windows]
        chapter_numbers = sorted({w["chapter"] for w in windows})
        field_evidence, verified = _field_evidence(
            parsed, excerpts, chapter_numbers)
        # 关键：map 阶段已有逐条核验观察（field+quote+chapter）。reduce 若没给
        # claims，不能把字段退回 inferred —— 按观察直接记「observed_extracts」，
        # 每个字段附上已验证引文与条数。
        by_field: dict[str, list[dict]] = {}
        for observation in observations:
            by_field.setdefault(str(observation.get("field") or ""), []).append(observation)
        for field, rows in by_field.items():
            current = field_evidence.get(field) or {}
            quotes = [str(r.get("quote") or "") for r in rows[:3] if r.get("quote")]
            chapters_set = sorted({int(r.get("chapter") or 0) for r in rows})
            if current.get("status") == "verified":
                current["observations"] = len(rows)
                current["observation_quotes"] = quotes
                continue
            field_evidence[field] = {
                "status": "observed_extracts",
                "quotes": quotes,
                "chapters": [c for c in chapters_set if c],
                "observations": len(rows),
            }
            verified.add(field)
        profile["field_evidence"] = field_evidence
        if len(verified) == 6:
            status = "deep_fields_verified"
        elif verified:
            status = "deep_partially_verified"
        elif any(str(v.get("status")) in ("observed_names", "chapter_located")
                 for v in field_evidence.values()):
            status = "deep_grounded_names"
        else:
            status = "deep_inferred"
        profile["evidence_status"] = status
        profile["evidence_stats"] = {
            **stats,
            **(_evidence_stats(chapters, name, windows,
                               [w.get("quote") or "" for w in windows])),
            "groups": len(groups),
            "observations": len(observations),
            "rejected_observations": rejected,
            "level": "deep",
        }
        profile["observations"] = observations[:MAX_OBSERVATIONS // 2]
        profile["source_windows"] = windows
        profile["source_chapters"] = chapter_numbers
        profile["novel_id"] = novel_id
        profile["depth"] = "deep"
        _store_profile(db, novel_id, name, profile, source={
            "kind": "deep_map_reduce",
            "groups": len(groups),
            "observations": len(observations),
            "rejected_observations": rejected,
            "windows": len(windows),
            "chapters": chapter_numbers,
            "evidence_status": status,
        })
        result.profiles += 1
    db.commit()
    return result.to_dict()


def _unwrap(parsed: dict, name: str) -> dict:
    # reduce 现实形态 1：{"character": "...", "fields": {"身份": {"claims": [...]}}}
    fields = parsed.get("fields")
    if isinstance(fields, dict):
        from app.style.character_profile import CHARACTER_FIELDS

        out: dict = {"name": name}
        claims: list[dict] = []
        for field, value in fields.items():
            if field not in CHARACTER_FIELDS:
                continue
            if isinstance(value, dict):
                for key in ("value", "text", "内容", "摘要", "description"):
                    if value.get(key):
                        out[field] = value[key]
                        break
                if isinstance(value.get("claims"), list):
                    claims.extend(value["claims"])
            elif value:
                out[field] = value
        if claims:
            out["_claims"] = claims
        return out
    inner = parsed.get("characters")
    if isinstance(inner, list):
        found = next((item for item in inner if isinstance(item, dict)
                      and str(item.get("name") or "").strip() == name), None)
        return dict(found) if isinstance(found, dict) else {}
    inner = parsed.get(name)
    if isinstance(inner, dict):
        out = dict(inner)
        out.setdefault("name", name)
        return out
    return parsed


def _compose_from_observations(name: str, observations: list[dict]) -> dict:
    """reduce 没给字段正文时，用已验证观察兜底成字段内容（不丢证据）。"""
    by_field: dict[str, list[dict]] = {}
    for observation in observations:
        by_field.setdefault(str(observation.get("field") or ""), []).append(observation)

    def _facts(field: str, limit: int) -> list[str]:
        rows = sorted(by_field.get(field, []),
                      key=lambda row: int(row.get("chapter") or 0))
        return [str(row.get("fact") or "").strip() for row in rows
                if str(row.get("fact") or "").strip()][:limit]

    profile: dict = {"name": name}
    identity = _facts("身份", 3)
    if identity:
        profile["身份"] = "；".join(identity)
    speech = _facts("说话方式", 4)
    if speech:
        profile["说话方式"] = "；".join(speech)
    actions = _facts("行为倾向", 12)
    if actions:
        profile["行为倾向"] = actions
    bottom = _facts("性格底线", 8)
    if bottom:
        profile["性格底线"] = bottom
    history = _facts("关键经历", 10)
    if history:
        profile["关键经历"] = history
    return profile


def estimate_cost(character_count: int, max_groups: int) -> dict:
    """给 UI 的成本预估（非计量）；一次调用按 EST_TOKENS_PER_CALL 估。"""
    calls = int(character_count) * (int(max_groups) + 1)
    return {"calls": calls,
            "tokens": calls * EST_TOKENS_PER_CALL,
            "minutes_serial": round(calls * 1.2, 0),
            "note": "按每次调用约 70 秒、约 15K tokens 估；实际以计量为准"}
