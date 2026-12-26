# -*- coding: utf-8 -*-
"""StoryWeb v3 题材无关叙事织网的确定性门禁测试。

覆盖：
- 非时间 mystery × ensemble valid fixture（无 time_model/closure/time_events/trick_points）；
- time_loop × romance valid fixture（复用 closure v2 time fixture + StoryWeb）；
- legacy/skipped/Plan 反序列化兼容；
- 逐项变异（开卷线索、线索时序/原文、知情边界、承诺、关系弧、母题、因果、
  嵌套层、卷覆盖、复杂度、预算、时间循环装置与 closure 的联动）；
- 章节投影防泄底与 evaluate_gate 的 blocking 输出。
"""
from __future__ import annotations

from copy import deepcopy
import json

import pytest

from app.generation import story_plan as sp
from app.generation import story_web as sw
from app.generation.story_architect import (
    build_story_architect_brief,
    complexity_requirements,
)
from app.outline_qa import closure_consistency as cc
from app.outline_qa import story_web_consistency as swc
from app.outline_qa import time_consistency as tc
from app.outline_qa.gate import evaluate_gate

from test_closure_consistency import time_fixture


# ── fixtures ────────────────────────────────────────────────────────────────


def non_time_plan() -> dict:
    """非时间 mystery × ensemble：3 卷 12 章，2 个嵌套层、2 秘密、3 承诺、2 关系弧、1 母题。"""
    events = {
        1: "林桥在旧楼收到一只裂口灯罩，裂痕里藏着半枚铜扣和褪色纸条",
        2: "许棠在阅览室发现借阅卡写着同一个名字，日期却是三年前",
        3: "许棠把钟楼最后一扇门的钥匙交到林桥手里，嘱咐她不要独自上去",
        4: "周川翻开旧账本，发现账本缺页正对应停电那一夜",
        5: "两人在停电的档案室对峙，林桥承认自己偷偷改过借阅记录",
        6: "周川在旧钟楼找到被撕去的半页记录，决定先瞒着许棠",
        7: "林桥翻出合影，照片背面多出一行铅笔字，指向旧钟楼",
        8: "三人把证据摊在桌上，许棠选择不再替家族遮掩",
        9: "林桥当众揭开借阅卡背后的身份秘密，许棠承认自己三年前就借用了她的名字",
        10: "周川在旧钟楼敲响停摆的钟，三人把证据交给调查组",
        11: "许棠把最后一把钥匙放回灯罩，决定留下作证",
        12: "一年后，旧楼改成阅览室，灯罩挂在门口，三人在新照片前合影",
    }
    timeline = [
        {"chapter": c, "time": "夜" if c < 12 else "晨", "cause": f"第{c}章的查证推进",
         "event": events[c], "tension": 2 if c < 9 else (4 if c < 12 else 5)}
        for c in range(1, 13)
    ]
    characters = [
        {"name": "林桥", "debut": 1, "desire": "查清旧案", "motive": "不让许棠独自背锅",
         "flaw": "总想自己扛下真相", "change": "学会把证据交给同伴"},
        {"name": "周川", "debut": 1, "desire": "护住妹妹", "motive": "弥补三年前的沉默",
         "flaw": "先隐瞒再补救", "change": "在钟楼当众说出改账真相"},
        {"name": "许棠", "debut": 1, "desire": "保住家族体面", "motive": "害怕旧事牵连林桥",
         "flaw": "用替人遮掩代替坦白", "change": "选择留下作证"},
    ]
    relationships = [
        {"left": "林桥", "right": "周川", "initial_state": "同层旧同事，互相试探",
         "each_desire": "林桥想查案；周川想护妹", "dependency": "彼此握着对方需要的一半证据",
         "tension": "周川隐瞒停电夜的证词", "target_state": "从互相试探到并肩作证",
         "checkpoints": [
             {"chapter": 2, "pressure": "账本缺页被林桥先发现", "choice": "周川主动请缨一起查",
              "effect": "两人开始交换线索", "cost": "周川失去独自处理的时间"},
             {"chapter": 5, "pressure": "档案室停电对峙", "choice": "林桥承认自己改过记录",
              "effect": "周川第一次交出部分真话", "cost": "两人的信任重新计价"},
             {"chapter": 8, "pressure": "证据摊上桌面", "choice": "两人同时选择不再遮掩",
              "effect": "搭档关系变成共同署名作证", "cost": "两人都失去退路"},
         ]},
        {"left": "林桥", "right": "许棠", "initial_state": "表姐妹，表面亲密",
         "each_desire": "林桥想听真话；许棠想护住林桥", "dependency": "许棠握着林桥的身世线索",
         "tension": "许棠用替林桥遮掩代替坦白", "target_state": "从替对方遮掩到共同面对",
         "checkpoints": [
             {"chapter": 3, "pressure": "钟楼钥匙被交到林桥手里", "choice": "许棠让林桥独自上楼",
              "effect": "两人第一次分开行动", "cost": "许棠失去对进度的掌控"},
             {"chapter": 7, "pressure": "照片背面的铅笔字被读出", "choice": "许棠承认自己认得笔迹",
              "effect": "林桥开始怀疑她的身份故事", "cost": "许棠的遮掩出现裂缝"},
         ]},
    ]
    threads = [
        {"question": "是谁改了旧账本", "plant": 1, "clue": "半枚铜扣", "echo": 3,
         "escalation": "铜扣背面刻着旧钟楼编号", "resolve": 10,
         "answer": "周川为护妹妹撕去账页又改记录，最后在钟楼说出真相", "evidence": ["铜扣", "旧账本"]},
        {"question": "许棠为什么一直留着钟楼钥匙", "plant": 2, "clue": "钟楼钥匙", "echo": 6,
         "escalation": "钥匙齿痕与旧锁不符", "resolve": 8,
         "answer": "钥匙是许棠替林桥藏下的退路", "evidence": ["钟楼钥匙", "齿痕"]},
    ]
    web = {
        "version": 3, "profile": "universal", "complexity": "intricate",
        "devices": ["fair_play_mystery", "ensemble_web", "dual_pov"],
        "central_question": "旧楼停电夜被掩去的账页，究竟护住了谁",
        "thematic_answer": "真相不是把某个人推出去，而是三个人一起把灯点着",
        "layers": [
            {"id": "W0", "parent": "", "kind": "outer", "label": "旧楼调查主线",
             "start_chapter": 1, "end_chapter": 12, "rule": "公开调查与日常现实"},
            {"id": "W1", "parent": "W0", "kind": "embedded", "label": "三年前的停电夜",
             "start_chapter": 2, "end_chapter": 8, "rule": "只呈现当事人在当时知道的部分"},
            {"id": "W2", "parent": "W1", "kind": "counterstory", "label": "被忽略的许棠视角",
             "start_chapter": 3, "end_chapter": 7, "rule": "同一事件在许棠记忆里的另一种因果"},
        ],
        "nodes": [
            {"id": "n1", "chapter": 1, "layer": "W0", "kind": "setup",
             "label": "林桥收到裂口灯罩与半枚铜扣", "causes": []},
            {"id": "n5", "chapter": 2, "layer": "W1", "kind": "setup",
             "label": "周川在停电夜发现账本缺页", "causes": ["n1"]},
            {"id": "n8", "chapter": 4, "layer": "W2", "kind": "echo",
             "label": "许棠的旧借阅卡暴露同一个名字", "causes": ["n5"]},
            {"id": "n2", "chapter": 5, "layer": "W0", "kind": "turn",
             "label": "林桥在档案室承认改过借阅记录", "causes": ["n1"]},
            {"id": "n6", "chapter": 6, "layer": "W1", "kind": "reveal",
             "label": "周川在旧钟楼找到被撕半页，确认改账人", "causes": ["n5", "n8"]},
            {"id": "n7", "chapter": 8, "layer": "W1", "kind": "payoff",
             "label": "三人摊开证据，许棠不再替家族遮掩", "causes": ["n2", "n6"]},
            {"id": "n3", "chapter": 9, "layer": "W0", "kind": "reveal",
             "label": "许棠当众揭开借阅卡上的身份秘密", "causes": ["n2", "n7"]},
            {"id": "n9", "chapter": 10, "layer": "W0", "kind": "payoff",
             "label": "周川敲响旧钟，三人把证据交给调查组", "causes": ["n3"]},
            {"id": "n4", "chapter": 12, "layer": "W0", "kind": "finale",
             "label": "旧楼改成阅览室，三人在新照片前合影", "causes": ["n9"]},
        ],
        "secrets": [
            {"id": "s1", "kind": "hidden_event", "question": "停电夜是谁改了旧账本",
             "truth": "周川为护妹妹撕去账页并改了借阅记录",
             "false_belief": "林桥以为是自己记错了停电夜",
             "reveal_chapter": 6, "reveal_node": "n6", "clue_ids": ["c1", "c2"],
             "truth_holders": ["周川"]},
            {"id": "s2", "kind": "identity", "question": "借阅卡上的名字属于谁",
             "truth": "许棠三年前就借用林桥的身份登记借阅",
             "false_belief": "许棠只是碰巧拿到旧借阅卡",
             "reveal_chapter": 9, "reveal_node": "n3", "clue_ids": ["c3", "c4"],
             "truth_holders": ["许棠"]},
        ],
        "clues": [
            {"id": "c1", "secret": "s1", "chapter": 1, "quote": "裂痕里藏着半枚铜扣",
             "surface": "灯罩裂口里卡着铜扣", "kind": "object"},
            {"id": "c2", "secret": "s1", "chapter": 4, "quote": "账本缺页",
             "surface": "账本被撕去一页", "kind": "document"},
            {"id": "c3", "secret": "s2", "chapter": 2, "quote": "借阅卡写着同一个名字",
             "surface": "旧借阅卡上的名字与林桥相同", "kind": "document"},
            {"id": "c4", "secret": "s2", "chapter": 7, "quote": "照片背面多出一行铅笔字",
             "surface": "合影背面有铅笔字", "kind": "object"},
        ],
        "knowledge": [
            {"id": "g1", "holder": "reader", "secret": "s1", "kind": "suspects",
             "chapter": 1, "via_clue": "c1"},
            {"id": "g2", "holder": "reader", "secret": "s1", "kind": "misled",
             "chapter": 4, "via_clue": "c2"},
            {"id": "g3", "holder": "reader", "secret": "s2", "kind": "suspects",
             "chapter": 2, "via_clue": "c3"},
            {"id": "g4", "holder": "reader", "secret": "s2", "kind": "misled",
             "chapter": 7, "via_clue": "c4"},
            {"id": "g5", "holder": "reader", "secret": "s1", "kind": "confirms",
             "chapter": 6, "via_clue": ""},
            {"id": "g6", "holder": "reader", "secret": "s2", "kind": "confirms",
             "chapter": 9, "via_clue": ""},
            {"id": "g7", "holder": "周川", "secret": "s1", "kind": "knows",
             "chapter": 4, "via_clue": "c2"},
            {"id": "g8", "holder": "许棠", "secret": "s2", "kind": "knows",
             "chapter": 2, "via_clue": "c3"},
        ],
        "promises": [
            {"id": "p1", "kind": "mystery", "text": "谁改了账本，为什么撕页",
             "opened_chapter": 1, "closes_chapter": 10,
             "payoff": "周川敲钟交出真账页", "payoff_node": "n9", "thread": 1},
            {"id": "p2", "kind": "character", "text": "许棠会否坦白钟楼钥匙的来处",
             "opened_chapter": 2, "closes_chapter": 8,
             "payoff": "许棠在证据桌前不再遮掩", "payoff_node": "n7", "thread": 2},
            {"id": "p3", "kind": "theme", "text": "三个人能否一起把灯点着",
             "opened_chapter": 1, "closes_chapter": 12,
             "payoff": "旧楼改成阅览室，灯罩重新亮起", "payoff_node": "n4", "thread": None},
        ],
        "bonds": [
            {"id": "b1", "pair": ["林桥", "周川"], "want": "一起查清旧案又保住彼此",
             "obstacle": "周川隐瞒停电夜的证词", "debt": "周川欠林桥一次不隐瞒的证词",
             "turning_points": [
                 {"chapter": 2, "choice": "周川主动请缨一起查",
                  "cost": "失去独自处理的时间", "shift": "从试探变成交换线索"},
                 {"chapter": 5, "choice": "林桥承认改过记录",
                  "cost": "暴露自己的软肋", "shift": "信任重新计价"},
                 {"chapter": 8, "choice": "两人同时不再遮掩",
                  "cost": "都失去退路", "shift": "搭档变成共同署名作证"},
             ], "payoff_chapter": 12, "payoff": "两人在旧楼新照片前把证词并列签名",
             "final_state": "从互相试探到并肩作证"},
            {"id": "b2", "pair": ["林桥", "许棠"], "want": "林桥想听真话，许棠想护住她",
             "obstacle": "许棠用替林桥遮掩代替坦白", "debt": "许棠欠林桥一次关于身世的坦白",
             "turning_points": [
                 {"chapter": 3, "choice": "许棠让林桥独自上楼",
                  "cost": "失去对进度的掌控", "shift": "两人第一次分开行动"},
                 {"chapter": 7, "choice": "许棠承认认得照片上的笔迹",
                  "cost": "遮掩出现裂缝", "shift": "林桥开始追问她的身份故事"},
             ], "payoff_chapter": 10,
             "payoff": "许棠把钥匙放回灯罩，当众承认借用林桥名字",
             "final_state": "从替对方遮掩到共同面对"},
        ],
        "motifs": [
            {"id": "m1", "name": "裂口灯罩", "plant_chapters": [1, 3],
             "turns": [
                 {"chapter": 5, "form": "灯罩被用来压住旧账本",
                  "meaning_shift": "它从证物变成三人共同守住的秘密"},
                 {"chapter": 8, "form": "灯罩挂在档案室门口",
                  "meaning_shift": "它从遮掩变成照亮公开的灯"},
             ], "payoff_chapter": 12,
             "payoff": "新阅览室门口也挂着一只裂口灯罩，灯亮着",
             "final_meaning": "裂痕不再需要遮掩，而成为光进来的地方"},
        ],
        "ending": {"final_node": "n4", "cutoff_chapter": 12,
                   "final_image": "新阅览室门口的灯罩亮着，三人在合影里笑", "final_motif": "m1"},
    }
    return {
        "overview": {
            "premise": "旧楼停电夜被撕去的账页",
            "synopsis": "林桥、周川、许棠在旧楼与三年前的停电夜之间追查缺页，最终一起把证据交给调查组。",
            "ending": "旧楼改成阅览室，三人在新照片前合影。",
        },
        "volumes": [
            {"title": "旧灯罩", "start": 1, "end": 4, "goal": "发现缺页与借阅卡", "turn": "铜扣指向旧钟楼"},
            {"title": "停电夜", "start": 5, "end": 8, "goal": "查清停电夜谁改了账本", "turn": "许棠选择不再遮掩"},
            {"title": "新照片", "start": 9, "end": 12, "goal": "揭开身份秘密并作证", "turn": "旧楼改成阅览室"},
        ],
        "timeline": timeline,
        "characters": characters,
        "relationships": relationships,
        "threads": threads,
        "time_model": None,
        "loop_layers": [],
        "time_events": [],
        "trick_points": [],
        "story_web": web,
    }


def time_romance_plan() -> dict:
    """时间循环 × 恋爱：复用 closure v2 time_fixture，另加顾言/关系弧与 StoryWeb。"""
    plan = time_fixture()
    plan["characters"].append({
        "name": "顾言", "debut": 1, "desire": "让阿澄离开循环",
        "motive": "替她承担遗忘的代价", "flaw": "把保护当成替她决定",
        "change": "把选择还给阿澄",
    })
    plan["relationships"] = [{
        "left": "阿澄", "right": "顾言", "initial_state": "雨夜渡口的旧识，彼此试探",
        "each_desire": "阿澄想找回姐姐；顾言想护她离开循环",
        "dependency": "顾言握着怀表与药瓶的真相，阿澄握着他的名字",
        "tension": "顾言用替她服安眠药代替坦白",
        "target_state": "从替对方承担的依赖，到并肩告别的恋人",
        "checkpoints": [
            {"chapter": 3, "pressure": "第十三声钟响后顾言首次出现",
             "choice": "他把伞递给她，自己留在雨里",
             "effect": "两人开始交换信息", "cost": "顾言暴露自己记得上一轮"},
            {"chapter": 8, "pressure": "第二轮记忆交叠",
             "choice": "顾言交出怀表却不解释药瓶",
             "effect": "阿澄开始怀疑他瞒了真相", "cost": "两人的信任出现裂缝"},
            {"chapter": 10, "pressure": "真相压上心头",
             "choice": "两人在旧钟前决定不再替对方承担",
             "effect": "关系从保护转为并肩", "cost": "都必须面对告别"},
        ],
    }]
    web = {
        "version": 3, "profile": "universal", "complexity": "intricate",
        "devices": ["time_loop", "nested_temporal_loop", "romance_debt"],
        "central_question": "每次回到同一夜，阿澄能否不再让顾言替她承担告别",
        "thematic_answer": "她亲手把船票交还，学会自己说出告别",
        "layers": [
            {"id": "W0", "parent": "", "kind": "outer", "label": "雨夜渡口的主循环",
             "start_chapter": 1, "end_chapter": 12, "rule": "每轮从午夜重置，只保留知识与关系余震"},
            {"id": "W1", "parent": "W0", "kind": "loop", "label": "河心木门里的旧日渡口",
             "start_chapter": 4, "end_chapter": 8, "rule": "旧日只呈现姐姐与顾言当时知道的片段"},
        ],
        "nodes": [
            {"id": "n1", "chapter": 1, "layer": "W0", "kind": "setup",
             "label": "阿澄在雨夜收到旧船票", "causes": []},
            {"id": "n2", "chapter": 4, "layer": "W1", "kind": "setup",
             "label": "顾言带她推开河心的木门", "causes": ["n1"]},
            {"id": "n3", "chapter": 6, "layer": "W1", "kind": "turn",
             "label": "她在旧账本前选择不再独自追溯", "causes": ["n2"]},
            {"id": "n4", "chapter": 8, "layer": "W1", "kind": "payoff",
             "label": "顾言把怀表交给她，自己留下挡住钟声", "causes": ["n3"]},
            {"id": "n5", "chapter": 9, "layer": "W0", "kind": "reveal",
             "label": "姐姐承认第一轮把船票藏进旧钟，阿澄明白已来过三次", "causes": ["n4"]},
            {"id": "n6", "chapter": 9, "layer": "W0", "kind": "payoff",
             "label": "阿澄把第一张船票交还姐姐，承诺自己承担告别", "causes": ["n4", "n5"]},
            {"id": "n7", "chapter": 11, "layer": "W0", "kind": "reveal",
             "label": "停摆的怀表重新走动，安眠药真相被当众说出", "causes": ["n6"]},
            {"id": "n8", "chapter": 11, "layer": "W0", "kind": "payoff",
             "label": "顾言当众承认替她服下安眠药，把选择还给她", "causes": ["n7"]},
            {"id": "n9", "chapter": 12, "layer": "W0", "kind": "finale",
             "label": "黎明前渡船离岸，阿澄与顾言在码头告别", "causes": ["n8"]},
        ],
        "secrets": [
            {"id": "s1", "kind": "hidden_event", "question": "谁把船票藏进旧钟",
             "truth": "姐姐在第一轮把船票藏进旧钟，让阿澄反复回到渡口",
             "false_belief": "阿澄以为船票只是自己第一次带来的纪念",
             "reveal_chapter": 9, "reveal_node": "n5", "clue_ids": ["c1", "c2"],
             "truth_holders": ["姐姐"]},
            {"id": "s2", "kind": "hidden_event", "question": "怀表为什么停在午夜",
             "truth": "每一次回溯都从午夜重置，顾言替阿澄服下安眠药以保住记忆",
             "false_belief": "怀表停摆只是渡口的巧合",
             "reveal_chapter": 11, "reveal_node": "n7", "clue_ids": ["c3", "c4"],
             "truth_holders": ["顾言"]},
        ],
        "clues": [
            {"id": "c1", "secret": "s1", "chapter": 2, "quote": "褪色印章",
             "surface": "船票背面盖着褪色印章", "kind": "object"},
            {"id": "c2", "secret": "s1", "chapter": 5, "quote": "停摆的怀表",
             "surface": "姐姐留下的半张船票旁有停摆的怀表", "kind": "object"},
            {"id": "c3", "secret": "s2", "chapter": 3, "quote": "钟声敲了十三下",
             "surface": "子夜钟声比平时多响一下", "kind": "pattern"},
            {"id": "c4", "secret": "s2", "chapter": 7, "quote": "药瓶标签写着安眠",
             "surface": "旧药瓶标签被撕去一半", "kind": "document"},
        ],
        "knowledge": [
            {"id": "g1", "holder": "reader", "secret": "s1", "kind": "suspects",
             "chapter": 2, "via_clue": "c1"},
            {"id": "g2", "holder": "reader", "secret": "s1", "kind": "misled",
             "chapter": 5, "via_clue": "c2"},
            {"id": "g3", "holder": "reader", "secret": "s2", "kind": "suspects",
             "chapter": 3, "via_clue": "c3"},
            {"id": "g4", "holder": "reader", "secret": "s2", "kind": "misled",
             "chapter": 7, "via_clue": "c4"},
            {"id": "g5", "holder": "reader", "secret": "s1", "kind": "confirms",
             "chapter": 9, "via_clue": ""},
            {"id": "g6", "holder": "reader", "secret": "s2", "kind": "confirms",
             "chapter": 11, "via_clue": ""},
            {"id": "g7", "holder": "姐姐", "secret": "s1", "kind": "knows",
             "chapter": 2, "via_clue": "c1"},
            {"id": "g8", "holder": "顾言", "secret": "s2", "kind": "knows",
             "chapter": 4, "via_clue": ""},
        ],
        "promises": [
            {"id": "p1", "kind": "mystery", "text": "谁把船票藏进旧钟",
             "opened_chapter": 1, "closes_chapter": 9,
             "payoff": "姐姐承认藏票，阿澄决定自己告别", "payoff_node": "n6", "thread": 1},
            {"id": "p2", "kind": "mystery", "text": "怀表为什么停在午夜",
             "opened_chapter": 2, "closes_chapter": 11,
             "payoff": "顾言承认停药真相，把选择还给阿澄", "payoff_node": "n8", "thread": 2},
            {"id": "p3", "kind": "romance", "text": "阿澄与顾言能否不再用失约保护彼此",
             "opened_chapter": 1, "closes_chapter": 12,
             "payoff": "两人在黎明前把告别说出口", "payoff_node": "n9", "thread": None},
        ],
        "bonds": [
            {"id": "b1", "pair": ["阿澄", "顾言"], "want": "阿澄想找回姐姐；顾言想护她离开循环",
             "obstacle": "顾言用替她服安眠药代替坦白", "debt": "顾言欠阿澄一次知情的选择与告别",
             "turning_points": [
                 {"chapter": 3, "choice": "顾言把伞递给她，自己留在雨里",
                  "cost": "暴露自己记得上一轮", "shift": "两人开始交换信息"},
                 {"chapter": 8, "choice": "顾言交出怀表却不解释药瓶",
                  "cost": "信任出现裂缝", "shift": "阿澄开始怀疑他瞒了真相"},
                 {"chapter": 10, "choice": "两人决定不再替对方承担",
                  "cost": "都必须面对告别", "shift": "关系从保护转为并肩"},
             ], "payoff_chapter": 12, "payoff": "顾言把怀表交给阿澄，阿澄亲口说出告别",
             "final_state": "不再是替对方承担的依赖，而是并肩告别的恋人"},
        ],
        "motifs": [
            {"id": "m1", "name": "停摆的怀表", "plant_chapters": [1, 4],
             "turns": [
                 {"chapter": 6, "form": "怀表在第二轮自行走动",
                  "meaning_shift": "它从静止的纪念变成倒计时的提醒"},
                 {"chapter": 9, "form": "怀表被阿澄握在手里",
                  "meaning_shift": "它从姐姐的秘密变成阿澄自己的选择"},
             ], "payoff_chapter": 12,
             "payoff": "黎明前怀表重新走动，阿澄把它交还顾言",
             "final_meaning": "时间不再是困住她的循环，而是她愿意亲口告别的一刻"},
        ],
        "ending": {"final_node": "n9", "cutoff_chapter": 12,
                   "final_image": "黎明前的渡口，船离岸，阿澄与顾言在码头上挥手",
                   "final_motif": "m1"},
    }
    plan["story_web"] = web
    return plan


def qa_characters(plan: dict) -> list[dict]:
    """给 evaluate_gate 的基础人物检查用的 QA 形状人物卡（Plan 人物卡字段不同）。"""
    return [
        {"name": c["name"], "role": "主要人物",
         "motivation": str(c.get("desire") or "推动故事"),
         "first_chapter": c.get("debut", 1),
         "arc": str(c.get("change") or "从起点到终点的可见变化")}
        for c in plan.get("characters", [])
    ]


def outline_for(plan: dict) -> list[str]:
    """每章一条、彼此不同的章纲行，满足 evaluate_gate 的基础标题/相似度检查。"""
    rows = []
    for event in plan["timeline"]:
        chapter = event["chapter"]
        text = str(event["event"])
        rows.append(f"第{chapter}章《{text[:4]}》：{text}。随后局面继续变化，第{chapter}个选择留下新后果。")
    return rows


def _codes(result) -> set[str]:
    return {item.code for item in result.violations}


def _clue(plan: dict, clue_id: str) -> dict:
    return next(c for c in plan["story_web"]["clues"] if c["id"] == clue_id)


def _grant(plan: dict, grant_id: str) -> dict:
    return next(g for g in plan["story_web"]["knowledge"] if g["id"] == grant_id)


def _promise(plan: dict, promise_id: str) -> dict:
    return next(p for p in plan["story_web"]["promises"] if p["id"] == promise_id)


def _node(plan: dict, node_id: str) -> dict:
    return next(n for n in plan["story_web"]["nodes"] if n["id"] == node_id)


# ── 合法路径 ────────────────────────────────────────────────────────────────


def test_non_time_mystery_ensemble_fixture_passes_gates_without_time_or_closure():
    plan = non_time_plan()
    web = plan["story_web"]
    assert plan["time_model"] is None
    assert "closure" not in plan
    assert plan["time_events"] == [] and plan["trick_points"] == [] and plan["loop_layers"] == []
    # 结构丰富度：≥2 nested layers、≥2 secrets、≥3 promises、bonds、≥1 motif、opening clues
    assert len(web["layers"]) == 3
    assert sum(1 for layer in web["layers"] if layer["parent"]) >= 2
    assert len(web["secrets"]) >= 2
    assert len(web["promises"]) >= 3
    assert len(web["bonds"]) >= 1 and len(web["motifs"]) >= 1
    for secret in web["secrets"]:
        chapters = [_clue(plan, cid)["chapter"] for cid in secret["clue_ids"]]
        assert any(chapter <= plan["volumes"][0]["end"] for chapter in chapters)

    parsed = sp.Plan.model_validate(plan)
    assert parsed.story_web is not None
    assert parsed.story_web.version == 3 and parsed.story_web.profile == "universal"
    assert parsed.story_web.complexity == "intricate"
    assert parsed.time_model is None and parsed.closure is None

    result = swc.story_web_gate(plan)
    assert result.status == "pass", [(v.code, v.message) for v in result.violations]
    assert result.violations == ()
    assert set(result.checks) == set(swc.STORY_WEB_CHECK_KEYS)
    assert all(value["ok"] is True for value in result.checks.values())
    assert result.semantic == "not_run"
    assert len(result.plan_hash) == 64
    assert result.stats["layers"] == 3 and result.stats["nested_layers"] == 2
    assert result.stats["secrets"] == 2 and result.stats["promises"] == 3
    # 同一 plan 的 hash 稳定；修改内容后 hash 改变
    assert swc.story_web_gate(non_time_plan()).plan_hash == result.plan_hash
    other = non_time_plan()
    other["story_web"]["central_question"] = "另一个问题"
    assert swc.story_web_gate(other).plan_hash != result.plan_hash

    gate = evaluate_gate(outline_for(plan), plan["timeline"], qa_characters(plan), plan=plan)
    assert gate.status == "pass", gate.blocking
    assert gate.checks["story_web"]["status"] == "pass"
    assert gate.checks["story_web"]["semantic"] == "not_run"
    assert set(gate.checks["story_web"]["checks"]) == set(swc.STORY_WEB_CHECK_KEYS)
    assert "closure" not in gate.checks
    # 旧路径：无 time_model 时 time 仍按既有行为记为 skipped（不是新增的 story_web key）
    assert gate.checks["time"] == {"status": "skipped"}
    assert gate.checks["structure"]["status"] == "pass"
    assert not any("[story_web_" in item for item in gate.blocking)


def test_time_loop_romance_fixture_passes_time_closure_story_web_and_evaluate_gate():
    plan = time_romance_plan()
    web = plan["story_web"]
    assert sw.temporal_loop_required(plan) is True
    assert {"time_loop", "nested_temporal_loop"} <= set(web["devices"])
    assert len(web["bonds"]) == 1 and web["bonds"][0]["pair"] == ["阿澄", "顾言"]
    assert len(web["motifs"]) == 1

    parsed = sp.Plan.model_validate(plan)
    assert parsed.time_model is not None and parsed.time_model.kind == "branching"
    assert parsed.closure is not None and parsed.closure.version == 2
    assert parsed.closure.profile == "time"
    assert parsed.story_web is not None and parsed.story_web.version == 3
    assert sp.validate_limits(plan) == []

    assert tc.time_gate(plan).status == "pass"
    assert cc.closure_gate(plan).status == "pass", cc.closure_gate(plan).violations
    sw_result = swc.story_web_gate(plan)
    assert sw_result.status == "pass", [(v.code, v.message) for v in sw_result.violations]
    assert sw_result.stats["temporal_loop_required"] is True
    # require_temporal_closure=False 时也 pass（该参数只影响时间装置联动校验，不是放水）
    assert swc.story_web_gate(plan, require_temporal_closure=False).status == "pass"

    gate = evaluate_gate(outline_for(plan), plan["timeline"], qa_characters(plan), plan=plan)
    assert gate.status == "pass", gate.blocking
    for key in ("structure", "time", "closure", "story_web"):
        assert gate.checks[key]["status"] == "pass", (key, gate.checks[key])
    assert not any("[story_web_" in item or "[early_truth" in item for item in gate.blocking)


def test_skipped_without_story_web_and_legacy_keys_unchanged():
    for value in (None, {"volumes": []}, time_fixture()):
        result = swc.story_web_gate(value)
        assert result.status == "skipped"
        assert result.violations == () and result.checks == {}
        assert result.semantic == "not_run"
        assert result.stats["story_web_present"] is False
        assert result.to_dict()["status"] == "skipped"

    # Legacy JSON / 老 Plan 无 story_web 仍反序列化；新字段默认为 None
    legacy_time = time_fixture()
    parsed = sp.Plan.model_validate(legacy_time)
    assert parsed.story_web is None
    assert parsed.closure is not None and parsed.time_model is not None

    legacy_non_time = non_time_plan()
    legacy_non_time.pop("story_web")
    parsed2 = sp.Plan.model_validate(legacy_non_time)
    assert parsed2.story_web is None
    assert swc.story_web_gate(legacy_non_time).status == "skipped"

    # 无 story_web 时 gate 不多出 story_web key；旧 closure/time/structure 行为不变
    plain = evaluate_gate(outline_for(non_time_plan()), non_time_plan()["timeline"],
                          qa_characters(non_time_plan()))
    assert "story_web" not in plain.checks
    assert "closure" not in plain.checks and "time" not in plain.checks
    legacy_gate = evaluate_gate(outline_for(time_fixture()), time_fixture()["timeline"],
                                qa_characters(time_fixture()), plan=time_fixture())
    assert "story_web" not in legacy_gate.checks
    assert legacy_gate.checks["closure"]["status"] == "pass"
    assert legacy_gate.checks["time"]["status"] == "pass"
    assert legacy_gate.checks["structure"]["status"] == "pass"
    assert set(legacy_gate.checks["time"]) == {"status", "checks"}

    no_time_gate = evaluate_gate(outline_for(legacy_non_time), legacy_non_time["timeline"],
                                 qa_characters(legacy_non_time), plan=legacy_non_time)
    assert "story_web" not in no_time_gate.checks and "closure" not in no_time_gate.checks
    assert no_time_gate.checks["time"]["status"] == "skipped"


def test_story_web_non_dict_and_alignment_errors_block():
    for bad in ("not-a-dict", 3, ["x"]):
        plan = non_time_plan()
        plan["story_web"] = bad
        result = swc.story_web_gate(plan)
        assert result.status == "block"
        assert "story_web_alignment_violation" in _codes(result)

    for mutate in (
        lambda web: web.update(version=2),
        lambda web: web.update(profile="time"),
        lambda web: web.update(complexity="legendary"),
        lambda web: web["devices"].append("unknown_device"),
    ):
        plan = non_time_plan()
        mutate(plan["story_web"])
        result = swc.story_web_gate(plan)
        assert result.status == "block"
        assert "story_web_alignment_violation" in _codes(result)
        assert result.checks["alignment"]["ok"] is False


# ── 逐项变异：秘密/线索/知情 ────────────────────────────────────────────────


def test_opening_clue_missing():
    plan = non_time_plan()
    # 把 s2 的两条线索移到首卷（1–4 章）之后，但仍早于 reveal=9；s1 仍有开卷线索
    c3 = _clue(plan, "c3")
    c3.update(chapter=5, quote="停电的档案室")
    _grant(plan, "g3")["chapter"] = 5
    result = swc.story_web_gate(plan)
    assert result.status == "block"
    assert "story_web_opening_clue_missing" in _codes(result)
    assert result.checks["clues"]["ok"] is False
    gate = evaluate_gate(outline_for(plan), plan["timeline"], qa_characters(plan), plan=plan)
    assert gate.status == "block"
    assert gate.checks["story_web"]["status"] == "block"
    assert "story_web_opening_clue_missing" in gate.checks["story_web"]["violations"]
    assert any("[story_web_opening_clue_missing]" in item for item in gate.blocking)


def test_clue_after_reveal():
    plan = non_time_plan()
    # c4 属于 s2（reveal=9），移到揭示章当章
    c4 = _clue(plan, "c4")
    c4.update(chapter=9, quote="借阅卡背后的身份秘密")
    _grant(plan, "g4")["chapter"] = 9
    result = swc.story_web_gate(plan)
    assert "story_web_clue_after_reveal" in _codes(result)
    assert result.checks["clues"]["ok"] is False


def test_clue_quote_missing_from_timeline():
    plan = non_time_plan()
    _clue(plan, "c1")["quote"] = "根本不存在的线索"
    result = swc.story_web_gate(plan)
    assert "story_web_clue_quote_missing" in _codes(result)
    assert result.checks["clues"]["ok"] is False
    gate = evaluate_gate(outline_for(plan), plan["timeline"], qa_characters(plan), plan=plan)
    assert gate.status == "block"
    assert "story_web_clue_quote_missing" in gate.checks["story_web"]["violations"]
    assert any("[story_web_clue_quote_missing]" in item for item in gate.blocking)


def test_reveal_and_payoff_accept_causal_beats_but_reject_setup_or_echo():
    # 真实模型实测：模型自然把终章揭晓落在 finale、把第 11 章承重转折落在 turn；
    # 它们都已在揭示/兑现章的因果主链上，门禁按「同章承重节点」验收，不再按字面
    # reveal/payoff 标签卡死；但 setup/echo 仍不能冒充揭示或兑现节点。
    plan = non_time_plan()
    _node(plan, "n6")["kind"] = "reversal"
    result = swc.story_web_gate(plan)
    assert result.status == "pass", [(v.code, v.message) for v in result.violations]

    turn_payoff = non_time_plan()
    _node(turn_payoff, "n9")["kind"] = "turn"
    turn_result = swc.story_web_gate(turn_payoff)
    assert turn_result.status == "pass", [(v.code, v.message) for v in turn_result.violations]

    final_plan = non_time_plan()
    s2 = next(s for s in final_plan["story_web"]["secrets"] if s["id"] == "s2")
    s2["reveal_chapter"] = 12
    s2["reveal_node"] = "n4"  # 终章 finale 直接承担最终秘密揭示
    _grant(final_plan, "g6")["chapter"] = 12
    final_result = swc.story_web_gate(final_plan)
    assert final_result.status == "pass", [(v.code, v.message) for v in final_result.violations]

    bad_payoff = non_time_plan()
    _node(bad_payoff, "n9")["kind"] = "echo"
    bad_payoff_result = swc.story_web_gate(bad_payoff)
    assert "story_web_promise_unclosed" in _codes(bad_payoff_result)
    assert bad_payoff_result.status == "block"

    bad_reveal = non_time_plan()
    _node(bad_reveal, "n6")["kind"] = "setup"
    bad_reveal_result = swc.story_web_gate(bad_reveal)
    assert "story_web_secret_reveal_invalid" in _codes(bad_reveal_result)
    assert bad_reveal_result.status == "block"


def test_reader_confirms_before_reveal_is_boundary_violation():
    plan = non_time_plan()
    _grant(plan, "g5")["chapter"] = 5  # s1 reveal=6
    result = swc.story_web_gate(plan)
    assert "story_web_knowledge_boundary" in _codes(result)
    assert result.checks["knowledge"]["ok"] is False


def test_reader_clue_not_surfaced_is_unnoticed():
    plan = non_time_plan()
    plan["story_web"]["knowledge"] = [
        g for g in plan["story_web"]["knowledge"] if g["id"] != "g2"
    ]
    result = swc.story_web_gate(plan)
    assert "story_web_clue_unnoticed" in _codes(result)
    assert result.checks["knowledge"]["ok"] is False


def test_truth_holder_without_knows_grant_is_boundary_violation():
    plan = non_time_plan()
    next(s for s in plan["story_web"]["secrets"] if s["id"] == "s1")["truth_holders"].append("许棠")
    result = swc.story_web_gate(plan)
    assert "story_web_knowledge_boundary" in _codes(result)
    assert result.checks["knowledge"]["ok"] is False


def test_unauthorized_character_knows_is_boundary_violation():
    plan = non_time_plan()
    plan["story_web"]["knowledge"].append({
        "id": "g9", "holder": "林桥", "secret": "s1", "kind": "knows",
        "chapter": 5, "via_clue": "",
    })
    result = swc.story_web_gate(plan)
    assert "story_web_knowledge_boundary" in _codes(result)
    assert result.checks["knowledge"]["ok"] is False


def test_reader_knows_early_is_boundary_violation():
    plan = non_time_plan()
    plan["story_web"]["knowledge"].append({
        "id": "g9", "holder": "reader", "secret": "s1", "kind": "knows", "chapter": 3,
    })
    result = swc.story_web_gate(plan)
    assert "story_web_knowledge_boundary" in _codes(result)


# ── 逐项变异：承诺 / 关系 / 母题 / 结局 ─────────────────────────────────────


def test_thread_without_promise_is_promise_unclosed():
    plan = non_time_plan()
    _promise(plan, "p2")["thread"] = None  # 数量仍为 3，不触发 complexity
    result = swc.story_web_gate(plan)
    assert "story_web_promise_unclosed" in _codes(result)
    assert result.checks["promises"]["ok"] is False


def test_promise_closes_mismatch_is_promise_unclosed():
    plan = non_time_plan()
    p2 = _promise(plan, "p2")
    p2["closes_chapter"] = 9  # thread 2 resolve=8，且 payoff_node n7 在第 8 章
    result = swc.story_web_gate(plan)
    assert "story_web_promise_unclosed" in _codes(result)
    assert result.checks["promises"]["ok"] is False


def test_bond_turning_point_not_in_relationship_checkpoints():
    plan = non_time_plan()
    bond = plan["story_web"]["bonds"][0]
    bond["turning_points"][0]["chapter"] = 4  # rel1 checkpoints = [2,5,8]
    result = swc.story_web_gate(plan)
    assert "story_web_bond_invalid" in _codes(result)
    assert result.checks["bonds"]["ok"] is False


def test_relationship_without_target_or_checkpoints_is_bond_invalid():
    plan = non_time_plan()
    plan["relationships"][0]["target_state"] = ""
    result = swc.story_web_gate(plan)
    assert "story_web_bond_invalid" in _codes(result)
    plan2 = non_time_plan()
    plan2["relationships"][1]["checkpoints"] = []
    result2 = swc.story_web_gate(plan2)
    assert "story_web_bond_invalid" in _codes(result2)


def test_missing_or_wrong_motif_final_is_ending_invalid():
    plan = non_time_plan()
    plan["story_web"]["ending"]["final_motif"] = "m9"
    result = swc.story_web_gate(plan)
    assert "story_web_ending_invalid" in _codes(result)
    assert result.checks["ending"]["ok"] is False
    gate = evaluate_gate(outline_for(plan), plan["timeline"], qa_characters(plan), plan=plan)
    assert gate.status == "block"
    assert any("[story_web_ending_invalid]" in item for item in gate.blocking)

    plan2 = non_time_plan()
    plan2["story_web"]["motifs"][0]["payoff_chapter"] = 11  # final_motif 必须落在末章 12
    result2 = swc.story_web_gate(plan2)
    assert "story_web_ending_invalid" in _codes(result2)


def test_opening_motif_missing_is_specific_code():
    plan = non_time_plan()
    plan["story_web"]["motifs"][0]["plant_chapters"] = [7, 8]
    plan["story_web"]["motifs"][0]["turns"] = [
        {"chapter": 9, "form": "灯罩被移进阅览室", "meaning_shift": "它开始照亮别人"},
    ]
    result = swc.story_web_gate(plan)
    assert "story_web_opening_motif_missing" in _codes(result)
    assert result.checks["motifs"]["ok"] is False


# ── 逐项变异：因果图 / 层 / 卷 ──────────────────────────────────────────────


def test_cause_cycle_is_rejected_without_time_inversion():
    plan = non_time_plan()
    web = plan["story_web"]
    # 同章加入 n10 与 n2 互相作为原因：环，但章号相同不构成时间倒流
    web["nodes"].append({
        "id": "n10", "chapter": 5, "layer": "W0", "kind": "echo",
        "label": "额外回响", "causes": ["n2"],
    })
    _node(plan, "n4")["causes"].append("n10")
    _node(plan, "n2")["causes"].append("n10")
    result = swc.story_web_gate(plan)
    assert "story_web_causal_cycle" in _codes(result)
    assert "story_web_causal_time_inversion" not in _codes(result)
    assert result.checks["causality"]["ok"] is False


def test_cause_from_later_chapter_is_time_inversion_not_cycle():
    plan = non_time_plan()
    web = plan["story_web"]
    web["nodes"].append({
        "id": "n10", "chapter": 11, "layer": "W0", "kind": "echo",
        "label": "后被发现的旧钟记录", "causes": [],
    })
    _node(plan, "n4")["causes"].append("n10")
    _node(plan, "n2")["causes"].append("n10")  # n2 第5章由第11章 n10 驱动
    result = swc.story_web_gate(plan)
    assert "story_web_causal_time_inversion" in _codes(result)
    assert "story_web_causal_cycle" not in _codes(result)
    assert result.checks["causality"]["ok"] is False


def test_node_that_cannot_reach_finale_is_orphan():
    plan = non_time_plan()
    plan["story_web"]["nodes"].append({
        "id": "n10", "chapter": 11, "layer": "W0", "kind": "echo",
        "label": "断头支线", "causes": [],
    })
    result = swc.story_web_gate(plan)
    assert "story_web_node_orphan" in _codes(result)
    assert result.checks["causality"]["ok"] is False


def test_nested_layer_span_outside_parent_is_layer_invalid():
    plan = non_time_plan()
    next(layer for layer in plan["story_web"]["layers"] if layer["id"] == "W2")["end_chapter"] = 10
    result = swc.story_web_gate(plan)
    assert "story_web_layer_invalid" in _codes(result)
    assert result.checks["layers"]["ok"] is False


def test_layer_without_bridge_to_parent_is_layer_disconnected():
    plan = non_time_plan()
    # 去掉 W1→W2 的 n5→n8 与 W2→W1 的 n8→n6；让 n8 直接汇入 W0 的 n3，保证仍可达终章
    _node(plan, "n8")["causes"] = []
    node_n6 = _node(plan, "n6")
    node_n6["causes"] = [c for c in node_n6["causes"] if c != "n8"]
    _node(plan, "n3")["causes"].append("n8")
    result = swc.story_web_gate(plan)
    assert "story_web_layer_disconnected" in _codes(result)
    assert "story_web_node_orphan" not in _codes(result)
    assert result.checks["layers"]["ok"] is False


def test_empty_layer_is_layer_disconnected():
    plan = non_time_plan()
    plan["story_web"]["layers"].append({
        "id": "W3", "parent": "W0", "kind": "case", "label": "空层",
        "start_chapter": 1, "end_chapter": 12, "rule": "无节点",
    })
    result = swc.story_web_gate(plan)
    assert "story_web_layer_disconnected" in _codes(result)


def test_volume_without_node_is_volume_uncovered():
    plan = non_time_plan()
    # 第 3 章没有节点；把它单独拆成一卷 → 该卷无节点，但线索首卷条件仍成立
    plan["volumes"] = [
        {"title": "卷一", "start": 1, "end": 2, "goal": "发现线索", "turn": "铜扣出现"},
        {"title": "空卷", "start": 3, "end": 3, "goal": "过渡", "turn": "无人承重"},
        {"title": "余波", "start": 4, "end": 12, "goal": "收束", "turn": "旧楼新生"},
    ]
    result = swc.story_web_gate(plan)
    assert "story_web_volume_uncovered" in _codes(result)
    assert result.checks["layers"]["ok"] is False


def test_multiple_finale_nodes_is_ending_invalid():
    plan = non_time_plan()
    plan["story_web"]["nodes"].append({
        "id": "n10", "chapter": 11, "layer": "W0", "kind": "finale",
        "label": "另一个终章", "causes": ["n9"],
    })
    result = swc.story_web_gate(plan)
    assert "story_web_ending_invalid" in _codes(result)


# ── 复杂度 / 预算 / 时间装置联动 ────────────────────────────────────────────


def test_missing_device_minimum_is_complexity_unmet():
    plan = non_time_plan()
    plan["story_web"]["devices"] = ["fair_play_mystery"]  # intricate 至少 2 个装置
    result = swc.story_web_gate(plan)
    assert "story_web_complexity_unmet" in _codes(result)
    assert result.checks["complexity"]["ok"] is False


def test_raising_declared_complexity_without_content_is_complexity_unmet():
    plan = non_time_plan()
    plan["story_web"]["complexity"] = "maximal"
    result = swc.story_web_gate(plan)
    assert "story_web_complexity_unmet" in _codes(result)
    assert result.checks["complexity"]["ok"] is False
    # maximal 需要每秘密 3 条不同章线索
    assert "story_web_clue_missing" in _codes(result)


def test_budget_violations_do_not_truncate_and_mark_checks():
    # nodes 超限
    plan = non_time_plan()
    extra = sw.SW_NODES_MAX - len(plan["story_web"]["nodes"]) + 1
    for i in range(extra):
        plan["story_web"]["nodes"].append({
            "id": f"n{100 + i}", "chapter": 1, "layer": "W0", "kind": "setup",
            "label": "预算探针节点", "causes": [],
        })
    total_nodes = len(plan["story_web"]["nodes"])
    assert total_nodes == sw.SW_NODES_MAX + 1
    result = swc.story_web_gate(plan)
    assert "story_web_budget_exceeded" in _codes(result)
    assert len(plan["story_web"]["nodes"]) == total_nodes  # 不截断
    assert result.checks["alignment"]["ok"] is False
    assert result.checks["alignment"]["n"] >= 1

    # layers 超限
    plan2 = non_time_plan()
    for i in range(3, sw.SW_LAYERS_MAX + 1):
        plan2["story_web"]["layers"].append({
            "id": f"W{i}", "parent": "W0", "kind": "case", "label": f"多余层{i}",
            "start_chapter": 1, "end_chapter": 12, "rule": "",
        })
    total_layers = len(plan2["story_web"]["layers"])
    assert total_layers == sw.SW_LAYERS_MAX + 1
    result2 = swc.story_web_gate(plan2)
    assert "story_web_budget_exceeded" in _codes(result2)
    assert len(plan2["story_web"]["layers"]) == total_layers
    assert result2.checks["alignment"]["ok"] is False

    # clues 超限
    plan3 = non_time_plan()
    s1 = next(s for s in plan3["story_web"]["secrets"] if s["id"] == "s1")
    existing = len(plan3["story_web"]["clues"])
    for i in range(sw.SW_CLUES_MAX - existing + 1):
        cid = f"c{100 + i}"
        plan3["story_web"]["clues"].append({
            "id": cid, "secret": "s1", "chapter": 1, "quote": "裂痕里藏着半枚铜扣",
            "surface": "重复线索", "kind": "object",
        })
        s1["clue_ids"].append(cid)
    total_clues = len(plan3["story_web"]["clues"])
    assert total_clues == sw.SW_CLUES_MAX + 1
    result3 = swc.story_web_gate(plan3)
    assert "story_web_budget_exceeded" in _codes(result3)
    assert len(plan3["story_web"]["clues"]) == total_clues
    assert result3.checks["alignment"]["ok"] is False

    # story_web JSON 超限
    plan4 = non_time_plan()
    plan4["story_web"]["central_question"] = "长" * sw.SW_JSON_MAX
    result4 = swc.story_web_gate(plan4)
    assert "story_web_budget_exceeded" in _codes(result4)
    assert len(plan4["story_web"]["central_question"]) == sw.SW_JSON_MAX
    assert result4.checks["alignment"]["ok"] is False
    limits = sw.story_web_limit_violations(plan4)
    assert any(item.code == "story_web_budget_exceeded" and item.path == "story_web" for item in limits)


def test_temporal_loop_requires_closure_time_profile():
    # 缺 closure
    plan = time_romance_plan()
    del plan["closure"]
    result = swc.story_web_gate(plan)
    assert result.status == "block"
    assert "story_web_temporal_closure_required" in _codes(result)
    assert result.checks["temporal"]["ok"] is False
    assert swc.story_web_gate(plan, require_temporal_closure=False).status == "pass"

    # closure 存在但 profile=general
    plan2 = time_romance_plan()
    plan2["closure"]["profile"] = "general"
    result2 = swc.story_web_gate(plan2)
    assert "story_web_temporal_closure_required" in _codes(result2)
    # 注意：profile=general 且 time_model 非空时 closure 自身也不合法
    assert cc.closure_gate(plan2).status == "block"

    # closure profile=time 但内容坏 → temporal blocked
    plan3 = time_romance_plan()
    plan3["closure"]["grants"].append({
        "id": "g_early", "holder": "reader", "fact": "tf_returns",
        "event": "t5", "chapter": 5,
    })
    assert cc.closure_gate(plan3).status == "block"
    result3 = swc.story_web_gate(plan3)
    assert "story_web_temporal_closure_blocked" in _codes(result3)
    assert result3.checks["temporal"]["ok"] is False


def test_story_architect_brief_and_requirements():
    assert complexity_requirements("standard") == {
        "devices": 1, "nested_layers": 0, "nodes": 4, "secrets": 1,
        "promises": 2, "bonds": 1, "motifs": 1, "clues_per_secret": 2,
    }
    assert complexity_requirements("intricate")["nodes"] == 6
    assert complexity_requirements("intricate")["secrets"] == 2
    assert complexity_requirements("intricate")["promises"] == 3
    assert complexity_requirements("maximal")["nested_layers"] == 2
    assert complexity_requirements("maximal")["clues_per_secret"] == 3
    assert complexity_requirements("unknown") == complexity_requirements("intricate")

    brief = build_story_architect_brief(
        {"本轮要求": "写一个时间循环里的恋爱故事，她每次回到雨夜都要重新选择如何告别"},
        complexity="intricate", first_chapter=1, last_chapter=12, volume_ends=[4, 8, 12],
    )
    assert brief["complexity"] == "intricate"
    assert brief["temporal_loop_required"] is True
    assert {"time_loop", "nested_temporal_loop"} <= set(brief["devices"])
    assert "romance_debt" in brief["devices"]
    assert brief["first_volume_end"] == 4
    assert "开卷" in brief["opening_clue_rule"]

    non_time_brief = build_story_architect_brief(
        {"本轮要求": "写一个都市奇幻的群像悬疑故事，三个人在旧楼里查旧账"},
        complexity="intricate", first_chapter=1, last_chapter=12, volume_ends=[4, 8, 12],
    )
    assert non_time_brief["temporal_loop_required"] is False
    assert not ({"time_loop", "nested_temporal_loop"} & set(non_time_brief["devices"]))
    assert len(non_time_brief["layers"]) >= 2

    # 真实模型实测回归：作者明确写「不可依赖时间循环」，不能因关键词包含被误判成
    # loop_romance；否则会错误要求 time_loop/nested_temporal_loop 与 closure v2 time。
    negated_brief = build_story_architect_brief(
        {"本轮要求": "写都市奇幻群像悬疑与恋爱：旧物归还改写关系，不可依赖时间循环。"},
        complexity="intricate", first_chapter=1, last_chapter=12, volume_ends=[6, 12],
    )
    assert negated_brief["temporal_loop_required"] is False
    assert negated_brief["recipe"] == "nested_case"
    assert not ({"time_loop", "nested_temporal_loop"} & set(negated_brief["devices"]))
    # 提醒「不要忘记时间循环的代价」仍是正向时间循环要求，不能被否定剥离。
    reminder_brief = build_story_architect_brief(
        {"本轮要求": "写一个时间循环故事，但不要忘记时间循环的代价。"},
        complexity="intricate", first_chapter=1, last_chapter=12, volume_ends=[6, 12],
    )
    assert reminder_brief["temporal_loop_required"] is True
    # 只要求双时间线/时间跳跃而没有循环：不套 loop 标签，不触发机械循环 closure。
    parallel_brief = build_story_architect_brief(
        {"本轮要求": "不要依赖时间循环；写双时间线恋爱与悬疑。"},
        complexity="intricate", first_chapter=1, last_chapter=12, volume_ends=[6, 12],
    )
    assert parallel_brief["temporal_loop_required"] is False
    assert parallel_brief["recipe"] == "dual_timeline_romance"
    assert "timeline_jump" in parallel_brief["devices"]


# ── 章节投影 / 防泄底 ───────────────────────────────────────────────────────


def test_chapter_guidance_hides_unrevealed_truth_and_unpaid_payoffs():
    plan = non_time_plan()
    web = plan["story_web"]
    truth_s1 = web["secrets"][0]["truth"]
    truth_s2 = web["secrets"][1]["truth"]
    payoff_p1 = web["promises"][0]["payoff"]
    payoff_p2 = web["promises"][1]["payoff"]
    payoff_p3 = web["promises"][2]["payoff"]

    # 第 1–5 章：两个秘密都未揭示；三个承诺的兑现文本都不应提前出现
    before = "\n".join(sw.story_web_chapter_guidance(plan, 1, 5))
    assert "StoryWeb v3" in before
    for secret in web["secrets"]:
        assert secret["truth"] not in before
    for payoff in (payoff_p1, payoff_p2, payoff_p3):
        assert payoff not in before
    # 线索的读者可见 surface 与 quote 应出现在提示中
    assert "裂痕里藏着半枚铜扣" in before
    assert "灯罩裂口里卡着铜扣" in before
    assert "旧借阅卡上的名字与林桥相同" in before

    # [1,6] 包含 s1 揭示章但起点早于揭示章：默认仍不得给出 truth
    spanning = "\n".join(sw.story_web_chapter_guidance(plan, 1, 6))
    assert truth_s1 not in spanning and truth_s2 not in spanning
    # 带 spoilers 才允许本段内的揭示章 truth；s2 尚未到期仍不得出现
    spanned_spoiler = "\n".join(sw.story_web_chapter_guidance(plan, 1, 6, include_spoilers=True))
    assert truth_s1 in spanned_spoiler and truth_s2 not in spanned_spoiler

    # 到达揭示章（start>=reveal）：默认即可输出该秘密 truth；后续秘密仍隐藏
    at_reveal = "\n".join(sw.story_web_chapter_guidance(plan, 6, 6))
    assert truth_s1 in at_reveal and truth_s2 not in at_reveal
    at_reveal2 = "\n".join(sw.story_web_chapter_guidance(plan, 9, 9))
    assert truth_s2 in at_reveal2

    # 承诺兑现：p2 第 8 章兑现；范围 [2,8] 起点早于 closes，默认不输出 payoff 文本
    promise_span = "\n".join(sw.story_web_chapter_guidance(plan, 2, 8))
    assert payoff_p2 not in promise_span
    assert "本段必须给出可见兑现" in promise_span
    # 带 spoilers 或从兑现章开始才输出兑现文本
    assert payoff_p2 in "\n".join(sw.story_web_chapter_guidance(plan, 2, 8, include_spoilers=True))
    assert payoff_p2 in "\n".join(sw.story_web_chapter_guidance(plan, 8, 8))
    # 未到期承诺 p1（10 章）在 [2,8] 不得出现兑现文本
    assert payoff_p1 not in promise_span

    # 作者侧执行卡：揭示前隐藏，揭示后允许
    assert truth_s1 not in "\n".join(sw.story_web_execution_card(plan, 5, 5))
    assert truth_s1 in "\n".join(sw.story_web_execution_card(plan, 6, 6))
    assert truth_s2 not in "\n".join(sw.story_web_execution_card(plan, 6, 6))


def test_chapter_guidance_empty_for_legacy_or_out_of_range():
    assert sw.story_web_chapter_guidance(None, 1, 6) == []
    legacy = non_time_plan()
    legacy.pop("story_web")
    assert sw.story_web_chapter_guidance(legacy, 1, 6) == []
    assert sw.story_web_execution_card(legacy, 1, 6) == []
    plan = non_time_plan()
    assert sw.story_web_chapter_guidance(plan, 99, 99) == []

    text = "\n".join(sw.story_web_chapter_guidance(plan, 3, 5))
    assert "关系弧 b1" in text and "关系弧 b2" in text
    assert "母题 m1" in text
    assert "叙事层：W0" in text and "W1" in text and "W2" in text


def test_story_web_gate_is_pure_no_db_or_model_imports():
    source = open(swc.__file__, encoding="utf-8").read()
    for banned in ("sqlalchemy", "app.models", "app.llm", "openai", "provider", "SessionLocal"):
        assert banned not in source, banned
    assert "from app.agents" not in source
    assert "from app.generation import story_web" in source
