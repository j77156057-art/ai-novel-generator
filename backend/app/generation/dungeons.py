"""副本单元（L4）：无限流 / 规则怪谈的结构骨架，存在 `plot_bible["dungeons"]`。

## 为什么是数组而不是新表

副本是**作者意图**，和角色、伏笔一样属于剧情圣经；它不需要独立生命周期、
不需要跨项目复用、不需要按副本查询。放进已有的 `plot_bible` JSON 列即可，
零迁移、零新表——这正是「不要每次都加表」的落地方式。

## 一个副本长什么样

```json
{
  "seq": 1,
  "title": "夜班车库",
  "background": "这个地方原来做什么、为什么变成现在这样",
  "entry": "玩家怎么进来、进来时知道多少",
  "rules": ["零点后只留在有光区域", "无牌车到杆前不抬杆、不对视"],
  "routes": "哪条路能走通、哪条是陷阱",
  "settle": "什么算通关、什么算失败",
  "cost": "通关后哪些东西会带到下一个副本",
  "chapter_from": 1,
  "chapter_to": 6
}
```

## 纪律

- **纯读**：本模块只做归一化与渲染，不写库。
- **宽容**：字段缺失、类型不对一律跳过该条，不抛异常——脏数据不能拖垮生成。
- **有预算**：渲染有字符上限，超出按副本整条省略并注明，不切半条。
"""

from __future__ import annotations

from typing import Any

#: 一个副本的字段（顺序即渲染顺序）。
FIELDS: tuple[tuple[str, str], ...] = (
    ("title", "名称"),
    ("background", "背景"),
    ("entry", "准入"),
    ("rules", "规则"),
    ("routes", "通路与死路"),
    ("settle", "结算"),
    ("cost", "代价继承"),
)

#: 渲染上限：超出按副本整条省略。
MAX_BLOCK_CHARS = 3000

#: 单个字段的字符上限（防止一条规则写成一整章）。
MAX_FIELD_CHARS = 400


def _text(value: Any, limit: int = MAX_FIELD_CHARS) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        parts = [str(v).strip() for v in value if str(v).strip()]
        text = "；".join(parts)
    elif isinstance(value, dict):
        return ""
    else:
        text = str(value).strip()
    text = text.replace("\r\n", "\n").replace("\n", " ")
    return text if len(text) <= limit else text[:limit] + "…"


def normalize(raw: Any) -> list[dict[str, Any]]:
    """把 `plot_bible["dungeons"]` 归一成 list[dict]；脏数据跳过，不抛异常。"""
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            continue
        entry: dict[str, Any] = {}
        for key, _label in FIELDS:
            value = _text(item.get(key))
            if value:
                entry[key] = value
        if not entry:
            continue
        seq = item.get("seq")
        entry["seq"] = seq if isinstance(seq, int) and seq > 0 else index
        for key in ("chapter_from", "chapter_to"):
            value = item.get(key)
            if isinstance(value, int) and value > 0:
                entry[key] = value
        out.append(entry)
    out.sort(key=lambda d: d["seq"])
    return out


def dungeons_of(plot_bible: dict | None) -> list[dict[str, Any]]:
    """从剧情圣经取副本列表（兼容 `dungeons` 与 `副本` 两个键）。"""
    if not isinstance(plot_bible, dict):
        return []
    return normalize(plot_bible.get("dungeons") or plot_bible.get("副本"))


def render_block(plot_bible: dict | None, *, chapter: int | None = None) -> str:
    """渲染副本块；没有副本时返回空串。

    `chapter` 给了就只渲染覆盖本章的副本（避免把全书副本表都塞进提示词）。
    """
    items = dungeons_of(plot_bible)
    if not items:
        return ""
    if chapter is not None:
        covering = [
            d for d in items
            if (d.get("chapter_from") or 0) <= chapter
            and (chapter <= (d.get("chapter_to") or 10**6))
        ]
        if covering:
            items = covering
    lines: list[str] = []
    used = 0
    truncated = False
    for item in items:
        head = f"◆ 副本 {item['seq']}：{item.get('title') or '未命名'}"
        body: list[str] = [head]
        for key, label in FIELDS:
            if key == "title":
                continue
            value = item.get(key)
            if value:
                body.append(f"  - {label}：{value}")
        span = ""
        if item.get("chapter_from") or item.get("chapter_to"):
            span = f"  - 章节：第{item.get('chapter_from') or '?'}–{item.get('chapter_to') or '?'}章"
            body.append(span)
        chunk = "\n".join(body)
        if used + len(chunk) + 1 > MAX_BLOCK_CHARS:
            truncated = True
            break
        lines.append(chunk)
        used += len(chunk) + 1
    if not lines:
        return ""
    if truncated:
        lines.append("（副本表超出长度上限，其余副本已省略。）")
    return "\n".join(lines)


__all__ = ["FIELDS", "MAX_BLOCK_CHARS", "dungeons_of", "normalize", "render_block"]
