"""题材无关的复杂叙事蓝图（StoryWeb v3）。

时间循环/时间回溯不再是复杂结构的唯一来源，也不是必需项。StoryWeb 用
“叙事层 + 因果节点 + 公平线索/秘密 + 知情边界 + 承诺/关系弧 + 母题变奏 + 结局”
织出一张可判定的故事网，适用于时间循环 × 恋爱、双线悬疑、嵌套回忆、群像多线、
都市奇幻等任意题材混合。时间系规则由可选的 closure v2（time profile）另行校验；
StoryWeb 不依赖 time_model，也不把非时间故事强行塞进时间模型。

本模块只定义数据契约、上限、确定性投影与少量纯判断；门禁在
``app.outline_qa.story_web_consistency``，生成脚手架在
``app.generation.story_architect``。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from app.schemas import StrictRequest

STORY_WEB_VERSION = 3

SWChapter = Annotated[int, Field(strict=True, ge=1, le=9999)]
SWLine = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
SWShort = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
SWOptional = Annotated[str, StringConstraints(strip_whitespace=True, max_length=600)]
SWName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
SWQuote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=180)]

StoryDevice = Literal[
    "time_loop",
    "nested_temporal_loop",
    "timeline_jump",
    "parallel_timelines",
    "nonlinear_time",
    "reverse_reveal",
    "dual_pov",
    "unreliable_narrator",
    "documents_epistolary",
    "nested_case",
    "frame_story",
    "ensemble_web",
    "romance_debt",
    "identity_reversal",
    "fair_play_mystery",
    "closed_circle",
    "tragic_irony",
    "layered_frames",
]

#: 只有这两个“机械时间循环”装置会要求同时提交 closure v2（time profile）。
#: 闪回、时间跳跃、双时间线、非线性叙述本身不是时间循环，不强制 time_model。
TEMPORAL_LOOP_DEVICES = frozenset({"time_loop", "nested_temporal_loop"})

COMPLEXITY_TIERS = ("standard", "intricate", "maximal")

#: 题材无关的规模上限（超限返回可读违规，绝不截断）。
SW_LAYERS_MAX = 8
SW_NODES_MAX = 180
SW_SECRETS_MAX = 24
SW_CLUES_MAX = 96
SW_KNOWLEDGE_MAX = 200
SW_PROMISES_MAX = 60
SW_BONDS_MAX = 40
SW_MOTIFS_MAX = 24
SW_JSON_MAX = 30000
SW_CLUES_PER_SECRET_MIN = 2
SW_OPENING_CLUE_REQUIRED = True
SW_MAX_LAYER_DEPTH = 6


class NarrativeLayer(StrictRequest):
    """一层叙事：外层现实、循环轮、并置时间线、回忆/案件嵌套、不可靠叙述之下的反叙事。"""

    id: str = Field(pattern=r"^W\d{1,2}$")
    parent: str = Field(default="", max_length=12)
    kind: Literal["outer", "loop", "parallel", "embedded", "mirror", "counterstory", "case"]
    label: SWShort
    start_chapter: SWChapter
    end_chapter: SWChapter
    #: 该层的进入/退出/信息边界；非时间层可写“回忆只呈现当时所知”“反叙事只在...”。
    rule: SWOptional = ""

    @model_validator(mode="after")
    def _span(self):
        if self.start_chapter > self.end_chapter:
            raise ValueError("叙事层的 start_chapter 不能晚于 end_chapter")
        return self


class StoryNode(StrictRequest):
    """叙事因果节点：不是逐章流水账，而是承重情节（设置/转折/揭示/回响/兑现/终章）。"""

    id: str = Field(pattern=r"^n\d{1,3}$")
    chapter: SWChapter
    layer: str = Field(pattern=r"^W\d{1,2}$")
    kind: Literal["setup", "turn", "reveal", "payoff", "echo", "reversal", "finale"]
    label: SWLine
    causes: list[str] = Field(default_factory=list, max_length=12)


class StorySecret(StrictRequest):
    id: str = Field(pattern=r"^s\d{1,2}$")
    kind: Literal["identity", "motive", "hidden_event", "causal_law", "relationship", "timeline", "false_memory"]
    question: SWLine
    truth: SWLine
    false_belief: SWLine
    reveal_chapter: SWChapter
    reveal_node: str = Field(pattern=r"^n\d{1,3}$")
    clue_ids: list[str] = Field(default_factory=list)
    #: 在揭示前/揭示时已经知道真相的角色（必须都有对应 character knows 知情授予）。
    truth_holders: list[str] = Field(default_factory=list)


class StoryClue(StrictRequest):
    """一条可在正文中逐字找到的公平线索；quote 必须出现在该章 timeline 文本中。"""

    id: str = Field(pattern=r"^c\d{1,3}$")
    secret: str = Field(pattern=r"^s\d{1,2}$")
    chapter: SWChapter
    quote: SWQuote
    surface: SWLine
    kind: Literal["object", "behavior", "testimony", "document", "pattern", "cost", "contradiction"]


class StoryKnowledge(StrictRequest):
    """谁在哪一章知道/怀疑/误信哪条秘密。holder="reader" 表示读者，其余为角色名。"""

    id: str = Field(pattern=r"^g\d{1,3}$")
    holder: SWName
    secret: str = Field(pattern=r"^s\d{1,2}$")
    kind: Literal["suspects", "misled", "knows", "confirms"]
    chapter: SWChapter
    via_clue: str = Field(default="", max_length=8)


class StoryPromise(StrictRequest):
    """对读者的叙事承诺（谜题/情感/人物/世界/主题），按章兑现；thread 对应 plan.threads 1-based。"""

    id: str = Field(pattern=r"^p\d{1,3}$")
    kind: Literal["mystery", "romance", "character", "world", "theme", "promise"]
    text: SWLine
    opened_chapter: SWChapter
    closes_chapter: SWChapter
    payoff: SWLine
    payoff_node: str = Field(pattern=r"^n\d{1,3}$")
    thread: int | None = Field(default=None, strict=True, ge=1, le=60)


class BondTurn(StrictRequest):
    chapter: SWChapter
    choice: SWLine
    cost: SWLine
    shift: SWLine


class BondArc(StrictRequest):
    """关键关系弧：每次靠近/退让都有选择与代价，最后形成可见的关系落点。"""

    id: str = Field(pattern=r"^b\d{1,2}$")
    pair: list[SWName] = Field(min_length=2, max_length=2)
    want: SWLine
    obstacle: SWLine
    debt: SWLine
    turning_points: list[BondTurn] = Field(default_factory=list)
    payoff_chapter: SWChapter
    payoff: SWLine
    final_state: SWLine

    @model_validator(mode="after")
    def _pair(self):
        if self.pair[0] == self.pair[1]:
            raise ValueError("关系弧必须连接两位不同人物")
        return self


class MotifTurn(StrictRequest):
    chapter: SWChapter
    form: SWLine
    meaning_shift: SWLine


class StoryMotif(StrictRequest):
    """一个反复出现、并在结尾获得新意义的物件/动作/声音/意象。"""

    id: str = Field(pattern=r"^m\d{1,2}$")
    name: SWLine
    plant_chapters: list[SWChapter] = Field(default_factory=list)
    turns: list[MotifTurn] = Field(default_factory=list)
    payoff_chapter: SWChapter
    payoff: SWLine
    final_meaning: SWLine


class StoryWebEnding(StrictRequest):
    final_node: str = Field(pattern=r"^n\d{1,3}$")
    cutoff_chapter: SWChapter
    final_image: SWLine
    final_motif: str = Field(pattern=r"^m\d{1,2}$")


class StoryWeb(StrictRequest):
    """题材无关的叙事织网蓝图。版本 3；字段全部自描述，无时间模型依赖。"""

    version: Literal[3] = STORY_WEB_VERSION
    profile: Literal["universal"] = "universal"
    complexity: Literal["standard", "intricate", "maximal"] = "intricate"
    devices: list[StoryDevice] = Field(default_factory=list)
    central_question: SWLine
    thematic_answer: SWLine
    layers: list[NarrativeLayer] = Field(default_factory=list)
    nodes: list[StoryNode] = Field(default_factory=list)
    secrets: list[StorySecret] = Field(default_factory=list)
    clues: list[StoryClue] = Field(default_factory=list)
    knowledge: list[StoryKnowledge] = Field(default_factory=list)
    promises: list[StoryPromise] = Field(default_factory=list)
    bonds: list[BondArc] = Field(default_factory=list)
    motifs: list[StoryMotif] = Field(default_factory=list)
    ending: StoryWebEnding


@dataclass(frozen=True)
class StoryWebLimit:
    code: str
    path: str
    limit: int
    actual: int
    message: str


def story_web_hash(story_web: dict | None) -> str:
    raw = json.dumps(story_web or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def story_web_of(plan: dict | None) -> dict | None:
    if not isinstance(plan, dict):
        return None
    web = plan.get("story_web")
    return web if isinstance(web, dict) else None


def temporal_loop_required(plan_or_web: dict | None) -> bool:
    """是否声明了机械时间循环装置（需要 closure v2 time profile 配合）。"""
    web = plan_or_web
    if isinstance(plan_or_web, dict) and isinstance(plan_or_web.get("story_web"), dict):
        web = plan_or_web.get("story_web")
    devices = web.get("devices") if isinstance(web, dict) else None
    return isinstance(devices, list) and any(dev in TEMPORAL_LOOP_DEVICES for dev in devices)


def story_web_limit_violations(plan_or_web: dict | None) -> list[StoryWebLimit]:
    """规模上限表：返回全部可读违规项，不截断数据。"""
    if not isinstance(plan_or_web, dict):
        return []
    web = story_web_of(plan_or_web) if "story_web" in plan_or_web else plan_or_web
    if not isinstance(web, dict):
        return []
    out: list[StoryWebLimit] = []

    def add(code: str, path: str, limit: int, actual: int, label: str) -> None:
        out.append(StoryWebLimit(
            code=code, path=path, limit=limit, actual=actual,
            message=f"{label}最多 {limit}，当前 {actual}",
        ))

    for key, limit, label in (
        ("layers", SW_LAYERS_MAX, "叙事层"),
        ("nodes", SW_NODES_MAX, "叙事节点"),
        ("secrets", SW_SECRETS_MAX, "秘密"),
        ("clues", SW_CLUES_MAX, "公平线索"),
        ("knowledge", SW_KNOWLEDGE_MAX, "知情授予"),
        ("promises", SW_PROMISES_MAX, "叙事承诺"),
        ("bonds", SW_BONDS_MAX, "关系弧"),
        ("motifs", SW_MOTIFS_MAX, "母题"),
    ):
        values = web.get(key)
        if isinstance(values, list) and len(values) > limit:
            add("story_web_budget_exceeded", f"story_web.{key}", limit, len(values), label)
    devices = web.get("devices")
    if isinstance(devices, list) and len(devices) > 16:
        add("story_web_budget_exceeded", "story_web.devices", 16, len(devices), "叙事装置")
    try:
        raw = json.dumps(web, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        raw = ""
    if len(raw) > SW_JSON_MAX:
        add("story_web_budget_exceeded", "story_web", SW_JSON_MAX, len(raw), "故事网 JSON 字符")
    return out


def story_web_summary(plan: dict | None) -> dict | None:
    """给任务结果/前端展示用的只读摘要（没有 story_web 时返回 None）。"""
    web = story_web_of(plan)
    if web is None:
        return None
    nested = sum(1 for layer in web.get("layers") or []
                 if isinstance(layer, dict) and layer.get("parent"))
    return {
        "version": web.get("version"),
        "profile": web.get("profile"),
        "complexity": web.get("complexity"),
        "devices": list(web.get("devices") or []),
        "layers": len(web.get("layers") or []),
        "nested_layers": nested,
        "nodes": len(web.get("nodes") or []),
        "secrets": len(web.get("secrets") or []),
        "clues": len(web.get("clues") or []),
        "promises": len(web.get("promises") or []),
        "bonds": len(web.get("bonds") or []),
        "motifs": len(web.get("motifs") or []),
        "temporal_loop_required": temporal_loop_required(plan),
        "web_hash": story_web_hash(web),
    }


def _ints_in_range(values, start: int, end: int) -> bool:
    return any(isinstance(value, int) and not isinstance(value, bool)
               and start <= value <= end for value in (values or []))


def story_web_chapter_guidance(
    plan: dict | None, start: int, end: int, *, include_spoilers: bool = False,
) -> list[str]:
    """把 StoryWeb 投影为当前章范围可执行的义务卡（纯函数，不读库/不调模型）。

    揭示前的章节只出现：戏剧问题、线索的读者可见 surface、知情动作、关系压力与代价、
    母题当次形态、承诺开启；绝不输出未到期秘密的 truth / 未兑现承诺的 payoff。
    带 ``include_spoilers=True``（作者侧执行卡）时，也只允许已到揭示章的 truth 出现。
    """
    web = story_web_of(plan)
    if web is None or not isinstance(start, int) or not isinstance(end, int):
        return []
    lines: list[str] = []
    layers = [x for x in (web.get("layers") or []) if isinstance(x, dict)]
    nodes = [x for x in (web.get("nodes") or []) if isinstance(x, dict)]
    node_by_id = {n.get("id"): n for n in nodes if isinstance(n.get("id"), str)}
    layers_in = [
        layer for layer in layers
        if isinstance(layer.get("start_chapter"), int)
        and isinstance(layer.get("end_chapter"), int)
        and layer["start_chapter"] <= end and layer["end_chapter"] >= start
    ]
    if layers_in:
        lines.append("叙事层：" + "；".join(
            f"{layer.get('id')}《{layer.get('label')}》[{layer.get('kind')}]"
            f"第{layer.get('start_chapter')}–{layer.get('end_chapter')}章"
            + (f"（边界：{layer.get('rule')}）" if layer.get("rule") else "")
            for layer in layers_in[:6]))
    node_lines = []
    for node in nodes:
        chapter = node.get("chapter")
        if isinstance(chapter, int) and start <= chapter <= end:
            cause_txt = ("；因 " + "、".join(str(c) for c in (node.get("causes") or [])[:4])) \
                if node.get("causes") else ""
            node_lines.append(
                f"第{chapter}章 {node.get('id')}[{node.get('layer')}/{node.get('kind')}] "
                f"{node.get('label')}{cause_txt}")
    if node_lines:
        lines.append("本段承重节点：" + " / ".join(node_lines[:10]))
    clues_by_secret: dict[str, list[dict]] = {}
    for clue in [c for c in (web.get("clues") or []) if isinstance(c, dict)]:
        clues_by_secret.setdefault(str(clue.get("secret") or ""), []).append(clue)
    for secret in [s for s in (web.get("secrets") or []) if isinstance(s, dict)]:
        sid = str(secret.get("id") or "")
        reveal = secret.get("reveal_chapter")
        if not isinstance(reveal, int):
            continue
        in_range_clues = [
            clue for clue in clues_by_secret.get(sid, [])
            if isinstance(clue.get("chapter"), int) and start <= clue["chapter"] <= end
        ]
        if reveal in range(start, end + 1):
            if include_spoilers or reveal <= start:
                lines.append(
                    f"第{reveal}章揭示秘密 {sid}（{secret.get('truth')}）；"
                    f"此前读者应停在「{secret.get('false_belief')}」。")
            else:
                lines.append(
                    f"第{reveal}章是秘密 {sid} 的揭示节点 {secret.get('reveal_node')}："
                    f"本段只能让线索指向疑问，不可提前落真相。")
        elif reveal > end:
            if in_range_clues:
                lines.append(f"秘密 {sid} 第{reveal}章前不得揭底；本段露出的线索：" + "；".join(
                    f"{c.get('id')}「{c.get('quote')}」→{c.get('surface')}"
                    for c in in_range_clues[:4]))
        if in_range_clues and reveal not in range(start, end + 1):
            # 已揭示后的回看章只提醒线索已公开，不再重复未到期警告。
            if reveal > end:
                continue
            lines.append(f"秘密 {sid} 已揭示；本段可回收线索：" + "；".join(
                f"{c.get('id')}「{c.get('quote')}」" for c in in_range_clues[:3]))
    grants = [g for g in (web.get("knowledge") or []) if isinstance(g, dict)]
    grants_in = [
        g for g in grants
        if isinstance(g.get("chapter"), int) and start <= g["chapter"] <= end
        and g.get("holder") == "reader"
    ]
    if grants_in:
        lines.append("本段读者知情节拍：" + "；".join(
            f"第{g.get('chapter')}章读者 {g.get('kind')}秘密 {g.get('secret')}"
            + (f"（线索 {g.get('via_clue')}）" if g.get("via_clue") else "")
            for g in grants_in[:6]))
    for promise in [p for p in (web.get("promises") or []) if isinstance(p, dict)]:
        opened, closes = promise.get("opened_chapter"), promise.get("closes_chapter")
        if not (isinstance(opened, int) and isinstance(closes, int)):
            continue
        if opened in range(start, end + 1):
            lines.append(
                f"第{opened}章开启叙事承诺 {promise.get('id')}（{promise.get('kind')}）："
                f"「{promise.get('text')}」应于第{closes}章由节点 {promise.get('payoff_node')} 兑现。")
        if closes in range(start, end + 1) and (include_spoilers or closes <= start):
            lines.append(
                f"第{closes}章兑现叙事承诺 {promise.get('id')}：{promise.get('payoff')}")
        elif closes in range(start, end + 1):
            lines.append(
                f"第{closes}章是承诺 {promise.get('id')} 的兑现节点 {promise.get('payoff_node')}："
                f"本段必须给出可见兑现，不可拖到下一章。")
    rel_by_pair: dict[frozenset, dict] = {}
    plan_relations = (plan or {}).get("relationships") or []
    for relation in [r for r in plan_relations if isinstance(r, dict)]:
        left, right = relation.get("left"), relation.get("right")
        if isinstance(left, str) and isinstance(right, str):
            rel_by_pair[frozenset((left, right))] = relation
    for bond in [b for b in (web.get("bonds") or []) if isinstance(b, dict)]:
        pair = bond.get("pair")
        if not isinstance(pair, list) or len(pair) != 2:
            continue
        rel = rel_by_pair.get(frozenset(pair), {})
        beats = [
            t for t in (bond.get("turning_points") or [])
            if isinstance(t, dict) and isinstance(t.get("chapter"), int)
            and start <= t["chapter"] <= end
        ]
        if beats:
            lines.append(
                f"关系弧 {bond.get('id')}「{pair[0]}×{pair[1]}」欲望:{bond.get('want')}｜"
                f"阻力:{bond.get('obstacle')}｜情感债:{bond.get('debt')}｜目标:{rel.get('target_state') or '见总纲'}："
                + "；".join(
                    f"第{t['chapter']}章选择「{t.get('choice')}」代价「{t.get('cost')}」"
                    f"变化「{t.get('shift')}」" for t in beats[:3])
                + f"。落点第{bond.get('payoff_chapter')}章：{bond.get('payoff')}（{bond.get('final_state')}）")
        elif bond.get("payoff_chapter") in range(start, end + 1):
            lines.append(
                f"关系弧 {bond.get('id')}「{pair[0]}×{pair[1]}」第{bond.get('payoff_chapter')}章落点："
                f"{bond.get('payoff')}；最终状态：{bond.get('final_state')}。")
    for motif in [m for m in (web.get("motifs") or []) if isinstance(m, dict)]:
        plants = [c for c in (motif.get("plant_chapters") or []) if isinstance(c, int)]
        turns = [t for t in (motif.get("turns") or []) if isinstance(t, dict)]
        if _ints_in_range(plants, start, end):
            lines.append(
                f"母题 {motif.get('id')}「{motif.get('name')}」本段埋设"
                + "、".join(f"第{c}章" for c in plants if start <= c <= end)
                + f"：只呈现具体物件/声音/动作，不解释象征。")
        for turn in turns:
            chapter = turn.get("chapter")
            if isinstance(chapter, int) and start <= chapter <= end:
                lines.append(
                    f"母题 {motif.get('id')} 第{chapter}章变奏：{turn.get('form')} → "
                    f"{turn.get('meaning_shift')}（不要直说主题）")
        payoff_chapter = motif.get("payoff_chapter")
        if payoff_chapter in range(start, end + 1):
            lines.append(
                f"母题 {motif.get('id')} 第{payoff_chapter}章收束：{motif.get('payoff')}；"
                f"最终意味：{motif.get('final_meaning')}（保留具体画面，不写主题总结）")
    ending = web.get("ending") if isinstance(web.get("ending"), dict) else {}
    cutoff = ending.get("cutoff_chapter")
    if isinstance(cutoff, int) and start <= cutoff <= end:
        lines.append(
            f"终章（第{cutoff}章）汇聚节点 {ending.get('final_node')}：最后一幅画面"
            f"「{ending.get('final_image')}」；母题 {ending.get('final_motif')} 在此换义。")
    if not lines:
        return []
    lines = lines[:40]
    return ["【StoryWeb v3 · 通用叙事织网｜仅投影当前段义务；未到期真相不可提前写出】", *lines]


def story_web_execution_card(plan: dict | None, start: int, end: int) -> list[str]:
    """章纲/写作作者侧执行卡：与章节 guidance 同源，只多允许已到揭示章的真相。"""
    return story_web_chapter_guidance(plan, start, end, include_spoilers=True)
