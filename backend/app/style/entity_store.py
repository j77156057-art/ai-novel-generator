"""专名表的加载与缓存——按小说隔离，不跨书复用。

## 为什么要单独一层

`app/style/entities.py` 只有算法（PMI 召回、残片剔除、脱敏），
`app/style/entity_judge.py` 负责构建（含 LLM 判定）。这里负责**取用**：

- 什么时候该有表（原创模式需要，续写/角色聊天不需要）
- 表存哪里（按 novel_id 缓存，A 书的人名不能进 B 书的表）
- 什么时候失效（语料变了就要重建）

## 缓存位置

`raw_novels.clean_report` 是个 JSON 列，已经被清洗报告占用。专名表另存
`raw_novels` 旁边不现实（表结构固定），所以落磁盘：

    <数据目录>/entities/novel_{novel_id}.json

带 `source_size` 与 `source_chunks` 做失效判断：语料重新上传后 chunk 数或
总字数变化，就重建。
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CACHE_DIR_ENV = "ENTITY_CACHE_DIR"

#: 已经告警过的「判定缓存缺失」书籍，避免每次装配提示词都刷同一条日志。
_WARNED_DEGRADED: set[int] = set()


def _cache_dir() -> Path:
    """专名表缓存目录。可用环境变量覆盖（测试/多实例部署）。"""
    d = os.environ.get(_CACHE_DIR_ENV)
    if d:
        p = Path(d)
    else:
        # 落盘位置：项目内的 .cache/entities。**注意该目录在 .gitignore 里**——
        # 它只在本机复用，不走仓库：换机器/重新 clone 后需要重新建表（LLM 判定），
        # 手工补的词与降级也要重做。
        p = Path(os.environ.get("ENTITY_CACHE_DIR") or (Path(__file__).resolve().parents[3] / ".cache" / "entities"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def table_path(novel_id: int) -> Path:
    return _cache_dir() / f"novel_{novel_id}.json"


def verdict_cache_path(novel_id: int) -> Path:
    """逐词判定缓存：建表被中断后可续跑，不用重烧已判过的批次。"""
    return _cache_dir() / f"verdicts_novel_{novel_id}.json"


def entity_entries(table: dict[str, Any]) -> list[str]:
    """专名表里**实际有的**专名（跨类别合并）。

    ## 为什么不能只看「表是不是空字典」

    表里除了实体列表还有元数据（version / audited / source_chunks / novel_id…），
    所以一张**实体全空**的表 `bool(table)` 仍为真。而 `Redactor` 对空表是**空操作**
    （没有 pattern → 原文原样返回）—— 于是「以为脱敏了」，实际把带专名的原文
    直接送进提示词。判定必须看实体本身。
    """
    if not isinstance(table, dict):
        return []
    from app.style.entities import PLACEHOLDER_PREFIX

    out: list[str] = []
    for layer in PLACEHOLDER_PREFIX:
        for name in table.get(layer) or []:
            if isinstance(name, str) and name.strip():
                out.append(name)
    return out


def load_table(novel_id: int) -> dict[str, Any]:
    """读专名表。不存在或损坏返回 {}。"""
    p = table_path(novel_id)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - 表损坏不该阻断生成
        return {}


def save_table(novel_id: int, table: dict[str, Any]) -> Path:
    p = table_path(novel_id)
    p.write_text(json.dumps(table, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load_verdicts(novel_id: int) -> dict[str, str | None]:
    """读**逐词判定缓存**（只含「判出来了」的词；没判出来的不在里面）。

    为什么消费方需要它：表里只有留下的实体，而「被判成专名、后来又当残片
    剔掉」的词既不在表里、也不在 `dropped_fragments` 的语义之外——
    只看表无法区分它和「被判成普通词」的虚词。
    """
    from app.style.entity_judge import _load_cache

    return _load_cache(verdict_cache_path(novel_id))


def fragment_names(novel_id: int, table: dict[str, Any] | None = None) -> set[str]:
    """被残片剔除、但**确实只是表内某个更长专名的片段**的词。

    它们不在四个实体层里，`Redactor` 不会替换，所以「脱敏后没有占位符」
    不等于「原文里没有专名」——「九幽龙魔线」里的「九幽」就是这种。

    ## 只收「表内实名的子串」

    一个被剔除的片段与表内实名只有三种关系：

    - **子串**（九幽 ⊂ 九幽世界）：Redactor 不覆盖，必须靠检测拦 → 收；
    - **超串**（宋书航笑 ⊃ 宋书航）：脱敏会把里面的「宋书航」换成占位符，
      这条串再也不会原样出现 → 收进来纯属噪声，丢弃；
    - **无关**（神力 / 液态金：父词已被判成泛称并降级）：它不是任何名字的
      一部分，收进来只会误丢含这些泛词的规则 → 丢弃。

    两条附带收益：降级某个泛称后，它的残片自动退出检测集（不用再改数据）；
    检测正则从 700+ 条降到 600 出头。
    """
    table = load_table(novel_id) if table is None else table
    verdicts = load_verdicts(novel_id)
    from app.style.entities import PLACEHOLDER_PREFIX, is_particle_edge

    if not verdicts and table.get("dropped_fragments") and novel_id not in _WARNED_DEGRADED:
        # 静默降级是这里最危险的失败：残片集变空 → 只剩「占位符」一道闸门，
        # 参考书的残片名（九幽/霸宋…）会原样进提示词。至少留一条日志。
        _WARNED_DEGRADED.add(novel_id)
        logger.warning(
            "专名判定缓存缺失（novel_id=%s）：残片闸门降级为「只挡占位符」，"
            "参考书残片名可能进提示词；重建专名表可恢复", novel_id)

    # **只看四个实体层**：表里还有 candidates（近万个 PMI 候选）等元数据，
    # 拿它当「实名集合」会让任何候选都成了「别人的子串」，筛子直接失效。
    names: set[str] = set()
    for layer in PLACEHOLDER_PREFIX:
        for name in table.get(layer) or []:
            if isinstance(name, str) and name:
                names.add(name)

    out: set[str] = set()
    for names_ in (table.get("dropped_fragments") or {}).values():
        for w in names_ or []:
            # 「名字 + 虚词」的片段不进检测集：判定缓存可能把它记成专名，
            # 但它不是名字（判据与建表侧共用 `is_particle_edge`）。
            if not (isinstance(w, str) and len(w) >= 2 and verdicts.get(w)):
                continue
            if is_particle_edge(w):
                continue
            if any(len(n) > len(w) and w in n for n in names):
                out.add(w)
    return out


def reference_entity_names(novel_ids) -> set[str]:
    """多本参考书的实名集合（只读缓存表，**不建表**）。

    用途：渲染正文层规则时过滤「写着参考书具体卡司」的条目。取不到表就少几本，
    调用方据此决定要不要过滤（空集 = 不知道名字，别硬删规则）。
    """
    from app.style.entities import PLACEHOLDER_PREFIX

    out: set[str] = set()
    for raw_id in novel_ids or []:
        try:
            table = load_table(int(raw_id))
        except (TypeError, ValueError):
            continue
        for layer in PLACEHOLDER_PREFIX:
            for name in table.get(layer) or []:
                if isinstance(name, str) and len(name) >= 2:
                    out.add(name)
    return out


def merge_pinned(table: dict[str, Any], pinned: dict | None) -> dict[str, Any]:
    """把**手工置顶**的词并回四个实体层（就地修改并返回 table）。

    置顶解决的是召回下限问题：低于 PMI 频次线（100 次）的专名——比如只出现
    20 次的建筑名——重建时 LLM 根本看不到它们，只能由人补，并在 rebuild 之后
    原样合并回来。
    """
    if not isinstance(pinned, dict):
        return table
    from app.style.entities import PLACEHOLDER_PREFIX

    for layer, names in pinned.items():
        if layer not in PLACEHOLDER_PREFIX:
            continue
        bucket = table.setdefault(layer, [])
        for name in names or []:
            if isinstance(name, str) and name and name not in bucket:
                bucket.append(name)
    return table


def pin_entities(novel_id: int, layer: str, names) -> dict[str, Any]:
    """把若干词置顶到某一层：立即生效，且**下次重建表后自动合并回来**。"""
    from app.style.entities import PLACEHOLDER_PREFIX

    if layer not in PLACEHOLDER_PREFIX:
        raise ValueError(f"未知的实体层：{layer}")
    table = load_table(novel_id)
    pinned = table.get("pinned")
    if not isinstance(pinned, dict):
        pinned = {}
    current = list(pinned.get(layer) or [])
    for name in names or []:
        if isinstance(name, str) and name and name not in current:
            current.append(name)
    pinned[layer] = current
    table["pinned"] = pinned
    merge_pinned(table, {layer: current})
    save_table(novel_id, table)
    return table


def is_stale(table: dict[str, Any], *, chunks: int, chars: int) -> bool:
    """表是否该重建。

    语料重新上传后 chunk 数或总字数会变；两个都记，任一变化即失效。

    另外：**实体全空的表一律重建**（除非已标记 `judge_failed`）。旧版本写下的空表
    意味着「LLM 判定失败被吞掉」，它带着新鲜的 source_chunks/source_chars 指纹，
    会被当成有效表一直复用 → 脱敏永远是空操作 → 参考书专名直接进提示词。
    """
    if not table:
        return True
    if not entity_entries(table) and not table.get("judge_failed"):
        return True
    if table.get("source_chunks") != chunks:
        return True
    prev = table.get("source_chars")
    if isinstance(prev, int) and chars:
        # 允许 2% 抖动（清洗规则微调会改字数，不该触发全量重建）
        if abs(prev - chars) / max(chars, 1) > 0.02:
            return True
    return False


def _read_corpus(db, novel_id: int) -> tuple[str, int, int]:
    """读整本语料正文，返回 (text, chunks, chars)。

    **必须同时兼容两种 db**：
      - sqlite3.Connection（脚本 / probe）
      - SQLAlchemy Session（生成路径）

    SQLAlchemy 2 要求原生 SQL 显式包 `text()`，否则报
    "Textual SQL expression ... should be explicitly declared as text(...)"。
    这个差异收敛在此处，调用方不必关心。
    """
    sql = "SELECT text FROM novel_chunks WHERE novel_id = ? ORDER BY chapter_no, idx"

    def _rows_via_session() -> list[str] | None:
        try:
            from sqlalchemy import text as sql_text
            from sqlalchemy.orm import Session as OrmSession
        except ImportError:
            return None
        if not isinstance(db, OrmSession):
            return None
        res = db.execute(
            sql_text("SELECT text FROM novel_chunks WHERE novel_id = :nid "
                     "ORDER BY chapter_no, idx"),
            {"nid": novel_id},
        ).fetchall()
        return [r[0] for r in res]

    rows = _rows_via_session()
    if rows is None:
        rows = [r[0] for r in db.execute(sql, (novel_id,)).fetchall()]

    text = "\n".join(t or "" for t in rows)
    return text, len(rows), len(text)


def ensure_table(
    db,
    novel_id: int,
    *,
    provider=None,
    log=None,
) -> dict[str, Any]:
    """按需取专名表：有且不陈旧就复用，否则构建并落盘。

    构建只发生在原创模式第一次生成时，之后零成本。
    """
    from app.style.entity_judge import build_entity_table

    def _log(m: str) -> None:
        if log:
            log(m)

    text, chunks, chars = _read_corpus(db, novel_id)
    if not text:
        return {}

    cached = load_table(novel_id)
    if not is_stale(cached, chunks=chunks, chars=chars):
        _log(f"复用专名表：{table_path(novel_id)}（{chunks} chunk / {chars} 字）")
        return cached

    _log(f"构建专名表：{chunks} chunk / {chars} 字（PMI 召回 + LLM 判定）")
    if provider is None:
        from app.llm.provider import get_llm_provider
        provider = get_llm_provider()

    from app.style.entities import PLACEHOLDER_PREFIX

    table = build_entity_table(text, provider, log=_log,
                               cache_path=verdict_cache_path(novel_id))
    table["source_chunks"] = chunks
    table["source_chars"] = chars
    table["novel_id"] = novel_id
    # 手工置顶的词要跨重建存活：它们低于召回线，重建时 LLM 看不到。
    pinned = cached.get("pinned") if isinstance(cached, dict) else None
    if isinstance(pinned, dict) and pinned:
        merge_pinned(table, pinned)
    table["pinned"] = pinned if isinstance(pinned, dict) else {}
    if not entity_entries(table):
        # LLM 判定失败（渠道不可用 / 输出被截断 / 候选全被判为泛称）。
        # 先试规则法兜底：宁可脱敏粗一点，也不能让参考原文零注入。
        from app.style.entity_judge import rule_based_entity_table

        fallback = rule_based_entity_table(text)
        if entity_entries(fallback):
            fallback["source_chunks"] = chunks
            fallback["source_chars"] = chars
            fallback["novel_id"] = novel_id
            fallback["pinned"] = pinned if isinstance(pinned, dict) else {}
            _log(
                "LLM 判定为空，改用规则法兜底："
                + "、".join(f"{k} {len(fallback.get(k) or [])}" for k in PLACEHOLDER_PREFIX)
            )
            save_table(novel_id, fallback)
            return fallback
        # 规则法也抽不出（语料太短 / 没有 jieba）——标记为**不可用**，
        # 落盘是为了不重复烧钱，但调用方必须据此关闭「原文进提示词」这条路。
        table["judge_failed"] = True
        _log(
            "专名表构建后仍为空（判定失败或候选全被判为泛称）——"
            "样例脱敏将关闭，参考原文不会进入提示词"
        )
    save_table(novel_id, table)
    _log(
        "专名表就绪：" + "、".join(
            f"{k} {len(table.get(k) or [])}" for k in PLACEHOLDER_PREFIX
        )
    )
    return table
