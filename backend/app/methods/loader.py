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


def match_packs(genre: str | None, family: str | None = None) -> list[dict[str, Any]]:
    """按得分从高到低返回命中的题材包（只返回达到阈值的）。"""
    text = str(genre or "")
    scored: list[tuple[int, dict[str, Any]]] = []
    for pack in _packs():
        score = _score(pack, text, family)
        if score >= _MIN_SCORE:
            scored.append((score, pack))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [pack for _, pack in scored]


def _render_sections(pack: dict[str, Any], moment: str, budget: int) -> str:
    """按 manifest 声明的小节顺序拼文本；超出预算按小节截断。"""
    wanted = (pack.get("moments") or {}).get(moment) or []
    if not wanted:
        return ""
    sections = _pack_sections(str(pack.get("file") or ""))
    if not sections:
        return ""
    title = str(pack.get("title") or pack.get("id") or "题材方法")
    lines: list[str] = [f"【{title}·{MOMENT_LABELS.get(moment, moment)}方法】"]
    used = len(lines[0])
    truncated = False
    for name in wanted:
        body = sections.get(str(name))
        if not body:
            continue
        chunk = f"◆ {name}\n{body}"
        if used + len(chunk) + 1 > budget:
            truncated = True
            break
        lines.append(chunk)
        used += len(chunk) + 1
    if len(lines) == 1:
        return ""
    if truncated:
        lines.append("（方法包超出本次预算，其余小节已省略。）")
    return "\n".join(lines)


def load_method_pack(
    genre: str | None,
    moment: str,
    *,
    family: str | None = None,
    budget: int | None = None,
) -> str:
    """加载该题材在该时刻该读的方法文本；没有命中返回空串。

    `family` 由调用方从 `wizard_story.family_of_genre` 取（可选）：
    它只作为弱信号，关键词命中才是主判据。
    """
    if moment not in MOMENTS:
        return ""
    packs = match_packs(genre, family)
    if not packs:
        return ""
    limit = int(budget or _manifest().get("budget_chars") or DEFAULT_BUDGET_CHARS)
    return _render_sections(packs[0], moment, limit)


def available_packs() -> list[dict[str, Any]]:
    """列出全部题材包（诊断 / 前端展示用）。"""
    return [
        {
            "id": str(pack.get("id") or ""),
            "title": str(pack.get("title") or ""),
            "match": list(pack.get("match") or []),
            "families": list(pack.get("families") or []),
            "moments": sorted((pack.get("moments") or {}).keys()),
        }
        for pack in _packs()
    ]


__all__ = [
    "MOMENTS",
    "MOMENT_LABELS",
    "DEFAULT_BUDGET_CHARS",
    "available_packs",
    "load_method_pack",
    "match_packs",
]
