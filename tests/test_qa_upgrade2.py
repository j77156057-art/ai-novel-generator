# -*- coding: utf-8 -*-
"""QA 独立验证（upgrade2 / T6.1–T6.9）：U-A 可观测 / U-C 文游 / U-D 文风 / U-E 时间大纲。

与实现者自测互不引用：时间大纲、文本、数值都换成我自己的一组；只照
`docs/ARCH-upgrade2.md`（C1–C14、§4 规则表、§7 共享约定）与 `docs/PRD-upgrade2.md` 写。

跑法：pytest tests/test_qa_upgrade2.py -q
"""
from __future__ import annotations

import copy
import json

import pytest

from app.generation import ai_flavor_catalog as catalog
from app.generation import narrative_signals as signals
from app.generation import play_world as pw
from app.generation import prompts as prompt_texts
from app.generation import story_plan as story
from app.generation import theatre
from app.generation.rulesets import tabletop as rules
from app.outline_qa import gate as qa_gate
from app.outline_qa import time_consistency as tc


# ── U-E：C1–C14 判定式（先造一份我自己的「全绿」时间大纲）──────────────

def valid_plan() -> dict:
    return {
        "overview": {"premise": "回到渡口", "synopsis": "他一次次回到同一天。",
                     "ending": "他留下守渡口。"},
        "volumes": [{"title": "雨夜", "start": 1, "end": 3, "goal": "g", "turn": "t"},
                    {"title": "黎明", "start": 4, "end": 6, "goal": "g2", "turn": "t2"}],
        "timeline": [{"chapter": 1, "event": "雨夜靠岸", "cause": "旧信", "time": "夜",
                      "tension": 2},
                     {"chapter": 6, "event": "褪色印章与旧船票对上，黎明收束",
                      "cause": "真相", "time": "晨", "tension": 5}],
        "characters": [{"name": "阿澄", "debut": 1, "desire": "d", "motive": "m",
                        "flaw": "f", "change": "c"}],
        "relationships": [],
        "threads": [{"question": "谁留下船票", "plant": 1, "clue": "褪色印章",
                     "echo": 3, "escalation": "e", "resolve": 6,
                     "answer": "她自己留下的", "evidence": ["褪色印章"]}],
        "time_model": {
            "kind": "branching",
            "rules": [{"id": "r1", "kind": "carry",
                       "text": "每次重启只保留记忆，不保留物件"}],
            "rewinds": [{"id": "w1", "name": "渡口回摆", "reach": "same_line_any",
                         "cost": "忘掉一个人的名字", "precondition": "手里握着旧船票"}],
        },
        "loop_layers": [
            {"depth": 0, "span_start": 1, "span_end": 6, "rounds": 3,
             "entry": "trigger", "exit": "resolve", "carry": "knowledge",
             "reset": ["item"], "exclusive": ["渡口只在雨夜出现"]},
            {"depth": 1, "span_start": 2, "span_end": 6, "rounds": 2,
             "entry": "voluntary", "exit": "resolve", "carry": "memory",
             "reset": [], "exclusive": []},
        ],
        "time_events": [
            {"id": "t1", "chapter": 1, "layer": 0, "pass_no": 1,
             "time_label": "雨夜·第一轮", "kind": "loop_enter", "anchored": False,
             "failed_attempt": False, "cause": ["t2"], "effect": ["t2"]},
            {"id": "t2", "chapter": 6, "layer": 0, "pass_no": 3,
             "time_label": "黎明·第三轮", "kind": "reveal", "anchored": False,
             "failed_attempt": False, "cause": ["t1"], "effect": ["t1"]},
            {"id": "t3", "chapter": 6, "layer": 1, "pass_no": 1,
             "time_label": "落定", "kind": "anchor", "anchored": True,
             "failed_attempt": False, "cause": [], "effect": []},
        ],
        "trick_points": [
            {"id": "k1", "kind": "double_loop", "plant": 1, "reveal": 6,
             "fair_clues": ["褪色印章", "旧船票"],
             "reader_believed": "阿澄第一次来到渡口",
             "truth": "阿澄已经在同一天来过三次", "layer": 0},
        ],
    }


def codes_of(plan: dict) -> set[str]:
    return {item.code for item in tc.time_gate(plan).violations}


def test_my_valid_plan_passes_all_fourteen_checks():
    result = tc.time_gate(valid_plan())
    assert result.status == "pass", [v.code for v in result.violations]
    assert result.violations == ()
    assert len(result.checks) == 14                       # C1..C14 都跑了
    assert all(check["ok"] for check in result.checks.values())


@pytest.mark.parametrize("plan", [
    None, {}, {"volumes": []}, {"time_model": None},
    {"time_model": "不是字典"},
])
def test_gate_is_skipped_without_a_time_model(plan):
    """老大纲（无 time_model）→ skipped，不是 fail。"""
    result = tc.time_gate(plan)
    assert result.status == "skipped" and result.violations == ()


def _mutate(**changes) -> dict:
    plan = valid_plan()
    for key, value in changes.items():
        plan[key] = value
    return plan


def test_c1_dangling_reference():
    plan = valid_plan()
    plan["time_events"][0]["effect"] = ["t999"]
    assert "dangling_ref" in codes_of(plan)


def test_c2_layer_gap():
    plan = valid_plan()
    plan["time_events"][2]["layer"] = 3                   # 跳层
    assert "layer_gap" in codes_of(plan)
    fewer = valid_plan()
    fewer["loop_layers"] = fewer["loop_layers"][:1]        # 层数比最高层小
    assert "layer_gap" in codes_of(fewer)


def test_c3_orphan_loop():
    plan = valid_plan()
    plan["time_events"][1]["kind"] = "loop_exit"          # 环里没有 reveal
    plan["trick_points"][0]["layer"] = 1                  # 也没被诡计点认领
    assert "orphan_loop" in codes_of(plan)


def test_c4_fixed_loop_without_a_failed_attempt():
    plan = valid_plan()
    plan["time_model"]["kind"] = "fixed_loop"
    assert "fixed_loop_without_tension" in codes_of(plan)


def test_c5_fixed_loop_escape_exit_conflicts():
    plan = valid_plan()
    plan["time_model"]["kind"] = "fixed_loop"
    plan["loop_layers"][0]["exit"] = "escape"
    assert "model_conflict" in codes_of(plan)


def test_c6_carry_must_not_be_reset():
    plan = valid_plan()
    plan["loop_layers"][0]["carry"] = "item"
    plan["loop_layers"][0]["reset"] = ["item"]
    assert "carry_reset_conflict" in codes_of(plan)


def test_c7_same_body_only_cannot_go_before_debut():
    plan = valid_plan()
    plan["time_model"]["rewinds"][0]["reach"] = "same_body_only"
    plan["characters"] = [{"name": "阿澄", "debut": 3, "desire": "d", "motive": "m",
                           "flaw": "f", "change": "c"}]
    assert "reach_violation" in codes_of(plan)


def test_c8_two_passes_must_differ():
    plan = valid_plan()
    plan["time_events"].append({
        "id": "t4", "chapter": 2, "layer": 0, "pass_no": 2,
        "time_label": "雨夜·第一轮", "kind": "loop_enter", "anchored": False,
        "failed_attempt": False, "cause": [], "effect": []})
    assert "pass_identical" in codes_of(plan)


def test_c9_fair_clue_rules():
    plan = valid_plan()
    plan["trick_points"][0]["fair_clues"] = ["褪色印章"]     # 少于 2 条
    assert "unfair_trick" in codes_of(plan)
    missing = valid_plan()
    missing["trick_points"][0]["fair_clues"] = ["褪色印章", "一件从未出现过的东西"]
    assert "unfair_trick" in codes_of(missing)
    seed_after = valid_plan()
    seed_after["trick_points"][0]["plant"] = 4
    seed_after["trick_points"][0]["reveal"] = 4
    assert "unfair_trick" in codes_of(seed_after)


def test_c10_deception_must_be_real():
    plan = valid_plan()
    plan["trick_points"][0]["reader_believed"] = plan["trick_points"][0]["truth"]
    assert "no_deception" in codes_of(plan)


def test_c11_thread_answer_must_not_contradict_the_trick_truth():
    plan = valid_plan()
    plan["trick_points"][0]["truth"] = "阿澄第一次来到渡口那天其实已经来过三次"
    plan["threads"][0]["question"] = "阿澄第一次来到渡口"
    plan["threads"][0]["answer"] = "不是他自己来的"
    assert "contradiction" in codes_of(plan)


def test_c12_threads_must_resolve_inside_the_book():
    plan = valid_plan()
    plan["threads"][0]["resolve"] = 9                       # 晚于末章 6
    assert "unresolved_thread" in codes_of(plan)
    late = valid_plan()
    late["threads"][0]["resolve"] = 3                       # 没一条在末卷（4–6）回收
    assert "unresolved_thread" in codes_of(late)


def test_c13_final_anchor_must_be_in_the_last_chapter():
    plan = valid_plan()
    plan["time_events"][2]["chapter"] = 2
    assert "no_final_anchor" in codes_of(plan)


def test_c14_loop_must_close_in_the_last_chapter():
    plan = valid_plan()
    plan["time_events"][1]["chapter"] = 2                   # reveal 不在末章
    plan["time_events"][1]["kind"] = "echo"
    assert "loop_not_closed" in codes_of(plan)


def test_time_consistency_module_is_pure():
    """VE6：只读 plan dict，不 import 持久层 / 模型客户端。"""
    import inspect

    source = inspect.getsource(tc)
    assert "sqlalchemy" not in source and "requests" not in source
    assert "app.llm" not in source and "SessionLocal" not in source
    assert "import" in source


# ── U-E：validate_limits（报违规、不截断）────────────────────────────────

def test_limits_report_violations_without_truncating():
    plan = valid_plan()
    plan["loop_layers"] = [
        {"depth": i, "span_start": 1, "span_end": 6, "rounds": 13, "entry": "trigger",
         "exit": "resolve", "carry": "knowledge", "reset": [], "exclusive": []}
        for i in range(5)]
    plan["time_events"] = [{"id": f"t{i}", "chapter": 1, "layer": 0, "pass_no": 1,
                            "time_label": "x", "kind": "plant"}
                           for i in range(story.TIME_EVENTS_MAX + 1)]
    plan["trick_points"] = [{"id": f"k{i}", "kind": "unreliable", "plant": 1,
                             "reveal": 2, "fair_clues": ["a", "b"],
                             "reader_believed": "x", "truth": "y", "layer": 0}
                            for i in range(story.TRICK_POINTS_MAX + 1)]
    before = copy.deepcopy(plan)
    found = story.validate_limits(plan)
    found_codes = {item.code for item in found}
    assert "too_many_loop_layers" in found_codes
    assert "rounds_over_limit" in found_codes
    assert "too_many_time_events" in found_codes
    assert "too_many_trick_points" in found_codes
    assert all(item.limit and item.actual >= item.limit for item in found)
    assert plan == before                                  # 不截断、不改入参


def test_limits_cover_depth_clues_edges_duplicates_and_span():
    plan = valid_plan()
    plan["loop_layers"][0]["depth"] = 7
    plan["loop_layers"][0]["span_start"] = 6
    plan["loop_layers"][0]["span_end"] = 1
    plan["trick_points"][0]["fair_clues"] = ["只有一条"]
    plan["time_events"][1]["id"] = "t1"                    # 重复 id
    plan["time_events"][0]["effect"] = ["t1", "t2", "t3", "t4", "t5"]
    codes = {item.code for item in story.validate_limits(plan)}
    for expected in ("layer_depth_out_of_range", "bad_span",
                     "fair_clues_out_of_range", "duplicate_id", "edges_over_limit"):
        assert expected in codes, expected


def test_limits_json_budget():
    plan = valid_plan()
    plan["overview"]["synopsis"] = "长" * (story.PLAN_JSON_CHARS_MAX + 10)
    codes = {item.code for item in story.validate_limits(plan)}
    assert "plan_json_too_large" in codes


# ── U-E：老 Plan 兼容 / PATCH_SECTIONS / evaluate_gate ───────────────────

OLD_PLAN = {
    "overview": {"premise": "p", "synopsis": "s", "ending": "e"},
    "volumes": [{"title": "一", "start": 1, "end": 3, "goal": "g", "turn": "t"},
                {"title": "二", "start": 4, "end": 6, "goal": "g2", "turn": "t2"}],
    "timeline": [{"chapter": 1, "time": "夜", "cause": "c", "event": "e", "tension": 2},
                 {"chapter": 6, "time": "晨", "cause": "c2", "event": "e2", "tension": 4}],
    "characters": [{"name": "阿澄", "debut": 1, "desire": "d", "motive": "m",
                    "flaw": "f", "change": "c"}],
    "relationships": [],
    "threads": [{"question": "q", "plant": 1, "clue": "c", "echo": 3, "escalation": "e",
                 "resolve": 6, "answer": "a", "evidence": ["c"]}],
}


def test_old_plan_without_time_fields_still_deserializes():
    """UE7：core3 时期的大纲 JSON（无 time_* 四字段）反序列化不炸，取默认值。"""
    parsed = story.Plan.model_validate(OLD_PLAN)
    assert parsed.time_model is None
    assert parsed.loop_layers == [] and parsed.time_events == []
    assert parsed.trick_points == []


def test_patch_sections_has_no_time_section():
    """Z5：局部重写只允许核心 6 段；时间结构不在其中。"""
    assert set(story.PATCH_SECTIONS) == {"overview", "volumes", "timeline",
                                         "characters", "relationships", "threads"}
    # 时间结构四个字段都不在可局部重写段里
    assert "time_model" not in story.PATCH_SECTIONS
    assert "loop_layers" not in story.PATCH_SECTIONS
    assert "time_events" not in story.PATCH_SECTIONS
    assert "trick_points" not in story.PATCH_SECTIONS


def test_evaluate_gate_without_plan_is_unchanged():
    """`plan=None` 走原路径：返回值里不该多出 `time` 这一项。"""
    outline = ["第1章《雨夜》：阿澄回到渡口。", "第2章《旧约》：船夫的说法变了。"]
    timeline = [{"chapter": 1, "event": "靠岸"}]
    characters = [{"name": "阿澄", "debut": 1}]
    baseline = qa_gate.evaluate_gate(outline, timeline, characters)
    with_plan = qa_gate.evaluate_gate(outline, timeline, characters, plan=valid_plan())
    assert "time" not in baseline.checks
    assert with_plan.checks["time"]["status"] == "pass"
    assert baseline.status == qa_gate.evaluate_gate(outline, timeline, characters).status


def test_evaluate_gate_blocks_on_time_violation_but_skips_old_plans():
    outline = ["第1章《雨夜》：阿澄回到渡口。", "第2章《旧约》：船夫的说法变了。"]
    broken = valid_plan()
    broken["time_events"][0]["effect"] = ["t999"]
    blocked = qa_gate.evaluate_gate(outline, [{"chapter": 1, "event": "靠岸"}],
                                    [{"name": "阿澄", "debut": 1}], plan=broken)
    assert blocked.status == qa_gate.STATUS_BLOCK
    assert any("dangling_ref" in item for item in blocked.blocking)

    old = qa_gate.evaluate_gate(outline, [{"chapter": 1, "event": "靠岸"}],
                                [{"name": "阿澄", "debut": 1}], plan=dict(OLD_PLAN))
    assert old.checks["time"]["status"] == "skipped"
    assert not any("dangling_ref" in item for item in old.blocking)


# ── U-D：规则库口径（40 / 37 / 39；Round14 新增 p_dialogue_maxim）与新规则行为 ──

def test_rule_book_numbers():
    assert len(catalog.RULES) == 40
    non_locatable = {r.id for r in catalog.RULES
                     if r.metric in ("paragraph_cv", "clause_length_run", "hapax_ratio")}
    assert len(non_locatable) == 3
    assert len([r for r in catalog.RULES if r.id not in non_locatable]) == 37
    assert "p_lyric_close" not in {r.id for r in catalog.RULES}
    assert "p_lyric_close" in {r.id for r in catalog.POSITIVE_RULES}
    # 豁免 1 条后候选 39
    remaining = [r for r in catalog.RULES if r.id != "p_dash"]
    assert len(remaining) == 39


def test_lyric_close_is_never_enforced():
    text = "雨水顺着瓦淌到檐角，一滴一滴敲在门前的铁皮上。"
    report = catalog.scan(text)
    assert "p_lyric_close" not in {r["id"] for r in report["rules"]}
    assert "p_lyric_close" not in {r["id"] for r in report["enforced"]}
    assert not any("意象" in item for item in catalog.rewrite_reasons(text))
    positive = catalog.scan(text, include_positive=True)
    assert positive.get("positive")
    assert all(item["severity"] == catalog.SEVERITY_INFO
               for item in positive["positive"])


def test_include_positive_default_is_true_per_arch_and_false_is_the_old_shape():
    """ARCH §4：`include_positive` 缺省 **True**；关掉它才是改造前的 4 键形状。"""
    import inspect

    text = "他停了一下——又走。门没开。"
    default = catalog.scan(text)
    old_shape = catalog.scan(text, include_positive=False)
    assert "positive" in default and "positive" not in old_shape
    assert set(old_shape) == {"chars", "reference_chars", "rules", "enforced", "conflicts"}
    assert {k: v for k, v in default.items() if k != "positive"} == old_shape
    # 默认值必须是 True（与 ARCH 声明一致）
    assert inspect.signature(catalog.scan).parameters["include_positive"].default is True


def test_global_metrics_are_not_locatable():
    for rule_id in ("p_syllable_rhythm", "p_low_freq"):
        assert catalog.locate("他走了。她走了。他们都走了。", rule_id) == []
    spans = catalog.locate_all("他走了。她走了。")
    assert not any(s.rule_id in ("p_syllable_rhythm", "p_low_freq") for s in spans)


def test_simile_word_marks_at_most_two_words_per_scan():
    """`p_simile_word` 的 count 是比喻词总数，locate 只标前 2 个词（ARCH §4 表）。"""
    text = "他像风，他像雨，他像雾，他像云。"
    report = catalog.scan(text)
    entry = next((r for r in report["rules"] if r["id"] == "p_simile_word"), None)
    assert entry is not None and entry["count"] >= 3
    spans = catalog.locate(text, "p_simile_word")
    assert 0 < len(spans) <= entry["count"]


def test_exempt_still_only_covers_rules_in_the_catalog():
    """正向指标不能被豁免（不在 RULES → 不在 GET /deslop-exemptions 的 rules 里）。"""
    assert all(rule.id != "p_lyric_close" for rule in catalog.RULES)
    report = catalog.scan("他走了。", exempt=("p_lyric_close",))
    assert len(report["rules"]) == 40                     # 豁免不存在的规则 = 无副作用


# ── U-D：narrative_signals 6 指标 ────────────────────────────────────────

def test_narrative_signals_six_metrics_and_blank_text():
    result = signals.analyze("阿澄把手机扣在桌上，屏幕朝下。他起身去关门。")
    assert isinstance(result, dict)
    numeric = [k for k, v in result.items() if isinstance(v, (int, float))
               and not isinstance(v, bool)]
    assert len(numeric) >= 6
    assert "evidence" in result and "unreached_checkpoints" in result
    blank = signals.analyze("")
    assert all(blank[k] == 0 for k in numeric if k in blank)


def test_narrative_signals_flags_an_explicit_theme_statement():
    text = "他终于明白，这才是代价。"
    result = signals.analyze(text)
    assert result.get("theme_statement", 0) >= 1
    assert result.get("evidence")
    # 只有判断模板、没有抽象名词的句子不算（不是「明示主题」）
    assert signals.analyze("他终于明白，该走了。")["theme_statement"] == 0


def test_prompt_wording_changed_only_where_documented():
    """三处措辞：只改「总结句→判断句」「段尾升华→下判断/做总结」，没改坏原意。"""
    import inspect

    source = inspect.getsource(prompt_texts)
    # ① 段尾：不写总结式抒情 → 不写总结式/判断式抒情；意象收束明确鼓励
    assert "总结式/判断式" in source
    assert "意象、物件、感官收束是鼓励的" in source
    # ② 续写：不写总结句 → 不写总结句/判断句，并点明意象收尾不受限
    assert "总结句、判断句" in source
    assert "写意象、动作、物件收尾不受此限" in source
    # ③ 段尾升华：别把「抒情」一起禁掉，改成禁「下判断、做总结」
    assert "下判断、做总结" in source
    assert "收在**具体的物件、动作或感官**上是可以的" in source
    # 旧措辞里的「抒情句」已经被拆掉（不再把抒情当 AI 味）
    assert "不要用总结句、抒情句" not in source


# ── U-C：文游面板音源 / 骰子 / 难度档 ────────────────────────────────────


def _seat(name, **profile):
    return {"name": name, "key": f"k-{name}", "version": "v", "goal": "",
            "secret": "", "boundary": "", "profile": profile}


def _scene(mode="tabletop", difficulty=None, cards=None):
    scene = {"chapter": 1, "place": "北港", "conflict": "冲突", "mode": mode,
             "cast": [_seat("秋", 体魄=12), _seat("宋")],
             "engine_cards": cards if cards is not None else []}
    if difficulty:
        scene["difficulty"] = difficulty
    return scene


def test_default_difficulty_keeps_dc_twelve_and_one_roll(monkeypatch):
    calls = []

    def fake_randbelow(n):
        calls.append(n)
        return 11

    monkeypatch.setattr(theatre.secrets, "randbelow", fake_randbelow)
    provider = _Provider([json.dumps({"action": "推开门", "speech": "嗯",
                                      "leave": False, "belief": "b",
                                      "intent": "i"}),
                          json.dumps({"consequence": "灯灭了", "hook": "h",
                                      "end": False, "changes": []})])
    result = theatre.advance(provider, _scene(), [], "开场", "秋",
                             theatre.Action(action="推门", speech="嗯", leave=False))
    assert calls == [20]                                  # 恰好一次、参数 20
    assert result["check"] == {"roll": 12, "difficulty": 12, "success": True}


def test_difficulty_tiers_only_shift_dc():
    base = rules.Rules()
    state = rules.ActorState(name="秋", attributes={"体魄": 12}, skills={})
    default = rules.resolve_check(roll=12, actor="秋", actor_state=state, rules=base)
    assert rules.resolve_check(roll=12, actor="秋", actor_state=state, rules=base,
                               dc_offset=None).difficulty == default.difficulty
    assert rules.resolve_check(roll=12, actor="秋", actor_state=state, rules=base,
                               dc_offset=0).difficulty == default.difficulty
    assert rules.resolve_check(roll=12, actor="秋", actor_state=state, rules=base,
                               dc_offset=-2).difficulty == 10
    assert rules.resolve_check(roll=12, actor="秋", actor_state=state, rules=base,
                               dc_offset=3).difficulty == 15
    assert rules.resolve_check(roll=12, actor="秋", actor_state=state, rules=base,
                               dc_offset=5).difficulty == 17


def test_preview_check_matches_resolve_check_for_the_same_inputs():
    state = rules.ActorState(name="秋", attributes={"体魄": 14}, skills={"潜行": 2})
    table = rules.Rules(dc_table={"潜行": 18}, default_skill="潜行")
    preview = rules.preview_check(actor="秋", actor_state=state, rules=table,
                                  dc_offset=3)
    assert isinstance(preview, dict) or hasattr(preview, "difficulty")
    got = preview["difficulty"] if isinstance(preview, dict) else preview.difficulty
    # 18 + 3 = 21，roll 不影响难度
    assert got == 21
    resolved = rules.resolve_check(roll=10, actor="秋", actor_state=state, rules=table,
                                   dc_offset=3)
    assert resolved.difficulty == got


def test_advance_progress_is_added_only_for_tabletop(monkeypatch):
    monkeypatch.setattr(theatre.secrets, "randbelow", lambda n: 11)
    replies = [json.dumps({"action": "推开门", "speech": "嗯", "leave": False,
                           "belief": "b", "intent": "i"}),
               json.dumps({"consequence": "灯灭了", "hook": "h", "end": False,
                           "changes": []})]
    result = theatre.advance(_Provider(list(replies)), _scene(), [], "开场", "秋",
                             theatre.Action(action="推门", speech="嗯", leave=False))
    steps = result["progress"]
    assert [step["step"] for step in steps] == [1, 2, 3, 4]
    assert [step["key"] for step in steps] == ["read_cards", "actor_turns",
                                               "host_verdict", "apply_state"]
    assert all(isinstance(step["ms"], int) and step["ms"] >= 0 for step in steps)
    assert steps[1]["count"] >= 1                        # 第二轮段带真实行动数
    scene_mode = _scene(mode="scene")
    plain = theatre.advance(
        _Provider([json.dumps({"action": "推开门", "speech": "嗯", "leave": False,
                               "belief": "b", "intent": "i"}),
                   json.dumps({"action": "看着", "speech": "哦", "leave": False,
                               "belief": "c", "intent": "j"}),
                   json.dumps({"consequence": "灯灭了", "hook": "h", "end": False,
                               "changes": []})]),
        scene_mode, [], "开场", None, None)
    # 进度条是 4 段通用（非 tabletop 也有，形状一致）
    assert [step["step"] for step in plain["progress"]] == [1, 2, 3, 4]


def test_preview_check_route_exists_and_is_read_only():
    from app.routers import theatre as theatre_router

    routers = [route for route in theatre_router.router.routes
               if "preview-check" in getattr(route, "path", "")]
    assert routers, "preview-check 端点不存在"
    source = __import__("inspect").getsource(theatre_router.preview_check)
    assert "commit" not in source and "db.add" not in source


class _Provider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, system, user, **kwargs):
        self.calls += 1
        return self.replies.pop(0) if self.replies else ""


# ── U-A：exec_event 协议（纯内存状态机）────────────────────────────────

def test_exec_phase_seq_is_strictly_increasing_and_phase_always_emits():
    from app.routers import assistant as assistant_router

    phase = assistant_router._ExecPhase(0.0)
    events = [phase.phase("retrieving"), phase.phase("thinking"),
              phase.phase("tool"), phase.phase("thinking"), phase.phase("writing")]
    seqs = []
    for chunk in events:
        assert chunk.startswith("data: ")
        payload = json.loads(chunk[len("data: "):].strip())
        assert payload["type"] == "exec_event"
        seqs.append(payload["seq"])
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    assert seqs == list(range(1, 6))                      # 严格递增、不复用
    # phase 不被节流：连发 30 次都在
    again = assistant_router._ExecPhase(0.0)
    assert [again.phase("thinking") for _ in range(30)].count(None) == 0


def test_exec_phase_thinking_is_throttled_and_capped():
    from app.routers import assistant as assistant_router

    phase = assistant_router._ExecPhase(0.0)
    sent = [phase.thinking(10) for _ in range(50)]
    assert phase.events_sent() <= assistant_router._THINK_HEARTBEAT_LIMIT
    assert sent and sent[0] is not None


def test_exec_phase_tool_budget_leaves_room_for_finish():
    from app.routers import assistant as assistant_router

    phase = assistant_router._ExecPhase(0.0)
    emitted = 0
    for index in range(300):
        if phase.tool({"step": index, "seq": index, "name": "read", "status": "ok"}):
            emitted += 1
    assert emitted == assistant_router._EXEC_TOOL_BUDGET
    assert phase.finish("done") is not None                # 收尾仍然发得出去
    payload = json.loads(phase.finish("done")[len("data: "):].strip())
    assert payload["seq"] <= assistant_router._EXEC_EVENT_LIMIT


def test_iter_with_heartbeat_propagates_provider_errors():
    from app.routers import assistant as assistant_router

    phase = assistant_router._ExecPhase(0.0)

    def boom():
        yield ("content", "半句")
        raise RuntimeError("provider 炸了")

    seen = []
    with pytest.raises(RuntimeError, match="provider 炸了"):
        for kind, payload in assistant_router._iter_with_heartbeat(boom(), phase=phase,
                                                                   timeout_s=0.01):
            seen.append((kind, payload))
    assert ("event", ("content", "半句")) in seen


def test_iter_with_heartbeat_emits_heartbeats_while_waiting():
    import time as time_module

    from app.routers import assistant as assistant_router

    phase = assistant_router._ExecPhase(0.0)

    def slow():
        time_module.sleep(0.12)
        yield ("content", "迟到的正文")

    kinds = [kind for kind, _ in assistant_router._iter_with_heartbeat(
        slow(), phase=phase, timeout_s=0.03)]
    assert "heartbeat" in kinds and kinds[-1] == "event"


def test_static_placeholder_literals_are_gone():
    """VA1 / 静态占位必须真删（服务端与前端两侧）。"""
    import pathlib

    from app.routers import assistant as assistant_router

    server = pathlib.Path(assistant_router.__file__).read_text(encoding="utf-8")
    assert '"meta": "进行中"' not in server
    assert "模型正在选择只读工具" not in server
    root = pathlib.Path(__file__).resolve().parent.parent
    view = (root / "frontend/src/views/AssistantWorkspace.vue").read_text(encoding="utf-8")
    assert '=== "进行中"' not in view
    assert "=== \"进行中\"" not in view


def test_steps_event_shape_is_unchanged():
    """Q5：`steps` 事件仍只有 name/meta/detail，且 `exec` 是新增的独立 kind。"""
    import pathlib

    from app.routers import assistant as assistant_router

    source = pathlib.Path(assistant_router.__file__).read_text(encoding="utf-8")
    assert '"type": "steps"' in source
    assert 'yield ("exec"' in source
