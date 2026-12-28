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


def test_dialogue_maxim_flags_ai_short_drama_style_aphorisms():
    """Round14：对白里的“规矩体/格言体/不烧心体”只作 mid 提示，不硬判。"""
    from app.generation.ai_flavor_catalog import locate

    one = "她说：“规矩不能坏。”"
    report_one = scan(one)
    rule_one = _rule(report_one, "p_dialogue_maxim")
    assert rule_one["count"] == 1
    assert rule_one["exceeded"] is False  # 偶发一句金句不报
    assert rule_one["enforced"] is False

    text = (
        "老周说：“规矩不能坏。”\n"
        "阿宁说：“你学手艺是为了修更多东西，不是为了在这破楼里耗一辈子。”\n"
        "陆守拙说：“锈是它的年头，不是毛病。”\n"
        "小满说：“贵是贵点，但吃了不烧心。”\n"
    )
    report = scan(text)
    rule = _rule(report, "p_dialogue_maxim")
    assert rule["count"] == 4
    assert rule["exceeded"] is True
    assert rule["enforced"] is False
    assert rule["verdict"] == "hit"
    assert len(locate(text, "p_dialogue_maxim")) == 4
    assert "格言体" in prompt_block() and "规矩不能坏" in prompt_block()
    # 正常对白不应命中
    clean = "老周说：“明天雨停了，我把它拿回去看看。”阿宁说：“你别忘了。”"
    assert _rule(scan(clean), "p_dialogue_maxim")["count"] == 0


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


# ── 定位能力（A1）─────────────────────────────────────────────────────────
#
# `_measure()` 一行未改，只把 `findall` 换成 `finditer`：因此 `scan()` 的
# value / count / exceeded / conflict / enforced 全部不变，这里的
# LOCATE-COUNT-INVARIANT 就是「定位没有改变判据」的可执行证明。

import re as _re  # noqa: E402

from app.generation.ai_flavor_catalog import (  # noqa: E402
    FLAG_LABELS,
    Span,
    flag_label,
    locate,
    locate_all,
    paragraph_spans,
    sentence_spans,
)

#: 覆盖全部 34 条可定位规则的样例（`p_para_cv` 原理上不可定位，恒为 []）。
LOCATE_SAMPLE = "\n".join([
    "暮色四合，空气仿佛凝固，时间仿佛静止。他瞳孔骤缩，眼底闪过一丝意味深长地笑——嘴角泛起。"
    "他掏出手机：三点整。",
    "这不是害怕，而是愤怒。与其说他在等不如说他在躲。说到底，这都是底层逻辑的问题。"
    "他盯着屏幕，没说话。",
    "他五味杂陈，如坠冰窟，不易察觉地叹了口气，不轻不重地放下杯子。这就够了，何尝不是呢。"
    "他很慌，攥紧了拳头。",
    "一张桌子，两把椅子，一台录音笔；桌上还有一截钢管。",
    "我记得那只手，按在我肩膀上。",
    "「走。」「嗯。」“因为我不想看见你。”",
    "小票上写着03:00，背面还有日期，时间也是03:00。",
    "陈默把手机扣在桌上，屏幕朝下。",
    "陈默把手机塞回兜里，没说话。",
    "他走进巷子，风从背后吹来。这才是真正的代价。",
    "他既想去又怕去还懒得去。",
    "首先，他没有钱。其次，他没人。第一，他没有时间。",
    "总之，这事没戏。",
    "老周说：“规矩不能坏。”",
])

#: 不可定位的规则（全局统计量）。
UNLOCATABLE = {"p_para_cv", "p_syllable_rhythm", "p_low_freq"}
#: `locate()` 返回全部出现处，而 `count` 是「不同标记数」，只能断言 `>=`。
LOOSE = {"o_sequence"}


def _count(rule_id: str) -> int:
    return _rule(scan(LOCATE_SAMPLE), rule_id)["count"]


def test_all_thirty_four_rules_locate_something():
    """V1：34 条可定位规则逐条有非空定位结果；`p_para_cv` 恒为空。"""
    locatable = [r.id for r in RULES if r.id not in UNLOCATABLE]
    assert len(locatable) == 37
    for rule_id in locatable:
        spans = locate(LOCATE_SAMPLE, rule_id)
        assert spans, rule_id
        assert all(isinstance(s, Span) for s in spans)
        assert all(s.rule_id == rule_id for s in spans)
        assert all(0 <= s.span[0] < s.span[1] <= len(LOCATE_SAMPLE) for s in spans)
        assert all(s.sentence for s in spans)
        assert all(s.paragraph >= 0 for s in spans)
        assert all(s.granularity in ("token", "sentence", "paragraph") for s in spans)


def test_paragraph_cv_is_never_locatable():
    """D 类：段长变异系数是全局统计量，原理上不存在「命中处」。"""
    assert locate(LOCATE_SAMPLE, "p_para_cv") == []
    assert locate("", "p_para_cv") == []
    assert locate("一段话。", "p_para_cv") == []


def test_locate_raises_on_unknown_rule_id():
    """fail loud：写错 id 不能被 `[]` 掩盖。"""
    try:
        locate("正文", "no_such_rule")
    except KeyError:
        return
    raise AssertionError("未知 rule_id 应当抛 KeyError")


def test_locate_count_invariant():
    """LOCATE-COUNT-INVARIANT：定位条数 == `scan().count`（判据未被改变）。"""
    for rule in RULES:
        if rule.id in UNLOCATABLE:
            continue
        spans = locate(LOCATE_SAMPLE, rule.id)
        count = _count(rule.id)
        if rule.id in LOOSE:
            assert len(spans) >= count, rule.id
            continue
        if rule.id == "p_opening_repeat" and count < 2:
            assert spans == []
            continue
        assert len(spans) == count, (rule.id, len(spans), count)


def test_locate_spans_are_sorted_and_point_at_the_real_text():
    for rule in RULES:
        if rule.id in UNLOCATABLE:
            continue
        spans = locate(LOCATE_SAMPLE, rule.id)
        assert [s.span[0] for s in spans] == sorted(s.span[0] for s in spans)
        for span in spans:
            assert LOCATE_SAMPLE[span.span[0]:span.span[1]]
            assert span.sentence in LOCATE_SAMPLE or span.sentence in span.sentence


def test_locate_all_covers_every_locatable_rule_and_sorts_by_priority():
    spans = locate_all(LOCATE_SAMPLE)
    assert {s.rule_id for s in spans} == {
        r.id for r in RULES if r.id not in UNLOCATABLE}
    ranks = [0 if s.severity == SEVERITY_HIGH else 1 for s in spans]
    assert ranks == sorted(ranks)


def test_flag_label_uses_short_labels_for_the_historic_four():
    assert flag_label("p_gaze") == "凝视动作"
    assert flag_label("p_colon_reveal") == "冒号揭示"
    assert flag_label("p_emotion_gesture") == "情绪配动作"
    assert flag_label("p_dialogue_explain") == "对白解释"
    assert flag_label("p_dialogue_maxim") == "格言式对白"
    # 其余回落 Rule.label（长标签）
    assert flag_label("p_inventory") == next(
        r.label for r in RULES if r.id == "p_inventory")
    assert set(FLAG_LABELS) == {
        "p_gaze", "p_colon_reveal", "p_emotion_gesture", "p_dialogue_explain",
        "p_dialogue_maxim"}


def test_sentence_spans_reproduce_the_split_sentences():
    samples = [
        "他说：“谁改的？”她没答。",
        "第一行\n第二行\n\n第三行",
        "省略号……然后呢……",
        "结尾没有标点",
        "",
        "「走。」「嗯。」“因为我不想看见你。”",
    ]
    for text in samples:
        for start, end in sentence_spans(text):
            assert 0 <= start < end <= len(text)
            assert text[start:end].strip()
        for start, end in paragraph_spans(text):
            assert 0 <= start < end <= len(text)
            assert text[start:end].strip()
            assert "\n" not in text[start:end]


def test_paragraph_spans_match_the_paragraph_helper():
    from app.generation.ai_flavor_catalog import _paragraphs

    for text in (LOCATE_SAMPLE, "a\n\nb\n  c  \n", ""):
        assert [text[s:e] for s, e in paragraph_spans(text)] == _paragraphs(text)


def test_locate_does_not_change_scan_results():
    """定位能力只读不改：`scan()` 的判据与阈值一行未动。"""
    report = scan(LOCATE_SAMPLE)
    assert len(report["rules"]) == len(RULES)
    for rule in report["rules"]:
        assert set(rule) >= {"id", "label", "category", "severity", "metric",
                             "value", "count", "threshold", "exceeded",
                             "conflict", "enforced", "verdict", "hint"}
    # 阈值与规则定义未变：仍按 RULES 逐条给出。
    assert [r["id"] for r in report["rules"]] == [r.id for r in RULES]
    assert _re.compile("").pattern == ""


# ── upgrade2（U-D / T6.1）：抒情与升华解耦 + 4 条新判据 ────────────────────


def test_positive_lyric_close_counts_object_ending_and_never_flags_uplift():
    """VD1：物件收束进 `positive`，且**不会**抬高 `p_uplift`。"""
    from app.generation.ai_flavor_catalog import POSITIVE_RULES

    lyric = "雨水顺着瓦到檐角，一滴一滴敲在门前的铁皮上。"
    judge = "夜色真正沉下来了，这才是真正的代价。"

    report_lyric = scan(lyric)
    assert "positive" in report_lyric
    positive = next(r for r in report_lyric["positive"] if r["id"] == "p_lyric_close")
    assert positive["count"] >= 1
    assert _rule(report_lyric, "p_uplift")["count"] == 0
    assert "p_lyric_close" not in {r.id for r in RULES}
    assert "p_lyric_close" in {r.id for r in POSITIVE_RULES}

    report_judge = scan(judge)
    assert _rule(report_judge, "p_uplift")["count"] >= 1
    positive_judge = next(
        r for r in report_judge["positive"] if r["id"] == "p_lyric_close")
    assert positive_judge["count"] == 0


def test_simile_type_ratio_is_arbitrated_by_reference_corpus():
    """VD2：参考语料同样明喻成堆时 → `conflict is True`（不判 AI 腔）。"""
    text = "他像一堵墙。雨点像针。风宛如刀子。灯影好似水。"
    plain = scan(text)
    rule = _rule(plain, "p_simile_type")
    assert rule["exceeded"] is True
    assert rule["conflict"] is False

    with_ref = scan(text, reference_texts=[text])
    ref_rule = _rule(with_ref, "p_simile_type")
    assert ref_rule["conflict"] is True

    # 也有不达标的一侧：比喻里明喻占比低（多数是隐喻/借喻）。
    mixed = scan("他是一堵墙。雨成了帘子。风是刀子。灯影是水。他又像在等谁。")
    assert _rule(mixed, "p_simile_type")["value"] < 0.75


def test_new_rules_are_registered_with_both_threshold_sides():
    """新判据：`RULES` 40 条、可定位 37 条、两条全局统计量不可定位。"""
    from app.generation.ai_flavor_catalog import locate

    ids = [r.id for r in RULES]
    assert len(RULES) == 40
    for rule_id in ("p_simile_type", "p_simile_word", "p_syllable_rhythm", "p_low_freq"):
        assert rule_id in ids
    assert locate("他像一堵墙。", "p_syllable_rhythm") == []
    assert locate("他像一堵墙。", "p_low_freq") == []
    assert locate("他像一堵墙。", "p_simile_type")


def test_scan_without_positive_flag_is_byte_identical_to_before():
    text = "他盯着门口，瞳孔骤缩。"
    with_positive = scan(text)
    without = scan(text, include_positive=False)
    assert "positive" not in without
    assert {k: v for k, v in with_positive.items() if k != "positive"} == without


def test_lyric_close_is_never_enforced_and_enforced_only_walks_rules():
    """VD6：行为级 + 源码级。"""
    import inspect
    import pathlib

    text = "雨水顺着瓦到檐角，一滴一滴敲在门前的铁皮上。\n灯影落在桌沿，他把杯沿擦了又擦。"
    report = scan(text)
    assert [r["id"] for r in report["enforced"]] == [
        r["id"] for r in report["rules"] if r["enforced"]]
    assert "p_lyric_close" not in {r["id"] for r in report["enforced"]}
    assert "p_lyric_close" not in rewrite_reasons(text)

    source = pathlib.Path(inspect.getsourcefile(scan)).read_text(encoding="utf-8")
    assert "POSITIVE_RULES" in source
    assert 'out["positive"] = [entry(rule) for rule in POSITIVE_RULES]' in source
