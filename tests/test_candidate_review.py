"""候选模型审稿必须对齐稿号、情节点与原文。"""
import json

import pytest

from app.generation.candidate import Candidate
from app.generation.candidate_review import adjudicate
from app.llm.provider import OpenAICompatibleChatProvider


class Editor(OpenAICompatibleChatProvider):
    def __init__(self, response):
        self.response = response
        self.calls = 0

    def variant(self, **kwargs):
        return self

    def chat(self, system, user, **kwargs):
        self.calls += 1
        assert "private" not in user
        if self.response is None:
            raise TimeoutError
        return json.dumps(self.response, ensure_ascii=False)


def review(editor, *, finish="stop", status="pass", score=0.03):
    drafts = [
        Candidate("她回到渡口。", source_index=1),
        Candidate("她登上渡船。", source_index=2, score=score),
    ]
    for item in drafts:
        item.form["semantic"] = {
            "structure_status": "checked",
            "runtime_status": "pass" if item.source_index == 1 else status,
        }
    ctx = {"narrative_runtime": {"characters": [{"name": "白舟", "private": "private"}]}}
    selected, report = adjudicate(
        editor, drafts, ["白舟登上了渡船"], 1, ctx, ["stop", finish],
    )
    return selected.source_index, report


def row(key, quote):
    return {"id": key, "quotes": [quote], "conflict": None}


def test_review_changes_winner_only_with_matching_evidence():
    editor = Editor([row(2, "登上渡船"), row(1, None)])
    source, report = review(editor)
    assert source == 2 and report["changed"]
    assert report["reviews"][0]["covered"] == 1
    assert editor.calls == 1
    tied = Editor([row(2, "登上渡船"), row(1, "回到渡口")])
    assert review(tied)[0] == 1
    assert review(Editor([row(1, None), row(2, None)]))[1]["status"] == "inconclusive"


@pytest.mark.parametrize("response", [
    [row(1, None)], [row(1, None), row(1, None)],
    [row(1, None), row(2, "回到渡口")],
    [row(1, None), row(2, "她登上了渡船")],
    [row(1, None), dict(row(2, None), quotes=[])],
    [row(True, None), row(2, None)],
])
def test_bad_evidence_cannot_rerank(response):
    assert review(Editor(response)) == (1, {"status": "invalid_evidence"})


def test_unavailable_review_keeps_original_order():
    assert review(Editor(None)) == (1, {"status": "unavailable"})


@pytest.mark.parametrize("kwargs", [{"finish": "length"}, {"status": "repair"}, {"score": 0.09}])
def test_no_call_when_only_one_eligible_draft(kwargs):
    editor = Editor(None)
    assert review(editor, **kwargs) == (1, {"status": "no_contest"})
    assert editor.calls == 0



def test_indexed_review_resolves_to_exact_draft_text_and_rejects_bad_ids():
    selected, report = review(Editor([row(1, None), row(2, 1)]))
    assert selected == 2
    assert report["reviews"][1]["quotes"] == ["她登上渡船。"]
    for bad in [True, 0, -1, 2, "1"]:
        assert review(Editor([row(1, None), row(2, bad)])) == (1, {"status": "invalid_evidence"})
