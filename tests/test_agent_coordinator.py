from types import SimpleNamespace

from app.agents.coordinator import AgentCoordinator


def test_coordinator_executes_only_safe_new_generation(monkeypatch):
    calls = []

    def fake(request, db, *, hold_lease):
        calls.append((request.action, request.instruction, hold_lease))
        return {"ok": True, "segment_no": 4}

    monkeypatch.setattr("app.routers.assistant_generation._invoke_generation_impl", fake)
    result = AgentCoordinator(db=object(), project=SimpleNamespace(id=1), enabled=True).execute([
        {"kind": "invoke_generation", "body": {
            "project_id": 1, "action": "generate_next", "instruction": "继续写",
        }},
        {"kind": "invoke_generation", "body": {
            "project_id": 1, "action": "regenerate_segment", "segment_no": 2,
            "instruction": "重写",
        }},
    ])
    assert calls == [("generate_next", "继续写", True)]
    assert [item.kind for item in result.executed] == ["invoke_generation"]
    assert len(result.deferred) == 1


def test_coordinator_disabled_never_executes(monkeypatch):
    monkeypatch.setattr(
        "app.routers.assistant_generation._invoke_generation_impl",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not run")),
    )
    result = AgentCoordinator(db=object(), project=SimpleNamespace(id=1), enabled=False).execute([
        {"kind": "invoke_generation", "body": {
            "project_id": 1, "action": "generate_next", "instruction": "继续写",
        }}
    ])
    assert result.to_dict() == {"enabled": False, "executed": [], "deferred": [], "decisions": []}
