from app.ai_detection.cross_chapter import audit, next_hint, verified


def stalled(thread="查明信使下落"):
    return {"status": "stalled", "axis": "investigation", "thread": thread}


def test_repeated_dialogue_and_stalled_thread_create_blocking_signal():
    chapters = [
        (1, "林澜说：“你看过那封信了吗？”沈砚摇头。"),
        (2, "林澜说：“你看过那封信了吗？”沈砚还是摇头。"),
        (3, "林澜说：“你看过那封信了吗？”沈砚仍然摇头。"),
    ]
    report = audit(chapters, reports=[stalled(), stalled(), stalled()])
    ids = {item["id"] for item in report["findings"]}
    assert report["status"] == "blocked"
    assert "dialogue_repetition_streak" in ids
    assert "plot_stagnation_streak" in ids
    assert "跨章节质量闸门" in next_hint(report)


def test_new_dialogue_and_progress_clear_cross_chapter_report():
    chapters = [
        (1, "林澜说：“你看过那封信了吗？”沈砚摇头。"),
        (2, "沈砚说：“封港区的门今晚会开。”他把钥匙递过去。"),
        (3, "林澜没有回答，转身把钥匙插进锁孔，门后的警铃立刻响了。"),
    ]
    report = audit(chapters, reports=[stalled(), {"status": "advanced"}, {"status": "advanced"}])
    assert report["status"] == "clear"
    assert report["findings"] == []
    assert next_hint(report) == ""


def test_single_repeated_line_is_review_only_and_keeps_evidence():
    chapters = [
        (1, "周叔说：“先喝口水。”"),
        (2, "周叔把杯子放下。"),
        (3, "周叔说：“先喝口水。”沈砚接过杯子。"),
    ]
    report = audit(chapters, reports=[{"status": "advanced"}] * 3)
    assert report["dialogue_repetition_ratio"] == 1.0
    assert report["status"] == "clear"


def test_report_is_bound_to_exact_chapter_text_versions():
    chapters = [(1, "沈砚把钥匙放在桌上。"), (2, "林澜转身离开。")]
    report = audit(chapters)
    assert verified(report, chapters)
    assert not verified(report, [(1, "沈砚把钥匙交给周叔。"), chapters[1]])


def test_missing_review_breaks_stalled_streak_instead_of_bridging_gap():
    chapters = [(n, f"第{n}章，沈砚仍在寻找信使。") for n in range(1, 5)]
    report = audit(chapters, reports=[stalled(), stalled(), None, stalled()])
    assert report["stalled_streak"] == 1
    assert not any(item["id"] == "plot_stagnation_streak" for item in report["findings"])


def test_threaded_review_uses_stalled_thread_even_when_first_thread_advanced():
    chapters = [(n, f"第{n}章，沈砚仍在寻找信使。") for n in range(1, 4)]
    mixed = {
        "status": "advanced",
        "threads": [
            {"status": "advanced", "thread": "修好钟表"},
            stalled(),
        ],
    }
    report = audit(chapters, reports=[mixed, mixed])
    assert report["stalled_streak"] == 2
    assert any(item["id"] == "plot_stagnation_streak" for item in report["findings"])
