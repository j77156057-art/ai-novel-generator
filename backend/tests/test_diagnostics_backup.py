import sqlite3

import pytest
from fastapi import HTTPException

from app.routers import diagnostics


def _database(path):
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, title TEXT)")
        connection.execute("INSERT INTO projects (title) VALUES (?)", ("备份验收",))
        connection.commit()
    finally:
        connection.close()


def test_backup_list_preview_and_restore_are_isolated(tmp_path, monkeypatch):
    source = tmp_path / "source.db"
    backup_dir = tmp_path / "backups"
    _database(source)
    monkeypatch.setattr(diagnostics, "_database_path", lambda: source)
    monkeypatch.setattr(diagnostics, "_BACKUP_DIR", backup_dir)

    created = diagnostics.create_backup()
    assert created["ok"] is True
    assert created["integrity"] == "ok"
    assert created["path"].startswith("experiments/") is False
    filename = created["filename"]

    listed = diagnostics.list_backups()
    assert [item["filename"] for item in listed["backups"]] == [filename]
    preview = diagnostics.preview_backup(filename)
    assert preview["integrity"] == "ok"
    assert preview["tables"]["projects"] == 1

    restored = diagnostics.restore_backup_to_copy(filename)
    restored_path = backup_dir / "restored" / restored["restored"]["filename"]
    assert restored["ok"] is True
    assert restored["note"]
    assert restored_path.is_file()
    assert restored["restored"]["integrity"] == "ok"
    assert source.read_bytes() != b""


@pytest.mark.parametrize("filename", ["../source.db", "nested/file.db", "", "backup.txt"])
def test_backup_filename_cannot_escape_backup_directory(tmp_path, monkeypatch, filename):
    monkeypatch.setattr(diagnostics, "_BACKUP_DIR", tmp_path / "backups")
    with pytest.raises(HTTPException) as caught:
        diagnostics.preview_backup(filename)
    assert caught.value.status_code in {400, 404}


def test_corrupt_backup_is_listed_but_cannot_be_restored(tmp_path, monkeypatch):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    corrupt = backup_dir / "broken.db"
    corrupt.write_bytes(b"not sqlite")
    monkeypatch.setattr(diagnostics, "_BACKUP_DIR", backup_dir)

    item = diagnostics.list_backups()["backups"][0]
    assert item["integrity"] == "failed"
    with pytest.raises(HTTPException) as caught:
        diagnostics.restore_backup_to_copy(corrupt.name)
    assert caught.value.status_code == 422
