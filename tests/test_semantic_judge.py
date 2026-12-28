"""Round 20 — evidence-grounded semantic contradiction judge (advisory prototype)."""
from __future__ import annotations

import json

from app.authoriality import semantic_judge as SJ


PRIOR_FACTS = [{
    "category": "testimony", "subject": "那晚去向", "value": "沈墨称那晚去了医院",
    "speaker": "沈墨", "chapter": 1, "evidence": "“那晚我去了医院。”",
}]
TEXT = "沈墨低头。\n“那晚我没去医院。”"


class _Provider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, system, user, **kwargs):
        self.calls.append((system, user, kwargs))
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _reply(candidates, verdict="contradiction") -> str:
    return json.dumps({"verdict": verdict, "candidates": candidates}, ensure_ascii=False)


def test_semantic_judge_verifies_verbatim_quotes_and_rejects_fabricated_quotes():
    good = [{
        "kind": "testimony_reversal_conflict",
        "current_quote": "“那晚我没去医院。”",
        "prior_quote": "“那晚我去了医院。”",
        "reason": "同一人物先称去了医院，本章明确否认。",
        "confidence": "high",
    }]
    provider = _Provider([_reply(good)])
    result = SJ.run_semantic_contradiction_judge(
        provider, text=TEXT, prior_facts=PRIOR_FACTS, chapter=5,
    )
    assert result["status"] == "reviewed" and result["verdict"] == "contradiction"
    assert len(result["verified_candidates"]) == 1
    assert result["verified_candidates"][0]["kind"] == "testimony_reversal_conflict"
    assert result["rejected_candidates"] == []
    payload = json.loads(provider.calls[0][1])
    assert payload["current_text"] == TEXT and payload["prior_facts"][0]["speaker"] == "沈墨"

    fabricated_current = [{**good[0], "current_quote": "“那晚我没去过医院。”"}]
    bad_current = SJ.run_semantic_contradiction_judge(
        _Provider([_reply(fabricated_current)]), text=TEXT, prior_facts=PRIOR_FACTS, chapter=5,
    )
    assert bad_current["verdict"] == "uncertain"
    assert bad_current["verified_candidates"] == []
    assert bad_current["rejected_candidates"][0]["reject_reason"] == "current_quote_not_found_verbatim"

    fabricated_prior = [{**good[0], "prior_quote": "“我根本没去医院。”"}]
    bad_prior = SJ.run_semantic_contradiction_judge(
        _Provider([_reply(fabricated_prior)]), text=TEXT, prior_facts=PRIOR_FACTS, chapter=5,
    )
    assert bad_prior["verdict"] == "uncertain"
    assert bad_prior["rejected_candidates"][0]["reject_reason"] == "prior_quote_not_found_verbatim"


def test_semantic_judge_same_chapter_quote_and_cross_chapter_prior_requirement():
    same_text = "显影液还没拆封，可他已经配好了药水。"
    same_candidate = [{
        "kind": "material_state_conflict",
        "current_quote": "显影液还没拆封，可他已经配好了药水",
        "prior_quote": "",
        "reason": "同段既称未拆封又称已经配好。",
        "confidence": "high",
    }]
    same = SJ.run_semantic_contradiction_judge(
        _Provider([_reply(same_candidate)]), text=same_text, chapter=3,
    )
    assert same["verdict"] == "contradiction"
    assert same["verified_candidates"][0]["prior_quote"] == ""

    cross_without_prior = [{
        "kind": "testimony_reversal_conflict",
        "current_quote": "“那晚我没去医院。”",
        "prior_quote": "",
        "reason": "否认前文。",
        "confidence": "high",
    }]
    missing = SJ.run_semantic_contradiction_judge(
        _Provider([_reply(cross_without_prior)]), text=TEXT, prior_facts=PRIOR_FACTS, chapter=5,
    )
    assert missing["verdict"] == "uncertain"
    assert (
        missing["rejected_candidates"][0]["reject_reason"]
        == "cross_chapter_candidate_missing_prior_quote"
    )


def test_semantic_judge_fail_closed_on_invalid_json_provider_error_and_missing_candidates():
    invalid = SJ.run_semantic_contradiction_judge(
        _Provider(["not json", "still not json"]), text=TEXT, prior_facts=PRIOR_FACTS, attempts=2,
    )
    assert invalid["status"] == "invalid_json" and invalid["verdict"] == "uncertain"
    assert invalid["attempts"] == 2 and invalid["verified_candidates"] == []

    unavailable = SJ.run_semantic_contradiction_judge(
        _Provider([RuntimeError("network down")]), text=TEXT, prior_facts=PRIOR_FACTS,
    )
    assert unavailable["status"] == "unavailable" and unavailable["verdict"] == "uncertain"
    assert "network down" in unavailable["error"]

    no_candidates = SJ.run_semantic_contradiction_judge(
        _Provider([_reply([], verdict="contradiction")]), text=TEXT, prior_facts=PRIOR_FACTS,
    )
    assert no_candidates["status"] == "reviewed" and no_candidates["verdict"] == "uncertain"
    assert no_candidates["rejected_candidates"][0]["reject_reason"] == "contradiction_without_candidates"

    clean = SJ.run_semantic_contradiction_judge(
        _Provider(['```json\n{"verdict":"no_contradiction","candidates":[]}\n```']),
        text=TEXT, prior_facts=PRIOR_FACTS,
    )
    assert clean["status"] == "reviewed" and clean["verdict"] == "no_contradiction"
    assert clean["verified_candidates"] == []


def test_semantic_judge_adjudication_second_pass_accept_reject_and_fail_closed():
    candidate = [{
        "kind": "testimony_reversal_conflict",
        "current_quote": "“那晚我没去医院。”",
        "prior_quote": "“那晚我去了医院。”",
        "reason": "否认前文。",
        "confidence": "high",
    }]
    accepted = SJ.run_semantic_contradiction_judge(
        _Provider([
            _reply(candidate),
            json.dumps({"decisions": [{"index": 0, "accept": True, "reason": "确认是显性口供反转"}]}, ensure_ascii=False),
        ]),
        text=TEXT, prior_facts=PRIOR_FACTS, chapter=5, adjudicate=True,
    )
    assert accepted["status"] == "reviewed" and accepted["verdict"] == "contradiction"
    assert accepted["adjudicated"] is True
    assert len(accepted["verified_candidates"]) == 1
    assert "确认是显性口供" in accepted["verified_candidates"][0]["adjudication_reason"]
    assert len(accepted["pre_adjudication_candidates"]) == 1

    rejected = SJ.run_semantic_contradiction_judge(
        _Provider([
            _reply(candidate),
            json.dumps({"decisions": [{"index": 0, "accept": False, "reason": "属于承认改口"}]}, ensure_ascii=False),
        ]),
        text=TEXT, prior_facts=PRIOR_FACTS, chapter=5, adjudicate=True,
    )
    assert rejected["status"] == "reviewed" and rejected["verdict"] == "uncertain"
    assert rejected["verified_candidates"] == []
    assert any(c.get("reject_reason") == "adjudication_rejected" for c in rejected["rejected_candidates"])

    bad_adjudication = SJ.run_semantic_contradiction_judge(
        _Provider([_reply(candidate), "not json"]),
        text=TEXT, prior_facts=PRIOR_FACTS, chapter=5, adjudicate=True,
    )
    assert bad_adjudication["status"] == "invalid_json" and bad_adjudication["verdict"] == "uncertain"
    assert bad_adjudication["verified_candidates"] == []
    assert len(bad_adjudication["pre_adjudication_candidates"]) == 1

    short_prior = [{
        "kind": "object_handoff_conflict", "current_quote": "“那晚我没去医院。”",
        "prior_quote": "沈墨", "reason": "x", "confidence": "high",
    }]
    short = SJ.run_semantic_contradiction_judge(
        _Provider([_reply(short_prior)]), text=TEXT, prior_facts=PRIOR_FACTS, chapter=5,
    )
    assert short["verdict"] == "uncertain"
    assert short["rejected_candidates"][0]["reject_reason"] == "prior_quote_too_short_for_cross_chapter"
