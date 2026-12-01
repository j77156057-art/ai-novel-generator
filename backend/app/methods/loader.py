"""题材方法包（Method Pack）：把「这类题材怎么写」从代码里搬出来，变成数据文件。

## 为什么要有这一层

每遇到一个新题材（无限流、规则怪谈、克苏鲁、种田…）就往代码里加分支、加表，
是不可持续的：**题材是开放集合，代码是封闭的**。这里把题材知识写成 markdown，
由本模块按「时刻」加载——新增题材 = 加一个 md 文件 + 一行 manifest，零迁移。

## 时刻（moment）

固定五个，与写作流程对齐，不随题材变化：

- `concept`：构思剧情圣经 / 大纲之前
- `outline`：排章纲 / 细纲
- `draft`：写正文
- `review`：审稿
- `revise`：大修

题材包只声明「哪个时刻读哪几节」，加载器不认题材。

## 多包合并

一个题材可能同时命中多个包（规则怪谈 = 规则怪谈包 + 无限流包）。加载时按得分
顺序合并全部命中包，**只按小节名去重**：两个包都有「写正文纪律」时，只取得分
更高那个包的版本；小节名不同就都保留。

为什么按小节名而不是按「能力」去重：能力归类会把不同内容误判成同一件事。
实测「副本四步」与「通路与死路」同属节奏类，但前者讲副本怎么铺、后者讲通路
怎么设，删掉任何一个都是信息损失。同名小节才是真正重复的（同一件事写两遍）。

## 兜底

没有任何包命中时用 `generic.md`（`fallback: true`），通用写法照样注入。
兜底包**不参与** `match_packs`（`match` 为空、无 `families`），所以
「未知题材命中零个包」这个语义不变，`_wants_dungeons` 之类的判据也不受影响。

## 纪律

- **纯读**：不写库、不调模型、不依赖 FastAPI。
- **失败即空**：manifest 缺失、文件缺失、解析失败一律返回空串，绝不阻断生成。
- **有预算**：单次加载有字符上限，超出按小节截断并注明，不切半节。
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: 固定时刻。顺序即写作流程顺序，不随题材变化。
MOMENTS: tuple[str, ...] = ("concept", "outline", "draft", "review", "revise")

#: 时刻的中文名（提示块标题用）。
MOMENT_LABELS: dict[str, str] = {
    "concept": "构思",
    "outline": "排纲",
    "draft": "写正文",
    "review": "审稿",
    "revise": "大修",
}

#: 单次加载的默认字符上限。超出按小节截断。
DEFAULT_BUDGET_CHARS = 6000

#: 只靠题材族命中（没有关键词命中）时的基础分。低于阈值不采用，
#: 避免「游戏」题材误命中无限流包。
_FAMILY_BASE_SCORE = 1

#: 采用一个包所需的最低分。
_MIN_SCORE = 2

_PACK_DIR = Path(__file__).resolve().parent / "packs"
_MANIFEST_FILE = _PACK_DIR / "_manifest.json"


@lru_cache(maxsize=1)
def _manifest() -> dict[str, Any]:
    """读 manifest；任何异常都返回空结构（不阻断生成）。"""
    try:
        raw = _MANIFEST_FILE.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("manifest 顶层必须是对象")
        return data
    except Exception:  # noqa: BLE001 —— 方法包是增强，读不到就当没有
        logger.warning("题材方法包 manifest 读取失败：本次不注入方法包", exc_info=True)
        return {"packs": [], "budget_chars": DEFAULT_BUDGET_CHARS}


@lru_cache(maxsize=32)
def _pack_sections(filename: str) -> dict[str, str]:
    """把一个 md 文件按 `## 标题` 切成 {标题: 正文}；读不到返回空 dict。"""
    try:
        text = (_PACK_DIR / filename).read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        logger.warning("题材方法包文件读取失败：%s", filename, exc_info=True)
        return {}
    sections: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(buf).strip()
            current = line[3:].strip()
            buf = []
        elif current is not None:
            buf.append(line)
    if current is not None:
        sections[current] = "\n".join(buf).strip()
    return sections


def _packs() -> list[dict[str, Any]]:
    packs = _manifest().get("packs")
    return [p for p in packs if isinstance(p, dict)] if isinstance(packs, list) else []


def _score(pack: dict[str, Any], genre_text: str, family: str | None) -> int:
    """题材文本命中关键词按词长计分；题材族命中只给基础分。

    关键词命中给 2 分起步（两字词如「悬疑」「副本」也算有效命中），
    每多一个字再加 1 分——长词更具体，应压过短词。
    """
    score = 0
    for keyword in pack.get("match") or []:
        word = str(keyword or "")
        if word and word in genre_text:
            score += 2 + max(0, len(word) - 2)
    if family and family in (pack.get("families") or []):
        score += _FAMILY_BASE_SCORE
    return score


def match_packs(genre: str | None, family: str | None = None,
                extra_packs: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """按得分从高到低返回命中的题材包（只返回达到阈值的）。

    `extra_packs` 是运行时新增的自定义包（DB 里的 `GenreMethodPack`），
    与内置包同构、一起参与打分；不传时行为与旧版完全一致。
    """
    text = str(genre or "")
    scored: list[tuple[int, dict[str, Any]]] = []
    for pack in list(_packs()) + list(extra_packs or []):
        score = _score(pack, text, family)
        if score >= _MIN_SCORE:
            scored.append((score, pack))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [pack for _, pack in scored]


def _fallback_pack() -> dict[str, Any] | None:
    """兜底包（manifest 里 `fallback: true` 的那个）：未知题材时注入通用写法。

    兜底包 `match` 为空、没有 `families`，所以永远进不了 `match_packs`——
    「未知题材命中零个包」这个语义不变，只是加载时多一层兜底。
    """
    for pack in _packs():
        if pack.get("fallback"):
            return pack
    return None


def _assemble(packs: list[dict[str, Any]], moment: str, budget: int) -> str:
    """按得分顺序合并多个包；同名小节只取第一个包的版本。

    去重口径：**按小节名**，不按能力归类。同名小节才是真正重复的（同一件事
    写两遍）；不同名的小节即使主题相近也都要保留——「副本四步」讲副本怎么铺、
    「通路与死路」讲通路怎么设，删掉任何一个都是信息损失。

    包内不去重：一个包声明的小节本就互不重复，只跟**之前包**已占用的小节名比。
    """
    blocks: list[str] = []
    used = 0
    claimed: set[str] = set()
    truncated = False
    for pack in packs:
        wanted = (pack.get("moments") or {}).get(moment) or []
        if not wanted:
            continue
        sections = pack.get("sections")
        if not isinstance(sections, dict):
            sections = _pack_sections(str(pack.get("file") or ""))
        if not sections:
            continue
        taken_before = set(claimed)
        title = str(pack.get("title") or pack.get("id") or "题材方法")
        header = f"【{title}·{MOMENT_LABELS.get(moment, moment)}方法】"
        lines: list[str] = []
        block_used = len(header)
        for name in wanted:
            key = str(name)
            body = sections.get(key)
            if not body:
                continue
            if key in taken_before:
                continue
            chunk = f"◆ {key}\n{body}"
            # 预算含标题行与块间换行，保证拼出来的整段不超上限。
            if used + block_used + len(chunk) + 1 > budget:
                truncated = True
                break
            lines.append(chunk)
            block_used += len(chunk) + 1
            claimed.add(key)
        if lines:
            blocks.append("\n".join([header] + lines))
            used += block_used + 1
        if truncated:
            break
    if not blocks:
        # 连第一节都放不下：宁可没有，也不给残缺方法（与旧版一致）。
        return ""
    if truncated:
        blocks.append("（方法包超出本次预算，其余小节已省略。）")
    return "\n".join(blocks)


def explain_merge(
    genre: str | None,
    moment: str,
    *,
    family: str | None = None,
    budget: int | None = None,
    extra_packs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """解释「这一刻到底用了哪些包、哪些小节被谁盖掉了」。

    ## 为什么需要

    `_assemble` 按小节名去重，同名小节只取得分更高那个包的版本。这个规则
    本身是对的，但**用户看不到**：两个包都写了「写正文纪律」时，低分那个
    被静默丢弃，作者会以为自己的包没生效。这里把同一份判定过程复述一遍，
    只读、不改任何行为。

    返回：
      - `packs`：参与合并的包（按得分顺序），含 `used` / `dropped` 小节名
      - `conflicts`：`{小节名: [被丢弃的包标题, ...]}`——同名小节被谁盖掉
      - `truncated`：是否因预算截断
      - `fallback`：是否走了兜底包
    """
    limit = int(budget or _manifest().get("budget_chars") or DEFAULT_BUDGET_CHARS)
    matched = match_packs(genre, family, extra_packs=extra_packs)
    fallback = False
    if not matched:
        if not str(genre or "").strip():
            return {"packs": [], "conflicts": {}, "truncated": False,
                    "fallback": False, "budget": limit}
        fb = _fallback_pack()
        matched = [fb] if fb else []
        fallback = bool(fb)

    used = 0
    claimed: set[str] = set()
    truncated = False
    packs_out: list[dict[str, Any]] = []
    conflicts: dict[str, list[str]] = {}
    for pack in matched:
        wanted = (pack.get("moments") or {}).get(moment) or []
        sections = pack.get("sections")
        if not isinstance(sections, dict):
            sections = _pack_sections(str(pack.get("file") or ""))
        title = str(pack.get("title") or pack.get("id") or "题材方法")
        entry = {
            "id": str(pack.get("id") or ""),
            "title": title,
            "custom": bool(pack.get("custom")),
            "used": [],
            "dropped": [],
        }
        if not wanted or not sections:
            packs_out.append(entry)
            continue
        header = f"【{title}·{MOMENT_LABELS.get(moment, moment)}方法】"
        block_used = len(header)
        for name in wanted:
            key = str(name)
            body = sections.get(key)
            if not body:
                continue
            if key in claimed:
                entry["dropped"].append(key)
                conflicts.setdefault(key, []).append(title)
                continue
            chunk = f"◆ {key}\n{body}"
            if used + block_used + len(chunk) + 1 > limit:
                truncated = True
                break
            entry["used"].append(key)
            block_used += len(chunk) + 1
            claimed.add(key)
        if entry["used"]:
            used += block_used + 1
        packs_out.append(entry)
        if truncated:
            break
    return {
        "packs": packs_out,
        "conflicts": conflicts,
        "truncated": truncated,
        "fallback": fallback,
        "budget": limit,
    }


def load_method_pack(
    genre: str | None,
    moment: str,
    *,
    family: str | None = None,
    budget: int | None = None,
    extra_packs: list[dict[str, Any]] | None = None,
) -> str:
    """加载该题材在该时刻该读的方法文本；没有可用内容返回空串。

    `family` 由调用方从 `wizard_story.family_of_genre` 取（可选）：
    它只作为弱信号，关键词命中才是主判据。

    `extra_packs` 是运行时新增的自定义包（DB），与内置包一起参与匹配与合并。

    命中多个包时全部合并（按能力去重）；一个都没命中时用兜底包。
    **空题材不兜底**——「没填题材」不等于「题材未知」，不该凭空塞通用写法。
    """
    if moment not in MOMENTS:
        return ""
    limit = int(budget or _manifest().get("budget_chars") or DEFAULT_BUDGET_CHARS)
    packs = match_packs(genre, family, extra_packs=extra_packs)
    if not packs:
        if not str(genre or "").strip():
            return ""
        fallback = _fallback_pack()
        packs = [fallback] if fallback else []
    if not packs:
        return ""
    return _assemble(packs, moment, limit)


def available_packs(extra_packs: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """列出全部题材包（诊断 / 前端展示用）。兜底包也列出，带 `fallback` 标记。"""
    return [
        {
            "id": str(pack.get("id") or ""),
            "title": str(pack.get("title") or ""),
            "match": list(pack.get("match") or []),
            "families": list(pack.get("families") or []),
            "moments": sorted((pack.get("moments") or {}).keys()),
            "fallback": bool(pack.get("fallback")),
            "custom": bool(pack.get("custom")),
        }
        for pack in list(_packs()) + list(extra_packs or [])
    ]


__all__ = [
    "MOMENTS",
    "MOMENT_LABELS",
    "DEFAULT_BUDGET_CHARS",
    "available_packs",
    "explain_merge",
    "load_method_pack",
    "match_packs",
]
