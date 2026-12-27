"""写前提示、修订与终稿的场景统计契约。"""
import contextvars
from types import SimpleNamespace

from app.generation import engine, prompts
from app.style import scene_prose as prose
from app.style.consistency import CHAPTER_GATE_LIMITS, generation_gate


BODY = "车站外的茶摊已经收摊，最后一班车的灯光在雨幕里渐渐消失。\n" * 50


def gate(text, hint=""):
    policy = prose.policy_for(hint, [])
    return generation_gate(text, 1800, gate_limits={
        prose.DIALOGUE: {"max": policy["limits"]["ratio"], "policy": policy},
    })


def test_exchange_is_preserved_but_explicit_zero_stays_strict():
    text = "“走吗？”\n“等他。”\n" + BODY
    assert gate(text)["passed"]
    assert not generation_gate(text, 1800, gate_limits={prose.DIALOGUE: {"max": 0}})["passed"]
    assert CHAPTER_GATE_LIMITS[prose.DIALOGUE]["max"] == 0


def test_run_is_detected_even_if_ratio_low_and_rewrite_knows_why():
    text = "“走吗？”\n“等他。”\n“谁？”\n“她。”\n" + BODY
    result = gate(text)
    assert not result["passed"]
    assert result["metrics"][prose.DIALOGUE] < .12
    assert result["scene_prose"]["issues"][0]["positions"] == [1, 4]
    block = engine._gate_hard_block(result)
    assert "连续4段极短对白" in block and "≤0.0%" not in block
    assert gate(text, "逃出爆炸现场")["passed"]


def test_distributed_short_turns_near_limit_are_advisory():
    long_para = "风从半开的窗子吹进来，桌上那张已经泛黄的纸被吹得一角翘起，又慢慢落下。" * 2
    text = "\n".join(["“好。”"] + [long_para] * 7) + "\n"
    result = gate(text * 4)
    assert not result["skipped"] and result["passed"]
    assert result["scene_prose"]["metrics"]["ratio"] == .125
    assert not result["scene_prose"]["issues"][0]["hard"]


def test_clustered_replies_can_still_exceed_density_limit():
    result = gate(("“嗯。”\n" + BODY[:BODY.index("\n") + 1]) * 14 + BODY)
    assert not result["passed"]
    assert "极短对白占" in result["reasons"][0]


def test_short_text_has_diagnosis_without_formal_verdict():
    result = gate("“走。”\n“等。”\n“谁？”\n“他。”")
    assert result["skipped"] and result["skip_reason"] == "insufficient_chars"
    assert result["scene_prose"]["metrics"]["dialogue"] == 4


def test_local_action_and_rhythm_are_evidence_not_hard_failures():
    text = "他把门推开。他把灯打开。他拿起碗。他放下碗。雨停了。天亮了。\n" + BODY
    result = gate(text)
    assert result["passed"] and not result["skipped"]
    assert {i["kind"] for i in result["scene_prose"]["issues"]} == {"actions", "rhythm"}
    system, _ = engine._rewrite_prompt(text, ["检查"], None, gate_info=result)
    assert "同主语动作" in system and "短叙述" in system
    restricted, _ = engine._rewrite_prompt(text, ["检查"], None, gate_info=result, style_only=True)
    assert "本轮段落定位" not in restricted


def test_dialogue_and_uncertainty_do_not_count_as_similes():
    text = "“雨像线。云像布。天像纸。”\n他似乎看过那张画像。好像是录像。"
    assert prose.measure(text)["simile_count"] == 0
    assert not gate("天像纸。")["scene_prose"]["issues"]
    report = gate("雨像线。云宛如布。天犹如纸。")["scene_prose"]
    assert report["issues"][0]["kind"] == "similes"


def test_speaker_change_interrupts_narration_runs():
    report = prose.measure("他拿起笔。他放下笔。“停。”他拿起碗。他放下碗。她拿起笔。")
    assert report["actions"] == 2 and report["rhythm"] == 3


def test_reference_selection_uses_matching_chapters_then_book_then_defaults():
    scene = prose.reference_row("厨房吃饭。\n“好。”\n“嗯。”\n“走。”")
    other = prose.reference_row("枪声中他拼命逃跑。")
    rows = [scene] * 8 + [other] * 80
    local = prose.policy_for("厨房吃饭", rows)
    assert local["source"] == "scene" and local["samples"] == 8
    assert local["limits"]["dialogue"] == 3
    book = prose.policy_for("告别车站", rows)
    assert book["source"] == "book" and book["limits"]["dialogue"] == 2
    assert prose.policy_for("厨房吃饭", rows[:7])["source"] == "default"
    assert prose.policy_for("厨房吃饭", rows, relaxed_ratio=.35)["limits"]["ratio"] == .35
    assert "厨房" not in str(local)


def test_generic_instructions_cannot_turn_outline_into_climax():
    hint = prose.scene_hint("她拿到一张今晚的船票。" * 7, "保留决定与后果。")
    assert prose.policy_for(hint, [])["scene"] == "general"
    hint = prose.scene_hint("枪声中他拼命逃跑。", "厨房吃饭。")
    assert prose.policy_for(hint, [])["scene"] == "危机"


def test_generation_policy_shared_with_prompt_and_merger_without_cache_mutation(monkeypatch):
    cached = {"chapter_limits": None, "prose_rows": [prose.reference_row("厨房吃饭。")] * 8}
    monkeypatch.setattr(engine, "_archive_gate_limits", lambda *_: cached)
    project = SimpleNamespace(work_type="serial", generation_length=1800)

    def exercise():
        meta = engine._apply_gate_limits(None, project, scene_hint="厨房吃饭")
        user = prompts.build_user_prompt([], [], None, 1800, work_type="serial")
        assert "日常 · 同场景参考章" in user
        assert "出现一段即判不合格" not in user and "至少三处口头填充" not in user
        text = "“走吗？”\n“等他。”\n" + BODY
        assert engine._merge_generated_dialogue(text)[0] == text.strip()
        assert generation_gate(text, 1800)["scene_prose"]["policy"] == (
            meta["chapter_limits"][prose.DIALOGUE]["policy"])
        assert cached["chapter_limits"] is None and len(cached["prose_rows"]) == 8

    contextvars.copy_context().run(exercise)


def _waiver_policy(hint=""):
    policy = prose.policy_for(hint, [])
    return {
        **policy,
        "authorial_waiver": {
            "gate_metric": prose.DIALOGUE,
            "mode": "shadow_only",
            "reason": "author_confirmed_silence_or_pov_misread",
            "source_kinds": ["silence"],
            "selected_entry_ids": ["e1"],
        },
    }


def test_authorial_waiver_downgrades_short_dialogue_to_shadow_only():
    text = "“走吗？”\n“等他。”\n“谁？”\n“她。”\n" + BODY
    plain = gate(text)
    assert not plain["passed"]
    assert plain["waivers"] == [] and plain["waived_violations"] == []

    policy = _waiver_policy()
    waived = generation_gate(text, 1800, gate_limits={
        prose.DIALOGUE: {"max": policy["limits"]["ratio"], "policy": policy},
    })
    assert waived["passed"] and not waived["skipped"]
    # 度量与证据仍保留，只是不再判违规/触发重写。
    assert waived["metrics"][prose.DIALOGUE] > 0
    assert waived["scene_prose"]["metrics"]["dialogue"] == 4
    issue = next(i for i in waived["scene_prose"]["issues"] if i["kind"] == "dialogue")
    assert issue["hard"] is False and issue["waived"] is True
    assert "仅记录" in issue["reason"]
    assert waived["violations"] == [] and waived["reasons"] == []
    assert waived["waivers"][0]["mode"] == "shadow_only"
    assert waived["waived_violations"][0]["metric"] == prose.DIALOGUE
    assert waived["waived_violations"][0]["value"] == waived["metrics"][prose.DIALOGUE]
    # 豁免后的指导文案不再要求避免/合并连续短答，但仍反对无信息接话。
    guidance = prose.guidance(policy)
    assert "不再按段数或占比硬判" in guidance
    assert "避免连续超过" not in guidance
    assert "无信息的重复接话仍应删去" in guidance


def test_authorial_waiver_does_not_bypass_other_gates():
    policy = _waiver_policy()
    text = "“走吗？”\n“等他。”\n“谁？”\n“她。”\n" + BODY * 2
    result = generation_gate(text, 1800, gate_limits={
        prose.DIALOGUE: {"max": policy["limits"]["ratio"], "policy": policy},
    })
    assert not result["passed"]
    assert [v["metric"] for v in result["violations"]] == ["正文字数"]
    # 影子记录仍有，且不会被重写硬指标块渲染成待修项。
    assert result["waived_violations"]
    block = engine._gate_hard_block(result)
    assert "正文总字数 ≤2160 字" in block
    assert "极短对白占" not in block
