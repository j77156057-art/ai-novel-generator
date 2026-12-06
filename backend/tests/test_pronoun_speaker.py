"""称呼一致性：段首「对方/那人」说话人换回唯一具名角色。"""
from __future__ import annotations

from app.style.deterministic_repair import normalize_pronoun_speaker


def test_replaces_pronoun_with_unique_named_speaker():
    text = (
        "陆鸣问：“到哪了？”\n"
        "对方盯着我，问道：“那你记得吗？”\n"
        "我摇头。"
    )
    got, info = normalize_pronoun_speaker(text, ["陆鸣", "陈默"])
    assert "陆鸣盯着我，问道" in got
    assert "对方盯着我" not in got
    assert info["fixed"] == 1


def test_two_named_speakers_in_window_are_left_alone():
    text = (
        "陆鸣问：“到哪了？”\n"
        "周叔说：“坐。”\n"
        "对方盯着我，问道：“那你记得吗？”"
    )
    got, info = normalize_pronoun_speaker(text, ["陆鸣", "周叔"])
    assert "对方盯着我" in got
    assert info["fixed"] == 0


def test_pronoun_without_speech_verb_is_left_alone():
    text = "陆鸣问：“到哪了？”\n对方站在门口。"
    got, info = normalize_pronoun_speaker(text, ["陆鸣"])
    assert "对方站在门口" in got
    assert info["fixed"] == 0


def test_pronoun_inside_sentence_is_left_alone():
    text = "陆鸣问：“到哪了？”\n他看了对方一眼，问道：“走吗？”"
    got, info = normalize_pronoun_speaker(text, ["陆鸣"])
    assert "对方" in got
    assert info["fixed"] == 0


def test_no_roster_leaves_text_untouched():
    text = "对方盯着我，问道：“那你记得吗？”"
    got, info = normalize_pronoun_speaker(text, [])
    assert got == text
    assert info["fixed"] == 0
