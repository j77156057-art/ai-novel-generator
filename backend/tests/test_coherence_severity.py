"""一致性层的严重度分层（L3）：证据强度与「该不该拦」分离。

## 被钉住的行为

  S1  每条 finding 都带 severity，取值只能是三档之一。
  S2  严重度由 `SEVERITY_OF_CHECK` 唯一决定；未登记的检查默认 advisory。
  S3  说话人归属类证据再硬也只是 advisory——不因为 definite 就拦。
  S4  章节禁止项被违反是 blocking。
  S5  `run_coherence` 返回 severity_counts，且与 findings 一致。
  S6  新增检查只需登记严重度，不需要改任何「拦不拦」的代码。
"""

from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app import coherence  # noqa: E402


# ---------------------------------------------------------------------------
# S1 / S2：严重度取值与默认值
# ---------------------------------------------------------------------------


def test_severities_are_three_levels():
    assert coherence.SEVERITIES == ("blocking", "review_required", "advisory")
    assert set(coherence.SEVERITY_LABELS) == set(coherence.SEVERITIES)


def test_unknown_check_defaults_to_advisory():
    assert coherence.severity_of("some_new_check") == "advisory"
    assert coherence.severity_of("") == "advisory"
    assert coherence.severity_of(None) == "advisory"


def test_every_registered_severity_is_valid():
    for check, severity in coherence.SEVERITY_OF_CHECK.items():
        assert severity in coherence.SEVERITIES, f"{check} 的严重度非法：{severity}"


# ---------------------------------------------------------------------------
# S3 / S4：策略表的关键判断
# ---------------------------------------------------------------------------


def test_speaker_checks_are_advisory_even_when_definite():
    """说话人归属证据再硬也不拦：拦下来重写代价大于收益。"""
    for check in ("quote_two_turns", "possession_conflict", "echo_answer"):
        assert coherence.severity_of(check) == "advisory"


def test_chapter_prohibition_is_blocking():
    assert coherence.severity_of("chapter_prohibition") == "blocking"


def test_foreshadow_leak_needs_review_not_block():
    assert coherence.severity_of("future_clue_leak") == "review_required"


# ---------------------------------------------------------------------------
# S5：Finding 与报告
# ---------------------------------------------------------------------------


def test_finding_carries_severity():
    f = coherence.Finding(
        category="speaker", check="quote_two_turns", level="definite",
        paragraph=1, message="测试",
    )
    assert f.severity == "advisory"
    assert f.to_dict()["severity"] == "advisory"


def test_report_has_severity_counts():
    text = "第一段。\n\n第二段。"
    report = coherence.run_coherence(text)
    assert "severity_counts" in report
    assert set(report["severity_counts"]) == set(coherence.SEVERITIES)
    total = sum(report["severity_counts"].values())
    assert total == len(report["findings"])


def test_empty_text_report_has_zero_severity_counts():
    report = coherence.run_coherence("")
    assert report["severity_counts"] == {
        "blocking": 0, "review_required": 0, "advisory": 0,
    }


# ---------------------------------------------------------------------------
# S6：新增检查只登记严重度
# ---------------------------------------------------------------------------


def test_new_check_only_needs_severity_registration(monkeypatch):
    """模拟新增一条检查：只往策略表加一行，Finding 自动带上正确严重度。"""
    monkeypatch.setitem(coherence.SEVERITY_OF_CHECK, "brand_new_check", "blocking")
    f = coherence.Finding(
        category="custom", check="brand_new_check", level="suspected",
        paragraph=2, message="新检查",
    )
    assert f.severity == "blocking"
