# -*- coding: utf-8 -*-
"""本场质感卡（upgrade3）：把当前生效总纲里「本章到期」的弧光检查点、伏笔阶段
与公开世界物件，折成一张**只约束写法、不改变事件与知情边界**的短卡。

纯函数、零 DB、零 LLM：不读库、不调模型，只消费调用方传入的 plan / 公开
world_state / 可选 prior_texts。缺数据就跳过、不编造人名/物件/答案。

## 数据纪律

- 只取本章 due 的 `characters[].arc_checkpoints`（`chapter == 当前章`）：
  `pressure` / `choice` / `cost` / `belief_before` / `belief_after`；
- 只取与本章有关的 `threads`（已埋设且未回收，或本章 plant/echo/resolve）：
  plant 只露 `clue`，echo 用 `escalation` / `interpretation_shift` / `cost`，
  **`answer` 只在当前章严格晚于 resolve（已经揭底）后才进 brief**；
  回收章（`chapter == resolve`）及之前绝不把答案塞进提示；
- 只取 `timeline` 中 `chapter == 当前章` 的事件；
- `world_state` 只读 `objects.item` / `objects.resource` 中未 `depleted` 的
  公开**名称**；`character` / `ledger` / `secret` 等任何其它键一律不读；
- 可停留实物候选 = 公开物件名 + 本章相关伏笔的 `motif` / `clue` / `evidence`
  字符串；`prior_texts` 只用于把先前已出现过的物件排在前面（接得上），不解析
  正文含义、不生成新事实。

`render_texture_block(brief)` 输出短而可执行的温暖中文块；没有可用数据时返回
空串（调用方据此保持提示词逐字节不变）。
"""
from __future__ import annotations

from typing import Any

#: 质感卡标题（带知情边界声明；只约束写法，不改事件）。
TEXTURE_TITLE = "【本场质感卡｜只约束写法，不改变事件与知情边界】"

#: 单字段展示上限（避免一个长 plan 字段撑爆 900 字预算）。
_FIELD_CAPS: dict[str, int] = {
    "name": 16,
    "pressure": 36,
    "choice": 36,
    "cost": 32,
    "belief_before": 30,
    "belief_after": 30,
    "clue": 26,
    "escalation": 32,
    "interpretation_shift": 28,
    "answer": 32,
    "event": 46,
    "time": 18,
}


def _clean(value: Any, limit: int = 120) -> str:
    """把任意值收成单行短文本；非字符串/空白 → ""（不 stringify 容器）。"""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    if limit > 0 and len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + "…"
    return text


def _as_int(value: Any) -> int | None:
    """只认真正的整数（排除 bool / 小数 / 任意字符串）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _dicts(value: Any) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _norm_plan(plan: Any) -> dict | None:
    """计划可能是落库 dict 或 pydantic 模型；其它形状一律当无数据。"""
    if plan is None:
        return None
    if isinstance(plan, dict):
        return plan
    dump = getattr(plan, "model_dump", None)
    if callable(dump):
        try:
            dumped = dump()
        except Exception:  # noqa: BLE001 —— 坏对象当无数据，不猜
            return None
        return dumped if isinstance(dumped, dict) else None
    return None


def _arcs(plan: dict, chapter: int | None,
          character_names: list[str] | None) -> list[dict]:
    """本章到期的弧光检查点（只取 chapter == 当前章；不取未来/过期）。"""
    if chapter is None:
        return []
    wanted: set[str] | None = None
    if character_names is not None:
        wanted = {_clean(name, 40) for name in character_names if _clean(name, 40)}
        if not wanted:
            return []
    out: list[dict] = []
    seen: set[tuple] = set()
    for character in _dicts(plan.get("characters")):
        name = _clean(character.get("name"), _FIELD_CAPS["name"])
        if not name or (wanted is not None and name not in wanted):
            continue
        for point in _dicts(character.get("arc_checkpoints")):
            if _as_int(point.get("chapter")) != chapter:
                continue
            row = {
                "character": name,
                "chapter": chapter,
                "pressure": _clean(point.get("pressure"), _FIELD_CAPS["pressure"]),
                "choice": _clean(point.get("choice"), _FIELD_CAPS["choice"]),
                "cost": _clean(point.get("cost"), _FIELD_CAPS["cost"]),
                "belief_before": _clean(
                    point.get("belief_before"), _FIELD_CAPS["belief_before"]),
                "belief_after": _clean(
                    point.get("belief_after"), _FIELD_CAPS["belief_after"]),
            }
            if not any(row[key] for key in (
                    "pressure", "choice", "cost", "belief_before", "belief_after")):
                continue
            key = (row["character"], row["pressure"], row["choice"], row["cost"])
            if key in seen:
                continue
            seen.add(key)
            out.append(row)
    return out


def _thread_evidence_strings(value: Any) -> list[str]:
    """motif / clue / evidence 都能是 str 或 list[str]；只收字符串。"""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    return []


def _threads(plan: dict, chapter: int | None) -> tuple[list[dict], list[str]]:
    """当前章相关伏笔的公开阶段信息 + 可停留实物候选。

    Returns:
        `(rows, materials)`；`rows` 中 `answer` 仅在该伏笔**已在更早章节
        回收**（`chapter > resolve`）时出现，回收章及之前绝无答案。
    """
    if chapter is None:
        return [], []
    rows: list[dict] = []
    materials: list[str] = []
    for thread in _dicts(plan.get("threads")):
        plant = _as_int(thread.get("plant"))
        resolve = _as_int(thread.get("resolve"))
        echo_points = _dicts(thread.get("echo_points"))
        echo_chapters = [
            _as_int(point.get("chapter")) for point in echo_points
            if _as_int(point.get("chapter")) is not None
        ]
        legacy_echo = _as_int(thread.get("echo"))
        if not echo_chapters and legacy_echo is not None:
            echo_chapters = [legacy_echo]
        if plant is None and resolve is None and not echo_chapters:
            continue
        # 尚未埋设的伏笔整条不出现（未来线索/答案都不进 hint）。
        if plant is not None and chapter < plant:
            continue
        # 本章之后才首次回响/回收的伏笔仍可在本章以「已埋设」出现（只给 clue）。
        if plant is None and chapter not in echo_chapters and resolve != chapter:
            continue

        due_echo = [point for point, point_chapter in zip(echo_points, [
            _as_int(point.get("chapter")) for point in echo_points
        ]) if point_chapter == chapter]
        # 兼容旧版只有 echo 章号、没有 echo_points 的 Thread。
        if not due_echo and not echo_points and legacy_echo == chapter:
            due_echo = [{
                "escalation": thread.get("escalation"),
                "interpretation_shift": thread.get("interpretation_shift"),
                "cost": thread.get("cost"),
            }]

        clue = _clean(thread.get("clue"), _FIELD_CAPS["clue"])
        evidence = [
            _clean(item, 24) for item in _thread_evidence_strings(thread.get("evidence"))
            if _clean(item, 24)
        ]
        motifs = [
            _clean(item, 24) for item in _thread_evidence_strings(thread.get("motif"))
            if _clean(item, 24)
        ]
        materials.extend(evidence)
        materials.extend(motifs)
        if clue:
            materials.append(clue)

        if chapter > (resolve if resolve is not None else 10 ** 9):
            # 已在更早章节回收 → 答案已是公开事实；只在 brief 里留作余味。
            rows.append({
                "stage": "resolved",
                "question": _clean(thread.get("question"), 40),
                "clue": clue,
                "escalation": _clean(thread.get("escalation"), _FIELD_CAPS["escalation"]),
                "interpretation_shift": "",
                "cost": "",
                "answer": _clean(thread.get("answer"), _FIELD_CAPS["answer"]),
            })
            continue

        if due_echo:
            first = due_echo[0]
            rows.append({
                "stage": "echo",
                "question": _clean(thread.get("question"), 40),
                "clue": clue,
                "escalation": _clean(
                    first.get("escalation") or thread.get("escalation"),
                    _FIELD_CAPS["escalation"]),
                "interpretation_shift": _clean(
                    first.get("interpretation_shift"),
                    _FIELD_CAPS["interpretation_shift"]),
                "cost": _clean(first.get("cost"), _FIELD_CAPS["cost"]),
                "answer": "",
            })
            continue

        if resolve is not None and chapter == resolve:
            # 回收章：答案由正文自己写出来，不放进写作提示。
            rows.append({
                "stage": "resolve",
                "question": _clean(thread.get("question"), 40),
                "clue": clue,
                "escalation": _clean(thread.get("escalation"), _FIELD_CAPS["escalation"]),
                "interpretation_shift": "",
                "cost": "",
                "answer": "",
            })
            continue

        rows.append({
            "stage": "plant" if plant == chapter else "active",
            "question": _clean(thread.get("question"), 40),
            "clue": clue,
            "escalation": "",
            "interpretation_shift": "",
            "cost": "",
            "answer": "",
        })
    return rows, materials


def _timeline(plan: dict, chapter: int | None) -> list[dict]:
    """只取本章时间线事件（event 为主，time 作可选锚点）。"""
    if chapter is None:
        return []
    out: list[dict] = []
    for event in _dicts(plan.get("timeline")):
        if _as_int(event.get("chapter")) != chapter:
            continue
        row = {
            "chapter": chapter,
            "time": _clean(event.get("time"), _FIELD_CAPS["time"]),
            "event": _clean(event.get("event"), _FIELD_CAPS["event"]),
        }
        if row["event"] or row["time"]:
            out.append(row)
    return out


def _public_objects(world_state: Any) -> list[str]:
    """world_state 的公开物件名：只读 item/resource 未 depleted 的名称。

    不读 character（人物不是物件）、不读 after/reason（数值与原因可能含私密
    信息）、不读 ledger/secret/hook 等任何其它键。
    """
    if not isinstance(world_state, dict):
        return []
    objects = world_state.get("objects")
    if not isinstance(objects, dict):
        return []
    names: list[str] = []
    for kind in ("item", "resource"):
        bucket = objects.get(kind)
        if not isinstance(bucket, dict):
            continue
        for raw_name in bucket:
            name = _clean(raw_name, 24)
            entry = bucket.get(raw_name)
            if not name:
                continue
            if isinstance(entry, dict) and entry.get("depleted"):
                continue
            names.append(name)
    return _dedupe(names)


def build_texture_brief(
    plan: dict | None,
    chapter: int | None,
    *,
    world_state: dict | None = None,
    character_names: list[str] | None = None,
    prior_texts: list[str] | None = None,
) -> dict:
    """从真实总纲 + 公开世界状态抽本场质感素材（纯函数、确定性）。

    Args:
        plan: 当前生效总纲的 `plan` dict（`row.payload["plan"]`）；None/非 dict → 空。
        chapter: 当前写作章号；None 时只保留世界物件，不猜章节点。
        world_state: 已公开投影的世界状态（`objects.item/resource` 未 depleted 名）。
        character_names: 可选出场角色名白名单（为空则不限，仍只取 plan 里真实名字）。
        prior_texts: 可选前文正文（只用于把已出现过的物件排在前面）。

    Returns:
        `{chapter, arcs, threads, timeline, objects, prior_objects, materials,
        has_data}`。数据为空时各列表为空、`has_data=False`；渲染层返回 ""。
    """
    normalized = _norm_plan(plan)
    brief: dict = {
        "chapter": chapter if _as_int(chapter) is not None else None,
        "arcs": [],
        "threads": [],
        "timeline": [],
        "objects": [],
        "prior_objects": [],
        "materials": [],
        "has_data": False,
    }
    if normalized is None:
        # 没有总纲就不出卡（即使 world_state 有物件）：质感卡只服务有计划的本章。
        return brief

    ch = _as_int(chapter)
    arcs = _arcs(normalized, ch, character_names)
    threads, thread_materials = _threads(normalized, ch)
    timeline = _timeline(normalized, ch)
    objects = _public_objects(world_state)
    prior_blob = "\n".join(
        item for item in (prior_texts or []) if isinstance(item, str)
    )
    prior_objects = [name for name in objects if prior_blob and name in prior_blob]
    # 已在前文出现过的物件排前（接得上）；其余公开物件其次；伏笔相关实物最后。
    materials = _dedupe(prior_objects + objects + thread_materials)

    brief.update({
        "arcs": arcs,
        "threads": threads,
        "timeline": timeline,
        "objects": objects,
        "prior_objects": prior_objects,
        "materials": materials,
        "has_data": bool(arcs or threads or timeline or materials),
    })
    return brief


def _cut(text: str, limit: int) -> str:
    """渲染层的二次收紧（字段已在 brief 里截过一次）。"""
    return _clean(text, limit) if isinstance(text, str) else ""


def _arc_sentence(arc: dict) -> str:
    name = _cut(arc.get("character"), 16)
    before = _cut(arc.get("belief_before"), 24)
    after = _cut(arc.get("belief_after"), 24)
    pressure = _cut(arc.get("pressure"), 30)
    choice = _cut(arc.get("choice"), 30)
    if before and after:
        return f"{name}从「{before}」走到「{after}」"
    if before:
        return f"{name}此刻还带着「{before}」的判断"
    if after:
        return f"{name}这一章会走到「{after}」"
    if pressure and choice:
        return f"{name}顶着「{pressure}」，要自己选「{choice}」"
    if choice:
        return f"{name}要自己做出「{choice}」"
    if pressure:
        return f"{name}正被「{pressure}」逼着表态"
    return ""


def _subtext_sentence(arc: dict) -> str:
    name = _cut(arc.get("character"), 16)
    pressure = _cut(arc.get("pressure"), 28)
    choice = _cut(arc.get("choice"), 28)
    cost = _cut(arc.get("cost"), 26)
    if cost and pressure and choice:
        return (
            f"{name}在「{pressure}」面前，嘴上可以绕开「{choice}」，"
            f"把「{cost}」压进动作、停顿或答非所问里，别让人物把它说出来"
        )
    if pressure and choice:
        return (
            f"{name}一边应对「{pressure}」，一边避开直接说出「{choice}」；"
            "把真正的为难压进动作、停顿或一句不相干的话里"
        )
    if cost and choice:
        return (
            f"{name}为「{choice}」付了「{cost}」的代价，别让人物总结这笔账，"
            "让它在动作和沉默里露出来"
        )
    if cost:
        return (
            f"{name}心里压着「{cost}」的滋味，别直说，让它在动作、停顿或物件上露出来"
        )
    if choice:
        return f"{name}心里其实已经偏向「{choice}」，嘴上却不必承认，让答非所问替他说"
    if pressure:
        return f"{name}被「{pressure}」压着，别让人物把紧张说出口，让手头的事替他答"
    return ""


def _thread_sentence(rows: list[dict]) -> str:
    parts: list[str] = []
    for row in rows[:2]:
        stage = str(row.get("stage") or "")
        clue = _cut(row.get("clue"), 22)
        escalation = _cut(row.get("escalation"), 28)
        shift = _cut(row.get("interpretation_shift"), 24)
        cost = _cut(row.get("cost"), 22)
        answer = _cut(row.get("answer"), 26)
        if stage == "resolved":
            if answer:
                parts.append(f"已回收的余味「{answer}」只作旧事回响，不再解释一遍")
            elif clue:
                parts.append(f"已回收的「{clue}」只作旧物回响，不再解释一遍")
            continue
        if stage == "echo":
            seg = f"回响「{escalation}」" if escalation else (f"旧线索「{clue}」再露面" if clue else "")
            if shift:
                seg += f"，旧线索透出新意味「{shift}」"
            if cost:
                seg += f"，代价落在「{cost}」上"
            if seg:
                parts.append(seg)
            continue
        if stage == "resolve":
            if clue:
                parts.append(f"回收只借「{clue}」在动作里落地，答案由正文给出，不要讲成总结")
            else:
                parts.append("回收只借本章动作落地，答案由正文给出，不要讲成总结")
            continue
        if clue:
            parts.append(f"先让「{clue}」作为可见细节在场，只给画面、不解释")
    if not parts:
        return ""
    return "；".join(parts) + "。"


def render_texture_block(brief: dict | None, *, max_chars: int = 900) -> str:
    """把 brief 渲染成温暖、具体、可执行的短卡（≤ max_chars 字）。

    数据为空 / brief 非 dict / max_chars<=0 → 返回 ""（调用方据此保持提示词
    逐字节不变）。没有素材的条目整条省略，不拿泛泛口号凑数。
    """
    if not isinstance(brief, dict):
        return ""
    try:
        budget = int(max_chars)
    except (TypeError, ValueError):
        budget = 900
    if budget <= 0:
        return ""
    arcs = _dicts(brief.get("arcs"))
    threads = _dicts(brief.get("threads"))
    timeline = _dicts(brief.get("timeline"))
    materials = [
        item for item in (brief.get("materials") or [])
        if isinstance(item, str) and item.strip()
    ]
    if not (arcs or threads or timeline or materials):
        return ""

    lines: list[str] = [TEXTURE_TITLE]

    if timeline:
        first = timeline[0]
        event = _cut(first.get("event"), 42)
        time_hint = _cut(first.get("time"), 16)
        if event:
            anchor = f"{time_hint}，" if time_hint else ""
            lines.append(f"- 本章落点（照大纲写，不在卡里改事件）：{anchor}{event}。")

    if arcs:
        mood = "；".join(filter(None, (_arc_sentence(arc) for arc in arcs[:2])))
        if mood:
            lines.append(f"- 情绪走向：{mood}。只作写法的底气，别在文中总结成道理。")

    if materials:
        shown = "、".join(_cut(item, 24) for item in materials[:2] if _cut(item, 24))
        if shown:
            lines.append(
                f"- 可停留的实物或声音：{shown}。写到它时停半拍，让它在场，不必解释来历。")

    subtext = "；".join(
        item for item in (_subtext_sentence(arc) for arc in arcs[:1]) if item)
    if subtext:
        lines.append(f"- 没说出口的话：{subtext}。")

    if threads:
        thread_line = _thread_sentence(threads)
        if thread_line:
            lines.append(f"- 线索只露到这里：{thread_line}")

    lines.append(
        "- 留白：允许一处不推进剧情的闲笔或停顿（手上的活、一个声响、门外一瞬），"
        "它只添质感，不负责交代信息，也别每段都放。")
    lines.append(
        "- 结尾落点：优先停在动作、具体物件、感官或一句对白上；"
        "可以有一处不解释的意象收束，不点明含义，不写总结判断。")
    lines.append(
        "- 用法：以上只约束写法，不增删事件、不越过人物已知与读者已知的边界；"
        "不合本场就少用，别堆形容词、别造金句。")

    out: list[str] = []
    used = 0
    for index, line in enumerate(lines):
        piece = line if index == 0 else "\n" + line
        if used + len(piece) > budget:
            if not out:
                return line[:budget].rstrip()
            break
        out.append(line)
        used += len(piece)
    return "\n".join(out).rstrip()
