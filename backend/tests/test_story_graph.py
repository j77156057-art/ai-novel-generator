import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.models import ForeshadowLedger, Generation, KgEvent, KgEventLink, Project, Version
from app.routers.story_graph import get_story_graph


@pytest.fixture()
def graph_db(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'story-graph.db').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db
    engine.dispose()


def test_story_graph_projects_current_facts(graph_db):
    project = Project(title="图契约", plot_timeline={"version": "v2", "nodes": [{"title": "开端", "chapter": 1}]})
    graph_db.add(project)
    graph_db.flush()
    first = Generation(project_id=project.id, segment_no=1, chapter_range="第1章", text="开端")
    second = Generation(project_id=project.id, segment_no=2, chapter_range="第2章", text="推进")
    graph_db.add_all([first, second])
    graph_db.flush()
    event1 = KgEvent(project_id=project.id, sequence=1, chapter=1, segment_no=1, event_type="incident", summary="门开了", is_current=True)
    event2 = KgEvent(project_id=project.id, sequence=2, chapter=2, segment_no=2, event_type="decision", summary="主角决定追查", is_current=True)
    stale = KgEvent(project_id=project.id, sequence=3, chapter=2, segment_no=2, event_type="incident", summary="旧稿事件", is_current=False)
    graph_db.add_all([event1, event2, stale])
    graph_db.flush()
    graph_db.add(KgEventLink(project_id=project.id, from_event_id=event2.id, to_event_id=event1.id, link_type="caused_by"))
    graph_db.add(ForeshadowLedger(project_id=project.id, title="门后的秘密", status="open", planted_chapter=1))
    graph_db.add(Version(proposal_id=1, project_id=project.id, kind="text", snapshot_json={"target_kind": "generation_text", "target_id": first.id}, content_hash="a"))
    graph_db.commit()

    result = get_story_graph(project.id, event_limit=240, generation_limit=180, db=graph_db)
    ids = {node["id"] for node in result["nodes"]}
    assert f"generation:{first.id}" in ids
    assert f"event:{event1.id}" in ids
    assert f"event:{stale.id}" not in ids
    assert any(edge["type"] == "caused_by" for edge in result["edges"])
    assert result["meta"]["open_foreshadows"] == 1
    assert result["meta"]["timeline_revision"] == "v2"
