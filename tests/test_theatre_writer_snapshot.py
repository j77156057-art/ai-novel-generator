"""Writer-facing theatre snapshots contain only the selected public branch."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.generation.theatre import KIND, writer_snapshot
from app.models import AssistantMessage, Project


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([
            Project(id=1, title="Harbor"),
            Project(id=2, title="Other book"),
            AssistantMessage(
                id=1, project_id=1, role="assistant", kind=KIND, text="Harbor",
                payload={
                    "path": [], "mode": "tabletop",
                    "scene": {
                        "chapter": 3, "place": "Lower deck", "conflict": "Stop the courier",
                        "mode": "tabletop",
                        "cast": [{
                            "name": "Lin", "goal": "Retrieve the TOP SECRET letter",
                            "secret": "TOP SECRET", "boundary": "Avoid harming bystanders",
                            "profile": {
                                "speech": "Short, clipped lines", "personality": "Guarded",
                                "notes": "PRIVATE PROFILE NOTE",
                            },
                        }],
                    },
                    "round": {
                        "event": "The bell rings", "moves": [{
                            "name": "Lin", "action": "Blocks the gangway",
                            "speech": "Wait.", "leave": False,
                        }],
                        "memories": [{"name": "Lin", "belief": "PRIVATE BELIEF",
                                      "intent": "PRIVATE INTENT"}],
                        "consequence": "The courier drops the TOP SECRET letter",
                        "hook": "BACKSTAGE HOOK", "end": False,
                        "check": {"roll": 19, "difficulty": 12, "success": True},
                        "choices": ["UNCHOSEN OPTION"],
                    },
                },
            ),
            AssistantMessage(
                id=2, project_id=1, role="assistant", kind=KIND, text="Harbor",
                payload={
                    "path": [1], "mode": "simulation",
                    "round": {
                        "event": "The tide rises", "moves": [], "memories": [],
                        "consequence": "The lower deck is flooded",
                        "hook": "PRIVATE SECOND HOOK", "end": False,
                        "state": "Two dry flares remain",
                        "choices": ["NOT SELECTED"],
                    },
                },
            ),
            AssistantMessage(
                id=3, project_id=1, role="assistant", kind=KIND, text="Harbor",
                payload={
                    "path": [1], "mode": "adventure",
                    "round": {
                        "event": "Sibling branch only", "moves": [], "memories": [],
                        "consequence": "The courier escapes", "hook": "OTHER BRANCH",
                        "end": False, "choices": ["OTHER OPTION"],
                    },
                },
            ),
            AssistantMessage(
                id=4, project_id=1, role="assistant", kind=KIND, text="Harbor",
                payload={"path": [1, 99], "mode": "scene", "round": {}},
            ),
            AssistantMessage(
                id=5, project_id=1, role="assistant", kind=KIND, text="Harbor",
                payload={"path": [1, 1], "mode": "scene", "round": {}},
            ),
            AssistantMessage(
                id=10, project_id=2, role="assistant", kind=KIND, text="Other",
                payload={"path": [], "mode": "scene", "scene": {}, "round": {}},
            ),
        ])
        session.commit()
        yield session
    engine.dispose()


def test_snapshot_contains_only_selected_public_branch(db):
    snapshot = writer_snapshot(db, 1, 2)
    serialized = json.dumps(snapshot, ensure_ascii=False)

    assert snapshot["project_id"] == 1
    assert snapshot["source_id"] == 2
    assert snapshot["root_id"] == 1
    assert snapshot["round_ids"] == [1, 2]
    assert snapshot["scene"]["place"] == "Lower deck"
    assert snapshot["characters"] == [{
        "name": "Lin",
        "boundary": "Avoid harming bystanders",
        "profile": {"personality": "Guarded", "speech": "Short, clipped lines"},
    }]
    assert [item["round_id"] for item in snapshot["events"]] == [1, 2]
    assert all("choices" not in item for item in snapshot["events"])
    assert snapshot["events"][0]["check"] == {
        "roll": 19, "difficulty": 12, "success": True,
    }
    assert snapshot["events"][0]["consequence"] == ""
    assert snapshot["events"][1]["state"] == snapshot["current_state"] == "Two dry flares remain"
    for private in (
        "TOP SECRET", "PRIVATE PROFILE NOTE", "PRIVATE BELIEF", "PRIVATE INTENT",
        "BACKSTAGE HOOK", "PRIVATE SECOND HOOK", "UNCHOSEN OPTION", "NOT SELECTED",
        "Sibling branch only", "The courier escapes", "OTHER BRANCH",
    ):
        assert private not in serialized


def test_snapshot_hash_is_stable_and_sibling_branch_is_isolated(db):
    selected = writer_snapshot(db, 1, 2)
    sibling = writer_snapshot(db, 1, 3)

    assert writer_snapshot(db, 1, 2)["content_hash"] == selected["content_hash"]
    assert selected["round_ids"] == [1, 2]
    assert sibling["round_ids"] == [1, 3]
    assert selected["content_hash"] != sibling["content_hash"]
    assert "Sibling branch only" not in json.dumps(selected, ensure_ascii=False)


def test_snapshot_rejects_cross_project_and_broken_paths(db):
    with pytest.raises(HTTPException) as cross_project:
        writer_snapshot(db, 2, 1)
    assert cross_project.value.status_code == 404

    with pytest.raises(HTTPException) as broken_path:
        writer_snapshot(db, 1, 4)
    assert broken_path.value.status_code == 409

    with pytest.raises(HTTPException) as duplicate_path:
        writer_snapshot(db, 1, 5)
    assert duplicate_path.value.status_code == 409
