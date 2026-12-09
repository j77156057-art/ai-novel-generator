# -*- coding: utf-8 -*-
"""章纲确定性质检内核：相似度、时间线、人物、标题、报告。"""
from __future__ import annotations

import json
import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.outline_qa.characters import (  # noqa: E402
    check_characters,
    find_unregistered_names,
)
from app.outline_qa.report import (  # noqa: E402
    build_report,
    compare_issue_sets,
    compare_reports,
    report_to_dict,
    summarize_issues,
)
from app.outline_qa.schemas import DedupPlan, QAIssue, QAReport  # noqa: E402
from app.outline_qa.similarity import (  # noqa: E402
    adjacent_similarities,
    find_adjacent_duplicates,
    jaccard,
    outline_body,
)
from app.outline_qa.timeline import (  # noqa: E402
    check_timeline,
    normalize_timeline,
    parse_day,
)
from app.outline_qa.titles import check_titles, parse_title, title_stats  # noqa: E402
from app.text_numbers import cn_number  # noqa: E402


# ---------------------------------------------------------------- 相似度


def test_outline_body_strips_chapter_and_title():
    assert outline_body("第12章《开端》：陈默进门。") == "陈默进门。"
    assert outline_body("第3章：没有标题") == "没有标题"


def test_jaccard_identical_and_disjoint():
    a = "第1章《甲》：陈默进门看见倒计时。"
    b = "第2章《乙》：陈默进门看见倒计时。"
    c = "第3章《丙》：林甜甜在奶茶店擦杯子。"
    assert jaccard(a, b) == 1.0
    assert jaccard(a, c) == 0.0


def test_stopwords_reduce_name_inflation():
    a = "第1章《甲》：陈默进门。"
    b = "第2章《乙》：顾长生进门。"
    plain = jaccard(a, b)
    with_names = jaccard(a, b, stopwords=("陈默", "顾长生"))
    assert with_names > plain


def test_find_adjacent_duplicates_marks_later_chapter():
    outline = [
        "第1章《甲》：陈默进门看见倒计时。",
        "第2章《乙》：陈默进门看见倒计时。",
        "第3章《丙》：林甜甜在奶茶店擦杯子。",
    ]
    issues = find_adjacent_duplicates(outline)
    assert len(issues) == 1
    assert issues[0].chapter == 2
    assert issues[0].type == "repetitive"
    assert issues[0].severity == "high"
    assert issues[0].meta["score"] == 1.0


def test_adjacent_similarities_length_and_order():
    outline = [
        "第1章《甲》：陈默进门。",
        "第2章《乙》：陈默进门。",
        "第3章《丙》：完全不同的一段。",
    ]
    rows = adjacent_similarities(outline)
    assert rows[0][:2] == (1, 2)
    assert rows[1][:2] == (2, 3)


def test_trigram_similarity_and_detection():
    a = "第1章《甲》：陈默进门看见倒计时。"
    b = "第2章《乙》：陈默进门看见倒计时。"
    assert jaccard(a, b, n=3) == 1.0
    issues = find_adjacent_duplicates([a, b], n=3)
    assert len(issues) == 1
    assert issues[0].chapter == 2


# ---------------------------------------------------------------- 时间线


def test_cn_number_supports_thousands():
    assert cn_number("九") == 9
    assert cn_number("十") == 10
    assert cn_number("三十一") == 31
    assert cn_number("一百零五") == 105
    assert cn_number("两千零三") == 2003
    assert cn_number("一千二百三十四") == 1234
    assert cn_number("abc") is None


def test_parse_day_handles_arabic_and_chinese():
    assert parse_day("第9天清晨") == 9
    assert parse_day("第三十一天") == 31
    assert parse_day("第234章次日") is None


def test_normalize_timeline_fixes_cross_batch_restart():
    items = [
        {"chapter": 634, "in_story_time": "第108天", "event": "a"},
        {"chapter": 635, "in_story_time": "第9天清晨", "event": "b"},
        {"chapter": 636, "in_story_time": "第9天上午", "event": "c"},
    ]
    new, changed = normalize_timeline(items)
    assert changed == 2
    assert new[1]["in_story_time"] == "第109天清晨"
    assert new[2]["in_story_time"] == "第109天上午"
    # 不修改入参
    assert items[1]["in_story_time"] == "第9天清晨"


def test_normalize_timeline_uses_chapter_anchor():
    items = [
        {"chapter": 234, "in_story_time": "第64天深夜"},
        {"chapter": 235, "in_story_time": "第234章次日早上"},
    ]
    new, changed = normalize_timeline(items)
    assert changed == 1
    assert new[1]["in_story_time"] == "第65天早上"


def test_normalize_timeline_resolves_relative_labels():
    items = [
        {"chapter": 1, "in_story_time": "第10天"},
        {"chapter": 2, "in_story_time": "次日早上"},
        {"chapter": 3, "in_story_time": "同日下午"},
    ]
    new, _ = normalize_timeline(items)
    assert new[1]["in_story_time"] == "第11天早上"
    assert new[2]["in_story_time"] == "第11天下午"


def test_check_timeline_finds_regression():
    items = [
        {"chapter": 1, "in_story_time": "第31天"},
        {"chapter": 2, "in_story_time": "第9天"},
    ]
    issues = check_timeline(items)
    assert len(issues) == 1
    assert issues[0].chapter == 2
    assert issues[0].type == "timeline"
    assert issues[0].severity == "high"


def test_check_timeline_accepts_chinese_progression():
    items = [
        {"chapter": 1, "in_story_time": "第三十一天"},
        {"chapter": 2, "in_story_time": "第32天"},
    ]
    assert check_timeline(items) == []


# ---------------------------------------------------------------- 人物


def _character(**overrides):
    data = {
        "name": "陈默",
        "role": "外卖骑手",
        "motivation": "找到自愿接走死期的人",
        "first_chapter": 1,
        "arc": "从自保到担责",
    }
    data.update(overrides)
    return data


def test_complete_character_has_no_issues():
    assert check_characters([_character()]) == []


def test_legacy_chinese_character_keys_are_accepted():
    legacy = {
        "name": "陈默",
        "role": "外卖骑手",
        "motivation": "找到自愿接走死期的人",
        "首次出场章节": 1,
        "成长弧线": "从自保到担责",
    }
    assert check_characters([legacy]) == []


def test_missing_motivation_and_arc_are_reported():
    issues = check_characters([_character(motivation="", arc="")])
    severities = {issue.severity for issue in issues}
    assert "medium" in severities
    assert "low" in severities


def test_zero_first_chapter_is_treated_as_missing():
    issues = check_characters([_character(first_chapter=0)])
    assert any("first_chapter" in issue.reason for issue in issues)


def test_pending_motivation_is_reported():
    issues = check_characters([_character(motivation="未明确")])
    assert len(issues) == 1
    assert "未明确" in issues[0].reason


def test_unregistered_candidate_name_is_reported():
    outline = [
        "第1章：老赵说这事不对。",
        "第2章：老赵又来了。",
        "第3章：老赵走了。",
    ]
    issues = check_characters(
        [_character()], candidates=["陈默", "老赵"], outline=outline)
    assert len(issues) == 1
    assert issues[0].meta["name"] == "老赵"
    assert issues[0].meta["mentions"] == 3


def test_candidates_need_outline_to_scan():
    assert check_characters([_character()], candidates=["老赵"]) == []


def test_find_unregistered_names_is_conservative():
    outline = [
        "第1章：老赵说这事不对。",
        "第2章：老赵问钱去哪了。",
        "第3章：老赵走前留了话。",
    ]
    assert find_unregistered_names(outline, {"陈默"}) == [("老赵", 3)]
    assert find_unregistered_names(outline, {"陈默", "老赵"}) == []

    generic = [
        "第1章：护士说没事。",
        "第2章：护士问床位。",
        "第3章：护士答不知道。",
        "第4章：直接说没事。",
        "第5章：转头问床位。",
        "第6章：直接答不知道。",
    ]
    assert find_unregistered_names(generic, set()) == []


def test_check_characters_scan_names_is_opt_in():
    outline = [
        "第1章：老赵说这事不对。",
        "第2章：老赵问钱去哪了。",
        "第3章：老赵走前留了话。",
    ]
    assert check_characters([_character()], outline=outline) == []
    issues = check_characters(
        [_character()], outline=outline, scan_names=True)
    assert any(issue.meta.get("name") == "老赵" for issue in issues)


def test_aliases_are_treated_as_registered():
    outline = [
        "第1章：常客来了。",
        "第2章：常客又来了。",
        "第3章：常客走了。",
    ]
    character = _character(name="李想", alias=["常客"], first_chapter=1)
    assert check_characters(
        [character], candidates=["常客"], outline=outline) == []


# ---------------------------------------------------------------- 标题


def test_parse_title_with_and_without_title():
    assert parse_title("第12章《开端》：正文") == (12, "开端")
    assert parse_title("第5章：没有标题") == (5, "")


def test_adjacent_same_title_is_high():
    outline = [
        "第1章《开端》：a",
        "第2章《开端》：b",
        "第3章《转折》：c",
    ]
    issues = check_titles(outline)
    adjacent = [issue for issue in issues if "上一章" in issue.reason]
    assert len(adjacent) == 1
    assert adjacent[0].severity == "high"


def test_title_stats_counts_duplicates():
    outline = [
        "第1章《开端》：a",
        "第2章《开端》：b",
        "第3章《转折》：c",
    ]
    stats = title_stats(outline)
    assert stats["duplicate_types"] == 1
    assert stats["max_repeat"] == 2
    assert stats["adjacent_same_title_pairs"] == 1


def test_title_over_repeat_limit():
    outline = [f"第{i}章《重复》：正文" for i in range(1, 5)]
    issues = check_titles(outline, max_repeat=2)
    over = [issue for issue in issues if "超过" in issue.reason]
    assert len(over) == 1
    assert over[0].severity == "medium"


def test_duplicate_types_summary_issue():
    outline = []
    for index in range(6):
        title = f"标题{index}"
        outline.append(f"第{index * 2 + 1}章《{title}》：a")
        outline.append(f"第{index * 2 + 2}章《{title}》：b")
    issues = check_titles(outline, max_duplicate_types=5)
    assert any(issue.reason.startswith("重复标题种数") for issue in issues)


# ---------------------------------------------------------------- 报告


def test_build_report_summarizes_and_json_serializes():
    issues = [
        QAIssue(chapter=2, type="repetitive", severity="high", reason="重复"),
        QAIssue(chapter=0, type="title", severity="low", reason="标题"),
    ]
    report = build_report(
        50, issues, total_chapters=1000,
        generated_at="2026-12-09T00:00:00+00:00")
    assert isinstance(report, QAReport)
    summary = report.metrics["summary"]
    assert summary["total"] == 2
    assert summary["by_type"] == {"repetitive": 1, "title": 1}
    assert summary["chapters"] == 1
    payload = report_to_dict(report)
    assert json.loads(json.dumps(payload, ensure_ascii=False))["project_id"] == 50


def test_summarize_issues_empty():
    assert summarize_issues([]) == {
        "total": 0,
        "by_type": {},
        "by_severity": {},
        "chapters": 0,
    }


def test_compare_reports_counts_fixed_new_and_persisting():
    before = build_report(
        50,
        [
            QAIssue(chapter=2, type="repetitive", severity="high", reason="重复"),
            QAIssue(chapter=0, type="title", severity="low", reason="标题"),
        ],
        total_chapters=100,
        generated_at="2026-12-09T00:00:00+00:00",
    )
    after = build_report(
        50,
        [QAIssue(chapter=0, type="title", severity="low", reason="标题")],
        total_chapters=100,
        generated_at="2026-12-09T00:00:00+00:00",
    )
    diff = compare_reports(before, after)
    assert diff["fixed"] == 1
    assert diff["new"] == 0
    assert diff["persisting"] == 1
    assert diff["fixed_keys"] == [[2, "repetitive"]]

    raw = compare_issue_sets([], [])
    assert raw["before"] == 0 and raw["after"] == 0


def test_dedup_plan_schema():
    plan = DedupPlan(
        chapter=2,
        reason="与上一章重复",
        thread="赵小满线",
        target_info="新地址对不上",
    )
    assert plan.to_dict()["thread"] == "赵小满线"
    with pytest.raises(ValueError):
        DedupPlan(chapter=-1, reason="x")
    with pytest.raises(ValueError):
        DedupPlan(chapter=1, reason="")


def test_issue_rejects_unknown_type_and_severity():
    with pytest.raises(ValueError):
        QAIssue(chapter=1, type="unknown", severity="high", reason="x")
    with pytest.raises(ValueError):
        QAIssue(chapter=1, type="repetitive", severity="urgent", reason="x")
