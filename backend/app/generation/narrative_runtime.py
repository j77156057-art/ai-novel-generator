"""正文生成时使用的叙事运行时。

角色剧场、酒馆和模拟器的价值在于它们提供了一套约束与状态检查。
这个模块把那套能力变成正文生成器可以自动调用的纯函数。它不读写数据库，
也不会把角色秘密注入 writer prompt。输入和输出都是可序列化字典，方便
``Generation.quality_json`` 保存验收证据。
"""
from __future__ import annotations

import re
from copy import deepcopy
from typing import Any, Iterable

from .dialogue_dynamics import QUOTE_RE as _QUOTE_RE, dialogue_checks, extract_attributed_dialogue


VERSION = "narrative-runtime-v1"
_ACTION_RE = re.compile(r"(?:走|跑|站|坐|抬|转|拿|放|看|听|问|答|拒绝|同意|决定|试图|推开|拔出|躲开|观察|追|离开|来到|进入|退出|写|取出|点头|摇头|沉默|笑|哭)")
_LOC_RE = re.compile(r"(在|来到|进入|走进|离开|返回|回到|前往|走到|跑到|赶到|抵达)([\u4e00-\u9fffA-Za-z0-9·]{2,20})")
# 静态介词后的身体部位、方位和动作不构成转场。优先匹配作者指定的地名。
_PLACE_RE = re.compile(
    r"^[\u4e00-\u9fffA-Za-z0-9·]{0,8}?(?:车站|公交站|站台|机场|码头|候船室|车厢|"
    r"客厅|厨房|卧室|书房|房间|教室|档案室|办公室|会议室|医院|学校|警局|"
    r"旅馆|酒店|餐厅|酒馆|天台|屋顶|城门|广场|河岸|山谷|森林|山洞|渡口)"
)



class NarrativeRuntimeBlocked(RuntimeError):
    """作者显式标为强制的故事卡规则未通过，正文保持未保存。"""

    def __init__(self, report: dict[str, Any], *, segment_no: int, label: str):
        self.report = report or {}
        self.segment_no = int(segment_no)
        self.label = label or f"段{segment_no}"
        count = int(self.report.get("hard_violation_count") or 0)
        super().__init__(
            f"第 {self.segment_no} 段（{self.label}）没有保存："
            f"强制设定卡规则仍有 {count} 条冲突"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "blocked",
            "blocked_by": "narrative_runtime",
            "segment_no": self.segment_no,
            "chapter_label": self.label,
            "narrative_runtime": self.report,
        }


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        return "、".join(_text(x) for x in value if _text(x))
    return str(value).strip()


def _items(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, dict):
        return [f"{k}：{_text(v)}" for k, v in value.items() if _text(v)]
    return [_text(x) for x in value if _text(x)]


def _lines(value: Any) -> list[str]:
    return [line.strip() for item in _items(value) for line in item.splitlines() if line.strip()]


def message_key(text: str) -> str:
    """只消除分行和句号的差异，保留疑问、否定和消息的原始写法。"""
    return text.strip().removesuffix("。").strip()


def knowledge(known, unknown):
    """旧版在「本人已知」中逐行写未知项。先分开，再送给角色和写手。"""
    allowed, restricted = [], _lines(unknown)
    for line in _lines(known):
        mark = re.match(r"未知\s*[:：]\s*(.*)", line)
        if not mark:
            allowed.append(line)
        elif mark[1]:
            restricted.append(mark[1])
    # 冲突时先保留限制，之后由有来源的正文知情记录解除。
    denied = {message_key(v) for v in restricted}
    return ([v for v in dict.fromkeys(allowed) if message_key(v) not in denied], list(dict.fromkeys(restricted)))


def _first(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value not in (None, "", [], {}):
            return value
    return ""


def public_fields(value: Any, depth=0) -> Any:
    """过滤嵌套声纹、关系和状态中的导演字段，不能先把整个字典转成字符串。"""
    if depth >= 6:
        return None
    if isinstance(value, dict):
        return {k: public_fields(v, depth + 1) for k, v in value.items()
                if not re.search(r"secret|private|hidden|director|私密|秘密|隐藏|幕后|主持人|未选选项", str(k), re.I)}
    if isinstance(value, (list, tuple, set)):
        return [public_fields(v, depth + 1) for v in value]
    return value


def _public_character(card: Any) -> dict[str, Any]:
    """投影角色卡，过滤 secret/private/hidden 等只供导演使用的字段。"""
    if isinstance(card, str):
        return {"name": card}
    if not isinstance(card, dict):
        return {}
    card = public_fields(card)
    name = _text(_first(card, "name", "姓名", "角色名", "人物"))
    if not name:
        return {}
    persona = card.get("persona") if isinstance(card.get("persona"), dict) else {}
    profile = card.get("card") if isinstance(card.get("card"), dict) else {}
    voice = (_first(persona, "说话方式", "speech") or _first(card, "voice", "声纹", "speech", "说话方式")
             or profile.get("声纹"))
    if not isinstance(voice, dict):
        voice = {"style": _text(voice)} if voice else {}
    identity = profile.get("身份") if isinstance(profile.get("身份"), dict) else {}
    known, unknown = knowledge(
        _first(card, "known_facts", "knowledge", "已知信息") or persona.get("已知信息"),
        _first(card, "forbidden_knowledge", "未知信息", "不可知") or persona.get("未知信息"),
    )
    return {
        "name": name,
        "identity": _text(_first(card, "identity", "身份") or identity.get("身份职业")),
        "personality": _text(_first(card, "personality", "性格", "traits", "特性")
                             or _first(persona, "行为倾向", "性格") or voice.get("语气底色")),
        "motivation": _text(_first(card, "motivation", "动机", "核心动机") or _first(persona, "动机", "核心动机")),
        "current_goal": _text(_first(card, "current_goal", "goal", "当前目标", "目标") or persona.get("当前目标")),
        "boundary": _items(_first(persona, "性格底线") or _first(card, "boundary", "boundaries", "底线", "禁忌")),
        "voice": deepcopy(voice),
        "sample_lines": _lines(_first(card, "sample_lines", "台词示例", "代表台词") or persona.get("台词示例"))[:3],
        "relationships": deepcopy(_first(card, "relationships", "关系", "关系网") or profile.get("关系") or {}),
        "recent_actions": _items(_first(card, "recent_actions", "recent", "近期行动") or persona.get("关键经历")),
        "state": deepcopy(_first(card, "state", "状态") or {}),
        "known_facts": known,
        "belief": _text(_first(card, "belief", "个人猜测", "误判") or persona.get("个人猜测")),
        "forbidden_knowledge": unknown,
    }


def complete_character(card, base):
    """按字段合并，作者本次写下的非空值优先。稀疏设定卡不能擦掉角色原有的个性。"""
    result = _public_character(base)
    for key, value in _public_character(card).items():
        if not value or (isinstance(value, dict) and not any(value.values())):
            continue
        result[key] = value
    return result


def build_narrative_runtime_context(
    *,
    character_cards: Iterable[Any] | None = None,
    plot_bible: Any = None,
    scene: dict[str, Any] | None = None,
    continuity: dict[str, Any] | None = None,
    outline: Any = None,
    story_cards: Iterable[Any] | None = None,
    kg_state: Any = None,
    prior_summary: Any = None,
    world_state: Any = None,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成正文 writer 可用的公开运行时上下文。

    ``plot_bible`` 和各类卡片的字段名在历史项目里并不统一，因此这里接受
    中英文别名。没有提供的内容保持为空，不虚构角色或事实。
    """
    cards = [_public_character(c) for c in (character_cards or [])]
    cards = [c for c in cards if c]
    raw_scene = public_fields(dict(scene or {}))
    scene_public = {
        "place": _text(_first(raw_scene, "place", "地点", "location")),
        "time": _text(_first(raw_scene, "time", "时间", "时刻")),
        "known_facts": _items(_first(raw_scene, "known_facts", "facts", "已知事实")),
        "objects": _items(_first(raw_scene, "objects", "道具", "物品")),
        "active_conflicts": _items(_first(raw_scene, "active_conflicts", "conflicts", "当前冲突")),
        "allowed_characters": _items(_first(raw_scene, "allowed_characters", "cast", "出场人物")),
        "allowed_places": _items(_first(raw_scene, "allowed_places", "locations", "可用地点")),
        "previous_place": _text(_first(raw_scene, "previous_place", "上一地点")),
        "previous_time": _text(_first(raw_scene, "previous_time", "上一时间")),
    }
    public_cards = []
    for card in story_cards or []:
        if not isinstance(card, dict):
            continue
        item = public_fields(card)
        if item:
            public_cards.append(item)
    return {
        "version": VERSION,
        "characters": cards,
        "scene": scene_public,
        "plot_bible": _text(public_fields(plot_bible)),
        "outline": deepcopy(outline),
        "continuity": deepcopy(continuity or {}),
        "story_cards": public_cards,
        "world_state": public_fields(world_state or {}),
        "kg_state": deepcopy(kg_state),
        "prior_summary": deepcopy(prior_summary),
        "rules": {
            "no_ooc": True,
            "no_repeated_dialogue": True,
            "no_personality_collision": True,
            "knowledge_boundary": True,
            "agency": True,
            "card_consistency": True,
            **(rules or {}),
        },
    }


def _result(status: str = "pass", *, score: float = 1.0,
            reasons: list[str] | None = None, evidence: list[Any] | None = None,
            **extra: Any) -> dict[str, Any]:
    return {"status": status, "score": round(max(0.0, min(1.0, score)), 3),
            "reasons": list(reasons or []), "evidence": list(evidence or []), **extra}


def _ooc_check(text: str, characters: list[dict[str, Any]]) -> dict[str, Any]:
    reasons, evidence = [], []
    sentences = [part.strip() for part in re.split(r"(?<=[。！？!?\n])", text or "") if part.strip()]
    for card in characters:
        name = card["name"]
        for boundary in card.get("boundary") or []:
            clean = re.sub(r"^(不|绝不|不会|不能|禁止|从不)\s*", "", boundary).strip()
            if not clean:
                continue
            named_sentences = [sentence for sentence in sentences if name in sentence]
            if re.match(r"^(不|绝不|不会|不能|禁止|从不)", boundary) and re.search(r"杀|处决", clean):
                direct_action = re.compile(
                    re.escape(name) + r"[^。！？!?\n]{0,32}(?:杀|刺死|弄死|处决)"
                )
                if any(direct_action.search(sentence) for sentence in named_sentences):
                    reasons.append(f"{name} 的底线“{boundary}”可能被违反")
                    evidence.append({"character": name, "boundary": boundary})
            elif boundary.startswith("避免") and any(clean in sentence for sentence in named_sentences):
                reasons.append(f"{name} 的行为触及禁忌“{boundary}”")
                evidence.append({"character": name, "boundary": boundary})
    return _result("repair" if reasons else "pass", score=0.35 if reasons else 1.0,
                   reasons=reasons, evidence=evidence)


def _scene_check(text: str, scene: dict[str, Any]) -> dict[str, Any]:
    reasons, evidence = [], []
    place = scene.get("place") or ""
    allowed = set(scene.get("allowed_places") or [])
    known = sorted(filter(None, allowed | {place}), key=len, reverse=True)
    locations = []
    jumps = []
    narration = _QUOTE_RE.sub(" ", text or "")
    last_end = 0
    for match in _LOC_RE.finditer(narration):
        verb, tail = match.groups()
        location = next((name for name in known if tail.startswith(name)), "")
        if not location:
            found = _PLACE_RE.match(tail)
            if found:
                location = found.group()
            elif verb != "在" and len(tail) <= 6:
                location = tail
        if not location:
            continue
        if (locations and locations[-1] != location and verb == "在"
                and not re.search(r"离开|来到|进入|走进|返回|回到|前往|走到|跑到|抵达|赶到",
                                  narration[last_end:match.start()])):
            jumps.append([locations[-1], location])
        locations.append(location)
        last_end = match.start(2) + len(location)
    if allowed:
        unknown = [x for x in locations if x not in allowed and x != place]
        if unknown:
            reasons.append("正文引入了场景契约之外的地点")
            evidence.append({"unknown_places": unknown})
    conflict = scene.get("continuity_conflicts") or []
    if conflict:
        reasons.extend(_items(conflict))
        evidence.append({"declared_conflicts": _items(conflict)})
    # 同一段没有移动语义却连续锁定两个地点，通常是场景跳变。
    if jumps:
        reasons.append("同一场景出现多个地点但没有移动承接")
        evidence.append({"locations": jumps[0]})
    return _result("repair" if reasons else "pass", score=0.4 if reasons else 1.0,
                   reasons=reasons, evidence=evidence, place=place, locations=locations)


def _dialogue_check(text: str, prior_texts: Iterable[str]) -> dict[str, Any]:
    quotes = [m.group(1).strip() for m in _QUOTE_RE.finditer(text or "")]
    prior_quotes = []
    for prior in prior_texts or []:
        prior_quotes.extend(m.group(1).strip() for m in _QUOTE_RE.finditer(prior or ""))
    duplicates = []
    duplicate_norms: set[str] = set()
    seen: set[str] = set()
    for quote in quotes:
        norm = re.sub(r"\s+", "", quote)
        if len(norm) >= 3 and (norm in seen or norm in {re.sub(r"\s+", "", x) for x in prior_quotes}) and norm not in duplicate_norms:
            duplicates.append(quote)
            duplicate_norms.add(norm)
        seen.add(norm)
    return _result("repair" if duplicates else "pass", score=0.35 if duplicates else 1.0,
                   reasons=["发现重复对白"] if duplicates else [],
                   evidence=[{"quote": q} for q in duplicates],
                   duplicate_count=len(duplicates), quote_count=len(quotes),
                   quote_chars=sum(map(len, quotes)))


def _knowledge_check(text: str, characters: list[dict[str, Any]]) -> dict[str, Any]:
    leaks = []
    names = [c["name"] for c in characters]
    turns = None
    for card in characters:
        name = card["name"]
        _, unknown = knowledge(card.get("known_facts"), card.get("forbidden_knowledge"))
        for fact in dict.fromkeys(map(message_key, unknown)):
            if not fact or fact not in text or name not in text:
                continue
            if turns is None:
                turns = extract_attributed_dialogue(text, names, include_addressee=True)
            # 不能把知情者的发言或旁白算作另一个人的知识。只认明确归属的断言。
            reveals = [t for t in turns if fact in t["quote"] and not re.search(
                r"[?？]|不知道|不清楚|没听说|不知情|假如|要是|如果|到底是谁", t["quote"])]
            learned = min((t["end"] for t in reveals if t["listener"] == name), default=len(text) + 1)
            used = any(t["speaker"] == name and t["start"] < learned for t in reveals)
            if not used:
                # 叙述必须把本人、知情动作和消息连起来。引号内的内容绝不借给邻近的人名。
                narration = _QUOTE_RE.sub("\n", text[:learned])
                for sentence in re.split(r"[。！？!?\n；;]", narration):
                    if name not in sentence or fact not in sentence:
                        continue
                    prefix = sentence.split(fact, 1)[0]
                    if name not in prefix:
                        continue
                    action = prefix.rsplit(name, 1)[1]
                    if (len(action) <= 42 and not any(n != name and n in action for n in names)
                            and not re.search(r"并不|没有|没能|尚未|不知|不曾|如果|假如|刚刚得知|才知道", action)
                            and re.search(r"(?:说出|道出|透露|泄露|说破|指出|早就知道|早已知道|清楚|熟知)了?$", action)):
                        used = True
                        break
            if used:
                leaks.append({"character": name, "fact": fact})
    return _result("repair" if leaks else "pass", score=0.3 if leaks else 1.0,
                   reasons=["角色使用了尚未获得的信息"] if leaks else [], evidence=leaks)


def _agency_check(text: str, characters: list[dict[str, Any]]) -> dict[str, Any]:
    missing = []
    sentences = [part.strip() for part in re.split(r"(?<=[。！？!?\n])", text or "") if part.strip()]
    for card in characters:
        if not (card.get("current_goal") or card.get("motivation")):
            continue
        character_sentences = [sentence for sentence in sentences if card["name"] in sentence]
        if character_sentences and not any(_ACTION_RE.search(sentence) for sentence in character_sentences):
            missing.append(card["name"])
    return _result("warn" if missing else "pass", score=0.65 if missing else 1.0,
                   reasons=["角色出场但没有可见的自主行动或选择"] if missing else [],
                   evidence=[{"character": x} for x in missing])


def _cards_check(text: str, cards: list[dict[str, Any]]) -> dict[str, Any]:
    violations = []
    blocking = []
    for card in cards:
        for key in ("must_not", "forbidden", "禁止"):
            for value in _items(card.get(key)):
                if value and (value in text or ("毁" in value and "信" in value and "毁" in text and "信" in text)):
                    item = {"card": card.get("name") or card.get("id"), "rule": value}
                    violations.append(item)
                    if card.get("strict"):
                        blocking.append(item)
        # 必须出现的卡牌只在该卡明确标为 active 时验收。全书卡片会跨越
        # 多章存在，单段正文没有提到它不能算冲突。
        if card.get("active") or card.get("当前生效"):
            for key in ("must_include", "required", "必须"):
                values = _items(card.get(key))
                if values and not any(value in text for value in values):
                    item = {"card": card.get("name") or card.get("id"), "missing": values}
                    violations.append(item)
                    if card.get("strict"):
                        blocking.append(item)
    return _result("repair" if violations else "pass", score=0.35 if violations else 1.0,
                   reasons=["剧情卡或道具卡与正文状态冲突"] if violations else [],
                   evidence=violations, blocking_evidence=blocking)


def check_narrative_runtime(text: str, context: dict[str, Any] | None = None,
                            prior_texts: Iterable[str] | None = None) -> dict[str, Any]:
    """对候选正文做写后验收，返回稳定的可落库报告。"""
    ctx = context or build_narrative_runtime_context()
    chars = ctx.get("characters") or []
    rhythm, collision = dialogue_checks(text or "", chars)
    checks = {
        "ooc": _ooc_check(text or "", chars),
        "scene_continuity": _scene_check(text or "", ctx.get("scene") or {}),
        "dialogue_repetition": _dialogue_check(text or "", prior_texts or []),
        # This is intentionally a warning layer. Literary texture needs a
        # model/editor decision, while hard continuity violations remain in
        # the repair checks above.
        "dialogue_humanity": rhythm,
        "personality_collision": collision,
        "knowledge_boundary": _knowledge_check(text or "", chars),
        "agency": _agency_check(text or "", chars),
        "cards": _cards_check(text or "", ctx.get("story_cards") or []),
    }
    repair_reasons = [r for check in checks.values() for r in check.get("reasons", [])]
    blocking_evidence = [
        item for check in checks.values() for item in check.get("blocking_evidence", [])
    ]
    repair_count = sum(check.get("status") == "repair" for check in checks.values())
    status = "repair" if repair_count else ("warn" if any(c.get("status") == "warn" for c in checks.values()) else "pass")
    return {"version": VERSION, "status": status, "checks": checks,
            "repair_reasons": repair_reasons[:20],
            "evidence": [e for check in checks.values() for e in check.get("evidence", [])][:40],
            "blocking_evidence": blocking_evidence[:20],
            "hard_violation_count": len(blocking_evidence),
            "summary": {"repair_count": repair_count, "warning_count": sum(c.get("status") == "warn" for c in checks.values()),
                        "checked_characters": len(chars), "text_chars": len(text or "")}}


def run_narrative_runtime(text: str, context: dict[str, Any] | None = None,
                          prior_texts: Iterable[str] | None = None, *, mode: str = "report") -> dict[str, Any]:
    """兼容正文生成器的入口。mode 为 report/rewrite/block，报告本身始终完整返回。"""
    if mode not in {"report", "rewrite", "block"}:
        raise ValueError("mode must be report, rewrite or block")
    report = check_narrative_runtime(text, context, prior_texts)
    report["mode"] = mode
    # Heuristics such as OOC or location wording remain review findings. A hard
    # block requires an explicit strict rule authored in a story card.
    report["blocked"] = mode == "block" and bool(report.get("hard_violation_count"))
    return report


def build_repair_instruction(report: dict[str, Any]) -> str:
    reasons = report.get("repair_reasons") or []
    if not reasons:
        return ""
    return "只做局部修复，保持事件顺序、人物目标、地点和结尾不变。修复以下问题：" + "；".join(reasons[:8])


def render_narrative_runtime_prompt(context: dict[str, Any] | None = None) -> str:
    """将运行时约束渲染成 writer 可直接拼接的提示词块。

    这里只输出公开信息，角色 secret/private 字段即使意外存在也不会进入提示词。
    """
    ctx = context or build_narrative_runtime_context()
    lines = ["【叙事运行时约束】"]
    for card in ctx.get("characters") or []:
        name = card.get("name") or ""
        if not name:
            continue
        bits = []
        if card.get("motivation"):
            bits.append("动机=" + _text(card["motivation"]))
        if card.get("current_goal"):
            bits.append("当前目标=" + _text(card["current_goal"]))
        voice = card.get("voice") or {}
        if voice:
            bits.append("声纹=" + _text(_first(voice, "style", "风格", "语气", "tone")))
            tics = _items(_first(voice, "口头禅", "tics", "习惯用语"))
            if tics:
                bits.append("习惯用语=" + "、".join(tics[:3]))
        if card.get("boundary"):
            bits.append("底线=" + "、".join(card["boundary"][:3]))
        lines.append("- " + name + "：" + "；".join(bits))
    scene = ctx.get("scene") or {}
    for label, key in (("地点", "place"), ("时间", "time"), ("当前冲突", "active_conflicts"), ("道具", "objects")):
        value = scene.get(key)
        if value:
            lines.append(f"- {label}：{_text(value)}")
    state = ctx.get("world_state") or {}
    entities = state.get("entities") if isinstance(state, dict) else []
    if entities:
        lines.append("【结构化世界状态】以下是作者卡片中的当前状态值，事件变更需在正文中有明确因果：")
        for entity in entities[:12]:
            if not isinstance(entity, dict):
                continue
            values = entity.get("state") if isinstance(entity.get("state"), dict) else {}
            if not values:
                continue
            detail = "；".join(f"{key}={_text(value)}" for key, value in list(values.items())[:8])
            lines.append(f"- {entity.get('kind') or '卡片'} · {entity.get('name') or '未命名'}：{detail}")
    lines.append("- 保持角色目标、声纹、知识边界和场景道具连续。角色必须基于自身动机行动，不为替作者推进剧情突然改变性格。")
    return "\n".join(lines)


def should_accept_repair(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """仅当修复后的报告严格改善时采纳，避免模型返修把正文改坏。"""
    rank = {"pass": 0, "warn": 1, "repair": 2, "block": 3}
    b = (rank.get(before.get("status"), 3), len(before.get("repair_reasons") or []))
    a = (rank.get(after.get("status"), 3), len(after.get("repair_reasons") or []))
    if a >= b or after.get("status") not in {"pass", "warn", "repair"}:
        return False
    old, new = before.get("checks", {}), after.get("checks", {})
    for key, check in new.items():
        previous = old.get(key, {})
        if rank.get(check["status"], 3) > rank.get(previous.get("status", "pass"), 3):
            return False
        if key in {"ooc", "knowledge_boundary", "cards", "scene_continuity"}:
            if any(item not in previous.get("evidence", []) for item in check.get("evidence", [])):
                return False
    dialogue = "dialogue_repetition"
    if new.get(dialogue, {}).get("quote_chars", 0) < .85 * old.get(dialogue, {}).get("quote_chars", 0):
        return False
    old_cast = old.get("personality_collision", {}).get("speakers", {})
    new_cast = new.get("personality_collision", {}).get("speakers", {})
    return all(name in new_cast for name in old_cast)


def repair_repeated_dialogue(text: str, report: dict[str, Any]) -> str:
    """小范围确定性修复重复对白，供模型修复失败时的安全兜底。"""
    duplicates = {str(x.get("quote")) for x in (report.get("checks", {}).get("dialogue_repetition", {}).get("evidence") or [])}
    if not duplicates:
        return text
    seen: set[str] = set()
    def replace(match: re.Match[str]) -> str:
        quote = match.group(1).strip()
        if quote in duplicates and quote in seen:
            return ""
        seen.add(quote)
        return match.group(0)
    return _QUOTE_RE.sub(replace, text or "")


# 简短别名便于 engine 侧延迟导入，也便于第三方插件使用。
build_runtime_context = build_narrative_runtime_context
narrative_runtime_check = check_narrative_runtime
