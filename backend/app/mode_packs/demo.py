# -*- coding: utf-8 -*-
"""内置示范 ModePack：修仙宗门模拟器（24 个基础属性 + 6 个派生属性）。

这是「模式包只是数据」的样例：没有任何修仙专属后端分支/前端硬编码；
它由通用数值运行时解释，也能被模式工坊的展示层按组自动渲染。
"""
from __future__ import annotations

import copy
from typing import Any

from app.mode_packs.schema import SCHEMA_VERSION, ModePack

DEMO_PACK_ID = "xiuxian-sect-sim"

_BASE: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "id": DEMO_PACK_ID,
    "name": "修仙宗门模拟器",
    "description": "从炼气到飞升的六十年修行：灵根天赋、宗门事务、炼丹历练、心魔丹毒与天劫突破，皆由确定性数值账本裁决。",
    "glyph": "☯",
    "accent": "#166953",
    "mode": "numeric_sim",
    "groups": [
        {"id": "talent", "label": "天赋根骨", "description": "先天的修行底子，决定悟性与成长上限。"},
        {"id": "cultivation", "label": "修行境界", "description": "当下境界、修为积累、功法与灵气。"},
        {"id": "resources", "label": "资源人脉", "description": "灵石、丹药、宗门贡献与声望。"},
        {"id": "risk", "label": "心魔与因果", "description": "丹毒、心魔、因果、伤势与疲惫，忽视不得。"},
        {"id": "sect", "label": "宗门基业", "description": "你经营的山门：弟子、灵田与护山大阵。"},
    ],
    "attributes": [
        # 天赋根骨（6）
        {"id": "spirit_root", "label": "灵根", "group": "talent", "initial": 62, "min": 1, "max": 100, "display": "bar", "unit": "", "description": "先天灵气亲和；影响修炼速度与突破率。"},
        {"id": "physique", "label": "根骨", "group": "talent", "initial": 58, "min": 1, "max": 100, "display": "bar", "unit": "", "description": "肉身淬炼的底子；影响战力与抗伤。"},
        {"id": "comprehension", "label": "悟性", "group": "talent", "initial": 66, "min": 1, "max": 100, "display": "bar", "unit": "", "description": "参悟功法与丹道的关键。"},
        {"id": "temperament", "label": "心性", "group": "talent", "initial": 54, "min": 1, "max": 100, "display": "bar", "unit": "", "description": "道心稳固程度；影响心境与突破。"},
        {"id": "fortune", "label": "气运", "group": "talent", "initial": 40, "min": 0, "max": 100, "display": "bar", "unit": "", "description": "虚无缥缈的机缘；影响历练与大比。"},
        {"id": "divine_sense", "label": "神识", "group": "talent", "initial": 35, "min": 0, "max": 100, "display": "bar", "unit": "", "description": "神魂强度；影响战力与丹道感知。"},
        # 修行境界（5）
        {"id": "realm", "label": "境界", "group": "cultivation", "initial": 1, "min": 1, "max": 10, "display": "badge", "unit": "", "labels": {"1": "炼气", "2": "筑基", "3": "金丹", "4": "元婴", "5": "化神", "6": "炼虚", "7": "合体", "8": "大乘", "9": "渡劫", "10": "飞升"}, "description": "从炼气到飞升的十重台阶；境界 10 即飞升。"},
        {"id": "cultivation", "label": "修为", "group": "cultivation", "initial": 12, "min": 0, "max": 100, "display": "bar", "unit": "", "description": "当前境界的积累；满 100 才可冲击下一重。"},
        {"id": "technique_level", "label": "功法层数", "group": "cultivation", "initial": 1, "min": 1, "max": 12, "display": "number", "unit": "层", "description": "主修功法的层数；抬升修炼速度与战力。"},
        {"id": "lifespan", "label": "寿元", "group": "cultivation", "initial": 120, "min": 0, "max": 160, "display": "bar", "unit": "载", "description": "剩余寿元；归零即坐化。每一次行动都会耗去 1 载。"},
        {"id": "qi", "label": "灵气", "group": "cultivation", "initial": 40, "min": 0, "max": 200, "display": "bar", "unit": "缕", "description": "体内可调动的灵气；炼丹、战斗与冲关都要耗用。"},
        # 资源人脉（5）
        {"id": "spirit_stones", "label": "灵石", "group": "resources", "initial": 120, "min": 0, "max": 99999, "display": "number", "unit": "枚", "description": "修行界的硬通货；闭关、炼丹与打点都靠它。"},
        {"id": "contribution", "label": "宗门贡献", "group": "resources", "initial": 20, "min": 0, "max": 99999, "display": "number", "unit": "点", "description": "在宗门内换取藏经阁、大比名额与丹药。"},
        {"id": "reputation", "label": "声望", "group": "resources", "initial": 10, "min": 0, "max": 100, "display": "bar", "unit": "", "description": "宗门与同道对你的评价。"},
        {"id": "pills", "label": "丹药", "group": "resources", "initial": 3, "min": 0, "max": 99, "display": "number", "unit": "瓶", "description": "冲击境界与渡劫时必须的护身之物。"},
        {"id": "scrolls", "label": "功法残页", "group": "resources", "initial": 2, "min": 0, "max": 99, "display": "number", "unit": "页", "description": "历练偶得的残页；可在藏经阁参悟。"},
        # 心魔与因果（5）
        {"id": "pill_toxin", "label": "丹毒", "group": "risk", "initial": 8, "min": 0, "max": 100, "display": "bar", "unit": "", "description": "丹药积毒；过高会拖慢修炼、动摇心境。"},
        {"id": "inner_demon", "label": "心魔", "group": "risk", "initial": 10, "min": 0, "max": 100, "display": "bar", "unit": "", "description": "孤寂与执念滋生的心魔；满 100 即夺舍。"},
        {"id": "karma", "label": "因果", "group": "risk", "initial": 5, "min": 0, "max": 100, "display": "bar", "unit": "", "description": "欠下的因果；牵动心境、突破与宗门气数。"},
        {"id": "injury", "label": "伤势", "group": "risk", "initial": 8, "min": 0, "max": 100, "display": "bar", "unit": "", "description": "斗法、冲关与天劫留下的伤；满 100 即陨落。"},
        {"id": "fatigue", "label": "疲惫", "group": "risk", "initial": 12, "min": 0, "max": 100, "display": "bar", "unit": "", "description": "闭关、历练与执事的消耗；过高拖慢修炼。"},
        # 宗门基业（3）
        {"id": "disciples", "label": "门下弟子", "group": "sect", "initial": 12, "min": 0, "max": 999, "display": "number", "unit": "人", "description": "山门的人气；撑起宗门实力与日常运转。"},
        {"id": "spirit_fields", "label": "灵田", "group": "sect", "initial": 3, "min": 0, "max": 50, "display": "number", "unit": "亩", "description": "山门灵田；稳定产出灵石与灵谷。"},
        {"id": "array_defense", "label": "护山大阵", "group": "sect", "initial": 30, "min": 0, "max": 100, "display": "bar", "unit": "", "description": "山门的最后一道屏障；也计入宗门实力。"},
    ],
    "derived": [
        {"id": "aptitude_score", "label": "天资总评", "group": "talent", "formula": "round(spirit_root * 0.35 + physique * 0.25 + comprehension * 0.25 + divine_sense * 0.15, 1)", "min": 0, "max": 100, "display": "number", "unit": "点", "description": "四维天赋的综合评分（派生，不可直接加点）。"},
        {"id": "cultivation_speed", "label": "修炼速度", "group": "cultivation", "formula": "round(clamp((0.5 + comprehension / 100 * 1.1 + spirit_root / 100 * 0.8 + aptitude_score / 100 * 0.6 + technique_level * 0.12) * (1 - inner_demon / 200) * (1 - fatigue / 200) * (1 - pill_toxin / 300) * (1 - (realm - 1) * 0.04), 0.15, 5), 2)", "min": 0.15, "max": 6, "display": "number", "unit": "倍", "description": "基础资质 × 心魔/疲惫/丹毒/境界折扣；自动计算，不可加点。"},
        {"id": "breakthrough_rate", "label": "突破成功率", "group": "cultivation", "formula": "round(clamp(40 + comprehension * 0.25 + temperament * 0.28 + pills * 2.5 - inner_demon * 0.35 - pill_toxin * 0.18 - karma * 0.06 - injury * 0.12 - (realm - 1) * 3.5 + fortune * 0.08, 12, 96), 1)", "min": 0, "max": 100, "display": "bar", "unit": "%", "description": "当前状态下冲关下一重的成功率；随境界升高而降低。"},
        {"id": "combat_power", "label": "战力", "group": "cultivation", "formula": "round(max(10, realm * 120 + physique * 3 + divine_sense * 2 + technique_level * 40 + qi * 1.2 + pills * 5 - injury * 2.2 - fatigue * 0.8), 1)", "min": 0, "max": 99999, "display": "number", "unit": "点", "description": "境界、肉身、神识与灵气合成的战力；影响大比夺魁几率。"},
        {"id": "mind_stability", "label": "心境稳定", "group": "risk", "formula": "round(clamp(temperament * 0.7 + (100 - inner_demon) * 0.3 - pill_toxin * 0.15 - fatigue * 0.1 - karma * 0.08, 0, 100), 1)", "min": 0, "max": 100, "display": "bar", "unit": "%", "description": "心性、心魔、丹毒与疲惫合成的心境指标；渡劫需 ≥45。"},
        {"id": "sect_strength", "label": "宗门实力", "group": "sect", "formula": "round(max(0, disciples * 4 + spirit_fields * 8 + array_defense * 2.2 + reputation * 1.4 + contribution * 0.25 - karma * 0.8), 1)", "min": 0, "max": 99999, "display": "number", "unit": "点", "description": "弟子、灵田、护山阵、声望与贡献的综合实力；开宗立派结局需 ≥220。"},
    ],
    "turn": {"label": "年", "max_turns": 60, "description": "一次行动推进一年；六十年后自动收束为「道途未竟」。"},
    "actions": [
        {
            "id": "meditate", "label": "打坐吐纳", "category": "修行", "icon": "☯",
            "description": "最稳的日常功课：积攒少量修为、灵气，平复心魔与疲惫。",
            "requirements": [],
            "effects": [
                {"target": "qi", "add": "round(8 + cultivation_speed * 3)"},
                {"target": "cultivation", "add": "round(4 + cultivation_speed * 4)"},
                {"target": "fatigue", "add": "-4"},
                {"target": "inner_demon", "add": "-2"},
                {"target": "lifespan", "add": "-1"},
            ],
            "outcomes": [
                {"id": "steady", "label": "周天运转", "weight": "1", "effects": [], "flavor": "灵气沿经脉缓缓游走，浮躁的心绪沉了下来。"},
            ],
        },
        {
            "id": "seclude", "label": "闭关修炼", "category": "修行", "icon": "⌘",
            "description": "消耗灵石与寿元，以聚灵阵闭死关：修为涨得快，但疲劳与心魔也会累积。",
            "requirements": [
                {"when": "fatigue < 85", "message": "疲惫过甚，先休整再闭关"},
                {"when": "spirit_stones >= 5", "message": "灵石不足 5 枚，布不起聚灵阵"},
            ],
            "effects": [
                {"target": "spirit_stones", "add": "-5"},
                {"target": "cultivation", "add": "round(cultivation_speed * 48 + 28)"},
                {"target": "qi", "add": "round(cultivation_speed * 5)"},
                {"target": "fatigue", "add": "18"},
                {"target": "lifespan", "add": "-2"},
                {"target": "inner_demon", "add": "3"},
            ],
            "outcomes": [
                {"id": "clear", "label": "灵台清明", "weight": "if(inner_demon < 40, 0.68, 0.34)", "effects": [
                    {"target": "cultivation", "add": "round(cultivation_speed * 8)"},
                    {"target": "comprehension", "add": "1"},
                    {"target": "inner_demon", "add": "-3"},
                ], "flavor": "闭关之中灵台澄澈，往日晦涩的经文忽而贯通。"},
                {"id": "turbid", "label": "心魔滋扰", "weight": "if(inner_demon < 40, 0.32, 0.66)", "effects": [
                    {"target": "injury", "add": "12"},
                    {"target": "inner_demon", "add": "12"},
                    {"target": "cultivation", "add": "-8"},
                ], "flavor": "入定至深处，耳畔忽起旧日执念的低语，气机一乱。"},
            ],
        },
        {
            "id": "breakthrough", "label": "冲击境界", "category": "修行", "icon": "⚡",
            "description": "修为满 100 时尝试破境：消耗 1 瓶丹药与 3 载寿元；失败会受伤并跌损修为。",
            "requirements": [
                {"when": "cultivation >= 100", "message": "修为需积满 100 才能冲关"},
                {"when": "realm < 9", "message": "炼气至渡劫皆已圆满，下一步是渡劫飞升"},
                {"when": "pills >= 1", "message": "需要至少 1 瓶丹药护住心脉"},
                {"when": "lifespan > 5", "message": "寿元不足 5 载，已承受不起冲关"},
            ],
            "effects": [
                {"target": "pills", "add": "-1"},
                {"target": "lifespan", "add": "-3"},
                {"target": "qi", "add": "-20"},
                {"target": "fatigue", "add": "15"},
            ],
            "outcomes": [
                {"id": "success", "label": "破境成功", "weight": "breakthrough_rate / 100", "effects": [
                    {"target": "realm", "add": "1"},
                    {"target": "cultivation", "set": "0"},
                    {"target": "inner_demon", "add": "-10"},
                    {"target": "reputation", "add": "8"},
                    {"target": "contribution", "add": "10"},
                    {"target": "spirit_stones", "add": "30"},
                ], "flavor": "闭塞的关隘轰然洞开，周身灵气如潮水倒灌。"},
                {"id": "fail", "label": "冲关受创", "weight": "1 - breakthrough_rate / 100", "effects": [
                    {"target": "cultivation", "add": "-45"},
                    {"target": "injury", "add": "25"},
                    {"target": "inner_demon", "add": "10"},
                ], "flavor": "真气在经脉里撞得七零八落，一口腥甜涌上喉头。"},
            ],
        },
        {
            "id": "alchemy", "label": "开炉炼丹", "category": "修行", "icon": "丹",
            "description": "花费灵石与灵气炼制护心丹；悟性越高，成丹概率越高。",
            "requirements": [
                {"when": "spirit_stones >= 8", "message": "灵石不足 8 枚，买不齐丹材"},
                {"when": "qi >= 15", "message": "灵气不足 15 缕，无法温养丹炉"},
                {"when": "pills < 5", "message": "护心丹已备足 5 瓶，不必再开炉"},
            ],
            "effects": [
                {"target": "spirit_stones", "add": "-8"},
                {"target": "qi", "add": "-15"},
                {"target": "fatigue", "add": "6"},
                {"target": "lifespan", "add": "-1"},
            ],
            "outcomes": [
                {"id": "good", "label": "丹成", "weight": "if(comprehension >= 60, 0.72, 0.5)", "effects": [
                    {"target": "pills", "add": "2"},
                    {"target": "pill_toxin", "add": "6"},
                ], "flavor": "丹炉轻响，两枚圆润的清热丹滚入玉瓶。"},
                {"id": "poor", "label": "废丹", "weight": "if(comprehension >= 60, 0.28, 0.5)", "effects": [
                    {"target": "pills", "add": "1"},
                    {"target": "pill_toxin", "add": "12"},
                    {"target": "qi", "add": "-5"},
                ], "flavor": "火候稍偏，只凝出一枚半浊的废丹。"},
            ],
        },
        {
            "id": "explore", "label": "外出历练", "category": "历练", "icon": "剑",
            "description": "下山游历：可能得机缘或声望，也可能负伤并添因果。",
            "requirements": [
                {"when": "fatigue < 80", "message": "疲惫过甚，强行历练只会送命"},
                {"when": "injury < 70", "message": "伤势未愈，不宜再动刀兵"},
                {"when": "lifespan > 2", "message": "寿元无多，经不起远行"},
            ],
            "effects": [
                {"target": "lifespan", "add": "-2"},
                {"target": "fatigue", "add": "14"},
                {"target": "qi", "add": "-10"},
            ],
            "outcomes": [
                {"id": "fortune", "label": "机缘偶得", "weight": "0.26 + fortune / 500", "effects": [
                    {"target": "spirit_stones", "add": "40"},
                    {"target": "scrolls", "add": "1"},
                    {"target": "comprehension", "add": "1"},
                    {"target": "reputation", "add": "4"},
                    {"target": "contribution", "add": "6"},
                ], "flavor": "溪畔古洞里拾得半卷残经与一袋灵石。"},
                {"id": "hunt", "label": "斩妖除害", "weight": "0.4", "effects": [
                    {"target": "reputation", "add": "6"},
                    {"target": "spirit_stones", "add": "18"},
                    {"target": "contribution", "add": "5"},
                ], "flavor": "剑光掠过，为山民除去一头食牛妖。"},
                {"id": "wound", "label": "林中伏杀", "weight": "max(0.08, 0.34 - fortune / 400 - combat_power / 3000)", "effects": [
                    {"target": "injury", "add": "20"},
                    {"target": "karma", "add": "3"},
                    {"target": "spirit_stones", "add": "6"},
                ], "flavor": "林间伏杀骤起，你杀退对手，左肩却挨了一记骨钉。"},
            ],
        },
        {
            "id": "sect_duty", "label": "宗门任务", "category": "宗门", "icon": "令",
            "description": "巡山、护经、除杂：稳定换取贡献与灵石，但会消耗一点口碑。",
            "requirements": [],
            "effects": [
                {"target": "lifespan", "add": "-1"},
                {"target": "fatigue", "add": "8"},
                {"target": "qi", "add": "-5"},
            ],
            "outcomes": [
                {"id": "merit", "label": "尽职", "weight": "0.78", "effects": [
                    {"target": "contribution", "add": "12"},
                    {"target": "reputation", "add": "3"},
                    {"target": "spirit_stones", "add": "18"},
                ], "flavor": "巡山除杂，执事在功劳簿上记下一笔。"},
                {"id": "praise", "label": "长老赏识", "weight": "0.22", "effects": [
                    {"target": "contribution", "add": "18"},
                    {"target": "reputation", "add": "5"},
                    {"target": "spirit_stones", "add": "26"},
                    {"target": "scrolls", "add": "1"},
                ], "flavor": "恰逢长老巡视，你的稳妥得了几句夸奖。"},
            ],
        },
        {
            "id": "lecture", "label": "藏经阁参悟", "category": "修行", "icon": "卷",
            "description": "用贡献进入藏经阁：可能涨悟性、清心魔；也可能只是枯坐一日。",
            "requirements": [
                {"when": "contribution >= 10", "message": "宗门贡献不足 10 点，进不了内门藏经阁"},
                {"when": "fatigue < 85", "message": "精神不济，硬读只会入魔"},
            ],
            "effects": [
                {"target": "contribution", "add": "-10"},
                {"target": "lifespan", "add": "-1"},
                {"target": "fatigue", "add": "5"},
                {"target": "qi", "add": "-5"},
            ],
            "outcomes": [
                {"id": "insight", "label": "若有所悟", "weight": "if(comprehension >= 65, 0.62, 0.4)", "effects": [
                    {"target": "comprehension", "add": "2"},
                    {"target": "inner_demon", "add": "-8"},
                    {"target": "cultivation", "add": "12"},
                ], "flavor": "残卷里一句「心死神活」令你豁然开朗。"},
                {"id": "drowse", "label": "枯坐无得", "weight": "if(comprehension >= 65, 0.38, 0.6)", "effects": [
                    {"target": "cultivation", "add": "4"},
                    {"target": "fatigue", "add": "3"},
                ], "flavor": "经文艰深，只记下几句似懂非懂的注疏。"},
            ],
        },
        {
            "id": "sect_grand", "label": "宗门大比", "category": "宗门", "icon": "旗",
            "description": "筑基后才可报名：夺魁名利双收、弟子来投；惜败也能得些历练，但会受伤。",
            "requirements": [
                {"when": "realm >= 2", "message": "需筑基以上才能报名大比"},
                {"when": "reputation >= 20", "message": "声望不足 20，宗门不会把名额给你"},
                {"when": "contribution >= 30", "message": "贡献不足 30，需先多担宗门任务"},
                {"when": "fatigue < 80", "message": "疲惫过甚，难以应战"},
                {"when": "injury < 70", "message": "带伤上阵只会白白送命"},
            ],
            "effects": [
                {"target": "contribution", "add": "-20"},
                {"target": "fatigue", "add": "15"},
                {"target": "lifespan", "add": "-1"},
                {"target": "injury", "add": "5"},
            ],
            "outcomes": [
                {"id": "champion", "label": "夺魁", "weight": "clamp(0.18 + (combat_power - 500) / 2600 + fortune / 500, 0.08, 0.72)", "effects": [
                    {"target": "reputation", "add": "14"},
                    {"target": "contribution", "add": "40"},
                    {"target": "spirit_stones", "add": "80"},
                    {"target": "disciples", "add": "3"},
                    {"target": "fortune", "add": "2"},
                ], "flavor": "剑气惊四座，掌门亲赐首座玉牌。"},
                {"id": "runnerup", "label": "惜败", "weight": "1 - clamp(0.18 + (combat_power - 500) / 2600 + fortune / 500, 0.08, 0.72)", "effects": [
                    {"target": "reputation", "add": "5"},
                    {"target": "contribution", "add": "10"},
                    {"target": "injury", "add": "8"},
                ], "flavor": "止步四强，却也替宗门挣了几分脸面。"},
            ],
        },
        {
            "id": "rest", "label": "静室养息", "category": "休整", "icon": "息",
            "description": "恢复疲惫、伤势、丹毒与心魔；进度慢，但能避免崩盘。",
            "requirements": [],
            "effects": [
                {"target": "fatigue", "add": "-30"},
                {"target": "injury", "add": "-18"},
                {"target": "pill_toxin", "add": "-10"},
                {"target": "inner_demon", "add": "-8"},
                {"target": "qi", "add": "15"},
                {"target": "lifespan", "add": "-1"},
                {"target": "cultivation", "add": "2"},
            ],
            "outcomes": [
                {"id": "deep", "label": "深度入定", "weight": "if(temperament >= 55, 0.45, 0.25)", "effects": [
                    {"target": "temperament", "add": "1"},
                    {"target": "inner_demon", "add": "-5"},
                    {"target": "cultivation", "add": "6"},
                ], "flavor": "一呼一吸绵长，杂念如尘落地。"},
                {"id": "calm", "label": "安神静养", "weight": "1 - if(temperament >= 55, 0.45, 0.25)", "effects": [], "flavor": "焚香静坐，精气稍复。"},
            ],
        },
        {
            "id": "tribulation", "label": "渡劫飞升", "category": "修行", "icon": "雷",
            "description": "渡劫境且修为圆满后引动九重雷劫；成功即飞升，失败非死即伤。",
            "requirements": [
                {"when": "realm >= 9", "message": "尚未到渡劫境，先突破至渡劫"},
                {"when": "cultivation >= 100", "message": "修为需积满 100 方可引动天劫"},
                {"when": "pills >= 1", "message": "至少备 1 瓶护心丹"},
                {"when": "lifespan >= 5", "message": "寿元不足 5 载，扛不住雷劫"},
                {"when": "mind_stability >= 45", "message": "心境不稳（需 45 以上），引劫必被心魔所乘"},
            ],
            "effects": [
                {"target": "pills", "add": "-1"},
                {"target": "qi", "add": "-50"},
                {"target": "lifespan", "add": "-5"},
                {"target": "fatigue", "add": "20"},
                {"target": "injury", "add": "10"},
            ],
            "outcomes": [
                {"id": "ascend", "label": "渡劫成功", "weight": "clamp(0.18 + mind_stability / 220 + fortune / 400 + (100 - inner_demon) / 500 - injury / 300, 0.08, 0.82)", "effects": [
                    {"target": "realm", "set": "10"},
                    {"target": "cultivation", "set": "0"},
                    {"target": "reputation", "add": "40"},
                    {"target": "inner_demon", "add": "-25"},
                    {"target": "spirit_stones", "add": "100"},
                ], "flavor": "九重雷海散作漫天金雨，仙门自云中缓缓开启。"},
                {"id": "fall", "label": "渡劫失败", "weight": "1 - clamp(0.18 + mind_stability / 220 + fortune / 400 + (100 - inner_demon) / 500 - injury / 300, 0.08, 0.82)", "effects": [
                    {"target": "injury", "add": "35"},
                    {"target": "inner_demon", "add": "18"},
                    {"target": "cultivation", "add": "-25"},
                    {"target": "lifespan", "add": "-8"},
                ], "flavor": "最后一道天雷贯顶而下，护心丹化作齑粉。"},
            ],
        },
    ],
    "endings": [
        {"id": "fall", "title": "身陨道消", "tone": "bad", "when": "injury >= 100", "summary": "旧伤与劫火一同反噬，这一世修行止于血泊之中。"},
        {"id": "demon", "title": "心魔夺舍", "tone": "bad", "when": "inner_demon >= 100", "summary": "念头里的低语终于压过了本心，镜中的人已不再是你。"},
        {"id": "lifespan", "title": "寿元耗尽", "tone": "bad", "when": "lifespan <= 0", "summary": "灯尽油枯，坐化于洞府蒲团之上，只余一室药香。"},
        {"id": "ascend", "title": "白日飞升", "tone": "good", "when": "realm >= 10", "summary": "雷海归寂，天门洞开，你的名字写入仙籍；三十载跋涉，终成传说。"},
        {"id": "sect_legend", "title": "开宗立派", "tone": "good", "when": "realm >= 6 and sect_strength >= 300 and reputation >= 80", "summary": "你与宗门彼此成就，山门香火绵延千年，后来者皆尊你一声祖师。"},
        {"id": "turn_limit", "title": "道途未竟", "tone": "neutral", "when": "turn >= 60", "summary": "六十载春秋掠过，你的道途仍在更远的山川之后。"},
    ],
    "writer_projection": {
        "focus": ["realm", "cultivation", "lifespan", "inner_demon", "injury", "qi", "sect_strength"],
        "max_events": 4,
        "summary": "只写本回合行动、结果与四载内的关键变化，不重算数值。",
        "instruction": "这是一段以「年」为单位的修仙宗门经营叙事。只依据投影中的数值、事件和结局写场景与人物反应；突破成败、丹毒、寿元、伤势与结局均由引擎裁决，不得自行改数或替玩家决定下一步。",
    },
    "autoplay": {
        "priority": ["tribulation", "breakthrough", "alchemy", "seclude", "rest", "sect_grand", "explore", "sect_duty", "lecture", "meditate"],
        "note": "用于自动试玩：优先试天劫/突破→炼丹补药→闭关→疲惫/伤势过高时休整。仅影响自动模拟，不影响玩家选择。",
    },
    # v2 扩展：声明式自定义面板（只选指标 + 版式，不执行代码）。
    "permissions": {
        "custom_panels": True,
        "rule_hooks": False,
        "scripts": False,
        "network": False,
        "filesystem": False,
    },
    "panels": [
        {
            "id": "path_overview",
            "title": "道途总览",
            "subtitle": "这一世走到哪里、还撑不撑得住",
            "style": "cards",
            "metrics": ["realm", "cultivation", "lifespan", "cultivation_speed", "breakthrough_rate", "inner_demon"],
            "footnote": "只读摘要：完整账本与近期变化见下方状态面板与事件日志。",
        },
        {
            "id": "body_mind",
            "title": "身心状态",
            "subtitle": "丹毒、伤势与道心",
            "style": "bars",
            "metrics": ["pill_toxin", "injury", "inner_demon", "mind_stability"],
            "footnote": "身心指标会把风险直观放大；数值永远以引擎账本为准。",
        },
    ],
}


def build_xiuxian_pack() -> dict[str, Any]:
    """返回可修改的 demo 字典（深拷贝，避免调用方改到模块常量）。"""
    return copy.deepcopy(_BASE)


def demo_mode_pack() -> ModePack:
    return ModePack.model_validate(build_xiuxian_pack())


__all__ = ["DEMO_PACK_ID", "build_xiuxian_pack", "demo_mode_pack"]
