"""正文层提示词的泄漏防线：证据剥离 + 风格样例脱敏。

2027-01-01 旧文风蒸馏引擎彻底删除时同步收缩：
- 旧档案渲染层（`describe_narrative` / `RENDER_PRESETS` / `select_rules_with_audit`
  / `_rule_text_hash`）随 `app.style.narrative` 整文件删除，对应 8 条用例
  （shortlist 保位、原创模式不渲染角色声音、样例不标书名以外的档案渲染断言）
  测的行为已不存在，一并删除；
- 只保留仍被新引擎使用的能力：`strip_rule_evidence`（`engine.py` 重写块仍在用）
  与 `_style_exemplars_for_profile`（样例脱敏/失败即弃）。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.generation.engine import _style_exemplars_for_profile
from app.style import entity_store
from app.style.prose_features import strip_rule_evidence


def test_strip_rule_evidence_removes_tail_quote():
    assert strip_rule_evidence(
        "用动作暗示情绪（证据：宋书航伸手揉脸，被彻底打败了）"
    ) == "用动作暗示情绪"
    assert strip_rule_evidence("没有证据的规则") == "没有证据的规则"
    assert strip_rule_evidence("(证据: he said)") == ""


def test_original_exemplars_have_no_source_title(monkeypatch):
    monkeypatch.setattr(entity_store, "load_table", lambda _nid: {
        "characters": ["宋书航"], "places": [], "factions": [], "items": []})
    exemplars = [{"novel_id": 7, "novel_title": "参考书", "text": "宋书航笑了笑。"}]
    out = _style_exemplars_for_profile(
        SimpleNamespace(story_authority="generated_branch"), exemplars, [7]
    )
    assert out and out[0]["redacted"] is True
    assert "novel_title" not in out[0]


def test_exemplars_fail_closed_and_warn(monkeypatch, caplog):
    """取不到表时宁可不给样例，并且要留日志（不能静默丢）。"""
    def _boom(_nid):
        raise RuntimeError("表读取失败")

    monkeypatch.setattr(entity_store, "load_table", _boom)
    with caplog.at_level("WARNING"):
        out = _style_exemplars_for_profile(
            SimpleNamespace(story_authority="generated_branch"),
            [{"novel_id": 7, "text": "宋书航笑了笑。"}], [7],
        )
    assert out == []
    assert any("风格样例脱敏失败" in r.message for r in caplog.records)
