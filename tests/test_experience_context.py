"""正文生成自动继承文游公开状态的契约。"""

from types import SimpleNamespace

from app.routers.generation import _latest_theatre_context, _resolve_theatre_context


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Db:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self, _statement):
        return _Rows(self.rows)


def test_latest_experience_skips_future_and_invalid_branches(monkeypatch):
    project = SimpleNamespace(id=7)
    rows = [SimpleNamespace(id=30), SimpleNamespace(id=29), SimpleNamespace(id=28)]
    snapshots = {
        30: {"scene": {"chapter": 12}, "source_id": 30},
        29: {"scene": {"chapter": 5}, "source_id": 29},
    }

    def snapshot(_db, _project_id, row_id):
        if row_id == 28:
            raise ValueError("broken branch")
        return snapshots[row_id]

    monkeypatch.setattr("app.generation.theatre.writer_snapshot", snapshot)

    result = _latest_theatre_context(_Db(rows), project, 8)

    assert result == snapshots[29]


def test_explicit_experience_branch_remains_authoritative(monkeypatch):
    project = SimpleNamespace(id=7)
    selected = {"source_id": 41, "scene": {"chapter": 3}}
    monkeypatch.setattr(
        "app.routers.generation._selected_theatre_context",
        lambda *_args: selected,
    )
    monkeypatch.setattr(
        "app.routers.generation._latest_theatre_context",
        lambda *_args: {"source_id": 99},
    )

    assert _resolve_theatre_context(_Db([]), project, 41, 4) is selected
