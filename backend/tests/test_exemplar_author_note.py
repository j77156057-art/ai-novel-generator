"""作者感言识别：不该当风格样例（带读者昵称，脱敏盖不住）。"""
from app.style.exemplar import is_author_note


def test_detects_real_author_note():
    text = (
        "家的月票和打赏。感谢老道、哈利波特yy、复活币也救不起来了大佬、无常c、"
        "付黑大吏、小小小废、海魂衣以及大家的奶骑小黑屋盟……还有共286位盟主。"
        "加更这话题，我在后期已经不敢提起这两"
    )
    assert is_author_note(text) is True


def test_strong_marker_alone_is_enough():
    assert is_author_note("今天就到这里，求月票支持一下。") is True


def test_plain_thanks_is_not_author_note():
    assert is_author_note("许照接过钥匙，低声道了句感谢，转身下楼。") is False


def test_weak_markers_with_dialogue_are_prose():
    text = "“谢谢老板打赏。”主播笑着收下订阅礼物，屏幕上的礼物特效连成一片。"
    assert is_author_note(text) is False


def test_two_weak_markers_without_dialogue():
    assert is_author_note("感谢书友们的订阅，作者的话就写到这里。") is True
