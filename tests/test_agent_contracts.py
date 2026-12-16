from app.agents.contracts import (
    AgentArtifact,
    AgentTask,
    build_author_handoffs,
    contract_snapshot,
    render_contracts,
)
from app.agents.distiller import run_distiller_agent, build_distiller_inputs
from app.agents.author_jobs import _public_author_result


def test_contract_snapshot_is_stable_and_does_not_expose_body():
    snapshot = contract_snapshot(("assistant", "author", "audit"))
    assert set(snapshot) == {"assistant", "author", "audit"}
    assert snapshot["author"]["write_policy"] == "write_generation_only"
    assert "text" not in snapshot["author"]["outputs"]
    assert "内部 Agent 契约" in render_contracts(("author",))


def test_author_handoff_contains_direction_draft_and_acceptance_summary():
    artifacts = build_author_handoffs(
        outline={"status": "ok", "chapters": 3, "plot_state": {"open": 1}},
        writer={"status": "ok", "segment_no": 4, "chars": 1200, "text": "secret body"},
        review={"status": "pass", "score": 92, "issues": []},
    )
    assert [item.kind for item in artifacts] == [
        "direction", "draft_segment", "acceptance"
    ]
    assert "text" not in artifacts[1].summary
    assert artifacts[2].confidence == 0.92


def test_distiller_wrapper_reuses_existing_run_without_model_call():
    result = run_distiller_agent(
        run={"id": 7, "status": "success", "tier": "fast", "rule_count": 5},
        objective="style",
    )
    assert result["agent"] == "distiller"
    assert result["task"]["metadata"]["tier"] == "fast"
    assert result["artifact"]["summary"]["rule_count"] == 5
    assert result["next_action"] == "index_and_review"
    assert result["inputs"] is None


def test_distiller_inputs_include_quality_feedback_without_body():
    class DB:
        pass

    # 直接验证失败降级路径，实际数据库读取由 feedback 模块单独测试。
    result = build_distiller_inputs(DB(), 7)
    assert result["feedback_memory"]["count"] == 0
    assert result["visibility"] == "quality_summary_only"


def test_public_author_result_filters_internal_coordination_documents():
    public = _public_author_result({
        "role": "author",
        "status": "pass",
        "mission": {"roles": ["director", "writer", "editor"]},
        "contracts": "内部 Agent 契约：不得向用户解释实现细节",
        "contract_keys": ["author", "audit"],
        "handoffs": [{"source": "writer", "target": "editor"}],
        "writer": {"status": "ok", "text": "完整正文不应出现在作者回执"},
        "assistant": {"status": "pass", "score": 90},
    })
    assert "mission" not in public
    assert "contracts" not in public
    assert "contract_keys" not in public
    assert "handoffs" not in public
    assert public["writer"] == {"status": "ok"}
