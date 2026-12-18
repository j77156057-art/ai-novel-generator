from app.generation.dialogue_dynamics import build_interaction_block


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
