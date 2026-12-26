# -*- coding: utf-8 -*-
"""跑团（tabletop）检定规则集：纯函数，零 LLM、零 DB、零 IO。

## 为什么单独一个模块

`theatre.advance()` 原来的检定是一句硬编码：

    public["check"] = dict(roll=roll, difficulty=12, success=roll >= 12)

角色卡上写的「体魄 12」「潜行 3」对裁决毫无影响，规则卡（`StoryCard(kind="rule")`）
也读不到。这里把「属性修正 / 技能修正 / 难度来源 / 成长」拆成可单测的纯函数。

## 三条硬约束（ARCH §3.8.1）

1. **骰子仍在 `theatre.advance()` 里掷，恰好一次**（`secrets.randbelow(20) + 1`）。
   本模块**只接收 `roll`**，绝不自己掷骰——`tests/test_theatre.py:421` 断言
   `roll.assert_called_once_with(20)`。
2. **`public["check"]` 的三字段形状不变**（`roll` / `difficulty` / `success`），
   `writer_snapshot` 的校验（`theatre.py:223-231`）不受影响。
3. **默认值必须让既有测试绿**：无规则配置 → `difficulty=12`、修正 0 →
   `roll=12` 时 `total=12 >= 12` → `success=True`。

## 公式（ARCH §3.8.3）

| 项 | 规则 |
| --- | --- |
| 属性修正 | `clamp((value - 10) // 2, -5, +5)`；缺属性 → `value=10` → 0 |
| 技能修正 | `clamp(rank, 0, 5)`；缺技能 → 0 |
| `total` | `roll + attr_mod + skill_mod` |
| `success` | `total >= difficulty` |
| `difficulty` | `declared_dc` → `rules.dc_table[skill]` → `rules.default_dc`，钳制到 `[1, 100]` |
| 成长 | `success=True` 且 `skill` 非空 → `skills[skill] = min(rank + 1, 5)` |
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace

DEFAULT_DC = 12
DEFAULT_ATTRIBUTE_VALUE = 10
DEFAULT_ATTRIBUTES = ("体魄", "心智", "社交")
MAX_SKILL_RANK = 5
MODIFIER_FLOOR = -5
MODIFIER_CEIL = 5
DC_FLOOR = 1
DC_CEIL = 100

#: 规则卡 `fields` 里可能出现的键（中英文都认，卡是人手写的）。
_DC_KEYS = ("dc", "DC", "难度", "dc_table")
_ATTR_KEYS = ("属性", "attributes", "attrs")
_SKILL_KEYS = ("技能", "skill", "skills")
_DEFAULT_DC_KEYS = ("default_dc", "默认难度", "基础难度")

_PAIR_SPLIT = re.compile(r"[,，;；\n]+")
_KV_SPLIT = re.compile(r"[:：=]")


@dataclass(frozen=True)
class Rules:
    """一套检定规则（来自规则卡或内置缺省）。"""

    attributes: tuple[str, ...] = DEFAULT_ATTRIBUTES
    dc_table: dict[str, int] = field(default_factory=dict)
    default_dc: int = DEFAULT_DC
    source: str = "default"
    #: 没有显式指定技能时用哪个技能（规则卡 `技能` 字段）。
    default_skill: str = ""
    #: 规则卡声明/`dc_table` 里出现的全部技能（保序去重；给选择面板与校验用）。
    skills: tuple[str, ...] = ()


@dataclass(frozen=True)
class ActorState:
    """一个角色的可检定状态。"""

    name: str
    attributes: dict[str, int] = field(default_factory=dict)
    skills: dict[str, int] = field(default_factory=dict)
    attributes_missing: bool = False


@dataclass(frozen=True)
class CheckResult:
    """一次检定的结论。`roll` / `difficulty` / `success` 是落库的三字段。"""

    roll: int
    difficulty: int
    success: bool
    modifier: int
    attribute: str | None
    skill: str | None
    breakdown: dict = field(default_factory=dict)


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def _as_int(value, default: int | None = None) -> int | None:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("+-").isdigit():
            return int(text)
    return default


def _parse_pairs(raw) -> dict[str, int]:
    """把 `"撬锁:15,说服:10"` / `{"撬锁": 15}` 解析成 `{名称: 整数}`。"""
    out: dict[str, int] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            number = _as_int(value)
            if number is not None and str(key).strip():
                out[str(key).strip()] = number
        return out
    if isinstance(raw, (list, tuple)):
        for item in raw:
            out.update(_parse_pairs(item))
        return out
    if not isinstance(raw, str):
        return out
    text = raw.strip()
    if not text:
        return out
    if text.startswith("{"):
        try:
            return _parse_pairs(json.loads(text))
        except (TypeError, ValueError):
            return out
    for chunk in _PAIR_SPLIT.split(text):
        parts = _KV_SPLIT.split(chunk.strip(), maxsplit=1)
        if len(parts) != 2:
            continue
        name, number = parts[0].strip(), _as_int(parts[1])
        if name and number is not None:
            out[name] = number
    return out


def _parse_names(raw) -> tuple[str, ...]:
    """把 `"体魄,心智,社交"` / `["体魄"]` 解析成名称元组。"""
    if isinstance(raw, (list, tuple)):
        names = [str(item).strip() for item in raw if str(item).strip()]
        return tuple(names)
    if isinstance(raw, str):
        names = [item.strip() for item in _PAIR_SPLIT.split(raw) if item.strip()]
        return tuple(names)
    return ()


def _first_field(fields: dict, keys: tuple[str, ...]):
    for key in keys:
        if key in fields and str(fields[key]).strip():
            return fields[key]
    return None


def load_rules(engine_cards: list[dict] | None) -> Rules:
    """从 `scene["engine_cards"]` 里读规则卡（B15）。

    优先级：第一张 `kind="rule"` 且**能解析出至少一项**的卡；解析失败回落
    `Rules()` 缺省并记 `source="default"`（不静默当成「没规则」）。
    """
    for card in engine_cards or []:
        if not isinstance(card, dict) or str(card.get("kind") or "") != "rule":
            continue
        fields = card.get("fields") if isinstance(card.get("fields"), dict) else {}
        if not fields:
            continue
        dc_table = _parse_pairs(_first_field(fields, _DC_KEYS))
        attributes = _parse_names(_first_field(fields, _ATTR_KEYS))
        skill_names = _parse_names(_first_field(fields, _SKILL_KEYS))
        default_dc = _as_int(_first_field(fields, _DEFAULT_DC_KEYS))
        if not dc_table and not attributes and not skill_names and default_dc is None:
            continue
        # 收齐规则卡声明的技能：`技能`/`skill`/`skills` 字段与 dc_table 的键。
        # 保持 `default_skill` 旧语义（只看第一处声明的技能字段的第一项）。
        declared: list[str] = []
        for key in _SKILL_KEYS:
            if key in fields and str(fields[key]).strip():
                for name in _parse_names(fields[key]):
                    if name not in declared:
                        declared.append(name)
        skills = tuple(dict.fromkeys([*declared, *dc_table.keys()]))
        # 规则卡只写了「技能：潜行」时，难度取 default_dc（12）。
        return Rules(
            attributes=attributes or DEFAULT_ATTRIBUTES,
            dc_table=dc_table,
            default_dc=_clamp(default_dc if default_dc is not None else DEFAULT_DC,
                              DC_FLOOR, DC_CEIL),
            source="card",
            default_skill=skill_names[0] if skill_names else "",
            skills=skills,
        )
    return Rules()


def _persisted(prior, name: str) -> dict:
    """已落库的成长（`objects["character"][name].after` 是结构化 dict 时）。"""
    if prior is None or not name:
        return {}
    objects = getattr(prior, "objects", None)
    if not isinstance(objects, dict):
        return {}
    entry = (objects.get("character") or {}).get(name)
    after = getattr(entry, "after", None)
    return after if isinstance(after, dict) else {}


def load_actor_state(
    seat: dict | None,
    cards: list[dict] | None = None,
    *,
    prior=None,
) -> ActorState:
    """读一个角色的属性与技能（B14）。

    来源优先级（ARCH §3.8.4）：
      1. 已落库的成长（`prior` 的 `objects["character"][name].after`）；
      2. `seat["profile"]` 里键为 `体魄` / `心智` / `社交` 的整数值；
      3. `seat["profile"]["attributes"]` 形如 `"体魄:12,心智:9"` 的字符串；
      4. `cards`（`StoryCard(kind="character").fields`，`roster()` 已合并进 profile）；
      5. 缺失 → `DEFAULT_ATTRIBUTE_VALUE` + `attributes_missing=True`。

    技能与属性同源：已落库成长优先；其次 `profile`/角色卡的 `技能`、`skills`
    字段；都没有则该技能按 0 级起算。规则卡不是角色卡，不拿它的技能配置当
    角色初始熟练（避免把 `dc_table` 的难度值误读成等级）。

    Args:
        seat: `scene["cast"]` 里的一项。
        cards: 角色卡字段（可选，profile 已含时是冗余兜底）。
        prior: 上一回合的世界状态（读成长写回）。
    """
    data = seat if isinstance(seat, dict) else {}
    name = str(data.get("name") or "").strip()
    profile = data.get("profile") if isinstance(data.get("profile"), dict) else {}

    attributes: dict[str, int] = {}
    skills: dict[str, int] = {}

    persisted = _persisted(prior, name)
    if isinstance(persisted.get("attributes"), dict):
        attributes.update(_parse_pairs(persisted["attributes"]))
    if isinstance(persisted.get("skills"), dict):
        skills.update(_parse_pairs(persisted["skills"]))

    def read_initial_skills(fields: dict) -> None:
        for key in ("技能", "skills", "skill"):
            for skill_name, rank in _parse_pairs(fields.get(key)).items():
                # persisted 已经是权威成长；初始值只补缺，不覆盖。
                skills.setdefault(skill_name, rank)

    read_initial_skills(profile)

    # 2) profile 直读（键就是属性名）
    for key in DEFAULT_ATTRIBUTES:
        number = _as_int(profile.get(key))
        if number is not None:
            attributes.setdefault(key, number)
    # 3) profile["attributes"] 字符串 / 字典
    attributes.update({
        key: value for key, value in _parse_pairs(profile.get("attributes")).items()
        if key not in attributes
    })
    # 4) 角色卡字段兜底
    for card in cards or []:
        if not isinstance(card, dict):
            continue
        # `_tabletop_check` 传进来的是 scene.engine_cards（规则/道具/势力卡），
        # 其中规则卡的 `skills` 可能是 DC 表；只把角色卡/无 kind 的字段当初始值。
        if str(card.get("kind") or "") not in ("", "character"):
            continue
        fields = card.get("fields") if isinstance(card, dict) else None
        if not isinstance(fields, dict):
            continue
        read_initial_skills(fields)
        for key in DEFAULT_ATTRIBUTES:
            number = _as_int(fields.get(key))
            if number is not None:
                attributes.setdefault(key, number)
        for key, value in _parse_pairs(fields.get("attributes")).items():
            attributes.setdefault(key, value)

    return ActorState(
        name=name,
        attributes=attributes,
        skills=skills,
        attributes_missing=not attributes,
    )


@dataclass(frozen=True)
class _DcParts:
    """难度与修正的**唯一**计算结果（`resolve_check` 与 `preview_check` 共用）。"""

    difficulty: int
    modifier: int
    attribute: str | None
    skill: str | None
    dc_source: str
    attr_mod: int
    skill_mod: int


def _attribute_modifier(value: int) -> int:
    """属性值 → 修正（唯一公式；`_dc_and_modifier` 与 `check_options` 共用）。"""
    return _clamp((int(value) - DEFAULT_ATTRIBUTE_VALUE) // 2,
                  MODIFIER_FLOOR, MODIFIER_CEIL)


def _skill_modifier(rank) -> int:
    """技能等级 → 修正（唯一公式；`_dc_and_modifier` 与 `check_options` 共用）。"""
    parsed = _as_int(rank, 0)
    return _clamp(parsed or 0, 0, MAX_SKILL_RANK)


def _legal_skill_names(table: Rules, state: ActorState) -> tuple[str, ...]:
    """合法技能集合：规则声明 ∪ 角色已学 ∪ 默认技能（保序去重）。"""
    names: list[str] = []
    candidates = [*table.skills, *state.skills.keys()]
    if table.default_skill:
        candidates.append(table.default_skill)
    for name in candidates:
        if isinstance(name, str) and name and name not in names:
            names.append(name)
    return tuple(names)


def validate_check_choice(
    *,
    rules: Rules | None,
    actor_state: ActorState | None,
    attribute: str | None,
    skill: str | None,
) -> None:
    """校验显式选择的属性/技能；非法就抛 `ValueError`（路由负责转 422）。

    `None` 表示由 `_dc_and_modifier` 取默认；显式空串、未知名称都不合法。
    绝不静默回落到默认属性/技能，否则未知技能会绕过规则卡的 `dc_table` 难度。
    """
    table = rules if isinstance(rules, Rules) else Rules()
    state = actor_state if isinstance(actor_state, ActorState) else ActorState(
        name="", attributes={}, skills={}, attributes_missing=True)
    if attribute is not None:
        chosen = attribute.strip() if isinstance(attribute, str) else str(attribute).strip()
        if chosen not in table.attributes:
            raise ValueError(f"属性「{attribute}」不在本场规则允许的属性中")
    if skill is not None:
        chosen = skill.strip() if isinstance(skill, str) else str(skill).strip()
        if chosen not in _legal_skill_names(table, state):
            raise ValueError(f"技能「{skill}」不在本场规则、角色技能或默认技能中")


def check_options(
    *,
    actor: str | None = None,
    actor_state: ActorState | None = None,
    rules: Rules | None = None,
    dc_offset: int = 0,
) -> dict:
    """只读的检定选择面板数据（不掷骰、不写库）。

    与 `resolve_check` / `preview_check` 共用 `_dc_and_modifier` 的同一套
    属性/技能公式；`difficulty` 已叠加会话难度档偏移，避免前端再算一遍。
    """
    table = rules if isinstance(rules, Rules) else Rules()
    state = actor_state if isinstance(actor_state, ActorState) else ActorState(
        name=str(actor or ""), attributes={}, skills={}, attributes_missing=True)
    offset = int(dc_offset or 0)

    attributes = []
    for name in table.attributes:
        parsed = _as_int(state.attributes.get(name))
        missing = parsed is None
        value = DEFAULT_ATTRIBUTE_VALUE if missing else parsed
        attributes.append({
            "name": name,
            "value": value,
            "modifier": _attribute_modifier(value),
            "missing": missing,
        })

    skills = []
    for name in _legal_skill_names(table, state):
        raw_rank = _as_int(state.skills.get(name), 0) or 0
        rank = int(raw_rank)
        base_dc = _as_int(table.dc_table.get(name))
        if base_dc is None:
            base_dc = table.default_dc
        difficulty = _clamp(int(base_dc) + offset, DC_FLOOR, DC_CEIL)
        skills.append({
            "name": name,
            "rank": rank,
            "modifier": _skill_modifier(rank),
            "difficulty": difficulty,
        })

    return {
        "actor": str(actor if actor is not None else state.name or ""),
        "rules_source": table.source,
        "default_attribute": table.attributes[0] if table.attributes else None,
        "default_skill": table.default_skill or "",
        "difficulty_offset": offset,
        "attributes": attributes,
        "skills": skills,
    }


def _dc_and_modifier(*, actor: str | None = None,
                     actor_state: ActorState | None = None,
                     rules: Rules | None = None,
                     attribute: str | None = None,
                     skill: str | None = None,
                     declared_dc: int | None = None) -> _DcParts:
    """难度与修正的推导（**唯一一份**）。`resolve_check` / `preview_check` 都调它。"""
    table = rules if isinstance(rules, Rules) else Rules()
    state = actor_state if isinstance(actor_state, ActorState) else ActorState(
        name=str(actor or ""), attributes={}, skills={}, attributes_missing=True)

    attr_name = attribute or (table.attributes[0] if table.attributes else None)
    value = DEFAULT_ATTRIBUTE_VALUE
    if attr_name:
        parsed = _as_int(state.attributes.get(attr_name))
        # ⚠️ 不能用 `or` 兜底：属性值 0 是合法整数，`0 or 10` 会把它悄悄改成 10。
        value = DEFAULT_ATTRIBUTE_VALUE if parsed is None else parsed
    attr_mod = _attribute_modifier(value)

    skill_name = skill or (table.default_skill or None)
    rank = _as_int(state.skills.get(skill_name), 0) if skill_name else 0
    skill_mod = _skill_modifier(rank)

    if declared_dc is not None:
        difficulty, dc_source = int(declared_dc), "declared"
    elif skill_name and skill_name in table.dc_table:
        difficulty, dc_source = int(table.dc_table[skill_name]), "dc_table"
    else:
        difficulty, dc_source = int(table.default_dc), "default"
    difficulty = _clamp(difficulty, DC_FLOOR, DC_CEIL)

    return _DcParts(
        difficulty=difficulty,
        modifier=attr_mod + skill_mod,
        attribute=attr_name,
        skill=skill_name,
        dc_source=dc_source,
        attr_mod=attr_mod,
        skill_mod=skill_mod,
    )


def resolve_check(
    *,
    roll: int,
    actor: str | None = None,
    actor_state: ActorState | None = None,
    rules: Rules | None = None,
    attribute: str | None = None,
    skill: str | None = None,
    declared_dc: int | None = None,
    dc_offset: int | None = None,
) -> CheckResult:
    """按 `roll + 属性修正 + 技能修正 >= 难度` 裁决。

    `roll` 由调用方（`theatre.advance()`）掷出并传入——本函数**不掷骰**。
    `dc_offset`（upgrade2 / U-C / UC8）：会话级难度档的 DC 偏移；
    `None` / `0` → 与改造前**逐字节相同**（Z12）。
    """
    if not isinstance(roll, int) or not 1 <= roll <= 20:
        raise ValueError(f"roll 必须在 1..20（收到 {roll!r}）")
    table = rules if isinstance(rules, Rules) else Rules()
    parts = _dc_and_modifier(
        actor=actor, actor_state=actor_state, rules=rules,
        attribute=attribute, skill=skill, declared_dc=declared_dc,
    )
    difficulty = _clamp(parts.difficulty + int(dc_offset or 0), DC_FLOOR, DC_CEIL)

    total = roll + parts.modifier
    return CheckResult(
        roll=roll,
        difficulty=difficulty,
        success=total >= difficulty,
        modifier=parts.modifier,
        attribute=parts.attribute,
        skill=parts.skill,
        breakdown={
            "attr_mod": parts.attr_mod,
            "skill_mod": parts.skill_mod,
            "total": total,
            "dc_source": parts.dc_source,
            "rules_source": table.source,
        },
    )


def preview_check(
    *,
    actor: str | None = None,
    actor_state: ActorState | None = None,
    rules: Rules | None = None,
    attribute: str | None = None,
    skill: str | None = None,
    declared_dc: int | None = None,
    dc_offset: int | None = None,
) -> dict:
    """不掷骰的成功概率预告（风险标签；upgrade2 / U-C / UC7）。

    复用 `_dc_and_modifier` 的**同一份数学**（不复制第二套）。

    Returns:
        `{"difficulty", "modifier", "need", "probability", "risk"}`；
        `need = difficulty - modifier`（需要掷出 ≥ need），
        `probability = clamp(21 - need, 0, 20) / 20`，
        `>= 0.75 → low`，`>= 0.45 → mid`，否则 `high`。
    """
    parts = _dc_and_modifier(
        actor=actor, actor_state=actor_state, rules=rules,
        attribute=attribute, skill=skill, declared_dc=declared_dc,
    )
    difficulty = _clamp(parts.difficulty + int(dc_offset or 0), DC_FLOOR, DC_CEIL)
    need = difficulty - parts.modifier
    probability = max(0, min(20, 21 - need)) / 20.0
    if probability >= 0.75:
        risk = "low"
    elif probability >= 0.45:
        risk = "mid"
    else:
        risk = "high"
    return {
        "difficulty": difficulty,
        "modifier": parts.modifier,
        "need": need,
        "probability": round(probability, 4),
        "risk": risk,
    }


#: 会话级难度档 → DC 偏移（upgrade2 / U-C / UC8）。
DIFFICULTY_OFFSETS: dict[str, int] = {
    "default": 0,
    "light": -2,
    "hard": 3,
    "brutal": 5,
}


def difficulty_offset(level: str | None) -> int:
    """难度档 → DC 偏移；未知档按 `default`（0 偏移）处理。"""
    return DIFFICULTY_OFFSETS.get(str(level or "default"), 0)


def apply_growth(
    actor_state: ActorState,
    result: CheckResult,
    rules: Rules | None = None,
) -> ActorState:
    """成功且有技能 → 该技能 +1（封顶 `MAX_SKILL_RANK`）。

    返回**新的** `ActorState`；调用方比对 `skills` 判断有没有真的成长。
    """
    if not isinstance(actor_state, ActorState) or not isinstance(result, CheckResult):
        return actor_state
    if not result.success or not result.skill:
        return actor_state
    rank = _as_int(actor_state.skills.get(result.skill), 0) or 0
    if rank >= MAX_SKILL_RANK:
        return actor_state
    skills = dict(actor_state.skills)
    skills[result.skill] = rank + 1
    return replace(actor_state, skills=skills)


def growth_change(
    actor_state: ActorState,
    result: CheckResult,
    *,
    turn_id: int,
) -> dict | None:
    """把成长包成一条 **engine origin** 的世界状态变更（R9：模型不能改余额）。

    `after` 是结构化 dict（`attributes` / `skills`），`play_world` 只对
    `origin="engine"` 放行 dict 形态的 `after`。

    返回 `None` 的条件是「**这一轮没有成长**」：检定失败、或没有技能。
    技能已封顶（`MAX_SKILL_RANK`）时本函数仍会返回补丁（`skills` 与入参相同）——
    是否真的写回由调用方比对 `grown.skills != state.skills` 决定
    （`theatre._tabletop_check` 就是这么守的）。
    """
    if not isinstance(actor_state, ActorState) or not isinstance(result, CheckResult):
        return None
    if not result.skill or not result.success:
        return None
    return {
        "kind": "character",
        "target": actor_state.name,
        "before": "",
        "after": {
            "name": actor_state.name,
            "attributes": dict(actor_state.attributes),
            "skills": dict(actor_state.skills),
        },
        "reason": f"检定成长：{result.skill} +1",
        "origin": "engine",
        "origin_ref": f"check:{int(turn_id)}",
    }
