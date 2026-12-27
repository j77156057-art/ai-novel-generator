# -*- coding: utf-8 -*-
"""WritingPack v1 协议：把「包 + 工坊」从文游推广到写作工作流 / 章节视图 / 设定面板。

一个写作包只声明**只读的展示与流程清单**（不写数据库、不注入提示词、不执行脚本）：
- `surface="workflow"`：写作工作流外挂清单（按步骤给出可勾选/可读的检查项）；
- `surface="chapter_view"`：章节视图的只读列配置（列只能引用受控数据源）；
- `surface="setting_panel"`：设定面板的只读分组（只引用项目现有剧情圣经 / 设定卡 / 作品信息）。

包由文件存储（`writing_pack_dir`），与 ModePack、引擎工坊、真实数据库互相独立；
未启用任何写作包时，写作工作流/章节视图/设定面板保持原样。
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "writing-pack.v1"
PACK_ID_PATTERN = r"^[a-z][a-z0-9-]{1,47}$"
ID_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"
ACCENT_PATTERN = r"^#[0-9a-fA-F]{6}$"
HEX_COLOR = re.compile(ACCENT_PATTERN)
ID_RE = re.compile(ID_PATTERN)
PACK_ID_RE = re.compile(PACK_ID_PATTERN)

SURFACES: dict[str, str] = {
    "workflow": "写作工作流",
    "chapter_view": "章节视图",
    "setting_panel": "设定面板",
}

#: 章节视图允许引用的只读数据源（不是任意表达式；未知 source 直接被协议拒绝）。
CHAPTER_SOURCES: dict[str, str] = {
    "chapter_no": "章号",
    "chapter_title": "章名",
    "chapter_outline": "章纲",
    "outline_status": "章纲状态",
    "chapter_status": "进度",
    "word_count": "正文/草稿字数",
    "draft_count": "正文/草稿段数",
    "written_flag": "已写正文",
}

#: 设定面板允许引用的只读数据源、可展示字段与版式。
SETTING_SOURCES: dict[str, str] = {
    "bible.synopsis": "故事梗概",
    "bible.characters": "人物与动机",
    "bible.relationships": "人物关系",
    "bible.foreshadowing": "伏笔 / 线索",
    "story_cards": "设定卡",
    "project.premise": "作品前提",
    "project.meta": "作品信息",
}
SETTING_SOURCE_FIELDS: dict[str, frozenset[str]] = {
    "bible.synopsis": frozenset(),
    "bible.characters": frozenset({"role", "motivation"}),
    "bible.relationships": frozenset({"a", "b", "relation"}),
    "bible.foreshadowing": frozenset(),
    "story_cards": frozenset({"kind", "title", "details", "summary"}),
    "project.premise": frozenset(),
    "project.meta": frozenset({"genre", "work_type", "target_length", "premise"}),
}
SETTING_SOURCE_DISPLAYS: dict[str, frozenset[str]] = {
    "bible.synopsis": frozenset({"list", "cards"}),
    "bible.characters": frozenset({"cards", "list", "chips"}),
    "bible.relationships": frozenset({"list", "cards"}),
    "bible.foreshadowing": frozenset({"chips", "list"}),
    "story_cards": frozenset({"cards", "list"}),
    "project.premise": frozenset({"list", "cards"}),
    "project.meta": frozenset({"list"}),
}
SETTING_FIELD_LABELS: dict[str, str] = {
    "role": "角色 / 身份",
    "motivation": "动机",
    "a": "角色 A",
    "b": "角色 B",
    "relation": "关系",
    "kind": "类型",
    "title": "标题",
    "details": "设定细节",
    "summary": "概要",
    "genre": "题材",
    "work_type": "形态",
    "target_length": "目标字数",
    "premise": "前提",
}
SETTING_FIELD_ORDER: tuple[str, ...] = (
    "role", "motivation", "a", "relation", "b", "kind", "title", "summary", "details",
    "genre", "work_type", "target_length", "premise",
)

WorkflowStepId = str
ChapterSource = Literal[
    "chapter_no", "chapter_title", "chapter_outline", "outline_status",
    "chapter_status", "word_count", "draft_count", "written_flag",
]
SettingSource = Literal[
    "bible.synopsis", "bible.characters", "bible.relationships",
    "bible.foreshadowing", "story_cards", "project.premise", "project.meta",
]
SettingDisplay = Literal["cards", "list", "chips"]
SettingField = Literal[
    "role", "motivation", "a", "b", "relation", "kind", "title", "details",
    "summary", "genre", "work_type", "target_length", "premise",
]


def _clean(text: str) -> str:
    return str(text or "").strip()


class WritingPackBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkflowStep(WritingPackBase):
    id: str = Field(pattern=ID_PATTERN)
    label: str = Field(min_length=1, max_length=24)
    description: str = Field(default="", max_length=160)
    checklist: list[str] = Field(min_length=1, max_length=8)

    @field_validator("label", "description")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return _clean(value)

    @field_validator("checklist")
    @classmethod
    def _clean_checklist(cls, value: list[str]) -> list[str]:
        items = [_clean(v) for v in value]
        for item in items:
            if not (1 <= len(item) <= 80):
                raise ValueError("检查项需为 1–80 个字符（不能为空）")
        return items


class WorkflowSection(WritingPackBase):
    subtitle: str = Field(default="", max_length=100)
    note: str = Field(default="", max_length=200)
    steps: list[WorkflowStep] = Field(min_length=1, max_length=8)

    @field_validator("subtitle", "note")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return _clean(value)

    @model_validator(mode="after")
    def _unique_ids(self) -> "WorkflowSection":
        ids = [s.id for s in self.steps]
        if len(ids) != len(set(ids)):
            raise ValueError("工作流步骤 id 不能重复")
        return self


class ChapterColumn(WritingPackBase):
    id: str = Field(pattern=ID_PATTERN)
    label: str = Field(min_length=1, max_length=16)
    source: ChapterSource
    hint: str = Field(default="", max_length=60)

    @field_validator("label", "hint")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return _clean(value)


class ChapterViewSection(WritingPackBase):
    title: str = Field(min_length=2, max_length=24)
    subtitle: str = Field(default="", max_length=100)
    columns: list[ChapterColumn] = Field(min_length=1, max_length=8)
    footnotes: list[str] = Field(default_factory=list, max_length=4)

    @field_validator("title", "subtitle")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return _clean(value)

    @field_validator("footnotes")
    @classmethod
    def _clean_footnotes(cls, value: list[str]) -> list[str]:
        items = [_clean(v) for v in value]
        for item in items:
            if not (1 <= len(item) <= 120):
                raise ValueError("脚注需为 1–120 个字符（不能为空）")
        return items

    @model_validator(mode="after")
    def _unique_columns(self) -> "ChapterViewSection":
        ids = [c.id for c in self.columns]
        sources = [c.source for c in self.columns]
        if len(ids) != len(set(ids)):
            raise ValueError("章节视图列 id 不能重复")
        if len(sources) != len(set(sources)):
            raise ValueError("章节视图不能重复引用同一数据源列")
        return self


class SettingGroup(WritingPackBase):
    id: str = Field(pattern=ID_PATTERN)
    title: str = Field(min_length=1, max_length=24)
    source: SettingSource
    display: SettingDisplay = "cards"
    fields: list[SettingField] = Field(default_factory=list, max_length=6)
    max_items: int = Field(default=6, ge=1, le=12)

    @field_validator("title")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return _clean(value)

    @model_validator(mode="after")
    def _check_source_binding(self) -> "SettingGroup":
        if self.display not in SETTING_SOURCE_DISPLAYS[self.source]:
            allowed = "、".join(sorted(SETTING_SOURCE_DISPLAYS[self.source]))
            raise ValueError(f"数据源 {self.source} 不支持版式 {self.display}（可选：{allowed}）")
        allowed_fields = SETTING_SOURCE_FIELDS[self.source]
        bad = [f for f in self.fields if f not in allowed_fields]
        if bad:
            allowed_text = "、".join(sorted(allowed_fields)) or "无（该数据源不需要 fields）"
            raise ValueError(f"数据源 {self.source} 不支持字段 {', '.join(bad)}（可选：{allowed_text}）")
        if len(self.fields) != len(set(self.fields)):
            raise ValueError("group.fields 不能重复")
        return self


class SettingPanelSection(WritingPackBase):
    title: str = Field(min_length=2, max_length=24)
    subtitle: str = Field(default="", max_length=100)
    groups: list[SettingGroup] = Field(min_length=1, max_length=6)
    footnotes: list[str] = Field(default_factory=list, max_length=4)

    @field_validator("title", "subtitle")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return _clean(value)

    @field_validator("footnotes")
    @classmethod
    def _clean_footnotes(cls, value: list[str]) -> list[str]:
        items = [_clean(v) for v in value]
        for item in items:
            if not (1 <= len(item) <= 120):
                raise ValueError("脚注需为 1–120 个字符（不能为空）")
        return items

    @model_validator(mode="after")
    def _unique_groups(self) -> "SettingPanelSection":
        ids = [g.id for g in self.groups]
        if len(ids) != len(set(ids)):
            raise ValueError("设定面板分组 id 不能重复")
        return self


class WritingPack(WritingPackBase):
    schema_version: Literal["writing-pack.v1"]
    id: str = Field(pattern=PACK_ID_PATTERN)
    name: str = Field(min_length=2, max_length=40)
    description: str = Field(min_length=4, max_length=240)
    glyph: str = Field(min_length=1, max_length=4)
    accent: str = Field(pattern=ACCENT_PATTERN)
    surface: Literal["workflow", "chapter_view", "setting_panel"]
    workflow: WorkflowSection | None = None
    chapter_view: ChapterViewSection | None = None
    setting_panel: SettingPanelSection | None = None

    @field_validator("name", "description", "glyph")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return _clean(value)

    @model_validator(mode="after")
    def _surface_section(self) -> "WritingPack":
        section_map = {
            "workflow": "workflow",
            "chapter_view": "chapter_view",
            "setting_panel": "setting_panel",
        }
        active = section_map[self.surface]
        for key in ("workflow", "chapter_view", "setting_panel"):
            value = getattr(self, key)
            if key == active and value is None:
                raise ValueError(f"surface={self.surface} 时必须提供 `{active}` 段")
            if key != active and value is not None:
                raise ValueError(f"surface={self.surface} 时不能提供无关段 `{key}`")
        return self


PROTOCOL_SUMMARY = """\
WritingPack v1（写作包协议；只读声明，不写库、不改提示词、不执行脚本）：
顶层字段：schema_version="writing-pack.v1"、id（小写短横线）、name(2-40)、description(4-240)、
glyph(1-4 字)、accent(#RRGGBB)、surface、以及且仅以及下列与 surface 对应的段：
1) surface="workflow" + workflow:
   {subtitle<=100, note<=200, steps:[1-8 项 {id(小写蛇形), label<=24, description<=160,
    checklist:[1-8 条字符串，每条 1-80 字]}]}
   用途：在写作工作流旁展示作者定制检查清单（不改变系统工序链与生成管线）。
2) surface="chapter_view" + chapter_view:
   {title(2-24), subtitle<=100, columns:[1-8 项 {id, label<=16, source, hint<=60}], footnotes<=4}
   source 只能是：chapter_no、chapter_title、chapter_outline、outline_status、chapter_status、
   word_count、draft_count、written_flag；列 id/数据源均不能重复。
   用途：只读章节视图（数据来自项目章纲、正文/草稿与字数）。
3) surface="setting_panel" + setting_panel:
   {title(2-24), subtitle<=100, groups:[1-6 项 {id, title<=24, source, display, fields[], max_items 1-12}],
    footnotes<=4}
   source 与可选字段/版式：
   - bible.synopsis（版式 list/cards，fields 必须为空）
   - bible.characters（cards/list/chips；fields 可选 role,motivation）
   - bible.relationships（list/cards；fields 可选 a,b,relation）
   - bible.foreshadowing（chips/list；fields 必须为空）
   - story_cards（cards/list；fields 可选 kind,title,details,summary）
   - project.premise（list/cards；fields 必须为空）
   - project.meta（list；fields 可选 genre,work_type,target_length,premise）
   用途：只读设定面板（数据来自项目 plot_bible / story_cards / 作品信息）。
任何字段之外的属性一律不允许；不得包含 HTML、脚本、任意公式或未知数据源。
"""


__all__ = [
    "SCHEMA_VERSION", "PACK_ID_PATTERN", "ID_PATTERN", "ACCENT_PATTERN", "ID_RE",
    "PACK_ID_RE", "SURFACES", "CHAPTER_SOURCES", "SETTING_SOURCES",
    "SETTING_SOURCE_FIELDS", "SETTING_SOURCE_DISPLAYS", "SETTING_FIELD_LABELS",
    "SETTING_FIELD_ORDER", "WorkflowStep", "WorkflowSection", "ChapterColumn",
    "ChapterViewSection", "SettingGroup", "SettingPanelSection", "WritingPack",
    "PROTOCOL_SUMMARY",
]
