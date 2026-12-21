"""连续三章推进复核，临时库与模型替身。"""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai_detection.plot_progress import HINTS, review, verified
from app.ai_detection.cross_chapter import audit as cross_audit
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
        data = json.loads(user)
        self.calls.append(data)
        if isinstance(data, dict) and "claims" in data:
            return json.dumps([{"id": c["id"], "quote": data["text"]} for c in data["claims"]])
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
    assert q["cross_chapter"]["version"] == "cross-chapter-v1"
    assert q["cross_chapter"]["current_chapter"] == 5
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


def test_cross_chapter_report_is_exposed_only_for_matching_versions(db):
    project = SimpleNamespace(id=1)
    rows = [row(i, n, f"第{n}章正文。") for i, n in enumerate((3, 4, 5), 1)]
    rows[-1].quality_json = json.dumps({"cross_chapter": cross_audit([(n, r.text) for n, r in zip((3, 4, 5), rows)])})
    db.add_all(rows)
    db.commit()
    index = plot_progress.index_rows(rows)
    report = json.loads(rows[-1].quality_json)["cross_chapter"]
    assert plot_progress.public_cross_chapter_report(rows[-1], report, index)["current_chapter"] == 5
    rows[0].text += "前文改稿。"
    db.commit()
    assert plot_progress.public_cross_chapter_report(rows[-1], report, index) == {"status": "stale"}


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


def thread(name, event, chapters, *, axis="investigation", repeated=False):
    return {"thread": name, "axis": axis, "event": event, "repeated": repeated,
            "reason": "分析不能直接注入写手",
            "evidence": [{"chapter": n, "quote": t, "state": "阶段变化"} for n, t in chapters]}


@pytest.mark.parametrize("event,dimension", [
    ("eliminated", "character"), ("boundary", "character"), ("knowledge", "character"),
    ("choice", "character"), ("resource", "world"), ("action", "world"),
    ("cost", "world"), ("reader", "reader"), ("plan", None), ("uncertain", None),
])
def test_thread_changes_derived_from_observed_event(event, dimension):
    p = Reviewer()
    p.payload = {"threads": [thread("寻找信使", event, CHAPTERS)]}
    report = review(CHAPTERS, p)
    assert report["status"] == ("advanced" if dimension else "uncertain")
    assert [k for k, changed in report["changes"].items() if changed] == ([dimension] if dimension else [])
    assert verified(report, CHAPTERS)
    report["threads"][0]["event_label"] = "伪造的变化"
    assert not verified(report, CHAPTERS)


def test_gap_in_a_thread_does_not_count_as_failure_and_edits_in_gap_invalidate_it():
    p = Reviewer()
    p.payload = {"threads": [thread("寻找信使", "repeat", CHAPTERS[::2], repeated=True)]}
    result = review(CHAPTERS, p)
    assert result["status"] == "uncertain" and not result["suggestion"]
    assert verified(result, CHAPTERS)
    changed = [CHAPTERS[0], (4, "信使离开了茶铺。"), CHAPTERS[2]]
    assert not verified(result, changed)


@pytest.mark.parametrize("fault", ["duplicate", "bad_quote", "order", "missing_last", "contradiction",
                                    "bad_event", "not_bool", "too_many"])
def test_invalid_secondary_thread_prevents_untrusted_report(fault):
    p = Reviewer()
    line = thread("归还钥匙", "boundary", CHAPTERS, axis="relationship")
    p.payload = {"threads": [thread("寻找信使", "repeat", CHAPTERS, repeated=True), line]}
    if fault == "duplicate":
        line["thread"] = "寻找信使"
    elif fault == "bad_quote":
        line["evidence"][0]["quote"] = "这句话并不在这一章"
    elif fault == "order":
        line["evidence"].reverse()
    elif fault == "missing_last":
        line["evidence"].pop()
    elif fault == "contradiction":
        line["repeated"] = True
    elif fault == "bad_event":
        line["event"] = "assumed"
    elif fault == "not_bool":
        line["repeated"] = 0
    elif fault == "too_many":
        p.payload["threads"].extend([dict(line, thread="第三条"), dict(line, thread="第四条")])
    assert review(CHAPTERS, p)["status"] == "invalid_evidence"


def test_parallel_threads_keep_independent_streaks_across_reordering_and_rewrites(db):
    project = SimpleNamespace(id=1)
    p = Reviewer()
    rows = [row(i, i, f"第{i}天他仍在找信使。第{i}天仓库钥匙被转交。") for i in range(1, 5)]
    for n, current in enumerate(rows, 1):
        if n >= 3:
            search = thread("求证邮路", "repeat", [
                (k, f"第{k}天他仍在找信使。") for k in range(n - 2, n + 1)
            ], repeated=True)
            transfer = thread("仓库保管权", "resource", [(n, f"第{n}天仓库钥匙被转交。")], axis="decision")
            p.payload = {"threads": [search, transfer] if n == 3 else [transfer, search]}
            quality = {"repetition": {"verdict": "ok"}}
            plot_progress.attach(db, project, p, current.text, quality, current.chapter_range, n)
            current.quality_json = json.dumps(quality)
        db.add(current)
        db.commit()
    assert len(p.calls) == 2
    for serialize in (_segment_out, _to_generation_out):
        result = serialize(rows[-1])["quality"]["plot_progress"]
        assert [line["status"] for line in result["threads"]] == ["advanced", "stalled"]
    hint = plot_progress.next_hint(db, project, 5, 5)
    assert "求证邮路" not in hint and "分析不能直接注入写手" not in hint
    refs = json.loads(hint[hint.index("\n[") + 1:])
    assert len(refs) == 2
    assert "资源或权限转移" == refs[0]["状态"] and "仅在续接此线时" not in refs[0]
    assert "连续2次" in refs[1]["仅在续接此线时"]
    assert "找信使" in refs[1]["原文"] and HINTS["investigation"] in refs[1]["仅在续接此线时"]
    rows[0].text += "旧稿变化"
    db.commit()
    assert "连续2次" not in plot_progress.next_hint(db, project, 5, 5)
    rows[1].text += "又改一章"
    db.commit()
    assert not plot_progress.next_hint(db, project, 5, 5)
    assert _segment_out(rows[-1])["quality"]["plot_progress"] == {"status": "stale"}


def test_dormant_reader_knowledge_carried_as_history_without_replaying_stale_warnings(db):
    p = Reviewer()
    rows = [row(i, i, text) for i, text in enumerate([
        "顾平依然没有找到家印。", "顾平还在找家印。", "舅舅偷偷把家印锁进铁柜。", "姐姐交出了铺子的钥匙。",
    ], 1)]
    db.add_all(rows)
    for i, name, event in [(3, "遗失的家印", "reader"), (4, "借用钥匙", "resource")]:
        p.payload = {"threads": [thread(name, event, [(i, rows[i-1].text)])]}
        result = review(plot_progress._texts(rows[i-3:i]), p)
        rows[i-1].quality_json = json.dumps({"plot_progress": result})
    db.commit()
    hint = plot_progress.next_hint(db, SimpleNamespace(id=1), 5, 5)
    refs = json.loads(hint.split("\n", 1)[1])
    assert [r["章"] for r in refs] == [3, 4]
    assert refs[0]["状态"] == "仅读者知情" and refs[0]["原文"] == rows[2].text
    assert "停滞" not in hint
    rows[0].text += "已修改"
    db.commit()
    assert "铁柜" not in plot_progress.next_hint(db, SimpleNamespace(id=1), 5, 5)


@pytest.mark.parametrize("proof", [None, [], [{"id": False, "quote": "家印仍在顾平手中"}],
                                   [{"id": 0, "quote": "信使其实早已上船"}]])
def test_failed_proof_abstains_only_on_affected_line(proof):
    p = Reviewer()
    p.payload = {"threads": [thread("信使下落", "reader", CHAPTERS),
                             thread("保管钥匙", "plan", CHAPTERS, repeated=True)]}
    first = p.chat

    def respond(system, user, **kwargs):
        if isinstance(json.loads(user), list):
            return first(system, user, **kwargs)
        if proof is None:
            raise TimeoutError
        return json.dumps(proof)

    p.chat = respond
    report = review(CHAPTERS, p)
    assert verified(report, CHAPTERS)
    assert [line["status"] for line in report["threads"]] == ["uncertain", "stalled"]
    hint = plot_progress._thread_hint([report])
    assert "仅读者知情" not in hint and "仅在续接此线时" in hint


def test_claim_check_uses_direct_quote_and_does_not_export_unsupported_deductions():
    quote = "信封没有折痕，门下的缝根本塞不进去。"
    chapters = CHAPTERS[:2] + [(5, quote + "他猜肯定有人拿了钥匙。")]
    line = thread("信封的来路", "eliminated", [(5, "他猜肯定有人拿了钥匙。")])
    line["reason"] = "送信人肯定有钥匙"
    p = Reviewer()

    def respond(system, user, **kwargs):
        data = json.loads(user)
        if isinstance(data, list):
            return json.dumps({"threads": [line]})
        assert "肯定有钥匙" not in user
        return json.dumps([{"id": 0, "quote": quote}])

    p.chat = respond
    result = review(chapters, p)
    assert verified(result, chapters) and result["status"] == "advanced"
    assert result["evidence"][-1]["quote"] == quote
    assert "钥匙" not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize("previous_quote,expected", [
    ("家印锁进铁柜", "uncertain"), ("这是伪造的", "stalled"),
])
def test_recent_reader_change_reconciled_only_with_grounded_shared_evidence(db, previous_quote, expected):
    p = Reviewer()
    project = SimpleNamespace(id=1)
    rows = [row(i, i, text) for i, text in enumerate([
        "顾平在家中寻找家印。", "顾平出门寻找家印。",
        "顾平不知家印的下落。舅舅偷偷把家印锁进铁柜。", "顾平仍在街上寻找家印。",
    ], 1)]
    db.add_all(rows)
    db.commit()
    p.payload = {"threads": [thread("家印下落", "reader", [(3, rows[2].text)])]}
    quality = {}
    plot_progress.attach(db, project, p, rows[2].text, quality, "第3章", 3)
    rows[2].quality_json = json.dumps(quality)
    db.commit()
    p.payload = {"threads": [thread("寻找家印", "repeat", [
        (2, rows[1].text), (3, "顾平不知家印的下落。"), (4, rows[3].text)
    ], repeated=True)]}
    first = p.chat

    def respond(system, user, **kwargs):
        if isinstance(json.loads(user), list):
            return first(system, user, **kwargs)
        return json.dumps([{"id": 0, "previous": previous_quote, "current": "寻找家印"}])

    p.chat = respond
    quality = {}
    plot_progress.attach(db, project, p, rows[3].text, quality, "第4章", 4)
    report = quality["plot_progress"]
    assert verified(report, plot_progress._texts(rows[1:]))
    assert report["status"] == expected
    assert ("铁柜" in report["evidence"][1]["quote"]) == (expected == "uncertain")
    rows[3].quality_json = json.dumps(quality)
    db.commit()
    hint = plot_progress.next_hint(db, project, 5, 5)
    assert "仅读者知情" in hint
    assert ("仅在续接此线时" in hint) == (expected == "stalled")
