"""KG 伏笔质量判据：只判「像不像台词」，不判「是不是好悬念」。

## 为什么单独锁这一条

`looks_like_dialogue_fragment` 的旧判据把「含问号」直接判成台词，理由是
「疑问句是对话」。但**悬念本身就常常是疑问句**：

    「谁干的？」「师父之死是谁下的手？」

这些是 KG 抽取出来的**真悬念**，不是台词。旧判据把它们全剔了，等于把
最有价值的伏笔从 system 约束块里删掉。

实测反例：`backend/test_p0_regression.py` 的 P0-2 断言「谁干的？」必须
保留在 system 提示里，而旧判据让它消失 —— origin/main 上这条测试与这个
判据同时存在，说明那是既有缺陷。

真正的台词特征是**引号包裹**（`“…”` / `「…」`）或**冒号+引号**
（`他说：“…”`）。问号只在**同时被引号包着**时才算台词证据。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.kg.foreshadow_quality import (  # noqa: E402
    looks_like_dialogue_fragment,
    split_quality,
)


def test_quoted_dialogue_is_fragment():
    """引号包裹的台词判为碎片。"""
    assert looks_like_dialogue_fragment("“你把我当什么？”") is True
    assert looks_like_dialogue_fragment("「刀别离手」") is True
    assert looks_like_dialogue_fragment("『谁在那里』") is True


def test_speech_mark_is_fragment():
    """冒号 + 引号 ⇒ 有人在说话。"""
    assert looks_like_dialogue_fragment(
        "那人弯腰看向脚边的磨刀石：“磨了做什么？"
    ) is True


def test_bare_question_is_not_fragment():
    """**裸问句不算台词** —— 悬念本身常是疑问句。

    这是 2026-12-08 修正的核心：旧判据把「含问号」直接判成台词，
    把「谁干的？」这类真悬念从约束块里剔掉了。
    """
    assert looks_like_dialogue_fragment("谁干的？") is False
    assert looks_like_dialogue_fragment("师父之死是谁下的手？") is False
    assert looks_like_dialogue_fragment("那把断刀到底从哪来?") is False


def test_question_with_quotes_is_fragment():
    """问号 + 引号同时出现 ⇒ 仍是台词。"""
    assert looks_like_dialogue_fragment("他问“在哪？”") is True


def test_plain_statement_is_not_fragment():
    """普通陈述句放过（宁可放过，不可误杀）。"""
    assert looks_like_dialogue_fragment("断刀的刀镡上刻着一个沈砚不认识的姓") is False
    assert looks_like_dialogue_fragment("周郎中留下一句「刀别离手」") is False
    assert looks_like_dialogue_fragment("") is False
    assert looks_like_dialogue_fragment(None) is False


def test_split_quality_keeps_real_mysteries():
    """混合输入：台词进 junk，真悬念进 keep。"""
    keep, junk = split_quality([
        "“你把我当什么？”",      # 台词
        "谁干的？",              # 真悬念（裸问句）
        "师父之死",              # 真悬念（陈述）
        "他问“在哪？”",          # 台词（问号 + 引号）
        "断刀的刀镡上刻着一个沈砚不认识的姓",  # 陈述
    ])
    assert keep == ["谁干的？", "师父之死", "断刀的刀镡上刻着一个沈砚不认识的姓"]
    assert junk == ["“你把我当什么？”", "他问“在哪？”"]


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn()
        print("PASS", fn.__name__)
    print(f"{len(tests)}/{len(tests)} done")
