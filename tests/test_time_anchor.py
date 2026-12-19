import pytest

from app.generation.time_anchor import time_anchor_check, time_anchor_rewrite_once


@pytest.mark.parametrize("text", [
    "第九章 第七天上午\n他到了。", "第七天清晨，港口起了雾。", "第六天傍晚，港口起了雾。"
])
def test_time_anchor_backward(text):
    assert time_anchor_check(text, ["第七天下午，交接完毕。"], "")["conflict"]


@pytest.mark.parametrize("text", [
    "“第六天上午我们见过。”", "回忆里，第六天上午。", "次日，港口起了雾。",
    "第二天上午，海面放晴。", "第七天傍晚。", "他计划第六天到港。", "与此同时，第七天清晨。",
])
def test_time_anchor_excludes_dialogue_and_relative_dates(text):
    assert not time_anchor_check(text, ["第七天下午，交接完毕。"], "")["conflict"]


def test_time_anchor_rewrite_uses_previous_scene_and_preserves_rest():
    opening = "第八天上午，港口起了雾。\n" + "船灯还亮着。" * 85
    rest = "\r\n\r\n  " + "林柯留在岸边。" * 60 + "\r\n"
    text = opening + rest
    check = time_anchor_check(text, ["第六天下午。"], "第七天上午，换班。")
    assert check["conflict"]

    class Provider:
        def chat(self, *args, **kwargs):
            return opening.replace("第八天", "第七天")

    result, info = time_anchor_rewrite_once(Provider(), text, check, 2000)
    assert info["applied"] and info["after"]["prev_day"] == 6
    assert result == text.replace("第八天", "第七天")
