from app.generation.narrative_runtime import (
    build_narrative_runtime_context,
    build_repair_instruction,
    check_narrative_runtime,
    repair_repeated_dialogue,
    run_narrative_runtime,
    should_accept_repair,
)


def context():
    return build_narrative_runtime_context(
        character_cards=[
            {"name": "林砚", "动机": "找回信", "底线": ["不杀人"],
             "声纹": {"风格": "克制", "口头禅": ["先等等"]},
             "不可知": ["城主的真名"]},
            {"name": "顾遥", "动机": "保护林砚", "声纹": {"风格": "直接", "口头禅": ["行"]}},
        ],
        scene={"地点": "候船室", "时间": "夜里", "出场人物": ["林砚", "顾遥"],
               "可用地点": ["候船室", "码头"]},
        story_cards=[{"name": "挂号信", "active": True, "必须": ["信封"], "禁止": ["毁掉信"]}],
    )


def test_context_filters_private_fields_and_sets_rules():
    ctx = build_narrative_runtime_context(character_cards=[{"name": "甲", "secret": "幕后秘密"}], story_cards=[{"secret": "x", "name": "卡"}])
    assert ctx["characters"][0]["name"] == "甲"
    assert "secret" not in ctx["characters"][0]
    assert "secret" not in ctx["story_cards"][0]
    assert ctx["rules"]["no_ooc"] is True


def test_runtime_finds_ooc_knowledge_and_card_conflicts():
    report = check_narrative_runtime("林砚拔刀杀死了守卫，直接说出了城主的真名。信被毁掉了。", context())
    assert report["status"] == "repair"
    assert report["checks"]["ooc"]["status"] == "repair"
    assert report["checks"]["knowledge_boundary"]["status"] == "repair"
    assert report["checks"]["cards"]["status"] == "repair"


def test_runtime_finds_scene_jump_and_repeated_dialogue():
    text = '林砚说：“先等等。”\n\n林砚来到天台，又来到码头。\n\n顾遥说：“先等等。”'
    report = check_narrative_runtime(text, context(), ['顾遥说：“先等等。”'])
    assert report["checks"]["dialogue_repetition"]["duplicate_count"] == 1
    assert report["checks"]["scene_continuity"]["status"] == "repair"


def test_runtime_exposes_dialogue_humanity_warning_without_turning_it_into_repair():
    ctx = build_narrative_runtime_context(character_cards=[
        {"name": "甲", "动机": "确认消息"},
        {"name": "乙", "动机": "隐瞒消息"},
    ])
    report = check_narrative_runtime(
        '甲说：“嗯？”乙说：“嗯。”甲说：“哦？”乙说：“哦。”',
        ctx,
    )
    humanity = report["checks"]["dialogue_humanity"]
    assert humanity["status"] == "warn"
    assert report["status"] == "warn"
    assert humanity["evidence"][0]["suggestion"]


def test_runtime_warns_when_character_has_no_agency():
    ctx = build_narrative_runtime_context(character_cards=[{"name": "甲", "目标": "找钥匙"}])
    report = check_narrative_runtime("甲站在门边。", ctx)
    assert report["checks"]["agency"]["status"] == "pass"
    report = check_narrative_runtime("甲在门边。", ctx)
    assert report["checks"]["agency"]["status"] == "warn"


def test_repair_acceptance_requires_strict_improvement():
    before = run_narrative_runtime("坏", context(), mode="rewrite")
    after = run_narrative_runtime("好", build_narrative_runtime_context(), mode="rewrite")
    assert should_accept_repair(before, after)
    assert build_repair_instruction(before)
    assert repair_repeated_dialogue('“重复”\n\n“重复”', {"checks": {"dialogue_repetition": {"evidence": [{"quote": "重复"}]}}}).count('“重复”') == 1


def test_block_mode_does_not_block_heuristic_findings():
    report = run_narrative_runtime("林砚杀死了守卫。", context(), mode="block")
    assert report["blocked"] is False
    clean = run_narrative_runtime("夜色安静。", build_narrative_runtime_context(), mode="block")
    assert clean["blocked"] is False


def test_block_mode_blocks_only_explicit_strict_story_card_rules():
    strict = build_narrative_runtime_context(story_cards=[{
        "name": "信封",
        "active": True,
        "strict": True,
        "禁止": ["毁掉信"],
    }])
    report = run_narrative_runtime("他决定毁掉信。", strict, mode="block")
    assert report["blocked"] is True
    assert report["hard_violation_count"] == 1


def test_scene_locations_ignore_body_parts_dialogue_and_objects():
    report = check_narrative_runtime(
        '林砚在候船室等人，信攥在手里，纸袋放在地上。顾遥说：“他还在医院。”',
        context(),
    )
    scene = report["checks"]["scene_continuity"]
    assert scene["status"] == "pass"
    assert scene["locations"] == ["候船室"]


def test_scene_jump_requires_local_transition():
    for bridge, expected in [("在", "repair"), ("走到", "pass")]:
        report = check_narrative_runtime(
            f"林砚走进候船室。他在候船室拆信。林砚{bridge}码头等人。", context(),
        )
        assert report["checks"]["scene_continuity"]["status"] == expected

def test_voice_collision_requires_repeated_shared_patterns_even_with_different_cards():
    ctx = build_narrative_runtime_context(character_cards=[
        {"name": "甲", "声纹": "沉默"}, {"name": "乙", "声纹": "外向"}])
    lines = [f'{name}说：“我觉得{thing}挺好。”' for name, thing in zip("甲乙甲乙甲乙", "花树桌灯书雨")]
    assert check_narrative_runtime("".join(lines[:2]), ctx)["checks"]["personality_collision"]["status"] == "pass"
    report = run_narrative_runtime("".join(lines), ctx, mode="block")
    check = report["checks"]["personality_collision"]
    assert check["status"] == "warn" and not report["blocked"]
    assert check["evidence"][0]["characters"] == ["甲", "乙"]
    assert check["evidence"][0]["pattern"] == "我觉得"


def test_repair_cannot_drop_lines_or_trade_one_conflict_for_another():
    ctx = build_narrative_runtime_context(character_cards=[
        {"name": "甲", "底线": ["不杀人"], "不可知": ["密码是六"]},
        {"name": "乙", "底线": ["不杀人"]}])
    dialogue = '甲说：「把船票退了。」乙说：“等明天吧。”'
    before = check_narrative_runtime("甲杀死了守卫。密码是六。" + dialogue, ctx)
    assert not should_accept_repair(before, check_narrative_runtime("甲离开了。", ctx))
    assert not should_accept_repair(before, check_narrative_runtime("乙杀死了守卫。" + dialogue, ctx))
    assert should_accept_repair(before, check_narrative_runtime("甲离开了。" + dialogue, ctx))
