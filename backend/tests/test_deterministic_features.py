"""test_deterministic_features.py —— v2.230 零 LLM 确定性指标（保留层）

2027-01-01 旧文风蒸馏引擎彻底删除时收缩：`build_deterministic_features`
已迁到 `app/style/prose_features.py` 并继续被新引擎使用，A/B/C 三条保留；
旧蒸馏的叙事规则拼装（`_format_features_rule`）与 prompt 前缀注入
（`_format_features_prefix` / `_build_extract_prompt`）随 `app.style.narrative`
整文件消失，D/E 两条用例测的行为已不存在，删除。

保留断言：
A. 空文本返回空字典
B. 基础指标齐全且类型正确（句长/段落/对白/情绪/场景/悬念）
C. 数值语义正确：全短句文本的短句占比=1.0，全对白段落=对白开头占比高
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.style.prose_features import build_deterministic_features


def test_a():
    assert build_deterministic_features("") == {}
    assert build_deterministic_features("   \n  ") == {}
    print("[A] 空文本返回 {} ✓")


def test_b():
    text = (
        "“你来了。”萧炎抬起头。\n\n"
        "他握紧拳头，指节泛白。广场上人声嘈杂，阳光刺眼。\n\n"
        "“嗯。”只有两个字。\n"
    )
    f = build_deterministic_features(text)
    for key in ("句长", "段落", "对白", "情绪", "场景", "悬念"):
        assert key in f, f"B failed: 缺 {key}"
    assert isinstance(f["句长"]["均值"], float)
    assert isinstance(f["段落"]["段数"], int)
    assert f["对白"]["句数"] == 2, f"B failed: 对白句数={f['对白']['句数']}"
    print(f"[B] 六类指标齐全 ✓ (对白 {f['对白']['句数']} 句, 段 {f['段落']['段数']} 段)")


def test_c():
    # 全短句文本：短句占比应为 1.0
    short_text = "。".join(["好"] * 10) + "。"
    f = build_deterministic_features(short_text)
    assert f["句长"]["短句占比"] == 1.0, f"C failed: {f['句长']['短句占比']}"

    # 全对白段：对白开头段占比应为 1.0
    dlg_text = "“甲。”\n\n“乙。”\n\n“丙。”"
    f2 = build_deterministic_features(dlg_text)
    assert f2["段落"]["对白开头段占比"] == 1.0, f"C failed: {f2['段落']['对白开头段占比']}"
    print(f"[C] 数值语义正确 ✓ (短句 1.0, 对白开头 1.0)")


test_a()
test_b()
test_c()
print("\n=== 3/3 passed ===")
