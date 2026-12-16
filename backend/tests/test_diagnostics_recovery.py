from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.models import AgentRun, Project
from app.routers.diagnostics import diagnostic_run_detail, retry_run
from fastapi import HTTPException


@pytest.fixture()
def recovery_db(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'recovery.db').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db
    engine.dispose()


def test_detail_exposes_safe_payload_summary_and_replayability(recovery_db):
    project = Project(title="恢复")
    recovery_db.add(project)
    recovery_db.flush()
    run = AgentRun(
        project_id=project.id, role="assistant", status="failed", request_hash="h",
        task_type="assistant.qa", payload_json='{"project_id": 1, "query": "私密正文"}',
        error_code="provider_error", error_message="失败",
    )
    recovery_db.add(run)
    recovery_db.commit()
    detail = diagnostic_run_detail(run.id, db=recovery_db)
    assert detail["recovery"]["available"] is True
    assert detail["payload_summary"]["query_chars"] == 4
    assert "私密正文" not in str(detail)


def test_retry_rejects_non_replayable_task(recovery_db):
    project = Project(title="恢复")
    recovery_db.add(project)
    recovery_db.flush()
    run = AgentRun(project_id=project.id, role="assistant", status="failed", request_hash="h", task_type="assistant.chat_stream", payload_json="{}")
    recovery_db.add(run)
    recovery_db.commit()
    with pytest.raises(HTTPException) as caught:
        retry_run(run.id, db=recovery_db)
    assert caught.value.status_code == 409
