from app.generation.dialogue_dynamics import build_interaction_block, dialogue_humanity_check


def test_scene_relationships_create_interaction_guidance_without_inventing_history():
    bible = {
        "characters": [{"name": name} for name in ("陈白", "林婉秋", "顾依依", "未出场者")],
        "relationships": [
            {"a": "陈白", "b": "林婉秋", "relation": "青梅竹马"},
            {"a": "林婉秋", "b": "顾依依", "relation": "朋友"},
        ],
    }
    block = build_interaction_block(bible, "陈白带林婉秋去买早餐，顾依依在门口等他们。")
    assert "陈白 ↔ 林婉秋（青梅竹马）" in block
    assert "林婉秋 ↔ 顾依依（朋友）" in block
    assert "未出场者" not in block
    assert "不均摊" in block
    assert "不要为了显得口语而堆叠语气词" in block


def test_no_scene_cast_or_explicit_relationship_means_no_extra_prompt():
    bible = {"characters": [{"name": "甲"}, {"name": "乙"}], "relationships": []}
    assert build_interaction_block(bible, "甲看向乙。") == ""
    assert build_interaction_block(bible, "甲独自离开。") == ""
    assert build_interaction_block(bible, None) == ""


def test_humanity_check_flags_mechanical_short_exchange_with_evidence():
    report = dialogue_humanity_check(
        '甲说：“嗯？”乙说：“嗯。”甲说：“哦？”乙说：“哦。”',
        [{"name": "甲"}, {"name": "乙"}],
    )
    assert report["status"] == "warn"
    finding = report["evidence"][0]
    assert finding["type"] == "mechanical_exchange"
    assert finding["characters"] == ["甲", "乙"]
    assert finding["quotes"] == ["嗯？", "嗯。", "哦？", "哦。"]
    assert finding["suggestion"]


def test_humanity_check_flags_repeated_opening_but_does_not_require_fillers():
    report = dialogue_humanity_check(
        '甲说：“我知道了。”甲说：“我知道了。”甲说：“我知道了。”',
        [{"name": "甲"}],
    )
    assert report["status"] == "warn"
    assert any(item["type"] == "repeated_opening" for item in report["evidence"])
    clean = dialogue_humanity_check(
        '甲说：“明天见。”甲说：“别忘了带伞。”',
        [{"name": "甲"}],
    )
    assert clean["status"] == "pass"


def test_humanity_check_does_not_guess_speaker_across_sentence_boundary():
    report = dialogue_humanity_check(
        '甲说：“先走。”过了很久。乙说：“留下。”',
        [{"name": "甲"}, {"name": "乙"}],
    )
    assert report["attributed_count"] == 2
    assert report["status"] == "pass"

def test_attribution_respects_speaker_boundaries_and_quoted_forms():
    from app.generation.dialogue_dynamics import extract_attributed_dialogue
    text = '“别猜。”\n林照问：「几号？」许禾说：“七号。”\n“真的？”林照追问。\n林照对许禾说：“谢谢。”\n唐棠说：『我来。』'
    rows = extract_attributed_dialogue(text, ["许禾", "林照", "唐棠"])
    assert [(row["speaker"], row["quote"]) for row in rows] == [
        ("林照", "几号？"), ("许禾", "七号。"), ("林照", "真的？"), ("唐棠", "我来。")
    ]
    assert rows == extract_attributed_dialogue(text, ["唐棠", "林照", "许禾"])


def test_short_lively_exchange_and_interrupted_echoes_do_not_trigger():
    for scene in (
        '甲问：“在哪？”乙说：“楼下。”甲问：“等了多久？”乙说：“刚到。”',
        '甲问：“嗯？”乙答：“嗯。”乙抢过车票。甲问：“哦？”乙答：“哦。”',
        '甲问：“嗯？”乙答：“嗯。”\n\n甲问：“哦？”乙答：“哦。”',
        '甲问：“嗯？”乙答：“嗯。”“谁呀？”甲问：“哦？”乙答：“哦。”',
    ):
        assert dialogue_humanity_check(scene, [{"name": "甲"}, {"name": "乙"}])["status"] == "pass"


def test_repeated_filler_evidence_only_contains_actual_matches():
    text = '甲说：“嗯，等一等。”甲说：“嗯，我听见了。”甲说：“嗯哼。”甲说：“嗯，放那里。”'
    evidence = dialogue_humanity_check(text, [{"name": "甲"}])["evidence"]
    assert evidence[0]["type"] == "repeated_filler"
    assert evidence[0]["quotes"] == ["嗯，等一等。", "嗯，我听见了。", "嗯，放那里。"]


def test_voice_metrics_allow_plain_direct_lines_without_particles(monkeypatch):
    from types import SimpleNamespace
    from app.generation import engine
    project = SimpleNamespace(plot_bible={"characters": [{"name": "甲", "card": {"声纹": {"自称": "我"}}}]})
    monkeypatch.setattr(engine, "_reference_voice_targets", lambda *_: {})
    report = engine._dialogue_voice_check(None, project, '甲说：“站住。”甲说：“票拿来。”甲说：“下一位。”')
    assert report["characters"]["甲"]["lines"] == 3
    assert report["weak"] == []
