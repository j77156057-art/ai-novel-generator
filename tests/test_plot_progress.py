"""连续三章推进复核，临时库与模型替身。"""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai_detection.plot_progress import HINTS, review, verified
from app.config import settings
from app.generation import plot_progress
from app.llm.provider import OpenAICompatibleChatProvider
from app.models import Generation
from app.routers.assistant_generation import _segment_out
from app.routers.generation import _to_generation_out

CHAPTERS = [(3, "码头的渡工没见过信使。"), (4, "茶铺掌柜也没见过信使。"), (5, "驿站里仍没人见过信使。")]


class Reviewer(OpenAICompatibleChatProvider):
    def __init__(self):
        self.calls = []
        self.payload = {
            "verdict": "stalled", "axis": "investigation", "thread": "寻找信使",
            "changes": {"world": False, "character": False, "reader": False},
            "reason": "模型返回内容不直接注入提示词",
            "evidence": [{"chapter": n, "quote": t[2:-1], "state": "仍没有消息"}
                         for n, t in CHAPTERS],
        }

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls.append(json.loads(user))
        return json.dumps(self.payload, ensure_ascii=False)


@pytest.mark.parametrize("verdict", ["stalled", "advanced"])
def test_grounded_quotes_and_versions(verdict):
    provider = Reviewer()
    provider.payload["verdict"] = verdict
    provider.payload["changes"]["character"] = verdict == "advanced"
    result = review(CHAPTERS, provider)
    assert result["status"] == verdict
    assert bool(result["suggestion"]) == (verdict == "stalled")
    assert all(item["offset"] == 2 for item in result["evidence"])
    assert verified(result, CHAPTERS)
    assert not verified(result, [(3, CHAPTERS[0][1] + "更改")] + CHAPTERS[1:])
    result["evidence"][0]["offset"] += 1
    assert not verified(result, CHAPTERS)


@pytest.mark.parametrize("dimension", ["world", "character", "reader"])
def test_hidden_changes_prevent_stalled_verdict(dimension):
    p = Reviewer()
    p.payload["changes"][dimension] = True
    assert review(CHAPTERS, p)["status"] == "invalid_evidence"
    p.payload["verdict"] = "advanced"
    assert review(CHAPTERS, p)["status"] == "advanced"
    p.payload["changes"][dimension] = "false"
    assert review(CHAPTERS, p)["status"] == "invalid_evidence"


@pytest.mark.parametrize("key,value", [
    ("chapter", 1), ("chapter", 4), ("quote", "并不存在的同义改写"),
    ("quote", "他"), ("state", ""), ("quote", CHAPTERS[1][1]),
])
def test_reject_fabrication_or_wrong_chapter(key, value):
    p = Reviewer()
    p.payload["evidence"][0][key] = value
    assert review(CHAPTERS, p)["status"] == "invalid_evidence"


def test_abstain_and_fail_open():
    p = Reviewer()
    assert review(CHAPTERS[:2], p)["status"] == "insufficient_history"
    assert review(CHAPTERS[:2] + [(6, "尾声")], p)["status"] == "insufficient_history"
    assert review(CHAPTERS[:2] + [(5, "甲" * 30000)], p)["status"] == "too_long"
    assert not p.calls
    p.payload = {"verdict": "uncertain"}
    assert review(CHAPTERS, p)["status"] == "uncertain"
    p.chat = lambda *a, **k: "无法判断"
    assert review(CHAPTERS, p)["status"] == "invalid_evidence"
    p.chat = lambda *a, **k: 1 / 0
    assert review(CHAPTERS, p)["status"] == "unavailable"


def test_review_retries_one_invalid_model_response():
    class FlakyReviewer(Reviewer):
        def __init__(self):
            super().__init__()
            self.calls_count = 0

        def chat(self, system, user, **kwargs):
            self.calls_count += 1
            if self.calls_count == 1:
                return "不是 JSON"
            return super().chat(system, user, **kwargs)

    p = FlakyReviewer()
    result = review(CHAPTERS, p)
    assert result["status"] == "stalled"
    assert result["attempts"] == 2
    assert p.calls_count == 2


def row(segment, chapter, text, pid=1):
    return Generation(project_id=pid, segment_no=segment, chapter_range=f"第{chapter}章", text=text)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "plot_progress_enabled", True)
    monkeypatch.setattr(settings, "progress_ledger_enabled", True)
    engine = create_engine(f"sqlite:///{tmp_path / 'review.sqlite'}")
    Generation.__table__.create(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_rewrite_scope_and_next_hint_invalidated_by_edit(db):
    project = SimpleNamespace(id=1)
    p = Reviewer()
    rows = [row(i, n, t) for i, (n, t) in enumerate(CHAPTERS, 1)]
    rows[-1].text = "同章旧版本"
    db.add_all([*rows, row(4, 6, "后章"), row(1, 3, "其他项目", 2)])
    db.commit()
    q = {"repetition": {"verdict": "ok"}}
    plot_progress.attach(db, project, p, CHAPTERS[-1][1], q, "第5章", 3)
    assert p.calls == [[{"chapter": n, "text": t} for n, t in CHAPTERS]]
    rows[-1].text = CHAPTERS[-1][1]
    rows[-1].quality_json = json.dumps(q)
    db.commit()
    hint = plot_progress.next_hint(db, project, 6, 4)
    assert HINTS["investigation"] in hint and p.payload["reason"] not in hint
    assert not plot_progress.next_hint(db, project, 7, 5)
    for serialize in (_segment_out, _to_generation_out):
        assert serialize(rows[-1])["quality"]["plot_progress"]["status"] == "stalled"
    rows[0].text += "信使回来了。"
    db.commit()
    assert not plot_progress.next_hint(db, project, 6, 4)
    assert _segment_out(rows[-1])["quality"]["plot_progress"] == {"status": "stale"}
    index = plot_progress.index_rows(rows)
    assert _to_generation_out(rows[-1], index=index)["quality"]["plot_progress"] == {"status": "stale"}


def stalled_rows(db):
    project = SimpleNamespace(id=1)
    rows = [row(i, i, f"第{i}章仍在寻找信使。") for i in range(1, 7)]
    db.add_all(rows)
    db.commit()
    p = Reviewer()
    for current in rows[2:5]:
        p.payload["evidence"] = [
            {"chapter": n, "quote": rows[n - 1].text, "state": "仍没有消息"}
            for n in range(current.segment_no - 2, current.segment_no + 1)
        ]
        quality = {}
        plot_progress.attach(db, project, p, current.text, quality, current.chapter_range, current.segment_no)
        assert quality["plot_progress"]["status"] == "stalled"
        current.quality_json = json.dumps(quality)
        db.commit()
    assert len(p.calls) == 3
    assert [c["chapter"] for c in p.calls[-1]] == [3, 4, 5]
    return rows


def test_next_hint_escalates_only_for_adjacent_valid_stalled_reports(db):
    project = SimpleNamespace(id=1)
    rows = stalled_rows(db)
    hint = plot_progress.next_hint(db, project, 6, 6)
    assert "连续3次推进复核停滞" in hint
    assert "禁止只换地点、改说法或重复确认" in hint

    rows[3].quality_json = json.dumps({"plot_progress": {"status": "stale"}})
    db.commit()
    hint = plot_progress.next_hint(db, project, 6, 6)
    assert "连续3次推进复核停滞" not in hint
    assert "前三章推进复核" in hint


@pytest.mark.parametrize("change", ["thread", "axis", "version", "malformed"])
def test_adjacent_but_unrelated_or_unverified_windows_do_not_escalate(db, change):
    rows = stalled_rows(db)
    old = json.loads(rows[3].quality_json)["plot_progress"]
    if change == "thread":
        old["thread"] = "寻找失踪的渡船"
    if change == "axis":
        old.update(axis="decision", suggestion=HINTS["decision"])
    rows[3].quality_json = json.dumps({"plot_progress": old})
    if change == "version":
        rows[1].text += "他已经回家。"
    if change == "malformed":
        rows[3].quality_json = "[]"
    db.commit()
    hint = plot_progress.next_hint(db, SimpleNamespace(id=1), 6, 6)
    assert "前三章推进复核" in hint and "连续" not in hint
    assert "寻找" not in hint


def test_shorter_valid_tail_survives_old_gap_and_stale_thread_is_not_reused(db):
    rows = stalled_rows(db)
    project = SimpleNamespace(id=1)
    rows[0].chapter_range = "未编号"
    db.commit()
    assert "连续2次" in plot_progress.next_hint(db, project, 6, 6)
    rows[2].text += "改稿"
    db.commit()
    assert not plot_progress.next_hint(db, project, 6, 6)
    p = Reviewer()
    plot_progress.attach(db, project, p, rows[5].text, {}, "第6章", 6)
    assert isinstance(p.calls[0], list)
    assert [c["chapter"] for c in p.calls[0]] == [4, 5, 6]


def test_later_duplicate_blocks_ambiguous_evidence_on_rewrite(db):
    stalled_rows(db)
    project = SimpleNamespace(id=1)
    db.add(row(7, 2, "后来新增的第二章版本"))
    db.commit()
    assert "前三章推进复核" in plot_progress.next_hint(db, project, 6, 6)
    db.add(row(8, 3, "后来新增的第三章版本"))
    db.commit()
    assert not plot_progress.next_hint(db, project, 6, 6)


@pytest.mark.parametrize("comparison,linked", [
    ({"same": True, "before": "寻找信使", "after": "仍在寻找"}, True),
    ({"same": False}, False),
    ({"same": True, "before": "不存在的引文", "after": "仍在寻找"}, False),
    ({"same": True, "before": "寻找信使", "after": "第4章"}, False),
    ({"same": 1, "before": "寻找信使", "after": "仍在寻找"}, False),
    (None, False),
])
def test_independent_review_precedes_goal_comparison_and_binds_both_windows(db, comparison, linked):
    rows = stalled_rows(db)
    project = SimpleNamespace(id=1)
    p = Reviewer()
    p.payload.update(thread="查明信使下落", evidence=[
        {"chapter": n, "quote": rows[n - 1].text, "state": "没有找到信使"} for n in range(3, 6)
    ])

    def respond(system, user, **kwargs):
        data = json.loads(user)
        p.calls.append(data)
        if len(p.calls) == 1:
            return json.dumps(p.payload)
        if comparison is None:
            raise TimeoutError
        return json.dumps(comparison)

    p.chat = respond
    quality = {}
    plot_progress.attach(db, project, p, rows[4].text, quality, "第5章", 5)
    assert p.calls == [
        [{"chapter": n, "text": rows[n - 1].text} for n in range(3, 6)],
        {"before": {"thread": "寻找信使", "quote": rows[1].text},
         "after": {"thread": "查明信使下落", "quote": rows[4].text}},
    ]
    report = quality["plot_progress"]
    assert report["status"] == "stalled" and report["thread"] == "查明信使下落"
    rows[4].quality_json = json.dumps(quality)
    db.commit()
    expected = "连续3次" if linked else "前三章"
    assert expected in plot_progress.next_hint(db, project, 6, 6)
    # Changing a valid report without changing chapter text must also invalidate the link.
    old = json.loads(rows[3].quality_json)
    old["plot_progress"]["thread"] = "查明渡船下落"
    rows[3].quality_json = json.dumps(old)
    db.commit()
    assert "前三章" in plot_progress.next_hint(db, project, 6, 6)


def test_ambiguous_range_and_disabled_do_not_call_model(db, monkeypatch):
    p = Reviewer()
    db.add_all([row(1, "3–4", "合并章"), row(2, 4, "第四章")])
    db.commit()
    q = {}
    project = SimpleNamespace(id=1)
    plot_progress.attach(db, project, p, "正文", q, "第5章", 3)
    assert q["plot_progress"]["status"] == "insufficient_history"
    for label in ["段3", "第5–6章", None]:
        plot_progress.attach(db, project, p, "正文", {}, label, 3)
    plot_progress.attach(db, project, p, "正文", {}, "第5章", 3, fast_mode=True)
    monkeypatch.setattr(settings, "plot_progress_enabled", False)
    untouched = {}
    plot_progress.attach(db, project, p, "正文", untouched, "第5章", 3)
    assert untouched == {}
    assert not p.calls


def test_skip_fast_and_disabled_with_valid_history(db, monkeypatch):
    db.add_all([row(i, n, t) for i, (n, t) in enumerate(CHAPTERS[:2], 1)])
    db.commit()
    p = Reviewer()
    project = SimpleNamespace(id=1)
    q = {}
    plot_progress.attach(db, project, p, CHAPTERS[-1][1], q, "第5章", 3, fast_mode=True)
    for setting in ("plot_progress_enabled", "progress_ledger_enabled"):
        with monkeypatch.context() as patch:
            patch.setattr(settings, setting, False)
            plot_progress.attach(db, project, p, CHAPTERS[-1][1], q, "第5章", 3)
    assert not q and not p.calls
    plot_progress.attach(db, project, p, CHAPTERS[-1][1], q, "第5章", 3)
    assert len(p.calls) == 1 and q["plot_progress"]["status"] == "stalled"


def test_duplicate_labels_invalidate_detail_and_list_together(db):
    rows = [row(i, n, t) for i, (n, t) in enumerate(CHAPTERS, 1)]
    rows[-1].quality_json = json.dumps({
        "repetition": {"verdict": "ok"}, "plot_progress": review(CHAPTERS, Reviewer())})
    duplicate = row(4, 5, "另外一稿")
    db.add_all([*rows, duplicate])
    db.commit()
    index = plot_progress.index_rows([*rows, duplicate])
    assert _to_generation_out(rows[-1], index=index)["quality"]["plot_progress"] == {"status": "stale"}
    assert _segment_out(rows[-1])["quality"]["plot_progress"] == {"status": "stale"}
    assert not plot_progress.next_hint(db, SimpleNamespace(id=1), 6, 5)
