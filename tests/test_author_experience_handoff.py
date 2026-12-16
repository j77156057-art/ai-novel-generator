from types import SimpleNamespace


def test_author_reads_public_experience_and_passes_it_to_writer(monkeypatch):
    import app.agents.author as author

    observed = {}
    experience = {
        "source_id": 9,
        "scene": {"place": "旧港"},
        "characters": [{"name": "沈舟", "goal": "找人"}],
        "events": [{"text": "灯塔熄灭"}],
        "current_state": {"trust": 2},
    }
    monkeypatch.setattr(
        author, "_author_experience_context", lambda *args: experience
    )
    monkeypatch.setattr(
        author, "run_outline_agent", lambda *args, **kwargs: {"status": "ok"}
    )

    def fake_writer(*args, **kwargs):
        observed["theatre_context"] = kwargs.get("theatre_context")
        return {
            "role": "writer", "status": "ok", "segment_no": 1,
            "chars": 10, "text": "正文", "quality": {"passed": True},
        }

    monkeypatch.setattr(author, "run_writer_agent", fake_writer)
    monkeypatch.setattr(author, "_author_post_audit", lambda *args: None)

    result = author.run_author_agent(
        None, SimpleNamespace(outline=["第1章：开端"]), None, chapter_range="第1章"
    )
    assert observed["theatre_context"] == experience
    assert result["experience_used"] is True
    assert "text" not in result["writer"]


def test_author_experience_reader_uses_public_projection_tool(monkeypatch):
    import app.agents.author as author

    calls = []

    def fake_invoke(name, **kwargs):
        calls.append((name, kwargs))
        return {"items": [{"source_id": 3, "scene": {"place": "桥"}}]}

    monkeypatch.setattr("app.agents.registry.invoke_tool", fake_invoke)
    project = SimpleNamespace(id=4)
    result = author._author_experience_context(object(), project, "第2章")
    assert result["scene"]["place"] == "桥"
    assert calls[0][0] == "get_experience_context"
    assert calls[0][1]["chapter"] == 2


def test_author_feedback_context_keeps_only_quality_summary(monkeypatch):
    from app.agents.feedback import record_author_feedback, distiller_feedback_context

    class DB:
        def __init__(self):
            self.rows = []
        def scalars(self, statement):
            return self
        def order_by(self, *_args):
            return self
        def limit(self, *_args):
            return self
        def all(self):
            return self.rows

    db = DB()
    monkeypatch.setattr(
        "app.agents.feedback.record_message",
        lambda db, project_id, **kwargs: db.rows.append(
            SimpleNamespace(payload=kwargs["payload"])
        ) or db.rows[-1],
    )
    record_author_feedback(
        db, 1, segment_no=2,
        review={"status": "fail", "score": 70, "issues": [{"code": "OOC", "message": "x"}]},
        quality={"narrative_runtime_status": "repair", "narrative_runtime_reasons": ["重复对白"]},
        post_audit={"count": 1, "errors": 1},
    )
    payload = distiller_feedback_context(db, 1)
    assert payload["count"] == 1
    assert payload["items"][0]["segment_no"] == 2
    assert "message" not in str(payload)


def test_rework_task_is_resumable_and_contains_no_body():
    import app.agents.author as author

    task = author._rework_task(
        writer={"segment_no": 7, "chapter_range": "第7章", "text": "正文"},
        review={
            "status": "fail",
            "rework": {"scope": "targeted", "targets": ["body"]},
            "issues": [{"code": "NARRATIVE_RUNTIME", "severity": "error", "message": "重复对白"}],
        },
        repair={"ok": False, "changed": False},
        attempts=1,
    )
    assert task["status"] == "ready"
    assert task["next_action"] == "retry_same_segment"
    assert task["segment_no"] == 7
    assert "text" not in str(task)
