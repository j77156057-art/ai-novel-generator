"""设定卡：人物 / 势力 / 场景 / 道具 / 规则 / 自定义的字段表、校验与提示词渲染。

卡片是**作者意图**，不是从正文抽取的事实（`kg_*` / `facts` 那套是已发生事实）。
所以本模块只做三件事：

1. 定义字段白名单（后端唯一权威，前端用 GET 接口拿同一份 schema 渲染表单）；
2. 校验用户提交（未知字段键直接拒绝，不静默丢弃）；
3. 把启用的卡片渲染成提示块。

**空块零影响**：项目没有任何启用卡片时 `render_block` 返回空串，
`build_user_prompt` 不会追加任何字符，与旧版提示逐字节一致。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
import re
from typing import Any, Iterable

from sqlalchemy import func

from app.models import KgEntity, StoryCard

#: 卡片类型（顺序即提示词里的分组顺序）。
#:
#: 为什么是这 6 类：生成时真正会缺的信息只有「写谁 / 谁背后的集体 / 在哪 /
#: 用什么 / 世界的运行规则」这几块，其余长尾（种族、怪物、术语…）用自定义卡兜底。
#: 关系不单独建卡（人物卡已有人际关系字段），伏笔与事件也不建卡——它们分别由
#: plot_bible.foreshadowing / KG / 时间线 / 章纲承载，再建一套会出现两处权威。
KINDS = ("character", "faction", "scene", "item", "rule", "custom")

KIND_LABELS = {
    "character": "人物卡",
    "faction": "势力卡",
    "scene": "场景卡",
    "item": "道具卡",
    "rule": "规则卡",
    "custom": "自定义卡",
}

#: 每张卡最多保留多少字（去空白后）；超出直接拒绝，不静默截断用户输入。
MAX_FIELD_CHARS = 1000

#: 卡片名称上限。与 models.StoryCard.title 的 160 留余量，按字符计。
MAX_TITLE_CHARS = 80

#: 自定义卡的字段数量与字段名长度上限（防止界面和提示词被无限撑大）。
MAX_CUSTOM_FIELDS = 20
MAX_CUSTOM_KEY_CHARS = 30

#: 整个设定卡提示块的长度上限。超出时按卡整张省略并注明，不切半张卡。
MAX_BLOCK_CHARS = 6000

#: 字段表。key 进数据库 JSON，label 进提示词与界面，hint 只给界面做占位说明。
FIELD_SCHEMA: dict[str, list[dict[str, Any]]] = {
    "character": [
        {"key": "identity", "label": "身份 / 定位",
         "hint": "职业、阶层、在故事中的位置（如「外冷内热的急诊科主治」）",
         "multiline": True, "max_chars": 600},
        {"key": "alias", "label": "别名 / 称呼",
         "hint": "别人怎么叫他，多个用顿号分隔", "multiline": False, "max_chars": 200},
        {"key": "appearance", "label": "外貌",
         "hint": "长相、穿着、标志性细节", "multiline": True, "max_chars": 600},
        {"key": "personality", "label": "性格",
         "hint": "核心性格与矛盾点，避免只写形容词堆砌", "multiline": True, "max_chars": 600},
        {"key": "motivation", "label": "动机 / 目标",
         "hint": "他想要什么、怕失去什么、为什么", "multiline": True, "max_chars": 600},
        {"key": "current_goal", "label": "眼下打算",
         "hint": "例如，赶在交班前要回寄存单", "multiline": True, "max_chars": 400},
        {"key": "known_facts", "label": "本人已知",
         "hint": "只填这个角色亲历或已经获知的事", "multiline": True, "max_chars": 600},
        {"key": "forbidden_knowledge", "label": "还不知道的事",
         "hint": "每行一件，例如「调令是姐姐送来的」。角色演出时看不到此栏。", "multiline": True, "max_chars": 400},
        {"key": "belief", "label": "个人猜测",
         "hint": "例如，她以为船已经离港。猜测可以是错的", "multiline": True, "max_chars": 400},
        {"key": "speech", "label": "说话方式",
         "hint": "口头禅、语气、称呼习惯、句长偏好", "multiline": True, "max_chars": 600},
        {"key": "sample_lines", "label": "台词示例（只参考语气）",
         "hint": "写一两句他会说的话，每行一句。示例里的事不会计作亲历。", "multiline": True, "max_chars": 400},
        {"key": "status", "label": "当前状态",
         "hint": "下一次生成开始时他处在什么状态（伤病、情绪、身份暴露程度）",
         "multiline": True, "max_chars": 600},
        {"key": "relations", "label": "人际关系",
         "hint": "与主要人物的关系及张力，一行一条", "multiline": True, "max_chars": 800},
        {"key": "taboo", "label": "禁忌 / 不会做的事",
         "hint": "用来防止模型写崩人设（如「绝不主动求人」）", "multiline": True, "max_chars": 600},
        {"key": "notes", "label": "备注",
         "hint": "其它必须记住的设定", "multiline": True, "max_chars": 800},
    ],
    "scene": [
        {"key": "scene_type", "label": "场景类型",
         "hint": "如「都市夜景」「宗门大殿」「密闭车厢」", "multiline": False, "max_chars": 200},
        {"key": "location", "label": "地点",
         "hint": "具体到可辨认的位置与周边环境", "multiline": True, "max_chars": 600},
        {"key": "time", "label": "时间",
         "hint": "故事内时间、季节、天气", "multiline": False, "max_chars": 300},
        {"key": "atmosphere", "label": "氛围",
         "hint": "读者进入这个场景时应有的情绪基调", "multiline": True, "max_chars": 600},
        {"key": "senses", "label": "感官细节",
         "hint": "声音、气味、温度、触感等可调用的具体细节", "multiline": True, "max_chars": 800},
        {"key": "characters", "label": "出场人物",
         "hint": "本场景通常会出现谁（不是强制名单，是默认阵容）",
         "multiline": True, "max_chars": 600},
        {"key": "rules", "label": "场景规则",
         "hint": "这个空间的特殊规则、禁忌、危险（如「午夜后不能开灯」）",
         "multiline": True, "max_chars": 800},
        {"key": "notes", "label": "备注",
         "hint": "其它必须记住的设定", "multiline": True, "max_chars": 800},
    ],
    "item": [
        {"key": "category", "label": "类别",
         "hint": "如「法器」「证件」「日常小物」「关键信物」", "multiline": False, "max_chars": 200},
        {"key": "appearance", "label": "外观",
         "hint": "材质、尺寸、颜色、磨损、标识", "multiline": True, "max_chars": 600},
        {"key": "origin", "label": "来源",
         "hint": "谁造的、从哪来、怎么到手", "multiline": True, "max_chars": 600},
        {"key": "owner", "label": "持有者",
         "hint": "现在在谁手上；无人持有时写清放在哪", "multiline": False, "max_chars": 300},
        {"key": "function", "label": "功能",
         "hint": "它能做什么，具体到可验证的效果", "multiline": True, "max_chars": 800},
        {"key": "limits", "label": "限制 / 代价",
         "hint": "使用条件、消耗、副作用、失效方式", "multiline": True, "max_chars": 800},
        {"key": "first_appearance", "label": "首次出现",
         "hint": "第几章 / 哪一段首次出现，便于保持连续", "multiline": False, "max_chars": 200},
        {"key": "notes", "label": "备注",
         "hint": "其它必须记住的设定", "multiline": True, "max_chars": 800},
    ],
    "faction": [
        {"key": "faction_type", "label": "类型",
         "hint": "宗门 / 公司 / 家族 / 军方 / 教团 / 帮派…", "multiline": False, "max_chars": 200},
        {"key": "scale", "label": "规模 / 实力",
         "hint": "人数、层级、在势力版图中的位置", "multiline": False, "max_chars": 300},
        {"key": "leader", "label": "首领 / 核心人物",
         "hint": "谁说了算，核心圈还有谁", "multiline": True, "max_chars": 600},
        {"key": "stance", "label": "立场 / 阵营",
         "hint": "与主角、与其它势力的敌友关系", "multiline": True, "max_chars": 600},
        {"key": "goal", "label": "目标 / 诉求",
         "hint": "这个组织现在最想得到或阻止什么", "multiline": True, "max_chars": 600},
        {"key": "resources", "label": "资源 / 底蕴",
         "hint": "钱、人、情报、技术、靠山等可调用资源", "multiline": True, "max_chars": 800},
        {"key": "style", "label": "行事风格",
         "hint": "对外处事方式与内部规矩", "multiline": True, "max_chars": 600},
        {"key": "territory", "label": "势力范围 / 据点",
         "hint": "控制哪些地方、常在哪些场景活动", "multiline": True, "max_chars": 600},
        {"key": "relations", "label": "与其他势力的关系",
         "hint": "一行一条，写明合作、敌对或表面和平", "multiline": True, "max_chars": 800},
        {"key": "weakness", "label": "弱点 / 内部矛盾",
         "hint": "可以用来制造冲突的裂缝", "multiline": True, "max_chars": 600},
        {"key": "notes", "label": "备注",
         "hint": "其它必须记住的设定", "multiline": True, "max_chars": 800},
    ],
    "rule": [
        {"key": "rule_type", "label": "类型",
         "hint": "功法 / 科技 / 异能 / 世界规则 / 禁忌", "multiline": False, "max_chars": 200},
        {"key": "origin", "label": "来源 / 体系",
         "hint": "谁定的、从哪里学来、属于哪套体系", "multiline": True, "max_chars": 600},
        {"key": "scope", "label": "生效范围 / 适用对象",
         "hint": "对谁有效、在什么条件下有效", "multiline": True, "max_chars": 600},
        {"key": "effect", "label": "效果 / 表现",
         "hint": "具体到可验证的效果，不要只写「很强」", "multiline": True, "max_chars": 800},
        {"key": "cost", "label": "代价 / 限制",
         "hint": "消耗、反噬、冷却、失效条件", "multiline": True, "max_chars": 800},
        {"key": "tiers", "label": "等级 / 阶段",
         "hint": "从低到高的阶梯，写清每级的判定标准", "multiline": True, "max_chars": 800},
        {"key": "users", "label": "已知使用者",
         "hint": "谁掌握或正在修炼；写清熟练度", "multiline": True, "max_chars": 600},
        {"key": "counters", "label": "破解 / 克制方式",
         "hint": "怎么打断、免疫或反制", "multiline": True, "max_chars": 600},
        {"key": "notes", "label": "备注",
         "hint": "其它必须记住的设定", "multiline": True, "max_chars": 800},
    ],
    # 自定义卡不走白名单：字段名由用户填写，校验只看数量与长度。
    "custom": [],
}


def _kind_order(kind: str) -> int:
    return KINDS.index(kind) if kind in KINDS else len(KINDS)


def field_schema_payload() -> list[dict[str, Any]]:
    """给前端渲染表单用的 schema（与提示词字段共用同一份常量）。

    `freeform=True` 表示该类型没有固定字段表：界面渲染「字段名 + 内容」的
    可增删行，校验走自定义分支（只限数量与长度）。
    """
    return [
        {
            "kind": kind,
            "label": KIND_LABELS[kind],
            "fields": FIELD_SCHEMA[kind],
            "freeform": kind == "custom",
        }
        for kind in KINDS
    ]


def normalize_card_input(
    kind: str, title: str, fields: dict | None
) -> tuple[str, str, dict[str, str]]:
    """校验并归一化一张卡；非法输入抛 `ValueError`（路由转 422）。

    返回 `(kind, title, fields)`，其中 `fields` 只保留白名单内的非空文本。
    """
    normalized_kind = str(kind or "").strip()
    if normalized_kind not in KINDS:
        raise ValueError(f"未知卡片类型「{kind}」，只支持：{' / '.join(KINDS)}")

    normalized_title = str(title or "").strip()
    if not normalized_title:
        raise ValueError("卡片名称不能为空")
    if len(normalized_title) > MAX_TITLE_CHARS:
        raise ValueError(f"卡片名称不能超过 {MAX_TITLE_CHARS} 字")

    source = fields if isinstance(fields, dict) else {}

    # 自定义卡：字段名由用户填写，不做白名单；空值保留，避免界面空行在一次
    # 失焦保存后消失。数量与长度仍设上限，防止提示词被无限撑大。
    if normalized_kind == "custom":
        if len(source) > MAX_CUSTOM_FIELDS:
            raise ValueError(f"自定义卡最多 {MAX_CUSTOM_FIELDS} 个字段")
        custom_cleaned: dict[str, str] = {}
        for key, raw in source.items():
            field_key = str(key).strip()
            if not field_key:
                raise ValueError("自定义字段名不能为空")
            if len(field_key) > MAX_CUSTOM_KEY_CHARS:
                raise ValueError(
                    f"自定义字段名不能超过 {MAX_CUSTOM_KEY_CHARS} 字"
                )
            if field_key in custom_cleaned:
                raise ValueError(f"自定义字段名重复：「{field_key}」")
            value = str(raw if raw is not None else "").strip()
            if len(value) > MAX_FIELD_CHARS:
                raise ValueError(
                    f"字段「{field_key}」超过 {MAX_FIELD_CHARS} 字，请精简后再保存"
                )
            custom_cleaned[field_key] = value
        return normalized_kind, normalized_title, custom_cleaned

    allowed = {spec["key"] for spec in FIELD_SCHEMA[normalized_kind]}
    cleaned: dict[str, str] = {}
    for key, raw in source.items():
        field_key = str(key)
        if field_key not in allowed:
            raise ValueError(
                f"{KIND_LABELS[normalized_kind]}没有字段「{field_key}」"
            )
        value = str(raw if raw is not None else "").strip()
        if len(value) > MAX_FIELD_CHARS:
            raise ValueError(
                f"字段「{field_key}」超过 {MAX_FIELD_CHARS} 字，请精简后再保存"
            )
        if value:
            cleaned[field_key] = value
    return normalized_kind, normalized_title, cleaned


def render_block(cards: Iterable[StoryCard], *, characters=None) -> str:
    """把启用的卡片渲染成提示块；没有任何启用卡片时返回空串。"""
    from app.generation.narrative_runtime import knowledge, public_fields

    by_name = {c["name"]: c for c in characters or [] if c.get("name")}
    picked: list[tuple[str, int, int, str, StoryCard]] = []
    for card in cards:
        kind = str(getattr(card, "kind", "") or "")
        title = str(getattr(card, "title", "") or "").strip()
        if kind not in KINDS or not title or not bool(getattr(card, "enabled", True)):
            continue
        picked.append((
            kind,
            int(getattr(card, "sort_order", 0) or 0),
            int(getattr(card, "id", 0) or 0),
            title,
            card,
        ))
    if not picked:
        return ""
    picked.sort(key=lambda item: (_kind_order(item[0]), item[1], item[2]))

    lines: list[str] = []
    used = 0
    truncated = False
    for kind in KINDS:
        group = [item for item in picked if item[0] == kind]
        if not group:
            continue
        header = f"◆ {KIND_LABELS[kind]}"
        lines.append(header)
        used += len(header) + 1
        for index, (_, _, _, title, card) in enumerate(group, 1):
            entry = [f"{index}. {title}"]
            fields = public_fields(getattr(card, "fields", None) or {})
            if not isinstance(fields, dict):
                continue
            if kind == "character" and (fields.get("known_facts") or fields.get("forbidden_knowledge")):
                # 仅投影知识字段，禁止把角色卡原始的「未知」标签覆盖到已收到消息的角色身上。
                source = by_name.get(title)
                if not source or not source.get("disclosed"):
                    source = fields
                known, unknown = knowledge(source.get("known_facts"), source.get("forbidden_knowledge"))
                fields = {**fields, "known_facts": "\n".join(known), "forbidden_knowledge": "\n".join(unknown)}
            if kind == "custom":
                # 自定义卡：字段名就是 label，按用户填写顺序输出。
                field_items = [
                    (str(key), str(value or "").strip())
                    for key, value in fields.items()
                ]
            else:
                field_items = [
                    (spec["label"], str(fields.get(spec["key"]) or "").strip())
                    for spec in FIELD_SCHEMA[kind]
                ]
            for label, value in field_items:
                if not value:
                    continue
                # 字段内换行折成空格：提示词里每张卡保持紧凑，不撑成多段。
                value = value.replace("\r\n", "\n").replace("\n", " ")
                entry.append(f"   - {label}：{value}")
            entry_text = "\n".join(entry)
            if used + len(entry_text) + 1 > MAX_BLOCK_CHARS:
                truncated = True
                break
            lines.append(entry_text)
            used += len(entry_text) + 1
        if truncated:
            break
    if truncated:
        lines.append(
            "（设定卡超出长度上限，其余卡片已省略；可精简卡片内容或关闭部分卡片后重新生成。）"
        )
    return "\n".join(lines)


def _available_cards(db, project_id, withheld):
    cards = db.query(StoryCard).filter(StoryCard.project_id == project_id).order_by(StoryCard.id)
    return [c for c in cards if c.kind != "character" or c.title.strip() not in withheld]


def _drop_duplicate_kg_items(db, project_id: int, cards: list) -> list:
    """同一物件组里，系统从 KG 导入的别名卡不再渲染（P1：一个物件只留一张卡）。

    主卡优先取标题等于组规范名的一张；没有时取组内最早的一张。只删除
    `notes` 带「来自知识图谱」的导入卡——作者手写/手改过说明的卡不删；
    数据本身不动（`resolve_item_cards` 的 `would_disable` 仅供人工确认）。
    """
    from app.kg.item_identity import group_items, normalize_item_name
    from app.models import Project

    project = db.get(Project, project_id)
    if project is None:
        return cards
    try:
        groups = group_items(db, project)
    except Exception:  # noqa: BLE001 —— 去重是增强，失败保持原卡
        return cards
    if not groups:
        return cards
    item_cards = [c for c in cards if getattr(c, "kind", "") == "item"]
    if not item_cards:
        return cards
    by_title: dict[str, list] = {}
    for card in item_cards:
        by_title.setdefault(normalize_item_name(getattr(card, "title", "")), []).append(card)
    drop_ids: set[int] = set()
    for group in groups:
        if not group.is_merged:
            continue
        members: list = []
        for name in dict.fromkeys([group.canonical_name, *group.names]):
            members.extend(by_title.get(normalize_item_name(name), []))
        if len(members) < 2:
            continue
        canonical = normalize_item_name(group.canonical_name)
        members.sort(key=lambda c: (
            0 if normalize_item_name(getattr(c, "title", "")) == canonical else 1,
            int(getattr(c, "id", 0) or 0),
        ))
        main = members[0]
        for card in members[1:]:
            notes = str((getattr(card, "fields", None) or {}).get("notes", ""))
            if notes and "来自知识图谱" in notes and card is not main:
                drop_ids.add(id(card))
    if not drop_ids:
        return cards
    return [c for c in cards if id(c) not in drop_ids]


def render_for_project(db, project_id: int, *, withheld=(), characters=None) -> str:
    """设定卡也要遵守本章未登场和暂用别名的限制；同一物件的 KG 别名卡只留主卡。"""
    cards = _drop_duplicate_kg_items(
        db, project_id, _available_cards(db, project_id, withheld))
    return render_block(cards, characters=characters)


_RUNTIME_STATE_KEYS = {
    "active", "alias", "appearance", "attributes", "category", "characters",
    "cost", "counters", "current_goal", "effect", "experience", "experience_points",
    "first_appearance", "function", "goal", "identity", "inventory", "level",
    "level_name", "limits", "location", "motivation", "owner", "personality",
    "points", "rank", "relationship", "relations", "resources", "rules", "scope",
    "skills", "speech", "state", "status", "stats", "taboo", "tier", "tiers", "time",
    "traits", "upgrades", "users", "value", "affinity", "heart", "knowledge",
    "known_facts", "forbidden_knowledge", "must_include", "must_not", "required",
    "forbidden", "strict", "hard",
}
_RUNTIME_PRIVATE_KEYS = {
    "secret", "secrets", "private", "hidden", "director_note", "主持人信息",
    "幕后计划", "私密记忆", "未选选项",
}
_RUNTIME_TRUTHY = {"1", "true", "yes", "on", "是", "启用", "强制"}


def _runtime_value(value: Any, limit: int = 260) -> str:
    from app.generation.narrative_runtime import public_fields

    value = public_fields(value)
    if isinstance(value, (list, tuple, set)):
        text = "、".join(str(item).strip() for item in value if str(item).strip())
    elif isinstance(value, dict):
        text = "；".join(
            f"{str(key)[:40]}={str(item)[:80]}"
            for key, item in list(value.items())[:12]
            if str(item or "").strip()
        )
    else:
        text = str(value or "").strip()
    return re.sub(r"\s+", " ", text)[:limit]


def _card_lines(value: Any, limit: int = 400) -> str:
    from app.generation.narrative_runtime import public_fields

    value = public_fields(value)
    lines = value if isinstance(value, list) else str(value or "").splitlines()
    return "\n".join(_runtime_value(line, limit) for line in lines if line)[:limit]


def _runtime_enabled(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in _RUNTIME_TRUTHY


def runtime_snapshot(cards: Iterable[StoryCard], *, chapter: int | None = None) -> dict[str, Any]:
    """Project enabled author cards into the writer's compact, public story state.

    The snapshot is read-only. Custom cards can carry simulator-style values such as
    level, resources, inventory, affinity, or upgrades. Secret-bearing fields are
    excluded before the state is hashed or passed to the generation pipeline.
    """
    characters: list[dict[str, Any]] = []
    entities: list[dict[str, Any]] = []
    constraints: list[dict[str, Any]] = []
    for card in cards:
        kind = str(getattr(card, "kind", "") or "")
        name = str(getattr(card, "title", "") or "").strip()
        if kind not in KINDS or not name or not bool(getattr(card, "enabled", True)):
            continue
        raw_fields = getattr(card, "fields", None)
        fields = raw_fields if isinstance(raw_fields, dict) else {}
        public_state: dict[str, str] = {}
        for key, value in fields.items():
            normalized = str(key or "").strip().lower()
            if normalized in _RUNTIME_PRIVATE_KEYS or any(
                marker in normalized for marker in ("secret", "private", "hidden", "私密", "秘密")
            ):
                continue
            if normalized in _RUNTIME_STATE_KEYS:
                text = _runtime_value(value)
                if text:
                    public_state[normalized] = text

        entity = {"id": int(getattr(card, "id", 0) or 0), "kind": kind,
                  "name": name[:80], "state": public_state}
        entities.append(entity)
        if kind == "character":
            characters.append({
                "name": name[:80],
                "identity": _runtime_value(fields.get("identity")),
                "personality": _runtime_value(fields.get("personality") or fields.get("traits")),
                "motivation": _runtime_value(fields.get("motivation"), limit=600),
                "current_goal": _runtime_value(fields.get("current_goal") or fields.get("goal"), limit=400),
                "known_facts": _card_lines(fields.get("known_facts"), 600),
                "forbidden_knowledge": _card_lines(fields.get("forbidden_knowledge")).splitlines(),
                "belief": _runtime_value(fields.get("belief"), limit=400),
                "boundary": _runtime_value(fields.get("taboo"), limit=600),
                "voice": {"style": _runtime_value(fields.get("speech"))},
                "sample_lines": _card_lines(fields.get("sample_lines")).splitlines()[:3],
                "state": {key: value for key, value in public_state.items()
                          if key in {"status", "attributes", "stats", "traits", "inventory", "resources", "level", "rank", "tier"}},
                "relationships": _runtime_value(fields.get("relations")),
            })
        explicit = {
            key: public_state[key]
            for key in ("must_not", "forbidden", "must_include", "required")
            if public_state.get(key)
        }
        if explicit:
            constraints.append({
                "id": entity["id"], "name": name[:80], "kind": kind,
                "active": _runtime_enabled(fields.get("active")),
                "strict": _runtime_enabled(fields.get("strict") or fields.get("hard")),
                **explicit,
            })

    entities = entities[:60]
    characters = characters[:24]
    constraints = constraints[:40]
    state = {"version": "story-state-v1", "chapter": chapter, "entities": entities}
    digest = hashlib.sha256(
        json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "version": state["version"],
        "chapter": chapter,
        "entities": entities,
        "characters": characters,
        "constraints": constraints,
        "content_hash": digest,
        "card_ids": [entity["id"] for entity in entities if entity["id"]],
    }


def runtime_snapshot_for_project(db, project_id: int, *, chapter: int | None = None, withheld=()) -> dict[str, Any]:
    """Load the same enabled author cards used by prompt rendering."""
    if db is None:
        return runtime_snapshot([], chapter=chapter)
    cards = _available_cards(db, project_id, withheld)
    return runtime_snapshot(cards, chapter=chapter)


# ---------------------------------------------------------------------------
# 从项目已有内容同步卡片（剧情圣经 + 知识图谱）
# ---------------------------------------------------------------------------


#: KG 实体类型 → 卡片类型。`info` 是情报/秘密，没有对应卡片形态，忽略。
KG_KIND_MAP = {
    "character": "character",
    "faction": "faction",
    "location": "scene",
    "item": "item",
    "worldrule": "rule",
    "power_system": "rule",
}

#: 每类最多同步多少张。上限按提示词预算定：设定卡整块 6000 字，
#: 无脑导入上百张会让后面的卡被截断——导了但不生效，比不导更误导。
MAX_IMPORT_PER_KIND = {
    "character": 22,
    "faction": 6,
    "scene": 8,
    "item": 8,
    "rule": 6,
}

#: 这些是抽取器常产出的占位名，导成卡片只会占位置。
KG_NAME_STOPLIST = {"未知", "无", "其它", "其他", "不详", "未命名", "未知地点"}


def _clip(value: Any, limit: int = 900) -> str:
    """同步出来的字段统一截到 limit 字，避免超过 normalize 的 1000 字上限。"""
    return str(value if value is not None else "").strip()[:limit]


def _bible_character_fields(char: dict) -> dict[str, str]:
    """剧情圣经角色 → 人物卡字段（只搬运已有的，不编造）。

    **优先读新角色卡**（`char["card"]` 的分组结构：身份/能力/声纹/量级/关系），
    旧 persona 的 `voice` 平铺结构作为兜底。这样角色卡生成后，设定卡视图
    能直接看到身份、说话方式、禁忌与量级，而不只是「名字 + 定位」。
    """
    from app.generation.narrative_runtime import public_fields

    char = public_fields(char)
    card = char.get("card") if isinstance(char.get("card"), dict) else {}
    ident = card.get("身份") if isinstance(card.get("身份"), dict) else {}
    cvoice = card.get("声纹") if isinstance(card.get("声纹"), dict) else {}
    ability = card.get("能力") if isinstance(card.get("能力"), dict) else {}
    scale = card.get("量级") if isinstance(card.get("量级"), dict) else {}
    crel = card.get("关系") if isinstance(card.get("关系"), dict) else {}

    # —— 旧 persona（voice 平铺）兜底 ——
    voice = char.get("voice") if isinstance(char.get("voice"), dict) else {}

    def _text(value: Any) -> str:
        if isinstance(value, (list, tuple)):
            return "、".join(str(x).strip() for x in value if str(x).strip())
        return str(value or "").strip()

    # 身份 / 外貌
    identity_bits = [
        _text(char.get("role")),
        _text(ident.get("身份职业")),
        _text(ident.get("出身背景")),
    ]
    appearance = _text(ident.get("外貌"))

    # 说话方式：新卡优先，旧 voice 兜底
    speech: list[str] = []
    if cvoice:
        for label, key in (("自称", "自称"), ("称呼", "称呼他人"),
                           ("句长", "句长"), ("句末", "句末")):
            value = _text(cvoice.get(key))
            if value:
                speech.append(f"{label}：{value}")
        tics = _text(cvoice.get("口头禅"))
        if tics:
            speech.append("口头禅：" + tics)
    else:
        # 没有新角色卡时才用旧 persona，避免两套描述叠在一起。
        if voice.get("sentence"):
            speech.append(_text(voice["sentence"]))
        if voice.get("under_pressure"):
            speech.append("压力下：" + _text(voice["under_pressure"]))
        if isinstance(voice.get("tics"), list) and voice["tics"]:
            speech.append("口头禅：" + "、".join(str(x) for x in voice["tics"][:6]))

    # 禁忌：禁用词 + 能力上限（都是「他不会做/说」的边界）
    taboo: list[str] = []
    forbid = _text(cvoice.get("禁用词"))
    if forbid:
        taboo.append("不说：" + forbid)
    caps = _text(ability.get("能力上限"))
    if caps:
        taboo.append("做不到：" + caps)
    old_taboo = _text(voice.get("taboo"))
    if old_taboo and not cvoice:
        taboo.append(old_taboo)

    # 关系：新卡 关系 dict 优先，旧 address 兜底
    relations = ""
    if crel:
        relations = "\n".join(f"{k}：{_text(v)}" for k, v in list(crel.items())[:15])
    elif isinstance(voice.get("address"), dict) and voice["address"]:
        relations = "\n".join(
            f"{name}：{how}" for name, how in list(voice["address"].items())[:15]
        )

    # 性格：角色卡没有「性格」字段，语气底色是最近的行为倾向，显式标来源
    personality = ""
    tone = _text(cvoice.get("语气底色"))
    if tone:
        personality = f"（据角色卡语气底色）{tone}"
    elif voice.get("under_pressure") or voice.get("sentence"):
        bits = []
        if voice.get("under_pressure"):
            bits.append("压力下：" + _text(voice["under_pressure"]))
        if voice.get("sentence"):
            bits.append("处事与说话：" + _text(voice["sentence"]))
        personality = "（据已有人设整理）" + "；".join(bits)

    # 备注：性别/年龄/量级
    notes: list[str] = []
    for label, key in (("性别", "性别"), ("年龄", "年龄")):
        value = _text(ident.get(key))
        if value:
            notes.append(f"{label}：{value}")
    if scale:
        bits = [f"{k}：{_text(v)}" for k, v in scale.items()
                if _text(v) and k in ("量级", "出手规模", "压制")]
        if bits:
            notes.append("量级：" + "；".join(bits))
    for label, key in (("首次出场", "首次出场章节"), ("来源", "来源")):
        if char.get(key):
            notes.append(f"{label}：{char[key]}")

    persona = char.get("persona") if isinstance(char.get("persona"), dict) else {}
    return {
        "identity": _clip("；".join(x for x in identity_bits if x)),
        "appearance": _clip(appearance),
        "personality": _clip(char.get("personality") or persona.get("行为倾向") or personality),
        "motivation": _clip(char.get("motivation") or persona.get("核心动机")),
        "current_goal": _clip(char.get("current_goal") or char.get("goal") or persona.get("当前目标"), 400),
        "known_facts": _card_lines(char.get("known_facts") or persona.get("已知信息"), 600),
        "forbidden_knowledge": _card_lines(char.get("forbidden_knowledge") or persona.get("未知信息")),
        "belief": _clip(char.get("belief") or persona.get("个人猜测"), 400),
        "speech": _clip("；".join(speech) or persona.get("说话方式") or char.get("speech")),
        "sample_lines": _card_lines(char.get("sample_lines") or persona.get("台词示例")),
        "relations": _clip(relations),
        "taboo": _clip("；".join(taboo)),
        "notes": _clip("\n".join(notes)),
    }


def character_fields_of(char: dict) -> dict[str, str]:
    """角色卡同步到人物设定卡的字段，路由用来计算同步基线。"""
    return _bible_character_fields(char)


def _kg_fields(card_kind: str, attrs: dict, mentions: int) -> dict[str, str]:
    """KG 实体 attrs → 卡片字段（尽力映射，映射不到就留空让作者补）。"""
    data = attrs if isinstance(attrs, dict) else {}

    def pick(*keys: str) -> str:
        for key in keys:
            value = data.get(key)
            if isinstance(value, (list, tuple)):
                text = "、".join(str(x).strip() for x in value if str(x).strip())
            else:
                text = str(value or "").strip()
            if text:
                return _clip(text)
        return ""

    origin_note = f"来自知识图谱（提及 {mentions} 次）"

    if card_kind == "character":
        return {
            "status": pick("current_goal"),
            "notes": "；".join(
                x for x in (pick("arc"), pick("secrets"), origin_note) if x
            ),
        }
    if card_kind == "faction":
        return {
            "faction_type": pick("type"),
            "leader": pick("leader"),
            "stance": pick("stance"),
            "goal": pick("current_goal", "arc"),
            "resources": pick("members"),
            "territory": pick("location", "parent"),
            "relations": pick("parent"),
            "notes": "；".join(
                x for x in (pick("description"), pick("secrets"), origin_note) if x
            ),
        }
    if card_kind == "scene":
        return {
            "scene_type": pick("type"),
            "location": pick("location", "description"),
            "time": pick("status"),
            "atmosphere": pick("stance"),
            "characters": pick("members"),
            "notes": "；".join(
                x for x in (pick("description"), pick("secrets"), origin_note) if x
            ),
        }
    if card_kind == "item":
        return {
            "category": pick("type"),
            "origin": pick("crafted_by"),
            "owner": pick("held_by"),
            "function": pick("description"),
            "limits": pick("status"),
            "notes": "；".join(
                x for x in (pick("system"), pick("grade", "tier"), origin_note) if x
            ),
        }
    return {
        "rule_type": pick("type"),
        "origin": pick("system"),
        "effect": pick("description"),
        "cost": pick("status"),
        "tiers": pick("tier", "grade"),
        "users": pick("held_by"),
        "notes": "；".join(
            x for x in (pick("arc"), pick("current_goal"), origin_note) if x
        ),
    }


#: KG 导入卡备注里的来源标记（`_kg_fields` 每类都会写这句）。
#: 回填时用它识别「疑似系统导入、非作者手写」的重复卡；但备注里有这句**不能**
#: 证明作者没改过其它字段，所以它只当 dry-run 的待禁用建议，不自动停用。
GRAPH_ORIGIN_MARKER = "来自知识图谱"


def _card_notes(card) -> str:
    """取一张卡的备注文本；字段不是 dict 时返回空串。"""
    fields = getattr(card, "fields", None)
    if not isinstance(fields, dict):
        return ""
    return str(fields.get("notes") or "")


def _fields_nonempty_count(card) -> int:
    """卡片里非空字段的个数（选「主卡」时的「字段最多」口径）。"""
    fields = getattr(card, "fields", None)
    if not isinstance(fields, dict):
        return 0
    return sum(1 for value in fields.values() if str(value or "").strip())


def _group_note_parts(group) -> list[str]:
    """KG 归组后要补进卡备注的说明片段；空列表 = 不需要补。"""
    parts: list[str] = []
    if getattr(group, "is_merged", False):
        merged = [name for name in group.merged_names if name]
        if merged:
            parts.append("已合并别名：" + "、".join(merged))
    conflicts = [
        str(name).strip()
        for name in (getattr(group, "owner_conflicts", None) or [])
        if str(name or "").strip()
    ]
    if conflicts:
        parts.append("KG 另记持有者：" + "、".join(dict.fromkeys(conflicts)))
    return parts


def _append_note_parts(notes: Any, parts: Iterable[str]) -> tuple[str, list[str]]:
    """把归组说明追加到备注；片段已存在时不重复加（幂等）。

    Returns:
        ``(新备注, 本次真正追加的片段)``。备注按 `_clip` 的 900 字截断，与同步
        字段同一口径（`normalize_card_input` 的硬上限是 1000 字）。
    """
    base = str(notes or "").strip()
    added: list[str] = []
    for part in parts:
        text = str(part or "").strip()
        if not text or text in base:
            continue
        base = f"{base.rstrip('；; \n')}；{text}" if base else text
        added.append(text)
    return _clip(base), added


def _merge_character_fields(
    current: dict[str, str],
    source: dict[str, str],
    snapshot: dict[str, str],
) -> tuple[dict[str, str], bool, bool]:
    """按快照智能合并一张人物卡的字段。

    规则：
    - `current` 为空且快照也为空 → 写入；
    - `current` 等于快照 → 写入（作者没改过）；
    - 否则视为作者手改，保留。

    返回 `(新字段, 是否有更新, 是否有字段被手改保留)`。
    """
    merged = dict(current)
    changed = False
    kept = False
    for key, value in source.items():
        if not value:
            continue
        current_text = str(merged.get(key) or "").strip()
        snapshot_text = str(snapshot.get(key) or "").strip()
        if (not current_text and not snapshot_text) or (
            current_text and current_text == snapshot_text
        ):
            if current_text != value:
                merged[key] = value
                changed = True
        else:
            kept = True
    return merged, changed, kept


def retire_story_card(db, project, name: str) -> dict:
    """角色从剧情圣经移除后处理对应设定卡。

    - 可证明未手改（有快照、八字段全等、无快照外非空字段、卡仍是启用态）→ 删除；
    - 其它情况（有手改 / 有额外字段 / 快照缺失 / 原本已停用）→ 停用并加备注。
    """
    target = str(name or "").strip().lower()
    if not target:
        return {"deleted": False, "disabled": False}
    card = (
        db.query(StoryCard)
        .filter(StoryCard.project_id == project.id, StoryCard.kind == "character")
        .all()
    )
    match = next(
        (c for c in card if str(c.title or "").strip().lower() == target), None
    )
    if match is None:
        return {"deleted": False, "disabled": False}

    snapshot = match.sync_snapshot if isinstance(match.sync_snapshot, dict) else None
    fields = dict(match.fields or {})
    untouched = False
    if snapshot:
        extras = [
            key for key, value in fields.items()
            if key not in snapshot and str(value or "").strip()
        ]
        untouched = not extras and all(
            str(fields.get(key) or "").strip() == str(value or "").strip()
            for key, value in snapshot.items()
        )

    if untouched and match.enabled:
        db.delete(match)
        return {"deleted": True, "disabled": False}

    note = str(fields.get("notes") or "").rstrip()
    marker = "角色已从剧情圣经移除"
    if marker not in note:
        fields["notes"] = f"{note}\n{marker}".strip()
    match.fields = fields
    match.enabled = False
    return {"deleted": False, "disabled": True}


def sync_from_project(db, project, *, previous_fields: dict[str, dict[str, str]] | None = None) -> dict:
    """把剧情圣经与知识图谱里已有的实体补成卡片。

    - 新卡：按 `(kind, 标题)` 去重后新增，剧情圣经人物卡同时写入同步快照；
    - 已有角色卡：按快照「智能合并」——作者手改过的字段保留，其余随角色卡更新；
    - 首次接入（无快照）：有 `previous_fields` 时用旧 source 当基线合并，
      否则只写快照、本轮不改字段（避免一次性覆盖手改）；
    - 每类有导入上限，保证整块提示词不被截断；
    - 写入 `story_cards_seeded_at`，调用方提交后即视为「已同步过一次」。
    """
    cards = (
        db.query(StoryCard)
        .filter(StoryCard.project_id == project.id)
        .all()
    )
    bible = project.plot_bible if isinstance(project.plot_bible, dict) else {}
    bible_characters: list[tuple[str, dict[str, str]]] = []
    bible_by_name: dict[str, dict[str, str]] = {}
    for char in bible.get("characters") or []:
        if not isinstance(char, dict):
            continue
        name = str(char.get("name") or "").strip()
        if not name:
            continue
        fields = _bible_character_fields(char)
        bible_characters.append((name, fields))
        bible_by_name[name.lower()] = fields

    # 已存在的角色卡：智能合并（手改字段保留）。
    previous = {
        str(key).strip().lower(): value
        for key, value in (previous_fields or {}).items()
        if isinstance(value, dict)
    }
    updated = 0
    kept = 0
    for card in cards:
        if card.kind != "character":
            continue
        title_key = str(card.title or "").strip().lower()
        source = bible_by_name.get(title_key)
        if not source:
            continue
        current = dict(card.fields or {})
        snapshot = card.sync_snapshot if isinstance(card.sync_snapshot, dict) else None
        if snapshot is None:
            baseline = previous.get(title_key)
            if not baseline:
                # 首次接入且没有旧 source 可对照：沿用旧的「只补空」语义，
                # 再把 source 记为基线。这样空字段能补上，已有手写内容不动。
                merged = dict(current)
                for key, value in source.items():
                    if value and not str(merged.get(key) or "").strip():
                        merged[key] = value
                if merged != current:
                    card.fields = merged
                    updated += 1
                card.sync_snapshot = dict(source)
                continue
            snapshot = baseline
        merged, changed, hand_edited = _merge_character_fields(
            current, source, snapshot
        )
        card.fields = merged
        card.sync_snapshot = dict(source)
        if changed:
            updated += 1
        if hand_edited:
            kept += 1

    existing = {
        (card.kind, str(card.title or "").strip().lower()) for card in cards
    }
    next_order: dict[str, int] = {}
    for card in cards:
        next_order[card.kind] = max(
            next_order.get(card.kind, 0), (card.sort_order or 0) + 1
        )

    created: list[StoryCard] = []
    # 上限按「该类型现有卡片总数」计，而不是只计本次新建——否则每点一次
    # 手动同步，就又能再塞进一批，直到把提示词预算撑爆。
    created_per_kind: dict[str, int] = {}
    for card in cards:
        created_per_kind[card.kind] = created_per_kind.get(card.kind, 0) + 1
    skipped = 0

    def add(
        kind: str,
        title: Any,
        fields: dict[str, str],
        snapshot: dict[str, str] | None = None,
    ) -> None:
        nonlocal skipped
        title_text = str(title or "").strip()
        if not title_text or title_text in KG_NAME_STOPLIST:
            skipped += 1
            return
        key = (kind, title_text.lower())
        if key in existing:
            skipped += 1
            return
        if created_per_kind.get(kind, 0) >= MAX_IMPORT_PER_KIND.get(kind, 10):
            skipped += 1
            return
        try:
            kind_value, clean_title, clean_fields = normalize_card_input(
                kind, title_text, fields
            )
        except ValueError:
            skipped += 1
            return
        existing.add(key)
        card = StoryCard(
            project_id=project.id,
            kind=kind_value,
            title=clean_title,
            fields=clean_fields,
            # 剧情圣经人物卡写入同步基线；KG 导入卡没有基线（只能手动补空）。
            sync_snapshot=dict(snapshot) if snapshot else None,
            enabled=True,
            sort_order=next_order.get(kind_value, 0),
        )
        next_order[kind_value] = card.sort_order + 1
        created_per_kind[kind_value] = created_per_kind.get(kind_value, 0) + 1
        db.add(card)
        created.append(card)

    # 1) 剧情圣经（作者构思，优先）
    for name, fields in bible_characters:
        add("character", name, fields, snapshot=fields)
    for name in bible.get("derived_item_names") or []:
        add("item", name, {
            "notes": "由剧情圣经推导的道具名；请补充外观、功能与限制。",
        })

    # 2) 知识图谱（当前书口径；每类按提及次数取前 N）
    from app.kg.book_scope import prompt_scope_book_ids, scope_sql_values

    scope = scope_sql_values(prompt_scope_book_ids(project))
    for kg_kind, card_kind in KG_KIND_MAP.items():
        if kg_kind == "item":
            # 同一个物件在 KG 里可能被抽成多条实体（信封 / 牛皮纸信封）。逐实体
            # 同步会各建一张卡，提示词里同时出现程野与许南两个 owner，跨段落物件
            # 归属漂移。改走 item_identity 的保守归组：一组只建一张卡。
            from app.kg.item_identity import group_items

            for group in group_items(db, project):
                fields = _kg_fields(
                    card_kind, group.newest_attrs, group.newest_mentions
                )
                # owner 用组口径覆盖（组内「最新实体」的 held_by）；冲突持有者
                # 不丢，写进备注，让作者能看出另一条 KG 记录怎么写的。
                fields["owner"] = group.owner
                fields["notes"] = _append_note_parts(
                    fields.get("notes") or "", _group_note_parts(group)
                )[0]
                add(card_kind, group.canonical_name, fields)
            continue
        # 粗取比上限更多的行：前面可能有与剧情圣经重名的，需要跳过。
        limit = MAX_IMPORT_PER_KIND[card_kind] * 4
        rows = (
            db.query(KgEntity)
            .filter(
                KgEntity.project_id == project.id,
                KgEntity.kind == kg_kind,
                func.coalesce(KgEntity.novel_id, -1).in_(scope),
            )
            .order_by(KgEntity.mention_count.desc())
            .limit(limit)
            .all()
        )
        for row in rows:
            add(
                card_kind,
                row.canonical_name,
                _kg_fields(card_kind, row.attrs or {}, row.mention_count or 0),
            )

    project.story_cards_seeded_at = datetime.now(timezone.utc)
    db.flush()
    return {
        "created": len(created),
        "skipped": skipped,
        # `filled` 保留旧键（调用方兼容），语义升级为「本次有字段被更新的卡数」。
        "filled": updated,
        "updated": updated,
        "kept": kept,
    }


# ---------------------------------------------------------------------------
# 道具卡回填：把 KG 归组的 owner 落到既有卡上（旧卡不去重、不禁用）
# ---------------------------------------------------------------------------


def resolve_item_cards(db, project, *, dry_run: bool = True) -> dict:
    """按 KG 归组结果回填既有 ``kind="item"`` 卡片（**默认只预演**）。

    为什么需要这一步：``sync_from_project`` 只“新增 + 跳过已存在的卡”，不更新
    道具卡。旧库里 ``信封`` / ``牛皮纸信封`` 已经是两张卡，归组之后同步不会动
    它们，提示词里仍会出现两个 owner。本函数把组的 owner / 合并说明写到**主卡**。

    主卡选择（每组一张）：

    1. 标题等于组规范名且启用的卡；
    2. 都没有时，取启用卡里「非空字段最多、其次 id 最小」的那张；
    3. 没有任何启用卡 → 本组跳过（``skipped``），不猜。

    apply 时只做两件事（都要求值真的变了才写）：

    - 主卡 ``fields["owner"] = group.owner``（组 owner 为空时不覆盖，避免抹掉
      作者手写的持有者）；
    - 主卡 ``fields["notes"]`` 追加「已合并别名 / KG 另记持有者」说明（幂等：
      片段已存在就跳过）。

    组内其它重复卡**不删除也不禁用**：备注里有「来自知识图谱」只能说明它像系统
    导入卡，不能可靠判定作者没手改过，误删作者编辑的代价远大于留一张重复卡。
    这类卡只进 ``would_disable``，供人工确认。

    Args:
        db: SQLAlchemy Session（apply 后由调用方 commit）。
        project: ``Project`` ORM 对象。
        dry_run: ``True``（默认）只计算计划、不写库。

    Returns:
        ``{project_id, dry_run, groups, candidates, updated, would_update,
        would_disable, skipped}``。``groups`` 是组数；``candidates`` 是每组的
        处置计划（含无卡可回填的组）；``updated`` 是 apply 实际改动的卡数
        （dry-run 恒为 0）；``would_update`` 是计划改动的卡数。
    """
    from app.kg.item_identity import group_items, normalize_item_name

    def _card_id(card) -> int:
        return int(getattr(card, "id", 0) or 0)

    project_id = int(project.id)
    groups = group_items(db, project)
    cards = (
        db.query(StoryCard)
        .filter(StoryCard.project_id == project_id, StoryCard.kind == "item")
        .order_by(StoryCard.id.asc())
        .all()
    )
    keyed_cards = [(normalize_item_name(card.title), card) for card in cards]

    candidates: list[dict] = []
    would_disable: list[dict] = []
    updated = 0
    would_update = 0
    skipped = 0

    for group in groups:
        name_keys = {
            normalize_item_name(name) for name in group.names if normalize_item_name(name)
        }
        matched = [card for key, card in keyed_cards if key and key in name_keys]
        enabled = [card for card in matched if bool(getattr(card, "enabled", True))]
        canonical_key = normalize_item_name(group.canonical_name)
        # 主卡 1) 规范名同标题且启用；2) 启用卡里字段最多、其次 id 最小。
        main = next(
            (card for card in enabled if normalize_item_name(card.title) == canonical_key),
            None,
        )
        if main is None and enabled:
            main = min(
                enabled,
                key=lambda card: (-_fields_nonempty_count(card), _card_id(card)),
            )

        entry: dict = {
            "canonical_name": group.canonical_name,
            "names": list(group.names),
            "aliases": list(group.aliases),
            "entity_ids": list(group.entity_ids),
            "merge_reason": group.merge_reason,
            "owner": group.owner,
            "owner_conflicts": list(group.owner_conflicts),
            "main_card_id": None,
            "main_card_title": None,
            "duplicate_card_ids": [],
            "owner_before": "",
            "notes_added": [],
            "changed": False,
        }
        if main is None:
            skipped += 1
            entry["reason"] = "no_card" if not matched else "no_enabled_card"
            entry["duplicate_card_ids"] = [_card_id(card) for card in matched]
            candidates.append(entry)
            continue

        current = dict(main.fields) if isinstance(main.fields, dict) else {}
        entry["main_card_id"] = _card_id(main)
        entry["main_card_title"] = str(main.title or "").strip()
        entry["duplicate_card_ids"] = [
            _card_id(card) for card in matched if card is not main
        ]
        owner_before = str(current.get("owner") or "").strip()
        new_owner = str(group.owner or "").strip()
        owner_change = bool(new_owner) and owner_before != new_owner
        merged_notes, added_parts = _append_note_parts(
            current.get("notes") or "", _group_note_parts(group)
        )

        entry["owner_before"] = owner_before
        entry["notes_added"] = list(added_parts)
        entry["changed"] = bool(owner_change or added_parts)
        if entry["changed"]:
            would_update += 1
            if not dry_run:
                new_fields = dict(current)
                if owner_change:
                    new_fields["owner"] = new_owner
                if added_parts:
                    new_fields["notes"] = merged_notes
                # 整块替换 fields，确保 SQLAlchemy 能识别 JSON 列的变更。
                main.fields = new_fields
                updated += 1

        for card in matched:
            if card is main:
                continue
            if GRAPH_ORIGIN_MARKER not in _card_notes(card):
                continue
            would_disable.append({
                "card_id": _card_id(card),
                "title": str(card.title or "").strip(),
                "canonical_name": group.canonical_name,
                "enabled": bool(getattr(card, "enabled", True)),
                "reason": (
                    "备注含「来自知识图谱」，疑似系统导入卡；"
                    "无法判定作者是否手改，apply 默认不禁用，需人工确认"
                ),
            })
        candidates.append(entry)

    return {
        "project_id": project_id,
        "dry_run": bool(dry_run),
        "groups": len(groups),
        "candidates": candidates,
        "updated": updated,
        "would_update": would_update,
        "would_disable": would_disable,
        "skipped": skipped,
    }
