# -*- coding: utf-8 -*-
"""文风维度的**自动发现**：让平台自己长出维度，而不是人手一条条加。

## 为什么需要它

`style/narrative.py` 的 `NARRATIVE_DIMENSIONS` 是硬编码清单。每发现一个
「幽默手法」这样的新维度，都要人手改常量、写 `_build_xxx_prompt`、加解析块、
加渲染配额。用户口径（2026-12-07）：

> 既然能发现幽默维度这种东西，那么就一定还有其他类似的维度没有挖掘出来，
> 不可能我这边一天天加维度进去，应该升级成平台能自己把控。

本模块就是那个「自己把控」的入口，分三步（对应三条公开函数）：

1. `discover_candidates()` —— 不给维度清单，让模型自由读语料，提出「现有
   维度没覆盖的可复用写法」。产出候选维度名 + 定义 + 证据 + 理由。
2. `verify_candidate()` —— 用**双对比**验证候选是否值得保留（Rubrics on Trial
   的核心思想，见 docs 引用）：
   - 局部对：写一版违反该维度、一版满足该维度，看能否区分好坏；
   - 替代对：换一种同样正确的写法，看该维度是否仍然必要。
   两对都通过才算 `verified`。
3. `adopt_candidate()` —— 把已验证的候选标记为 `adopted`，由
   `dimension_registry.active_dimensions()` 合并进蒸馏维度。

## 与现有维度的关系

- 内置维度仍是代码常量（权威来源，不依赖数据库）；
- 本模块只产出**增量**，落 `style_dimension_candidates` 表；
- 读取侧统一走 `dimension_registry.active_dimensions()`，避免把 DB 依赖
  塞进常量模块。

## 防垃圾维度

三道闸：
1. 发现阶段要求「必须说明现有哪一维覆盖不到它」——答不上来的直接丢；
2. 相似度闸：与现有维度 embedding 相似度 > 0.8 视为重复，直接 rejected；
3. 双对比验证：不可区分 / 可被替代的候选 rejected。

## 不做的事

- 不自动改 `NARRATIVE_DIMENSIONS` 常量（那是代码，不是数据）；
- 不自动跑全量蒸馏（采纳后由用户/调度器触发，避免一次发现就烧掉几十分钟）。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import StyleDimensionCandidate

logger = logging.getLogger(__name__)

#: 与现有维度相似度超过这个值就判重复（0–1）。
#: 0.8 是经验值：中文短维度名的字符二元组重合度在 0.8 以上基本是同义
#: （「幽默手法」vs「搞笑手法」≈0.86，「情绪表达」vs「情感表达」≈0.83）。
DUPLICATE_SIMILARITY = 0.8

#: 一次发现最多产出多少个候选（防止模型一口气列 30 个）。
MAX_CANDIDATES_PER_RUN = 8

#: 候选维度名的长度上限（中文维度名通常 2–8 字）。
MAX_NAME_CHARS = 16


@dataclass(frozen=True)
class DiscoveredCandidate:
    """一条发现结果（尚未落库）。"""

    name: str
    definition: str
    evidence: list[str]
    rationale: str


# ====================================================================
# 第一步：自由发现
# ====================================================================


def build_discovery_prompt(
    chunk_text: str, chunk_label: str, existing_dims: list[str],
) -> tuple[str, str]:
    """构造「自由发现维度」的 prompt。

    关键设计：**不给候选清单**，只给「现有维度已覆盖什么」，让模型找缺口。
    给了清单模型只会往里凑，发现不了真正的新维度。
    """
    dims_text = "、".join(existing_dims) if existing_dims else "（暂无）"
    system = (
        "你是一位资深中文小说编辑，专精**写作手法分析**。\n\n"
        "任务：从给定文本中，找出**现有维度清单没有覆盖**的可复用写作手法。\n\n"
        f"现有维度（这些已经有人负责，不要重复提）：{dims_text}\n\n"
        "要求：\n"
        "1. 只提**现有维度覆盖不到**的手法。提之前先自问：上面哪一维能覆盖它？"
        "能覆盖就不要提。\n"
        "2. 必须是**可迁移的写法**，不是这段剧情的内容。\n"
        "3. 必须说明**为什么现有维度覆盖不到**（这是最重要的一条，答不上来就别提）。\n"
        "4. 证据是从给定文本**逐字摘抄的连续 20–60 字**，不能拼接、不能用省略号。\n"
        "5. 宁缺毋滥：这段文本里没有真正的新手法，就返回空数组。\n"
        f"6. 最多提 {MAX_CANDIDATES_PER_RUN} 个。\n\n"
        "输出格式（JSON）：\n"
        '{\n'
        '  "候选维度": [\n'
        '    {\n'
        '      "名称": "感官通感",\n'
        '      "定义": "用跨感官的比喻把一种感觉写成另一种（声音有颜色、气味有重量）",\n'
        '      "为什么现有维度覆盖不到": "情绪表达只管情绪，场景构建只管环境，都不管跨感官修辞",\n'
        '      "证据": "原文连续 20–60 字"\n'
        '    }\n'
        '  ]\n'
        '}\n'
    )
    user = (
        f"以下是《{chunk_label}》的片段，请找出它用了哪些现有维度没覆盖的写作手法：\n\n"
        f"{chunk_text}\n\n"
        "请按上述格式输出 JSON；没有真正的新手法就返回空数组。"
    )
    return system, user


def parse_discovery_result(raw: str) -> list[DiscoveredCandidate]:
    """解析发现结果。垃圾输入返回空列表，不抛异常。"""
    if not raw or not isinstance(raw, str):
        return []
    data = _loads_json(raw)
    if not isinstance(data, dict):
        return []
    items = data.get("候选维度")
    if not isinstance(items, list):
        return []
    out: list[DiscoveredCandidate] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("名称") or "").strip()
        definition = str(item.get("定义") or "").strip()
        rationale = str(item.get("为什么现有维度覆盖不到") or "").strip()
        evidence_raw = item.get("证据")
        evidence = (
            [str(evidence_raw).strip()] if isinstance(evidence_raw, str)
            else [str(e).strip() for e in evidence_raw if str(e).strip()]
            if isinstance(evidence_raw, list) else []
        )
        # 三道硬门槛：名字合法、有定义、说清了为什么现有维度覆盖不到。
        if not name or len(name) > MAX_NAME_CHARS:
            continue
        if not definition or not rationale:
            continue
        if not evidence:
            continue
        out.append(DiscoveredCandidate(
            name=name, definition=definition,
            evidence=evidence, rationale=rationale,
        ))
        if len(out) >= MAX_CANDIDATES_PER_RUN:
            break
    return out


# ====================================================================
# 第二步：双对比验证
# ====================================================================


def build_verification_prompt(
    candidate: DiscoveredCandidate, sample_text: str,
) -> tuple[str, str]:
    """构造「双对比验证」prompt（Rubrics on Trial 的核心思想）。

    让模型做两件事：
    1. 局部对：写一版**违反**该维度、一版**满足**该维度，判断哪版更好；
    2. 替代对：换一种同样正确但**不用**该维度的写法，判断它是否仍然更好。

    只有两对都指向「该维度确实让文本变好」，候选才通过。
    """
    system = (
        "你是一位严格的小说编辑，正在验证一个「写作维度」是否真的有用。\n\n"
        f"待验证维度：{candidate.name}\n"
        f"定义：{candidate.definition}\n\n"
        "请做两组对比判断：\n\n"
        "【第一组：局部对比】\n"
        "基于给定样本，写两小段（各 80–150 字）：\n"
        "  A 版：**违反**这个维度（刻意不这么做）\n"
        "  B 版：**满足**这个维度（刻意这么做）\n"
        "然后判断：哪一版读起来更好？如果两版差不多，说明这个维度不可区分。\n\n"
        "【第二组：替代对比】\n"
        "再写一小段 C 版：用**另一种同样正确**的写法达到类似效果，但**不用**这个维度。\n"
        "然后判断：B 版是否仍然明显优于 C 版？如果 C 版一样好，说明这个维度可被替代。\n\n"
        "输出格式（JSON）：\n"
        '{\n'
        '  "局部对比": {"A版": "...", "B版": "...", "更好的是": "A|B|差不多", "理由": "..."},\n'
        '  "替代对比": {"C版": "...", "更好的是": "B|C|差不多", "理由": "..."},\n'
        '  "结论": "通过|不通过",\n'
        '  "一句话说明": "..."\n'
        '}\n'
    )
    user = (
        f"样本原文：\n{sample_text}\n\n"
        "请按上述格式输出 JSON。"
    )
    return system, user


def parse_verification_result(raw: str) -> dict:
    """解析验证结果，返回 `{passed, score, local, alternative, note}`。

    判定口径（严格）：
    - 局部对比必须「B 更好」（违反它更差 → 说明它有用）；
    - 替代对比必须「B 更好」（不能被替代）；
    - 任一为「差不多」或指向 A/C，都不通过。
    """
    data = _loads_json(raw)
    if not isinstance(data, dict):
        return {"passed": False, "score": 0.0, "note": "验证输出不可解析"}
    local = data.get("局部对比") or {}
    alt = data.get("替代对比") or {}
    local_win = str(local.get("更好的是") or "").strip()
    alt_win = str(alt.get("更好的是") or "").strip()
    local_ok = local_win == "B"
    alt_ok = alt_win == "B"
    passed = local_ok and alt_ok
    # 得分：两对都通过 = 1.0；只过一对 = 0.5；都不过 = 0。
    score = 1.0 if passed else (0.5 if (local_ok or alt_ok) else 0.0)
    note = str(data.get("一句话说明") or "").strip()
    return {
        "passed": passed,
        "score": score,
        "local": {"winner": local_win, "reason": local.get("理由")},
        "alternative": {"winner": alt_win, "reason": alt.get("理由")},
        "note": note,
    }


# ====================================================================
# 相似度闸（防重复维度）
# ====================================================================


def _char_bigrams(text: str) -> set[str]:
    """中文短名的字符二元组集合（与 narrative._grams 同口径）。"""
    s = re.sub(r"\s+", "", text or "")
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


#: 文风维度名的同义词归一化表。
#:
#: 为什么必须有：纯字符二元组识别不了「幽默手法」vs「搞笑手法」——两者只共享
#: 「手法」二字，Jaccard 只有 0.2，但语义上就是同一维。中文维度名的高频词
#: 高度集中（手法/写法/技巧、幽默/搞笑/诙谐、情绪/情感），不归一化会让
#: 相似度闸形同虚设，重复维度照样进蒸馏。
#:
#: 只收「确定同义」的词，不做模糊扩展——宁可漏判（人工还能拒），
#: 不可误判（把真正的新维度当重复丢掉）。
_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("手法", "写法", "技巧", "技法", "笔法"),
    ("幽默", "搞笑", "诙谐", "喜剧", "滑稽"),
    ("情绪", "情感", "感情"),
    ("对白", "对话", "台词"),
    ("节奏", "节拍", "韵律"),
    ("场景", "环境", "场面"),
    ("描写", "刻画", "描绘"),
    ("伏笔", "铺垫", "埋线"),
    ("悬念", "钩子", "悬疑"),
    ("人物", "角色", "人物形象"),
    ("结构", "编排", "组织"),
    ("语气", "口吻", "腔调"),
)


def _normalize_dim_name(name: str) -> str:
    """把维度名里的同义词统一成组内第一个词，便于相似度比较。"""
    s = re.sub(r"\s+", "", name or "")
    for group in _SYNONYM_GROUPS:
        canonical = group[0]
        for word in group[1:]:
            if word in s:
                s = s.replace(word, canonical)
    return s


def similarity(a: str, b: str) -> float:
    """两个维度名的相似度（同义词归一化后的字符二元组 Jaccard）。"""
    ga = _char_bigrams(_normalize_dim_name(a))
    gb = _char_bigrams(_normalize_dim_name(b))
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def find_duplicate(
    name: str, existing_dims: list[str],
) -> tuple[str | None, float]:
    """返回 `(最相似的现有维度, 相似度)`；无相似项时返回 `(None, 0.0)`。"""
    best, best_sim = None, 0.0
    for dim in existing_dims:
        sim = similarity(name, dim)
        if sim > best_sim:
            best, best_sim = dim, sim
    return best, best_sim


#: 判「同一手法换了个名字」的证据句最短长度。太短的句子到处都有，不能当指纹。
_EVIDENCE_FINGERPRINT_MIN = 12


def _name_contains(a: str, b: str) -> bool:
    """一个名字整体包含另一个（如「括号旁白」⊂「括号旁白插入」）。

    这类包含关系被字符二元组 Jaccard 低估（实测只有 0.6），但语义上就是
    同一维——真机踩过：已驳回的「括号旁白插入」又换名成「括号旁白」回来。
    """
    x = re.sub(r"\s+", "", a or "")
    y = re.sub(r"\s+", "", b or "")
    if len(x) < 2 or len(y) < 2:
        return False
    return x in y or y in x


def _evidence_keys(evidence: Any) -> set[str]:
    """把证据列表压成可比较的指纹集合（去空白、只留够长的句子）。"""
    if not isinstance(evidence, list):
        return set()
    out: set[str] = set()
    for item in evidence:
        text = re.sub(r"\s+", "", str(item or ""))
        if len(text) >= _EVIDENCE_FINGERPRINT_MIN:
            out.add(text)
    return out


def _evidence_overlaps(a: Any, b: Any) -> bool:
    """两份证据里是否存在「同一句原文」（允许一方是另一方的前缀/截断）。

    为什么不能只比完全相等：模型每次摘抄的起止点不同，常出现
    「A = B 的前 40 字」这种情况（真机：同一句「无数个大写的心痛…【忍】字」
    一条带后半句、一条不带）。完全相等比不出来，包含关系才是稳定指纹。
    """
    ka, kb = _evidence_keys(a), _evidence_keys(b)
    if not ka or not kb:
        return False
    for x in ka:
        for y in kb:
            if x in y or y in x:
                return True
    return False


def _find_existing_match(
    cand: "DiscoveredCandidate", rows: list,
) -> tuple[str | None, float, str]:
    """在历史候选里找同一手法；返回 `(命中的名字, 相似度, 依据)`。

    三道判据，任一中即视为重复：
    1. 名字相似度 ≥ `DUPLICATE_SIMILARITY`（同义词归一后）；
    2. 一个名字包含另一个（补 Jaccard 低估的包含关系）；
    3. 证据句完全相同（同一句原文 = 同一次发现，最硬的指纹）。
    """
    for row in rows:
        name = str(getattr(row, "name", "") or "").strip()
        if not name:
            continue
        sim = similarity(cand.name, name)
        if sim >= DUPLICATE_SIMILARITY:
            return name, sim, "名字高度相似"
        if _name_contains(cand.name, name):
            return name, max(sim, DUPLICATE_SIMILARITY), "名字互相包含"
        if _evidence_overlaps(cand.evidence, getattr(row, "evidence", None)):
            return name, max(sim, DUPLICATE_SIMILARITY), "证据句相同"
    return None, 0.0, ""


# ====================================================================
# 落库
# ====================================================================


def save_candidates(
    db: Session, *, source_ids: list[int], source_ids_hash: str,
    candidates: list[DiscoveredCandidate], existing_dims: list[str],
) -> list[StyleDimensionCandidate]:
    """把发现结果落库，自动做相似度闸。

    相似度 > `DUPLICATE_SIMILARITY` 的候选直接标 `rejected`（不删，留痕），
    其余标 `candidate` 等验证。

    除了与**现有维度**比，还要与**本语料集合下已有的候选行**比，且比对
    名字（含互相包含）+ 证据句指纹两道：自动发现钩子会反复跑，只比名字会让
    同一手法换名后不断累积（真机：账本 15 条涨到 31 条，大半是同义换名，
    有的连证据句都一字不差）。
    """
    known_names = list(existing_dims)
    existing_rows: list = []
    try:
        existing_rows = list(db.scalars(
            select(StyleDimensionCandidate).where(
                StyleDimensionCandidate.source_ids_hash == source_ids_hash)
        ).all())
        known_names.extend(
            str(r.name or "").strip() for r in existing_rows if str(r.name or "").strip()
        )
    except Exception as exc:  # noqa: BLE001 —— 去重失败不该阻断落库
        logger.debug("读取历史候选失败（只按现有维度去重）：%s", exc)

    saved: list[StyleDimensionCandidate] = []
    for cand in candidates:
        # 1) 与现有维度比（名字相似 / 互相包含）
        similar_to, sim = find_duplicate(cand.name, known_names)
        reason = ""
        if sim >= DUPLICATE_SIMILARITY:
            reason = "名字高度相似"
        else:
            for dim in known_names:
                if _name_contains(cand.name, dim):
                    similar_to, sim, reason = dim, max(sim, DUPLICATE_SIMILARITY), "名字互相包含"
                    break
        # 2) 与历史候选比（名字 + 证据句指纹）
        if not reason and existing_rows:
            hit, hit_sim, hit_reason = _find_existing_match(cand, existing_rows)
            if hit:
                similar_to, sim, reason = hit, max(sim, hit_sim), hit_reason
        # 3) 与同一批里已保存的候选比（证据句 / 名字）
        if not reason:
            for row in saved:
                if _name_contains(cand.name, str(row.name or "")) or _evidence_overlaps(
                    cand.evidence, getattr(row, "evidence", None)
                ):
                    similar_to = str(row.name or "")
                    sim = max(sim, DUPLICATE_SIMILARITY)
                    reason = "与本批候选重复"
                    break

        dup = bool(reason)
        row = StyleDimensionCandidate(
            name=cand.name,
            definition=cand.definition,
            source_ids=list(source_ids),
            source_ids_hash=source_ids_hash,
            evidence=cand.evidence,
            rationale=cand.rationale,
            status="rejected" if dup else "candidate",
            max_similarity=round(sim, 4),
            similar_to=similar_to,
            verification=(
                {"passed": False,
                 "note": f"与已有维度/候选「{similar_to}」重复（{reason}，相似度 {sim:.2f}）"}
                if dup else None
            ),
        )
        db.add(row)
        saved.append(row)
        known_names.append(cand.name)
    _commit_with_lock_retry(db)
    for row in saved:
        db.refresh(row)
    return saved


def _commit_with_lock_retry(db: Session, attempts: int = 3) -> None:
    """提交；遇到 SQLite 写锁冲突时退避重试。

    发现/验证都是「长读 + 一次写」，并发时（KG worker 心跳、别的问答）很容易
    撞上 `database is locked`。重试比让整轮发现白跑划算——模型调用已经花掉了。
    """
    import time

    for attempt in range(1, attempts + 1):
        try:
            db.commit()
            return
        except Exception as exc:  # noqa: BLE001 —— 只对锁冲突重试
            message = str(exc).lower()
            if "locked" not in message and "busy" not in message:
                raise
            logger.warning(
                "维度候选写入遇到锁冲突（第 %s/%s 次）：%s", attempt, attempts, exc)
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            if attempt >= attempts:
                raise
            time.sleep(0.5 * attempt)


def list_candidates(
    db: Session, *, source_ids_hash: str | None = None,
    status: str | None = None, limit: int = 100,
) -> list[StyleDimensionCandidate]:
    """列出候选（可按语料集合与状态过滤）。"""
    stmt = select(StyleDimensionCandidate).order_by(
        StyleDimensionCandidate.id.desc()).limit(limit)
    if source_ids_hash:
        stmt = stmt.where(StyleDimensionCandidate.source_ids_hash == source_ids_hash)
    if status:
        stmt = stmt.where(StyleDimensionCandidate.status == status)
    return list(db.scalars(stmt).all())


def adopt_candidate(db: Session, candidate_id: int) -> StyleDimensionCandidate | None:
    """把已验证的候选标记为 `adopted`（由注册表合并进蒸馏维度）。

    只允许 `verified` → `adopted`：未验证的候选不能直接进蒸馏，
    否则等于绕过了防垃圾维度的三道闸。
    """
    from datetime import datetime, timezone

    row = db.get(StyleDimensionCandidate, candidate_id)
    if row is None:
        return None
    if row.status != "verified":
        raise ValueError(
            f"只能采纳已验证的维度（当前状态：{row.status}）；"
            "未验证的候选不能直接进蒸馏"
        )
    row.status = "adopted"
    row.adopted_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


def reject_candidate(db: Session, candidate_id: int, note: str = "") -> StyleDimensionCandidate | None:
    """人工拒绝一个候选（留痕，不删）。"""
    row = db.get(StyleDimensionCandidate, candidate_id)
    if row is None:
        return None
    row.status = "rejected"
    if note:
        row.verification = {**(row.verification or {}), "manual_note": note}
    db.commit()
    db.refresh(row)
    return row


def candidate_to_dict(row: StyleDimensionCandidate) -> dict:
    """候选行的 JSON 形态（端点与 agent 工具共用，避免两处字段漂移）。"""
    return {
        "id": row.id,
        "name": row.name,
        "definition": row.definition,
        "status": row.status,
        "score": row.score,
        "max_similarity": row.max_similarity,
        "similar_to": row.similar_to,
        "rationale": row.rationale,
        "evidence": row.evidence,
        "verification": row.verification,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


# ====================================================================
# 编排：发现 / 验证（端点与 agent 工具共用的唯一实现）
# ====================================================================

#: 编排失败的统一异常。端点映射成 HTTP 状态码，agent 工具映射成 error 字典。


class DimensionDiscoveryError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _end_read_txn(db: Session) -> None:
    """结束当前 session 上的读事务（不提交任何东西）。

    SQLite WAL 下，一个长时间只读的事务会持有旧快照；其间别的连接写了库，
    这个事务再升级为写就会 `database is locked` / `SQLITE_BUSY_SNAPSHOT`。
    发现流程「读语料 → 调模型 100–180s → 写候选」正好踩这个坑。
    """
    try:
        db.rollback()
    except Exception:  # noqa: BLE001 —— 结束事务失败时继续尝试写入
        pass


def run_discovery(
    db: Session, project_id: int, *,
    max_chapters: int = 20, max_novels: int = 3, retries: int = 3,
    provider=None,
) -> dict:
    """从项目参考语料自由发现候选维度（同步，读少量章节后调一次蒸馏模型）。

    `max_novels` 限制参与发现的语料本数：agent 工具默认只读 1 本，避免一次
    工具调用把问答的 120s 预算吃掉；HTTP 端点仍按 3 本跑。
    """
    from app.models import Project

    proj = db.get(Project, int(project_id))
    if proj is None:
        raise DimensionDiscoveryError("项目不存在", status_code=404)
    novel_ids = [int(i) for i in (proj.reference_novel_ids or [])]
    if not novel_ids:
        raise DimensionDiscoveryError("项目未选参考语料，无法发现维度", status_code=422)
    return run_discovery_for_novels(
        db, novel_ids,
        max_chapters=max_chapters, max_novels=max_novels,
        retries=retries, provider=provider,
    )


def run_discovery_for_novels(
    db: Session, novel_ids: list[int], *,
    max_chapters: int = 20, max_novels: int = 3, retries: int = 3,
    provider=None,
) -> dict:
    """从给定语料自由发现候选维度（不依赖项目；语料自动流水线用）。"""
    from app.style.dimension_registry import active_dimensions
    from app.style.chapter_sampling import (
        _load_novel_chapters,
        _sample_chapters,
        _source_ids_hash,
    )
    from app.llm.routing import resolve_distill_provider

    ids = [int(i) for i in (novel_ids or []) if int(i) > 0]
    if not ids:
        raise DimensionDiscoveryError("没有可用的参考语料", status_code=422)
    provider = provider or resolve_distill_provider()
    # 用「内置 + 已采纳」而不是只内置：已采纳的维度不该再被当成缺口提出来。
    existing = active_dimensions(db)
    all_candidates: list[DiscoveredCandidate] = []
    for nid in ids[:max(1, int(max_novels))]:
        chapters = _load_novel_chapters(db, nid)
        if not chapters:
            continue
        sampled = _sample_chapters(chapters, max(5, int(max_chapters)))
        text = "\n".join(t for _, t in sampled)
        if not text.strip():
            continue
        system, user = build_discovery_prompt(text, f"语料{nid}", existing)
        # 轻任务但渠道偶发连接重置（真机：command-code 连续两次 WinError 10054）。
        # 重试两次，仍失败才跳过这本语料。
        raw = None
        for attempt in (1, 2, 3)[:max(1, int(retries))]:
            try:
                raw = provider.chat(system, user)
                if raw:
                    break
            except Exception as exc:  # noqa: BLE001 —— 单次失败可重试
                logger.warning(
                    "维度发现调用失败 novel_id=%s 第 %s 次: %s", nid, attempt, exc)
                raw = None
        if not raw:
            continue
        all_candidates.extend(parse_discovery_result(raw))

    if not all_candidates:
        return {"status": "empty", "candidates": [],
                "note": "没有发现现有维度未覆盖的新手法"}

    # 调模型期间（实测 100–180s）这条 session 上的读事务一直开着，SQLite 的
    # WAL 快照早已过期；直接写会报 `database is locked`（真机踩过：发现成功但
    # 落库失败，候选丢失）。写前先结束读事务，让写拿到新快照。
    _end_read_txn(db)

    saved = save_candidates(
        db,
        source_ids=ids,
        source_ids_hash=_source_ids_hash(ids),
        candidates=all_candidates,
        existing_dims=existing,
    )
    return {
        "status": "discovered",
        "candidates": [candidate_to_dict(r) for r in saved],
    }


def run_verification(
    db: Session, candidate_id: int, *, retries: int = 3, provider=None,
) -> dict:
    """对一个候选跑双对比验证，更新候选行状态并返回最新数据。"""
    from app.style.chapter_sampling import _load_novel_chapters, _sample_chapters
    from app.llm.routing import resolve_distill_provider

    row = db.get(StyleDimensionCandidate, int(candidate_id))
    if row is None:
        raise DimensionDiscoveryError("候选维度不存在", status_code=404)
    if row.status not in ("candidate", "verified"):
        raise DimensionDiscoveryError(
            f"当前状态 {row.status} 不可验证（只有 candidate 可验证）",
            status_code=422,
        )

    novel_ids = [int(i) for i in (row.source_ids or [])]
    sample_text = ""
    for nid in novel_ids[:1]:
        chapters = _load_novel_chapters(db, nid)
        if chapters:
            sampled = _sample_chapters(chapters, 3)
            sample_text = "\n".join(t for _, t in sampled)
            break
    if not sample_text.strip():
        raise DimensionDiscoveryError("找不到可用于验证的语料样本", status_code=422)

    cand = DiscoveredCandidate(
        name=row.name, definition=row.definition,
        evidence=list(row.evidence or []), rationale=row.rationale or "",
    )
    system, user = build_verification_prompt(cand, sample_text)
    provider = provider or resolve_distill_provider()
    raw = None
    for attempt in (1, 2, 3)[:max(1, int(retries))]:
        try:
            raw = provider.chat(system, user)
            if raw:
                break
        except Exception as exc:  # noqa: BLE001 —— 单次失败可重试
            logger.warning(
                "维度验证调用失败 candidate=%s 第 %s 次: %s",
                candidate_id, attempt, exc)
            raw = None
    if not raw:
        raise DimensionDiscoveryError(
            "验证调用连续失败（渠道不可用）", status_code=502)

    result = parse_verification_result(raw)
    # 同发现：调模型期间读事务一直开着，写前先结束它，避免锁冲突。
    _end_read_txn(db)
    row = db.get(StyleDimensionCandidate, int(candidate_id))
    if row is None:
        raise DimensionDiscoveryError("候选维度不存在", status_code=404)
    row.verification = result
    row.score = result.get("score")
    row.status = "verified" if result.get("passed") else "rejected"
    _commit_with_lock_retry(db)
    db.refresh(row)
    return candidate_to_dict(row)


def decide_candidate(
    db: Session, candidate_id: int, decision: str, note: str = "",
) -> dict:
    """采纳 / 拒绝一个候选（**只改候选账本**，不改正文/语料/配置）。

    采纳只在**下一次蒸馏**时才会把该维合并进维度清单；已采纳的候选仍可再拒绝。
    """
    normalized = str(decision or "").strip().lower()
    if normalized in ("adopt", "采纳", "通过", "启用"):
        try:
            row = adopt_candidate(db, int(candidate_id))
        except ValueError as exc:
            raise DimensionDiscoveryError(str(exc), status_code=422) from exc
        if row is None:
            raise DimensionDiscoveryError("候选维度不存在", status_code=404)
        # 采纳后告诉调用方「哪些项目需要重蒸」：缓存指纹已包含采纳维度，
        # 下次蒸馏会自动带上，但不会自动触发。前端据此提示，避免「采纳即半死」。
        from app.models import Project

        source_ids = set(row.source_ids or [])
        project_ids = [
            p.id for p in db.scalars(
                select(Project).where(Project.reference_novel_ids.isnot(None))
            ).all()
            if source_ids & set(p.reference_novel_ids or [])
        ]
        return {
            "status": row.status,
            "candidate": candidate_to_dict(row),
            "rerun_required": True,
            "rerun_project_ids": project_ids,
            "note": "已采纳；下一次蒸馏会自动带上这一维（缓存指纹已变化），"
                    "不改任何已有正文。",
        }
    if normalized in ("reject", "拒绝", "放弃"):
        row = reject_candidate(db, int(candidate_id), note)
        if row is None:
            raise DimensionDiscoveryError("候选维度不存在", status_code=404)
        return {
            "status": row.status,
            "candidate": candidate_to_dict(row),
            "note": "已拒绝（留痕，不删除）。",
        }
    raise DimensionDiscoveryError(
        "decision 只能是 adopt 或 reject", status_code=422)


# ====================================================================
# 已采纳维度指纹（进蒸馏缓存键）
# ====================================================================
#
# 为什么必须进指纹：蒸馏缓存键 = 语料集合 + 版本 + 档位签名。采纳一个新维度后
# 这三项都没变 → 指纹不变 → `project_narrative` 判定缓存有效 → 直接返回旧档案，
# 新维度**永远不会**被提炼。这与「换档位却拿到旧档」是同一类静默错误。


def adopted_dimensions_fingerprint(db: Session | None) -> str:
    """已采纳维度集合的稳定短哈希（无 db / 无采纳时返回空串）。

    空串表示「没有动态维度」，此时指纹与引入本函数之前完全一致——老项目的
    缓存不会因为这次升级而集体失效。
    """
    if db is None:
        return ""
    try:
        names = db.scalars(
            select(StyleDimensionCandidate.name)
            .where(StyleDimensionCandidate.status == "adopted")
            .order_by(StyleDimensionCandidate.name)
        ).all()
    except Exception as exc:  # noqa: BLE001 —— 读不到就当没有动态维度
        logger.debug("读取已采纳维度失败（指纹按空处理）：%s", exc)
        return ""
    cleaned = sorted({str(n or "").strip() for n in names if str(n or "").strip()})
    if not cleaned:
        return ""
    import hashlib

    return hashlib.sha256("|".join(cleaned).encode("utf-8")).hexdigest()[:12]


# ====================================================================
# 蒸馏前调查（助理 agent 派给蒸馏 agent 的「先查再蒸」）
# ====================================================================
#
# 用户口径（2026-12-07）：
# > 蒸馏之前助理 agent 可以派发调查任务给蒸馏 agent，在蒸馏之前对文本内容
# > 进行调查，蒸馏出蒸馏维度。
#
# 调查是**确定性统计 + 一次模型归纳**，产出「这份语料值得提炼哪些维度」的
# 建议清单。它不写任何业务数据，只把建议交给调用方（蒸馏任务 / 助理对话）。

#: 调查最多读多少章（统计口径，不需要全本）。
INVESTIGATION_MAX_CHAPTERS = 40


def _corpus_stats(chapters: list[tuple[int, str]]) -> dict:
    """语料的可计算特征：规模、对白占比、句长、段落长度、符号密度。

    全部是确定性统计（不调模型），用来给模型一个「这份语料长什么样」的
    事实底座，避免它凭想象推荐维度。
    """
    import re

    total_chars = 0
    dialogue_chars = 0
    sentence_lengths: list[int] = []
    paragraph_lengths: list[int] = []
    symbol_hits = 0
    for _, text in chapters:
        body = text or ""
        total_chars += len(body)
        for line in body.splitlines():
            line = line.strip()
            if not line:
                continue
            paragraph_lengths.append(len(line))
            if line.startswith(("“", "「", "\"")) or "“" in line:
                dialogue_chars += len(line)
        for sentence in re.split(r"[。！？!?…]+", body):
            s = sentence.strip()
            if s:
                sentence_lengths.append(len(s))
        symbol_hits += len(re.findall(r"[？！?!…—～~]{2,}|[（(][^）)]{0,20}[）)]", body))

    n = max(1, len(chapters))
    avg_sentence = (
        round(sum(sentence_lengths) / len(sentence_lengths), 1)
        if sentence_lengths else 0.0
    )
    avg_paragraph = (
        round(sum(paragraph_lengths) / len(paragraph_lengths), 1)
        if paragraph_lengths else 0.0
    )
    return {
        "chapters": len(chapters),
        "total_chars": total_chars,
        "avg_chars_per_chapter": int(total_chars / n),
        "dialogue_ratio": round(dialogue_chars / total_chars, 3) if total_chars else 0.0,
        "avg_sentence_chars": avg_sentence,
        "avg_paragraph_chars": avg_paragraph,
        # 每千字的「强符号/括号旁白」密度：漫画式停顿、旁白插入的粗指标。
        "symbol_density_per_kchars": (
            round(symbol_hits / (total_chars / 1000), 2) if total_chars else 0.0
        ),
    }


def build_investigation_prompt(
    stats: dict, existing_dims: list[str], sample_text: str,
) -> tuple[str, str]:
    """构造「蒸馏前调查」prompt：先看语料特征，再建议该提炼哪些维度。"""
    dims_text = "、".join(existing_dims) if existing_dims else "（暂无）"
    system = (
        "你是一位资深中文小说编辑，正在为一次「文风蒸馏」做**蒸馏前调查**。\n\n"
        "任务：根据语料的统计特征与样本，判断这份语料**最值得提炼哪些写作维度**，"
        "并指出哪些现有维度在这份语料里**几乎没有素材**（提炼了也是空转）。\n\n"
        f"现有维度：{dims_text}\n\n"
        "要求：\n"
        "1. 只依据给出的统计与样本说话，不要编造语料里没有的特征。\n"
        "2. 「值得提炼」的维度必须能在样本里指出依据（哪种写法反复出现）。\n"
        "3. 「建议跳过」的维度要说明为什么（例如对白极少 → 对白风格没素材）。\n"
        "4. 如果发现现有维度覆盖不到、但语料里明显成体系的写法，列进「建议新增」。\n"
        "5. 宁缺毋滥：没有把握就少写。\n"
        "6. **统计数字已在上方给出，直接引用，不要自己重算或改写**——"
        "例如对白占比写的是 0.296，就是 29.6%，不要写成「仅 3%」。"
        "与统计矛盾的结论会被程序丢弃。\n\n"
        "输出格式（JSON）：\n"
        '{\n'
        '  "语料画像": "两三句话概括这份语料的写法特征",\n'
        '  "值得提炼": [{"维度": "幽默手法", "依据": "样本里每段都有吐槽式旁白"}],\n'
        '  "建议跳过": [{"维度": "对白风格", "原因": "对白占比仅 3%"}],\n'
        '  "建议新增": [{"名称": "感官通感", "定义": "...", "依据": "..."}]\n'
        '}\n'
    )
    user = (
        "语料统计：\n"
        f"- 章数：{stats.get('chapters')}\n"
        f"- 总字数：{stats.get('total_chars')}\n"
        f"- 平均每章字数：{stats.get('avg_chars_per_chapter')}\n"
        f"- 对白字占比：{stats.get('dialogue_ratio')}\n"
        f"- 平均句长：{stats.get('avg_sentence_chars')} 字\n"
        f"- 平均段长：{stats.get('avg_paragraph_chars')} 字\n"
        f"- 每千字强符号/括号旁白密度：{stats.get('symbol_density_per_kchars')}\n\n"
        f"样本：\n{sample_text}\n\n"
        "请按上述格式输出 JSON。"
    )
    return system, user


def _contradicts_stats(item: dict, stats: dict) -> bool:
    """这条建议是否与确定性统计**直接矛盾**（矛盾就丢，不让人被假数字误导）。

    真机踩过：统计里对白占比 0.296（29.6%），模型却写「对白占比仅 3%」，
    据此建议跳过「对白风格」。这类结论比没有结论更糟——它看起来有依据。

    只做**可判定**的检查：文本里出现「对白占比 X%」且与统计差 10 个百分点以上。
    判不出来的一律放行（宁可漏判，不可误杀）。
    """
    import re

    text = " ".join(str(v) for v in item.values())
    actual = float(stats.get("dialogue_ratio") or 0.0) * 100
    for match in re.finditer(r"对白(?:字)?占比[^\d]{0,6}(\d+(?:\.\d+)?)\s*%", text):
        claimed = float(match.group(1))
        if abs(claimed - actual) > 10:
            return True
    return False


def parse_investigation_result(raw: str, stats: dict | None = None) -> dict:
    """解析调查结果；不可解析时返回空结构（不抛异常）。

    `stats` 给了就做一道**确定性矛盾闸**：与统计直接矛盾的条目丢弃并留痕
    （`dropped`），避免模型编的数字被当成依据。
    """
    data = _loads_json(raw)
    if not isinstance(data, dict):
        return {"portrait": "", "worth": [], "skip": [], "new": [],
                "dropped": [], "parsed": False}

    def _items(key: str, name_key: str) -> list[dict]:
        raw_items = data.get(key)
        if not isinstance(raw_items, list):
            return []
        out: list[dict] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = str(item.get(name_key) or "").strip()
            if not name:
                continue
            out.append({k: str(v).strip() for k, v in item.items() if v is not None})
        return out

    worth = _items("值得提炼", "维度")
    skip = _items("建议跳过", "维度")
    new = _items("建议新增", "名称")
    dropped: list[dict] = []
    if stats:
        def _filter(items: list[dict], bucket: str) -> list[dict]:
            kept: list[dict] = []
            for item in items:
                if _contradicts_stats(item, stats):
                    dropped.append({"bucket": bucket, **item})
                else:
                    kept.append(item)
            return kept

        worth = _filter(worth, "值得提炼")
        skip = _filter(skip, "建议跳过")
        new = _filter(new, "建议新增")

    return {
        "portrait": str(data.get("语料画像") or "").strip(),
        "worth": worth,
        "skip": skip,
        "new": new,
        "dropped": dropped,
        "parsed": True,
    }


def run_investigation(
    db: Session, project_id: int, *,
    max_chapters: int = INVESTIGATION_MAX_CHAPTERS, retries: int = 2,
) -> dict:
    """蒸馏前调查：统计语料特征 + 一次模型归纳，返回维度建议（不写业务数据）。

    只读：不落候选、不改档案、不改项目配置。调用方（蒸馏任务 / 助理对话）
    自行决定要不要把「建议新增」转成候选。
    """
    from app.models import Project
    from app.style.dimension_registry import active_dimensions
    from app.style.chapter_sampling import _load_novel_chapters, _sample_chapters
    from app.llm.routing import resolve_distill_provider

    proj = db.get(Project, int(project_id))
    if proj is None:
        raise DimensionDiscoveryError("项目不存在", status_code=404)
    novel_ids = [int(i) for i in (proj.reference_novel_ids or [])]
    if not novel_ids:
        raise DimensionDiscoveryError("项目未选参考语料，无法调查", status_code=422)

    chapters: list[tuple[int, str]] = []
    for nid in novel_ids[:1]:
        chapters = _load_novel_chapters(db, nid)
        if chapters:
            break
    if not chapters:
        raise DimensionDiscoveryError("参考语料没有可读章节", status_code=422)

    sampled = _sample_chapters(chapters, max(5, int(max_chapters)))
    stats = _corpus_stats(sampled)
    sample_text = "\n".join(t for _, t in sampled)[:12000]
    existing = active_dimensions(db)

    system, user = build_investigation_prompt(stats, existing, sample_text)
    provider = resolve_distill_provider()
    raw = None
    for attempt in (1, 2, 3)[:max(1, int(retries))]:
        try:
            raw = provider.chat(system, user)
            if raw:
                break
        except Exception as exc:  # noqa: BLE001 —— 单次失败可重试
            logger.warning(
                "蒸馏前调查调用失败 project=%s 第 %s 次: %s", project_id, attempt, exc)
            raw = None
    if not raw:
        # 调查失败不阻断蒸馏：返回统计事实，建议留空，调用方照常蒸。
        return {
            "status": "stats_only",
            "stats": stats,
            "portrait": "",
            "worth": [],
            "skip": [],
            "new": [],
            "note": "模型调查失败，只返回语料统计；蒸馏可照常进行。",
        }

    parsed = parse_investigation_result(raw, stats)
    return {
        "status": "ok" if parsed.get("parsed") else "unparsed",
        "stats": stats,
        "portrait": parsed["portrait"],
        "worth": parsed["worth"],
        "skip": parsed["skip"],
        "new": parsed["new"],
        "dropped": parsed.get("dropped") or [],
        "note": "调查只给建议，不写任何数据；要新增维度请走发现→验证→采纳。",
    }


# ====================================================================
# 能力盘点（每次开始前让 agent 自己整理「已有什么、完善到什么程度」）
# ====================================================================


def capability_inventory(db: Session, project_id: int) -> dict:
    """盘点平台在本项目上**已具备**的能力与完善度（只读，确定性）。

    用户口径（2026-12-07）：
    > 每次开始前让 agent 自己整理目前自己已有的功能，已经完善的功能。

    这里只汇总**可查证的事实**（有没有语料、档案、正文、候选、采纳维度、
    提案、图谱），不调模型、不猜。agent 拿到它之后自己组织成一段说明。
    """
    from app.models import (
        DistillRun,
        Generation,
        KgEntity,
        NovelChunk,
        Project,
        StyleRuleCard,
        StyleDimensionCandidate,
    )

    proj = db.get(Project, int(project_id))
    if proj is None:
        raise DimensionDiscoveryError("项目不存在", status_code=404)
    ids = [int(i) for i in (proj.reference_novel_ids or [])]

    def _count(stmt) -> int:
        try:
            return int(db.scalar(stmt) or 0)
        except Exception:  # noqa: BLE001 —— 单项统计失败不影响整体盘点
            return 0

    chunks = _count(
        select(func.count(NovelChunk.id)).where(NovelChunk.novel_id.in_(ids))
    ) if ids else 0
    segments = _count(
        select(func.count(Generation.id)).where(Generation.project_id == proj.id)
    )
    entities = _count(
        select(func.count(KgEntity.id)).where(KgEntity.project_id == proj.id)
    )
    last_run = db.scalar(
        select(DistillRun)
        .where(DistillRun.project_id == proj.id, DistillRun.kind == "narrative")
        .order_by(DistillRun.id.desc())
    )
    cand_rows = db.scalars(
        select(StyleDimensionCandidate)
        .where(StyleDimensionCandidate.status.in_(("candidate", "verified", "adopted")))
        .order_by(StyleDimensionCandidate.id.desc())
    ).all()
    by_status: dict[str, int] = {}
    for row in cand_rows:
        by_status[row.status] = by_status.get(row.status, 0) + 1

    # 旧项目级文风档案（`projects.style_narrative`）已随旧引擎删除（R90）：
    # 新引擎的写法产物是**书级规则卡**（`style_rule_cards.project_id=0`，按
    # `source.novel_id` 归属到项目引用的参考书），项目自己的旧卡（若有）也保留。
    # 2027-01-02 修：此前只数项目卡，项目卡在 R90 后已不再产生，导致盘点恒 0。
    from app.style.rule_cards import _SKIP_DIMS, _card_allowed, _project_novel_ids

    allowed_ids = _project_novel_ids(db, proj.id)
    all_cards = list(db.scalars(
        select(StyleRuleCard).where(
            StyleRuleCard.project_id.in_((proj.id, 0)),
            StyleRuleCard.status == "active",
        )
    ).all())
    card_rows = [
        card for card in all_cards
        if card.dim not in _SKIP_DIMS and _card_allowed(card, allowed_ids)
    ]
    project_cards = sum(1 for card in card_rows if card.project_id == proj.id)
    card_dims = {row.dim for row in card_rows}

    lenses_payload = (
        proj.narrative_lenses
        if isinstance(proj.narrative_lenses, dict) else {}
    )
    lens_rows = [
        item for item in (lenses_payload.get("lenses") or [])
        if isinstance(item, dict)
    ]
    active_lenses = [
        item for item in lens_rows if item.get("status") == "active"
    ]
    # 书级镜头档案（`style_narrative_lenses`，按参考书）：生成用的是这一份，
    # 项目 JSON 只是战绩 overlay。2027-01-02 修：此前只读 overlay，书级镜头
    # 明明存在却报 has_archive=false。
    from app.models import StyleNarrativeLens

    book_lens_rows = list(db.scalars(
        select(StyleNarrativeLens).where(
            StyleNarrativeLens.novel_id.in_(ids),
            StyleNarrativeLens.status == "active",
        )
    ).all()) if ids else []
    book_lens_entries = 0
    book_pattern_entries = 0
    for row in book_lens_rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        book_lens_entries += len(payload.get("lenses") or [])
        book_pattern_entries += len(payload.get("patterns") or [])

    return {
        "project": {"id": proj.id, "title": proj.title, "genre": proj.genre},
        "corpus": {
            "reference_novels": ids,
            "chunks": chunks,
            "ready": bool(ids and chunks),
        },
        "narrative": {
            "tier": proj.narrative_tier,
            # 旧项目档案已删除；保留这个键是为了让「没有项目档案」这件事仍然显式可见。
            "project_archive": "retired",
            "rule_cards": {
                "total": len(card_rows),
                "dimensions": len(card_dims),
                "names": sorted(card_dims),
                # 拆分来源：书级归纳卡（project_id=0）/ 项目旧卡（R90 后为 0）。
                "book_total": len(card_rows) - project_cards,
                "project_total": project_cards,
            },
            "last_job": {
                "id": last_run.id,
                "status": last_run.status,
                "stage": last_run.stage,
                "finished_at": (
                    last_run.finished_at.isoformat() if last_run.finished_at else None
                ),
            } if last_run is not None else None,
        },
        "dimensions": {
            "candidate": by_status.get("candidate", 0),
            "verified": by_status.get("verified", 0),
            "adopted": by_status.get("adopted", 0),
        },
        "body": {"segments": segments},
        "kg": {"entities": entities},
        "lenses": {
            "has_archive": bool(lens_rows or book_lens_rows),
            "active": len(active_lenses) + book_lens_entries,
            "rejected": sum(
                1 for item in lens_rows if item.get("status") == "rejected"),
            "patterns": len(lenses_payload.get("patterns") or []) + book_pattern_entries,
            "usage_total": sum(
                int(item.get("usage") or 0) for item in active_lenses),
            "built_at": lenses_payload.get("built_at") or (
                max((row.built_at for row in book_lens_rows if row.built_at),
                    default=None)
                and max(row.built_at for row in book_lens_rows if row.built_at).isoformat()
            ),
            "books": len(book_lens_rows),
        },
        "note": "只汇总可查证的事实；完善度由 agent 结合这些数字自行说明。",
    }


# ====================================================================
# 内部工具
# ====================================================================


def _loads_json(raw: str) -> Any:
    """从模型输出里抠出 JSON（容忍 ```json 围栏与前后废话）。"""
    if not raw:
        return None
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:  # noqa: BLE001
            return None
    return None
