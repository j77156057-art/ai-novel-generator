"""AI 腔规则库（腔调/写法/排序）测试：命中、阈值、参考语料冲突裁决。

跑法：pytest backend/tests/test_ai_flavor_catalog.py -q
"""
from app.generation.ai_flavor_catalog import (
    CATEGORY_LABELS,
    RULES,
    SEVERITY_HIGH,
    prompt_block,
    rewrite_reasons,
    scan,
)


def _rule(report: dict, rule_id: str) -> dict:
    return next(r for r in report["rules"] if r["id"] == rule_id)


def test_tone_regex_negation_detected_and_enforced():
    text = "这不是害怕，而是愤怒。那不是退让，而是等待。那不是冷漠，而是疲惫。"
    report = scan(text)
    rule = _rule(report, "t_negation")
    assert rule["count"] == 3
    assert rule["exceeded"] is True
    assert rule["enforced"] is True
    assert rule["verdict"] == "hit"


def test_tone_literal_cliche_detected():
    report = scan("瞳孔骤缩，他退了一步。")
    rule = _rule(report, "t_pupil")
    assert rule["count"] == 1
    assert rule["enforced"] is True


def test_prose_dash_density_detected():
    text = "他停了一下——又走。" * 20  # 20 处破折号，密度远超 8/千字
    report = scan(text)
    rule = _rule(report, "p_dash")
    assert rule["count"] == 20
    assert rule["exceeded"] is True
    assert rule["enforced"] is True


def test_prose_uplift_ending_ratio_detected():
    text = (
        "他走进巷子，风从背后吹来。\n\n"
        "她低头看了一眼手里的纸。\n\n"
        "这才是真正的代价。\n\n"
        "远处有人在收摊，铁皮响了一下。\n\n"
        "这就是他一直没说出口的原因。"
    )
    report = scan(text)
    rule = _rule(report, "p_uplift")
    # 5 段里 2 段以拔高句收尾 → 0.4 > 0.20
    assert rule["count"] == 2
    assert rule["exceeded"] is True
    assert rule["enforced"] is True


def test_prose_prop_inventory_detected():
    """事无巨细的道具/陈设清点：3 段以上「一X…」量词罗列即强制重写。"""
    text = (
        "一张桌子，两把椅子，桌上摆着一台录音笔。\n"
        "桌上摆着三样东西：一个铁皮茶叶罐，一截钢管，一本旧杂志。\n"
        "一个男人，一个女人，手里各捏一张号纸。\n"
    )
    report = scan(text)
    rule = _rule(report, "p_inventory")
    assert rule["count"] == 3
    assert rule["exceeded"] is True
    assert rule["enforced"] is True


def test_clean_props_are_not_inventory():
    """正常叙事里零星提到一两件东西，不应被判成清点。"""
    text = (
        "他把手机塞回兜里，抬脚往医院走。\n"
        "桌上那杯水凉了，他没动。\n"
        "「先说钱。」女人说，「二十五，不还价。」"
    )
    report = scan(text)
    rule = _rule(report, "p_inventory")
    assert rule["exceeded"] is False
    assert rule["enforced"] is False


def test_prose_recall_list_reports_but_does_not_force_rewrite():
    """排比式回忆：4 段起进报告；mid 严重度只提示，不强制重写（抒情是合法技法）。"""
    text = (
        "我记得那只手，按在我肩膀上。\n"
        "我还记得他穿的衣服，灰的。\n"
        "我记得他走路的样子，脚后跟先着地。\n"
        "我甚至记得他说完话拍了拍我肩膀。"
    )
    report = scan(text)
    rule = _rule(report, "p_recall_list")
    assert rule["count"] == 4
    assert rule["exceeded"] is True
    assert rule["enforced"] is False
    assert rule["verdict"] == "hit"


def test_three_recall_paragraphs_are_allowed():
    """三段式抒情回忆不触发（阈值 4），文学向写作留空间。"""
    text = (
        "我记得那只手，按在我肩膀上。\n"
        "我还记得他穿的衣服，灰的。\n"
        "我记得他走路的样子，脚后跟先着地。"
    )
    rule = _rule(scan(text), "p_recall_list")
    assert rule["exceeded"] is False
    assert rule["enforced"] is False


def test_single_recall_is_not_a_list():
    text = "我记得那只手按在我肩膀上。\n他走了以后，我站在原地没动。"
    report = scan(text)
    rule = _rule(report, "p_recall_list")
    assert rule["exceeded"] is False
    assert rule["enforced"] is False


def test_multi_speaker_paragraphs_reported_not_forced():
    """同段多说话人对白：5 段起进报告；mid 只提示，不强制重写。"""
    text = "\n".join(["「走。」「嗯。」"] * 5)
    report = scan(text)
    rule = _rule(report, "p_dialogue_jam")
    assert rule["count"] == 5
    assert rule["exceeded"] is True
    assert rule["enforced"] is False
    assert rule["verdict"] == "hit"


def test_two_multi_speaker_paragraphs_are_allowed():
    text = "\n".join(["「走。」「嗯。」"] * 2 + ["他走了。"])
    rule = _rule(scan(text), "p_dialogue_jam")
    assert rule["exceeded"] is False


def test_uplift_ratio_works_on_single_newline_text():
    """落库正文统一单换行后，段落类规则仍要按行切段（不能当成 1 段）。"""
    text = (
        "他走进巷子，风从背后吹来。\n"
        "这才是真正的代价。\n"
        "她低头看了一眼手里的纸。\n"
        "这就是他一直没说出口的原因。\n"
        "远处有人在收摊。"
    )
    report = scan(text)
    rule = _rule(report, "p_uplift")
    assert rule["count"] == 2
    assert rule["exceeded"] is True


def test_order_sequence_markers_detected():
    report = scan("首先，他没有钱。其次，他没人。最后，他连时间都没有。")
    rule = _rule(report, "o_sequence")
    assert rule["count"] == 3
    assert rule["exceeded"] is True
    assert rule["enforced"] is True


def test_reference_conflict_suppresses_enforcement():
    """参考作者本来就反复用「暮色四合」时，不能强制重写。"""
    gen = "暮色四合，他推门出去。"
    ref = ["暮色四合。", "暮色四合，风起了。", "又是暮色四合的时候。"]
    report = scan(gen, reference_texts=ref)
    rule = _rule(report, "t_muse")
    assert rule["conflict"] is True
    assert rule["enforced"] is False
    assert rule["verdict"] == "conflict"


def test_no_reference_never_marks_conflict():
    report = scan("暮色四合，他推门出去。")
    rule = _rule(report, "t_muse")
    assert rule["conflict"] is False
    assert rule["reference_value"] is None


def test_paragraph_length_uniformity_is_mid_not_enforced():
    para = "他沿着墙根往前走，数到第七块砖的时候停下来。"
    text = "\n\n".join([para] * 6)
    report = scan(text)
    rule = _rule(report, "p_para_cv")
    assert rule["exceeded"] is True
    # 中严重度只进报告，不触发强制重写
    assert rule["enforced"] is False
    assert rule["verdict"] == "hit"


def test_clean_human_text_has_no_enforced_rules():
    text = (
        "他把手机塞回兜里，抬脚往医院走。\n\n"
        "「先说钱。」女人说，「二十五，不还价。」\n\n"
        "他应了一声，没再多问。风把地上的塑料袋吹得贴地跑。"
    )
    assert scan(text)["enforced"] == []


def test_rewrite_reasons_only_lists_enforced():
    reasons = rewrite_reasons("暮色四合。空气仿佛凝固。")
    assert reasons and any("腔调" in r for r in reasons)
    assert all("高" not in r for r in reasons)  # 人话理由，不泄露内部档位


def test_prompt_block_covers_three_categories():
    block = prompt_block()
    for label in CATEGORY_LABELS.values():
        assert label in block, block
    assert "首先" in block and "段尾" in block
    # 与蒸馏档案的规则级冲突：档案明确教的惯用技法可保留一次，但不许按 AI 密度堆叠。
    assert "例外" in block and "惯用技法" in block
    # 词级重复：同一个比喻词全章最多两次。
    assert "最多用两次" in block
    # 事无巨细：道具/陈设清点与动作逐个拆解。
    assert "陈设清点" in block and "道具" in block
    # 排比式回忆/感官清单：抒情允许，只限制「逐条清点」。
    assert "回忆可以抒情" in block and "逐条清点" in block
    # 同段多说话人对白：一段只放一个说话人。
    assert "一个说话人" in block and "连续对白" in block


def test_rule_ids_are_unique_and_categories_known():
    ids = [r.id for r in RULES]
    assert len(ids) == len(set(ids))
    for rule in RULES:
        assert rule.category in CATEGORY_LABELS
        assert rule.severity in {"high", "mid"}
        if rule.severity == SEVERITY_HIGH:
            assert rule.hint, rule.id
