"""短篇模式：提示词口径、分段编排、剧情圣经与引导步骤。"""
from __future__ import annotations

import json
from types import SimpleNamespace

from app import wizard_flow as flow
from app.generation import engine
from app.generation.prompts import (
    WORK_TYPE_SHORT,
    build_system_prompt,
    build_user_prompt,
)
from app.routers.wizard import _offline_bible


def _project(**kwargs):
    base = {"title": "温情小故事", "work_type": WORK_TYPE_SHORT}
    base.update(kwargs)
    return SimpleNamespace(**base)


# ── system / user 提示词 ─────────────────────────────────────────────


def test_short_system_prompt_allows_ending_and_forbids_marker():
    text = build_system_prompt(
        "温情小故事", {}, work_type=WORK_TYPE_SHORT, is_final=True,
    )
    assert "短篇小说写作助手" in text
    assert "允许并鼓励给出结局" in text
    assert "不要留钩子" in text
    assert "【本节完】" in text  # 指令里明确「不要写」
    assert "连载的一节" not in text
    assert "不得在本次续写里收束主线" not in text


def test_short_system_prompt_non_final_does_not_close():
    text = build_system_prompt(
        "温情小故事", {}, work_type=WORK_TYPE_SHORT,
        short_part=(1, 3), is_final=False,
    )
    assert "第 1/3 部分" in text
    assert "不要提前收束整篇或给出结局" in text
    assert "允许并鼓励给出结局" not in text


def test_short_system_prompt_drops_main_foreshadow():
    text = build_system_prompt(
        "温情小故事", {},
        plot_bible={"foreshadowing": [
            {"name": "真相", "tier": "main", "truth": "其实是梦"},
            {"name": "旧钥匙", "tier": "chapter"},
        ]},
        work_type=WORK_TYPE_SHORT, is_final=True,
    )
    assert "短篇不设贯穿全书的主线暗线" in text
    assert "旧钥匙" in text
    assert "其实是梦" not in text


def test_short_user_prompt_final_closes_without_marker():
    text = build_user_prompt(
        [], [], None, 4000,
        work_type=WORK_TYPE_SHORT, is_final=True,
    )
    assert "最后部分" in text
    assert "写出结局" in text
    assert "不要留钩子" in text
    assert "也不要在文末写【本节完】" in text
    assert "【本章大纲" not in text


def test_short_user_prompt_non_final_keeps_story_open():
    text = build_user_prompt(
        [], [], None, 3000,
        work_type=WORK_TYPE_SHORT, short_part=(1, 2), is_final=False,
    )
    assert "第 1/2 部分" in text
    assert "不要提前收束整篇" in text
    assert "写出结局" not in text


# ── 分段编排 ─────────────────────────────────────────────────────────


def test_short_part_sizes_split_by_total_length():
    project = _project(target_length=10000, generation_length=4000)
    assert engine.short_part_sizes(project) == [5000, 5000]


def test_short_part_sizes_merges_tiny_tail():
    project = _project(target_length=5000, generation_length=4000)
    assert engine.short_part_sizes(project) == [5000]


def test_short_part_sizes_single_when_fits():
    project = _project(target_length=3000, generation_length=4000)
    assert engine.short_part_sizes(project) == [3000]


def test_short_part_sizes_uses_large_single_call_cap():
    # 短篇优先一次写完：8000 以内不拆碎段。
    project = _project(target_length=8000, generation_length=3000)
    assert engine.short_part_sizes(project) == [8000]


def test_short_generate_loops_parts_in_order(monkeypatch):
    calls: list[tuple[int, int, bool, int | None]] = []

    def fake_once(
        db, project, novel_ids=None, provider=None, max_chars=None,
        chapter_range=None, fresh_start=False, fast_mode=False,
        chapter_opening=None, foreshadow_mode="manual",
        short_part=None, is_final=False, theatre_context=None,
    ):
        idx, total = short_part
        calls.append((idx, total, is_final, max_chars))
        return {"text": f"part{idx}", "segment_no": idx}

    monkeypatch.setattr(engine, "_generate_next_segment_once", fake_once)
    project = _project(target_length=12000, generation_length=4000)

    out = engine.generate_next_segment(None, project)

    assert calls == [
        (1, 2, False, 6000),
        (2, 2, True, 6000),
    ]
    assert out["text"] == "part1\n\npart2"
    assert out["short_parts"] == 2


# ── 剧情圣经 / 引导步骤 ──────────────────────────────────────────────


def test_offline_bible_short_has_no_main_foreshadow():
    proj = SimpleNamespace(
        genre="都市", style="明快爽利", premise="外婆的老收音机", work_type="short",
    )
    bible = _offline_bible(proj, {})
    tiers = [f.get("tier") for f in bible.get("foreshadowing") or []]
    assert tiers and "main" not in tiers
    assert "main" not in str(bible.get("foreshadowing"))


def test_offline_bible_uses_real_names_not_labels():
    """降级圣经不能把「主角 / 关键配角」当姓名，否则角色卡会照着建标签卡。"""
    from app.generation.character_card import PLACEHOLDER_NAMES

    cases = (
        SimpleNamespace(genre="都市", style="明快爽利", premise="外婆的老收音机", work_type="short"),
        SimpleNamespace(genre="言情", style="晋江", premise="父亲去世后到天界当公务员", work_type="连载"),
    )
    for proj in cases:
        bible = _offline_bible(proj, {})
        names = [c["name"] for c in bible["characters"]]
        assert len(names) == 2
        assert not set(names) & PLACEHOLDER_NAMES, names
        rel = bible["relationships"][0]
        assert (rel["a"], rel["b"]) == (names[0], names[1])
        assert "主角" not in json.dumps(bible, ensure_ascii=False)


def test_offline_bible_reads_lead_name_from_premise():
    """用户真给了名字就沿用；「按自己的设定来」这类占位答案不算名字。"""
    proj = SimpleNamespace(
        genre="都市", style="明快爽利",
        premise="主角叫林深，他是一名检修工。", work_type="short",
    )
    bible = _offline_bible(proj, {})
    assert bible["characters"][0]["name"] == "林深"

    proj.premise = "主角：按自己的设定来"
    bible = _offline_bible(proj, {})
    assert bible["characters"][0]["name"] == "林深"  # 占位答案回落到模板名



def test_short_system_prompt_uses_soft_length_and_language_rules():
    text = build_system_prompt(
        "温情小故事", {}, work_type=WORK_TYPE_SHORT, is_final=True,
    )
    assert "【篇幅（短篇口径）】" in text
    assert "【字数硬上限" not in text
    assert "不得出现英文单词" in text
    assert "同一句台词不要原样重复" in text
    assert "最多完整呈现两次" in text
    assert "口头禅/习惯用语全文不超过 2 次" in text


def test_serial_system_prompt_keeps_hard_length_block():
    text = build_system_prompt("长篇", {}, work_type="serial", max_chars=4000)
    assert "【字数硬上限" in text
    assert "不得出现英文单词" not in text


def test_short_user_prompt_softens_quota():
    text = build_user_prompt(
        [], [], None, 5000,
        work_type=WORK_TYPE_SHORT, is_final=True,
    )
    assert "【本篇配额" in text
    assert "篇幅以「故事完整」为先" in text
    assert "以压缩为第一目标" not in text


def test_short_length_ack_says_whole_story():
    label = flow.ack_for(
        "length", 5000, {"work_type": flow.WORK_TYPE_SHORT}, {},
    )
    assert "整篇 5000 字" in label


def test_wizard_short_skips_outline_and_chapters():
    order = flow.step_order(
        flow.KIND_ORIGINAL,
        {"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SHORT},
        {},
    )
    assert "work_type" in order
    assert "length" in order
    assert "outline" not in order
    assert "chapters" not in order
    assert "cards" not in order
    assert "scale" not in order


def test_wizard_serial_keeps_outline_and_chapters():
    order = flow.step_order(
        flow.KIND_ORIGINAL,
        {"branch": flow.KIND_ORIGINAL, "work_type": flow.WORK_TYPE_SERIAL},
        {},
    )
    assert "chapters" in order and "outline" in order


def test_wizard_chat_matches_short_and_serial_by_text():
    from app import wizard_chat

    question = flow.build_question(
        "work_type",
        {"branch": flow.KIND_ORIGINAL},
        {"novels": [], "overrides": {}},
    )
    answers = {"branch": flow.KIND_ORIGINAL}
    short = wizard_chat._match("work_type", "写个短篇吧", answers, {}, question)
    serial = wizard_chat._match("work_type", "还是连载长篇", answers, {}, question)
    assert short[0] == flow.WORK_TYPE_SHORT
    assert serial[0] == flow.WORK_TYPE_SERIAL


class _Scalars:
    def all(self):
        return []


class _EmptyDB:
    def scalars(self, *_args, **_kwargs):
        return _Scalars()

    def scalar(self, *_args, **_kwargs):
        return 0


def _short_project(**kwargs):
    base = {
        "id": 1, "work_type": "short", "outline": None, "premise": "故事",
        "plot_bible": {}, "plot_timeline": {}, "reference_novel_ids": [],
        "target_length": 5000, "generation_length": 3000,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_workflow_generation_block_allows_short_without_outline():
    from app.agents import workflow

    assert workflow.generation_block(_EmptyDB(), _short_project()) is None

    serial = _short_project(work_type="serial")
    block = workflow.generation_block(_EmptyDB(), serial)
    assert block and block["status"] == "workflow_needs_outline"


def test_workflow_write_body_short_is_pending_not_blocked():
    from app.agents import workflow

    state, reason = workflow._write_body(_EmptyDB(), _short_project())
    assert state == "pending"
    assert "短篇" in reason

    state, reason = workflow._review_body(_EmptyDB(), _short_project())
    assert state == "skipped"


def test_short_oversize_accepted_skips_compression():
    short = SimpleNamespace(work_type="short")
    serial = SimpleNamespace(work_type="serial")
    assert engine._short_oversize_accepted(short, "字" * 8785, 5000) is True
    assert engine._short_oversize_accepted(short, "字" * 16000, 5000) is False
    assert engine._short_oversize_accepted(serial, "字" * 7000, 5000) is False


def test_short_foreign_words_are_reported():
    assert engine._short_foreign_words("说小孩 skin 比大人娇") == ["skin"]
    assert engine._short_foreign_words("她说 OK，继续走。") == []
    assert engine._short_foreign_words("他在用 iPhone 拍照") == ["iPhone"]


def test_short_mode_keeps_different_speakers_separate():
    from app.style import stylometry
    from app.style.consistency import merge_ultra_short_dialogue

    text = "“没听过。”\n\n“知道。”"
    merged_on, _ = merge_ultra_short_dialogue(text, allow_dialogue_merge=True)
    merged_off, info = merge_ultra_short_dialogue(text, allow_dialogue_merge=False)
    assert len(stylometry.paragraphs(merged_on)) == 1
    assert len(stylometry.paragraphs(merged_off)) == 2
    assert info["merged"] == 0


def test_merge_does_not_attribute_reply_to_previous_speaker():
    """前一段已经有引号时，极短对白是另一个回合，不能补最近的人名。

    实测第 3 章：陆鸣问「他让你上那儿去？」，紧接着陈默答「嗯。」，
    并段后被写成「陆鸣说：「嗯。」」——读者会以为陆鸣自问自答。
    """
    from app.style.consistency import merge_ultra_short_dialogue

    text = (
        "陆鸣愣住，手机举在半空，「观测站？就那个给你做评级的地方？」\n\n"
        "「嗯。」"
    )
    merged, _info = merge_ultra_short_dialogue(text, names=["陆鸣", "陈默"])
    assert "陆鸣说：「嗯。」" not in merged, merged
    assert "「嗯。」" in merged, merged


def test_merge_can_clear_hard_zero_even_over_spc_cap():
    """连载闸门要求极短纯对白段为 0 时，允许越过软指标 spc 上限把它们并掉。

    真机 project 32 第 2 章：spc 2.04 > cap 1.867，合并一开始就被
    stopped_by_spc_cap 卡住，3 个「喂。」「七十四。」留到终稿直接判不过。
    """
    from app.style import stylometry
    from app.style.consistency import (
        hanzi_count, is_pure_dialogue_paragraph, merge_ultra_short_dialogue,
    )

    text = (
        "他拿起手机。屏幕亮了一下。\n\n"
        "“喂。”\n\n"
        "“七十四。”\n\n"
        "“一半是三十七，全的多少？”\n\n"
        "“哦。”他停了一下。"
    )

    def _ultra(t: str) -> list[str]:
        return [
            p for p in stylometry.paragraphs(t)
            if is_pure_dialogue_paragraph(p) and hanzi_count(p) <= 4
        ]

    # 默认：spc 已越线 → 停止合并，极短段留着（软指标优先于排版）。
    stopped, info = merge_ultra_short_dialogue(text, spc_cap=0.5)
    assert info["stopped_by_spc_cap"] >= 1
    assert info["merged"] == 0
    assert len(_ultra(stopped)) == 2

    # require_zero：硬闸门要求 0 段 → 越过 spc 上限继续并，直到清零。
    cleared, info2 = merge_ultra_short_dialogue(
        text, spc_cap=0.5, require_zero=True
    )
    assert info2["ignored_spc_cap"] >= 1
    assert info2["merged"] >= 2
    assert _ultra(cleared) == []


def test_require_zero_merges_ultra_dialogue_into_single_sentence_neighbor():
    """硬闸门要求极短段为 0 时，允许并入相邻单句叙述段（2026-12-02 补洞）。

    真机第 6 章：极短对白「走。」前后都是单句叙述段，旧逻辑为保「单句段峰」
    跳过合并，闸门 0.012 > 0 永远判不过；`require_zero` 只越过了 spc_cap，
    却没处理这个分支。
    """
    from app.style import stylometry
    from app.style.consistency import (
        hanzi_count,
        is_pure_dialogue_paragraph,
        merge_ultra_short_dialogue,
    )

    text = "我站起来。\n“走。”\n陆鸣跟上来，走了两步又停住。"

    def _ultra(t: str) -> list[str]:
        return [
            p for p in stylometry.paragraphs(t)
            if is_pure_dialogue_paragraph(p) and hanzi_count(p) <= 4
        ]

    # 默认：为保「单句段」峰不并，极短段留着。
    kept, info0 = merge_ultra_short_dialogue(text)
    assert info0["merged"] == 0
    assert len(_ultra(kept)) == 1

    # require_zero：硬闸门优先，并入较短的单句叙述段，清零。
    cleared, info = merge_ultra_short_dialogue(text, require_zero=True)
    assert info["forced_single_neighbor"] >= 1
    assert info["merged"] >= 1
    assert _ultra(cleared) == []


def test_traditional_chars_converted_to_simplified():
    from app.generation.char_set import to_simplified

    out, info = to_simplified("她請了假，說這時間。")
    assert out == "她请了假，说这时间。"
    assert info["applied"] is True
    assert info["converted"] >= 4

    same, info2 = to_simplified("她请了假，说这时间。")
    assert same == "她请了假，说这时间。"
    assert info2["applied"] is False


def test_force_ratio_merges_until_gate_limit_not_zero():
    """闸门上限 > 0 时按占比合并：超限才并，降到上限以内立刻停（2026-12-03）。

    真机项目 50 第 1 章：极短纯对白段 7.1%，上限 3.2%，旧逻辑只告警；
    新逻辑允许并入单句叙述段，但不清到 0，避免把「单句段」峰全部吃掉。
    """
    from app.style import stylometry
    from app.style.consistency import (
        hanzi_count, is_pure_dialogue_paragraph, merge_ultra_short_dialogue,
    )

    text = "\n".join([
        "他拿起手机。屏幕亮了一下。",
        "“喂。”",
        "他收起手机。窗外的雨还在下。",
        "“七十四。”",
        "他抬起头。屋里很静。",
        "雨点打在玻璃上。他数了三下。",
        "楼道里有人走过。脚步声远了。",
        "他坐回去。椅子响了一声。",
        "手机又亮了。他没接。",
        "窗外更暗了。雨还没停。",
    ])

    def _ultra(t: str) -> list[str]:
        return [
            p for p in stylometry.paragraphs(t)
            if is_pure_dialogue_paragraph(p) and hanzi_count(p) <= 4
        ]

    merged, info = merge_ultra_short_dialogue(text, force_ratio=0.15)
    # 起始 2/10 = 0.2 > 0.15：至少并一次；并一次后 1/9 ≈ 0.111 ≤ 0.15，立刻停。
    assert info["merged"] == 1
    assert info["stopped_at_ratio"] >= 1
    assert len(_ultra(merged)) == 1


def test_force_ratio_leaves_compliant_text_untouched():
    from app.style.consistency import merge_ultra_short_dialogue

    text = "他拿起手机。屏幕亮了一下。\n“喂。”\n他收起手机。窗外的雨还在下。"
    kept, info = merge_ultra_short_dialogue(text, force_ratio=0.5)
    assert info["merged"] == 0
    assert kept == text


def test_strip_embedded_latin_fragments():
    from app.generation.char_set import strip_embedded_latin

    out, info = strip_embedded_latin("外婆的icates留在棉布上的针脚")
    assert out == "外婆留在棉布上的针脚"
    assert info["applied"] is True
    assert info["count"] >= 1

    # 带大写的品牌/独立英文保持原样。
    same, info2 = strip_embedded_latin("他用iPhone拍照，说OK")
    assert same == "他用iPhone拍照，说OK"
    assert info2["applied"] is False

    out3, _ = strip_embedded_latin("中文abc中文")
    assert out3 == "中文中文"

    # 真机泄漏：模型把工具名当正文吐出，分隔符与英文一起清掉。
    out4, _ = strip_embedded_latin("戏曲频道唱到“_require人财物”，后面全是杂音")
    assert out4 == "戏曲频道唱到“人财物”，后面全是杂音"
    out5, _ = strip_embedded_latin("-tool箱里的扳手被他排好")
    assert out5 == "箱里的扳手被他排好"


def test_strip_standalone_latin_words():
    """独立英文单词也要清（真机：项目 17「修过 countless 水箱」）。"""
    from app.generation.char_set import strip_embedded_latin

    out, info = strip_embedded_latin("他修过 countless 水箱、旧线路和楼道门。")
    assert out == "他修过水箱、旧线路和楼道门。"
    assert info["removed"] == ["countless"]

    # 不误删：大写品牌、数字+单位、常见缩写。
    for keep in ("他用iPhone拍照，说OK", "走了5km就到", "他说 ai 没用"):
        same, kinfo = strip_embedded_latin(keep)
        assert same == keep
        assert kinfo["applied"] is False


def test_bare_quoted_english_is_kept():
    """被引用的原话不能删：提示语在前或在后都算引用，不是模型串词。"""
    from app.generation.char_set import strip_embedded_latin

    for text in (
        "他说 hello 就走了。",
        "她喊了一声 hello。",
        "他回了句 sorry，然后挂断。",
        "他写道 thanks，签了名。",
        # 提示语在后：hello，他说。
        "她只回了一句 hello，他说。",
        "他顿了顿，说了 hello，她没接。",
        "他说 ok，sorry，她回了句。",
    ):
        out, info = strip_embedded_latin(text)
        assert out == text, text
        assert info["applied"] is False, text

    # 「说完（这句）」也是归属语：`hello，他说完就走。`
    for text in (
        "他低声 hello，他说完就走。",
        "他低声 hello，她说完，转身走了。",
    ):
        out, info = strip_embedded_latin(text)
        assert out == text, text
        assert info["applied"] is False, text

    # 没有引语提示语的串词仍然照删。
    out, info = strip_embedded_latin("他修过 countless 水箱、旧线路。")
    assert out == "他修过水箱、旧线路。"
    assert info["removed"] == ["countless"]

    # 词后直接接汉字（不是引语分隔）不算「提示语在后」，照删。
    out, _ = strip_embedded_latin("这里是 server 机房，他按了按钮。")
    assert out == "这里是机房，他按了按钮。"

    # 「他说」带宾语时是新分句、不是归属语，不能因此保留串词。
    out, _ = strip_embedded_latin("他修过 countless，他说没修过。")
    assert out == "他修过，他说没修过。"
    out, _ = strip_embedded_latin("他查了 server，他说不行。")
    assert out == "他查了，他说不行。"

    # 「说完」后面接宾语仍是新分句，不能据此保留。
    out, _ = strip_embedded_latin("他查了 server，他说完没修。")
    assert out == "他查了，他说完没修。"


def test_strip_archaic_selfref_only_for_modern_text():
    """现代题材的古风自称改成「我」；「在下水道」这类不能误改。"""
    from app.generation.char_set import strip_archaic_selfref

    out, info = strip_archaic_selfref("老夫只能查票据，本座说的。")
    assert out == "我只能查票据，我说的。"
    assert info["applied"] is True

    # 在下 + 标点：是自称，替换
    out, _ = strip_archaic_selfref("在下明白了。")
    assert out == "我明白了。"
    # 在下 + 名词：是方位词/动词短语，不能动
    for text in ("他钻进了在下水道。", "东西放在下层柜子。", "他正在下雨里等。"):
        same, kinfo = strip_archaic_selfref(text)
        assert same == text, text
        assert kinfo["applied"] is False, text


def test_tone_directive_only_for_warm_stories():
    """温情类基调才注入硬约束；其他基调不改变提示词。"""
    from app.generation.prompts import tone_directive

    warm = tone_directive("重点写亲情：孩子在这三十年里长大。")
    assert "情感基调：温情" in warm
    assert "不要用事故、追捕、悬疑谜团开场" in warm
    assert "老夫" in warm

    assert tone_directive("一场连环杀人案的追查。") == ""
    assert tone_directive(None) == ""


def test_tone_directive_keeps_fantasy_setting():
    """温情不等于现实化：前提里的奇幻设定要保留，不能改写成现实单位流程。"""
    from app.generation.prompts import tone_directive

    warm = tone_directive("重点写亲情：父亲去世后到天界当公务员，天上一天地上一年。")
    assert "不要为了「暖」把设定现实化" in warm
    assert "天界" in warm
    # 没有奇幻设定的普通温情故事，不能被这条诱导去加天界/冥府。
    assert "不要凭空添加" in warm


def test_pov_directive_matches_premise():
    """人称要从 premise 的「写法」提成硬约束；没写人称就不注入。"""
    from app.generation.prompts import pov_directive

    first = pov_directive("【创作问答】\n写法：第一人称 / 沉浸 / 心理流")
    assert "第一人称（硬约束）" in first
    assert "不得改用「他/她」" in first

    third = pov_directive("写法：第三人称 / 快节奏 / 强钩子")
    assert "第三人称（硬约束）" in third
    assert "不要用「我」来讲主角" in third

    assert pov_directive("重点写亲情，孩子在这三十年里长大。") == ""
    assert pov_directive(None) == ""


def test_protagonist_directive_only_for_placeholder():
    """「主角：按自己的设定来」要翻译成自拟姓名，并禁止用标签指代人物。"""
    from app.generation.prompts import protagonist_directive

    block = protagonist_directive("主角：按自己的设定来")
    assert "人物命名（硬约束）" in block
    assert "不得用「主角」" in block

    # 用户已经给了名字：不额外注入。
    assert protagonist_directive("主角：林深") == ""
    assert protagonist_directive(None) == ""


def test_short_relaxes_ultra_short_dialogue_limit(monkeypatch):
    """短篇放宽极短纯对白段上限；配置置空时回到旧行为（不臆造阈值）。"""
    relaxed = engine._short_ultra_limit(None)
    assert relaxed["极短纯对白段占比"]["max"] == 0.2
    assert "段数" in relaxed  # 常量带里其它项照旧

    # 已有更宽的上限（参考书自己就宽松）不往下压
    wider = engine._short_ultra_limit({"极短纯对白段占比": {"max": 0.35}})
    assert wider["极短纯对白段占比"]["max"] == 0.35

    monkeypatch.setattr(
        engine, "settings",
        SimpleNamespace(short_ultra_short_dialogue_max_ratio=None),
    )
    assert engine._short_ultra_limit(None) is None


def test_dialogue_colloquial_report_flags_bookish_lines():
    """引号里的书面连接词要能被检出；口语台词不误报。"""
    from app.style.stylometry import dialogue_colloquial_report

    bad = "“因此我无法同意此事。”\n\n“此外，你应当知道。”"
    rep = dialogue_colloquial_report(bad)
    assert rep["verdict"] == "bookish"
    assert rep["applied"] is True
    assert set(rep["bookish_words"]) >= {"因此", "此外"}
    assert rep["bookish_total"] == 2
    assert rep["samples"]

    ok = "“我不去啊。”\n\n“那你说怎么办嘛。”"
    assert dialogue_colloquial_report(ok)["verdict"] == "ok"
    assert dialogue_colloquial_report("全篇没有对白。")["verdict"] == "no_dialogue"

    # 叙述里的「因此」不算台词，不能误伤。
    assert dialogue_colloquial_report("因此他走了。")["verdict"] == "no_dialogue"


def test_dialogue_colloquial_report_flags_indirect_speech():
    """「她说，出差。」这种无引号转述要被数出来；直接引语不能误判。"""
    from app.style.stylometry import dialogue_colloquial_report

    rep = dialogue_colloquial_report(
        "她说，出差。\n\n小满把筷子放下，说妈，那张单子少一个签字。\n\n"
        "“我不去啊。”"
    )
    assert rep["indirect_speech_paragraphs"] == 2
    assert len(rep["indirect_samples"]) == 2

    direct = dialogue_colloquial_report("她说：“出差。”\n\n他说：“走吧。”")
    assert direct["indirect_speech_paragraphs"] == 0


def test_system_prompt_demands_colloquial_dialogue():
    """平台层要求台词口语化，而不是事后手改正文。"""
    system = build_system_prompt("都市", {}, work_type="short")
    assert "对白是「说出来的话」" in system
    assert "台词禁止书面腔" in system
    assert "因此" in system and "综上所述" in system
    # 天界/机关设定不能写成衙门腔（真机出现过 9 次「本官」）。
    assert "非现实机构" in system
    assert "不要写成衙门腔" in system
    # AI 腔的两个真机表征：主语+把 流水账、旧物磨损堆叠。
    assert "句式不要流水账" in system
    assert "旧物磨损细节" in system
    # 道具回响：每样东西都配一段往事。
    assert "道具不要件件带来历" in system
    assert "在结尾把前面的道具一一回收" in system


def test_serial_prompt_also_bans_ai_flavor():
    """长篇同样要口语化、去 AI 腔，并写明与蒸馏档案冲突时的优先级。"""
    system = build_system_prompt("长篇", {}, work_type="serial", max_chars=4000)
    for needle in (
        "真人小说感",
        "对白是「说出来的话」",
        "句式不要流水账",
        "旧物磨损细节",
        "道具不要件件带来历",
        "与参考语料规则冲突时",
        "先像人说话，再谈分布",
    ):
        assert needle in system, needle

    user = build_user_prompt([], [], None, 4000, work_type="serial")
    assert "真人的毛边" in user
    assert "短应答（≤4 字）不得超过全部对白的" in user
    # v24：长篇口语化后要防「整章写成剧本」——上限侧与短应答不单独成段。
    assert "明显高于 p75" in user
    assert "不要单独成段" in user
    """「周德海把…」这类流水账句式与磨损细节要能被量化（只报告）。"""
    from app.style.stylometry import narrative_repetition_report

    text = (
        "周德海把单子折好。周德海把笔搁下。周德海把门带上。\n\n"
        "周德海把工具袋拎起来。他摸了摸磨得发亮的管钳，又看了看起了毛边的袖口。\n\n"
        "“批了？”"
    )
    rep = narrative_repetition_report(text)
    assert rep["subject_ba_top"][0][0] == "周德海"
    assert rep["subject_ba_max"] == 4
    assert rep["wear_total"] == 2
    assert rep["backstory_total"] == 0

    # 道具来历插叙要能被数出来（每样东西都配往事）。
    back = narrative_repetition_report(
        "这把卷尺是当年师父给的。出事前那天晚上，他刻了两个字。谁给他的，不记得了。"
    )
    assert back["backstory_total"] >= 4

    clean = "他折好单子。笔搁下。门带上。“走不走？”"
    assert narrative_repetition_report(clean)["subject_ba_max"] == 0
    # 口语化不能矫枉过正成「全篇三五个字」：短应答有上限，每场要有完整句。
    user = build_user_prompt([], [], None, 3000, work_type=WORK_TYPE_SHORT, is_final=True)
    assert "短应答（≤4 字）不得超过全部对白的" in user
    assert "每场对话至少有一到两处把话说完整" in user


def test_strip_scene_separators():
    """正文里单独成行的 `---` 清掉；破折号、负数、行内连字符不动。"""
    from app.generation.char_set import strip_scene_separators

    text = "第一段。\n\n---\n\n第二段。\n---\n第三段。"
    out, info = strip_scene_separators(text)
    assert out == "第一段。\n\n第二段。\n第三段。"
    assert info == {"applied": True, "count": 2}

    # 不误删：中文破折号、负数、行内连字符、少于三根连字符。
    for keep in ("他说——算了。", "温度是 -3 度。", "well-known 品牌", "-- 两横"):
        same, kinfo = strip_scene_separators(keep)
        assert same == keep, keep
        assert kinfo["applied"] is False, keep


def test_simplify_leaves_japanese_sentences_alone():
    """zhconv 会把日文汉字当繁体转掉（日本語→日本语），含假名的句子必须原样保留。"""
    from app.generation.char_set import to_simplified

    for text in ("彼は図書館へ行った。", "日本語のテキストです。"):
        out, info = to_simplified(text)
        assert out == text, text
        assert info["applied"] is False

    # 同一段里中文句子照转、日文句子保留。
    out, info = to_simplified("他說這時間。彼はbookを読んだ。")
    assert out == "他说这时间。彼はbookを読んだ。"
    assert info["applied"] is True
    assert info["japanese_kept"] == 1


def test_strip_latin_leaves_other_languages_alone():
    """清理只针对中文语境：英文段落、日/韩/俄、法德西重音、复合词都不动。"""
    from app.generation.char_set import strip_embedded_latin

    untouched = [
        "He walked into the archive room and said countless words.",
        "彼はbookを読んだ。",
        "그는book을 읽었다.",
        "他说привет很好。",
        "他说café很好。",
        "他说Straße很长。",
        "他说mañana再说。",
        "他用iphone拍照。",
        "他说well-known很好。",
        "他念了一遍 Zhu Wei。",
    ]
    for text in untouched:
        out, info = strip_embedded_latin(text)
        assert out == text, text
        assert info["applied"] is False, text


def test_short_prompt_requires_simplified_chinese():
    text = build_system_prompt(
        "温情小故事", {}, work_type=WORK_TYPE_SHORT, is_final=True,
    )
    assert "不得出现繁体字" in text


def test_length_guard_relaxes_for_short_stories():
    from app.generation.length_guard import length_block_evidence

    quality = {
        "length_path": {
            "limit": 6000, "path": "compression", "compression_accepted": False,
        }
    }
    short = SimpleNamespace(work_type="short", generation_length=5000)
    serial = SimpleNamespace(work_type="serial", generation_length=5000)

    # 短篇：11224 字符（约 2.2× 目标）接受，只由 engine 记 warning。
    assert length_block_evidence(short, "字" * 11224, quality) is None
    # 超过放宽倍数仍拦截，防跑飞。
    assert length_block_evidence(short, "字" * 16000, quality) is not None
    # 连载口径不变。
    assert length_block_evidence(serial, "字" * 7000, quality) is not None
