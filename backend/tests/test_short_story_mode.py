"""短篇模式：提示词口径、分段编排、剧情圣经与引导步骤。"""
from __future__ import annotations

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
        short_part=None, is_final=False,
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
        genre="都市", style="番茄", premise="外婆的老收音机", work_type="short",
    )
    bible = _offline_bible(proj, {})
    tiers = [f.get("tier") for f in bible.get("foreshadowing") or []]
    assert tiers and "main" not in tiers
    assert "main" not in str(bible.get("foreshadowing"))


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


def test_traditional_chars_converted_to_simplified():
    from app.generation.char_set import to_simplified

    out, info = to_simplified("她請了假，說這時間。")
    assert out == "她请了假，说这时间。"
    assert info["applied"] is True
    assert info["converted"] >= 4

    same, info2 = to_simplified("她请了假，说这时间。")
    assert same == "她请了假，说这时间。"
    assert info2["applied"] is False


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
