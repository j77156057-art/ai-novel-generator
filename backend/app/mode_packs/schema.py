# -*- coding: utf-8 -*-
"""ModePack v2 协议：可生成的数值模拟模式包。

一个 pack 只描述「有什么数值、如何变化、何时结束、给写作模型看什么」；
所有裁决由通用 `numeric_sim` 运行时完成，写作模型不参与算账。

v2 在 v1 基础上增加（均可选、默认安全）：
- `permissions`：包能力声明；`custom_panels` / `rule_hooks` 需显式授权，
  `scripts` / `network` / `filesystem` 当前运行时一律拒绝（必须 false）；
- `panels`：声明式自定义面板（卡片/条），只绑定属性 id、不执行代码；
- `hooks`：局部规则钩子（`after_action` 时按 DSL 条件追加确定性效果），不是任意脚本。
旧 `mode-pack.v1` 包在读取/导入/校验时由 migrations.py 迁移为 v2。
"""
from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "mode-pack.v2"
#: 当前运行时支持的旧版本（只读迁移；新写出的包一律为 SCHEMA_VERSION）。
LEGACY_SCHEMA_VERSIONS: tuple[str, ...] = ("mode-pack.v1",)
ENGINE_MODE = "numeric_sim"

#: 属性 / 动作 / 结局等内部标识：小写蛇形，供公式引用。
ID_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"
#: 模式包 id：小写短横线（文件名 + URL 安全）。
PACK_ID_PATTERN = r"^[a-z][a-z0-9-]{1,47}$"
ACCENT_PATTERN = r"^#[0-9a-fA-F]{6}$"
HEX_COLOR = re.compile(ACCENT_PATTERN)

#: 运行时注入的变量名，属性/派生 id 不得占用。
RESERVED_VARS: frozenset[str] = frozenset({"turn", "turns_left"})
#: 公式里可用的标识符（属性/派生）之外的函数与常量名。
FORMULA_FUNCTIONS: frozenset[str] = frozenset({
    "min", "max", "abs", "round", "floor", "ceil", "clamp", "if", "iif",
})
FORMULA_CONSTANTS: frozenset[str] = frozenset({"true", "false"})
RESERVED_NAMES: frozenset[str] = (
    RESERVED_VARS | FORMULA_FUNCTIONS | FORMULA_CONSTANTS
)


def _finite(value: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} 必须是数字")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{what} 必须是有限数字")
    return number


class _PackModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AttrGroup(_PackModel):
    id: str = Field(pattern=ID_PATTERN, max_length=32)
    label: str = Field(min_length=1, max_length=16)
    description: str = Field(default="", max_length=120)


class AttributeDef(_PackModel):
    """基础属性（真值账本里的一个数值槽）。"""

    id: str = Field(pattern=ID_PATTERN, max_length=32)
    label: str = Field(min_length=1, max_length=20)
    group: str = Field(pattern=ID_PATTERN, max_length=32)
    initial: float
    min: float = 0
    max: float | None = None
    display: Literal["number", "bar", "badge"] = "number"
    unit: str = Field(default="", max_length=10)
    labels: dict[str, str] = Field(default_factory=dict)
    description: str = Field(default="", max_length=160)

    @field_validator("initial", "min", "max")
    @classmethod
    def _check_number(cls, value, info):
        if value is None:
            return value
        return _finite(value, str(info.field_name))

    @model_validator(mode="after")
    def _check_bounds(self):
        if self.max is not None:
            if self.max <= self.min:
                raise ValueError("max 必须大于 min")
            if not (self.min <= self.initial <= self.max):
                raise ValueError(
                    f"initial={self.initial} 必须在 [{self.min}, {self.max}] 内"
                )
        elif self.initial < self.min:
            raise ValueError(f"initial={self.initial} 不能小于 min={self.min}")
        if self.display == "badge":
            for key in self.labels:
                if not str(key).lstrip("-").isdigit():
                    raise ValueError("labels 的键必须是整数字符串")
        return self


class DerivedDef(_PackModel):
    """派生属性：每次读取时由基础属性实时计算，不可被动作直接改写。"""

    id: str = Field(pattern=ID_PATTERN, max_length=32)
    label: str = Field(min_length=1, max_length=20)
    group: str = Field(pattern=ID_PATTERN, max_length=32)
    formula: str = Field(min_length=1, max_length=500)
    min: float | None = None
    max: float | None = None
    display: Literal["number", "bar", "badge"] = "number"
    unit: str = Field(default="", max_length=10)
    labels: dict[str, str] = Field(default_factory=dict)
    description: str = Field(default="", max_length=160)

    @field_validator("min", "max")
    @classmethod
    def _check_number(cls, value, info):
        if value is None:
            return None
        return _finite(value, str(info.field_name))

    @model_validator(mode="after")
    def _check_bounds(self):
        if self.min is not None and self.max is not None and self.max <= self.min:
            raise ValueError("max 必须大于 min")
        return self


class TurnDef(_PackModel):
    label: str = Field(default="回合", min_length=1, max_length=12)
    max_turns: int = Field(ge=3, le=200)
    description: str = Field(default="", max_length=200)


class RequirementDef(_PackModel):
    when: str = Field(min_length=1, max_length=500)
    message: str = Field(min_length=1, max_length=160)


class EffectDef(_PackModel):
    target: str = Field(pattern=ID_PATTERN, max_length=32)
    add: str | None = Field(default=None, max_length=500)
    set: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _must_have_one(self):
        if (self.add is None) == (self.set is None):
            raise ValueError("每条效果必须且只能填写 add 或 set 之一")
        return self


class OutcomeDef(_PackModel):
    id: str = Field(pattern=ID_PATTERN, max_length=32)
    label: str = Field(min_length=1, max_length=40)
    weight: str = Field(default="1", min_length=1, max_length=500)
    effects: list[EffectDef] = Field(default_factory=list)
    flavor: str = Field(default="", max_length=240)


class ActionDef(_PackModel):
    id: str = Field(pattern=ID_PATTERN, max_length=32)
    label: str = Field(min_length=1, max_length=20)
    description: str = Field(default="", max_length=240)
    icon: str = Field(default="✦", min_length=1, max_length=4)
    category: str = Field(default="行动", min_length=1, max_length=12)
    requirements: list[RequirementDef] = Field(default_factory=list)
    effects: list[EffectDef] = Field(default_factory=list)
    outcomes: list[OutcomeDef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _not_noop(self):
        if not self.effects and not any(o.effects for o in self.outcomes):
            raise ValueError("动作至少要有一条自身效果，或有至少一个带效果的结果分支")
        return self


class EndingDef(_PackModel):
    id: str = Field(pattern=ID_PATTERN, max_length=32)
    title: str = Field(min_length=1, max_length=40)
    summary: str = Field(min_length=1, max_length=300)
    when: str = Field(min_length=1, max_length=500)
    tone: Literal["good", "bad", "neutral"] = "neutral"


class WriterProjection(_PackModel):
    """给写作模型的投影口径：只暴露这些重点状态与最近事件。"""

    focus: list[str] = Field(min_length=1, max_length=12)
    max_events: int = Field(default=4, ge=0, le=8)
    instruction: str = Field(default="", max_length=500)
    summary: str = Field(default="", max_length=200)

    @field_validator("focus")
    @classmethod
    def _non_empty_focus(cls, value: list[str]) -> list[str]:
        if any(not isinstance(item, str) or not item.strip() for item in value):
            raise ValueError("focus 里不能有空项")
        return value


class AutoplayDef(_PackModel):
    """自动模拟使用的优先行动顺序（可空；仅影响试玩/体检，不参与真实玩家操作）。"""

    priority: list[str] = Field(default_factory=list, max_length=12)
    note: str = Field(default="", max_length=160)


class ModePackPermissions(_PackModel):
    """包权限声明：默认全部关闭；高风险能力当前不可授予。"""

    custom_panels: bool = False
    rule_hooks: bool = False
    scripts: bool = False
    network: bool = False
    filesystem: bool = False

    @field_validator("scripts", "network", "filesystem")
    @classmethod
    def _deny_unsupported(cls, value: bool, info):
        if value:
            raise ValueError(
                f"当前运行时不允许授予 {info.field_name} 权限（必须保持 false；"
                "模式包只做声明式数值与文本，不执行脚本、不访问网络或文件）"
            )
        return False

    def granted(self) -> list[str]:
        return [
            name for name in ("custom_panels", "rule_hooks") if getattr(self, name)
        ]


class PanelDef(_PackModel):
    """声明式自定义面板：只是选一组属性 id + 版式，不执行任何表达式/脚本。"""

    id: str = Field(pattern=ID_PATTERN, max_length=32)
    title: str = Field(min_length=1, max_length=24)
    subtitle: str = Field(default="", max_length=80)
    style: Literal["cards", "bars"] = "cards"
    metrics: list[str] = Field(min_length=1, max_length=8)
    footnote: str = Field(default="", max_length=120)

    @field_validator("metrics")
    @classmethod
    def _non_empty_metrics(cls, value: list[str]) -> list[str]:
        if any(not isinstance(item, str) or not item.strip() for item in value):
            raise ValueError("metrics 里不能有空项")
        return value


class HookDef(_PackModel):
    """局部规则钩子：动作/结果结算后按 DSL 条件追加受限效果（不是任意脚本）。

    当前只支持 `on="after_action"`：每次成功行动在效果与结果分支后、结局判定前，
    按声明顺序逐条求值 `when`；为真则依次应用 `effects`（同样只能改基础属性、clamp）。
    """

    id: str = Field(pattern=ID_PATTERN, max_length=32)
    label: str = Field(min_length=1, max_length=20)
    on: Literal["after_action"] = "after_action"
    when: str = Field(min_length=1, max_length=500)
    effects: list[EffectDef] = Field(min_length=1, max_length=4)
    message: str = Field(default="", max_length=160)


class ModePack(_PackModel):
    schema_version: Literal["mode-pack.v2"] = SCHEMA_VERSION
    id: str = Field(pattern=PACK_ID_PATTERN, max_length=48)
    name: str = Field(min_length=2, max_length=48)
    description: str = Field(min_length=4, max_length=500)
    glyph: str = Field(default="✦", min_length=1, max_length=4)
    accent: str = Field(default="#166953", pattern=ACCENT_PATTERN)
    mode: Literal["numeric_sim"] = ENGINE_MODE
    groups: list[AttrGroup] = Field(min_length=1, max_length=8)
    attributes: list[AttributeDef] = Field(min_length=2, max_length=60)
    derived: list[DerivedDef] = Field(default_factory=list, max_length=20)
    actions: list[ActionDef] = Field(min_length=1, max_length=12)
    turn: TurnDef
    endings: list[EndingDef] = Field(min_length=1, max_length=12)
    writer_projection: WriterProjection
    autoplay: AutoplayDef | None = None
    permissions: ModePackPermissions = Field(default_factory=ModePackPermissions)
    panels: list[PanelDef] = Field(default_factory=list, max_length=4)
    hooks: list[HookDef] = Field(default_factory=list, max_length=8)

    @property
    def attr_by_id(self) -> dict[str, AttributeDef]:
        return {item.id: item for item in self.attributes}

    @property
    def derived_by_id(self) -> dict[str, DerivedDef]:
        return {item.id: item for item in self.derived}


#: 给作者/模型看的协议摘要（不包含具体题材）。
PROTOCOL_SUMMARY = """\
ModePack v2（mode = numeric_sim）是纯 JSON 的数值模拟规则包。字段（未注明「可选」的必填）：
- schema_version: 固定 "mode-pack.v2"；id: 小写短横线 2-48 字符；name/description/glyph/accent(#RRGGBB)/mode:"numeric_sim"
- groups: [{id,label,description}]，1-8 个；属性按组显示
- attributes: 2-60 个基础数值，[{id(小写蛇形),label,group,initial,min,max(可 null),display:"number|bar|badge",unit,labels(可空),description}]
  * id 不能是 turn / turns_left / min / max 等保留字；基础属性是账本真值，动作只能改这些。
- derived: 0-20 个派生属性，[{id,label,group,formula,min,max(可空),display,unit,labels,description}]
  * formula 只能引用基础属性和排在它之前的派生属性；不能引用 turn / turns_left。派生不可被动作直接修改。
- actions: 1-12 个动作，[{id,label,description,icon,category,requirements:[{when,message}],effects:[{target,add?|set?}],outcomes:[{id,label,weight,effects:[...],flavor}]}]
  * requirements 是表达式数组，全部为真才可执行；message 是给玩家的可读未满足原因。
  * effects 按顺序执行；每项 target 是基础属性 id，填 add（加表达式结果）或 set（设为表达式结果）二者之一。
  * outcomes 可空；非空时按 weight 表达式加权随机选一个执行（weight 必须可为非负）；未选中分支不生效。
  * 动作绑定效果与分支效果至少有一个存在。
- turn: {label:"回合|年|月|时段…",max_turns:3-200,description}；每执行一个动作推进一次；执行后先判结局，再判断是否到达 max_turns。
- endings: 1-12 个，[{id,title,summary,when,tone:"good|bad|neutral"}]；按顺序判断，after action 第一个为真的结局生效。
  若所有结局都未命中且已到 max_turns，运行时会落到通用收束「历劫期满」。
- writer_projection: {focus:[属性或派生 id 1-12 个],max_events:0-8,instruction,summary}；只把 focus 里的当前值、最近事件和指令投影给写作模型。
  focus 不能引用未知 id。
- autoplay（可选）: {priority:[动作 id...],note}；只用于自动模拟时按可用性顺序选取首选动作，让「自动玩家」能走通设计者预期的养成路线；不改变真实玩家操作。
- permissions（可选，默认全 false）: {custom_panels,rule_hooks,scripts,network,filesystem}
  * 只有 custom_panels=true 才能声明 panels；只有 rule_hooks=true 才能声明 hooks。
  * scripts/network/filesystem 当前运行时一律不支持，必须为 false（填 true 会被拒绝）；不要声称模式包能运行任意脚本或访问外部资源。
- panels（可选，0-4 个；需要 permissions.custom_panels=true）: [{id,title,subtitle,style:"cards"|"bars",metrics:[属性或派生 id 1-8 个],footnote}]
  * 声明式展示面板：只从属性/派生里选指标、用 cards 或 bars 呈现，不写 HTML/脚本/模板；界面会真实渲染这些值。
- hooks（可选，0-8 个；需要 permissions.rule_hooks=true）: [{id,label,on:"after_action",when:公式,effects:[{target,add?|set?}],message}]
  * 局部规则钩子（不是任意脚本）：每次行动的动作效果与结果分支结算后、结局判定前，按声明顺序算 when；为真则依次应用 effects（只能改基础属性并 clamp），message 会写进事件文本与写作投影。
  * 钩子只执行一次，不会递归/循环；effects 至少 1 条、最多 4 条；effects 的公式可引用基础属性、派生属性、turn、turns_left。
- 公式 DSL：支持 + - * / %、比较、and/or/not、括号、三元 a if c else b；函数 min/max/abs/round/floor/ceil/clamp(x,lo,hi)/if(cond,a,b)；
  变量为属性/派生 id，以及 turn（当前第几回合，从 1 起）、turns_left（距限额剩余回合）。不允许字符串、下标、属性访问或调用其他函数。
- 安全与确定性：动作结果由引擎用种子随机数裁决；写作模型只做叙事，不自行计算数值。
- 额外字段一律不允许（extra=forbid）。
"""

__all__ = [
    "SCHEMA_VERSION", "LEGACY_SCHEMA_VERSIONS", "ENGINE_MODE", "ID_PATTERN", "PACK_ID_PATTERN",
    "ACCENT_PATTERN", "HEX_COLOR", "RESERVED_VARS", "FORMULA_FUNCTIONS",
    "FORMULA_CONSTANTS", "RESERVED_NAMES", "AttrGroup", "AttributeDef",
    "DerivedDef", "TurnDef", "RequirementDef", "EffectDef", "OutcomeDef",
    "ActionDef", "EndingDef", "WriterProjection", "AutoplayDef",
    "ModePackPermissions", "PanelDef", "HookDef", "ModePack", "PROTOCOL_SUMMARY",
]
