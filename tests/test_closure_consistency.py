# -*- coding: utf-8 -*-
"""ClosureContract v2 确定性闭合性门禁测试（纯函数，无 DB / 无模型）。

合法 fixture 是真正的两层嵌套时间结构：
- L0（3 轮，1..12 章）：R1 内嵌 L1；R2 为第 9–10 章；R3 为第 11–12 章；
- L1（2 轮，4..7 章）的两轮 parent_round 都指向 L0.R1，事件章号落入父轮范围；
- 每个 loop 都有真实回边（rewind w1）与 close/exit；回边引用 time_model 与 theory；
- 公平线索 [plant, reveal) 且逐字命中 timeline；reader 知识授予有 event/chapter 见证；
- threads/tricks/loops 的 close/reveal/exit 都能沿因果链到达 ending.final_event。
"""
from __future__ import annotations

from copy import deepcopy
import json

import pytest
from app.generation import story_plan as sp
from app.outline_qa import closure_consistency as cc
from app.outline_qa import time_consistency as tc
from app.outline_qa.gate import evaluate_gate

TRUTH_K1 = "阿澄已经三次回到同一个雨夜，船票是姐姐在第一轮藏进旧钟的"
TRUTH_K2 = "每一次回溯都从午夜重置，怀表记录轮次，药瓶让阿澄遗忘前两轮"


def time_fixture() -> dict:
    """真正合法的 v2 时间题材 fixture（也兼容 legacy time_gate 的 C1–C14）。"""
    plan = {
        "overview": {
            "premise": "雨夜渡口的钟声把阿澄送回同一天",
            "synopsis": "阿澄三次回到雨夜渡口，在姐姐留下的线索中查清船票与旧钟的约定，最终在黎明前解开循环。",
            "ending": "阿澄把船票交还姐姐，两人在黎明前解开旧约，渡船离岸。",
        },
        "volumes": [
            {"title": "第一夜", "start": 1, "end": 6, "goal": "找到失踪的姐姐",
             "turn": "旧钟敲了十三下，渡口回到更早的雨夜"},
            {"title": "回摆", "start": 7, "end": 12, "goal": "查清船票与怀表的真相",
             "turn": "阿澄承认自己已经来过三次，把船票交还姐姐"},
        ],
        "timeline": [
            {"chapter": 1, "time": "雨夜", "cause": "收到旧船票",
             "event": "阿澄回到渡口，雨幕里钟楼没有指针", "tension": 2},
            {"chapter": 2, "time": "雨夜", "cause": "旧船票背面有字",
             "event": "阿澄在灯下看见褪色印章与旧船票背面的刻痕", "tension": 2},
            {"chapter": 3, "time": "子夜", "cause": "印章指向钟楼",
             "event": "子夜渡口的钟声敲了十三下，记事本缺了一页", "tension": 3},
            {"chapter": 4, "time": "子夜", "cause": "钟声把她引向河心",
             "event": "河心浮出一扇写着归航的木门", "tension": 3},
            {"chapter": 5, "time": "旧日", "cause": "木门后是旧日渡口",
             "event": "她看见停摆的怀表与姐姐留下的半张船票", "tension": 3},
            {"chapter": 6, "time": "旧日", "cause": "船票缺角对不上",
             "event": "渡口的老账本记着两次相同的雨夜", "tension": 3},
            {"chapter": 7, "time": "旧日", "cause": "账本翻到末页",
             "event": "她发现药瓶标签写着安眠，钟声再响", "tension": 4},
            {"chapter": 8, "time": "雨夜", "cause": "两轮记忆交叠",
             "event": "阿澄回到渡口，这次手里攥着船票的存根", "tension": 4},
            {"chapter": 9, "time": "雨夜", "cause": "存根背面与印章吻合",
             "event": "姐姐承认第一轮把船票藏进旧钟，阿澄明白自己已来过三次", "tension": 5},
            {"chapter": 10, "time": "雨夜", "cause": "真相压上心头",
             "event": "阿澄决定不再让姐姐替自己守渡口", "tension": 4},
            {"chapter": 11, "time": "黎明前", "cause": "旧钟的齿轮开始倒转",
             "event": "停摆的怀表重新走动，安眠药的真相被当众说出", "tension": 5},
            {"chapter": 12, "time": "黎明", "cause": "最后一声钟响",
             "event": "阿澄把船票交还姐姐，两人在黎明前解开渡口的旧约，渡船离岸", "tension": 5},
        ],
        "characters": [
            {"name": "阿澄", "debut": 1, "desire": "找回姐姐", "motive": "不愿再失约",
             "flaw": "回避告别", "change": "主动承担离别", "arc_checkpoints": []},
            {"name": "姐姐", "debut": 1, "desire": "让阿澄离开循环", "motive": "保护妹妹",
             "flaw": "独自承担秘密", "change": "把真相交还阿澄", "arc_checkpoints": []},
        ],
        "relationships": [],
        "threads": [
            {"question": "谁把船票藏进旧钟", "plant": 2, "clue": "褪色印章", "echo": 5,
             "escalation": "姐姐在旧日渡口出现", "resolve": 9,
             "answer": "姐姐在第一轮把船票藏进旧钟，让阿澄反复回到渡口",
             "evidence": ["旧钟", "船票"],
             "echo_points": [
                 {"chapter": 5, "escalation": "姐姐在旧日渡口出现",
                  "interpretation_shift": "船票不是第一次出现",
                  "reader_knows": "阿澄可能不是第一次来到渡口",
                  "character_knows": "阿澄开始怀疑自己的记忆",
                  "cost": "手臂上的旧伤重新裂开"},
             ]},
            {"question": "怀表为什么停在午夜", "plant": 6, "clue": "停摆的怀表", "echo": 8,
             "escalation": "怀表在第二轮自行走动", "resolve": 11,
             "answer": "每一次回溯都从午夜重置，怀表是姐姐留下的计时器",
             "evidence": ["怀表", "午夜"],
             "echo_points": [
                 {"chapter": 8, "escalation": "怀表在第二轮自行走动",
                  "interpretation_shift": "重置由怀表触发",
                  "reader_knows": "循环有固定的起点",
                  "character_knows": "阿澄开始记录轮次",
                  "cost": "记起一次被抹掉的告别"},
             ]},
        ],
        "time_model": {
            "kind": "branching",
            "rules": [
                {"id": "r1", "kind": "carry", "text": "每次回到雨夜只保留知识与记忆"},
                {"id": "r2", "kind": "reset", "text": "物件与场景重置到第一夜"},
            ],
            "rewinds": [
                {"id": "w1", "name": "渡口回摆", "reach": "same_line_any",
                 "cost": "失去一段记忆", "precondition": "持有旧船票并听见第十三声钟"},
            ],
        },
        "loop_layers": [
            {"depth": 0, "span_start": 1, "span_end": 12, "rounds": 3,
             "entry": "trigger", "exit": "resolve", "carry": "knowledge",
             "reset": ["item"], "exclusive": ["渡口只在雨夜出现"]},
            {"depth": 1, "span_start": 2, "span_end": 8, "rounds": 2,
             "entry": "voluntary", "exit": "resolve", "carry": "memory",
             "reset": ["scene"], "exclusive": ["内层只在旧钟响起时开启"]},
        ],
        "time_events": [
            {"id": "t1", "chapter": 1, "layer": 0, "pass_no": 1,
             "time_label": "雨夜·第一轮进门", "kind": "loop_enter", "anchored": False,
             "failed_attempt": False, "cause": [], "effect": ["t2"]},
            {"id": "t2", "chapter": 2, "layer": 0, "pass_no": 1,
             "time_label": "灯下·票根初现", "kind": "plant", "anchored": False,
             "failed_attempt": False, "cause": ["t1"], "effect": ["t3"]},
            {"id": "t3", "chapter": 3, "layer": 0, "pass_no": 1,
             "time_label": "子夜·十三响", "kind": "echo", "anchored": False,
             "failed_attempt": False, "cause": ["t2"], "effect": ["t4"]},
            {"id": "t4", "chapter": 4, "layer": 1, "pass_no": 1,
             "time_label": "内层·木门开启", "kind": "loop_enter", "anchored": False,
             "failed_attempt": False, "cause": ["t3", "t7"], "effect": ["t5"]},
            {"id": "t5", "chapter": 5, "layer": 1, "pass_no": 1,
             "time_label": "内层·旧日渡口", "kind": "plant", "anchored": False,
             "failed_attempt": False, "cause": ["t4"], "effect": ["t6"]},
            {"id": "t6", "chapter": 6, "layer": 1, "pass_no": 2,
             "time_label": "内层·账本第二夜", "kind": "echo", "anchored": False,
             "failed_attempt": False, "cause": ["t5"], "effect": ["t7"]},
            {"id": "t7", "chapter": 7, "layer": 1, "pass_no": 2,
             "time_label": "内层·药瓶与钟声", "kind": "loop_exit", "anchored": False,
             "failed_attempt": False, "cause": ["t6"], "effect": ["t4", "t8"]},
            {"id": "t8", "chapter": 8, "layer": 0, "pass_no": 1,
             "time_label": "外层·存根回到雨夜", "kind": "loop_exit", "anchored": False,
             "failed_attempt": False, "cause": ["t7"], "effect": ["t9"]},
            {"id": "t9", "chapter": 9, "layer": 0, "pass_no": 2,
             "time_label": "外层·印章对位", "kind": "reveal", "anchored": False,
             "failed_attempt": False, "cause": ["t8", "t14"], "effect": ["t10"]},
            {"id": "t10", "chapter": 10, "layer": 0, "pass_no": 2,
             "time_label": "外层·决心留下", "kind": "resolve", "anchored": False,
             "failed_attempt": False, "cause": ["t9"], "effect": ["t11"]},
            {"id": "t11", "chapter": 11, "layer": 0, "pass_no": 2,
             "time_label": "外层·怀表重走", "kind": "reveal", "anchored": False,
             "failed_attempt": False, "cause": ["t10"], "effect": ["t12"]},
            {"id": "t12", "chapter": 12, "layer": 0, "pass_no": 3,
             "time_label": "末轮·黎明钟楼", "kind": "anchor", "anchored": True,
             "failed_attempt": False, "cause": ["t11"], "effect": ["t13"]},
            {"id": "t13", "chapter": 12, "layer": 0, "pass_no": 3,
             "time_label": "末轮·渡口解开", "kind": "reveal", "anchored": False,
             "failed_attempt": False, "cause": ["t12"], "effect": ["t14"]},
            {"id": "t14", "chapter": 12, "layer": 0, "pass_no": 3,
             "time_label": "末轮·回摆收束", "kind": "loop_exit", "anchored": False,
             "failed_attempt": False, "cause": ["t13"], "effect": ["t9"]},
        ],
        "trick_points": [
            {"id": "k1", "kind": "double_loop", "plant": 2, "reveal": 9,
             "fair_clues": ["褪色印章", "钟声敲了十三下"],
             "reader_believed": "阿澄是第一次来到渡口", "truth": TRUTH_K1, "layer": 0},
            {"id": "k2", "kind": "unreliable", "plant": 5, "reveal": 11,
             "fair_clues": ["停摆的怀表", "药瓶标签写着安眠"],
             "reader_believed": "怀表停在午夜只是巧合", "truth": TRUTH_K2, "layer": 1},
        ],
        "closure": {
            "version": 2,
            "profile": "time",
            "theory": {
                "model_kind": "branching",
                "rules": ["r1", "r2"],
                "rewinds": ["w1"],
                "rewind_rules": [
                    {"id": "w1", "precondition_facts": ["pf_ticket", "pf_midnight"],
                     "cost_facts": ["cf_memory"]},
                ],
            },
            "frames": [
                {"event": "t1", "round": "L0.R1"}, {"event": "t2", "round": "L0.R1"},
                {"event": "t3", "round": "L0.R1"}, {"event": "t4", "round": "L1.R1"},
                {"event": "t5", "round": "L1.R1"}, {"event": "t6", "round": "L1.R2"},
                {"event": "t7", "round": "L1.R2"}, {"event": "t8", "round": "L0.R1"},
                {"event": "t9", "round": "L0.R2"}, {"event": "t10", "round": "L0.R2"},
                {"event": "t11", "round": "L0.R3"}, {"event": "t12", "round": "L0.R3"},
                {"event": "t13", "round": "L0.R3"}, {"event": "t14", "round": "L0.R3"},
            ],
            "rounds": [
                {"id": "L0.R1", "loop": "L0", "no": 1, "start_event": "t1",
                 "end_event": "t8", "parent_round": ""},
                {"id": "L0.R2", "loop": "L0", "no": 2, "start_event": "t9",
                 "end_event": "t10", "parent_round": ""},
                {"id": "L0.R3", "loop": "L0", "no": 3, "start_event": "t11",
                 "end_event": "t14", "parent_round": ""},
                {"id": "L1.R1", "loop": "L1", "no": 1, "start_event": "t4",
                 "end_event": "t5", "parent_round": "L0.R1"},
                {"id": "L1.R2", "loop": "L1", "no": 2, "start_event": "t6",
                 "end_event": "t7", "parent_round": "L0.R1"},
            ],
            "loops": [
                {"id": "L0", "depth": 0, "rounds": 3, "parent_round": "",
                 "children": ["L1"],
                 "transitions": [
                     {"id": "L0.x1", "kind": "rewind", "from_event": "t14",
                      "to_event": "t9", "rewind_id": "w1"},
                     {"id": "L0.x2", "kind": "exit", "from_event": "t14",
                      "to_event": "", "rewind_id": ""},
                 ]},
                {"id": "L1", "depth": 1, "rounds": 2, "parent_round": "L0.R1",
                 "children": [],
                 "transitions": [
                     {"id": "L1.x1", "kind": "rewind", "from_event": "t7",
                      "to_event": "t4", "rewind_id": "w1"},
                     {"id": "L1.x2", "kind": "close", "from_event": "t7",
                      "to_event": "", "rewind_id": ""},
                 ]},
            ],
            "facts": [
                {"id": "pf_ticket", "kind": "premise", "initial": True},
                {"id": "pf_midnight", "kind": "premise", "initial": False},
                {"id": "pf_watch", "kind": "premise", "initial": False},
                {"id": "pf_pill", "kind": "premise", "initial": False},
                {"id": "bf_first_visit", "kind": "belief", "initial": False},
                {"id": "tf_returns", "kind": "truth", "initial": False},
                {"id": "bf_watch_coincidence", "kind": "belief", "initial": False},
                {"id": "tf_watch", "kind": "truth", "initial": False},
                {"id": "cf_memory", "kind": "world", "initial": False},
            ],
            "grants": [
                {"id": "g1", "holder": "reader", "fact": "pf_ticket",
                 "event": "t2", "chapter": 2},
                {"id": "g2", "holder": "reader", "fact": "pf_midnight",
                 "event": "t3", "chapter": 3},
                {"id": "g3", "holder": "reader", "fact": "pf_watch",
                 "event": "t5", "chapter": 5},
                {"id": "g4", "holder": "reader", "fact": "pf_pill",
                 "event": "t7", "chapter": 7},
            ],
            "clues": [
                {"id": "c1", "trick": "k1", "chapter": 2, "quote": "褪色印章",
                 "fact": "pf_ticket"},
                {"id": "c2", "trick": "k1", "chapter": 3, "quote": "钟声敲了十三下",
                 "fact": "pf_midnight"},
                {"id": "c3", "trick": "k2", "chapter": 5, "quote": "停摆的怀表",
                 "fact": "pf_watch"},
                {"id": "c4", "trick": "k2", "chapter": 7, "quote": "药瓶标签写着安眠",
                 "fact": "pf_pill"},
            ],
            "tricks": [
                {"id": "k1", "truth_fact": "tf_returns", "belief_fact": "bf_first_visit",
                 "premise_facts": ["pf_ticket", "pf_midnight"], "reveal_event": "t9"},
                {"id": "k2", "truth_fact": "tf_watch",
                 "belief_fact": "bf_watch_coincidence",
                 "premise_facts": ["pf_watch", "pf_pill"], "reveal_event": "t11"},
            ],
            "motifs": [
                {"id": "m1", "thread": 1, "plant_event": "t2", "payoff_event": "t9"},
                {"id": "m2", "thread": 2, "plant_event": "t6", "payoff_event": "t11"},
            ],
            "payoffs": [
                {"thread": 1, "close_event": "t9", "start_events": []},
                {"thread": 2, "close_event": "t11", "start_events": []},
            ],
            "ending": {"final_event": "t14", "cutoff_chapter": 12},
        },
    }
    return plan


def general_fixture() -> dict:
    """无 loop 的 general closure：frames 覆盖普通因果事件，无环也能通过。"""
    return {
        "overview": {
            "premise": "修钟人找回家族旧事",
            "synopsis": "沈配修复旧钟，在刻痕与旧灯罩之间查出祖父的往事，最后把钟还给钟楼。",
            "ending": "沈配把修好的旧钟挂回钟楼，钟声第一次准时响起。",
        },
        "volumes": [
            {"title": "旧钟", "start": 1, "end": 6, "goal": "修好旧钟",
             "turn": "刻痕指向祖父的旧事"},
        ],
        "timeline": [
            {"chapter": 1, "time": "黄昏", "cause": "收到旧钟", "event": "沈配在铺子里拆开旧钟", "tension": 2},
            {"chapter": 2, "time": "夜", "cause": "铜线露出刻痕", "event": "铜线上有刻痕与旧灯罩的纹路", "tension": 2},
            {"chapter": 3, "time": "夜", "cause": "旧灯罩碎了", "event": "灯罩背面藏着祖父的签名", "tension": 3},
            {"chapter": 4, "time": "晨", "cause": "签名指向钟楼旧档",
             "event": "刻痕与旧档一致，档案里记着祖父最后一次修钟", "tension": 3},
            {"chapter": 5, "time": "午", "cause": "旧档拼出真相", "event": "沈配明白祖父当年故意让钟停摆", "tension": 4},
            {"chapter": 6, "time": "黄昏", "cause": "真相落地", "event": "沈配把修好的旧钟挂回钟楼，钟声第一次准时响起", "tension": 5},
        ],
        "characters": [
            {"name": "沈配", "debut": 1, "desire": "修好旧钟", "motive": "守住铺子",
             "flaw": "回避家族旧事", "change": "面对祖父的真相", "arc_checkpoints": []},
        ],
        "relationships": [],
        "threads": [
            {"question": "祖父为什么让钟停摆", "plant": 1, "clue": "旧灯罩的裂痕", "echo": 3,
             "escalation": "灯罩背面出现签名", "resolve": 6,
             "answer": "祖父故意让钟停摆，保护钟楼不被拆", "evidence": ["旧钟", "灯罩"],
             "echo_points": [
                 {"chapter": 3, "escalation": "灯罩背面出现签名",
                  "interpretation_shift": "旧灯罩不是普通零件", "reader_knows": "祖父留下过记号",
                  "character_knows": "沈配开始查旧档", "cost": "铺子里的灯罩彻底碎了"},
             ]},
            {"question": "铜线上的刻痕是谁留下的", "plant": 2, "clue": "铜线上的刻痕", "echo": 4,
             "escalation": "刻痕与旧档一致", "resolve": 5,
             "answer": "刻痕是祖父修钟时留下的记号", "evidence": ["刻痕"],
             "echo_points": [
                 {"chapter": 4, "escalation": "刻痕与旧档一致",
                  "interpretation_shift": "刻痕是祖父的记号", "reader_knows": "祖父修过这台钟",
                  "character_knows": "沈配确认刻痕来源", "cost": "旧档被翻乱"},
             ]},
        ],
        "time_model": None,
        "loop_layers": [],
        "time_events": [
            {"id": "t1", "chapter": 1, "kind": "plant", "cause": [], "effect": ["t2"]},
            {"id": "t2", "chapter": 2, "kind": "plant", "cause": ["t1"], "effect": ["t3"]},
            {"id": "t3", "chapter": 3, "kind": "echo", "cause": ["t2"], "effect": ["t4"]},
            {"id": "t4", "chapter": 4, "kind": "echo", "cause": ["t3"], "effect": ["t5"]},
            {"id": "t5", "chapter": 5, "kind": "reveal", "cause": ["t4"], "effect": ["t6"]},
            {"id": "t6", "chapter": 6, "kind": "resolve", "cause": ["t5"], "effect": []},
        ],
        "trick_points": [
            {"id": "k1", "kind": "unreliable", "plant": 2, "reveal": 5,
             "fair_clues": ["铜线上有刻痕", "旧灯罩的纹路"],
             "reader_believed": "旧钟只是祖父的遗物", "truth": "祖父故意让钟停摆保护钟楼",
             "layer": 0},
        ],
        "closure": {
            "version": 2,
            "profile": "general",
            "theory": {"model_kind": "none", "rules": [], "rewinds": [],
                       "rewind_rules": []},
            "frames": [{"event": f"t{i}", "round": ""} for i in range(1, 7)],
            "rounds": [], "loops": [],
            "facts": [
                {"id": "p1", "kind": "premise", "initial": True},
                {"id": "p2", "kind": "premise", "initial": False},
                {"id": "b1", "kind": "belief", "initial": False},
                {"id": "tr1", "kind": "truth", "initial": False},
            ],
            "grants": [
                {"id": "g1", "holder": "reader", "fact": "p1", "event": "t2", "chapter": 2},
                {"id": "g2", "holder": "reader", "fact": "p2", "event": "t4", "chapter": 4},
            ],
            "clues": [
                {"id": "c1", "trick": "k1", "chapter": 2, "quote": "铜线上有刻痕", "fact": "p1"},
                {"id": "c2", "trick": "k1", "chapter": 4, "quote": "刻痕与旧档一致", "fact": "p2"},
            ],
            "tricks": [
                {"id": "k1", "truth_fact": "tr1", "belief_fact": "b1",
                 "premise_facts": ["p1", "p2"], "reveal_event": "t5"},
            ],
            "motifs": [{"id": "m1", "thread": 1, "plant_event": "t1", "payoff_event": "t6"}],
            "payoffs": [
                {"thread": 1, "close_event": "t6", "start_events": ["t1"]},
                {"thread": 2, "close_event": "t5", "start_events": ["t2"]},
            ],
            "ending": {"final_event": "t6", "cutoff_chapter": 6},
        },
    }


def codes(result) -> set[str]:
    return {item.code for item in result.violations}


def _event(plan, event_id):
    return next(item for item in plan["time_events"] if item["id"] == event_id)


def _trick(plan, trick_id):
    return next(item for item in plan["trick_points"] if item["id"] == trick_id)


def _closure_trick(plan, trick_id):
    return next(item for item in plan["closure"]["tricks"] if item["id"] == trick_id)


# ── 正常路径 / skipped ──────────────────────────────────────────────────────


def test_valid_time_fixture_passes_closure_gate_and_is_shape_stable():
    plan = time_fixture()
    result = cc.closure_gate(plan)
    assert result.status == "pass", [(v.code, v.message) for v in result.violations]
    assert result.violations == ()
    assert result.semantic == "not_run"
    assert len(result.plan_hash) == 64
    assert set(result.checks) == set(cc.CHECK_KEYS)
    assert all(value["ok"] is True and value["n"] == 0 for value in result.checks.values())
    assert result.checks["causal_graph"]["cycles"] == 2
    assert result.checks["causal_graph"]["authorized_back_edges"] == 2
    assert result.checks["causal_graph"]["residual_cycle"] is False
    assert result.stats["rounds"] == 5 and result.stats["loops"] == 2
    data = result.to_dict()
    assert data["status"] == "pass"
    assert set(data) == {"status", "violations", "checks", "stats", "plan_hash", "semantic"}
    # 同一 plan 的 hash 稳定；不同 plan 的 hash 不同
    assert cc.closure_gate(time_fixture()).plan_hash == result.plan_hash
    other = time_fixture()
    other["overview"]["premise"] = "另一个故事"
    assert cc.closure_gate(other).plan_hash != result.plan_hash


def test_valid_time_fixture_also_passes_legacy_time_gate_and_limits():
    plan = time_fixture()
    assert sp.validate_limits(plan) == []
    legacy = tc.time_gate(plan)
    assert legacy.status == "pass", [(v.code, v.message) for v in legacy.violations]
    # Plan round-trip preserves closure and defaults for old fields
    parsed = sp.Plan.model_validate(plan)
    assert parsed.closure is not None and parsed.closure.version == 2
    assert sp.Plan.model_validate(parsed.model_dump()).model_dump() == parsed.model_dump()


def test_general_profile_without_loops_passes_closure_gate():
    plan = general_fixture()
    result = cc.closure_gate(plan)
    assert result.status == "pass", [(v.code, v.message) for v in result.violations]
    assert result.checks["rounds"]["ok"] is True
    assert result.checks["causal_graph"]["cycles"] == 0
    assert result.stats["loops"] == 0 and result.stats["rounds"] == 0
    # 旧 structure 层在无 time_model 时依然独立通过（closure 不并入旧层）
    from app.outline_qa import structure_consistency as sc
    assert sc.structure_gate(plan).status == "pass"


def test_closure_gate_skips_missing_or_none_closure():
    plan = time_fixture()
    legacy = {key: value for key, value in plan.items() if key != "closure"}
    for value in (legacy, None, {**plan, "closure": None}):
        result = cc.closure_gate(value)
        assert result.status == "skipped"
        assert result.violations == ()
        assert result.checks == {}
        assert result.semantic == "not_run"
        assert "violations" in result.to_dict()
    assert cc.closure_gate(legacy).to_dict()["violations"] == []


def test_old_plan_json_without_closure_still_deserializes():
    plan = time_fixture()
    legacy = {key: value for key, value in plan.items() if key != "closure"}
    parsed = sp.Plan.model_validate(legacy)
    assert parsed.closure is None
    assert parsed.time_model is not None


# ── 1) 对齐 / 2) 因果图 ─────────────────────────────────────────────────────


def test_causal_edge_must_be_reciprocal():
    plan = time_fixture()
    _event(plan, "t2")["cause"] = []
    result = cc.closure_gate(plan)
    assert "edge_not_reciprocal" in codes(result)
    assert result.status == "block"
    assert result.checks["causal_graph"]["ok"] is False


def test_dangling_reference_is_reported():
    plan = time_fixture()
    _event(plan, "t4")["effect"].append("t99")
    result = cc.closure_gate(plan)
    assert "dangling_ref" in codes(result)


def test_unauthorized_cycle_and_back_edge_unbound():
    plan = time_fixture()
    _event(plan, "t5")["effect"].append("t2")
    _event(plan, "t2")["cause"].append("t5")
    result = cc.closure_gate(plan)
    assert "unauthorized_cycle" in codes(result)
    assert "back_edge_unbound" in codes(result)
    assert result.checks["causal_graph"]["residual_cycle"] is True


@pytest.mark.parametrize("event_id", ["t1", "t3", "t9"])
def test_self_loop_is_never_authorized(event_id):
    plan = time_fixture()
    event = _event(plan, event_id)
    event["cause"].append(event_id)
    event["effect"].append(event_id)
    result = cc.closure_gate(plan)
    assert "unauthorized_cycle" in codes(result)
    assert "back_edge_unbound" in codes(result)


def test_rewind_with_missing_or_wrong_id_is_unbound():
    plan = time_fixture()
    loop = next(item for item in plan["closure"]["loops"] if item["id"] == "L1")
    loop["transitions"][0]["rewind_id"] = "w9"
    result = cc.closure_gate(plan)
    assert "rewind_unbound" in codes(result)
    assert "back_edge_unbound" in codes(result)
    assert "unauthorized_cycle" in codes(result)

    plan2 = time_fixture()
    plan2["closure"]["theory"]["rewinds"] = []
    result2 = cc.closure_gate(plan2)
    assert "rewind_unbound" in codes(result2)
    assert "closure_alignment_violation" in codes(result2)


def test_rewind_transition_must_match_real_causal_edge():
    plan = time_fixture()
    loop = next(item for item in plan["closure"]["loops"] if item["id"] == "L1")
    loop["transitions"][0]["to_event"] = "t5"  # 实际没有 t7→t5 边
    result = cc.closure_gate(plan)
    assert "back_edge_unbound" in codes(result)
    assert "rewind_unbound" in codes(result)


def test_close_transition_authorizing_back_edge_requires_existing_rewind_id():
    plan = time_fixture()
    loop = next(item for item in plan["closure"]["loops"] if item["id"] == "L1")
    loop["transitions"][0]["kind"] = "close"  # t7→t4 仍由 w1 授权
    result = cc.closure_gate(plan)
    assert result.status == "pass", [(v.code, v.message) for v in result.violations]

    loop["transitions"][0]["rewind_id"] = ""
    result2 = cc.closure_gate(plan)
    assert "rewind_unbound" in codes(result2)
    assert "back_edge_unbound" in codes(result2)


# ── 3) 轮次 / 4) 真嵌套 ─────────────────────────────────────────────────────


def test_round_gap_when_round_missing_or_numbered_with_gap():
    plan = time_fixture()
    plan["closure"]["rounds"] = [item for item in plan["closure"]["rounds"]
                                 if item["id"] != "L0.R2"]
    result = cc.closure_gate(plan)
    assert "round_gap" in codes(result)
    assert result.checks["rounds"]["ok"] is False

    plan2 = time_fixture()
    r2 = next(item for item in plan2["closure"]["rounds"] if item["id"] == "L0.R2")
    r2["no"] = 4
    result2 = cc.closure_gate(plan2)
    assert "round_gap" in codes(result2)


def test_round_event_unassigned_when_event_moved_outside_round():
    plan = time_fixture()
    frame = next(item for item in plan["closure"]["frames"] if item["event"] == "t2")
    frame["round"] = "L0.R2"
    result = cc.closure_gate(plan)
    assert "round_event_unassigned" in codes(result)

    plan2 = time_fixture()
    frame = next(item for item in plan2["closure"]["frames"] if item["event"] == "t1")
    frame["round"] = "L9.R9"
    result2 = cc.closure_gate(plan2)
    assert "round_event_unassigned" in codes(result2)


def test_round_start_end_events_must_belong_to_that_round():
    plan = time_fixture()
    round_item = next(item for item in plan["closure"]["rounds"] if item["id"] == "L0.R2")
    round_item["start_event"] = "t1"  # t1 属于 L0.R1
    result = cc.closure_gate(plan)
    assert "round_event_unassigned" in codes(result)


def test_pseudo_nesting_with_disjoint_parent_round_is_rejected():
    plan = time_fixture()
    for round_item in plan["closure"]["rounds"]:
        if round_item["loop"] == "L1":
            round_item["parent_round"] = "L0.R2"  # L0.R2 为 9–10 章，子事件在 4–7 章
    loop = next(item for item in plan["closure"]["loops"] if item["id"] == "L1")
    loop["parent_round"] = "L0.R2"
    result = cc.closure_gate(plan)
    assert "child_outside_parent_round" in codes(result)
    assert result.checks["nesting"]["ok"] is False


def test_child_rounds_must_share_one_parent_round_and_layer_span_contained():
    plan = time_fixture()
    r2 = next(item for item in plan["closure"]["rounds"] if item["id"] == "L1.R2")
    r2["parent_round"] = "L0.R2"
    result = cc.closure_gate(plan)
    assert "child_outside_parent_round" in codes(result)

    plan2 = time_fixture()
    plan2["loop_layers"][1]["span_start"] = 1
    plan2["loop_layers"][1]["span_end"] = 12
    # span 仍被父层 [1,12] 包含；改到父层之外才失败
    assert "child_outside_parent_round" not in codes(cc.closure_gate(plan2))
    plan2["loop_layers"][1]["span_end"] = 13
    assert "child_outside_parent_round" in codes(cc.closure_gate(plan2))

    plan3 = time_fixture()
    parent = next(item for item in plan3["closure"]["loops"] if item["id"] == "L0")
    parent["children"] = ["L9"]
    assert "child_outside_parent_round" in codes(cc.closure_gate(plan3))


def test_child_event_chapter_outside_parent_round_span_is_rejected():
    plan = time_fixture()
    parent = next(item for item in plan["closure"]["rounds"] if item["id"] == "L0.R1")
    parent["end_event"] = "t3"  # 父轮章号范围缩到 1..3，子事件 4..7 落在外面
    result = cc.closure_gate(plan)
    assert "child_outside_parent_round" in codes(result)


def test_loop_needs_close_or_exit_transition_and_real_witness():
    plan = time_fixture()
    loop = next(item for item in plan["closure"]["loops"] if item["id"] == "L0")
    loop["transitions"] = []
    result = cc.closure_gate(plan)
    assert "loop_unclosed" in codes(result)
    assert "unauthorized_cycle" in codes(result)


def test_loop_depth_must_be_continuous_and_layers_aligned():
    plan = time_fixture()
    plan["closure"]["loops"][0]["depth"] = 1
    result = cc.closure_gate(plan)
    assert "round_gap" in codes(result)
    assert "closure_alignment_violation" in codes(result)

    plan2 = time_fixture()
    plan2["closure"]["loops"][1]["rounds"] = 3
    assert "closure_alignment_violation" in codes(cc.closure_gate(plan2))


# ── 5) 理论 / 回边前置 / carry-reset ────────────────────────────────────────


def test_theory_must_align_with_time_model():
    plan = time_fixture()
    plan["closure"]["theory"]["model_kind"] = "plastic"
    result = cc.closure_gate(plan)
    assert "closure_alignment_violation" in codes(result)

    plan2 = time_fixture()
    plan2["closure"]["theory"]["rules"] = ["r1"]
    assert "closure_alignment_violation" in codes(cc.closure_gate(plan2))


def test_fixed_loop_rejects_escape_exit():
    plan = time_fixture()
    plan["time_model"]["kind"] = "fixed_loop"
    plan["closure"]["theory"]["model_kind"] = "fixed_loop"
    plan["loop_layers"][0]["exit"] = "escape"
    result = cc.closure_gate(plan)
    assert "theory_violation" in codes(result)


def test_rewind_precondition_must_be_nonempty_declared_and_satisfied_before_traversal():
    plan = time_fixture()
    plan["closure"]["theory"]["rewind_rules"][0]["precondition_facts"] = []
    result = cc.closure_gate(plan)
    assert "rewind_precondition_unmet" in codes(result)

    plan2 = time_fixture()
    plan2["closure"]["theory"]["rewind_rules"][0]["cost_facts"] = ["missing_cost"]
    assert "rewind_precondition_unmet" in codes(cc.closure_gate(plan2))

    # pf_midnight 不是 initial；删掉第 3 章的 reader grant 后，穿越（t7/t14）前不满足
    plan3 = time_fixture()
    plan3["closure"]["grants"] = [g for g in plan3["closure"]["grants"]
                                 if g["fact"] != "pf_midnight"]
    result3 = cc.closure_gate(plan3)
    assert "rewind_precondition_unmet" in codes(result3)
    # 该 grant 同时是 c2 的 reader 见证 → knowledge_without_witness
    assert "knowledge_without_witness" in codes(result3)


def test_initial_fact_satisfies_revind_precondition_without_grant():
    plan = time_fixture()
    plan["closure"]["grants"] = [g for g in plan["closure"]["grants"]
                                 if g["fact"] != "pf_ticket"]
    result = cc.closure_gate(plan)
    # pf_ticket initial=True，因此回边前置仍满足；但 c1 缺 reader 见证
    assert "rewind_precondition_unmet" not in codes(result)
    assert "knowledge_without_witness" in codes(result)


def test_carry_reset_conflicts_are_rejected():
    plan = time_fixture()
    plan["loop_layers"][0]["reset"] = ["item", "knowledge"]
    assert "carry_reset_mismatch" in codes(cc.closure_gate(plan))

    plan2 = time_fixture()
    plan2["loop_layers"][1]["reset"] = ["scene", "knowledge"]  # 子层抹掉父层 knowledge carry
    assert "carry_reset_mismatch" in codes(cc.closure_gate(plan2))


# ── 6) 公平线索 / 知识 ──────────────────────────────────────────────────────


def test_clue_count_requires_two_distinct_uses():
    plan = time_fixture()
    plan["closure"]["clues"] = [c for c in plan["closure"]["clues"] if c["id"] != "c2"]
    result = cc.closure_gate(plan)
    assert "clue_count_insufficient" in codes(result)


def test_clue_after_reveal_or_at_reveal_is_rejected():
    plan = time_fixture()
    clue = next(c for c in plan["closure"]["clues"] if c["id"] == "c1")
    clue["chapter"] = 9  # k1 reveal=9；必须 < reveal
    result = cc.closure_gate(plan)
    assert "clue_after_reveal" in codes(result)


def test_clue_quote_must_appear_in_timeline_chapter_text():
    plan = time_fixture()
    clue = next(c for c in plan["closure"]["clues"] if c["id"] == "c1")
    clue["quote"] = "不存在的线索"
    result = cc.closure_gate(plan)
    assert "clue_not_observed" in codes(result)

    plan2 = time_fixture()
    plan2["timeline"] = [item for item in plan2["timeline"] if item["chapter"] != 2]
    assert "clue_not_observed" in codes(cc.closure_gate(plan2))


def test_clue_fact_must_belong_to_trick_premise_facts():
    plan = time_fixture()
    clue = next(c for c in plan["closure"]["clues"] if c["id"] == "c1")
    clue["fact"] = "pf_watch"  # 属于 k2 而非 k1
    result = cc.closure_gate(plan)
    assert "clue_premise_missing" in codes(result)

    plan2 = time_fixture()
    _closure_trick(plan2, "k1")["premise_facts"] = ["pf_ticket"]
    assert "clue_premise_missing" in codes(cc.closure_gate(plan2))


def test_truth_fact_must_not_be_belief_fact_or_wrong_kind():
    plan = time_fixture()
    binding = _closure_trick(plan, "k1")
    binding["truth_fact"] = "bf_first_visit"
    result = cc.closure_gate(plan)
    assert "trick_fact_conflict" in codes(result)

    plan2 = time_fixture()
    binding = _closure_trick(plan2, "k1")
    binding["truth_fact"] = "bf_first_visit"
    binding["belief_fact"] = "bf_first_visit"
    assert "trick_fact_conflict" in codes(cc.closure_gate(plan2))


def test_early_truth_knowledge_is_rejected():
    plan = time_fixture()
    plan["closure"]["grants"].append({
        "id": "g_early", "holder": "reader", "fact": "tf_returns",
        "event": "t5", "chapter": 5,
    })
    result = cc.closure_gate(plan)
    assert "early_truth_knowledge" in codes(result)
    assert result.checks["knowledge"]["ok"] is False


def test_truth_grant_at_reveal_chapter_is_allowed():
    plan = time_fixture()
    plan["closure"]["grants"].append({
        "id": "g_reveal", "holder": "reader", "fact": "tf_returns",
        "event": "t9", "chapter": 9,
    })
    result = cc.closure_gate(plan)
    assert result.status == "pass", [(v.code, v.message) for v in result.violations]


def test_knowledge_grant_needs_event_chapter_witness():
    plan = time_fixture()
    plan["closure"]["grants"] = [g for g in plan["closure"]["grants"] if g["id"] != "g1"]
    result = cc.closure_gate(plan)
    assert "knowledge_without_witness" in codes(result)

    plan2 = time_fixture()
    bad = next(g for g in plan2["closure"]["grants"] if g["id"] == "g2")
    bad["event"] = "t9"  # 章号 2 与事件 t9 的第 9 章不一致
    result2 = cc.closure_gate(plan2)
    assert "knowledge_without_witness" in codes(result2)


# ── 7) 收束 / payoff / ending ───────────────────────────────────────────────


def test_thread_payoff_binding_required_and_chapter_matched():
    plan = time_fixture()
    plan["closure"]["payoffs"] = [p for p in plan["closure"]["payoffs"]
                                  if p["thread"] != 1]
    result = cc.closure_gate(plan)
    assert "payoff_unbound" in codes(result)

    plan2 = time_fixture()
    p = next(p for p in plan2["closure"]["payoffs"] if p["thread"] == 1)
    p["close_event"] = "t10"  # 第 10 章 != thread 1 resolve=9
    assert "payoff_unbound" in codes(cc.closure_gate(plan2))


def test_payoff_must_be_reachable_from_plant_events():
    plan = time_fixture()
    _event(plan, "t7")["effect"] = ["t4"]
    _event(plan, "t8")["cause"] = []
    result = cc.closure_gate(plan)
    assert "payoff_not_reachable" in codes(result)
    # t8 变成孤立起点，但仍属于 L0.R1，其他结构不因此误报 round 问题
    assert result.checks["rounds"]["ok"] is True


def test_explicit_start_events_are_checked_for_payoff_reachability():
    plan = time_fixture()
    p = next(p for p in plan["closure"]["payoffs"] if p["thread"] == 1)
    p["start_events"] = ["t6"]  # t6 在第 7 章才发生且走不到 t9（t7 断链）
    _event(plan, "t7")["effect"] = ["t4"]
    _event(plan, "t8")["cause"] = []
    result = cc.closure_gate(plan)
    assert "payoff_not_reachable" in codes(result)


def test_trick_reveal_event_must_exist_and_match_reveal_chapter():
    plan = time_fixture()
    _closure_trick(plan, "k1")["reveal_event"] = "t10"
    result = cc.closure_gate(plan)
    assert "payoff_unbound" in codes(result)

    plan2 = time_fixture()
    _closure_trick(plan2, "k1")["reveal_event"] = "t99"
    assert "payoff_unbound" in codes(cc.closure_gate(plan2))


def test_ending_final_event_and_cutoff_must_equal_last_chapter():
    plan = time_fixture()
    plan["closure"]["ending"]["final_event"] = "t13"  # 第 12 章但 t14 尚未被收束
    plan["closure"]["ending"]["cutoff_chapter"] = 11
    result = cc.closure_gate(plan)
    assert "ending_not_closing" in codes(result)


def test_ending_unreachable_from_threads_and_tricks_is_rejected():
    plan = time_fixture()
    _event(plan, "t13")["effect"] = []
    _event(plan, "t14")["cause"] = []
    result = cc.closure_gate(plan)
    assert "ending_not_closing" in codes(result)
    # 回边 t14→t9 仍是合法回边，因此不应报 unauthorized_cycle
    assert "unauthorized_cycle" not in codes(result)


def test_cutoff_before_obligations_is_rejected():
    plan = time_fixture()
    plan["closure"]["ending"]["cutoff_chapter"] = 10  # thread2 第 11 章才回收
    result = cc.closure_gate(plan)
    assert "ending_not_closing" in codes(result)


def test_no_head_tail_thread_is_rejected():
    plan = time_fixture()
    plan["volumes"] = [
        {"title": "第一夜", "start": 1, "end": 1, "goal": "收到船票", "turn": "船票背面有字"},
        {"title": "前段", "start": 2, "end": 6, "goal": "查清旧钟", "turn": "姐姐出现"},
        {"title": "回摆", "start": 7, "end": 12, "goal": "查清怀表", "turn": "交还船票"},
    ]
    result = cc.closure_gate(plan)
    assert "no_head_tail_echo" in codes(result)


# ── 8) 预算 / validate_limits / 模型默认值 ──────────────────────────────────


def test_validate_limits_reports_closure_budget_without_truncating():
    plan = time_fixture()
    plan["closure"]["facts"] = [
        {"id": f"pf_extra_{i}", "kind": "world", "initial": False}
        for i in range(cc.CLOSURE_FACTS_MAX + 1)
    ]
    limits = sp.validate_limits(plan)
    found = {item.code for item in limits}
    assert "too_many_facts" in found
    assert "plan_json_too_large" not in found
    # 不截断：模型仍可反序列化，长度保持
    assert len(plan["closure"]["facts"]) == cc.CLOSURE_FACTS_MAX + 1
    gate_result = cc.closure_gate(plan)
    assert "closure_budget_exceeded" in codes(gate_result)
    assert gate_result.checks["budget"]["ok"] is False


def test_total_rounds_limit_48_blocks_closure_gate_and_limits():
    plan = time_fixture()
    extra = deepcopy(plan["closure"]["rounds"][0])
    plan["closure"]["rounds"].extend(
        [dict(extra, id=f"L0.R{100 + i}") for i in range(cc.CLOSURE_TOTAL_ROUNDS_MAX)]
    )
    assert len(plan["closure"]["rounds"]) > cc.CLOSURE_TOTAL_ROUNDS_MAX
    limits = sp.validate_limits(plan)
    assert "too_many_rounds" in {item.code for item in limits}
    result = cc.closure_gate(plan)
    assert "closure_budget_exceeded" in codes(result)


def test_too_many_loops_and_closure_json_size_are_budgeted():
    plan = time_fixture()
    plan["closure"]["loops"] = [
        {"id": f"L{i}", "depth": i, "rounds": 1, "parent_round": "",
         "transitions": []} for i in range(cc.CLOSURE_LAYERS_MAX + 1)
    ]
    limits = {item.code for item in sp.validate_limits(plan)}
    assert "too_many_closure_loops" in limits
    assert "closure_budget_exceeded" in codes(cc.closure_gate(plan))

    huge = time_fixture()
    huge["closure"]["motifs"] = [
        {"id": f"m_{i}", "thread": 1, "plant_event": "t1", "payoff_event": "t9"}
        for i in range(cc.CLOSURE_MOTIFS_MAX + 1)
    ]
    # 额外塞一个大 facts 列表触发 JSON 字符预算
    huge["closure"]["facts"] = [
        {"id": f"big_{i}", "kind": "world", "initial": False}
        for i in range(cc.CLOSURE_FACTS_MAX + 1)
    ]
    huge["closure"]["motifs"] = [
        {"id": f"m_{i}", "thread": 1, "plant_event": "t1", "payoff_event": "t9"}
        for i in range(cc.CLOSURE_MOTIFS_MAX + 1)
    ]
    found = {item.code for item in sp.validate_limits(huge)}
    assert {"too_many_facts", "too_many_motifs"} <= found
    assert "closure_budget_exceeded" in codes(cc.closure_gate(huge))


def test_validate_limits_legacy_behavior_unchanged_for_legacy_plan():
    plan = {key: value for key, value in time_fixture().items() if key != "closure"}
    assert sp.validate_limits(plan) == []
    # 旧 code 仍照旧报出，不因 closure 逻辑改名/消失
    broken = deepcopy(plan)
    broken["loop_layers"][0]["rounds"] = 13
    assert "rounds_over_limit" in {item.code for item in sp.validate_limits(broken)}
    broken2 = deepcopy(plan)
    broken2["trick_points"][0]["fair_clues"] = ["只有一条"]
    assert "fair_clues_out_of_range" in {item.code for item in sp.validate_limits(broken2)}


def test_closure_models_all_have_defaults_for_optional_fields():
    contract = sp.ClosureContract.model_validate({
        "ending": {"final_event": "t6", "cutoff_chapter": 6},
    })
    assert contract.version == 2 and contract.profile == "time"
    assert contract.theory.model_kind == "none"
    assert contract.frames == [] and contract.rounds == [] and contract.loops == []
    assert contract.facts == [] and contract.grants == [] and contract.clues == []
    assert contract.tricks == [] and contract.motifs == [] and contract.payoffs == []
    round_item = sp.RoundSpec.model_validate({
        "id": "L0.R1", "loop": "L0", "no": 1,
        "start_event": "t1", "end_event": "t2",
    })
    assert round_item.parent_round == ""


# ── gate 接入 ───────────────────────────────────────────────────────────────

OUTLINE = ["第1章《雨夜》：阿澄回到渡口。", "第2章《印章》：褪色印章出现。"]
GATE_TIMELINE = [{"chapter": 1, "event": "阿澄回到渡口"}]
GATE_CHARS = [{"name": "阿澄", "debut": 1}]


def _legacy_gate_plan() -> dict:
    return {key: value for key, value in time_fixture().items() if key != "closure"}


def test_gate_plan_none_and_legacy_plan_add_no_closure_key():
    plain = evaluate_gate(OUTLINE, GATE_TIMELINE, GATE_CHARS)
    assert "closure" not in plain.checks
    assert "structure" not in plain.checks and "time" not in plain.checks
    assert plain.to_dict() == evaluate_gate(OUTLINE, GATE_TIMELINE, GATE_CHARS, plan=None).to_dict()

    legacy = evaluate_gate(OUTLINE, GATE_TIMELINE, GATE_CHARS, plan=_legacy_gate_plan())
    assert "closure" not in legacy.checks
    assert set(legacy.checks["time"]) == {"status", "checks"}


def test_gate_adds_closure_checks_and_blocks_on_violation():
    plan = time_fixture()
    passed = evaluate_gate(OUTLINE, plan["timeline"], plan["characters"], plan=plan)
    assert passed.checks["closure"]["status"] == "pass"
    assert passed.checks["closure"]["semantic"] == "not_run"
    assert passed.checks["closure"]["checks"]["causal_graph"]["ok"] is True
    assert not any("[early_truth_knowledge]" in item for item in passed.blocking)

    bad = time_fixture()
    bad["closure"]["grants"].append({
        "id": "g_early", "holder": "reader", "fact": "tf_returns",
        "event": "t5", "chapter": 5,
    })
    blocked = evaluate_gate(OUTLINE, bad["timeline"], bad["characters"], plan=bad)
    assert blocked.status == "block"
    assert blocked.checks["closure"]["status"] == "block"
    assert "early_truth_knowledge" in blocked.checks["closure"]["violations"]
    assert any("[early_truth_knowledge]" in item for item in blocked.blocking)


def test_closure_module_is_pure_no_db_or_model_imports():
    source = open(cc.__file__, encoding="utf-8").read()
    for banned in ("sqlalchemy", "app.models", "app.llm", "openai", "provider", "SessionLocal"):
        assert banned not in source, banned
    assert "from app.generation" not in source and "from app.agents" not in source
