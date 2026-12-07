"""正文层提示词的泄漏防线：证据剥离、原创不渲染角色声音、样例不标书名。"""
from __future__ import annotations

from types import SimpleNamespace

from app.generation.engine import _style_exemplars_for_profile
from app.style import entity_store
from app.style.narrative import (
    RENDER_MODE_ORIGINAL,
    RENDER_PRESETS,
    _rule_text_hash,
    describe_narrative,
    select_rules_with_audit,
    strip_rule_evidence,
)


def test_shortlist_positions_survive_items_filtered_before_render():
    """shortlist 下标按蒸馏时全量列表存；渲染前裁剪后必须按正文找回条目。"""
    original = [
        {"rule": f"把动作放在台词前（第{i}条）", "chapter_no": i}
        for i in range(1, 6)
    ]
    shortlist = [
        [0, _rule_text_hash(original[0]), 900, 80, 0, 3],
        [4, _rule_text_hash(original[4]), 800, 70, 0, 2],
    ]
    profile = {"rule_shortlist": {"语序编排": shortlist}}
    # 过滤掉第 2、3 条：原位置 4 的规则现在落在下标 2，位置快路径已错位。
    filtered = [original[0], original[3], original[4]]
    selected, _ = select_rules_with_audit(
        filtered, 5, dim="语序编排", profile=profile
    )
    texts = [it["rule"] for it in selected]
    assert any("第1条" in t for t in texts)
    assert any("第5条" in t for t in texts)


def test_shortlist_out_of_range_position_does_not_crash():
    """条目被裁到比 shortlist 位置还短时，不能抛 IndexError。"""
    profile = {"rule_shortlist": {"语序编排": [
        [7, _rule_text_hash("已不存在的规则"), 900, 80, 0, 3],
    ]}}
    selected, _ = select_rules_with_audit(
        [{"rule": "只剩这一条", "chapter_no": 1}],
        5, dim="语序编排", profile=profile,
    )
    assert selected == []


def test_strip_rule_evidence_removes_tail_quote():
    assert strip_rule_evidence(
        "用动作暗示情绪（证据：宋书航伸手揉脸，被彻底打败了）"
    ) == "用动作暗示情绪"
    assert strip_rule_evidence("没有证据的规则") == "没有证据的规则"
    assert strip_rule_evidence("(证据: he said)") == ""


def test_original_render_has_no_evidence_quote():
    profile = {"rules": {"语序编排": [
        "把动作放在台词前（证据：宋书航伸手用力揉脸，被彻底打败了）",
    ]}}
    out = describe_narrative(profile, mode=RENDER_MODE_ORIGINAL)
    assert "证据" not in out
    assert "宋书航" not in out
    assert "把动作放在台词前" in out


def test_original_preset_does_not_render_voice():
    assert RENDER_PRESETS[RENDER_MODE_ORIGINAL].voice_count == 0
    profile = {"rules": {"角色声音词典": [
        {"rule": "宋书航：自称本座（证据：本座今日便要闭关）", "chapter_no": 1},
    ]}}
    out = describe_narrative(profile, mode=RENDER_MODE_ORIGINAL)
    assert "角色声音词典" not in out
    assert "宋书航" not in out


def test_original_render_drops_rules_naming_reference_cast():
    """规则正文（证据已剥）里还点着参考书角色名 → 整条丢。"""
    profile = {"rules": {"语序编排": [
        "用『谁演高升师兄』的烫手问题层层加码（证据：这问题真烫手）",
        "把动作放在台词前（证据：他指尖不自觉收紧，连呼吸都放轻了）",
    ]}}
    out = describe_narrative(
        profile, mode=RENDER_MODE_ORIGINAL, entity_names={"高升师兄"}
    )
    assert "高升师兄" not in out
    assert "把动作放在台词前" in out


def test_original_exemplars_have_no_source_title(monkeypatch):
    monkeypatch.setattr(entity_store, "load_table", lambda _nid: {
        "characters": ["宋书航"], "places": [], "factions": [], "items": []})
    exemplars = [{"novel_id": 7, "novel_title": "参考书", "text": "宋书航笑了笑。"}]
    out = _style_exemplars_for_profile(
        SimpleNamespace(story_authority="generated_branch"), exemplars, [7]
    )
    assert out and out[0]["redacted"] is True
    assert "novel_title" not in out[0]


def test_adopted_dimension_definition_is_rendered_before_rules():
    """已采纳但还没提炼出规则的新维度：按定义注入（用户口径 2026-12-08）。"""
    profile = {
        "rules": {"语序编排": ["把动作放在台词前"]},
        "adopted_dimensions": [
            {"name": "系统界面文本嵌入叙事", "definition": "把系统提示、VIP 界面等界面文本直接插入叙事"},
            {"name": "语序编排", "definition": "已有规则的维度不应重复注入定义"},
        ],
    }
    out = describe_narrative(profile, mode=RENDER_MODE_ORIGINAL)
    assert "系统界面文本嵌入叙事" in out
    assert "把系统提示、VIP 界面等界面文本直接插入叙事" in out
    # 已有规则的维度交给常规叙事档案块，不重复注入定义
    assert "已有规则的维度不应重复注入定义" not in out
    # 定义块在叙事档案块之前
    assert out.index("系统界面文本嵌入叙事") < out.index("【叙事档案")


def test_adopted_dimension_guidance_renders_without_any_rules():
    """空档案项目也要能看到已采纳维度（否则「采纳了却看不见」）。"""
    profile = {"rules": {}, "adopted_dimensions": [
        {"name": "弹幕式叙述者短评", "definition": "叙述者跳出来用一句话对角色或事件做现代式吐槽"},
    ]}
    out = describe_narrative(profile, mode=RENDER_MODE_ORIGINAL)
    assert "弹幕式叙述者短评" in out
    assert "现代式吐槽" in out


def test_adopted_dimension_guidance_absent_when_no_adopted():
    profile = {"rules": {"语序编排": ["把动作放在台词前"]}}
    out = describe_narrative(profile, mode=RENDER_MODE_ORIGINAL)
    assert "已采纳的新写作维度" not in out


def test_exemplars_fail_closed_and_warn(monkeypatch, caplog):
    """取不到表时宁可不给样例，并且要留日志（不能静默丢）。"""
    def _boom(_nid):
        raise RuntimeError("表读取失败")

    monkeypatch.setattr(entity_store, "load_table", _boom)
    with caplog.at_level("WARNING"):
        out = _style_exemplars_for_profile(
            SimpleNamespace(story_authority="generated_branch"),
            [{"novel_id": 7, "text": "宋书航笑了笑。"}], [7],
        )
    assert out == []
    assert any("风格样例脱敏失败" in r.message for r in caplog.records)
