import json
from types import SimpleNamespace

import pytest

from app.generation import literary_editor as editor
from app.generation.candidate import Candidate
from app.generation.repetition import parse_quality


class Channel(editor.OpenAICompatibleChatProvider):
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.calls = []

    def variant(self, **kwargs):
        return self

    def chat(self, system, payload, **kwargs):
        self.calls.append((system, json.loads(payload)))
        answer = next(self.answers)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer, ensure_ascii=False)


MOVE = dict(axis="信息", beat=2, move="让读者先看见空手，再看到票。")
TEXT = "灯已经熄了。\n\n她把票留在窗台上。"
READ = dict(axis="细节", verdict="保留", quotes=["票留在窗台上"], effect="票的位置使她的选择可以被看见。", edit=None)
EDIT = dict(axis="留白", verdict="调整", quotes=["灯已经熄了"], effect="这句话过早提示她已经离开。", edit="把光线变化留到动作之后。")


def prepare(channel, trace, **kwargs):
    return editor.prepare(channel, trace, scene="她把票递过去；她最终放下了票。", goal="保留结局",
                          cast="", meta={}, profile=None, fast_mode=kwargs.get("fast", False))


def test_planning_grounded_and_review_blind_to_moves():
    channel = Channel([MOVE], [READ, EDIT])
    trace, quality = {}, {}
    block = prepare(channel, trace)
    assert MOVE["move"] in block and "她最终放下了票" in block
    assert "留白" in editor.revision_notes(channel, trace, TEXT)
    editor.attach(channel, trace, quality, TEXT)
    assert len(channel.calls) == 2
    assert set(channel.calls[1][1]) == {"scene", "goal", "reference", "text"}
    stored = parse_quality(json.dumps(dict(quality, repetition={"verdict": "ok"})))["literary_review"]
    public = editor.public_report(stored, TEXT)
    assert "moves" not in public and "draft" not in public
    assert public["status"] == "checked"
    assert public["readings"][0]["paragraphs"] == [2]
    assert editor.public_report(stored, TEXT + "。") == {"status": "stale"}


def test_new_version_must_have_new_evidence():
    channel = Channel([], [READ], [READ])
    trace, quality = {}, {}
    prepare(channel, trace)
    editor.revision_notes(channel, trace, TEXT)
    editor.attach(channel, trace, quality, "她把票摊在手心。")
    result = quality["literary_review"]
    assert result["draft"]["status"] == "checked"
    assert result["final"]["status"] == "invalid_evidence" and not result["final"]["readings"]
    assert len(channel.calls) == 3


@pytest.mark.parametrize("bad", [
    dict(READ, quotes=["根本不存在的句子"]),
    dict(READ, quotes=["票留在窗台上", "灯已经熄了"]),
    dict(READ, verdict="调整"),
    dict(READ, axis="综合评分"),
    dict(READ, quotes=["灯已经熄了。\n\n她把票"]),
    dict(READ, quotes=[]),
])
def test_invalid_readings_never_reach_revision(bad):
    channel = Channel([MOVE], [bad, EDIT])
    trace = {}
    prepare(channel, trace)
    notes = editor.revision_notes(channel, trace, TEXT)
    report = trace["_literary"]["draft"]
    assert report["status"] == "partial" and report["rejected"] == 1
    assert EDIT["effect"] in notes and READ["effect"] not in notes


def test_repeated_quote_is_ambiguous():
    channel = Channel([], [READ])
    trace = {}
    prepare(channel, trace)
    assert not editor.revision_notes(channel, trace, TEXT * 2)


@pytest.mark.parametrize("answer", [[dict(MOVE, beat=0)], [dict(MOVE, beat=True)],
                                    [dict(MOVE, beat=3)], [MOVE, MOVE], {"axis": "细节"}])
def test_no_unverified_anchor(answer):
    channel = Channel(answer)
    trace = {}
    assert not prepare(channel, trace)
    assert trace["_literary"]["planning"] == "invalid"


def test_fast_disabled_and_local_paths_do_not_add_requests(monkeypatch):
    channel = Channel()
    trace = {}
    assert not prepare(channel, trace, fast=True)
    assert not prepare(object(), trace)
    monkeypatch.setattr(editor.settings, "literary_editor_enabled", False)
    assert not prepare(channel, trace)
    assert not trace and not channel.calls


def test_failed_model_calls_are_visible_and_non_blocking():
    trace, quality = {}, {}
    channel = Channel(TimeoutError(), TimeoutError())
    assert not prepare(channel, trace)
    editor.attach(channel, trace, quality, TEXT)
    result = quality["literary_review"]
    assert result["planning"] == result["final"]["status"] == "unavailable"


def test_reference_strips_story_material_and_distinguishes_missing_sample():
    profile = {"rules": {"潜台词模式": [{"rule": "转移话题（证据：人物私下沉默）"}]}}
    meta = {"chapter_limits": {editor.DIALOGUE: {"policy": {
        "scene": "争执", "samples": 10, "source": "scene", "limits": {"rhythm": 4, "similes": 3},
    }}}}
    result = editor._reference(meta, profile)
    assert result["chapters"] == 10 and result["提炼规则常见词"] == {"潜台词模式": ["转移话题"]}
    assert "人物私下" not in str(result)
    assert editor._reference({}, None) == {"scene": "general"}


def test_learned_preferences_require_two_version_bound_same_direction_decisions():
    body = "她把票留在窗台上。"
    version = editor.text_version(body)
    quality = {"literary_review": {"final": {"sha256": version, "status": "checked",
        "readings": [{"axis": "细节", "verdict": "保留"}]}}}
    generation = SimpleNamespace(id=8, text=body, quality_json=json.dumps(quality))
    rows = [SimpleNamespace(payload={"generation_id": 8, "text_version": version,
        "feedback": "accepted"}) for _ in range(2)]
    class FakeDB:
        def scalars(self, _query):
            return SimpleNamespace(all=lambda: rows)
        def get(self, _kind, _id):
            return generation
    block, meta = editor.learned_preference_block(FakeDB(), 1)
    assert "细节" in block and meta["sample_count"] == 2
    assert meta["signals"] == [{"axis": "细节", "direction": "keep", "count": 2,
                                 "guidance": editor.AXIS_GUIDANCE["细节"]}]


def test_learned_preferences_ignore_stale_or_mixed_feedback():
    body = "她把票留在窗台上。"
    version = editor.text_version(body)
    quality = {"literary_review": {"final": {"sha256": version, "status": "checked",
        "readings": [{"axis": "细节", "verdict": "保留"}]}}}
    generation = SimpleNamespace(id=8, text=body, quality_json=json.dumps(quality))
    rows = [SimpleNamespace(payload={"generation_id": 8, "text_version": version,
        "feedback": "accepted"}), SimpleNamespace(payload={"generation_id": 8,
        "text_version": "0" * 64, "feedback": "accepted"})]
    class FakeDB:
        def scalars(self, _query): return SimpleNamespace(all=lambda: rows)
        def get(self, _kind, _id): return generation
    block, meta = editor.learned_preference_block(FakeDB(), 1)
    assert block == "" and meta["sample_count"] == 1 and meta["signals"] == []


def comparison_row(key, score, quote):
    return {"id": key, "scores": {axis: score for axis in editor.COMPARE_AXES},
            "quotes": [quote], "reason": "人物选择和细节都落在行动上。"}


def test_compare_candidates_uses_verified_preference_and_keeps_small_ties():
    candidates = [Candidate("甲保留细节。", source_index=1),
                  Candidate("乙解释细节。", source_index=2)]
    channel = Channel([comparison_row(1, 3, "甲保留细节。"),
                       comparison_row(2, 1, "乙解释细节。")])
    winner, report = editor.compare_candidates(
        channel, candidates, scene="她放下旧照片。", goal="保持留白。",
        learned_meta={"signals": [{"axis": "留白", "direction": "keep"}]},
        preferred_source=2,
    )
    assert winner.source_index == 1 and report["changed"] is True
    assert report["preference_axes"] == ["留白"]

    tied = Channel([comparison_row(1, 2, "甲保留细节。"),
                    comparison_row(2, 2, "乙解释细节。")])
    winner, report = editor.compare_candidates(
        tied, candidates, scene="她放下旧照片。", goal="", preferred_source=2)
    assert winner.source_index == 2 and report["changed"] is False


def test_compare_candidates_neutralizes_character_axes_without_dialogue():
    candidates = [Candidate("她把门关上。", source_index=1),
                  Candidate("她望着窗外。", source_index=2)]
    rows = [comparison_row(1, 3, "她把门关上。"), comparison_row(2, 1, "她望着窗外。")]
    winner, report = editor.compare_candidates(
        Channel(rows), candidates, scene="她一个人回到房间。", goal="",
    )
    assert winner.source_index == 1
    assert all(row["axes"]["人物声音"] == 2 and row["axes"]["人物互动"] == 2
               for row in report["scores"])


@pytest.mark.parametrize("excerpts,count", [
    (["经理把伞撑开。"], 0),
    (["回家再说。", "回家再说"], 1),
    (["回家再说。", "外面有人。"], 1),
    (["回家再说。", "您也怕雨？"], 2),
])
def test_dialogue_axes_require_distinct_locatable_excerpts(excerpts, count):
    body = "经理把伞撑开。\n“回家再说。”许北顿了顿，“外面有人。”\n“您也怕雨？”"
    sample = dict(comparison_row(1, 3, excerpts[0]), quotes=excerpts)
    result, = editor._parse_comparison([sample], [Candidate(body, source_index=1)])
    assert result["dialogue_evidence"] == count
    assert result["scores"]["人物声音"] == (3 if count else 2)
    assert result["scores"]["人物互动"] == (3 if count > 1 else 2)
    assert result["scores"]["潜台词"] == 3


@pytest.mark.parametrize("text,expected", [
    ("许北对阿芸说：“回家再说。”\n许北又说：“下雨了呀。”", 1),
    ("许北说：“回家再说。”阿芸问：“下雨了呀。”", 2),
    ("“回家再说。”许北说。\n“下雨了呀。”阿芸说。", 2),
    ("“回家再说。”许北说，“下雨了呀。”", 1),
])
def test_spoken_evidence_uses_known_speakers_even_when_paragraphing_changes(text, expected):
    sample = dict(comparison_row(1, 3, "回家再说。"), quotes=["回家再说。", "下雨了呀。"])
    result, = editor._parse_comparison([sample], [Candidate(text, source_index=1)],
                                        speaker_names=["许北", "阿芸"])
    assert result["dialogue_evidence"] == expected
    assert result["scores"]["人物声音"] == 3
    assert result["scores"]["人物互动"] == (2 if expected == 1 else 3)


def test_literary_judge_gets_blind_numbers_and_only_public_voice_information():
    first = Candidate("阿芸说：“别关门啊。”\n“哟，您还来？”", source_index=5)
    second = Candidate("阿芸说：“门要关了。”\n“那就关吧。”", source_index=7)
    cards = [dict(name="阿芸", voice={"style": "怕事时嘴硬", "private": "底牌"},
                  known_facts=["内部消息"], forbidden_knowledge=["未知信息"], sample_lines=["您还惦记呢？"]),
             dict(name="阿莫", personality="尚未出场")]
    class Blind(Channel):
        def chat(self, system, payload, **kwargs):
            data = json.loads(payload)
            self.calls.append(data)
            assert [d["id"] for d in data["drafts"]] == [1, 2]
            assert data["voices"] == [dict(name="阿芸", voice={"style": "怕事时嘴硬"}, sample_lines=["您还惦记呢？"])]
            return json.dumps([comparison_row(d["id"], 3 if d["text"] == first.text else 1,
                                               d["text"].splitlines()[0]) for d in data["drafts"]])
    channel = Blind()
    for pool in ([first, second], [second, first]):
        winner, report = editor.compare_blind(
            channel, pool, scene="阿芸要回钥匙", goal="", preferred_source=7, learned_meta={}, characters=cards)
        assert winner is first and report["blind"] and report["selected_source_index"] == 5
        assert [item["source_index"] for item in report["scores"]] == [5, 7]
        assert "怕事时嘴硬" not in str(report)
    assert channel.calls[0] == channel.calls[1]


@pytest.mark.parametrize("answer", [
    [comparison_row(1, 3, "甲保留细节。")],
    [dict(comparison_row(1, 3, "甲保留细节。"), id=1),
     comparison_row(2, 1, "不存在")],
    [dict(comparison_row(1, 3, "甲保留细节。"), scores={"留白": 9})],
])
def test_compare_candidates_rejects_incomplete_or_unverifiable_evidence(answer):
    candidates = [Candidate("甲保留细节。", source_index=1),
                  Candidate("乙解释细节。", source_index=2)]
    channel = Channel([answer])
    winner, report = editor.compare_candidates(
        channel, candidates, scene="她放下旧照片。", goal="")
    assert winner.source_index == 1 and report["status"] == "invalid_evidence"

@pytest.mark.parametrize("provider,status", [(None, "unsupported"), (Channel([]), "invalid_evidence"),
                                             (Channel(RuntimeError()), "unavailable")])
def test_comparison_failure_keeps_structural_winner(provider, status):
    items = [Candidate("第一稿。", source_index=1), Candidate("复审稿。", source_index=2)]
    winner, report = editor.compare_candidates(provider, items, scene="重逢", goal="", preferred_source=2)
    assert winner is items[1] and report["status"] == status


def test_literary_pool_cannot_revive_conflicting_incomplete_or_cut_drafts():
    from app.generation.candidate_review import literary_pool
    items = [Candidate("测试正文", source_index=i, form={"semantic": {
        "runtime_status": "pass", "structure_status": "checked"}}) for i in range(1, 8)]
    items[4].reject = "篇幅不足"
    items[5].form["semantic"]["runtime_status"] = "repair"
    review = {"status": "checked", "reviews": [
        {"source_index": i, "covered": 2, "conflict": "冲突" if i == 3 else None,
         "quotes": ["第一处", None, "第三处"] if i == 1 else ["第一处", "第二处", None]}
        for i in range(1, 8)]}
    pool = literary_pool(items, ["stop"] * 6 + ["length"], items[1], review)
    assert [x.source_index for x in pool] == [2, 4]
    assert not literary_pool(items, ["stop"] * 7, items[2], review)
    assert not literary_pool(items, ["stop"] * 7, items[1], {"status": "inconclusive"})


def causal_rows(clear=True):
    return [{"id": "A", "clear": clear, "quote": "她退了票。", "reason": "动作清楚"},
            {"id": "B", "clear": True, "quote": "她留下票。", "reason": "动作清楚"}]


def test_switch_requires_two_blind_causal_checks_and_correct_id_mapping():
    base, proposed = Candidate("她留下票。", source_index=1), Candidate("她退了票。", source_index=2)
    rows = causal_rows()
    reversed_rows = [dict(rows[0], id="B"), dict(rows[1], id="A")]
    for clear in [True, False]:
        channel = Channel(rows, [dict(reversed_rows[0], clear=clear), reversed_rows[1]])
        winner, report = editor.confirm_selection(channel, base, proposed,
            {"changed": True, "selected_source_index": 2}, "她去车站处理船票。")
        assert winner is (proposed if clear else base)
        assert report["changed"] is clear and report["selected_source_index"] == winner.source_index
        assert report["confirmation"] == ("confirmed" if clear else "causal_risk")
        assert channel.calls[0][1]["drafts"]["A"] == channel.calls[1][1]["drafts"]["B"] == proposed.text
        assert set(channel.calls[0][1]) == {"drafts", "scene"}


@pytest.mark.parametrize("response", [[], RuntimeError(), [causal_rows()[0]] * 2,
    [dict(causal_rows()[0], quote="她留下票。"), causal_rows()[1]]])
def test_switch_keeps_baseline_on_unreliable_causal_evidence(response):
    base, proposed = Candidate("她留下票。", source_index=1), Candidate("她退了票。", source_index=2)
    channel = Channel(response)
    assert editor.confirm_selection(channel, base, base, {"changed": False}, "退票")[0] is base
    assert not channel.calls
    winner, report = editor.confirm_selection(channel, base, proposed, {"changed": True}, "退票")
    assert winner is base and report["changed"] is False
    assert report["confirmation"] in {"unavailable", "invalid_evidence"}
