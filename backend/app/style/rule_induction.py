# -*- coding: utf-8 -*-
"""规则归纳与验证：LLM 读者模拟 → 正负例对比 → 归纳 → 留出验证。

与旧蒸馏的区别：
- 旧蒸馏按 5 章分块、每块独立提规则，规则没有正负例、没有验证；
- 这里先选「高共鸣章 vs 平淡章」，让模型对比归纳，再用留出章验证规则
  能否区分两者；不能区分的规则标 weak，不进检索。

规则写入 `style_rule_cards`（source.kind = "induced"），与旧规则卡共存。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import (
    NovelChunk,
    Project,
    RawNovel,
    StyleDimensionCandidate,
    StyleRuleCard,
)
from app.style.dimension_registry import active_dimensions
from app.style.rule_cards import BOOK_CARD_PROJECT_ID, _SKIP_DIMS
from app.style.scene_types import (
    _sample_scenes,
    _scene_line,
    canonicalize_scope_scenes,
    classify_text,
    ensure_scene_types,
    load_scene_types,
)
from app.style.story_map import _merge_group, load_scene_bodies, load_story_map
from sqlalchemy import select


logger = logging.getLogger(__name__)


#: 定向补卡至少要几个同类型场景：太少时正负例都不可信，交给低频淘汰。
MIN_SCENES_FOR_INDUCTION = 3

#: 定向补卡给模型看的单场景正文上限（完整场景可能上千字）。
MAX_SCENE_CHARS = 600


def _clean_rule(text: str, forbidden_names: set[str] | None = None) -> str:
    """去掉规则里的括号例子、引号台词与参考书人名。

    例子来自参考书原文（「理发店、澡堂、小白楼」「吱吱嘎嘎」），留在卡里
    会被模型直接搬进正文。规则主体仍可执行，例子删掉不影响。
    参考书人名（「外婆、程霜」）同样必须删：动态块进的是另一本书的提示词。
    """
    text = re.sub(r"[（(][^）)]{1,100}[）)]", "", str(text or ""))
    # 引号里的“例子/台词”不能带参考书专名/原句；但直接删空会让规则变病句
    # （实测「用“外婆的擀面杖”式比喻」→「用式比喻」）。仅标点的引号原样保留，
    # 含汉字/字母/数字的引号替换成“……”占位，保留句式与可执行性。
    text = re.sub(
        r"[“\"「]([^”\"」]{1,40})[”\"」]",
        lambda m: (
            m.group(0)
            if not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", m.group(1))
            else "“……”"
        ),
        text,
    )
    # 「，如外婆、程霜，」这类例子整段删掉：例子最容易把参考书人名/地名带进卡。
    text = re.sub(
        r"(?<=[，,；;])\s*(如|例如|比如|譬如)[^，,。；;]{1,20}[，,、]?",
        "", text,
    )
    for name in sorted(forbidden_names or set(), key=len, reverse=True):
        if name:
            text = text.replace(name, "")
    # 括号/引号/人名删掉后会留下「如，」「用等」「替代等」这种空悬连接词。
    text = re.sub(r"(如|例如|比如|譬如)[，,]\s*", "", text)
    text = re.sub(
        r"(?<=[，,；;：:])\s*(如|例如|比如|譬如|像)\s*(?=[，,；;：:。]|$)",
        "",
        text,
    )
    text = text.replace("用等", "用").replace("替代等", "替代")
    text = re.sub(r"(避免|不要|别|禁止|少用|不用|不写)等", r"\1", text)
    text = re.sub(r"(如|例如|比如|譬如|像)\s*[、，,；;：:]?\s*$", "", text)
    # 引号例子删掉后会留下「不写」「避免」这种空悬动词。
    text = re.sub(r"(不写|不要|避免|别|禁止|少用|不用)\s*$", "", text)
    text = re.sub(r"[、，,；;：:]\s*$", "", text)
    text = re.sub(r"[、，,]\s*(?=[、，,。；;]|$)", "", text)
    return re.sub(r"\s+", " ", text).strip("，。；、 ")


def _novel_character_names(db: Session, novel_id: int) -> set[str]:
    """参考书角色名（声纹卡的名字与别名），用来清洗规则里的实名。"""
    from app.models import StyleVoiceCard

    rows = db.scalars(
        select(StyleVoiceCard).where(StyleVoiceCard.novel_id == novel_id)
    ).all()
    names: set[str] = set()
    for row in rows:
        if row.name:
            names.add(str(row.name))
        scope = row.scope if isinstance(row.scope, dict) else {}
        for alias in scope.get("aliases") or []:
            if str(alias).strip():
                names.add(str(alias).strip())
    return names


def _card_novel_id(card: StyleRuleCard) -> int:
    source = card.source if isinstance(card.source, dict) else {}
    try:
        return int(source.get("novel_id") or 0)
    except (TypeError, ValueError):
        return 0


def _json(raw: str) -> dict | list:
    """解析模型返回的 JSON 值：**对象或顶层数组都接受**。

    R90 端到端验收实测：模型会按「3–5 条规则」直接输出顶层 JSON 数组
    `[{rule, dim, scope, evidence, …}, …]`，而不是提示词要求的
    `{"rules": [...]}` 对象。旧实现只按「首个 `{` 到末个 `}`」切片，
    数组会被拼成 `{…},{…}` → `JSONDecodeError: Extra data`，规则归纳
    因此静默 0 条（active 卡 0 张，生成被就绪门禁拒绝）。

    这里改为：剥掉 ```json 围栏后，对文本里出现的每个 `{` / `[` 起点用
    `JSONDecoder().raw_decode` 尝试解析**一个完整 JSON 值**，返回首个
    对象/数组；尾随的解释文字不再参与解析。都失败时仍抛 ValueError，
    消息保留「模型输出不是 JSON」。
    """
    text = str(raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|```$", "", text, flags=re.M).strip()
    starts = [pos for pos, ch in enumerate(text) if ch in "{["]
    if not starts:
        raise ValueError("模型输出不是 JSON")
    decoder = json.JSONDecoder()
    last_error: json.JSONDecodeError | None = None
    for start in starts:
        try:
            value, _end = decoder.raw_decode(text, start)
        except json.JSONDecodeError as exc:
            last_error = exc
            continue
        if isinstance(value, (dict, list)):
            return value
    raise ValueError(f"模型输出不是 JSON：{last_error}")


def _as_object(data: dict | list) -> dict | None:
    """把「对象 / 单元素数组包裹的对象」归一成 dict，其它形态返回 None。

    R90 二次实测：同一模型会把 `{"verdicts": [...]}` 包成
    `[{"verdicts": [...]}]`（数组里只有一个对象）。`_json` 现在允许数组，
    若调用点只看数组元素，就会把包裹层当成条目本身而丢掉真实字段。
    """
    if isinstance(data, dict):
        return data
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
        return data[0]
    return None


def _as_list(data: dict | list, key: str) -> list:
    """按字段取列表：对象取 key；数组本身就是列表；数组包裹对象时展开取 key。

    覆盖模型返回的两种实测形态：
    - 顶层数组即目标列表（如规则归纳 `[{rule, dim, …}]`）；
    - 数组里包着一个或多个对象（如验证 `[{"verdicts": [v1]}, {"verdicts": [v2]}, …]`
      或单条 `[{"verdicts": [v1]}]`）。这时把每个包裹里的 key 列表按顺序拼平。

    key 不存在或值不是列表时返回空列表，按字段缺失处理。
    """
    if isinstance(data, dict):
        value = data.get(key)
        return value if isinstance(value, list) else []
    if isinstance(data, list):
        wrapped = [
            item[key] for item in data
            if isinstance(item, dict) and isinstance(item.get(key), list)
        ]
        if wrapped:
            flat: list = []
            for part in wrapped:
                flat.extend(part)
            return flat
        return data
    return []


def _chapter_texts(db: Session, novel_id: int) -> dict[int, str]:
    rows = db.scalars(
        select(NovelChunk)
        .where(NovelChunk.novel_id == novel_id)
        .order_by(NovelChunk.chapter_no, NovelChunk.idx, NovelChunk.id)
    ).all()
    grouped: dict[int, list[NovelChunk]] = {}
    for row in rows:
        grouped.setdefault(int(row.chapter_no or 0), []).append(row)
    return {no: _merge_group(chunks) for no, chunks in grouped.items()}


def _clip(text: str, limit: int) -> str:
    value = str(text or "").strip()
    return value if len(value) <= limit else value[:limit].rstrip() + "…"


def _sample(text: str, total: int = 1200) -> str:
    """开头/中段/结尾各取一段，避免只看开篇。"""
    text = str(text or "").strip()
    if len(text) <= total:
        return text
    part = total // 3
    mid = max(0, len(text) // 2 - part // 2)
    return "\n……\n".join([
        text[:part],
        text[mid:mid + part],
        text[-part:],
    ])


def select_chapters(payload: dict, n_high: int = 4, n_low: int = 4) -> tuple[list[int], list[int]]:
    """按底图 beat 选候选高/低章；不够时按情绪密度补。"""
    chapters = payload.get("chapters") or []
    beats = {
        int(item.get("chapter_no") or 0): item.get("beat")
        for item in (payload.get("beats") or [])
    }
    high = [
        int(c["chapter_no"]) for c in chapters
        if beats.get(int(c["chapter_no"])) in ("情绪峰", "对白密集")
    ]
    low = [
        int(c["chapter_no"]) for c in chapters
        if beats.get(int(c["chapter_no"])) == "推进"
    ]
    if len(high) < n_high:
        rest = sorted(
            (c for c in chapters if int(c["chapter_no"]) not in high),
            key=lambda c: -float(c.get("emotion") or 0),
        )
        high += [int(c["chapter_no"]) for c in rest[: n_high - len(high)]]
    if len(low) < n_low:
        rest = sorted(
            (c for c in chapters if int(c["chapter_no"]) not in low and int(c["chapter_no"]) not in high),
            key=lambda c: float(c.get("emotion") or 0),
        )
        low += [int(c["chapter_no"]) for c in rest[: n_low - len(low)]]
    return high[:n_high], low[:n_low]


def score_reader(provider, chapter_text: str, usage: dict | None = None) -> dict:
    """LLM 读者模拟：只给「被打动程度 1–10」，不做文笔分析。"""
    system = (
        "你是普通读者，不是编辑。读下面这段小说，给「被打动程度」打 1–10 分。"
        "只看这段本身：有没有让你停下来、想知道后面、心里动一下。"
        "不要评价文笔，不要分析技巧。只输出 JSON："
        '{"score": 7, "reason": "一句话"}'
    )
    user = _sample(chapter_text, 1200)
    raw = provider.chat(system, user)
    try:
        data = _json(raw)
        obj = _as_object(data)
        if obj is None:
            logger.warning(
                "读者打分输出无法归一成对象（type=%s），按中间分处理",
                type(data).__name__,
            )
            return {"score": 5.0, "reason": "解析失败"}
        return {"score": float(obj.get("score") or 0), "reason": str(obj.get("reason") or "")}
    except Exception:  # noqa: BLE001 - 单章打分失败按中间分
        return {"score": 5.0, "reason": "解析失败"}


#: 单次归纳最多保留多少条规则。旧版硬截断 20 条，500 章的书也只有 20 条，
#: 覆盖不了多少场景；这里放宽，具体条数由归纳对数决定。
MAX_INDUCED_RULES = 120


def induce_rules(provider, high_text: str, low_text: str, *,
                 genre: str = "",
                 forbidden_names: set[str] | None = None,
                 scene_types: list[str] | None = None,
                 focus_dims: list[str] | None = None,
                 all_dims: list[str] | None = None) -> list[dict]:
    """从「高共鸣 vs 平淡」对比中归纳 3–5 条可执行规则。

    `scene_types` 是这本书自己的场景类型（模型发现，不是固定清单）；
    `focus_dims` 是当前覆盖不足、优先要补的维度；`all_dims` 是可选维度全集。
    """
    dims = [str(x).strip() for x in (all_dims or []) if str(x).strip()]
    dim_text = "、".join(dims) if dims else "对白风格、场景构建、情绪表达、节奏控制、段落编排、人物描写手法"
    focus = [str(x).strip() for x in (focus_dims or []) if str(x).strip()]
    focus_text = (
        "如果片段里确实有这些写法，优先补 1–2 条：" + "、".join(focus)
        + "；其余规则按片段实际写法选维度，不要硬凑。"
        if focus else ""
    )
    scene_names = [str(x).strip() for x in (scene_types or []) if str(x).strip()]
    scene_text = (
        "规则的 scope.scenes 只能从这本书自己的场景类型里选 0–2 个："
        + "、".join(scene_names)
        if scene_names else ""
    )
    first_dim = dims[0] if dims else "对白风格"
    system = (
        "你是小说写作教练。下面 A 是高共鸣片段，B 是同一本书里的平淡片段。"
        "请提出 3–5 条可执行的写法规则，解释 A 为什么更能打动人、B 违反了哪条。"
        "规则必须能指导下一章怎么写，不要「情节合理」「人物鲜明」这类评价；"
        "每条 20–60 字，尽量包含动作、句式、标点或节奏。\n"
        f"维度只能从这些里选：{dim_text}。\n"
        f"{focus_text}\n{scene_text}\n"
        "只输出 JSON："
        '{"rules":[{"rule":"...","dim":"' + first_dim + '",'
        '"scope":{"scenes":["..."],"beat":"..."},'
        '"evidence":{"high":"A 的原句，40 字内","low":"B 的反例原句，40 字内"}}]}'
    )
    user = "\n\n".join([
        f"题材：{genre or '未指定'}",
        "【A 高共鸣片段】",
        _sample(high_text, 1000),
        "【B 平淡片段】",
        _sample(low_text, 1000),
    ])
    raw = provider.chat(system, user)
    data = _json(raw)
    # 模型实测两种形态：直接规则数组，或 [{"rules": [...]}] 包一层。
    rules = _as_list(data, "rules")
    if not isinstance(rules, list):
        return []
    out = []
    for item in rules:
        if not isinstance(item, dict):
            continue
        text = str(item.get("rule") or "").strip()
        text = _clean_rule(text, forbidden_names)
        if len(text) < 12:
            continue
        out.append({
            "rule": text,
            "dim": str(item.get("dim") or "归纳规则").strip(),
            "scope": item.get("scope") if isinstance(item.get("scope"), dict) else {},
            "evidence": item.get("evidence") if isinstance(item.get("evidence"), dict) else {},
        })
    return out[:5]


#: 验证轮数：同一组规则用 A/B 互换各问一遍，多轮投票抵消位置偏差。
#: 旧版单轮「更支持哪段」实测不稳定（同一规则两次调用会翻边），
#: 整本书可能因此 0 通过；现在拆成「规则在 A/B 各自是否成立」。
VERIFY_ROUNDS = 3


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {
        "true", "yes", "1", "是", "成立", "符合", "有",
    }


def _presence_verdicts(
    provider, rules: list[dict], a_text: str, b_text: str,
    *, dimension: str = "",
) -> dict[int, dict]:
    """问一轮：每条规则在 A、B 两段里是否分别成立（要求原文依据）。"""
    listing = "\n".join(
        f"{i}. {item['rule']}" for i, item in enumerate(rules, start=1)
    )
    system = (
        "你是小说写作教练。下面有 N 条写法规则，以及 A/B 两段小说。"
        "请逐条判断：这条规则在 A 段是否成立？在 B 段是否成立？"
        "成立必须有原文句子支持；引用不到就判 false。"
        "不要判断哪段更好，只判断规则是否成立。只输出 JSON："
        '{"verdicts":[{"index":1,"a":true,"b":false,"reason":"一句话"}]}'
    )
    if dimension:
        system += (
            f"\n这些规则都属于「{dimension}」这一维度；只判断该维度的写法"
            "是否成立，规则若明显不属于该维度，判 false。"
        )
    user = "\n\n".join([
        "【规则】",
        listing,
        "【A】",
        _sample(a_text, 1000),
        "【B】",
        _sample(b_text, 1000),
    ])
    raw = provider.chat(system, user)
    data = _json(raw)
    # 实测形态：{"verdicts": [...]}、直接数组、[{"verdicts": [...]}] 包裹。
    verdicts = _as_list(data, "verdicts")
    if not isinstance(verdicts, list):
        verdicts = []
    return {
        int(v.get("index") or 0): v
        for v in verdicts
        if isinstance(v, dict) and v.get("index")
    }


#: 一次验证最多问多少条规则。条数太多会让模型输出截断，按批拆开。
VERIFY_BATCH = 40


def _verify_chunk(
    provider,
    rules: list[dict],
    high_text: str,
    low_text: str,
    *,
    rounds: int,
    dimension: str = "",
) -> list[dict]:
    """验证一批规则（内部用；A/B 每轮互换，按多数票判定）。"""
    if not rules:
        return []
    total_rounds = max(1, rounds)
    votes = {
        i: {"high": 0, "low": 0, "both": 0, "none": 0, "reasons": []}
        for i in range(1, len(rules) + 1)
    }
    for round_no in range(total_rounds):
        high_is_a = round_no % 2 == 0
        a_text, b_text = (
            (high_text, low_text) if high_is_a else (low_text, high_text)
        )
        try:
            verdicts = _presence_verdicts(
                provider, rules, a_text, b_text, dimension=dimension,
            )
        except Exception:  # noqa: BLE001 - 单轮失败不阻断其余轮
            continue
        for i in range(1, len(rules) + 1):
            verdict = verdicts.get(i) or {}
            if "a" in verdict or "b" in verdict:
                a = _as_bool(verdict.get("a"))
                b = _as_bool(verdict.get("b"))
            else:
                # 兼容模型退回旧格式 {"winner": "A|B|both|none"}。
                legacy = str(verdict.get("winner") or "").strip().upper()
                a = legacy in {"A", "BOTH"}
                b = legacy in {"B", "BOTH"}
            high_present = a if high_is_a else b
            low_present = b if high_is_a else a
            if high_present and low_present:
                kind = "both"
            elif high_present:
                kind = "high"
            elif low_present:
                kind = "low"
            else:
                kind = "none"
            votes[i][kind] += 1
            reason = str(verdict.get("reason") or "").strip()
            if reason:
                votes[i]["reasons"].append(reason)
    out = []
    for i, item in enumerate(rules, start=1):
        vote = votes[i]
        high_votes = vote["high"] + vote["both"]
        low_votes = vote["low"] + vote["none"]
        passed = high_votes >= 1 and high_votes >= low_votes
        if vote["both"] == total_rounds:
            winner = "BOTH"
        elif vote["none"] == total_rounds:
            winner = "NONE"
        elif high_votes > low_votes:
            winner = "HIGH"
        elif low_votes > high_votes:
            winner = "LOW"
        else:
            winner = "MIXED"
        out.append({
            **item,
            "passed": bool(passed),
            "winner": winner,
            "reason": "；".join(vote["reasons"][:2]),
        })
    return out


def verify_rules(
    provider,
    rules: list[dict],
    high_text: str,
    low_text: str,
    *,
    rounds: int = VERIFY_ROUNDS,
    dimension: str = "",
) -> list[dict]:
    """留出章验证：规则在高共鸣段是否成立、在平淡段是否也成立。

    A/B 每轮互换，按多数票判定：
    - 两段都成立 = 这本书的通用写法，保留；
    - 只在平淡段成立 / 两段都不成立 = 淘汰；
    - 多数轮支持高共鸣段 = 保留。
    `dimension` 非空时按该维度聚焦判断（维度缺口补卡用）。
    规则多时按 `VERIFY_BATCH` 分批，避免一次输出截断。
    """
    if not rules:
        return []
    out: list[dict] = []
    for start in range(0, len(rules), VERIFY_BATCH):
        out.extend(_verify_chunk(
            provider,
            rules[start:start + VERIFY_BATCH],
            high_text,
            low_text,
            rounds=rounds,
            dimension=dimension,
        ))
    return out


def induction_scale(chapters: int) -> tuple[int, int]:
    """按书长定（正负例采样数, 对数）：短书 6/5，长书 12/11，超长 21/20。

    `run_induction` 要留出 top/bottom 两章做 heldout，所以采样数至少比
    对数多 1；单次写入上限仍由 `MAX_INDUCED_RULES=120` 兜底。
    """
    if chapters <= 30:
        return 6, 5
    if chapters <= 200:
        return 10, 9
    if chapters <= 600:
        return 12, 11
    return 21, 20


def induction_status(db: Session, novel_id: int) -> dict:
    """读书级规则归纳任务状态（存在 `raw_novels.pipeline_json.rule_induction`）。"""
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        return {"status": "missing"}
    state = novel.pipeline_json if isinstance(novel.pipeline_json, dict) else {}
    job = state.get("rule_induction")
    if isinstance(job, dict):
        return dict(job)
    # 自动 corpus_pipeline 归纳的结果写在 `pipeline_json.rules`（不是手工任务的
    # `rule_induction` 键）。2027-01-02 修：只认手工键会把已自动归纳的书报成
    # not_started；这里回落成「已完成（来源=corpus_pipeline）」。
    pipeline_rules = state.get("rules")
    if isinstance(pipeline_rules, dict) and pipeline_rules:
        story_map = state.get("story_map") if isinstance(state.get("story_map"), dict) else {}
        return {
            "status": "done",
            "source": "corpus_pipeline",
            "chapters": story_map.get("chapters"),
            "rules": pipeline_rules.get("rules"),
            "passed": pipeline_rules.get("passed"),
            "precision": pipeline_rules.get("precision"),
            "written": pipeline_rules.get("written"),
            "finished_at": state.get("finished_at"),
            "updated_at": state.get("updated_at"),
        }
    return {"status": "not_started"}


def save_induction_state(db: Session, novel_id: int, **updates) -> dict:
    """写规则归纳任务状态；与语料流水线共用 pipeline_json，但键独立。"""
    novel = db.get(RawNovel, novel_id)
    if novel is None:
        return {}
    state = dict(novel.pipeline_json or {})
    job = dict(state.get("rule_induction") or {})
    job.update(updates)
    job["updated_at"] = datetime.now(timezone.utc).isoformat()
    state["rule_induction"] = job
    novel.pipeline_json = state
    db.commit()
    return job


def run_induction(
    db: Session,
    project: Project,
    novel_id: int,
    provider,
    *,
    max_pairs: int = 3,
    n_high: int = 4,
    n_low: int = 4,
) -> dict:
    """编排：选章 → 读者打分 → 归纳 → 留出验证 → 写卡。"""
    payload = load_story_map(db, novel_id)
    if not payload:
        raise ValueError(f"novel_id={novel_id} 还没有故事底图")
    texts = _chapter_texts(db, novel_id)
    high_ids, low_ids = select_chapters(payload, n_high=n_high, n_low=n_low)
    if len(high_ids) < 2 or len(low_ids) < 2:
        raise ValueError("高/低候选章不足，无法组成正负例对")

    scores = {}
    for chapter_no in high_ids + low_ids:
        scores[chapter_no] = score_reader(provider, texts.get(chapter_no, ""))
    # 用读者分数重排，而不是底图 beat：底图把「推进章」判低，但读者可能给高分
    # （云边第 1/3 章就是这种）。配对错了，正负例就失去意义。
    ranked = sorted(high_ids + low_ids, key=lambda n: -scores[n]["score"])
    if len(ranked) < 4:
        raise ValueError("候选章不足，无法组成正负例对")
    heldout_high = ranked[0]
    heldout_low = ranked[-1]
    pool = ranked[1:-1]
    half = max(1, len(pool) // 2)
    pairs = list(zip(pool[:half], list(reversed(pool[half:]))))[:max_pairs]
    if not pairs:
        raise ValueError("没有可用的正负例对")

    # 场景类型与维度覆盖都由模型/数据动态决定，不用固定清单：
    # - 场景类型：模型读这本书的场景样本归纳，规则 scope 归一到这些类型；
    # - focus_dims：现有 active 卡没覆盖的维度，提示模型优先补。
    scene_types = ensure_scene_types(db, novel_id, provider)
    scene_type_names = [item.name for item in scene_types]
    all_dims = active_dimensions(db)
    existing_active = db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id == BOOK_CARD_PROJECT_ID,
            StyleRuleCard.card_id.like("ind_%"),
            StyleRuleCard.status == "active",
        )
    ).all()
    dim_counts = Counter(
        card.dim for card in existing_active
        if _card_novel_id(card) == int(novel_id)
    )
    focus_dims = [dim for dim in all_dims if dim_counts[dim] == 0][:2]

    rules: list[dict] = []
    forbidden_names = _novel_character_names(db, novel_id)
    for high_no, low_no in pairs:
        try:
            got = induce_rules(
                provider, texts.get(high_no, ""), texts.get(low_no, ""),
                genre=str(getattr(project, "genre", "") or ""),
                forbidden_names=forbidden_names,
                scene_types=scene_type_names,
                focus_dims=focus_dims,
                all_dims=all_dims,
            )
        except Exception as exc:  # noqa: BLE001 - 单对失败不阻断其余
            logger.warning(
                "规则归纳单对失败 novel=%s pair=(%s,%s)，跳过该对：%s",
                novel_id, high_no, low_no, exc, exc_info=True,
            )
            got = []
        for item in got:
            item["pair"] = [high_no, low_no]
            scope = item.get("scope") if isinstance(item.get("scope"), dict) else {}
            if scene_types:
                # 模型已经按提示从类型清单里选过场景；这里只做别名归一，
                # 不能再用规则文本 BM25 覆盖它的选择（会把规则随机塞进
                # 「屋檐下闲聊」这类不相关场景）。
                evidence = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
                scope["scenes"] = canonicalize_scope_scenes(
                    list(scope.get("scenes") or []),
                    scene_types,
                    rule_text=f"{item['rule']} {evidence.get('high') or ''}",
                )
            item["scope"] = scope
            rules.append(item)
    # 去重（同文本只留一条）
    seen: set[str] = set()
    unique = []
    for item in rules:
        key = item["rule"]
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    rules = unique[:MAX_INDUCED_RULES]

    verified = verify_rules(
        provider, rules,
        texts.get(heldout_high, ""), texts.get(heldout_low, ""),
    )

    # 书级卡：只替换「同一本书」的 ind_ 卡，保留其他书的卡。
    # 旧版把 ind_ 卡写在 project.id 下；这里一并清掉同书的旧卡，避免重复。
    existing = db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id.in_([BOOK_CARD_PROJECT_ID, project.id]),
            StyleRuleCard.card_id.like("ind_%"),
        )
    ).all()
    for card in existing:
        source = card.source if isinstance(card.source, dict) else {}
        try:
            source_novel = int(source.get("novel_id") or 0)
        except (TypeError, ValueError):
            source_novel = 0
        if source_novel == int(novel_id):
            db.delete(card)
    written = 0
    for item in verified:
        card_id = "ind_" + hashlib.sha1(
            item["rule"].encode("utf-8")
        ).hexdigest()[:18]
        db.add(StyleRuleCard(
            project_id=BOOK_CARD_PROJECT_ID,
            card_id=card_id,
            dim=item.get("dim") or "归纳规则",
            text=item["rule"],
            scope=item.get("scope") or {},
            source={
                "kind": "induced",
                "novel_id": novel_id,
                "pair": item.get("pair"),
                "evidence": item.get("evidence") or {},
                "verification": {
                    "passed": item.get("passed"),
                    "winner": item.get("winner"),
                    "reason": item.get("reason"),
                },
                "heldout": [heldout_high, heldout_low],
                "induced_at": datetime.now(timezone.utc).isoformat(),
            },
            status="active" if item.get("passed") else "weak",
        ))
        written += 1
    db.commit()
    passed = sum(1 for item in verified if item.get("passed"))
    return {
        "novel_id": novel_id,
        "scope": "book",
        "high": ranked[:half + 1],
        "low": list(reversed(ranked[half + 1:])),
        "scores": {str(k): v for k, v in scores.items()},
        "pairs": pairs,
        "heldout": [heldout_high, heldout_low],
        "rules": len(verified),
        "passed": passed,
        "precision": round(passed / max(1, len(verified)), 3),
        "written": written,
        "scene_types": scene_type_names,
        "focus_dims": focus_dims,
    }


def _scene_type_scenes(
    db: Session, novel_id: int, type_name: str, types: list,
) -> list[dict]:
    """故事底图里 top-1 归到该类型的场景。"""
    payload = load_story_map(db, novel_id) or {}
    out: list[dict] = []
    for scene in payload.get("scenes") or []:
        hits = classify_text(_scene_line(scene), types, top_k=1)
        if hits and hits[0][0].name == type_name:
            out.append(scene)
    return out


def _rule_signature(text: str) -> str:
    """规则文本归一：去掉标点/空白，用于近重复判断。"""
    return re.sub(
        r"[\s，。；：、！？…—,.;:!?\"'“”‘’（）()【】\[\]]+", "",
        str(text or ""),
    )


def _too_similar(rule: str, existing: list[str], threshold: float = 0.8) -> bool:
    """规则是否和已有卡近重复：归一后相等，或字符 bigram Jaccard 过高。"""
    norm = _rule_signature(rule)
    if not norm:
        return True
    grams = {norm[i:i + 2] for i in range(max(1, len(norm) - 1))}
    for old in existing:
        old_norm = _rule_signature(old)
        if not old_norm:
            continue
        if norm == old_norm:
            return True
        old_grams = {old_norm[i:i + 2] for i in range(max(1, len(old_norm) - 1))}
        if grams and old_grams:
            if len(grams & old_grams) / len(grams | old_grams) >= threshold:
                return True
    return False


def induce_rules_for_scene_type(
    db: Session,
    project: Project,
    novel_id: int,
    provider,
    type_name: str,
    *,
    max_rules: int = 5,
) -> dict:
    """为单个场景类型定向归纳规则。

    正例取该类型里情绪密度最高的场景，负例取同类型最低的场景；
    归纳后强制 `scope.scenes=[type_name]`，再做一次验证。
    这是「场景覆盖有洞」时的补卡入口，不替代整本归纳。

    质量约束：
    - 正负例用**完整场景正文**（底图只存 80 字 preview，太薄）；
    - 场景少于 `MIN_SCENES_FOR_INDUCTION` 不补（交给低频淘汰）；
    - 与已有同类型卡近重复的规则先丢掉，再送验证。
    """
    types = load_scene_types(db, novel_id)
    target = next((item for item in types if item.name == type_name), None)
    if target is None:
        return {"type": type_name, "status": "missing"}
    scenes = _scene_type_scenes(db, novel_id, type_name, types)
    if len(scenes) < MIN_SCENES_FOR_INDUCTION:
        return {"type": type_name, "status": "too_few_scenes", "scenes": len(scenes)}
    scenes.sort(key=lambda s: float(s.get("emotion") or 0), reverse=True)
    bodies = load_scene_bodies(db, novel_id)

    def scene_text(scene: dict) -> str:
        key = (
            int(scene.get("chapter_no") or 0),
            int(scene.get("start_para") or 0),
        )
        body = bodies.get(key) or str(scene.get("preview") or "")
        return _clip(body, MAX_SCENE_CHARS)

    half = max(1, len(scenes) // 2)
    high_text = "\n\n".join(scene_text(s) for s in scenes[:half][:4])
    low_text = "\n\n".join(
        scene_text(s) for s in list(reversed(scenes[half:]))[:4]
    )
    if not high_text.strip() or not low_text.strip():
        return {"type": type_name, "status": "empty_text"}

    existing = db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id == BOOK_CARD_PROJECT_ID,
            StyleRuleCard.status == "active",
        )
    ).all()
    existing = [
        card for card in existing
        if _card_novel_id(card) == int(novel_id)
    ]
    dim_counts = Counter(
        card.dim for card in existing
        if card.card_id.startswith(("ind_", "scene_"))
        and type_name in ((card.scope or {}).get("scenes") or [])
    )
    all_dims = active_dimensions(db)
    focus_dims = [dim for dim in all_dims if dim_counts[dim] == 0][:2]
    try:
        got = induce_rules(
            provider, high_text, low_text,
            genre=str(getattr(project, "genre", "") or ""),
            forbidden_names=_novel_character_names(db, novel_id),
            scene_types=[type_name],
            focus_dims=focus_dims,
            all_dims=all_dims,
        )
    except Exception:  # noqa: BLE001 - 单类型失败不阻断其他类型
        got = []
    got = got[:max_rules]
    if not got:
        return {"type": type_name, "status": "no_rules", "scenes": len(scenes)}
    existing_texts = [
        card.text for card in existing
        if type_name in ((card.scope or {}).get("scenes") or [])
    ]
    before = len(got)
    got = [
        item for item in got
        if not _too_similar(str(item.get("rule") or ""), existing_texts)
    ]
    duplicates = before - len(got)
    if not got:
        return {
            "type": type_name, "status": "all_duplicates",
            "scenes": len(scenes), "duplicates": duplicates,
        }
    for item in got:
        beat = ""
        if isinstance(item.get("scope"), dict):
            beat = str(item["scope"].get("beat") or "")
        item["scope"] = {"scenes": [type_name], "beat": beat}
    verified = verify_rules(provider, got, high_text, low_text)

    old = db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id == BOOK_CARD_PROJECT_ID,
            StyleRuleCard.card_id.like("scene_%"),
        )
    ).all()
    for card in old:
        source = card.source if isinstance(card.source, dict) else {}
        if (
            int(source.get("novel_id") or 0) == int(novel_id)
            and source.get("scene_type") == type_name
        ):
            db.delete(card)
    written = 0
    passed = 0
    for item in verified:
        card_id = "scene_" + hashlib.sha1(
            f"{novel_id}:{type_name}:{item['rule']}".encode("utf-8")
        ).hexdigest()[:18]
        db.add(StyleRuleCard(
            project_id=BOOK_CARD_PROJECT_ID,
            card_id=card_id,
            dim=item.get("dim") or "归纳规则",
            text=item["rule"],
            scope=item.get("scope") or {"scenes": [type_name]},
            source={
                "kind": "induced_scene",
                "novel_id": novel_id,
                "scene_type": type_name,
                "evidence": item.get("evidence") or {},
                "verification": {
                    "passed": item.get("passed"),
                    "winner": item.get("winner"),
                    "reason": item.get("reason"),
                    "in_sample": True,
                },
                "induced_at": datetime.now(timezone.utc).isoformat(),
            },
            status="active" if item.get("passed") else "weak",
        ))
        written += 1
        passed += 1 if item.get("passed") else 0
    db.commit()
    return {
        "type": type_name,
        "status": "written",
        "scenes": len(scenes),
        "rules": len(verified),
        "passed": passed,
        "written": written,
        "duplicates": duplicates,
    }


# --------------------------------------------------------------------------- #
# 通用维度缺口补卡（不写死维度名）
# --------------------------------------------------------------------------- #

#: 少于这么多张 active 卡视为维度缺口（单卡维度也要补到至少 2 张）。
DIMENSION_GAP_MIN_CARDS = 2

#: 单次最多补几个维度（控制 LLM 成本；剩余缺口留给下次流水线）。
MAX_DIMENSION_FILLS = 2

#: 每个维度最多写几张卡。
MAX_RULES_PER_DIMENSION = 3

#: 维度打分抽样段落数与单段字数上限。
DIMENSION_SCORE_SAMPLES = 12
MAX_DIMENSION_PASSAGE_CHARS = 500

#: 正/负例的分数门槛（0–3）。
DIMENSION_HIGH_SCORE = 2
DIMENSION_LOW_SCORE = 1


def _dimension_definition(db: Session, name: str) -> str:
    """维度定义：内置定义优先，其次已采纳候选的定义。"""
    from app.style.narrative_dimensions import BUILTIN_DIM_DEFINITIONS

    if name in BUILTIN_DIM_DEFINITIONS:
        return BUILTIN_DIM_DEFINITIONS[name]
    row = db.scalars(
        select(StyleDimensionCandidate)
        .where(StyleDimensionCandidate.name == name)
        .order_by(StyleDimensionCandidate.id.desc())
    ).first()
    return str(row.definition or "").strip() if row is not None else ""


def dimension_gaps(
    db: Session, novel_id: int, *,
    min_cards: int = DIMENSION_GAP_MIN_CARDS,
) -> list[dict]:
    """按 active 卡数找维度缺口（数据驱动，不写死维度名）。

    只统计本书的书级 active 卡；`_SKIP_DIMS`（角色声音/文笔审计等）不参与，
    因为它们本来就不抽卡。
    """
    dims = [
        dim for dim in active_dimensions(db)
        if dim not in _SKIP_DIMS
    ]
    cards = db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id == BOOK_CARD_PROJECT_ID,
            StyleRuleCard.status == "active",
        )
    ).all()
    counts = Counter(
        card.dim for card in cards
        if _card_novel_id(card) == int(novel_id)
    )
    order = {dim: index for index, dim in enumerate(dims)}
    gaps = [
        {
            "dimension": dim,
            "cards": int(counts.get(dim, 0)),
            "definition": _dimension_definition(db, dim),
            "missing": max(0, int(min_cards) - int(counts.get(dim, 0))),
        }
        for dim in dims
        if counts.get(dim, 0) < int(min_cards)
    ]
    # 先补「只差一张」的维度，再补 0 卡的洞：前者更容易补到 2 张，
    # 也避免 0 卡维度太多时永远轮不到单卡维度。
    gaps.sort(key=lambda item: (
        0 if item["cards"] else 1,
        -item["cards"],
        order.get(item["dimension"], 999),
    ))
    return gaps


def _score_dimension_passages(
    provider, dimension: str, definition: str, passages: list[str],
) -> dict[int, int]:
    """让模型给每段打 0–3 分：这段对目标维度的体现强度。"""
    listing = "\n\n".join(
        f"【片段 {index}】\n{text}"
        for index, text in enumerate(passages, start=1)
    )
    system = (
        "你是中文小说编辑。下面有 N 段小说片段，请只判断每段对指定写作"
        "维度的体现强度。\n"
        f"维度：{dimension}\n"
        f"定义：{definition or '按维度名理解'}\n"
        "评分：0=完全没有；1=有一点；2=明显有；3=非常典型。\n"
        "只依据片段本身，不要按剧情好坏打分。只输出 JSON："
        '{"scores":[{"index":1,"score":2,"reason":"一句话"}]}'
    )
    try:
        raw = provider.chat(system, listing)
    except Exception:  # noqa: BLE001 - 打分失败按无证据处理
        return {}
    data = _json(raw)
    scores_items = _as_list(data, "scores")
    if not scores_items:
        logger.warning(
            "维度打分输出没有可解析条目（type=%s），按无证据处理",
            type(data).__name__,
        )
        return {}
    out: dict[int, int] = {}
    for item in scores_items:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index") or 0)
            score = int(item.get("score") or 0)
        except (TypeError, ValueError):
            continue
        if 1 <= index <= len(passages):
            out[index] = max(0, min(3, score))
    return out


def _dimension_passages(
    db: Session, novel_id: int, dimension: str, definition: str, provider,
) -> tuple[list[str], list[str]]:
    """按维度打分挑最强/最弱段落；没有足够对比就返回空。"""
    payload = load_story_map(db, novel_id) or {}
    scenes = list(payload.get("scenes") or [])
    if len(scenes) < 4 or provider is None:
        return [], []
    sampled = _sample_scenes(scenes, limit=DIMENSION_SCORE_SAMPLES)
    bodies = load_scene_bodies(db, novel_id)
    texts: list[str] = []
    for scene in sampled:
        key = (
            int(scene.get("chapter_no") or 0),
            int(scene.get("start_para") or 0),
        )
        body = bodies.get(key) or str(scene.get("preview") or "")
        body = _clip(body, MAX_DIMENSION_PASSAGE_CHARS)
        if body:
            texts.append(body)
    if len(texts) < 4:
        return [], []
    scores = _score_dimension_passages(provider, dimension, definition, texts)
    if not scores:
        return [], []
    high_ranked = sorted(
        ((score, index) for index, score in scores.items()),
        key=lambda pair: (-pair[0], pair[1]),
    )
    high = [
        texts[index - 1] for score, index in high_ranked
        if score >= DIMENSION_HIGH_SCORE
    ][:3]
    low_ranked = sorted(
        ((score, index) for index, score in scores.items()),
        key=lambda pair: (pair[0], pair[1]),
    )
    low = [
        texts[index - 1] for score, index in low_ranked
        if score <= DIMENSION_LOW_SCORE
    ][:3]
    if len(high) < 2 or len(low) < 2:
        return [], []
    return high, low


def _scene_names_for_texts(
    db: Session, novel_id: int, texts: list[str],
) -> list[str]:
    """把强正例归到本书的场景类型，给维度卡一个可检索的 scope。"""
    types = load_scene_types(db, novel_id)
    if not types:
        return []
    counts: Counter = Counter()
    for text in texts:
        for item, score in classify_text(text, types, top_k=2):
            if score > 0:
                counts[item.name] += 1
    return [name for name, _ in counts.most_common(2)]


def fill_empty_dimensions(
    db: Session,
    project: Project,
    novel_id: int,
    provider,
    *,
    max_dims: int = MAX_DIMENSION_FILLS,
    max_rules: int = MAX_RULES_PER_DIMENSION,
) -> list[dict]:
    """通用维度缺口补卡：任何书、任何 active 维度走同一套。

    1. 从 `active_dimensions` 找 active 卡不足的维度（不点名）；
    2. 让模型按维度定义给本书段落打分，取最强/最弱段落做正负例；
    3. 归纳后按该维度做留出验证（A/B 三轮多数票）；
    4. 通过才 active；无证据/无对比记 `insufficient_evidence`，不硬补。

    单次最多写 `max_dims` 个维度；无证据的缺口会跳过，最多尝试 `max_dims*3`
    个，避免永远卡在排序最前的两个缺口上。
    只写新卡，不删旧卡；`dim_` 前缀与整本归纳 `ind_`、场景补卡 `scene_` 区分。
    """
    gaps = dimension_gaps(db, novel_id)
    results: list[dict] = []
    max_dims = max(0, int(max_dims))
    if max_dims <= 0:
        return []
    # 无证据的维度会一直排在最前；单次最多试 3×max_dims 个，避免永远卡在
    # 头两个缺口上，也避免一次流水线把所有维度都烧一遍。
    max_attempts = max_dims * 3
    written_dims = 0
    for gap in gaps:
        if written_dims >= max_dims or len(results) >= max_attempts:
            break
        dimension = gap["dimension"]
        high, low = _dimension_passages(
            db, novel_id, dimension, gap["definition"], provider,
        )
        if not high or not low:
            results.append({
                "dimension": dimension,
                "status": "insufficient_evidence",
                "cards": gap["cards"],
                "reason": "该维度在本书没有明显强/弱对比段落",
            })
            continue
        high_text = "\n\n".join(high)
        low_text = "\n\n".join(low)
        scene_names = _scene_names_for_texts(db, novel_id, high)
        try:
            got = induce_rules(
                provider, high_text, low_text,
                genre=str(getattr(project, "genre", "") or ""),
                forbidden_names=_novel_character_names(db, novel_id),
                scene_types=scene_names,
                focus_dims=[dimension],
                all_dims=[dimension],
            )
        except Exception:  # noqa: BLE001 - 单维度失败不阻断其他维度
            got = []
        got = got[:max(0, int(max_rules))]
        if not got:
            results.append({
                "dimension": dimension,
                "status": "no_rules",
                "cards": gap["cards"],
                "scenes": scene_names,
            })
            continue
        existing = db.scalars(
            select(StyleRuleCard).where(
                StyleRuleCard.project_id == BOOK_CARD_PROJECT_ID,
            )
        ).all()
        existing_texts = [
            card.text for card in existing
            if _card_novel_id(card) == int(novel_id)
            and card.dim == dimension
        ]
        for item in got:
            item["dim"] = dimension
            scope = item.get("scope") if isinstance(item.get("scope"), dict) else {}
            scenes = [
                str(name) for name in (scope.get("scenes") or [])
                if str(name) in scene_names
            ]
            item["scope"] = {
                "scenes": list(dict.fromkeys(scenes))[:2],
                "beat": str(scope.get("beat") or ""),
            }
        before = len(got)
        got = [
            item for item in got
            if not _too_similar(str(item.get("rule") or ""), existing_texts)
        ]
        duplicates = before - len(got)
        if not got:
            results.append({
                "dimension": dimension,
                "status": "all_duplicates",
                "cards": gap["cards"],
                "duplicates": duplicates,
            })
            continue
        verified = verify_rules(
            provider, got, high_text, low_text, dimension=dimension,
        )
        written = passed = 0
        for item in verified:
            card_id = "dim_" + hashlib.sha1(
                f"{novel_id}:{dimension}:{item['rule']}".encode("utf-8")
            ).hexdigest()[:18]
            db.add(StyleRuleCard(
                project_id=BOOK_CARD_PROJECT_ID,
                card_id=card_id,
                dim=dimension,
                text=item["rule"],
                scope=item.get("scope") or {"scenes": [], "beat": ""},
                source={
                    "kind": "induced_dimension",
                    "novel_id": int(novel_id),
                    "dimension": dimension,
                    "evidence": item.get("evidence") or {},
                    "verification": {
                        "passed": item.get("passed"),
                        "winner": item.get("winner"),
                        "reason": item.get("reason"),
                        "in_sample": True,
                    },
                    "induced_at": datetime.now(timezone.utc).isoformat(),
                },
                status="active" if item.get("passed") else "weak",
            ))
            written += 1
            passed += 1 if item.get("passed") else 0
        db.commit()
        written_dims += 1
        results.append({
            "dimension": dimension,
            "status": "written",
            "cards": gap["cards"],
            "high": len(high),
            "low": len(low),
            "rules": len(verified),
            "passed": passed,
            "written": written,
            "duplicates": duplicates,
            "scenes": scene_names,
        })
    return results


# --------------------------------------------------------------------------- #
# 剧情节拍卡（节拍序列）
# --------------------------------------------------------------------------- #

#: 节拍序列通常 5–7 步。
MAX_BEAT_STEPS = 7

#: 提取/验证用的高/低冲突场景数。
BEAT_HIGH_SCENES = 3
BEAT_LOW_SCENES = 3

#: 单个场景正文上限（节拍提取需要完整动作链，不能只给 preview）。
MAX_BEAT_SCENE_CHARS = 1200

#: 节拍「写法」里必须出现的具体写作信号；只有「通过对话暗示情绪」这类
#: 剧情概括不算可执行写法。
_BEAT_CONCRETE = (
    "句", "标点", "动作", "段", "停顿", "省略号", "破折号", "问句", "感叹",
    "对白", "台词", "环境", "细节", "沉默", "转身", "抬头", "低头", "捏",
    "看", "听", "声", "光", "手", "眼", "呼吸", "脚步", "门", "灯",
)


def _beat_rule_ok(text: str) -> bool:
    """节拍写法质量闸：必须有具体写作信号，不能只写剧情概括。"""
    value = str(text or "").strip()
    if len(value) < 12:
        return False
    # 「通过…表达/体现/暗示」是模型最常见的剧情概括句式，直接拒。
    if any(word in value for word in ("通过", "表达", "体现", "暗示")):
        return False
    if not any(token in value for token in _BEAT_CONCRETE):
        return False
    return True


#: 节拍写法重写：把「通过对话暗示情绪」这类概括改成可执行写法。
#: 实测蒸馏小模型直接产出概括句；用 writer 渠道重写一次，质量明显更稳。
_BEAT_REWRITE_SYSTEM = """你是中文小说写作教练。下面是从参考书里提取的 5–7 个节拍步骤和原文证据。
请把每一步的「写法」改写成一条可直接指导下一章写作的规则。

硬性要求：
1. 只写“怎么写”，不写“这一段发生了什么”；禁止复述剧情、禁止出现人物名/地名。
2. 禁止使用“通过/表达/体现/暗示/情感”这类概括词。
3. 每条必须包含至少一个具体写作动作：句式（短句/长句/问句）、标点（破折号/省略号/句号）、段落（独立成段/空行）、感官（声音/光线/动作/身体细节）、对白标签。
4. 每条 20–60 字，以“用/先/再/把/让/不写/只写”等动作词开头。
5. 不要用括号举例，不要出现证据里的具体地点/店名/台词/人物；直接写抽象写作动作。
6. 如果某一步的证据不足以提炼写法，返回空字符串，不要硬编。

示例：
- 不合格：通过对话暗示情绪波动
- 合格：对话逐步变短，最后只留问句；情绪爆发用一句动作打断，不写眼泪
- 不合格：用心理描写表达情感影响
- 合格：情绪余波只写一个身体动作（擦泪/捏脸），不写内心解释

只输出 JSON：{"节拍序列":[{"步骤":"...","写法":"..."}]}"""


def _rewrite_beat_methods(provider, steps: list[dict]) -> list[dict]:
    """用写作渠道把节拍「写法」重写成可执行规则；失败保留原写法。"""
    if provider is None or not steps:
        return steps
    payload = {
        "节拍序列": [
            {"步骤": str(item.get("步骤") or ""), "证据": str(item.get("证据") or "")}
            for item in steps
        ],
    }
    try:
        raw = provider.chat(
            _BEAT_REWRITE_SYSTEM,
            json.dumps(payload, ensure_ascii=False, indent=1),
        )
    except Exception:  # noqa: BLE001 - 重写失败保留原写法，交给质量闸
        return steps
    data = _json(raw)
    items = _as_list(data, "节拍序列")
    if not items:
        return steps
    if not isinstance(items, list):
        return steps
    rewritten: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("步骤") or "").strip()
        method = str(item.get("写法") or "").strip()
        if name and method:
            rewritten[name] = method
    out: list[dict] = []
    for step in steps:
        item = dict(step)
        name = str(item.get("步骤") or "").strip()
        if name in rewritten:
            item["写法"] = rewritten[name]
        out.append(item)
    return out


def _beat_evidence_grounded(evidence: str, high_text: str) -> bool:
    """节拍证据必须能在高冲突正文里找到（允许模型截断/拼接）。"""
    value = re.sub(r"\s+", "", str(evidence or ""))
    hay = re.sub(r"\s+", "", str(high_text or ""))
    if len(value) < 8 or not hay:
        return False
    if value in hay:
        return True
    for size in (12, 10, 8):
        step = max(1, size // 2)
        for start in range(0, max(1, len(value) - size + 1), step):
            if value[start:start + size] in hay:
                return True
    return False


def _verify_beat_sequence(
    provider,
    steps: list[dict],
    high_text: str,
    low_text: str,
    *,
    rounds: int = VERIFY_ROUNDS,
) -> tuple[bool, int, int]:
    """验证整组节拍序列：哪一段更符合「铺垫→升温→爆发→余波→新钩子」。

    节拍是结构位置，不适合逐条做「原文里有没有这句话」的字面验证；
    这里按整组序列做 A/B 互换多数票，A 为高冲突、B 为低冲突。
    """
    if not steps:
        return False, 0, 0
    listing = "\n".join(
        f"{index}. {item.get('步骤')}：{item.get('写法')}"
        for index, item in enumerate(steps, start=1)
    )
    votes_high = votes_low = 0
    total = max(1, int(rounds))
    for round_no in range(total):
        high_is_a = round_no % 2 == 0
        a_text, b_text = (
            (high_text, low_text) if high_is_a else (low_text, high_text)
        )
        system = (
            "你是中文小说编辑。下面有一组「冲突/高潮的节拍序列」和 A/B 两段小说。"
            "请判断哪一段更符合这个节拍结构（从铺垫到余波/新钩子的推进）。"
            "只判断结构，不判断文笔好坏。只输出 JSON："
            '{"winner":"A|B|差不多","reason":"一句话"}'
        )
        user = "\n\n".join([
            "【节拍序列】",
            listing,
            "【A】",
            _sample(a_text, 1200),
            "【B】",
            _sample(b_text, 1200),
        ])
        try:
            raw = provider.chat(system, user)
        except Exception:  # noqa: BLE001 - 单轮失败不阻断其余轮
            continue
        parsed = _json(raw)
        obj = _as_object(parsed)
        if obj is None:
            logger.warning(
                "节拍验证输出无法归一成对象（type=%s），本轮按无结论处理",
                type(parsed).__name__,
            )
            continue
        winner = str(obj.get("winner") or "").strip().upper()
        if winner == "A":
            votes_high += 1 if high_is_a else 0
            votes_low += 0 if high_is_a else 1
        elif winner == "B":
            votes_low += 1 if high_is_a else 0
            votes_high += 0 if high_is_a else 1
    return votes_high > votes_low, votes_high, votes_low


def _beat_scene_selection(
    db: Session, novel_id: int,
) -> tuple[str, str, list[str]]:
    """按底图 emotion 选高/低冲突场景，返回（高冲突文本，低冲突文本，场景类型）。"""
    scenes = list((load_story_map(db, novel_id) or {}).get("scenes") or [])
    if len(scenes) < 4:
        return "", "", []
    bodies = load_scene_bodies(db, novel_id)
    items: list[tuple[float, int, str]] = []
    for scene in scenes:
        key = (
            int(scene.get("chapter_no") or 0),
            int(scene.get("start_para") or 0),
        )
        body = bodies.get(key) or str(scene.get("preview") or "")
        body = _clip(body, MAX_BEAT_SCENE_CHARS)
        if body:
            items.append((
                float(scene.get("emotion") or 0),
                int(scene.get("chapter_no") or 0),
                body,
            ))
    if len(items) < 4:
        return "", "", []
    items.sort(key=lambda pair: -pair[0])
    high_items = items[:BEAT_HIGH_SCENES]
    low_items = items[-BEAT_LOW_SCENES:]
    high_text = "\n\n".join(
        f"【第{chapter}章场景】\n{body}" for _, chapter, body in high_items
    )
    low_text = "\n\n".join(
        f"【第{chapter}章场景】\n{body}" for _, chapter, body in low_items
    )
    scene_names = _scene_names_for_texts(
        db, novel_id, [body for _, _, body in high_items],
    )
    return high_text, low_text, scene_names


def fill_beat_cards(
    db: Session,
    project: Project,
    novel_id: int,
    provider,
    *,
    force: bool = False,
    max_cards: int = MAX_BEAT_STEPS,
    rewrite_provider=None,
) -> dict:
    """用专用节拍 prompt 从高冲突场景提取 5–7 步剧情节拍卡。

    只补 `节拍序列` 维度；默认只在它是缺口时跑。提取后按「高冲突 vs 低冲突
    场景」做留出验证，通过才 active；卡片 `scope.beat` 记步骤，`scope.scenes`
    归到本书场景类型，`source.kind=induced_beat`。
    """
    from app.style.beat_prompt import _build_beat_prompt

    gaps = {item["dimension"] for item in dimension_gaps(db, novel_id)}
    if not force and "节拍序列" not in gaps:
        return {"dimension": "节拍序列", "status": "not_needed"}
    # 上一次失败留下的 weak 节拍卡不参与检索，但会挡住重试的去重；先清掉。
    # force=True 是整维刷新：连 active 一起删掉重生成。
    existing_beat = [
        card for card in db.scalars(
            select(StyleRuleCard).where(
                StyleRuleCard.project_id == BOOK_CARD_PROJECT_ID,
                StyleRuleCard.dim == "节拍序列",
            )
        ).all()
        if _card_novel_id(card) == int(novel_id)
        and (force or card.status == "weak")
    ]
    for card in existing_beat:
        db.delete(card)
    if existing_beat:
        db.commit()
    high_text, low_text, scene_names = _beat_scene_selection(db, novel_id)
    if not high_text.strip() or not low_text.strip():
        return {
            "dimension": "节拍序列", "status": "insufficient_evidence",
            "reason": "场景太少，无法形成高/低冲突对比",
        }
    system, user = _build_beat_prompt(
        high_text, f"语料{novel_id} 高冲突场景",
    )
    # 卡片化要求：老 prompt 允许「写法」写概括，进卡后会变成不可执行规则。
    system += (
        "\n\n【卡片化要求】这次输出会直接变成写作卡："
        "每步的「写法」必须是可复用的写作动作（句式/标点/动作/感官/段落），"
        "禁止出现「通过」「表达」「体现」「暗示」这类剧情概括；"
        "每条写法必须以具体写作动作开头（如「用短句…」「先写…再写…」"
        "「用破折号…」「用环境声…」）；不能复述剧情；每条 20–60 字；"
        "如果这段不是冲突/高潮，返回空数组。"
    )
    try:
        raw = provider.chat(system, user)
    except Exception:  # noqa: BLE001 - 单次失败不写卡
        return {"dimension": "节拍序列", "status": "model_failed"}
    data = _json(raw)
    steps = _as_list(data, "节拍序列")
    if not steps:
        return {"dimension": "节拍序列", "status": "no_rules"}
    if not isinstance(steps, list) or not steps:
        return {"dimension": "节拍序列", "status": "no_rules"}

    steps = [item for item in steps if isinstance(item, dict)]
    if not steps:
        return {"dimension": "节拍序列", "status": "no_rules"}
    # 蒸馏小模型常把「写法」写成剧情概括；用写作渠道重写一次再进质量闸。
    if rewrite_provider is None:
        try:
            from app.llm.provider import (
                LocalFallbackLLMProvider,
                get_llm_provider,
            )

            candidate = get_llm_provider()
            rewrite_provider = (
                provider if isinstance(candidate, LocalFallbackLLMProvider)
                else candidate
            )
        except Exception:  # noqa: BLE001 - 取不到写作渠道就用原渠道
            rewrite_provider = provider
    need_rewrite = any(
        not _beat_rule_ok(
            f"{str(item.get('步骤') or '')}：{str(item.get('写法') or '')}"
        )
        for item in steps
    )
    rewritten = False
    if need_rewrite:
        steps = _rewrite_beat_methods(rewrite_provider, steps)
        rewritten = True

    rules: list[dict] = []
    dropped = 0
    forbidden_names = _novel_character_names(db, novel_id)
    for step in steps:
        if not isinstance(step, dict):
            continue
        name = str(step.get("步骤") or "").strip()
        method = _clean_rule(
            str(step.get("写法") or "").strip(), forbidden_names,
        )
        if not name or not method:
            dropped += 1
            continue
        rule_text = f"{name}：{method}"
        if not _beat_rule_ok(rule_text):
            dropped += 1
            continue
        rules.append({
            "rule": rule_text,
            "dim": "节拍序列",
            "scope": {
                "scenes": scene_names[:2],
                "beat": name,
            },
            "evidence": {
                "high": str(step.get("证据") or ""),
                "chapter": step.get("章"),
            },
        })
    rules = rules[:max(1, int(max_cards))]
    if not rules:
        return {
            "dimension": "节拍序列", "status": "no_rules",
            "dropped": dropped, "rewritten": rewritten,
        }
    # 证据必须能在高冲突正文里找到；找不到的步骤说明模型在编。
    grounded: list[dict] = []
    ungrounded = 0
    for item in rules:
        evidence = str((item.get("evidence") or {}).get("high") or "")
        if _beat_evidence_grounded(evidence, high_text):
            grounded.append(item)
        else:
            ungrounded += 1
    rules = grounded
    if not rules:
        return {
            "dimension": "节拍序列", "status": "no_rules",
            "dropped": dropped, "ungrounded": ungrounded,
            "rewritten": rewritten,
        }

    existing = db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id == BOOK_CARD_PROJECT_ID,
        )
    ).all()
    existing_texts = [
        card.text for card in existing
        if _card_novel_id(card) == int(novel_id)
        and card.dim == "节拍序列"
    ]
    before = len(rules)
    rules = [
        item for item in rules
        if not _too_similar(item["rule"], existing_texts)
    ]
    duplicates = before - len(rules)
    if not rules:
        return {
            "dimension": "节拍序列", "status": "all_duplicates",
            "duplicates": duplicates, "rewritten": rewritten,
        }

    passed_seq, seq_high, seq_low = _verify_beat_sequence(
        provider, rules, high_text, low_text,
    )
    for item in rules:
        item["passed"] = passed_seq
        item["winner"] = "HIGH" if passed_seq else "LOW"
        item["reason"] = f"节拍序列 A/B 投票 {seq_high}:{seq_low}"
    verified = rules
    written = passed = 0
    for item in verified:
        beat = str((item.get("scope") or {}).get("beat") or "")
        card_id = "beat_" + hashlib.sha1(
            f"{novel_id}:{beat}:{item['rule']}".encode("utf-8")
        ).hexdigest()[:18]
        db.add(StyleRuleCard(
            project_id=BOOK_CARD_PROJECT_ID,
            card_id=card_id,
            dim="节拍序列",
            text=item["rule"],
            scope=item.get("scope") or {"scenes": [], "beat": beat},
            source={
                "kind": "induced_beat",
                "novel_id": int(novel_id),
                "dimension": "节拍序列",
                "step": beat,
                "evidence": item.get("evidence") or {},
                "verification": {
                    "passed": item.get("passed"),
                    "winner": item.get("winner"),
                    "reason": item.get("reason"),
                    "in_sample": True,
                },
                "induced_at": datetime.now(timezone.utc).isoformat(),
            },
            status="active" if item.get("passed") else "weak",
        ))
        written += 1
        passed += 1 if item.get("passed") else 0
    db.commit()
    return {
        "dimension": "节拍序列",
        "status": "written",
        "scenes": scene_names,
        "rules": len(verified),
        "passed": passed,
        "written": written,
        "duplicates": duplicates,
        "rewritten": rewritten,
        "ungrounded": ungrounded,
        "sequence_votes": [seq_high, seq_low],
    }
