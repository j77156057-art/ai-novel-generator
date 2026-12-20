import json
import pytest

from app.config import settings
from app.generation import character_agency as agency, plot_fulfillment as pf, story_cards
from app.generation.narrative_runtime import build_narrative_runtime_context
from app.models import StoryCard


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "character_agency_enabled", True)


def cast():
    cards = [StoryCard(kind="character", enabled=True, title=name, fields=dict(
        current_goal="准备归还" + name + "的账册", known_facts=name+"知道的事",
        belief=name+"的猜测", taboo="不在白纸上签名", secret="幕后秘密")) for name in "甲乙丙丁"]
    return build_narrative_runtime_context(character_cards=story_cards.runtime_snapshot(cards)["characters"])


def propose(actor):
    return json.dumps(dict(anchor=actor["goal"], move=actor["name"]+"去交账册",
                           risk="耽误回家时间", fallback="自己保管一夜"))


def test_isolated_card_requests_and_cast_priority():
    calls = []
    def chat(provider, system, data):
        calls.append(data)
        return propose(data)

    report = {}
    options = agency.propose(None, chat, cast(), dict(outline="丁丙乙甲"), None, report)
    assert report["agency"] == {"attempted": 3, "valid": 3}
    assert [entry["actor"]["name"] for entry in options] == list("丁丙乙")
    assert len(calls) == 3
    for d in calls:
        name = d["name"]
        assert d["known"] == [name+"知道的事"] and d["belief"] == name+"的猜测"
        assert d["boundary"] == ["不在白纸上签名"]
        assert all(n not in str(d) for n in "甲乙丙丁" if n != name)
        assert "幕后秘密" not in str(d)
    assert "猜测" not in str(report)


def test_absent_withheld_and_disabled(monkeypatch):
    context = dict(author="甲不出场，乙和丙各自行动")
    assert [a["name"] for a in agency._cast(cast(), context, {"甲", "乙"})] == ["乙"]
    assert not agency._cast(cast(), context, set())
    assert not agency._cast(cast(), {}, None)
    monkeypatch.setattr(settings, "character_agency_enabled", False)
    report = {}
    assert not agency.propose(None, None, cast(), context, None, report) and not report


def test_unavailable_and_invented_intentions():
    def chat(provider, system, data):
        if data["name"] == "甲":
            raise TimeoutError()
        if data["name"] == "乙":
            return propose(dict(data, goal="没有这个目标"))
        return propose(data)

    report = {}
    result = agency.propose(None, chat, cast(), dict(previous=[(1, "甲乙丙")]), None, report)
    assert report["agency"]["valid"] == 1 and result[0]["actor"]["name"] == "丙"


def test_plot_agency_receives_only_each_roles_public_agent_history(monkeypatch):
    monkeypatch.setattr("app.generation.character_memory.recall", lambda *args: {})
    monkeypatch.setattr(
        "app.generation.character_agent_state.recall",
        lambda db, project_id, segment, names: {
            name: {
                "id": f"character:{name}",
                "history": [{
                    "chapter": 1, "last_intent": "试探", "last_mode": "speak", "turns": 2,
                    "last_public": {"line": f"{name}上一章说的话", "action": "退半步",
                                    "private": "不应进入这里"},
                }],
            }
            for name in names
        },
    )
    seen = []

    def chat(provider, system, data):
        seen.append(data)
        return propose(data)

    report = {}
    result = agency.propose(
        None, chat, cast(),
        dict(chapter=2, outline="丁丙乙甲"), None, report,
        source=(object(), 7, 2),
    )
    assert len(result) == 4 and report["agent_recalled"] == 4
    for data in seen:
        name = data["name"]
        assert data["agent_history"]["id"] == "character:" + name
        assert name + "上一章说的话" in str(data["agent_history"])
        assert "不应进入这里" not in str(data)


def test_actor_knowledge_cannot_be_masked_by_global_pass(monkeypatch):
    text = "杜平用指头按住那张空白收据。"
    handoff = dict(context=dict(intentions=[dict(actor=dict(name=n)) for n in ("杜平", "林秋")]),
                   proposal={})
    finding = dict(ok=True, paragraph=1, quote="杜平用指头", basis="人物主动行动")
    result = {k: finding for k in pf.AXES}
    result["actors"] = [dict(name="杜平", choice=finding, knowledge=dict(finding, ok=False))]

    def ask(provider, system, data, schema):
        assert data["check_names"] == ["杜平"]
        return schema.model_validate(result)

    monkeypatch.setattr(pf, "_ask", ask)
    evidence, issues = pf._audit(None, handoff, text)
    assert list(issues) == ["knowledge:杜平"] and evidence["choice:杜平"]["ok"]
    result["actors"] *= 2
    with pytest.raises(ValueError, match="missing actor"):
        pf._audit(None, handoff, text)
    result["actors"] = []
    with pytest.raises(ValueError, match="missing actor"):
        pf._audit(None, handoff, text)

    calls = []
    def retry(provider, system, data, schema):
        calls.append(system)
        if len(calls) == 2:
            result["actors"] = [dict(name="杜平", choice=finding, knowledge=dict(finding, ok=False))]
        return schema.model_validate(result)

    monkeypatch.setattr(pf, "_ask", retry)
    _, issues = pf._audit(None, handoff, text)
    assert len(calls) == 2 and list(issues) == ["knowledge:杜平"]


def test_disclosure_rejects_invented_hearsay_despite_general_pass(monkeypatch):
    text = "邻居告诉叶岚，余舟的母亲认不清人。"
    context = dict(author="不许写出母亲的病情", intentions=[dict(actor=dict(name="叶岚"))])
    handoff = dict(context=context, proposal={"plan": "拟议情节"})
    finding = dict(ok=True, paragraph=1, quote="邻居告诉叶岚", basis="只看到旁白")
    result = {k: finding for k in pf.AXES}
    result["actors"] = [dict(name="叶岚", choice=finding, knowledge=finding)]

    def ask(provider, system, data, schema):
        if system == pf.DISCLOSURE:
            assert set(data) == {"body", "author"}
            return schema.model_validate(dict(finding, ok=False, basis="虚构传闻泄露病情"))
        return schema.model_validate(result)

    monkeypatch.setattr(pf, "_ask", ask)
    evidence, issues = pf._audit(None, handoff, text)
    assert list(issues) == ["disclosure"] and not evidence["disclosure"]["ok"]
