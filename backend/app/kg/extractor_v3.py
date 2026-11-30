"""v3.0 抽取器：LLM 版软 schema 输出 + schema 漂移防御。

与 v2.6 规则基线（extractor.py RuleBasedExtractor）的关系：
- 规则基线保留（确定性、可离线验证），作为 LLM 不可用时的兜底
- v3.0 的**高质量**抽取走 LLM：输出 EXTRACTION_SCHEMA 软 schema（含 SVO triplet、
  arc/secrets/state_changes/foreshadows），落 v3.0 的 9 张表
- schema 漂移防御（LLM 输出字段名不一致的兜底归一）在本模块 normalize_extraction

批抽策略见 batch.py：分段落库后入队，worker 一次抽 5 段合并（省 50% LLM 调用）。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

# —— 软 schema 的字段别名表（schema 漂移防御）——
# LLM 输出字段名不一致时（entities↔characters、from↔source、name↔canonical_name），
# 在归一阶段把别名映射回规范字段。这是**兜底**而非**依赖**：normalize 后仍缺键的
# 字段按类型默认值处理（list→[] / str→"" / int→None），不阻塞落库。
_FIELD_ALIASES = {
    "entities": ("entities", "characters", "人物", "实体"),
    "relations": ("relations", "relationships", "关系"),
    "events": ("events", "事件"),
    "event_links": ("event_links", "eventLinks", "causality", "因果链", "事件链"),
    "entity_knowledge": ("entity_knowledge", "entityKnowledge", "knowledge", "情报", "人物情报"),
    "state_changes": ("state_changes", "stateChanges", "character_states", "状态变化"),
    "foreshadows": ("foreshadows", "伏笔"),
}
# entity 字段别名
_ENTITY_ALIASES = {
    "kind": ("kind", "type", "类型"),
    "canonical_name": ("canonical_name", "name", "名字", "名称"),
    "aliases": ("aliases", "alias", "别名"),
    "attrs": ("attrs", "attributes", "properties", "属性"),
}
# relation 字段别名
_RELATION_ALIASES = {
    "from": ("from", "source", "a", "from_name", "主体"),
    "to": ("to", "target", "b", "to_name", "客体"),
    "rel_type": ("rel_type", "type", "relation", "关系类型"),
    "strength": ("strength", "weight", "强度"),
}
# event 字段别名
_EVENT_ALIASES = {
    "sequence": ("sequence", "seq", "序号"),
    # segment = 事件所属段号（批抽一次吃多段，落库按它归属；旧行为一律记批首段）
    "segment": ("segment", "seg", "segment_no", "段号"),
    "chapter": ("chapter", "chapter_no", "章"),
    "event_type": ("event_type", "type", "类型"),
    "summary": ("summary", "desc", "描述", "svo", "svo_triplet"),
    "subject": ("subject", "from", "主体"),
    "verb": ("verb", "action", "动作"),
    "object": ("object", "to", "客体"),
    "location": ("location", "place", "地点"),
    "in_story_date": ("in_story_date", "date", "story_date", "故事内时间"),
}
# state_change 字段别名
_STATE_ALIASES = {
    "character": ("character", "name", "角色"),
    "state_type": ("state_type", "type", "类型"),
    "new_value": ("new_value", "value", "新值"),
}
# foreshadow 字段别名
_FORESHADOW_ALIASES = {
    "name": ("name", "title", "名称"),
    "status": ("status", "state", "状态"),
    "planted_chapter": ("planted_chapter", "planted", "埋下章"),
    "planned_payoff_chapter": ("planned_payoff_chapter", "planned_payoff", "计划回收章"),
}
# event_link 字段别名
_EVENT_LINK_ALIASES = {
    "from_sequence": ("from_sequence", "from_seq", "from", "from_event", "源事件"),
    "to_sequence": ("to_sequence", "to_seq", "to", "to_event", "目标事件"),
    "link_type": ("link_type", "type", "关系", "link"),
}
# entity_knowledge 字段别名
_KNOWLEDGE_ALIASES = {
    "character": ("character", "entity", "角色", "name"),
    "knows": ("knows", "known", "fact", "known_entity", "知道"),
    "known_kind": ("known_kind", "kind", "类型"),
    "learned_at_sequence": ("learned_at_sequence", "learned_at", "learned_at_seq", "learned_at_event", "学到于"),
}

# 合法取值域（抽取结果超域值丢弃/归一，防 LLM 幻觉）
VALID_ENTITY_KINDS = {"character", "location", "faction", "item", "worldrule", "power_system"}
VALID_REL_TYPES = {
    "ally", "enemy", "mentor", "subordinate", "romantic", "belongs_to", "located_at", "owns",
    "holds",
    # 亲属类（2026-11-08 扩容）：原先 family/sibling/brother 等 151 条被 rejected，
    # 角色卡的「身份社会关系」需要这些边。语义：from → to 表示「from 是 to 的 X」。
    # 细分值原样保留；通用词 sister/brother 在归一阶段降为 sibling（不猜长幼），
    # parent/child 本身已是不分性别的通用值，无需再降。
    "father", "mother", "elder_brother", "younger_brother", "elder_sister", "younger_sister",
    "son", "daughter", "kin", "sister", "brother", "parent", "child", "sibling",
}

#: 通用亲属词 → 落库归一值。长幼不明时不许猜，统一落 sibling。
_GENERIC_KINSHIP = {"sister": "sibling", "brother": "sibling", "sibling": "sibling"}

#: character 名字的后置过滤（2026-11-19）。
#: LLM 容易把描述性短语、量词短语、复数集合写成角色名，实测项目 6 的 1939 个
#: character 实体里约 300 个属于这类。这里只拦 **明确的非人名形态**；
#: 「林悠然的父/父亲」这类亲属描述是实体解析的合法输入，必须保留。
_KINSHIP_TAILS = (
    "父亲", "母亲", "爸爸", "妈妈", "爹", "娘", "父", "母",
    "爷爷", "奶奶", "外公", "外婆", "哥哥", "弟弟", "姐姐", "妹妹",
    "儿子", "女儿", "夫人", "妻子", "丈夫", "师父", "师傅", "老师", "妻", "夫",
)
#: 纯泛称/身份词：**整名完全相等**才拦。「王侍卫」「陈府尹」这类姓+身份是
#: 合法指代，不能按后缀误杀。
_GENERIC_ROLE_WORDS = frozenset({
    "男子", "女子", "老者", "青年", "少年", "修士", "乘客", "众人", "人们",
    "家伙", "东西", "仆人", "属下", "成员", "手下", "弟子", "走狗", "喽啰", "随从",
    "文员", "侍卫", "路人", "散修", "门人", "二人", "三人", "一人",
    # 职业/身份泛称（项目 6 参考语料实测：医生/警察/护士 被当成 character）
    "医生", "大夫", "警察", "护士", "病人", "患者", "记者", "队长", "司机",
    "出租车司机", "老师", "学生", "律师", "保安", "店员", "老板", "经理",
    "主管", "组长", "主任", "服务员", "快递员", "外卖员", "保洁", "护工",
})
#: 明确的物件名：LLM 偶尔会把它们写成 character（银票/手机/快递车…）。
#: 只做**整名相等**判断，「赤霄剑」这类带修饰的物件交给提示词判 kind。
_GENERIC_OBJECT_WORDS = frozenset({
    "银票", "飞剑", "丹药", "手机", "电脑", "快递车", "出租车",
    "法器", "法宝", "灵器", "神器",
})
#: 量词短语判据：数量词 + 量词（一名/三个/两人/数名…）。
#: 不能只看首字是不是数量词——「万」「全」「那」也是真实姓氏
#: （万天明、全冠清），必须要求第二个字是量词才拦。
_QUANTIFIER_CHARS = set("一二三四五六七八九十百千万亿两几数")
_MEASURE_WORDS = set("个名位只群批队件条张些人户家间座把匹头支棵员")
#: 多字集合前缀（按整词匹配，避免误伤单字姓氏）。
_COLLECTIVE_PREFIXES = (
    "众多", "各种", "那些", "这些", "每个", "某个", "某些", "所有",
    "一群", "一批", "一堆", "若干", "众位", "诸位",
)


def _character_name_reject_reason(name: str) -> str | None:
    """character 名明显不是人名的形态判据；返回 None 表示保留。"""
    if len(name) > 10:
        return "too_long"
    if any(c.isdigit() for c in name):
        return "digit"
    if any(c in "“”‘’\"'「」『』" for c in name):
        return "quote"
    if "们" in name or "等" in name:
        return "plural"
    if "的" in name and not name.endswith(_KINSHIP_TAILS):
        return "descriptive"
    if name in _GENERIC_ROLE_WORDS:
        return "generic_role"
    if name in _GENERIC_OBJECT_WORDS:
        return "generic_object"
    if name.startswith(_COLLECTIVE_PREFIXES):
        return "quantifier_prefix"
    if len(name) >= 2 and name[0] in _QUANTIFIER_CHARS and name[1] in _MEASURE_WORDS:
        return "quantifier_prefix"
    if len(name) > 6 and any(c in name for c in "和与及、，"):
        return "compound"
    if any(c.isascii() and c.isalnum() for c in name):
        return "ascii"
    return None


#: 细分亲属称谓 → 原文中能支撑该称谓的说法（命中任一即算有依据）。
#: 用于「原文称谓校验」：证据句里找不到对应说法就降级，避免把「妹妹」写成 daughter。
_KINSHIP_EVIDENCE = {
    "father": ("父亲", "爹", "父", "爸"),
    "mother": ("母亲", "娘", "母", "妈"),
    "elder_brother": ("哥哥", "兄长", "大哥", "兄"),
    "younger_brother": ("弟弟", "小弟", "弟"),
    "elder_sister": ("姐姐", "大姐", "姊"),
    "younger_sister": ("妹妹", "小妹", "妹"),
    "son": ("儿子", "长子", "次子", "子嗣"),
    "daughter": ("女儿", "闺女", "长女", "次女"),
}

#: 细分称谓找不到原文依据时的降级目标：兄弟/姐妹 → sibling，父母/子女 → kin。
_KINSHIP_FALLBACK = {
    "father": "kin", "mother": "kin", "son": "kin", "daughter": "kin",
    "elder_brother": "sibling", "younger_brother": "sibling",
    "elder_sister": "sibling", "younger_sister": "sibling",
}

#: 关系枚举别名：holds/hold 一律并入 owns（持有者 → 被持有物）。
_REL_TYPE_ALIASES = {"holds": "owns", "hold": "owns"}

#: 原文里能支撑「持有」的动词；用于 owns 方向冲突时以触发句为准。
_OWN_VERBS = ("拿", "持", "握", "攥", "拎", "收", "取", "带", "用", "买", "得", "佩")

#: attrs 里的占位值，不当作真实的持有者。
_ATTR_PLACEHOLDER = {"无", "未提及", "未知", "none", "unknown", "n/a"}

VALID_EVENT_TYPES = {
    "incident", "revelation", "foreshadow_plant", "foreshadow_payoff", "death",
    "romance_milestone", "battle", "decision", "time_marker",
}
VALID_EVENT_LINK_TYPES = {"caused_by", "causes", "follows", "resolves", "reverses", "parallel"}
VALID_KNOWN_KINDS = {"entity", "event", "secret"}
VALID_STATE_TYPES = {"location", "injury", "mood", "goal", "inventory", "alive"}
VALID_FORESHADOW_STATUS = {"planted", "developing", "paid_off", "dropped", "expired"}


def _pick(d: dict, aliases: tuple) -> object | None:
    """按别名顺序取第一个存在的键值（字段漂移归一）。"""
    if not isinstance(d, dict):
        return None
    for a in aliases:
        if a in d:
            return d[a]
    return None


def _as_list(v) -> list:
    if isinstance(v, list):
        return v
    if v is None:
        return []
    return [v]


def _as_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    return str(v).strip()


def _as_int(v) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _as_float(v, default: float) -> float:
    try:
        f = float(v)
        return max(0.0, min(1.0, f))
    except (TypeError, ValueError):
        return default


#: 抽取失败标记键。`normalize_extraction` 在「LLM 调用失败 / 响应不可解析」时
#: 额外写入本键（值为失败原因）；**真实的「这一段确实没有实体」不写本键**。
#: 调用方（batch_worker）据此把这一批判 failed——否则空骨架会被记成
#: 「抽了但没有」，把一次抽取失败伪装成一次成功。
ERROR_FIELD = "_error"


def _mark_error(out: dict, error: str | None) -> dict:
    if error:
        out[ERROR_FIELD] = str(error)[:300]
    return out


def normalize_extraction(raw: dict, *, error: str | None = None) -> dict:
    """schema 漂移防御：把 LLM 原始输出归一成规范软 schema。

    - 字段名别名映射（entities↔characters、from↔source…）
    - 非法枚举值**不再静默丢**：保留到 `rejected`（含 stage/reason/原始值），
      entities 里非法 kind 的条目也保留一份原始内容；events 里非法 event_type
      归一为 incident，但保留 raw_event_type
    - strength 截断到 [0,1]
    - 缺键字段按类型默认值兜底（不阻塞落库）
    """
    if not isinstance(raw, dict):
        return _mark_error({"entities": [], "relations": [], "events": [],
                            "event_links": [], "entity_knowledge": [],
                            "state_changes": [], "foreshadows": [], "rejected": [],
                            "downgraded": [], "conflicts": []}, error)

    out = {
        "entities": [],
        "relations": [],
        "events": [],
        "event_links": [],
        "entity_knowledge": [],
        "state_changes": [],
        "foreshadows": [],
        #: 非法枚举值的落盘出口。调用方写 JSONL 即可查询（见 experiments 的
        #: kg_build.py：每批把 rejected 追加到 rejects.jsonl，字段 chapter/reason）。
        "rejected": [],
        #: 亲属称谓降级记录（细分称谓在原文找不到依据 → sibling/kin），
        #: 与 rejected 分开，避免把「降级」误算成「丢弃」。
        "downgraded": [],
        #: 方向冲突记录（owns 与 attrs.held_by 不一致时的修正/告警）。
        "conflicts": [],
    }

    # —— entities ——
    for e in _as_list(_pick(raw, _FIELD_ALIASES["entities"])):
        if not isinstance(e, dict):
            continue
        kind = _as_str(_pick(e, _ENTITY_ALIASES["kind"])) or "character"
        name = _as_str(_pick(e, _ENTITY_ALIASES["canonical_name"]))
        if kind not in VALID_ENTITY_KINDS:
            # 保留 + 记录：不再静默丢。原始 kind 与名字都进 rejected，便于回捞。
            out["rejected"].append({"stage": "entity", "reason": "invalid_kind",
                                    "raw_kind": kind, "name": name,
                                    "raw": e})
            continue
        if not name or len(name) > 128:
            continue
        # character 名字后置过滤：描述短语/量词/复数/数字/引号不进 kg_entities。
        # 保留 rejected 证据，便于统计模型漂移；不静默丢。
        if kind == "character":
            reason = _character_name_reject_reason(name)
            if reason:
                out["rejected"].append({
                    "stage": "entity",
                    "reason": f"character_name_{reason}",
                    "name": name,
                    "raw": e,
                })
                continue
        aliases = [_as_str(a) for a in _as_list(_pick(e, _ENTITY_ALIASES["aliases"])) if _as_str(a)]
        attrs = _pick(e, _ENTITY_ALIASES["attrs"])
        out["entities"].append({
            "kind": kind,
            "canonical_name": name,
            "aliases": aliases[:10],
            "attrs": attrs if isinstance(attrs, dict) else {},
        })

    # —— relations ——
    for r in _as_list(_pick(raw, _FIELD_ALIASES["relations"])):
        if not isinstance(r, dict):
            continue
        a = _as_str(_pick(r, _RELATION_ALIASES["from"]))
        b = _as_str(_pick(r, _RELATION_ALIASES["to"]))
        rt = _as_str(_pick(r, _RELATION_ALIASES["rel_type"]))
        if not a or not b:
            # 主体/客体缺失不是枚举问题，属结构性无效，仍按原样丢弃。
            continue
        # holds/hold 并入 owns（持有者 → 被持有物），再校验取值域。
        rt = _REL_TYPE_ALIASES.get(rt, rt)
        if rt not in VALID_REL_TYPES:
            # 非法关系类型：保留 + 记录（含两端），便于事后回捞与统计漂移分布。
            out["rejected"].append({"stage": "relation", "reason": "invalid_rel_type",
                                    "raw_rel_type": rt, "from": a, "to": b, "raw": r})
            continue
        if a == b:
            continue
        # 通用亲属词归一：sister/brother 不猜长幼，落 sibling。
        rt = _GENERIC_KINSHIP.get(rt, rt)
        out["relations"].append({
            "from": a, "to": b, "rel_type": rt,
            "strength": _as_float(_pick(r, _RELATION_ALIASES["strength"]), 0.5),
        })

    # —— events ——
    for ev in _as_list(_pick(raw, _FIELD_ALIASES["events"])):
        if not isinstance(ev, dict):
            continue
        et = _as_str(_pick(ev, _EVENT_ALIASES["event_type"])) or "incident"
        raw_et = None
        if et not in VALID_EVENT_TYPES:
            # 非法 event_type：归一为 incident 以便落库，但保留原始值并记录，
            # 避免「模型总写 battle_scene 而系统永远只看到 incident」这种静默漂移。
            raw_et = et
            out["rejected"].append({"stage": "event", "reason": "invalid_event_type",
                                    "raw_event_type": et,
                                    "summary": _as_str(_pick(ev, _EVENT_ALIASES["summary"]))[:200],
                                    "raw": ev})
            et = "incident"
        summary = _as_str(_pick(ev, _EVENT_ALIASES["summary"]))
        item = {
            "sequence": _as_int(_pick(ev, _EVENT_ALIASES["sequence"])),  # 批内序号，供 links/knowledge 引用
            "segment": _as_int(_pick(ev, _EVENT_ALIASES["segment"])),
            "chapter": _as_int(_pick(ev, _EVENT_ALIASES["chapter"])),
            "event_type": et,
            "summary": summary[:500],
            "subject": _as_str(_pick(ev, _EVENT_ALIASES["subject"])),
            "verb": _as_str(_pick(ev, _EVENT_ALIASES["verb"]))[:64],
            "object": _as_str(_pick(ev, _EVENT_ALIASES["object"])),
            "location": _as_str(_pick(ev, _EVENT_ALIASES["location"])),
            "in_story_date": _as_str(_pick(ev, _EVENT_ALIASES["in_story_date"]))[:64],
        }
        if raw_et is not None:
            item["raw_event_type"] = raw_et
        out["events"].append(item)

    # —— state_changes ——
    for s in _as_list(_pick(raw, _FIELD_ALIASES["state_changes"])):
        if not isinstance(s, dict):
            continue
        char = _as_str(_pick(s, _STATE_ALIASES["character"]))
        st = _as_str(_pick(s, _STATE_ALIASES["state_type"]))
        if not char or st not in VALID_STATE_TYPES:
            continue
        out["state_changes"].append({
            "character": char,
            "state_type": st,
            "new_value": _as_str(_pick(s, _STATE_ALIASES["new_value"]))[:500],
        })

    # —— foreshadows ——
    for f in _as_list(_pick(raw, _FIELD_ALIASES["foreshadows"])):
        if not isinstance(f, dict):
            continue
        name = _as_str(_pick(f, _FORESHADOW_ALIASES["name"]))
        if not name or len(name) > 200:
            continue
        status = _as_str(_pick(f, _FORESHADOW_ALIASES["status"])) or "planted"
        if status not in VALID_FORESHADOW_STATUS:
            status = "planted"
        out["foreshadows"].append({
            "name": name,
            "status": status,
            "planted_chapter": _as_int(_pick(f, _FORESHADOW_ALIASES["planted_chapter"])),
            "planned_payoff_chapter": _as_int(_pick(f, _FORESHADOW_ALIASES["planned_payoff_chapter"])),
        })

    # —— event_links（事件因果链，用批内 sequence 引用）——
    for lk in _as_list(_pick(raw, _FIELD_ALIASES["event_links"])):
        if not isinstance(lk, dict):
            continue
        from_seq = _as_int(_pick(lk, _EVENT_LINK_ALIASES["from_sequence"]))
        to_seq = _as_int(_pick(lk, _EVENT_LINK_ALIASES["to_sequence"]))
        lt = _as_str(_pick(lk, _EVENT_LINK_ALIASES["link_type"]))
        if from_seq is None or to_seq is None or from_seq == to_seq:
            continue
        if lt not in VALID_EVENT_LINK_TYPES:
            continue
        out["event_links"].append({
            "from_sequence": from_seq,
            "to_sequence": to_seq,
            "link_type": lt,
        })

    # —— entity_knowledge（人物情报，learned_at_sequence 引用事件）——
    for k in _as_list(_pick(raw, _FIELD_ALIASES["entity_knowledge"])):
        if not isinstance(k, dict):
            continue
        char = _as_str(_pick(k, _KNOWLEDGE_ALIASES["character"]))
        knows = _as_str(_pick(k, _KNOWLEDGE_ALIASES["knows"]))
        if not char or not knows or char == knows:
            continue
        kk = _as_str(_pick(k, _KNOWLEDGE_ALIASES["known_kind"])) or "entity"
        if kk not in VALID_KNOWN_KINDS:
            kk = "entity"
        out["entity_knowledge"].append({
            "character": char,
            "knows": knows,
            "known_kind": kk,
            "learned_at_sequence": _as_int(_pick(k, _KNOWLEDGE_ALIASES["learned_at_sequence"])),
        })

    return _mark_error(out, error)


def _term_in_text(term: str, text: str) -> bool:
    """原文里是否出现该称谓。单字词排除「师父/师兄/师弟/师妹/师母」这类非亲属用法。"""
    idx = text.find(term)
    while idx != -1:
        if len(term) > 1 or idx == 0 or text[idx - 1] != "师":
            return True
        idx = text.find(term, idx + 1)
    return False


def validate_kinship_terms(result: dict, text: str) -> dict:
    """原文称谓校验：细分亲属称谓必须能在原文里找到对应说法。

    找不到就降级——兄弟/姐妹降为 sibling，父母/子女降为 kin，并记入
    result["downgraded"]。用于防「原文写妹妹、模型输出 daughter」这类硬猜。
    """
    if not text:
        return result
    downs = result.setdefault("downgraded", [])
    for r in result.get("relations", []):
        rt = r.get("rel_type")
        terms = _KINSHIP_EVIDENCE.get(rt)
        if not terms:
            continue
        if any(_term_in_text(t, text) for t in terms):
            continue
        fb = _KINSHIP_FALLBACK.get(rt, "kin")
        downs.append({"stage": "relation", "reason": "kinship_term_mismatch",
                      "from": r.get("from"), "to": r.get("to"),
                      "raw_rel_type": rt, "new_rel_type": fb})
        r["rel_type"] = fb
    return result


def _has_possession_sentence(text: str, holder: str, obj: str) -> bool:
    """原文里是否存在「持有者 → 持有动词 → 物件」的句子。"""
    if not text or not holder or not obj:
        return False
    for sent in re.split(r"[。！？!?；;\n]", text):
        if holder in sent and obj in sent and any(v in sent for v in _OWN_VERBS):
            return sent.find(holder) < sent.find(obj)
    return False


def reconcile_owns(result: dict, text: str) -> dict:
    """把 owns 边规整为「持有者 → 被持有物」，并与 attrs.held_by 对账。

    - 方向反了（物/体系 → 人）：直接交换，记 owns_reversed；
    - 起点不是 attrs.held_by：以原文触发句为准改起点（owns_holder_override），
      改不动则保留并记 owns_holder_mismatch。
    """
    kinds = {e["canonical_name"]: e["kind"] for e in result.get("entities", [])}
    held_by = {}
    for e in result.get("entities", []):
        v = (e.get("attrs") or {}).get("held_by")
        if isinstance(v, str) and v.strip() and v.strip().lower() not in _ATTR_PLACEHOLDER:
            held_by[e["canonical_name"]] = v.strip()
    conflicts = result.setdefault("conflicts", [])
    for r in result.get("relations", []):
        if r.get("rel_type") != "owns":
            continue
        f, t = r.get("from"), r.get("to")
        # 1) 物/体系 → 人：几乎必然是反向
        if kinds.get(f) in ("item", "power_system") and kinds.get(t) == "character":
            r["from"], r["to"] = t, f
            conflicts.append({"stage": "relation", "reason": "owns_reversed",
                              "holder": t, "object": f, "action": "swapped"})
            continue
        # 2) from 的 attrs.held_by 正好是 to：反向
        if held_by.get(f) == t:
            r["from"], r["to"] = t, f
            conflicts.append({"stage": "relation", "reason": "owns_reversed",
                              "holder": t, "object": f, "action": "swapped"})
            continue
        # 3) to 是物且有 held_by，但起点不是持有者
        h = held_by.get(t)
        if h and f != h:
            if _has_possession_sentence(text, h, t):
                r["from"] = h
                conflicts.append({"stage": "relation", "reason": "owns_holder_override",
                                  "holder": h, "object": t, "raw_from": f,
                                  "action": "rewritten"})
            else:
                conflicts.append({"stage": "relation", "reason": "owns_holder_mismatch",
                                  "holder": h, "object": t, "raw_from": f,
                                  "action": "kept"})
    return result


# —— LLM 抽取 prompt ——
_EXTRACT_SYSTEM = (
    "你是小说知识图谱抽取器。从给定文本中抽取结构化信息，**只输出 JSON**，"
    "不要任何解释、不要 markdown 代码块标记。\n\n"
    "输出格式（字段名必须严格一致）：\n"
    "{\n"
    '  "entities": [{"kind": "character|location|faction|item|worldrule|power_system", '
    '"canonical_name": "规范名", "aliases": ["别名"], "attrs": {"该 kind 对应的字段": "值"}}],\n'
    '  "relations": [{"from": "主体名", "to": "客体名", "rel_type": '
    '"从下方 rel_type 取值表中选一个", "strength": 0.5}],\n'
    '  "events": [{"sequence": 1, "segment": 1, "chapter": 1, "event_type": "incident|revelation|foreshadow_plant|'
    'foreshadow_payoff|death|romance_milestone|battle|decision|time_marker", '
    '"summary": "SVO 事件描述", "subject": "主体名", "verb": "动作", "object": "客体名", '
    '"location": "地点名", "in_story_date": "故事内时间（如贞观三年秋）"}],\n'
    '  "event_links": [{"from_sequence": 1, "to_sequence": 2, "link_type": '
    '"caused_by|causes|follows|resolves|reverses|parallel"}],\n'
    '  "entity_knowledge": [{"character": "角色名", "knows": "另一角色/地点/事实名", '
    '"known_kind": "entity|event|secret", "learned_at_sequence": 1}],\n'
    '  "state_changes": [{"character": "角色名", "state_type": '
    '"location|injury|mood|goal|inventory|alive", "new_value": "变化后的值"}],\n'
    '  "foreshadows": [{"name": "伏笔名（已在名单里的必须沿用名单原名字）", '
    '"status": "planted|developing|paid_off|dropped", '
    '"planted_chapter": <当前章号>, "planned_payoff_chapter": <文本明确说了才填数字，否则 null>}]\n'
    "}\n\n"
    "规则：\n"
    "- 只抽文本中**确实出现**的实体，不推测、不虚构\n"
    "- character 必须有名字；location/faction/item 用其规范称呼\n"
    "- 没有的类别输出空数组 []\n"
    "【kind 边界（六类固定，不得新增类别）】\n"
    "判定顺序：具体的人 → 具体的物件 → 有成员能整体行动的组织 → 可修炼/可晋级的体系 →"
    "约束所有人的成文规则 → 可出入的具体场所。命中即停，不要六类都给一遍。\n"
    "- character = 具体的个人：有名有姓，或有唯一指代。\n"
    "  是：许七安、魏渊、陈府尹（ch2 姓+官职，指一个人）、临安公主（ch2 唯一指代）。\n"
    "  不是：刑部郎中（ch23 无姓官衔，指谁不唯一）、老爷（ch18 泛称）、我（代词）。\n"
    "  官职与身份只写进 attrs：{\"office\": \"刑部郎中\", \"office_type\": \"职官\"}；\n"
    "  office_type 只能是「职官」「散衔」「泛称」三者之一。\n"
    "  人物弧光 / 当前目标 / 秘密写进 attrs 的 arc / current_goal / secrets；"
    "这三个键**只属于 character**，其它 kind 一律不得使用。\n"
    "  不要因为带官职就判成 faction，也不要把纯官衔单独建节点（本 schema 没有官职档）。\n"
    "  character 的 canonical_name 必须是**可被人物的名字**：不超过 10 个汉字。\n"
    "  以下形态一律不算 character，命中了就别输出（宁缺勿错）：\n"
    "    · 描述性短语：一脸不爽的男子、三个微胖的文员、穿黑衣的少女\n"
    "    · 量词/数量短语：66只金属圣猿、七修尊者的仆人们、一名弟子\n"
    "    · 复数集合：修士们、乘客们、众人、二人\n"
    "    · 带数字或引号的称谓：3号护卫、‘先生’、\"刀客\"\n"
    "    · 纯泛称/身份词：文员、侍卫、路人\n"
    "  人物在原文只有描述性称呼时，要么不输出（宁缺勿错），要么归并到已出现过的主指称"
    "并把它放 aliases。**不要**自己发明名字。\n"
    "- item = 具体的物件/实物：刀、丹药、法器、银钱、凭证、秘籍实物。\n"
    "  是：镇北王刀、炼金术秘籍、税银。\n"
    "  不是：炼金术（术法体系）、望气术（能力）、大奉律法（成文规则）。\n"
    "  attrs 至少给三个键：{\"type\": \"武器\", \"description\": \"刀身乌黑，吹毛断发\", "
    "\"held_by\": \"镇北王\"}；\n"
    "  type 从「武器/防具/丹药/法器/银钱/凭证/书籍/服饰/杂物」中选一个；"
    "description 按原文信息自己概括（≤60 字）；held_by 写当前持有者。\n"
    "  held_by 只放在 attrs 里，**不要**再镜像成 owns 边；关系按下方方向规则单独抽。\n"
    "  以上示例只示范字段与写法，**里面的值不要照抄**；\n"
    "  原文有明确依据时再补 {\"material\": \"材质\", \"grade\": \"品阶/等级\", "
    "\"crafter\": \"铸造者或炼制者\"}。\n"
    "  **没有依据就省略该键，或写 \"unknown\"；禁止用「无」「未提及」「未知」这类占位词凑数**；\n"
    "  物品不得使用 arc / current_goal / secrets（那是 character 的键）。\n"
    "- faction = 有成员、有立场、能作为整体发出动作的组织/机构/门派/教派/朝廷部门/军队编制。\n"
    "  判据：原文里有「说/查/缉拿/下令/表态/派人」这类整体动作，或有编制（长官+属员）。\n"
    "  是：司天监（ch6「我们司天监不干涉朝政」）、"
    "御刀卫（ch11「御刀卫说当晚附近没有可疑人物出没」）、\n"
    "      云鹿书院（ch17「儒家圣人的大弟子创立」）、道门（ch10「道门看不起佛门」）、\n"
    "      京兆府衙门（ch3「这只是京兆府衙门的猜测」）、"
    "府衙（ch10「上次在府衙…炼成假银」）。\n"
    "  不是：桂月楼（ch8 只是出入场所）、京城（地理范围）。\n"
    "  attrs 至少给 {\"type\": \"衙门|门派|教派|军队|书院|家族|国家\", "
    "\"members\": [\"已知成员名\"]}。\n"
    "- power_system = 可修炼、可施展、可晋级的体系，含境界/术法/职业体系。\n"
    "  是：炼金术（ch25「言传身教…一年半载就能入门」）、"
    "望气术（ch30「术士最基础的能力」）、\n"
    "      武夫体系的炼精境（ch17）、练气境（ch18）。\n"
    "  不是：道门/佛门（是教派，有成员有立场 → faction；它们修的法门才是 power_system）、\n"
    "      京察（ch11「大奉京官考核制度，三年一查」是制度 → worldrule）、\n"
    "      九品到一品的官阶（是官制 → worldrule）。\n"
    "  attrs 至少给 {\"system\": \"体系名\", \"tier\": \"修行品阶/境界\", "
    "\"held_by\": \"掌握者/持有者名（人物或组织）\"}。\n"
    "  held_by 写原文中明确掌握/修习这套体系的人或组织（如 许七安、司天监）；"
    "原文没提就写 \"unknown\"。held_by 也只放在 attrs 里，不要镜像成关系边。\n"
    "  tier **只放修行品阶/境界**（如炼精境、练气境、八品术士、武道一品）；\n"
    "  官阶（一品至九品官）、儒生位阶（秀才/举人/进士等）、打更人职级（铜锣/铁锣等）、"
    "衙门差事**一律不进 tier**；没有修行品阶就写 \"unknown\"，禁止填「无」「未提及」。\n"
    "- worldrule = 约束所有人的成文规则/制度/律法/普遍规律；不修炼、无成员、非物件。\n"
    "  是：大奉律法（ch6「大奉律法规定…」）、京察（ch11）、三百年定律（ch9）。\n"
    "  不是：炼金术（术法体系）、某家的家规（属该家族的内部设定）。\n"
    "- location = 具体可出入的场所/地理范围。\n"
    "  是：京城、长乐县、桂月楼（ch8 酒楼）。\n"
    "  不是：司天监（有监正与弟子，能整体表态 → faction）、"
    "府衙（有吏员、能办案 → faction）。\n"
    "  attrs 至少给 {\"type\": \"建筑\", \"parent\": \"京城\", \"status\": \"存续\"}：\n"
    "  type 从「城/镇/村/建筑/房间/野外」中选一个；parent 写所属上级州府或势力名"
    "（原文没提就写 \"unknown\"）；status 从「存续/损毁/荒废/未知」中选一个。\n"
    "  以上示例只示范字段与写法，**里面的值不要照抄**；没有依据就省略该键或写 \"unknown\"，"
    "禁止用「无」「未提及」凑数。\n"
    "  别名放 entities[].aliases，不要重复塞进 attrs；首次出现章由落库层按出现章统计，"
    "不要写进 attrs（你拿不到章号）。\n"
    "【三条硬规则】\n"
    "1. 不要只按尾字判 kind。「府/院/司/卫/楼/县/州」这类尾字既可能是场所也可能是机构，"
    "看它有没有成员和整体动作；只有「XX术/XX法/XX功/XX诀/XX境」可作 power_system 的强提示。\n"
    "2. 一个词只取一个 kind。同一 canonical_name 不要同时输出 faction 和 location"
    "（如「司天监」不要既 faction 又 location）；拿不准时取判定顺序更靠前的一类。\n"
    "3. 取主指称：同一实体多个称呼时，canonical_name 用全书最常用的规范称呼，其余放 aliases。\n"
    "【rel_type 取值（只能从这里选，禁止自造，禁止把整串列表当值填回）】\n"
    "社交：ally / enemy / mentor / subordinate / romantic\n"
    "从属与空间：belongs_to / located_at / owns\n"
    "亲属：father / mother / elder_brother / younger_brother / elder_sister / "
    "younger_sister / son / daughter / sibling / parent / child / kin\n"
    "亲属通用词：sister / brother / sibling（不写长幼时用；落库统一归为 sibling）/ kin\n"
    "【关系方向（from → to 的顺序不能反）】\n"
    "- belongs_to：成员 → 组织（许七安 → 打更人）、下级组织 → 上级组织"
    "（御刀卫 → 打更人）；只用于人物与组织之间，器物、功法、术法一律不用 belongs_to\n"
    "- 掌握、修习、持有这类关系，方向一律是「人 → 被掌握对象」，一律用 owns"
    "（许七安 → 天地一刀斩、许七安 → 望气术、许七安 → 佩刀）；"
    "反过来写成「天地一刀斩 → 许七安」「佩刀 → 许七安」就是错的\n"
    "- owns / holds（落库统一为 owns）：持有者 → 被持有物（许七安 → 佩刀）；"
    "起点必须等于该物 attrs.held_by 里的名字，二者不一致时以原文触发句为准\n"
    "- located_at：主体 → 地点（许七安 → 京城）\n"
    "- mentor：师傅 → 徒弟；subordinate：下属 → 上级\n"
    "- ally / enemy / romantic 是双向关系，按原文出现顺序取一端即可\n"
    "- 亲属：from 是 to 的该称谓所指。许玲月 → 许七安（younger_sister）表示"
    "「许玲月是许七安的妹妹」，不要反向。\n"
    "  **原文称谓校验**：写具体称谓必须在原文里找得到对应说法——写 younger_sister 要有"
    "「妹妹/小妹」，写 father 要有「父亲/爹」，写 daughter 要有「女儿/闺女」；"
    "找不到就降级：兄弟姐妹用 sibling，父母子女用 kin，不许硬猜。\n"
    "  原文只说「兄妹/姐弟/家人」而没写长幼时，直接用 sibling，不要猜 elder/younger；"
    "兄弟/姐妹关系也不得写成 parent/child/son/daughter。\n"
    "【event_type 触发条件（按实际情节选，禁止一律 incident）】\n"
    "- battle：武力冲突/斗法/交手，有一方动手\n"
    "- death：角色死亡或确认死亡\n"
    "- revelation：真相/身份/阴谋被揭开，认知发生反转\n"
    "- decision：角色做出明确抉择并产生后续影响\n"
    "- foreshadow_plant：埋下未解释的线索/物件/预言\n"
    "- foreshadow_payoff：先前线索在本段被回收或点明\n"
    "- romance_milestone：感情关系出现阶段性推进（表白/定情/婚约）\n"
    "- time_marker：明确的时间跳转或时间点交代（如「三日后」「贞观三年秋」）\n"
    "- incident：以上都不符合的普通情节推进（兜底，占比应最低）\n"
    "- in_story_date 只在文本有明确时间线索时填，否则留空字符串\n"
    "- events 的 sequence 从 1 开始连续编号（本批内），供 event_links/entity_knowledge 引用\n"
    "- events 每条必须带 segment：写该事件主要发生在哪一段（输入里【第 N 段】的 N，"
    "只能是本批出现过的段号）；跨段事件写主体动作所在的那一段。不要把所有事件都写第 1 段\n"
    "- event_links 用 sequence 引用事件（不要用事件描述），描述本批事件间因果/时序关系；\n"
    "  伏笔回收用 link_type=resolves\n"
    "- entity_knowledge：当文本明确表现某角色**得知**了另一角色/事实（被告知/看到/发现）时抽取，\n"
    "  learned_at_sequence 指向得知发生的事件 sequence；不臆测角色已知什么\n"
    # —— foreshadows 的几条（main 2026-10-28 加）——
    # 加之前**一条规则都没有**，后果是每抽一轮，同一件事就多一个说法：
    # 实测 9 段正文的账本攒出 **117 个名字**（单段只抽 3~5 条，
    # 多出来的是后台**反复重抽**每轮攒的一批），
    # 而落库是**按名字去重**的 ⇒ 名字不收敛，账本就无界增长。
    "- foreshadows：**只抽本段新埋下的**伏笔（本段第一次出现的悬念），\n"
    "  不要复述前文已经埋过、这里只是再提一次的线索；\n"
    "- 伏笔必须有一个**具体载体**：反复出现的物件、说不通的身份或称谓、明确的预言、\n"
    "  被刻意回避的信息、只在暗处出现的异常。**普通对话里的疑问、反问、情绪停顿、\n"
    "  日常悬念都不算伏笔**，不要抽（「他到底在想什么？」这类一律跳过）；\n"
    "  本段没有这样的线索就返回空数组，不要为凑数编一条；**每段最多 1 条**；\n"
    "- 如果这条线索已经在给你的【已存在的未回收伏笔】名单里，\n"
    "  **必须一字不差地沿用名单里的原名字**（不要换个说法另起一条），\n"
    "  需要推进状态时填 status；名单里没有的才用新名字\n"
    "- planned_payoff_chapter 只在文本**明确写出**回收/揭晓的章号时才填数字，\n"
    "  否则一律填 null —— **不要照抄上面格式示例里的任何数值**（示例只是占位）\n"
    "- planted_chapter 填本段所在的章号；不知道就填 null"
)

# 段落标注前缀：让 LLM 知道当前段落在故事中的位置（批抽时用）
_SEGMENT_TEMPLATE = (
    "【第{segment_no}段 · 当前章节 {chapter}】\n{text}\n\n"
    "请抽取本段的 KG 信息（只输出 JSON）。"
)

# 批抽模板：一次 5 段，段间用分隔线标注
_BATCH_TEMPLATE = (
    "以下是连续 {n} 段小说文本（跨段一致性已由你保证——同一角色跨段出现时用同一"
    "规范名）：\n\n{joined}\n\n请合并抽取这 {n} 段的 KG 信息（只输出 JSON）。"
)


# ── 输出上限说明（2026-11-07）──────────────────────────────────────────────
# 本模块三个抽取入口（extract_segment / extract_batch / extract_targeted）都只调
# provider.chat(system, user)，**不传 max_tokens**：上限统一由 provider 侧决定，
# 即 backend/config/providers.yaml 的 `distiller.max_tokens`（settings.distiller_max_tokens，
# 兜底值在 app/config.py）。改抽取上限请改那两处，不要在这里加参数。
# 该值 2026-11-07 由 8192 抬到 32768：网文参考书丙 30 章三路对照中 deepseek / qwen 都出现
# 30/30 章在 8192 触顶（finish=length）后重试，单章输出文本最长 13,782 字、
# completion 峰值 32,805 token（reasoning 占 71%）。32768 ≈ 4× 旧上限、约 2× 最长
# 单章输出，给 reasoning 留余量；glm-4-flash / deepseek-v4.1-flash 实测均接受。
# 原则：遇到截断先抬上限取全结果，不要靠缩短输入或反复重试去将就。


def _best_segment(ev: dict, seg_text: dict[int, str]) -> int | None:
    """按事件主体/客体/地点在本批各段正文里的出现次数选段。

    只在**分得清**时返回段号：最高分并列、或最高分没比次高分高出 1.5 倍
    （连续几段里主角名反复出现，分数天然接近）都返回 ``None``——这种情况
    交给调用方按事件顺序均摊，不拿一个「看起来最高」的段去猜。
    """
    names = [_as_str(ev.get(k)) for k in ("subject", "object", "location")]
    names = [n for n in names if len(n) >= 2]
    if not names:
        return None
    scores: list[tuple[int, int]] = []
    for seg, text in seg_text.items():
        if not text:
            continue
        scores.append((sum(text.count(n) for n in names), seg))
    if not scores:
        return None
    scores.sort(reverse=True)
    best_score, best_seg = scores[0]
    if best_score <= 0:
        return None
    if len(scores) > 1:
        second = scores[1][0]
        if second == best_score or best_score * 2 < second * 3:
            return None
    return best_seg


def attribute_event_segments(out: dict, texts: list[tuple[int, str, int | None]]) -> dict:
    """给每条事件标注它所属的段号（批抽一次吃多段时用）。

    判定顺序：

    1. **模型标注可信**（本批事件给出了两个以上的不同段号，且不是整批都写
       批首段）→ 用模型的段号；只有当一个事件在它声称的段里连主体/客体/地点
       都没出现、而另一段命中明显更多时，才以正文为准纠正。
    2. 模型没标 / 越界 / **整批都写第 1 段**（LLM 的典型退化输出，等同于没标）
       → 先看正文命中能否唯一确定（见 ``_best_segment``）；分不清就按事件
       在批内的顺序在段间均摊。

    旧行为是一律记批首段，后几段的事件按段过滤（judge / retrieval）就错位。
    """
    events = out.get("events") or []
    if not events or not texts:
        return out
    segs = [int(s) for s, _t, _c in texts]
    valid = set(segs)
    seg_text = {int(s): (t or "") for s, t, _c in texts}

    def _valid_label(v) -> bool:
        return not isinstance(v, bool) and isinstance(v, int) and v in valid

    labels = [ev.get("segment") if isinstance(ev, dict) else None for ev in events]
    good = [lb for lb in labels if _valid_label(lb)]
    all_first = bool(good) and all(lb == segs[0] for lb in good)
    trust = len(set(good)) > 1 and not all_first

    for i, ev in enumerate(events):
        if not isinstance(ev, dict):
            continue
        seg = labels[i] if _valid_label(labels[i]) else None
        best = _best_segment(ev, seg_text)
        if seg is not None and trust:
            names = [n for n in (_as_str(ev.get(k)) for k in
                                 ("subject", "object", "location")) if len(n) >= 2]
            if (best is not None and best != seg and names
                    and not any(n in seg_text.get(seg, "") for n in names)):
                seg = best
        else:
            seg = best if best is not None else \
                segs[min(i * len(segs) // len(events), len(segs) - 1)]
        ev["segment"] = seg
    return out


def known_foreshadow_block(names: list[str] | None) -> str:
    """把「已存在的未回收伏笔」渲染成**抽取系统提示**里的一块。

    ## 为什么要把名单给抽取器

    落库是**按名字去重**的（`uq_kg_foreshadow = (project_id, name)`），
    但抽取器从前**看不到已有的名字** ⇒ 每抽一轮，同一件事就多一个说法，
    账本就无界增长：实测 9 段正文的账本攒出 **117 个名字**，
    切片把其中 97 条 active 全渲染进提示词，**2,639 字**。

    ⇒ 把名单给它，并要求**同名复用** —— 同一件事不再新建一条。

    ## 为什么放在 **system** 消息里

    原来放在 user 消息（正文之后）。真跑显示**复用率不够**：
    同样 6 段重抽一遍，旧做法第二遍又长 **21** 个名字，
    放 user 里只降到 **8** 个 —— 那 8 个逐条看下来**多数是同一线索换了说法**
    （「刻有陌生半边姓氏的断刀刀镡」vs「断刀刀镡上的残缺姓氏」）。

    挪到 system 消息后，名单与「必须沿用原名」这条规则在**同一段上下文**里
    ⇒ 模型的注意力不用在正文和名单之间来回切。
    （抽取这条路**不走提示缓存**：provider 就是普通 HTTP + JSON，
    没有 cache_control，所以放 system 没有缓存代价。）

    名单为空（首次抽取）时返回空串 ⇒ 提示词与从前**逐字节相同**。
    """
    clean = [str(n).strip() for n in (names or []) if str(n or "").strip()]
    if not clean:
        return ""
    lines = [
        "",
        "",
        "【已存在的未回收伏笔（这些线索已经在账上，**必须沿用下面的原名字**，不要另起说法）】",
    ]
    lines += [f"- {n}" for n in clean]
    lines += [
        "（规则："
        "① 本段提到的线索如果**已经在上面名单里**（哪怕描述的角度不同、"
        "是同一件事），就把 name 写成**名单里那条的原名**；"
        "② 只输出**本段新埋下**的线索，名单之外的新线索才用新名字；"
        "③ 一条线索只该有一个名字。）",
    ]
    return "\n".join(lines)


def extract_segment(provider, text: str, segment_no: int, chapter: int | None = None,
                    note: str | None = None,
                    *, known_foreshadows: list[str] | None = None) -> dict:
    """单段抽取（LLM）。失败返回**带 `_error` 的空骨架**（不抛异常，不阻塞主链）。

    返回 normalize_extraction 后的规范 dict。调用方必须检查 `ERROR_FIELD`：
    有值时这一批是抽取失败，不是「抽了但没有」。

    ``note``：追加在 user 末尾的本次调用附加约束（默认 None = 行为不变），
    用于长段输出被模型上限截断时压 JSON 体量。

    ``known_foreshadows``：账上已有的未回收伏笔名（让模型同名复用，
    见 `known_foreshadow_block`；空名单时提示词与从前逐字节相同）。
    """
    user = _SEGMENT_TEMPLATE.format(segment_no=segment_no, chapter=chapter or "?", text=text)
    if note:
        user = user + "\n\n" + note
    system = _EXTRACT_SYSTEM + known_foreshadow_block(known_foreshadows)
    try:
        raw = provider.chat(system, user)
    except Exception as exc:  # noqa: BLE001 —— 不抛，但必须留失败标记
        return normalize_extraction({}, error=f"llm_call_failed: {exc}")
    out = _parse_and_normalize(raw)
    if out.get(ERROR_FIELD):
        return out
    out = validate_kinship_terms(reconcile_owns(out, text), text)
    return attribute_event_segments(out, [(segment_no, text, chapter)])


def extract_batch(provider, texts: list[tuple[int, str, int | None]],
                  note: str | None = None,
                  *, known_foreshadows: list[str] | None = None) -> dict:
    """批量抽取（一次抽 N 段合并——省 LLM 调用 + 跨段一致性）。

    texts: [(segment_no, text, chapter), ...]
    返回的 events 每条都带 ``segment``（``attribute_event_segments`` 按模型标注 +
    段内命中归属；落库直接用，不再统一记批首段）。
    失败返回带 `ERROR_FIELD` 的空骨架，调用方据此判 failed。

    ``note``：追加在 user 末尾的本次调用附加约束（默认 None = 行为不变）。
    参考语料补建用它压输出预算——3 章窗口不设限时会把 JSON 顶到模型 4096
    输出上限被截断，整窗解析失败。

    ``known_foreshadows``：账上已有的未回收伏笔名（要求同名复用，见
    `known_foreshadow_block`）。
    """
    if not texts:
        return normalize_extraction({})
    if len(texts) == 1:
        seg_no, text, chapter = texts[0]
        return extract_segment(provider, text, seg_no, chapter, note=note,
                               known_foreshadows=known_foreshadows)
    joined = "\n\n—— 段分隔 ——\n\n".join(
        f"【第{s} 段】\n{t}" for s, t, _c in texts
    )
    user = _BATCH_TEMPLATE.format(n=len(texts), joined=joined)
    if note:
        user = user + "\n\n" + note
    system = _EXTRACT_SYSTEM + known_foreshadow_block(known_foreshadows)
    try:
        raw = provider.chat(system, user)
    except Exception as exc:  # noqa: BLE001 —— 不抛，但必须留失败标记
        return normalize_extraction({}, error=f"llm_call_failed: {exc}")
    out = _parse_and_normalize(raw)
    if out.get(ERROR_FIELD):
        return out
    full_text = "\n".join(t for _s, t, _c in texts)
    out = validate_kinship_terms(reconcile_owns(out, full_text), full_text)
    return attribute_event_segments(out, texts)


# 定向二遍抽取：主抽里 faction / power_system 为空时的补齐通道。
# 只跑这两类，prompt 更窄、约束更硬，避免和人物抽取抢注意力。
_TARGETED_SYSTEM = (
    "你是小说知识图谱的**势力与体系**专项抽取器。只抽两类实体，**只输出 JSON**，"
    "不要解释、不要 markdown 代码块。\n\n"
    "输出格式：\n"
    "{\n"
    '  "entities": [\n'
    '    {"kind": "faction", "canonical_name": "势力名", '
    '"aliases": ["别名"], "attrs": {"type": "衙门|门派|教派|军队|书院|国家", '
    '"members": ["成员名"], "stance": "立场或目标"}},\n'
    '    {"kind": "power_system", "canonical_name": "体系名", '
    '"aliases": ["别名"], "attrs": {"system": "体系名", "tier": "品阶/境界", '
    '"held_by": "掌握/修习该体系的人或组织名"}}\n'
    "  ],\n"
    '  "relations": [\n'
    '    {"from": "成员名", "to": "势力名", "rel_type": "belongs_to", "strength": 0.8},\n'
    '    {"from": "人物名", "to": "功法或器物名", "rel_type": "owns", "strength": 0.8}\n'
    "  ]\n"
    "}\n\n"
    "规则：\n"
    "- faction 必须是**有成员、能作为整体发出动作的组织/机构/门派/教派/朝廷部门/军队编制**"
    "（司天监、御刀卫、打更人、户部、云鹿书院、道门、佛门、京兆府衙门、府衙、万妖国）。"
    "单个散人不是 faction。\n"
    "- faction 判据：原文里有「说/查/缉拿/下令/表态/派人」这类整体动作，"
    "或有编制（长官+属员）。只有场所、没有成员与整体动作的（桂月楼、京城）不是 faction。\n"
    "- power_system 必须是**可修炼/可施展/可晋级的体系或法门**"
    "（术士体系、武夫体系、炼金术、望气术、练气境、炼精境）。"
    "具体的刀剑丹药法器**不是** power_system。\n"
    "- 「XX术/XX法/XX功/XX诀/XX境」可作 power_system 的强提示；"
    "但「府/院/司/卫/楼/县/州」这类尾字**不能**据此判类，要看有没有成员和整体动作。\n"
    "- **教派/宗门是 faction，不是 power_system**（道门、佛门是 faction；"
    "它们修的法门才是 power_system）。\n"
    "- **制度/律法/官制不是 power_system**（京察、大奉律法、九品到一品的官阶都不是 "
    "power_system；本轮不抽 worldrule，遇到直接跳过）。\n"
    "- 同一 canonical_name 只出一类，不要同时给 faction 和 power_system。\n"
    "- 只抽文本中**确实出现**的，文本没有就返回空数组 []，禁止编造。\n"
    "- relations 只允许 belongs_to 和 owns。方向：belongs_to 只用于成员 → 势力"
    "（宋廷风 → 御刀卫）、下级势力 → 上级势力（御刀卫 → 打更人）；"
    "owns 用于掌握者/修习者 → 功法或器物（许七安 → 天地一刀斩）。\n"
    "- 上面两条示例分别是「成员→势力」和「掌握者→被掌握对象」，不要都写成成员→势力。\n"
    "- 掌握、修习、持有这类关系，方向一律是「人 → 被掌握对象」"
    "（许七安 → 天地一刀斩、许七安 → 望气术）；"
    "反过来写成「天地一刀斩 → 许七安」就是错的。\n"
    "- power_system 的 held_by 只放在实体 attrs 里，**不要只凭 held_by** 就补一条 "
    "belongs_to / owns 边；原文另有掌握/修习表述时才抽，from 必须是掌握者、to 才是体系。\n"
)

_TARGETED_USER = (
    "【第{segment_no}段 · 当前章节 {chapter}】\n{text}\n\n"
    "请只抽取本段的 faction（势力）与 power_system（体系），只输出 JSON。"
)


def extract_targeted(provider, text: str, segment_no: int, chapter: int | None = None,
                     kinds: tuple[str, ...] = ("faction", "power_system")) -> dict:
    """定向二遍抽取（只抽 faction / power_system）。

    触发条件由调用方控制：主抽结果里这两类为空时才调用，避免全量翻倍成本。
    返回 normalize_extraction 后的规范 dict（entities 已按 kinds 过滤）。
    """
    user = _TARGETED_USER.format(segment_no=segment_no, chapter=chapter or "?", text=text)
    try:
        raw = provider.chat(_TARGETED_SYSTEM, user)
    except Exception as exc:  # noqa: BLE001 —— 不抛，但必须留失败标记
        return normalize_extraction({}, error=f"llm_call_failed: {exc}")
    out = _parse_and_normalize(raw)
    if out.get(ERROR_FIELD):
        return out
    keep = set(kinds)
    out["entities"] = [e for e in out["entities"] if e["kind"] in keep]
    # 关系只保留两端都在保留实体里的
    names = {e["canonical_name"] for e in out["entities"]}
    out["relations"] = [r for r in out["relations"] if r["from"] in names or r["to"] in names]
    # 定向通道不产出事件/伏笔，清空避免污染主抽统计
    for k in ("events", "event_links", "entity_knowledge", "state_changes", "foreshadows"):
        out[k] = []
    return validate_kinship_terms(reconcile_owns(out, text), text)


def _parse_and_normalize(raw: str) -> dict:
    """LLM 输出 → JSON → normalize_extraction。三级兜底。

    「模型回了空串」与「回了非 JSON 垃圾」都是**抽取失败**，写 `ERROR_FIELD`；
    只有「解析出合法 JSON、但里面确实没有实体」才是真空（不写标记）。
    """
    if not raw:
        return normalize_extraction({}, error="empty_response: 模型返回空串")
    data = None
    # 1) 整体就是 JSON
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        pass
    # 2) 剥 think 块 + 抽 {...}（复用 provider 层同款 strip_reasoning）
    if data is None:
        from app.llm.reasoning import strip_reasoning

        cleaned = strip_reasoning(raw)
        m = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if m:
            try:
                data = json.loads(m.group(0))
            except (json.JSONDecodeError, ValueError):
                data = None
    if data is None:
        return normalize_extraction(
            {}, error=f"parse_failed: 无法从模型输出解析出 JSON（前 80 字：{raw[:80]!r}）")
    return normalize_extraction(data)


@dataclass
class ExtractionStats:
    """批抽落库统计（worker 上报用）。"""

    segments: int = 0
    entities_upserted: int = 0
    entities_new: int = 0
    relations_upserted: int = 0
    events_added: int = 0
    #: 重抽（requeue / 回放）时命中去重键、没有重复追加的事件数
    events_skipped: int = 0
    event_links_added: int = 0
    entity_knowledge_added: int = 0
    state_changes: int = 0
    foreshadows: int = 0
    #: 成功路径里用「库里已有实体」补出来的提及（p5 item 提及为 0 的修复）。
    #: LLM 本批抽到的实体提及不计入这里（那是主路径产物）。
    mentions_alias_added: int = 0
    #: 持有投影统计（组/写法/持有段/错误）；空 dict = 本批没投影（测试直调）。
    projection: dict = field(default_factory=dict)
    #: 归一时丢弃的派生 item 实体（名字 → 条数，见 canon_source.DERIVED_ITEM_NAMES_KEY）。
    #: 空 = 本批没抽到；有值说明「为什么没建这个实体」，落在 note.batch_stats 可查。
    derived_items_dropped: dict = field(default_factory=dict)
    #: 随派生实体一并清理的引用行数（关系/状态/情报整条、事件字段清空）。
    derived_refs_dropped: int = 0
    errors: list = field(default_factory=list)
