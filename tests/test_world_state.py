"""场记的双引文、写前原文与版本隔离。"""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai_detection import world_state as audit
from app.config import settings
from app.generation import world_state
from app.llm.provider import OpenAICompatibleChatProvider
from app.models import Generation, Project
from app.routers.assistant_generation import _segment_out
from app.routers.generation import list_generations


TEXTS = {1: "录音机装了四节五号电池。雪橇在棚子里。", 2: "她手中只有两根竹竿。她插下七八根竹竿。录音机里是两节一号电池。"}
LOCAL = dict(kind="quantity", subject="竹竿", before=3, after=4, reason="竹竿增加")
CROSS = dict(kind="spec", subject="电池", before=1, after=5, reason="型号改变")
FACT = dict(kind="spec", subject="模型自拟标签", source=1)


class Reviewer(OpenAICompatibleChatProvider):
    def __init__(self):
        self.calls = []
        self.data = {"local": [LOCAL], "cross": [CROSS], "facts": [
            FACT, dict(kind="location", subject="雪橇", source=2),
            dict(kind="quantity", subject="竹竿", source=4)]}
        self.keep = [1, 2]

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls.append(json.loads(user))
        if system == audit.SYSTEM:
            return json.dumps(self.data)
        if any(type(i) is not int for i in self.keep):
            return '{"checks": []}'
        return json.dumps({"checks": [dict(id=p["id"], basis="核对过渡", conflict=p["id"] in self.keep)
                                      for p in self.calls[-1]["pairs"]]})


@pytest.mark.parametrize("key,bad", [
    ("before", 5), ("before", 4), ("after", 99), ("after", 1),
    ("before", True), ("after", {"quote": "虚构原文"}), ("kind", "unknown"),
])
def test_bad_local_pair_never_becomes_evidence(key, bad):
    p = Reviewer()
    p.data["local"] = [{**LOCAL, key: bad}]
    p.keep = [1]
    report = audit.review(TEXTS, p)
    assert report["rejected"] == 1
    assert [c["subject"] for c in report["conflicts"]] == ["电池"]


def test_exact_sources_and_independent_confirmation():
    p = Reviewer()
    report = audit.review(TEXTS, p)
    assert len(p.calls) == 2
    assert [c["before"]["chapter"] for c in report["conflicts"]] == [2, 1]
    assert [f["source"]["chapter"] for f in report["facts"]] == [1, 1]
    assert audit.present(report, TEXTS) == report
    assert report["conflicts"][0]["after"]["start"] == TEXTS[2].index("她插下")
    report["conflicts"][0]["before"]["start"] += 1
    assert audit.present(report, TEXTS) == {"status": "stale"}
    p.keep = []
    assert not audit.review(TEXTS, p)["conflicts"]
    p.keep = ["1"]
    report = audit.review(TEXTS, p)
    assert not report["conflicts"] and report["rejected"] == 2


def test_real_source_location_wins_over_model_group():
    p = Reviewer()
    p.data = {"local": [CROSS], "cross": [LOCAL], "facts": []}
    checked = audit.review(TEXTS, p)
    assert [(c["before"]["chapter"], c["after"]["chapter"]) for c in checked["conflicts"]] == [(1, 2), (2, 2)]


def test_quantity_recall_uses_intervals_and_checks_for_resupply():
    p = Reviewer()
    p.data = {"local": [], "cross": [], "facts": []}
    p.keep = [1]
    result = audit.review({1: "她抽了两根竹竿。她插了七八根。"}, p)
    assert len(result["conflicts"]) == 1 and len(p.calls) == 2
    assert "至少用了7根" in result["conflicts"][0]["reason"]
    p.keep = []
    assert not audit.review({1: "他取出3枚硬币。朋友又给他三枚。他用掉了5枚。"}, p)["conflicts"]
    assert "又给他" in p.calls[-1]["pairs"][0]["between"]
    assert not audit.review({1: "她拿了七八根竹竿。她插下七根。"}, p)["conflicts"]
    assert len(p.calls) == 5


def test_bad_responses_and_no_candidates():
    p = Reviewer()
    assert audit.review({1: "字"*60001}, p)["status"] == "too_long"
    assert audit.review({1: "  "}, p)["status"] == "insufficient_history"
    assert not p.calls
    p.data = dict(local=[], cross=[], facts=[FACT])
    assert audit.review(TEXTS, p)["facts"][0]["source"]["quote"] == "录音机装了四节五号电池。"
    assert len(p.calls) == 1
    p.data = {}
    assert audit.review(TEXTS, p)["status"] == "invalid_evidence"
    p.chat = lambda *args, **kwargs: 1 / 0
    assert audit.review(TEXTS, p)["status"] == "unavailable"


def test_transition_is_visible_and_refutes_knowledge_conflict():
    p = Reviewer()
    texts = {1: "她还不知道藏书地点。", 2: "馆长打来电话说书在南楼。她立即把地址转告了司机。"}
    p.data = dict(local=[], cross=[dict(kind="knowledge", subject="藏书地点",
                                        before=1, after=3, reason="未交代如何得知")], facts=[])
    p.keep = []
    report = audit.review(texts, p)
    assert p.calls[1]["pairs"][0]["between"].strip() == "馆长打来电话说书在南楼。"
    assert not report["conflicts"]


@pytest.fixture
def db(tmp_path, monkeypatch):
    for setting in ("world_state_enabled", "continuity_guard_enabled", "continuity_guard_prompt_enabled"):
        monkeypatch.setattr(settings, setting, True)
    engine = create_engine(f"sqlite:///{tmp_path / 'world.sqlite'}")
    for model in (Project, Generation):
        model.__table__.create(engine)
    with Session(engine) as session:
        project = Project(id=1, title="雪地", target_length=40000, mode="quick", status="created")
        session.add(project)
        session.commit()
        yield session, project
    engine.dispose()


def row(n, text, pid=1):
    return Generation(project_id=pid, chapter_range=f"第{n}章", segment_no=n, text=text)


TURN = {1: "林柯卖了沈遥托付的遗物。", 2: "沈遥得知后撤销了林柯的代理权。"}
PAIR = dict(kind="relationship", subjects=["林柯", "沈遥"], before=1, after=2)


class TurnReviewer(Reviewer):
    def __init__(self):
        super().__init__()
        self.data = dict(local=[], cross=[], facts=[], links=[PAIR])
        self.check = dict(id=1, ok=True, proof="撤销了林柯的代理权")

    def chat(self, system, user, **kwargs):
        if system == audit.LINK_CHECK:
            self.calls.append(json.loads(user))
            return json.dumps({"checks": [self.check]})
        return super().chat(system, user, **kwargs)


def test_link_only_report_reaches_both_views_and_writer(db):
    session, project = db
    p = TurnReviewer()
    a, b = (row(n, t) for n, t in TURN.items())
    session.add_all([a, b])
    session.commit()
    q = {"repetition": {"verdict": "ok"}}
    world_state.attach(session, project, p, b.text, q, "第2章", 2)
    b.quality_json = json.dumps(q)
    session.commit()
    link = q["world_state"]["links"][0]
    assert len(p.calls) == 2 and p.calls[1][0]["context"] == list(TURN.values())
    assert link["before"]["quote"] == a.text and link["after"]["quote"] == b.text
    assert _segment_out(b)["quality"]["world_state"]["links"] == [link]
    assert list_generations(1, 1, session)[1]["quality"]["world_state"]["links"] == [link]
    hint = world_state.next_hint(session, project, 3, 3)
    assert "关系与承诺" in hint and a.text in hint and b.text in hint
    a.text = "林柯归还了遗物。"
    session.commit()
    assert not world_state.next_hint(session, project, 3, 3)
    assert _segment_out(b)["quality"]["world_state"] == {"status": "stale"}


@pytest.mark.parametrize("patch", [dict(subjects=["林柯"]), dict(subjects=["林柯", "林柯"]),
                                   dict(subjects=["林柯", "赵明"]), dict(before=True),
                                   dict(before=2, after=1), dict(before=2), dict(after=99)])
def test_invalid_link_never_sent_for_confirmation(patch):
    p = TurnReviewer()
    p.data["links"] = [dict(PAIR, **patch)]
    result = audit.review(TURN, p)
    assert result["rejected"] == 1 and not result.get("links") and len(p.calls) == 1


@pytest.mark.parametrize("patch", [dict(id=True), dict(ok=1), dict(ok=False), dict(proof="假造的证据")])
def test_bad_confirmation_cannot_erase_facts(patch):
    p = TurnReviewer()
    p.check.update(patch)
    p.data["facts"] = [FACT]
    result = audit.review(TURN, p)
    assert not result.get("links") and result["rejected"] == 1 and len(result["facts"]) == 1


def test_conflicting_or_tampered_link_is_not_reused():
    p = TurnReviewer()
    p.data["cross"] = [dict(kind="consequence", subject="委托", before=1, after=2, reason="测试冲突")]
    result = audit.review(TURN, p)
    assert result["conflicts"] and not result.get("links")
    result = audit.review(TURN, TurnReviewer())
    result["links"][0]["after"]["start"] += 1
    assert audit.present(result, TURN) == {"status": "stale"}


@pytest.mark.parametrize("effect,expected", [
    ("revoked", "已收回授权"), ("delegated", "已托付独立处置权"), ("随意编造", ""),
])
def test_relationship_direction_comes_only_from_verifier(effect, expected):
    p = TurnReviewer()
    p.data["links"] = [dict(PAIR, effect="delegated")]
    texts = TURN
    if effect == "delegated":
        texts = {1: "林柯追回库款。", 2: "沈遥让林柯独管库房。"}
        p.check["proof"] = "林柯独管库房"
    p.check["effect"] = effect
    result = audit.review(texts, p)
    assert audit.present(result, texts) == result
    hint = world_state.link_hint(result["links"])
    assert "effect" not in p.calls[1][0] and "随意编造" not in hint
    if expected:
        assert result["links"][0]["effect"] == effect and expected in hint
    else:
        assert "effect" not in result["links"][0]


@pytest.mark.parametrize("texts,kind", [
    ({1: "她把铜哨放进坑里。", 2: "她摸出铜哨，不对，铜哨昨天埋了，她摸出的是钥匙。"}, "location"),
    ({1: "第九章 第一天下午\n收音机是齐山第二天才拎来的。齐山把收音机搁在台上。"}, "time"),
])
def test_suspicious_actions_still_require_independent_review(texts, kind):
    p = Reviewer()
    p.data = dict(local=[], cross=[], facts=[])
    report = audit.review(texts, p)
    assert [c["kind"] for c in report["conflicts"]] == [kind]
    p.keep = []
    assert not audit.review(texts, p)["conflicts"]


def test_generated_rewrite_scope_and_stale_versions(db, monkeypatch):
    session, project = db
    p = Reviewer()
    first, second = row(1, TEXTS[1]), row(2, "旧稿")
    session.add_all([first, second, row(3, "未来"), row(1, "他书", 2)])
    session.commit()
    q = {"repetition": {"verdict": "ok"}}
    world_state.attach(session, project, p, TEXTS[2], q, "第2章", 2)
    assert len(p.calls) == 2 and not any(x in str(p.calls) for x in ("未来", "他书", "旧稿"))
    second.text, second.quality_json = TEXTS[2], json.dumps(q)
    session.commit()
    assert _segment_out(second)["quality"]["world_state"] == q["world_state"]
    assert list_generations(1, 1, session)[1]["quality"]["world_state"] == q["world_state"]
    hint = world_state.next_hint(session, project, 3, 3)
    assert "四节五号" in hint
    assert not any(x in hint for x in ("自拟标签", "雪橇", "型号改变", "七八根"))
    with monkeypatch.context() as patch:
        patch.setattr(settings, "continuity_guard_prompt_enabled", False)
        assert not world_state.next_hint(session, project, 3, 3)
    first.text += "其实是备用的。"
    session.commit()
    assert not world_state.next_hint(session, project, 3, 3)
    assert _segment_out(second)["quality"]["world_state"] == {"status": "stale"}
    assert list_generations(1, 1, session)[1]["quality"]["world_state"] == {"status": "stale"}


def test_first_chapter_duplicate_and_opt_out(db, monkeypatch):
    session, project = db
    p = Reviewer()
    p.data = dict(local=[], cross=[], facts=[FACT])
    q = {"repetition": {"verdict": "ok"}}
    for key in ("world_state_enabled", "continuity_guard_enabled"):
        with monkeypatch.context() as patch:
            patch.setattr(settings, key, False)
            world_state.attach(session, project, p, TEXTS[1], q, "第1章", 1)
    world_state.attach(session, project, p, TEXTS[1], q, "第1章", 1, fast_mode=True)
    world_state.attach(session, project, p, TEXTS[1], q, "第1–2章", 1)
    assert not p.calls
    world_state.attach(session, project, p, TEXTS[1], q, "第1章", 1)
    first = row(1, TEXTS[1])
    first.quality_json = json.dumps(q)
    session.add(first)
    session.commit()
    assert "四节五号" in world_state.next_hint(session, project, 2, 2)
    duplicate = row(1, TEXTS[1])
    duplicate.segment_no = 2
    session.add(duplicate)
    session.commit()
    assert _segment_out(first)["quality"]["world_state"] == {"status": "stale"}
    assert not world_state.next_hint(session, project, 2, 3)
    world_state.attach(session, project, p, TEXTS[2], q, "第2章", 3)
    assert q["world_state"]["status"] == "insufficient_history" and len(p.calls) == 1
