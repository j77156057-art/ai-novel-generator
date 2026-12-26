"""题材无关的复杂叙事“设计脚手架”（确定性纯函数）。

它不是故事作者，也不调用模型：从作者本轮要求、作品设定、题材关键词与规模中，
产出一份可执行的设计 brief（装置配方、层结构、母题种子、硬约束清单与最低复杂度），
交给叙事织网 Agent 写成完整的 StoryWeb JSON。灵感取自时间循环、双时间线、嵌套
回忆、群像多线与恋爱/悬疑融合叙事的通用结构语法；不复制任何既有作品的角色或情节。
"""
from __future__ import annotations

import hashlib
import re

from app.generation import story_web as sw

_MOTIF_POOL = (
    "一张反复出现、意义逐渐改变的车票/票根",
    "一只停在同一分钟却仍被上弦的旧钟",
    "一封没有寄出的信与后来才出现的回信",
    "一张多出来、位置每次都不同的合影",
    "同一场雨里反复出现的伞或脚步声",
    "一把与锁并不相配、却总被珍重收好的钥匙",
    "一杯没有人真正喝过的茶/酒",
    "一个被反复说错、最后才被说对的名字",
    "借阅卡/病历/账本上同一个日期",
    "只响一声就挂断的电话",
    "一件衣服/围巾/手套在两人之间来回传递",
    "一段总在关键处断掉的旋律或钟声",
)

_RECIPE_LABELS = {
    "loop_romance": "时间循环 × 恋爱：每轮信息与关系债复利，终局以选择偿债",
    "loop_mystery": "时间循环 × 悬疑：每次回溯只多买到一条线索与一次代价",
    "dual_timeline_romance": "双时间线 × 恋爱/错过：两个年代各自只握一半真话",
    "parallel_timelines": "双时间线/时间跳跃 × 悬疑：两个时间截面各持一半真相，在终局交换代价",
    "nested_case": "嵌套回忆/案件 × 悬疑：外层调查逐步翻开内层真相",
    "ensemble_ring": "群像环形多线：每个 POV 都漏掉自己最关键的盲点",
    "unreliable_mirror": "不可靠叙述 × 反叙事：读者先看见谎言，再看见谎言的伤口",
    "layered_romance": "多层关系/成长：用具体物件与选择偿还说不出口的债",
    "universal_web": "通用复杂织网：多线并进、首尾互文、关系与谜题共同收束",
}

#: 明确否定/排除时间装置的短语。真实模型实测：作者写「不可依赖时间循环」时，
#: 只做关键词包含会把否定词也当成需求，错误触发 loop_romance 与 closure v2 time。
#: 只剔除「否定词 + （少量非标点字符） + 时间装置词」；保留「不要忘记时间循环的代价」
#: 这类“否定词 + 忘记/忽略 + 时间循环”的正向提醒。
_NEGATED_TIME_RE = re.compile(
    r"(?:不(?:要|可|能|得|必|需|用|依赖|依靠|涉及|包含|含|加入|使用|采用|走|写|写成|做成|碰|加|是|为)?"
    r"|无(?:需|须|须要)?|别|勿|禁止|拒绝|避免|排除|并非|并非|不是|而非|没有|非)"
    r"(?:(?!(?:忘记|忽略|遗漏|漏掉|缺少|缺|少)).){0,14}?"
    r"(?:时间循环|时间轮回|时间系|循环|轮回|时间回溯|时间倒流|回溯|重启|重来|时间线|穿越|时间跳跃)"
)


def strip_negated_time(text: str) -> str:
    """移除明确排除时间装置的否定短语，返回仍可做正向意图分类的文本。"""
    return _NEGATED_TIME_RE.sub(" ", text or "")


def _text(value) -> str:
    if isinstance(value, (list, tuple)):
        return " ".join(_text(v) for v in value)
    if isinstance(value, dict):
        return " ".join(_text(v) for v in value.values())
    return str(value or "")


def _context_text(context: dict) -> str:
    keys = ("本轮要求", "创作备忘", "作者目标", "作品", "已有设定", "已确认偏好",
            "最近讨论", "已有时间线", "已有章纲节选", "建议规划章数")
    return "\n".join(_text(context.get(key)) for key in keys)[:12000]


def _has_any(text: str, words: tuple[str, ...]) -> bool:
    return any(word in text for word in words)


def classify_story_intent(context: dict) -> dict:
    """关键词只用于选择结构装置与设计提示，不限制题材、不替代作者定案。"""
    text = _context_text(context)
    wanted = _text(context.get("本轮要求"))
    wanted_positive = strip_negated_time(wanted)
    focus = wanted_positive if len(wanted_positive.strip()) >= 4 else strip_negated_time(text)
    time = _has_any(focus, ("时间", "循环", "轮回", "重启", "重来", "回溯", "回到", "穿越",
                            "时间线", "莫比乌斯", "loop", "reset", "timeline"))
    loop = _has_any(focus, ("循环", "轮回", "重启", "重来", "回溯", "loop", "reset"))
    romance = _has_any(focus, ("恋", "爱", "情", "婚", "暗恋", "告白", "表白", "错过", "思念",
                               "羁绊", "伙伴", "搭档", "亲情", "友情", "关系", "心"))
    mystery = _has_any(focus, ("悬疑", "谜", "真相", "凶手", "失踪", "秘密", "诡计", "谋",
                               "调查", "侦探", "破案", "反转", "推理", "事件"))
    ensemble = _has_any(focus, ("群像", "多线", "多视角", "多 POV", "每个人", "阵营",
                                "家族", "学院", "小镇", "众人", "群"))
    fantasy = _has_any(focus, ("奇幻", "仙", "修", "魔法", "神", "鬼", "妖", "都市", "超自然",
                               "科幻", "星", "未来", "校园", "历史", "武侠", "克苏鲁", "异能"))
    nested = _has_any(focus, ("嵌套", "戏中戏", "回忆", "案中案", "信", "日记", "录音",
                              "双线", "两条", "多层", "深处", "镜"))
    return {
        "time": time, "loop": loop, "romance": romance, "mystery": mystery,
        "ensemble": ensemble, "fantasy": fantasy, "nested": nested,
    }


def choose_recipe(context: dict, complexity: str = "intricate") -> dict:
    intent = classify_story_intent(context)
    tier = complexity if complexity in sw.COMPLEXITY_TIERS else "intricate"
    devices: list[str] = []
    layers: list[dict] = [
        {"id": "W0", "parent": "", "kind": "outer", "label": "外层主线：读者最初以为的现实",
         "role": "贯穿全书 1..末章的公开因果主线；开篇与终章都落在这层。"}
    ]
    if intent["loop"] or intent["time"]:
        if intent["loop"]:
            devices += ["time_loop", "nested_temporal_loop" if tier != "standard" else "time_loop"]
            # 去重
            devices = list(dict.fromkeys(devices))
            layers.append({
                "id": "W1", "parent": "W0", "kind": "loop",
                "label": "循环轮：每次重启/回溯都带着上一轮残余与代价",
                "role": "W1 的每轮不是重复流水账：至少改变一条信息、一段关系或一次代价。",
            })
            if tier == "maximal":
                layers.append({
                    "id": "W2", "parent": "W1", "kind": "loop",
                    "label": "嵌套内轮：大循环里某一个被反复重演的关键片段",
                    "role": "W2 只发生在 W1 某一轮的章节窗口内；它的选择会改变 W1 的下一轮。",
                })
        else:
            devices += ["timeline_jump", "parallel_timelines" if intent["nested"] else "dual_pov"]
            layers.append({
                "id": "W1", "parent": "W0", "kind": "parallel" if intent["nested"] else "embedded",
                "label": "另一段时间/记忆层",
                "role": "W1 的章节范围真实嵌在 W0 的窗口内；W0 与 W1 各持一半真相。",
            })
        if intent["loop"]:
            recipe = "loop_romance" if intent["romance"] else "loop_mystery"
        else:
            # 没有循环、只明确要双时间线/时间跳跃：不能贴 loop 标签，也不触发 closure time。
            recipe = "dual_timeline_romance" if intent["romance"] else "parallel_timelines"
    elif intent["romance"] and intent["mystery"]:
        devices = ["romance_debt", "fair_play_mystery", "dual_pov"]
        recipe = "nested_case"
        layers.append({
            "id": "W1", "parent": "W0", "kind": "embedded" if intent["nested"] else "mirror",
            "label": "被调查/被回忆的往事层",
            "role": "内层不只补信息：它必须让外层人物的一段关系重新被理解。",
        })
    elif intent["mystery"]:
        devices = ["fair_play_mystery", "nested_case", "dual_pov"]
        recipe = "unreliable_mirror" if _has_any(_context_text(context), ("不可靠", "叙述诡计", "骗", "反转")) else "nested_case"
        layers.append({
            "id": "W1", "parent": "W0", "kind": "case" if intent["nested"] else "mirror",
            "label": "案中案/另一视角",
            "role": "每条线索都在内层与外层各出现一次，含义不同。",
        })
    elif intent["ensemble"]:
        devices = ["ensemble_web", "dual_pov", "fair_play_mystery"]
        recipe = "ensemble_ring"
        layers.append({
            "id": "W1", "parent": "W0", "kind": "counterstory",
            "label": "被主线忽略的人的反叙事",
            "role": "同一事件在另一 POV 下呈现另一种因果；两层必须在终章前交汇。",
        })
    elif intent["romance"]:
        devices = ["romance_debt", "dual_pov", "layered_frames"]
        recipe = "layered_romance"
        layers.append({
            "id": "W1", "parent": "W0", "kind": "embedded",
            "label": "关系转折的回忆/另一视角层",
            "role": "用一个真实物件或一段被误读的往事，把两人的选择重新放回桌面。",
        })
    else:
        devices = ["layered_frames", "dual_pov", "fair_play_mystery"]
        recipe = "universal_web"
        layers.append({
            "id": "W1", "parent": "W0", "kind": "mirror",
            "label": "与主线互为镜像的副线/往事层",
            "role": "副线人物与主线人物做相反选择，终章在同一个意义上汇合。",
        })
    # 融合装置
    if intent["romance"] and "romance_debt" not in devices:
        devices.append("romance_debt")
    if intent["mystery"] and "fair_play_mystery" not in devices:
        devices.append("fair_play_mystery")
    if intent["ensemble"] and "ensemble_web" not in devices:
        devices.append("ensemble_web")
    if recipe == "loop_romance":
        devices.append("romance_debt")
    if recipe == "loop_mystery" and "fair_play_mystery" not in devices:
        devices.append("fair_play_mystery")
    if intent["nested"] and tier != "standard" and len(layers) < 2:
        layers.append({
            "id": "W1", "parent": "W0", "kind": "embedded", "label": "嵌套回忆/文献层",
            "role": "只在 W0 章节窗口内出现；它带来的信息必须改变 W0 当下的选择。",
        })
    if tier == "maximal" and len(layers) < 3 and recipe != "loop_romance" and not (intent["loop"] and tier == "maximal"):
        layers.append({
            "id": "W2", "parent": "W1", "kind": "embedded",
            "label": "更深一层的证词/记忆/戏中戏",
            "role": "只位于 W1 窗口内；最深层的真相要通过 W0→W1→W2 的线索递进才能看见。",
        })
    # 保证 tier 最小装置数（不引入时间装置到非时间故事）
    extras = ["fair_play_mystery", "dual_pov", "romance_debt", "ensemble_web", "reverse_reveal"]
    for extra in extras:
        if len(set(devices)) >= {"standard": 1, "intricate": 2, "maximal": 3}[tier]:
            break
        if extra not in devices:
            devices.append(extra)
    devices = list(dict.fromkeys(devices))
    seed_base = hashlib.sha256(_context_text(context).encode("utf-8")).hexdigest()
    motif_seeds = [_MOTIF_POOL[(int(seed_base[i * 2:i * 2 + 2], 16) + i * 3) % len(_MOTIF_POOL)]
                   for i in range(3)]
    return {
        "recipe": recipe,
        "label": _RECIPE_LABELS[recipe],
        "complexity": tier,
        "devices": devices,
        "intent": intent,
        "layers": layers,
        "motif_seeds": motif_seeds,
        "temporal_loop_required": any(d in sw.TEMPORAL_LOOP_DEVICES for d in devices),
    }


def complexity_requirements(tier: str) -> dict:
    """与 story_web_consistency 完全一致的最低织网要求，用于 prompt 明示。"""
    tier = tier if tier in sw.COMPLEXITY_TIERS else "intricate"
    return {
        "standard": {
            "devices": 1, "nested_layers": 0, "nodes": 4, "secrets": 1,
            "promises": 2, "bonds": 1, "motifs": 1, "clues_per_secret": 2,
        },
        "intricate": {
            "devices": 2, "nested_layers": 1, "nodes": 6, "secrets": 2,
            "promises": 3, "bonds": 2, "motifs": 1, "clues_per_secret": 2,
        },
        "maximal": {
            "devices": 3, "nested_layers": 2, "nodes": 8, "secrets": 3,
            "promises": 5, "bonds": 3, "motifs": 2, "clues_per_secret": 3,
        },
    }[tier]


def build_story_architect_brief(
    context: dict, *, complexity: str = "intricate",
    first_chapter: int = 1, last_chapter: int = 12,
    volume_ends: list[int] | None = None,
) -> dict:
    recipe = choose_recipe(context, complexity)
    tier = recipe["complexity"]
    req = complexity_requirements(tier)
    volume_ends = [int(x) for x in (volume_ends or []) if isinstance(x, int) and x >= 1]
    first_vol_end = volume_ends[0] if volume_ends else max(first_chapter, last_chapter // 2)
    opening_clues = (
        f"每条秘密至少 {req['clues_per_secret']} 条线索、分布在至少 {req['clues_per_secret']} 个不同章；"
        f"其中至少 1 条必须在开卷（第{first_chapter}–{first_vol_end}章）内出现；全部线索章号 < reveal_chapter。"
        "线索 quote 必须逐字复制该章 plan.timeline[].event 中真实存在的连续短语（不能改写、不能只在 summary 里）。"
    )
    min_bonds_note = f"至少 {req['bonds']} 条关系弧（若 plan.relationships 不足则按实际数量全部落地）"
    return {
        "recipe": recipe["recipe"], "label": recipe["label"], "complexity": tier,
        "devices": recipe["devices"], "layers": recipe["layers"],
        "motif_seeds": recipe["motif_seeds"], "requirements": req,
        "first_chapter": first_chapter, "last_chapter": last_chapter,
        "volume_ends": volume_ends, "first_volume_end": first_vol_end,
        "opening_clue_rule": opening_clues,
        "bond_rule": min_bonds_note + "；关系弧的 turning_points 章号必须是该对 plan.relationships.checkpoints 章号的子集；"
                     "payoff_chapter 不得早于该关系最后一个 checkpoint 章号，且不得晚于末章。",
        "temporal_loop_required": recipe["temporal_loop_required"],
    }


def render_architect_brief(brief: dict) -> str:
    """把 brief 渲染成给叙事织网 Agent 的可读设计任务书（不是最终 JSON）。"""
    import json

    return json.dumps(brief, ensure_ascii=False, separators=(",", ":"))
