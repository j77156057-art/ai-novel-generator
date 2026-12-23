import copy
import json
from unittest.mock import Mock

import pytest

from app.agents import story_fact_registry as registry


def story():
    return {
        "volumes": [{"end": 30}],
        "characters": [{"name": "阿汐", "debut": 1}, {"name": "老钟师", "debut": 11}],
        "threads": [
            {"plant": 1, "clue": "阿汐记下了反复出现的错拍", "question": "错拍因何响起",
             "echo": 11, "escalation": "邻岛账本上也抄有这段钟响",
             "echo_points": [{"chapter": 11, "escalation": "邻岛账本上也抄有这段钟响",
                              "reader_knows": "港口同时响了两遍同样的钟声"},
                             {"chapter": 25, "escalation": "阿汐把旧账和钟声的时点连起来",
                              "reader_knows": "错拍是为了给夜船指路"}],
             "resolve": 28, "answer": "上一代钟师用错拍为夜船指路"},
            {"plant": 4, "clue": "船长只在夜钟响过后才换航道", "question": "夜船靠什么辨路",
             "echo": 14, "escalation": "老钟师听到了夜钟第二遍",
             "resolve": 29, "answer": "夜船按错拍校准航向"},
        ],
    }


def fact():
    return {
        "statement": "错拍是为了给夜船指路",
        "thread_pair": [1, 2],
        "first_cite": "T1-C1-clue",
        "second_cite": "T2-C14-escalation",
        "extra_cites": ["T1-C11-escalation", "T1-C25-reader_knows", "T1-C28-answer", "T2-C29-answer"],
        "milestones": [
            {"cite": "T1-C1-clue", "kind": "hint", "note": "先把反复出现的错拍当成故障"},
            {"cite": "T2-C14-escalation", "kind": "character", "character": "老钟师", "note": "老钟师猜到钟声的用途"},
            {"cite": "T1-C25-reader_knows", "kind": "reader", "note": "钟声和夜船的行动因果第一次向读者说明"},
            {"cite": "T1-C28-answer", "kind": "public", "note": "钟房公开通知各岛承认错拍的用途"},
            {"cite": "T2-C29-answer", "kind": "consequence", "note": "船工决定恢复旧航道"},
        ],
    }


def provider_for(*facts):
    return Mock(chat=Mock(return_value=json.dumps({"facts": facts}, ensure_ascii=False)))


def test_zero_or_one_thread_never_sends_a_model_request():
    provider = Mock()
    assert registry.build(provider, {}) == []
    assert registry.build(provider, {"threads": [{}]}) == []
    provider.chat.assert_not_called()


def test_ids_and_sorting_survive_anchor_and_thread_reordering():
    source = fact()
    before = registry.build(provider_for(source), story())
    reverse = story()
    reverse["threads"].reverse()
    reversed_fact = copy.deepcopy(source)
    def swap(cite):
        return ("T2" if cite.startswith("T1") else "T1") + cite[2:]

    reversed_fact["first_cite"] = swap(source["first_cite"])
    reversed_fact["second_cite"] = swap(source["second_cite"])
    reversed_fact["thread_pair"] = [2, 1]
    reversed_fact["extra_cites"] = [swap(cite) for cite in reversed(source["extra_cites"])]
    reversed_fact["milestones"].reverse()
    for moment in reversed_fact["milestones"]:
        moment["cite"] = swap(moment["cite"])
    after = registry.build(provider_for(reversed_fact), reverse)

    assert before[0]["id"] == after[0]["id"]
    assert after[0]["id"].startswith("fact_")
    assert [anchor["chapter"] for anchor in after[0]["anchors"]] == [1, 11, 14, 25, 28, 29]
    assert [item["chapter"] for item in after[0]["milestones"]] == [1, 14, 25, 28, 29]


def test_unknown_citation_retries_then_populates_verbatim_anchors():
    bad = fact()
    bad["first_cite"] = "本轮并没有出现的证据"
    provider = Mock()
    provider.chat.side_effect = [
        json.dumps({"facts": [bad]}, ensure_ascii=False),
        json.dumps({"facts": [fact()]}, ensure_ascii=False),
    ]
    result = registry.build(provider, story())
    assert result[0]["statement"] == fact()["statement"]
    assert result[0]["anchors"][0] == {
        "thread": 1, "chapter": 1, "stage": "plant", "quote": story()["threads"][0]["clue"],
    }
    assert provider.chat.call_count == 2
    assert "不存在的证据编号" in provider.chat.call_args.args[1]
    assert bad["first_cite"] not in provider.chat.call_args.args[1]


def missing_second_thread(data):
    data["second_cite"] = "T1-C11-escalation"
    data["thread_pair"] = [1, 1]
    data["extra_cites"] = ["T1-C11-escalation", "T1-C25-reader_knows", "T1-C28-answer"]
    for moment in data["milestones"]:
        moment["cite"] = "T1-C1-clue"


def wrong_stage(data):
    data["first_cite"] = "T1-C1-answer"


def pre_debut(data):
    data["milestones"][1]["cite"] = "T1-C1-clue"


def ungrounded_reader(data):
    data["milestones"][2]["cite"] = "T1-C11-escalation"


def unanchored_milestone(data):
    data["milestones"][1]["cite"] = "T1-C15-escalation"


def bad_public_character(data):
    data["milestones"][3]["character"] = "阿汐"


def repeated_reader(data):
    data["milestones"].append({"cite": "T1-C28-answer", "kind": "reader", "note": "重复阅读节点"})


@pytest.mark.parametrize(("changes", "error"), [
    (missing_second_thread, "thread_pair 必须包含两个不同的伏笔"),
    (wrong_stage, "不存在的证据编号"),
    (pre_debut, "尚未登场"),
    (ungrounded_reader, "reader_knows"),
    (unanchored_milestone, "里程碑的证据编号不存在"),
    (bad_public_character, "只有 character"),
])
def test_invalid_registry_has_actionable_failure_without_model_text(monkeypatch, changes, error):
    monkeypatch.setattr("time.sleep", lambda _: None)
    draft = fact()
    changes(draft)
    provider = provider_for(draft)
    with pytest.raises(registry.RegistryError, match=error) as exc:
        registry.build(provider, story())
    assert fact()["statement"] not in str(exc.value)
    assert provider.chat.call_count == 3


def test_does_not_project_future_quotes_answers_or_cast():
    facts = registry.build(provider_for(fact()), story())
    before = registry.project(facts, 11, 24)
    assert before[0]["statement"] == ""
    assert before[0]["threads"] == [1, 2]
    assert {item["chapter"] for item in before[0]["anchors"]} == {11, 14}
    assert before[0]["milestones"] == [{"chapter": 1, "kind": "hint"}, {"chapter": 14, "kind": "character"}]
    mixed_window = registry.project(facts, 20, 27)
    assert mixed_window[0]["statement"] == ""
    assert {"chapter": 25, "kind": "reader"} in mixed_window[0]["milestones"]
    assert "老钟师" not in str(mixed_window)
    assert "quote" not in str(mixed_window) and "note" not in str(mixed_window)

    revealed = registry.project(facts, 25, 28)
    assert revealed[0]["statement"] == facts[0]["statement"]
    assert {"chapter": 14, "kind": "character", "character": "老钟师"} in revealed[0]["milestones"]
    later = registry.project(facts, 30, 30)
    assert later[0]["statement"] == facts[0]["statement"]

    full = registry.project(facts, 2, 2, include_future=True)
    assert full == facts
    assert full[0]["anchors"][-1]["quote"] == "夜船按错拍校准航向"
    full[0]["anchors"].clear()
    assert facts[0]["anchors"]


def test_public_before_viewpoint_does_not_permit_writing_statement():
    draft = fact()
    draft["milestones"][3]["cite"] = "T1-C11-escalation"
    facts = registry.build(provider_for(draft), story())
    shown = registry.project(facts, 12, 16)
    assert shown[0]["statement"] == ""
    assert {"chapter": 11, "kind": "public"} in shown[0]["milestones"]


def test_authorized_and_character_private_facts_persist_after_last_anchor():
    facts = registry.build(provider_for(fact()), story())
    revealed_later = registry.project(facts, 30, 30)
    assert revealed_later[0]["statement"] == facts[0]["statement"]

    private = copy.deepcopy(facts)
    private[0]["milestones"] = [item for item in private[0]["milestones"] if item["kind"] != "reader"]
    assert registry.project(private, 30, 30, characters={"老钟师"}) == []
    evidence = next(anchor for anchor in private[0]["anchors"] if anchor["chapter"] == 14)
    evidence["quote"] = "老钟师知道错拍是为了给夜船指路"
    known_character = registry.project(private, 30, 30, characters={"老钟师"})
    assert known_character[0]["statement"] == ""
    assert known_character[0]["private_knowledge"][0]["character"] == "老钟师"
    assert known_character[0]["private_knowledge"][0]["statement"] == facts[0]["statement"]
    assert "老钟师" not in str(registry.project(private, 30, 30, characters={"阿汐"}))


def test_partial_echo_stays_audit_only_even_if_model_calls_it_revealed():
    draft = fact()
    draft["statement"] = "阿汐的父亲安排用错拍给夜船指路"
    facts = registry.build(provider_for(draft), story())
    assert registry.project(facts, 25, 27)[0]["statement"] == ""
    assert registry.project(facts, 25, 27, include_future=True)[0]["statement"] == draft["statement"]


def test_milestone_cite_adds_one_anchor_and_keeps_exact_reader_quote():
    draft = fact()
    draft["extra_cites"] = ["T1-C25-escalation"]
    built = registry.build(provider_for(draft), story())[0]
    points = [anchor for anchor in built["anchors"] if anchor["chapter"] == 25]
    assert points == [{"thread": 1, "chapter": 25, "stage": "echo", "quote": "错拍是为了给夜船指路"}]
    assert [anchor["chapter"] for anchor in built["anchors"]] == [1, 14, 25, 28, 29]


def test_redundant_reader_milestones_are_deduplicated():
    draft = fact()
    repeated_reader(draft)
    built = registry.build(provider_for(draft), story())[0]
    assert sum(item["kind"] == "reader" for item in built["milestones"]) == 1
