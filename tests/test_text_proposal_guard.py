# -*- coding: utf-8 -*-
"""整份文本提案的编码/差异校验：乱码不能成卡，也不能被批准或应用。

真实运行中整份 plot_bible 重写只要夹带一个 U+FFFD，确认后就会把无关段落
写坏；propose_operation 报错时也出现过「卡里改 1 处、实际动 4 处」。
这里守住三道闸门：出卡前、创建提案、批准/应用前。
"""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.agents import chat_cards, proposals as proposal_lib
from app.agents.registry import get_tool_registry, reset_tool_registry
from app.db import Base, SessionLocal, engine
from app.main import app as fastapi_app
from app.models import EditProposal, Project


@pytest.fixture(autouse=True)
def _clean_state():
    reset_tool_registry()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    reset_tool_registry()


def _project(db, **kwargs):
    plot_bible = kwargs.pop("plot_bible", {
        "synopsis": "雨夜渡口，老周收到一张来自明天的旧船票。",
        "characters": [{
            "name": "老周", "role": "摆渡人", "motivation": "守住渡口不被雨夜吞没。",
            "card": {"身份": {"职业": "末班摆渡人"}},
        }],
        "foreshadowing": ["停摆的钟"],
    })
    proj = Project(title="编码校验项目", target_length=5000, mode="quick", status="created",
                   plot_bible=plot_bible, **kwargs)
    db.add(proj)
    db.commit()
    db.refresh(proj)
    return proj


# ── 基础编码校验 ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("bad,needle", [
    ("改好了\ufffd\ufffd", "U+FFFD"),
    ("正常文本\x00夹断", "控制字符"),
    ("正常\ud800文本", "代理项"),
])
def test_encoding_issues_detect_replacement_controls_and_surrogates(bad, needle):
    issues = proposal_lib.encoding_issues(bad)
    assert issues and any(needle in item for item in issues)
    with pytest.raises(proposal_lib.PatchRejected) as exc:
        proposal_lib.ensure_encoding_clean(bad, field="草稿 after_text")
    assert "编码校验" in str(exc.value) and "切勿确认" in str(exc.value)
    assert proposal_lib.ensure_encoding_clean("干净的中文文本。") == "干净的中文文本。"


def test_coerce_after_content_rejects_corrupt_plot_bible_json():
    with pytest.raises(proposal_lib.PatchRejected) as exc:
        proposal_lib._coerce_after_content(
            "fact_resolution", '{"characters":[{"name":"老周","role":"摆渡\ufffd人"}]}')
    assert "编码校验" in str(exc.value)
    # ASCII 转义的 \ufffd 原文扫描看不到，解析成规范文本后也必须被拦下。
    with pytest.raises(proposal_lib.PatchRejected) as exc2:
        proposal_lib._coerce_after_content(
            "fact_resolution", '{"characters":[{"name":"老周","role":"摆渡\\ufffd人"}]}')
    assert "编码校验" in str(exc2.value)


# ── 卡片构造：propose_text_edit ──────────────────────────────────────────


def test_propose_text_edit_card_has_diff_summary_and_rejects_corrupt_draft():
    db = SessionLocal()
    try:
        proj = _project(db)
        before = proj.plot_bible
        after = copy.deepcopy(before)
        after["characters"][0]["motivation"] = "守住渡口，也守住女儿小满。"
        out = get_tool_registry().invoke(
            "propose_text_edit", db, proj.id, type="fact_resolution",
            target_kind="project_plot_bible", target_id="plot_bible",
            draft=json.dumps(after, ensure_ascii=False),
            reason="补全老周动机",
        )
        assert out["ok"] is True, out
        card = out["pending_action"]
        assert card["detail"]["diff_summary"] == "改动 1 处字段：characters[0].motivation"
        assert card["detail"]["changed_fields"] == 1
        assert json.loads(card["body"]["after_text"])["characters"][0]["motivation"] == "守住渡口，也守住女儿小满。"
        assert db.query(EditProposal).count() == 0

        corrupt = json.dumps(after, ensure_ascii=False).replace("雨夜渡口", "雨夜\ufffd口")
        bad = get_tool_registry().invoke(
            "propose_text_edit", db, proj.id, type="fact_resolution",
            target_kind="project_plot_bible", target_id="plot_bible",
            draft=corrupt, reason="补全老周动机",
        )
        assert bad["ok"] is False and "pending_action" not in bad
        assert "编码校验" in bad["note"] and "U+FFFD" in bad["note"]
        assert db.query(EditProposal).count() == 0

        invalid = get_tool_registry().invoke(
            "propose_text_edit", db, proj.id, type="fact_resolution",
            target_kind="project_plot_bible", target_id="plot_bible",
            draft="不是 JSON 的整份设定", reason="坏草稿",
        )
        assert invalid["ok"] is False and "JSON 对象" in invalid["note"]
    finally:
        db.close()


def test_text_edit_card_rejects_corrupt_generation_draft_and_reports_lengths():
    db = SessionLocal()
    try:
        proj = _project(db)
        from app.models import Generation

        gen = Generation(project_id=proj.id, segment_no=1, chapter_range="1-1",
                         text="老周把船篙插进石缝，渡口安静下来。", summary={"short": "渡口"})
        db.add(gen)
        db.commit()
        db.refresh(gen)
        bad = get_tool_registry().invoke(
            "propose_text_edit", db, proj.id, type="text_edit",
            target_kind="generation_text", target_id=str(gen.id),
            draft="老周把船篙插进\ufffd缝，渡口安静下来。", reason="改错字",
        )
        assert bad["ok"] is False and "编码校验" in bad["note"]
        good = get_tool_registry().invoke(
            "propose_text_edit", db, proj.id, type="text_edit",
            target_kind="generation_text", target_id=str(gen.id),
            draft="老周把船篙插进石缝，渡口重新安静下来。", reason="补足动作",
        )
        assert good["ok"] is True
        summary = good["pending_action"]["detail"]["diff_summary"]
        assert summary.startswith("整段改写：原") and "新增" in summary and "删除" in summary
    finally:
        db.close()


# ── 卡片构造：【写设定】整份剧情圣经卡 ─────────────────────────────────────


def _bible_project():
    return SimpleNamespace(id=1, plot_bible={
        "synopsis": "雨夜，老周收到来自明天的船票。",
        "characters": [{"name": "老周", "role": "摆渡人", "motivation": "守住渡口。"}],
        "foreshadowing": ["停摆的钟"],
    })


def test_bible_edit_card_includes_diff_and_rejects_corrupt_or_extra_changes(monkeypatch):
    project = _bible_project()
    payload = {"character": "老周", "field": "motivation", "value": "守住渡口，也守住女儿小满。"}
    card = chat_cards.build_bible_edit_card(project=project, payload=payload)
    assert card is not None
    assert card["title"] == "改角色卡：老周 · motivation（确认后才写入）"
    assert card["detail"]["diff_summary"] == "改动 1 处字段：characters[0].motivation"
    after = json.loads(card["body"]["after_text"])
    assert after == {
        "synopsis": "雨夜，老周收到来自明天的船票。",
        "characters": [{"name": "老周", "role": "摆渡人", "motivation": "守住渡口，也守住女儿小满。"}],
        "foreshadowing": ["停摆的钟"],
    }

    # 值含乱码：不出卡
    corrupt_value = dict(payload, value="守住渡口，也守住\ufffd\ufffd女儿小满。")
    assert chat_cards.build_bible_edit_card(project=project, payload=corrupt_value) is None

    # 原库已有乱码：整份 after_text 仍含 U+FFFD，不出卡（否则确认即扩散）
    dirty_project = SimpleNamespace(id=1, plot_bible={
        "characters": [{"name": "老周", "motivation": "旧动机"}],
        "synopsis": "雨夜\ufffd渡口",
    })
    assert chat_cards.build_bible_edit_card(project=dirty_project, payload=payload) is None

    # 深拷贝若意外夹带额外改动（编码干净也不行）：不出卡
    original = copy.deepcopy

    def tampered_deepcopy(value):
        clone = original(value)
        clone["synopsis"] = "被额外篡改的背景"
        return clone

    monkeypatch.setattr(chat_cards.copy, "deepcopy", tampered_deepcopy)
    assert chat_cards.build_bible_edit_card(project=_bible_project(), payload=payload) is None


# ── 创建 / 批准 / 应用闸门 ────────────────────────────────────────────────


def test_create_and_approve_proposals_reject_corrupt_after_text_without_writes():
    db = SessionLocal()
    try:
        proj = _project(db)
    finally:
        db.close()

    with TestClient(fastapi_app) as client:
        payload = {
            "project_id": proj.id, "type": "fact_resolution",
            "target_kind": "project_plot_bible", "target_id": "plot_bible",
            "after_text": '{"characters":[{"name":"老周","role":"摆渡\ufffd人"}]}',
        }
        resp = client.post("/api/assistant/proposals", json=payload)
        assert resp.status_code == 422, resp.text
        assert "编码校验" in resp.text or "U+FFFD" in resp.text

    db = SessionLocal()
    try:
        assert db.query(EditProposal).count() == 0
        # 历史 pending 行（绕过创建时的校验）也不能被批准。
        pending = SimpleNamespace(
            status="pending", after_text='{"a":"坏\ufffd值"}', type="fact_resolution",
            approved_by=None, approved_at=None,
        )
        with pytest.raises(proposal_lib.PatchRejected) as exc:
            proposal_lib.approve_proposal(db, proposal=pending, actor="tester")
        assert "编码校验" in str(exc.value)
        assert pending.status == "pending"
        # apply 共用 _coerce_after_content：同样在写业务表前被拒。
        with pytest.raises(proposal_lib.PatchRejected) as exc2:
            proposal_lib._coerce_after_content("fact_resolution", pending.after_text)
        assert "编码校验" in str(exc2.value)
        # 目标业务数据未改动
        db.expire_all()
        assert db.get(Project, proj.id).plot_bible["characters"][0]["role"] == "摆渡人"
    finally:
        db.close()
