# -*- coding: utf-8 -*-
"""Round 9 P0 · 作者性五项 shadow 指标与只读报告 API。

覆盖：
- 五项固定顺序/字段/稳定 evidence id/确定性/只读不阻断；
- 前情重述：前序大段重合命中、纯新内容不误报、对白复述不自动判、无前序 insufficient；
- 设定标签复读：前序已出现 + 断言句命中、首次出场不误报、动作句不误报、本章重复、无标签 insufficient；
- 章末总结/升华：结尾命中、动作收尾不误报、中段升华不算章末、短文本 insufficient；
- 段/句长均匀度：句段同时过匀 flagged、变化充分 clear、对白密集/短章 insufficient；
- POV 越界/全知解释：明确全知线索 flagged、一般心理描写不误报、对白内不误报、已确认 pov_notice 锚点缺失/覆盖；
- GET /authorial-shadow：只读不写 generation/contract、chapter 取章号、最新正文回退、404/跨项目隔离。
"""
from __future__ import annotations

import copy
import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import authoriality  # noqa: E402
from app.authoriality import shadow as S  # noqa: E402
from app.authoriality.contract import (  # noqa: E402
    AuthorEntryCreate,
    AuthorialProposalRequest,
    AuthorialProposalEntry,
    add_author_entry,
    get_contract_snapshot,
    propose_entries,
    set_chapter_policy,
    ChapterPolicyRequest,
)
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuthorialContract, Generation, Project, StoryCard  # noqa: E402

PREFIX = "authorial-shadow-test-"
client = TestClient(app)
METRIC_KEYS = [
    "id", "label", "kind", "mode", "blocking", "status", "value", "unit",
    "confidence", "needs_human_confirmation", "summary", "evidence",
    "exemptions", "suggestion", "signals", "notes",
]


def _wipe(session) -> None:
    pids = [
        int(pid)
        for (pid,) in session.query(Project.id)
        .filter(Project.title.like(f"{PREFIX}%"))
        .all()
    ]
    if pids:
        session.query(AuthorialContract).filter(
            AuthorialContract.project_id.in_(pids)
        ).delete(synchronize_session=False)
        session.query(Generation).filter(Generation.project_id.in_(pids)).delete(
            synchronize_session=False
        )
        session.query(StoryCard).filter(StoryCard.project_id.in_(pids)).delete(
            synchronize_session=False
        )
        session.query(Project).filter(Project.id.in_(pids)).delete(
            synchronize_session=False
        )
    session.commit()


@pytest.fixture()
def db():
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    _wipe(session)
    try:
        yield session
    finally:
        _wipe(session)
        session.close()


def _project(db, title: str = "p1", **kwargs) -> Project:
    project = Project(title=f"{PREFIX}{title}", genre="悬疑", **kwargs)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _metric(report: dict, metric_id: str) -> dict:
    items = [item for item in report["metrics"] if item["id"] == metric_id]
    assert len(items) == 1, f"metric {metric_id} missing/duplicated"
    return items[0]


def _assert_metric_shape(metric: dict) -> None:
    assert set(METRIC_KEYS) <= set(metric)
    assert metric["mode"] == "shadow" and metric["blocking"] is False
    assert metric["status"] in S.STATUSES
    assert 0.0 <= float(metric["confidence"]) <= 1.0
    assert 0.0 <= float(metric["value"]) <= 1.0
    assert isinstance(metric["evidence"], list)
    assert isinstance(metric["exemptions"], list) and metric["exemptions"]
    assert isinstance(metric["suggestion"], str) and metric["suggestion"]
    assert isinstance(metric["signals"], dict)
    assert isinstance(metric["needs_human_confirmation"], bool)
    if metric["status"] in ("watch", "flagged"):
        assert metric["needs_human_confirmation"] is True
    else:
        assert metric["needs_human_confirmation"] is False
    for ev in metric["evidence"]:
        assert ev["id"].startswith("ev_") and len(ev["id"]) == 15
        assert isinstance(ev["quote"], str) and ev["quote"]
        assert isinstance(ev["note"], str) and ev["note"]


# ---------------------------------------------------------------------------
# 1) 公共契约 / 确定性
# ---------------------------------------------------------------------------


def test_report_shape_determinism_and_stable_evidence_ids():
    prior = [{
        "segment_no": 1, "chapter_range": "第1章",
        "text": "老周把螺丝刀在袖口擦了两下，蹲下去拧收音机后盖。雨点砸在铁皮棚顶，像一把碎豆子。",
    }]
    text = (
        "老周把螺丝刀在袖口擦了两下，蹲下去拧收音机后盖。雨点砸在铁皮棚顶，像一把碎豆子。\n\n"
        "修好之后，他把收音机贴在耳边，里面只有沙沙的电流声。\n\n"
        + "巷子里的积水漫过鞋面，他低着头往前走，路灯在身后一盏一盏暗下去。" * 3
    )
    labels = [{"label": "渡口末班摆渡人", "source": "plot_bible"}]
    first = S.analyze_text(text, prior_chapters=prior, setting_labels=labels)
    second = S.analyze_text(text, prior_chapters=prior, setting_labels=labels)
    assert first == second
    assert [item["id"] for item in first["metrics"]] == list(S.METRIC_ORDER)
    assert first["mode"] == "shadow" and first["blocking"] is False
    assert first["read_only"] is True
    assert first["schema_version"] == 1
    assert "不阻断" in first["disclaimer"] and "不自动改写" in first["disclaimer"]
    assert first["human_review_required"] is True
    counts = first["summary"]
    assert sum(counts.values()) == 5
    for status, count in counts.items():
        assert count == sum(1 for item in first["metrics"] if item["status"] == status)
    for metric in first["metrics"]:
        _assert_metric_shape(metric)
    recap = _metric(first, "recap_restatement")
    assert recap["status"] in ("watch", "flagged")
    assert recap["evidence"] and recap["evidence"][0]["id"].startswith("ev_")
    assert recap["evidence"][0]["matched_prior_segment"] == 1
    # 不存在的语义判断项不在这五项中；也不提供自动修复动作
    assert all("旧意象" not in item["label"] for item in first["metrics"])
    assert all("apply" not in item and "rewrite" not in item for item in first["metrics"])


def test_unknown_chapter_and_empty_text_do_not_crash():
    with pytest.raises(Exception):
        S.analyze_text("abc", chapter=0)
    report = S.analyze_text("", prior_chapters=[])
    assert len(report["metrics"]) == 5
    assert all(item["status"] == "insufficient_data" for item in report["metrics"])
    assert report["human_review_required"] is False


# ---------------------------------------------------------------------------
# 2) 前情重述
# ---------------------------------------------------------------------------

RECAP_PRIOR = (
    "老周把螺丝刀在袖口擦了两下，蹲下去拧收音机后盖。雨点砸在铁皮棚顶，声音像一把碎豆子。"
    "他把螺丝刀咬在嘴里，腾出手去拨那根断掉的铜线，铜线头上有一点发黑的焊锡。"
)
RECAP_POSITIVE = (
    "老周把螺丝刀在袖口擦了两下，蹲下去拧收音机后盖。雨点砸在铁皮棚顶，声音像一把碎豆子。\n\n"
    "修好之后，他把收音机贴在耳边，里面只有沙沙的电流声。他拧了拧旋钮，声音还是不肯出来。\n\n"
    "巷口的积水漫过鞋面，他拎着工具箱往外走。路灯把他的影子拉得很长，又被风吹得晃了晃。"
)


def test_recap_restatement_positive_negative_and_insufficient():
    prior = [{"segment_no": 4, "chapter_range": "第4章", "text": RECAP_PRIOR}]
    positive = S.analyze_text(RECAP_POSITIVE, prior_chapters=prior)
    metric = _metric(positive, "recap_restatement")
    _assert_metric_shape(metric)
    assert metric["status"] in ("watch", "flagged")
    assert metric["value"] > 0
    assert metric["needs_human_confirmation"] is True
    assert metric["signals"]["prior_segments"] == [4]
    assert metric["signals"]["restated_sentences"] >= 1
    quotes = " ".join(ev["quote"] for ev in metric["evidence"])
    assert "老周把螺丝刀在袖口擦了两下" in quotes
    assert any(ev.get("matched_prior_segment") == 4 for ev in metric["evidence"])
    assert "门诊" not in quotes

    clean = (
        "她推开诊所的玻璃门，风铃撞在门框上，发出一声闷响。"
        "候诊椅上坐着个打盹的老人，膝盖上摊着一份叠得整整齐齐的晚报。"
        "她把手套塞进口袋，低头看了一眼腕表，又抬头望向走廊尽头的灯。"
    )
    negative = _metric(S.analyze_text(clean, prior_chapters=prior), "recap_restatement")
    assert negative["status"] == "clear"
    assert negative["evidence"] == [] and negative["value"] == 0.0
    assert negative["needs_human_confirmation"] is False

    first = _metric(S.analyze_text(RECAP_POSITIVE, prior_chapters=[]), "recap_restatement")
    assert first["status"] == "insufficient_data"
    assert first["confidence"] == 0.0 and first["needs_human_confirmation"] is False
    assert first["value"] == 0.0


def test_recap_does_not_judge_pure_dialogue_repetition():
    prior = [{
        "segment_no": 1, "chapter_range": "第1章",
        "text": "“你必须在天亮之前离开码头，别回头，也别相信那个穿灰大衣的人。”她说。",
    }]
    current = (
        "“你必须在天亮之前离开码头，别回头，也别相信那个穿灰大衣的人。”她说。\n\n"
        "她把灯芯拨亮，屋里安静下来，墙上的影子跟着缩了缩。炉子里的水开了，壶盖轻轻地响。"
    )
    metric = _metric(S.analyze_text(current, prior_chapters=prior), "recap_restatement")
    assert metric["status"] == "clear"
    assert metric["signals"]["restated_sentences"] == 0
    assert metric["needs_human_confirmation"] is False


# ---------------------------------------------------------------------------
# 3) 设定标签复读
# ---------------------------------------------------------------------------


def test_setting_label_repetition_prior_intro_vs_first_mention(db):
    project = _project(
        db,
        plot_bible={
            "characters": [
                {"name": "老周", "role": "渡口末班摆渡人", "motivation": "查清姐姐死因"},
                {"name": "阿宁", "personality": "外冷内热", "identity": "夜班护士"},
            ]
        },
    )
    db.add(
        StoryCard(
            project_id=project.id, kind="character", title="老周",
            fields={
                "personality": "寡言少语",
                "sample_lines": "这句示例台词不应成为设定标签",
                "known_facts": "姐姐死在渡口，这属于动态剧情事实",
            },
        )
    )
    db.commit()
    db.refresh(project)
    cards = db.query(StoryCard).filter(StoryCard.project_id == project.id).all()
    labels = S.collect_setting_labels(project, cards)
    label_texts = {item["label"] for item in labels}
    assert "渡口末班摆渡人" in label_texts
    assert "姐姐死因" in label_texts
    assert "外冷内热" in label_texts
    assert "寡言少语" in label_texts
    assert not any("这句示例台词" in item for item in label_texts)
    assert not any("动态剧情事实" in item for item in label_texts)

    prior = [{
        "segment_no": 1, "chapter_range": "第1章",
        "text": "老周是渡口末班摆渡人，终年守在渡口。夜雾压下来，他把缆绳在木桩上绕了三圈。",
    }]
    current = (
        "老周是渡口末班摆渡人，这一点谁都知道。他把缆绳在木桩上绕了三圈，而后抬头看天。\n\n"
        "水面起了雾，船灯晃了两下。他把湿透的帆布拖到棚下，抖了抖上面的水。"
    )
    metric = _metric(
        S.analyze_text(current, prior_chapters=prior, setting_labels=labels),
        "setting_label_repetition",
    )
    _assert_metric_shape(metric)
    assert metric["status"] in ("watch", "flagged")
    hit_ev = metric["evidence"][0]
    assert hit_ev["matched_label"] == "渡口末班摆渡人"
    assert hit_ev["established_by"] == "prior_chapter"
    assert hit_ev["prior_segment"] == 1
    assert hit_ev["assertive_cue"] == "是"
    assert metric["signals"]["labels_checked"] >= 5
    assert metric["signals"]["established_labels"] >= 1
    assert metric["needs_human_confirmation"] is True

    # 首次出场：没有前文出现过，单次介绍不判标签复读
    first_intro = _metric(
        S.analyze_text(
            "老周是渡口末班摆渡人。夜雾压下来，他把缆绳在木桩上绕了三圈，然后抬头看天。",
            prior_chapters=[], setting_labels=labels,
        ),
        "setting_label_repetition",
    )
    assert first_intro["status"] == "clear"
    assert first_intro["evidence"] == []

    # 设定已经存在，但本句只是动作描写（无断言/解释语气）→ 不误报
    action_only = _metric(
        S.analyze_text(
            "他把渡口末班摆渡人的斗笠挂在船头，蹲下去检查缆绳。",
            prior_chapters=prior, setting_labels=labels,
        ),
        "setting_label_repetition",
    )
    assert action_only["status"] == "clear"

    # 没有设定标签 → insufficient_data（不拿正文反推标签）
    no_labels = _metric(
        S.analyze_text(current, prior_chapters=prior, setting_labels=[]),
        "setting_label_repetition",
    )
    assert no_labels["status"] == "insufficient_data"
    assert no_labels["value"] == 0.0 and no_labels["confidence"] == 0.0


def test_setting_label_repetition_within_chapter_repeat_counts_from_second():
    labels = [{"label": "渡口末班摆渡人", "source": "plot_bible"}]
    text = (
        "老周是渡口末班摆渡人。\n\n"
        "码头的人都说，老周是渡口末班摆渡人，这话一点不假。\n\n"
        "他把缆绳在木桩上绕了三圈，抬头看了一眼天色。"
    )
    metric = _metric(
        S.analyze_text(text, prior_chapters=[], setting_labels=labels),
        "setting_label_repetition",
    )
    assert metric["signals"]["flagged_sentences"] == 1
    assert len(metric["evidence"]) == 1
    ev = metric["evidence"][0]
    assert ev["established_by"] == "repeated_in_chapter"
    assert ev["occurrence_no"] == 2
    assert "码头的人都说" in ev["quote"]
    assert metric["status"] in ("watch", "flagged")
    assert metric["needs_human_confirmation"] is True


# ---------------------------------------------------------------------------
# 4) 章末总结 / 升华
# ---------------------------------------------------------------------------

ENDING_POSITIVE = (
    "雨下了一整夜，巷口的灯在风里晃来晃去。他推开门，把湿透的外套搭在椅背上。"
    "她没有抬头，只把一只搪瓷杯往他那边推了推。\n\n"
    "他喝了一口，茶是凉的，杯沿有一道旧缺口。窗外的水顺着屋檐往下滴，一下一下，"
    "落在台阶上那只空铁桶里。\n\n"
    "他终于明白，所谓成长，不过是在失去之后学会沉默。从此以后，他再也不会回头了。"
    "这一夜，注定无人入眠。"
)
ENDING_CLEAR = (
    "雨下了一整夜，巷口的灯在风里晃来晃去。他推开门，把湿透的外套搭在椅背上。"
    "她没有抬头，只把一只搪瓷杯往他那边推了推。\n\n"
    "他喝了一口，茶是凉的，杯沿有一道旧缺口。窗外的水顺着屋檐往下滴，一下一下，"
    "落在台阶上那只空铁桶里。\n\n"
    "他把螺丝刀插回工具袋，拉开门，走进了雨里。"
)
ENDING_MID_UPLIFT = (
    "雨下了一整夜，巷口的灯在风里晃来晃去。他推开门，把湿透的外套搭在椅背上。\n\n"
    "他终于明白，所谓成长，不过是在失去之后学会沉默。从此以后，他再也不会回头了。"
    "这一夜，注定无人入眠。\n\n"
    "她把搪瓷杯收进水池，拧开水龙头，把手上的油污一点点搓掉。水声很大，盖过了窗外的雨。\n\n"
    "他从工具袋里摸出螺丝刀，插回腰间的皮套，拉开门，走进了雨里。"
)


def test_ending_summary_positive_clear_scope_and_short():
    positive = S.analyze_text(ENDING_POSITIVE)
    metric = _metric(positive, "ending_summary_uplift")
    _assert_metric_shape(metric)
    assert metric["status"] == "flagged"
    assert metric["signals"]["final_sentence_flagged"] is True
    assert metric["signals"]["flagged_sentences"] >= 2
    assert metric["signals"]["ending_paragraphs"] == [2, 3]
    assert metric["needs_human_confirmation"] is True
    quotes = [ev["quote"] for ev in metric["evidence"]]
    assert any("这一夜，注定无人入眠" in quote for quote in quotes)
    assert any("他终于明白" in quote for quote in quotes)
    assert all(ev["paragraph"] in (2, 3) for ev in metric["evidence"])
    # 建议只提示，不等于自动改写
    assert "人工确认" in metric["suggestion"]

    clear = _metric(S.analyze_text(ENDING_CLEAR), "ending_summary_uplift")
    assert clear["status"] == "clear"
    assert clear["evidence"] == [] and clear["value"] == 0.0
    assert clear["needs_human_confirmation"] is False

    mid = _metric(S.analyze_text(ENDING_MID_UPLIFT), "ending_summary_uplift")
    assert mid["status"] == "clear"
    assert mid["signals"]["final_sentence_flagged"] is False

    short = _metric(S.analyze_text("这一夜，注定无人入眠。"), "ending_summary_uplift")
    assert short["status"] == "insufficient_data"
    assert short["confidence"] == 0.0 and short["needs_human_confirmation"] is False


# ---------------------------------------------------------------------------
# 5) 段落 / 句长均匀度
# ---------------------------------------------------------------------------

UNIFORM_SENTENCE = "夜色压在渡口的木桩上，风从水面吹过来，带着潮湿的凉意。"
UNIFORM_TEXT = "\n\n".join([UNIFORM_SENTENCE * 3 for _ in range(10)])
VARIED_TEXT = "\n\n".join(
    [
        "他推门。",
        "雨点砸在铁皮棚顶，声音像一把碎豆子，滚过来，又滚过去。老周把湿透的伞靠在门边，"
        "水滴顺着伞骨一颗一颗落在地板上，积成很小的一滩。屋角的旧风扇吱呀转着，把潮气吹得到处都是。",
        "“你来了。”她抬起头，把手里的针线活往膝盖上一放，声音很轻。",
        "风停了。",
        "她没有再说话，只把凉透的茶往他那边推了推。他也没有开口，盯着杯口那层薄薄的浮沫，"
        "忽然想起许多年前他们第一次坐在这张桌子前，也是这样一个潮湿得让人发闷的夜晚，"
        "只是那时谁都不肯先开口。他记得那天她也穿着这件灰蓝色的毛衣。",
        "灯芯抖了一下。",
        "他起身去关窗，手按在窗框上，指腹蹭到一层薄灰，窗外巷口的灯还亮着，照着积水里摇晃的招牌。",
        "远处有人喊了一声什么，又很快被夜吞掉，像从来没有发生过。",
        "他回头看她。",
        "她把围巾往上拉了拉，起身收碗，袖子擦过桌沿，带倒了一双筷子。他弯腰去拣，"
        "她也正好蹲下去，两人的手在半空停了一下，谁也没碰到谁。她先站了起来，把碗摞在一块儿。",
        "雨小了些。",
        "他忽然说：“明天我再来。”她顿了顿，把筷子摆正，说：“茶还是凉的。”门外传来船笛声，拖得很长。",
    ]
)
DIALOGUE_HEAVY = "\n\n".join(
    ["“你今天到底来不来码头找我，我在冷风里已经等了整整两个时辰。”"] * 12
)


def test_rhythm_uniformity_positive_negative_and_exemptions():
    uniform = _metric(S.analyze_text(UNIFORM_TEXT), "rhythm_uniformity")
    _assert_metric_shape(uniform)
    assert uniform["status"] == "flagged"
    assert uniform["needs_human_confirmation"] is True
    sig = uniform["signals"]
    assert sig["sentences"] >= 30 and sig["eligible_paragraphs"] >= 8
    assert sig["sentence_cv"] < 0.22 and sig["paragraph_cv"] < 0.18
    assert sig["uniformity_index"] > 0.9
    assert len(uniform["evidence"]) >= 1
    assert all(ev["quote"] for ev in uniform["evidence"])
    assert "句长 CV" in uniform["notes"] and "CV" in uniform["summary"]

    varied = _metric(S.analyze_text(VARIED_TEXT), "rhythm_uniformity")
    _assert_metric_shape(varied)
    assert varied["status"] == "clear"
    assert varied["evidence"] == []
    vs = varied["signals"]
    assert vs["sentences"] >= 20 and vs["eligible_paragraphs"] >= 5
    assert vs["sentence_cv"] > 0.35 and vs["paragraph_cv"] > 0.28
    assert vs["uniformity_index"] < 0.2

    short = _metric(S.analyze_text(VARIED_TEXT[:120]), "rhythm_uniformity")
    assert short["status"] == "insufficient_data"
    assert short["confidence"] == 0.0 and short["needs_human_confirmation"] is False

    dialogue = _metric(S.analyze_text(DIALOGUE_HEAVY), "rhythm_uniformity")
    assert dialogue["status"] == "insufficient_data"
    assert dialogue["signals"]["dialogue_ratio"] >= 0.55
    assert dialogue["needs_human_confirmation"] is False


# ---------------------------------------------------------------------------
# 6) POV 越界 / 全知解释
# ---------------------------------------------------------------------------

POV_POSITIVE = (
    "雨打在窗上。他不知道的是，那封信早已被调包。她坐在灯下补衣服，针脚细密，谁也没有想到。"
    "多年以后，他才明白那晚她为什么没有抬头。他把凉茶喝完，起身关窗。"
)
POV_NORMAL = (
    "他明白她的意思，点了点头，把茶杯放回桌上。窗外的雨还在下，街角那家面馆的灯已经熄了，"
    "只剩招牌在风里轻轻晃。她起身收碗，袖子擦过桌沿，带倒了一双筷子。他弯腰去捡，"
    "她却先一步蹲了下去，两人的手在半空停了一下，谁也没碰到谁。"
)


def test_pov_exposition_positive_negative_and_dialogue_exclusion():
    positive = S.analyze_text(POV_POSITIVE)
    metric = _metric(positive, "pov_exposition")
    _assert_metric_shape(metric)
    assert metric["status"] == "flagged"
    assert metric["confidence"] >= 0.85
    assert metric["signals"]["flagged_sentences"] >= 2
    assert metric["signals"]["anchor_total"] == 0
    assert metric["needs_human_confirmation"] is True
    quotes = " ".join(ev["quote"] for ev in metric["evidence"])
    assert "那封信早已被调包" in quotes
    assert "多年以后" in quotes
    assert any("unknown_to_character" in ev.get("cues", []) for ev in metric["evidence"])
    assert metric["signals"]["cues_by_type"]["future_narrator"] >= 1

    normal = _metric(S.analyze_text(POV_NORMAL), "pov_exposition")
    assert normal["status"] == "clear"
    assert normal["evidence"] == [] and normal["value"] == 0.0
    assert normal["needs_human_confirmation"] is False

    # 对白里的“你不知道的是”是角色台词，不是叙述者全知 → 不自动判
    dialogue = (
        "“你不知道的是，那封信早就被调包了。”她说。\n\n"
        "他把茶杯放回桌上，起身把窗子关严。"
    )
    quoted = _metric(S.analyze_text(dialogue), "pov_exposition")
    assert quoted["status"] == "clear"
    assert quoted["signals"]["flagged_sentences"] == 0


def test_pov_contract_anchor_coverage_missing_and_present():
    missing_text = "他推开门，把湿透的伞靠在墙边。屋里的灯还亮着，桌上放着一只凉透的茶杯。"
    entries = [
        {
            "id": "ae_pov1", "kind": "pov_notice", "text": "对方手上的伤",
            "status": "confirmed", "scope": "book", "scope_ref": None,
        }
    ]
    report = S.analyze_text(missing_text, contract_entries=entries, chapter=1)
    metric = _metric(report, "pov_exposition")
    assert metric["status"] == "watch"
    assert metric["confidence"] == 0.45
    assert metric["needs_human_confirmation"] is True
    assert metric["signals"]["anchor_total"] == 1
    assert metric["signals"]["anchor_matched"] == 0
    assert metric["signals"]["anchor_missing"] is True
    assert metric["evidence"][0]["source"] == "contract_anchor"
    assert metric["evidence"][0]["quote"] == "对方手上的伤"

    present_text = "他推开门，看见对方手上的伤还缠着纱布。"
    present = _metric(
        S.analyze_text(present_text, contract_entries=entries, chapter=1),
        "pov_exposition",
    )
    assert present["status"] == "clear"
    assert present["signals"]["anchor_matched"] == 1
    assert present["evidence"] == []

    # proposed / 其它章 / retired 的条目不算已确认本场锚点
    ignored_entries = [
        {**entries[0], "status": "proposed"},
        {**entries[0], "status": "retired"},
        {**entries[0], "status": "confirmed", "scope": "chapter", "scope_ref": "2"},
    ]
    ignored = _metric(
        S.analyze_text(missing_text, contract_entries=ignored_entries, chapter=1),
        "pov_exposition",
    )
    assert ignored["signals"]["anchor_total"] == 0
    assert ignored["status"] == "clear"


# ---------------------------------------------------------------------------
# 7) GET /authorial-shadow：只读 / 章节键 / 404 / 跨项目
# ---------------------------------------------------------------------------


def test_shadow_api_is_read_only_reports_chapter_and_contract_usage(db):
    project = _project(
        db,
        plot_bible={"characters": [{"name": "老周", "role": "渡口末班摆渡人"}]},
    )
    gen1 = Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章", text=RECAP_PRIOR,
    )
    gen2 = Generation(
        project_id=project.id, segment_no=5, chapter_range="第2章",
        text=RECAP_POSITIVE, quality_json='{"sentinel": true}',
    )
    db.add_all([gen1, gen2])
    db.commit()
    db.refresh(gen1)
    db.refresh(gen2)

    # 作者写入一条条目 + 给第 2 章策略（chapter key 取章号 2，不是 segment_no 5）
    snap = get_contract_snapshot(db, project.id)
    out = add_author_entry(
        db, project.id,
        AuthorEntryCreate(kind="pov_notice", text="对方手上的伤", expected_revision=snap["revision"]),
    )
    out = set_chapter_policy(
        db, project.id, 2,
        ChapterPolicyRequest(
            chapter_role="quiet", closure_level="none", linger_budget=0.2,
            focus_count=1, expected_revision=out["revision"],
        ),
    )
    revision_before = out["revision"]
    entries_before = copy.deepcopy(out["entries"])
    policies_before = copy.deepcopy(out["chapter_policies"])

    url = f"/api/projects/{project.id}/authorial-shadow"
    r = client.get(url, params={"generation_id": gen2.id})
    assert r.status_code == 200
    report = r.json()
    assert report["mode"] == "shadow" and report["blocking"] is False
    assert report["read_only"] is True
    assert report["project_id"] == project.id
    assert report["generation_id"] == gen2.id
    assert report["segment_no"] == 5 and report["chapter"] == 2
    assert report["contract_revision"] == revision_before
    assert report["chapter_policy"]["chapter_role"] == "quiet"
    assert report["chapter_policy"]["closure_level"] == "none"
    assert report["contract_used"]["active_entries"] == 1
    assert report["contract_used"]["chapter_policy_source"] == "author"
    assert [m["id"] for m in report["metrics"]] == list(S.METRIC_ORDER)
    for metric in report["metrics"]:
        _assert_metric_shape(metric)
    assert report["generated_at"].endswith("+00:00")
    # 已确认的 POV 注意点在正文中没有字面锚点 → watch 证据，属于 shadow 提示而非阻断
    pov = _metric(report, "pov_exposition")
    assert pov["status"] == "watch"
    assert pov["evidence"][0]["source"] == "contract_anchor"

    # 只读：generation 文本/quality_json 与合约都没变
    db.expire_all()
    g_after = db.get(Generation, gen2.id)
    assert g_after.text == RECAP_POSITIVE
    assert g_after.quality_json == '{"sentinel": true}'
    row = db.query(AuthorialContract).filter(AuthorialContract.project_id == project.id).one()
    assert row.revision == revision_before
    assert row.entries == entries_before
    assert row.chapter_policies == policies_before

    # 省略 generation_id → 取项目最新正文（segment_no 最大）
    latest = client.get(url)
    assert latest.status_code == 200 and latest.json()["generation_id"] == gen2.id
    # 指定第 1 章正文 → chapter=1（策略走默认 normal）
    first = client.get(url, params={"generation_id": gen1.id})
    assert first.status_code == 200
    assert first.json()["chapter"] == 1
    assert first.json()["chapter_policy"]["chapter_role"] == "normal"
    assert first.json()["chapter_policy"]["chapter_policy_source"] == "default"


def test_shadow_api_404_and_cross_project_isolation(db):
    p1 = _project(db, "p1")
    p2 = _project(db, "p2")
    g1 = Generation(project_id=p1.id, segment_no=1, chapter_range="第1章", text=RECAP_PRIOR)
    g2 = Generation(project_id=p2.id, segment_no=1, chapter_range="第1章", text=RECAP_PRIOR)
    db.add_all([g1, g2])
    db.commit()
    db.refresh(g1)
    db.refresh(g2)

    assert client.get(f"/api/projects/{p1.id}/authorial-shadow", params={"generation_id": g2.id}).status_code == 404
    assert client.get(f"/api/projects/{p2.id}/authorial-shadow", params={"generation_id": g1.id}).status_code == 404
    assert client.get("/api/projects/987654321/authorial-shadow").status_code == 404
    # 项目存在但还没有正文
    p3 = _project(db, "p3")
    assert client.get(f"/api/projects/{p3.id}/authorial-shadow").status_code == 404
    # 不存在的 generation id
    assert client.get(f"/api/projects/{p1.id}/authorial-shadow", params={"generation_id": 987654321}).status_code == 404


def test_shadow_api_does_not_write_when_no_contract_row(db):
    project = _project(db)
    gen = Generation(
        project_id=project.id, segment_no=1, chapter_range="第1章", text=RECAP_PRIOR,
    )
    db.add(gen)
    db.commit()
    db.refresh(gen)
    before = db.query(AuthorialContract).count()
    r = client.get(
        f"/api/projects/{project.id}/authorial-shadow", params={"generation_id": gen.id}
    )
    assert r.status_code == 200
    assert r.json()["contract_revision"] == 0
    db.expire_all()
    assert db.query(AuthorialContract).count() == before == 0
    # 纯读：无作者/Agent 工具被触发，无新表写入
    assert authoriality.shadow.MODE == "shadow"
    assert authoriality.shadow.BLOCKING is False
    assert authoriality.shadow.MAX_EVIDENCE == 5
