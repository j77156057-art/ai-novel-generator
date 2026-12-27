# -*- coding: utf-8 -*-
"""Round 9 P0 · 作者性合约：所有权 / 来源 / 状态机 / 章节策略 / API / 助手工具。

验收要点：
- 合约默认只读空快照（revision=0，不写库）；各章节角色默认值不同（不是每章配额）；
- Agent 只能写 source=agent,status=proposed（无 evidence / 伪造 source/status → 422）；
- 作者新增/确认/置顶/停用/恢复；`source` 保留出处；effective 只收 confirmed/pinned 且按 chapter 作用域；
- 章节策略逐章保存、按 ?chapter 投影；CAS 过期 409；未知字段 422；
- 助手工具进白名单/动作目录/model_tool_names，只读或只追加 proposed，不能确认章节策略；
- 所有测试使用 pytest 隔离库，不触碰真实库。
"""
from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app.agents.action_catalog import model_tool_names  # noqa: E402
from app.agents.registry import (  # noqa: E402
    ALLOWED_READ_ONLY_TOOLS,
    describe_tools,
    get_tool_registry,
    invoke_tool,
)
from app.authoriality import contract as C  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuthorialContract, Generation, Project, StoryCard  # noqa: E402

PREFIX = "authoriality-contract-test-"
client = TestClient(app)


def _wipe(session) -> None:
    pids = [
        int(pid)
        for (pid,) in session.query(Project.id)
        .filter(Project.title.like(f"{PREFIX}%"))
        .all()
    ]
    if pids:
        session.query(AuthorialContract).filter(
            AuthorialContract.project_id.in_(pids)
        ).delete(synchronize_session=False)
        session.query(Generation).filter(Generation.project_id.in_(pids)).delete(
            synchronize_session=False
        )
        session.query(StoryCard).filter(StoryCard.project_id.in_(pids)).delete(
            synchronize_session=False
        )
        session.query(Project).filter(Project.id.in_(pids)).delete(
            synchronize_session=False
        )
    session.commit()


@pytest.fixture()
def db():
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    _wipe(session)
    try:
        yield session
    finally:
        _wipe(session)
        session.close()


def _project(db, title: str = "p1", **kwargs) -> Project:
    project = Project(title=f"{PREFIX}{title}", genre="悬疑", **kwargs)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _rev(db, project_id: int, chapter: int = 1) -> int:
    db.expire_all()
    return int(C.get_contract_snapshot(db, project_id, chapter=chapter)["revision"])


def _proposal(text: str, *, kind: str = "obsession", **extra) -> C.AuthorialProposalEntry:
    data = {
        "kind": kind,
        "text": text,
        "scope": "book",
        "confidence": 0.82,
        "evidence": [f"第2章：{text[:12]}"],
    }
    data.update(extra)
    return C.AuthorialProposalEntry(**data)


# ---------------------------------------------------------------------------
# 1) 空合约 / 角色默认值（不是配额）
# ---------------------------------------------------------------------------


def test_empty_contract_is_read_only_and_role_defaults_differ(db):
    project = _project(db)
    snapshot = C.get_contract_snapshot(db, project.id, chapter=1)
    assert snapshot["revision"] == 0
    assert snapshot["entries"] == []
    assert snapshot["chapter_policies"] == {}
    assert snapshot["counts"]["entries"] == 0
    effective = snapshot["effective"]
    assert effective["chapter"] == 1
    assert effective["source"] == "confirmed_only"
    assert effective["chapter_role"] == "normal"
    assert effective["chapter_policy_source"] == "default"
    assert effective["scene_priority"] is None
    assert effective["obsession"] == []
    assert effective["pov_attention"] == {"notices": [], "ignores": [], "misreads": []}
    # GET 不写库：没有 row 被偷偷创建
    assert db.query(AuthorialContract).count() == 0

    roles = {item["key"]: item for item in snapshot["meta"]["chapter_roles"]}
    assert set(roles) == {
        "normal", "setup", "transition", "aftermath", "quiet", "build_up", "climax", "finale"
    }
    quiet = roles["quiet"]["defaults"]
    aftermath = roles["aftermath"]["defaults"]
    climax = roles["climax"]["defaults"]
    finale = roles["finale"]["defaults"]
    # 允许安静章低收束/低预算，高潮/终章才高收束——不是每章完整升华的配额。
    assert quiet["closure_level"] == "none" and quiet["linger_budget"] == 0.2
    assert aftermath["closure_level"] == "low"
    assert climax["closure_level"] == "high" and climax["focus_count"] == 2
    assert finale["closure_level"] == "high" and finale["linger_budget"] > climax["linger_budget"]
    assert len({tuple(sorted(v["defaults"].items())) for v in roles.values()}) > 1


def test_unknown_project_is_404(db):
    with pytest.raises(C.AuthorialContractError) as exc:
        C.get_contract_snapshot(db, 987654321)
    assert exc.value.status_code == 404 and exc.value.code == "project_not_found"


# ---------------------------------------------------------------------------
# 2) Agent 只能提议：proposed / 证据 / 去重 / 校验
# ---------------------------------------------------------------------------


def test_agent_proposal_is_proposed_with_evidence_and_deduped(db):
    project = _project(db)
    body = C.AuthorialProposalRequest(
        entries=[
            _proposal("旧收音机的杂音", confidence=0.82, evidence=["第2章：他把收音机贴在耳边"]),
            _proposal("雨声", kind="silence", evidence=["第2章：两人都没提那封信"]),
        ],
        note="从第2章提炼",
    )
    out = C.propose_entries(db, project.id, body)
    assert out["revision"] == 1
    assert out["updated_by"] == "agent"
    assert len(out["added"]) == 2 and out["skipped"] == []
    first = out["added"][0]
    assert first["id"].startswith("ae_")
    assert first["source"] == "agent" and first["status"] == "proposed"
    assert first["confidence"] == 0.82
    assert first["evidence"] == ["第2章：他把收音机贴在耳边"]
    assert first["decided_at"] is None and first["decided_by"] is None
    assert out["note"] == "从第2章提炼"
    # proposed 不进入 effective
    assert out["effective"]["obsession"] == []
    assert out["effective"]["silence"] == []

    # 重放（标点/空白不同）按重复跳过，不涨 revision
    dup = C.propose_entries(
        db,
        project.id,
        C.AuthorialProposalRequest(entries=[_proposal("旧收音机 的杂音！")]),
    )
    assert dup["revision"] == 1
    assert dup["added"] == []
    assert dup["skipped"][0]["reason"] == "duplicate"
    assert dup["skipped"][0]["existing_id"] == first["id"]
    assert len(dup["entries"]) == 2


def test_proposal_validation_rejects_bad_shapes_and_evidence(db):
    project = _project(db)
    # StrictRequest：请求体顶层伪造 source 直接拒绝
    with pytest.raises(ValidationError):
        C.AuthorialProposalRequest(
            entries=[_proposal("x")], source="author"  # type: ignore[call-arg]
        )
    # 条目里伪造 status/source 也被 extra=forbid 拒绝
    with pytest.raises(ValidationError):
        C.AuthorialProposalEntry(
            kind="obsession", text="x", confidence=0.8, evidence=["e"],
            status="confirmed",  # type: ignore[call-arg]
        )
    # evidence 缺失/为空 → pydantic 或服务层拒绝
    with pytest.raises(ValidationError):
        C.AuthorialProposalEntry(kind="obsession", text="x", confidence=0.8, evidence=[])
    # evidence=[""] / ["   "] 能过 pydantic 的 list 长度（空串会先 strip 成空），
    # 但服务层按内容校验仍拒（422 evidence_required）
    with pytest.raises(C.AuthorialContractError) as exc:
        C.propose_entries(
            db, project.id,
            C.AuthorialProposalRequest(entries=[_proposal("有效文本", evidence=[""])]),
        )
    assert exc.value.code == "evidence_required" and exc.value.status_code == 422
    with pytest.raises(C.AuthorialContractError) as exc:
        C.propose_entries(
            db, project.id,
            C.AuthorialProposalRequest(entries=[_proposal("有效文本", evidence=["   "])]),
        )
    assert exc.value.code == "evidence_required" and exc.value.status_code == 422
    # confidence 越界 → pydantic 422
    with pytest.raises(ValidationError):
        C.AuthorialProposalEntry(kind="obsession", text="x", confidence=1.2, evidence=["e"])
    # 非 book 作用域必须提供 scope_ref；chapter 归一为数字
    with pytest.raises(C.AuthorialContractError) as exc:
        C.propose_entries(
            db, project.id,
            C.AuthorialProposalRequest(entries=[_proposal("章内锚点", scope="chapter", scope_ref=None)]),
        )
    assert exc.value.code == "scope_ref_required" and exc.value.status_code == 422
    out = C.propose_entries(
        db, project.id,
        C.AuthorialProposalRequest(
            entries=[_proposal("章内锚点", scope="chapter", scope_ref="第3章")]
        ),
    )
    assert out["added"][0]["scope_ref"] == "3"
    assert out["revision"] == 1
    # 控制字符 / U+FFFD 拒绝且不落库
    with pytest.raises(C.AuthorialContractError) as exc:
        C.propose_entries(
            db, project.id,
            C.AuthorialProposalRequest(entries=[_proposal("收音机\ufffd")]),
        )
    assert exc.value.code == "invalid_character"
    with pytest.raises(C.AuthorialContractError):
        C.propose_entries(
            db, project.id,
            C.AuthorialProposalRequest(entries=[_proposal("坏\x01字符")]),
        )
    db.expire_all()
    assert len(C.get_contract_snapshot(db, project.id)["entries"]) == 1


def test_proposal_caps_skip_without_overwriting(db):
    project = _project(db)
    many = [_proposal(f"偏爱细节{i}") for i in range(C.MAX_PROPOSALS_PER_CALL)]
    out = C.propose_entries(db, project.id, C.AuthorialProposalRequest(entries=many))
    assert len(out["added"]) == C.MAX_PROPOSALS_PER_CALL
    # 超过单次上限由 pydantic 拒绝
    with pytest.raises(ValidationError):
        C.AuthorialProposalRequest(
            entries=[_proposal(f"超出{i}") for i in range(C.MAX_PROPOSALS_PER_CALL + 1)]
        )


# ---------------------------------------------------------------------------
# 3) 所有权 / 状态机 / 作者来源 / effective 作用域
# ---------------------------------------------------------------------------


def test_author_owns_confirmation_and_source_is_preserved(db):
    project = _project(db)
    out = C.propose_entries(
        db, project.id,
        C.AuthorialProposalRequest(entries=[_proposal("雨夜里修收音机")]),
    )
    agent_id = out["added"][0]["id"]
    assert out["revision"] == 1

    # 作者新增条目：source=author,status=confirmed,confidence=1.0
    out = C.add_author_entry(
        db, project.id,
        C.AuthorEntryCreate(
            kind="scene_priority", text="雨夜修收音机的瞬间", pinned=False,
            evidence=["作者原话：这碟醋是雨夜修收音机"], expected_revision=1,
        ),
    )
    author_entry = out["entry"]
    assert author_entry["source"] == "author" and author_entry["status"] == "confirmed"
    assert author_entry["confidence"] == 1.0
    assert author_entry["decided_by"] == "author" and author_entry["decided_at"]
    assert out["revision"] == 2
    assert out["effective"]["scene_priority"] == "雨夜修收音机的瞬间"

    # 作者确认 Agent 提议：status=confirmed，但 source 仍为 agent，decided_by=author
    out = C.decide_entry(
        db, project.id, agent_id,
        C.AuthorialDecisionRequest(action="confirm", expected_revision=2),
    )
    entry = next(item for item in out["entries"] if item["id"] == agent_id)
    assert entry["status"] == "confirmed" and entry["source"] == "agent"
    assert entry["decided_by"] == "author"
    assert out["revision"] == 3
    assert out["effective"]["obsession"] == ["雨夜里修收音机"]

    # 置顶：source 仍 agent；effective 顺序置顶优先
    out = C.propose_entries(
        db, project.id,
        C.AuthorialProposalRequest(entries=[_proposal("螺丝刀擦两下", kind="obsession")]),
    )
    second_id = out["added"][0]["id"]
    rev = out["revision"]
    out = C.decide_entry(
        db, project.id, agent_id,
        C.AuthorialDecisionRequest(action="pin", expected_revision=rev),
    )
    assert out["entry"]["status"] == "pinned" and out["entry"]["source"] == "agent"
    assert out["revision"] == rev + 1

    # 取消置顶（confirm 从 pinned → confirmed）
    out = C.decide_entry(
        db, project.id, agent_id,
        C.AuthorialDecisionRequest(action="confirm", expected_revision=out["revision"]),
    )
    assert out["entry"]["status"] == "confirmed"

    # 停用 → effective 移除；保留留痕
    out = C.decide_entry(
        db, project.id, agent_id,
        C.AuthorialDecisionRequest(action="retire", expected_revision=out["revision"]),
    )
    assert out["entry"]["status"] == "retired"
    assert "雨夜里修收音机" not in out["effective"]["obsession"]
    # 已停用不能直接置顶
    with pytest.raises(C.AuthorialContractError) as exc:
        C.decide_entry(
            db, project.id, agent_id,
            C.AuthorialDecisionRequest(action="pin", expected_revision=out["revision"]),
        )
    assert exc.value.code == "invalid_status_transition" and exc.value.status_code == 409
    # 恢复（confirm from retired）
    out = C.decide_entry(
        db, project.id, agent_id,
        C.AuthorialDecisionRequest(action="confirm", expected_revision=out["revision"]),
    )
    assert out["entry"]["status"] == "confirmed"
    assert "雨夜里修收音机" in out["effective"]["obsession"]
    assert second_id in {item["id"] for item in out["entries"]}


def test_revision_cas_and_missing_entry_errors(db):
    project = _project(db)
    with pytest.raises(C.AuthorialContractError) as exc:
        C.add_author_entry(
            db, project.id,
            C.AuthorEntryCreate(kind="obsession", text="越权版本", expected_revision=3),
        )
    assert exc.value.code == "authorial_contract_stale" and exc.value.status_code == 409
    assert exc.value.extra["revision"] == 0

    out = C.add_author_entry(
        db, project.id,
        C.AuthorEntryCreate(kind="obsession", text="第一条", expected_revision=0),
    )
    rev = out["revision"]
    with pytest.raises(C.AuthorialContractError) as exc:
        C.decide_entry(
            db, project.id, "ae_missing",
            C.AuthorialDecisionRequest(action="confirm", expected_revision=rev),
        )
    assert exc.value.status_code == 404 and exc.value.code == "authorial_entry_not_found"
    with pytest.raises(C.AuthorialContractError) as exc:
        C.decide_entry(
            db, project.id, out["entry"]["id"],
            C.AuthorialDecisionRequest(action="confirm", expected_revision=rev - 1),
        )
    assert exc.value.status_code == 409


def test_effective_respects_book_chapter_scene_scope_and_pinned_order(db):
    project = _project(db)
    rev = 0
    created = []
    for payload in [
        dict(kind="obsession", text="全书母题·旧收音机", scope="book"),
        dict(kind="obsession", text="第3章偏爱·雨声", scope="chapter", scope_ref="第3章"),
        dict(kind="obsession", text="第5章偏爱·车票", scope="chapter", scope_ref="5"),
        dict(kind="obsession", text="第3章第2场偏爱·螺丝刀", scope="scene", scope_ref="3-2"),
        dict(kind="obsession", text="整卷偏爱·尚不解析", scope="volume", scope_ref="第一卷"),
    ]:
        out = C.add_author_entry(
            db, project.id, C.AuthorEntryCreate(expected_revision=rev, **payload)
        )
        rev = out["revision"]
        created.append(out["entry"])
    # 置顶一条更晚创建的章节项，确认置顶优先于创建顺序
    out = C.add_author_entry(
        db, project.id,
        C.AuthorEntryCreate(
            kind="obsession", text="置顶偏爱·冷茶", scope="chapter", scope_ref="3",
            pinned=True, expected_revision=rev,
        ),
    )
    rev = out["revision"]
    assert out["entry"]["status"] == "pinned"

    for chapter in (3, 4, 5):
        snap = C.get_contract_snapshot(db, project.id, chapter=chapter)
        got = snap["effective"]["obsession"]
        if chapter == 3:
            assert got[0] == "置顶偏爱·冷茶"
            assert set(got) == {
                "置顶偏爱·冷茶", "全书母题·旧收音机", "第3章偏爱·雨声", "第3章第2场偏爱·螺丝刀"
            }
            assert "整卷偏爱·尚不解析" not in got
        elif chapter == 4:
            assert got == ["全书母题·旧收音机"]
        else:
            assert set(got) == {"全书母题·旧收音机", "第5章偏爱·车票"}

    # pov_* 映射到 pov_attention；silence/underwrite 映射
    out = C.add_author_entry(
        db, project.id,
        C.AuthorEntryCreate(kind="pov_notice", text="对方手上的伤", expected_revision=rev),
    )
    rev = out["revision"]
    out = C.add_author_entry(
        db, project.id,
        C.AuthorEntryCreate(kind="pov_ignore", text="远处的争执", expected_revision=rev),
    )
    rev = out["revision"]
    out = C.add_author_entry(
        db, project.id,
        C.AuthorEntryCreate(kind="pov_misread", text="把关心误认为催促", expected_revision=rev),
    )
    rev = out["revision"]
    out = C.add_author_entry(
        db, project.id,
        C.AuthorEntryCreate(kind="silence", text="两人真正的感情", expected_revision=rev),
    )
    rev = out["revision"]
    out = C.add_author_entry(
        db, project.id,
        C.AuthorEntryCreate(kind="underwrite", text="组织背景", expected_revision=rev),
    )
    eff = C.get_contract_snapshot(db, project.id, chapter=1)["effective"]
    assert eff["pov_attention"] == {
        "notices": ["对方手上的伤"],
        "ignores": ["远处的争执"],
        "misreads": ["把关心误认为催促"],
    }
    assert eff["silence"] == ["两人真正的感情"]
    assert eff["underwrite"] == ["组织背景"]
    assert eff["scene_priority"] is None


# ---------------------------------------------------------------------------
# 4) HTTP API：作者写 / 逐章策略 / StrictRequest / 错误码
# ---------------------------------------------------------------------------


def test_api_author_entry_policy_and_stale_revision(db):
    project = _project(db)
    base = f"/api/projects/{project.id}/authorial-contract"
    r = client.get(base, params={"chapter": 2})
    assert r.status_code == 200
    assert r.json()["revision"] == 0
    assert r.json()["effective"]["chapter"] == 2

    # 未知字段 source → 422（作者接口也不能伪造 source）
    r = client.post(
        f"{base}/entries",
        json={
            "kind": "obsession", "text": "旧收音机", "expected_revision": 0,
            "source": "agent",
        },
    )
    assert r.status_code == 422
    # 缺 scope_ref → 服务层 422
    r = client.post(
        f"{base}/entries",
        json={
            "kind": "obsession", "text": "章内偏爱", "scope": "chapter",
            "expected_revision": 0,
        },
    )
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "scope_ref_required"

    r = client.post(
        f"{base}/entries",
        json={
            "kind": "obsession", "text": "旧收音机的杂音", "scope": "book",
            "evidence": ["作者原话"], "expected_revision": 0,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["entry"]["source"] == "author"
    assert body["entry"]["status"] == "confirmed"
    assert body["revision"] == 1

    # 第 2 章：安静/日常，低收束、低预算
    r = client.put(
        f"{base}/chapters/2",
        json={
            "chapter_role": "quiet", "closure_level": "none",
            "linger_budget": 0.2, "focus_count": 1, "expected_revision": 1,
        },
    )
    assert r.status_code == 200
    policy = r.json()["chapter_policy"]
    assert policy["chapter"] == 2 and policy["source"] == "author"
    assert policy["status"] == "confirmed" and policy["scope"] == "chapter"
    assert policy["chapter_role"] == "quiet" and policy["closure_level"] == "none"
    assert r.json()["revision"] == 2

    # 第 7 章：高潮，高收束、多焦点；逐章不同
    r = client.put(
        f"{base}/chapters/7",
        json={
            "chapter_role": "climax", "closure_level": "high",
            "linger_budget": 0.7, "focus_count": 2, "expected_revision": 2,
        },
    )
    assert r.status_code == 200 and r.json()["revision"] == 3

    eff2 = client.get(base, params={"chapter": 2}).json()["effective"]
    assert eff2["chapter_role"] == "quiet"
    assert eff2["closure_level"] == "none"
    assert eff2["linger_budget"] == 0.2
    assert eff2["focus_count"] == 1
    assert eff2["chapter_policy_source"] == "author"
    assert eff2["obsession"] == ["旧收音机的杂音"]
    eff7 = client.get(base, params={"chapter": 7}).json()["effective"]
    assert eff7["chapter_role"] == "climax" and eff7["focus_count"] == 2
    eff3 = client.get(base, params={"chapter": 3}).json()["effective"]
    assert eff3["chapter_role"] == "normal" and eff3["chapter_policy_source"] == "default"
    assert eff3["obsession"] == ["旧收音机的杂音"]

    # 过期 CAS → 409，带当前 revision
    r = client.put(
        f"{base}/chapters/2",
        json={
            "chapter_role": "aftermath", "closure_level": "low",
            "linger_budget": 0.35, "focus_count": 1, "expected_revision": 1,
        },
    )
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["error"] == "authorial_contract_stale" and detail["revision"] == 3

    # 未知字段 / 超界 / 非法枚举 → 422
    bad = client.put(
        f"{base}/chapters/2",
        json={
            "chapter_role": "aftermath", "closure_level": "low",
            "linger_budget": 0.35, "focus_count": 1, "expected_revision": 3,
            "source": "agent",
        },
    )
    assert bad.status_code == 422
    for payload in (
        {"chapter_role": "aftermath", "closure_level": "low", "linger_budget": 0.35,
         "focus_count": 9, "expected_revision": 3},
        {"chapter_role": "nope", "closure_level": "low", "linger_budget": 0.35,
         "focus_count": 1, "expected_revision": 3},
        {"chapter_role": "aftermath", "closure_level": "low", "linger_budget": 1.5,
         "focus_count": 1, "expected_revision": 3},
    ):
        assert client.put(f"{base}/chapters/2", json=payload).status_code == 422

    # 项目 / 条目不存在
    assert client.get("/api/projects/987654321/authorial-contract").status_code == 404
    r = client.post(
        f"{base}/entries/ae_not_exist/decision",
        json={"action": "confirm", "expected_revision": 3},
    )
    assert r.status_code == 404


def test_api_agent_proposals_and_author_confirm_preserve_source(db):
    project = _project(db)
    base = f"/api/projects/{project.id}/authorial-contract"
    proposal = {
        "entries": [
            {
                "kind": "pov_notice", "text": "对方手上的伤", "scope": "book",
                "confidence": 0.82, "evidence": ["第2章：他盯着她缠着纱布的手"],
            }
        ],
        "note": "从第2章提炼",
    }
    r = client.post(f"{base}/proposals", json=proposal)
    assert r.status_code == 200
    body = r.json()
    entry = body["added"][0]
    assert entry["source"] == "agent" and entry["status"] == "proposed"
    assert body["revision"] == 1
    # effective 不包含 proposed
    assert client.get(base).json()["effective"]["pov_attention"]["notices"] == []

    # 提议接口不允许伪造 source/status（StrictRequest）
    spoof = {
        "entries": [{
            "kind": "pov_notice", "text": "伪造", "confidence": 0.9,
            "evidence": ["x"], "source": "author", "status": "confirmed",
        }]
    }
    assert client.post(f"{base}/proposals", json=spoof).status_code == 422

    # 作者确认：source 仍为 agent；进入 effective
    r = client.post(
        f"{base}/entries/{entry['id']}/decision",
        json={"action": "confirm", "expected_revision": 1},
    )
    assert r.status_code == 200
    updated = r.json()["entry"]
    assert updated["status"] == "confirmed" and updated["source"] == "agent"
    assert updated["decided_by"] == "author"
    assert r.json()["revision"] == 2
    eff = client.get(base).json()["effective"]
    assert eff["pov_attention"]["notices"] == ["对方手上的伤"]

    # 置顶 → 作者停用 → effective 移除；保留条目
    r = client.post(
        f"{base}/entries/{entry['id']}/decision",
        json={"action": "pin", "expected_revision": 2},
    )
    assert r.status_code == 200 and r.json()["entry"]["status"] == "pinned"
    r = client.post(
        f"{base}/entries/{entry['id']}/decision",
        json={"action": "retire", "expected_revision": 3},
    )
    assert r.status_code == 200 and r.json()["entry"]["status"] == "retired"
    assert client.get(base).json()["effective"]["pov_attention"]["notices"] == []


# ---------------------------------------------------------------------------
# 5) 助手工具：白名单 / 动作目录 / 只读 / 只提议
# ---------------------------------------------------------------------------


def test_authorial_tools_are_visible_and_whitelisted():
    reg = get_tool_registry()
    names = set(reg.names())
    for name in ("get_authorial_contract", "propose_authorial_contract"):
        assert name in ALLOWED_READ_ONLY_TOOLS
        assert name in names
        assert name in model_tool_names()
        assert reg.resolve(name).read_only is True
        assert name not in {
            n for n in ALLOWED_READ_ONLY_TOOLS
            if n.startswith(("write_", "commit_", "update_", "delete_", "patch_", "rollback_"))
        }
    visible = {
        item["function"]["name"] for item in describe_tools(only=model_tool_names())
    }
    assert {"get_authorial_contract", "propose_authorial_contract"} <= visible
    # 没有给人/模型「直接确认作者性条目」的工具：作者动作只在 HTTP 写接口
    assert not any("authorial" in name and "propose" not in name and "get_" not in name for name in names)

    from app.agents.registry import _MODEL_TOOL_PARAMETERS  # noqa: PLC0415
    propose_schema = _MODEL_TOOL_PARAMETERS["propose_authorial_contract"]
    assert propose_schema["type"] == "object"
    item_schema = propose_schema["properties"]["entries"]["items"]
    item_props = item_schema["properties"]
    assert {"kind", "text", "confidence", "evidence"} <= set(item_props)
    assert "source" not in item_props and "status" not in item_props
    assert {"kind", "text", "confidence", "evidence"} <= set(item_schema["required"])
    assert item_props["evidence"]["minItems"] == 1
    assert "chapter" in _MODEL_TOOL_PARAMETERS["get_authorial_contract"]["properties"]


def test_tool_invoke_only_proposes_and_author_confirms(db):
    project = _project(db)
    read = invoke_tool("get_authorial_contract", db, project_id=project.id, chapter=2)
    assert read["ok"] is True and read["revision"] == 0
    assert read["effective"]["chapter"] == 2

    out = invoke_tool(
        "propose_authorial_contract", db, project_id=project.id,
        entries=[{
            "kind": "obsession", "text": "雨夜修收音机的杂音", "scope": "book",
            "confidence": 0.82, "evidence": ["第2章：他把耳朵贴在收音机壳上"],
        }],
        note="从第2章提炼一个偏爱锚点",
    )
    assert out["ok"] is True
    assert out["revision"] == 1
    added = out["added"][0]
    assert added["source"] == "agent" and added["status"] == "proposed"
    assert added["confidence"] == 0.82 and added["evidence"]
    assert "作者" in out["note"] and "尚未生效" in out["note"]
    db.expire_all()
    snapshot = C.get_contract_snapshot(db, project.id)
    assert snapshot["revision"] == 1
    assert snapshot["counts"]["proposed"] == 1
    entry_id = added["id"]

    # 工具参数不合格（伪造 source / 缺 evidence）→ ok False，不落库
    bad_status = invoke_tool(
        "propose_authorial_contract", db, project_id=project.id,
        entries=[{
            "kind": "obsession", "text": "伪造确认", "confidence": 0.9,
            "evidence": ["x"], "status": "confirmed",
        }],
    )
    assert bad_status["ok"] is False and bad_status["error"] == "invalid_proposal"
    bad_evidence = invoke_tool(
        "propose_authorial_contract", db, project_id=project.id,
        entries=[{"kind": "obsession", "text": "无证据", "confidence": 0.9, "evidence": []}],
    )
    assert bad_evidence["ok"] is False and bad_evidence["error"] == "invalid_proposal"
    db.expire_all()
    assert C.get_contract_snapshot(db, project.id)["revision"] == 1

    # 作者通过 HTTP 确认后：source 仍是 agent，status=confirmed
    r = client.post(
        f"/api/projects/{project.id}/authorial-contract/entries/{entry_id}/decision",
        json={"action": "confirm", "expected_revision": 1},
    )
    assert r.status_code == 200 and r.json()["revision"] == 2
    assert r.json()["entry"]["source"] == "agent"
    assert r.json()["entry"]["status"] == "confirmed"
    db.expire_all()
    after = invoke_tool("get_authorial_contract", db, project_id=project.id)
    assert after["ok"] is True and after["revision"] == 2
    assert after["effective"]["obsession"] == ["雨夜修收音机的杂音"]
    saved = next(item for item in after["entries"] if item["id"] == entry_id)
    assert saved["source"] == "agent" and saved["status"] == "confirmed"


def test_tool_cannot_write_chapter_policy_or_confirm_directly(db):
    project = _project(db)
    names = set(get_tool_registry().names())
    # 工具面里不存在「设章节策略 / 直接确认」的入口
    assert not any("chapter_policy" in n or "decide_authorial" in n for n in names)
    # 尝试把章节策略字段塞给提议条目 → 参数不合格
    out = invoke_tool(
        "propose_authorial_contract", db, project_id=project.id,
        entries=[{
            "kind": "scene_priority", "text": "x", "confidence": 0.8,
            "evidence": ["e"], "chapter_role": "quiet",
        }],
    )
    assert out["ok"] is False
    db.expire_all()
    snap = C.get_contract_snapshot(db, project.id)
    assert snap["revision"] == 0 and snap["chapter_policies"] == {}


# ---------------------------------------------------------------------------
# 6) 章节级「必须发生的变化」与 pov_misread 结构化字段（2026-12-28 小迭代）
# ---------------------------------------------------------------------------


def test_chapter_policy_required_change_persists_and_projects(db):
    project = _project(db, "policy-change")
    base = f"/api/projects/{project.id}/authorial-contract"

    # HTTP 作者接口：高潮/终章可带本章必须发生的变化；旧请求不传仍合法（默认 None）。
    r = client.put(
        f"{base}/chapters/6",
        json={
            "chapter_role": "finale", "closure_level": "high",
            "linger_budget": 0.8, "focus_count": 2,
            "required_change": "老周拆开信并承认那晚没拦姐姐；阿宁不再用沉默替两人做决定。",
            "expected_revision": 0,
        },
    )
    assert r.status_code == 200
    policy = r.json()["chapter_policy"]
    assert policy["required_change"] == (
        "老周拆开信并承认那晚没拦姐姐；阿宁不再用沉默替两人做决定。"
    )
    assert r.json()["effective"]["required_change"] == policy["required_change"]
    r = client.put(
        f"{base}/chapters/2",
        json={
            "chapter_role": "quiet", "closure_level": "none",
            "linger_budget": 0.2, "focus_count": 1, "expected_revision": 1,
        },
    )
    assert r.status_code == 200 and r.json()["chapter_policy"]["required_change"] is None
    assert client.get(f"{base}", params={"chapter": 2}).json()["effective"]["required_change"] is None
    # 空白 required_change 归一为 None；控制字符在服务层拒绝。
    out = C.set_chapter_policy(
        db, project.id, 7,
        C.ChapterPolicyRequest(
            chapter_role="climax", closure_level="high", linger_budget=0.7,
            focus_count=2, required_change="   ", expected_revision=2,
        ),
    )
    assert out["chapter_policy"]["required_change"] is None
    with pytest.raises(C.AuthorialContractError) as exc:
        C.set_chapter_policy(
            db, project.id, 8,
            C.ChapterPolicyRequest(
                chapter_role="finale", closure_level="high", linger_budget=0.8,
                focus_count=2, required_change="拆\u0001信", expected_revision=3,
            ),
        )
    assert exc.value.code == "invalid_character"
    # 超长由 Pydantic 拒绝
    with pytest.raises(ValidationError):
        C.ChapterPolicyRequest(
            chapter_role="finale", closure_level="high", linger_budget=0.8,
            focus_count=2, required_change="长" * (C.MAX_TEXT_CHARS + 1),
            expected_revision=0,
        )


def test_pov_misread_structured_fields_validate_store_and_flow(db):
    project = _project(db, "pov-fields")
    base = f"/api/projects/{project.id}/authorial-contract"
    # 非 pov_misread 条目不得携带结构化 POV 字段。
    with pytest.raises(ValidationError):
        C.AuthorEntryCreate(
            kind="obsession", text="旧收音机", pov_character="老周",
            expected_revision=0,
        )
    # pov_misread 旧文本模式仍合法（三项皆空）。
    legacy = C.add_author_entry(
        db, project.id,
        C.AuthorEntryCreate(
            kind="pov_misread", text="把关心误认为催促", expected_revision=0,
        ),
    )
    assert "pov_character" not in legacy["entry"]
    # 结构化字段必须三项齐全。
    with pytest.raises(ValidationError):
        C.AuthorEntryCreate(
            kind="pov_misread", text="把沉默误认为责怪", pov_character="老周",
            misread_target="阿宁的沉默", expected_revision=1,
        )
    with pytest.raises(ValidationError):
        C.AuthorEntryCreate(
            kind="pov_misread", text="把沉默误认为责怪", pov_character="老周",
            misread_target="  ", misread_action="背过身去收网",
            expected_revision=1,
        )

    r = client.post(
        f"{base}/entries",
        json={
            "kind": "pov_misread", "text": "把阿宁的沉默误认为责怪",
            "scope": "book",
            "pov_character": "老周", "misread_target": "阿宁的沉默与避开不谈",
            "misread_action": "他故意背过身去收网，把茶杯推远，不再看她",
            "expected_revision": 1,
        },
    )
    assert r.status_code == 200
    structured = r.json()["entry"]
    assert structured["pov_character"] == "老周"
    assert structured["misread_target"] == "阿宁的沉默与避开不谈"
    assert structured["misread_action"] == "他故意背过身去收网，把茶杯推远，不再看她"
    snap = client.get(base).json()
    saved = next(e for e in snap["entries"] if e["id"] == structured["id"])
    assert saved["misread_action"] == structured["misread_action"]
    # effective.pov_attention.misreads 保持原 shape（text 列表），旧消费者不受影响。
    assert saved["text"] in snap["effective"]["pov_attention"]["misreads"]

    # Agent 提议同样接受结构化三元组，确认后仍保留字段；部分字段/非 pov 拒绝。
    out = C.propose_entries(
        db, project.id,
        C.AuthorialProposalRequest(entries=[
            C.AuthorialProposalEntry(
                kind="pov_misread", text="把阿宁避开视线误认为厌恶",
                pov_character="阿宁", misread_target="老周的沉默",
                misread_action="她把药放在门槛上就转身走，不回头",
                confidence=0.8, evidence=["第3章：她把药放下就走"],
            )
        ]),
    )
    assert out["added"][0]["pov_character"] == "阿宁"
    added = out["added"][0]
    decided = C.decide_entry(
        db, project.id, added["id"],
        C.AuthorialDecisionRequest(action="confirm", expected_revision=out["revision"]),
    )
    assert decided["entry"]["status"] == "confirmed"
    assert decided["entry"]["misread_target"] == "老周的沉默"
    with pytest.raises(ValidationError):
        C.AuthorialProposalEntry(
            kind="pov_misread", text="x", pov_character="老周",
            misread_target="y", confidence=0.8, evidence=["e"],
        )


def test_tool_propose_authorial_contract_accepts_structured_pov(db):
    project = _project(db, "tool-pov")
    good = invoke_tool(
        "propose_authorial_contract", db, project_id=project.id,
        entries=[{
            "kind": "pov_misread", "text": "把阿宁的沉默误认为责怪",
            "pov_character": "老周", "misread_target": "阿宁避开视线",
            "misread_action": "他背过身去收网，把茶杯推远",
            "confidence": 0.8, "evidence": ["第2章：他看见她转头便不再看她"],
        }],
    )
    assert good["ok"] is True
    added = good["added"][0]
    assert added["pov_character"] == "老周"
    assert added["misread_target"] == "阿宁避开视线"
    assert added["misread_action"] == "他背过身去收网，把茶杯推远"
    assert added["source"] == "agent" and added["status"] == "proposed"

    bad = invoke_tool(
        "propose_authorial_contract", db, project_id=project.id,
        entries=[{
            "kind": "pov_misread", "text": "缺少可见行动",
            "pov_character": "老周", "misread_target": "阿宁的沉默",
            "confidence": 0.8, "evidence": ["第2章：x"],
        }],
    )
    assert bad["ok"] is False and bad["error"] == "invalid_proposal"
