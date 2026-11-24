"""正文后处理：剥离模型多写的「【正文】」标记，但保留章标题。"""
from app.generation.engine import _strip_thinking


def test_strips_leading_body_marker():
    assert _strip_thinking("【正文】\n\n许照蹲在车库门口。") == "许照蹲在车库门口。"


def test_strips_variant_marker():
    assert _strip_thinking("【本章正文】\n许照蹲在车库门口。") == "许照蹲在车库门口。"


def test_keeps_chapter_heading():
    text = "## 第5章 两张名片\n\n第二天傍晚，许照攥着十七把钥匙上楼。"
    assert _strip_thinking(text) == text


def test_keeps_marker_inside_text():
    text = "许照把【正文】三个字写在便签上，贴到门后。"
    assert _strip_thinking(text) == text
