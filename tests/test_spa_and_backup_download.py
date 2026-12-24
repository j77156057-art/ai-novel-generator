# -*- coding: utf-8 -*-
"""阶段 A 的界面/交付面复核：SPA 托管、备份下载收紧、版本与 /healthz 新键。

覆盖口径（架构定案）：

* ``backend/app/spa.py``：dist 不存在则不注册；``api/`` 前缀 → 404 JSON；
  静态文件优先，否则回 index.html；目录穿越不出去；必须在 include_router 之后挂。
* ``GET /api/diagnostics/backup/download?filename=``：
  缺失 / ``..`` / 绝对路径 / 非 ``.db`` → 422；不存在 → 404；
  **不再每次 GET 现造备份**（不调 ``_make_backup``）；
  ``create_backup`` 的 ``download_url`` 带 ``?filename=``。
* ``/healthz``：旧键全在 + 纯加法新增 4 个键；``version`` 来自 ``VERSION``。
"""
from __future__ import annotations

import os
import sqlite3
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import health as health_mod  # noqa: E402
from app import spa as spa_mod  # noqa: E402
from app import version as version_mod  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import diagnostics  # noqa: E402

#: 旧 /healthz 键（一个都不能少）。
LEGACY_HEALTHZ_KEYS = {
    "ok", "fresh", "pid", "git_sha", "dirty", "started_at", "started_at_epoch",
    "build_time", "build_time_epoch", "build_time_file", "scope",
}
#: 阶段 A 纯加法新增的 4 个键。
NEW_HEALTHZ_KEYS = {"version", "version_source", "build_id", "secrets_unreadable"}


# ---------------------------------------------------------------------------
# 1) SPA 托管
# ---------------------------------------------------------------------------


def _make_dist(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>INDEX</html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    return dist


def _mini_app(dist):
    mini = FastAPI()

    @mini.get("/api/ping")
    def _ping():
        return {"ok": True}

    assert spa_mod.mount_spa(mini, dist) is True
    return mini


def test_mount_spa_skips_when_dist_missing(tmp_path):
    mini = FastAPI()
    before = len(mini.routes)
    assert spa_mod.mount_spa(mini, tmp_path / "nope") is False
    assert len(mini.routes) == before


def test_mount_spa_requires_index_html(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "other.html").write_text("x", encoding="utf-8")
    mini = FastAPI()
    assert spa_mod.mount_spa(mini, dist) is False


def test_spa_serves_index_for_history_routes(tmp_path):
    dist = _make_dist(tmp_path)
    client = TestClient(_mini_app(dist))

    root = client.get("/")
    assert root.status_code == 200
    assert "INDEX" in root.text

    deep = client.get("/projects/3")
    assert deep.status_code == 200
    assert "INDEX" in deep.text


def test_spa_serves_static_file_preferentially(tmp_path):
    dist = _make_dist(tmp_path)
    client = TestClient(_mini_app(dist))

    asset = client.get("/assets/app.js")
    assert asset.status_code == 200
    assert "console.log" in asset.text


def test_spa_api_prefix_is_404_json_not_index(tmp_path):
    dist = _make_dist(tmp_path)
    client = TestClient(_mini_app(dist))

    assert client.get("/api/ping").json() == {"ok": True}

    missing = client.get("/api/typo")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "接口不存在"}

    bare = client.get("/api")
    assert bare.status_code == 404
    assert bare.json() == {"detail": "接口不存在"}


def test_spa_fallback_blocks_directory_traversal(tmp_path):
    dist = _make_dist(tmp_path)
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET", encoding="utf-8")
    mini = _mini_app(dist)
    endpoint = next(
        route.endpoint for route in mini.routes
        if getattr(route, "path", "") == "/{full_path:path}"
    )

    with pytest.raises(HTTPException) as caught:
        endpoint("../secret.txt")
    assert caught.value.status_code == 404

    # 正常路径仍然可用（静态文件 / index 回退）
    assert isinstance(endpoint("assets/app.js"), FileResponse)


def test_resolve_dist_dir_prefers_explicit_then_env(tmp_path, monkeypatch):
    monkeypatch.setattr(spa_mod.settings, "static_dir", "")
    assert spa_mod.resolve_dist_dir(tmp_path) == tmp_path
    relative = spa_mod.resolve_dist_dir()
    assert relative.is_absolute()
    assert relative.parent == spa_mod.REPO_ROOT.parent or spa_mod.REPO_ROOT in relative.parents

    monkeypatch.setattr(spa_mod.settings, "static_dir", str(tmp_path / "from-env"))
    assert spa_mod.resolve_dist_dir() == tmp_path / "from-env"


def test_real_app_does_not_mount_spa_when_dist_absent():
    """仓库里没有 frontend/dist 时，主应用不该注册 catch-all（开发态零变化）。"""
    if spa_mod.DEFAULT_DIST_DIR.is_dir():
        pytest.skip("本机存在 frontend/dist，跳过「未挂载」断言")
    assert not any(
        getattr(route, "path", "") == "/{full_path:path}" for route in app.routes
    )


# ---------------------------------------------------------------------------
# 2) 备份下载收紧
# ---------------------------------------------------------------------------


@pytest.fixture
def backup_client(tmp_path, monkeypatch):
    """把备份目录指到临时目录的主应用客户端。"""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    monkeypatch.setattr(diagnostics, "_BACKUP_DIR", backup_dir)
    return TestClient(app), backup_dir


@pytest.mark.parametrize(
    "filename",
    [
        "", "..", "../a.db", "sub/a.db", "..\\a.db", "C:/Windows/a.db",
        "/etc/a.db", "a.txt", "a.db.txt", "a.db/",
    ],
)
def test_backup_download_rejects_bad_filename(backup_client, filename):
    client, _ = backup_client
    resp = client.get("/api/diagnostics/backup/download", params={"filename": filename})
    assert resp.status_code == 422, (filename, resp.text)
    assert resp.json() == {"detail": "备份文件名无效"}


def test_backup_download_without_filename_is_422(backup_client):
    client, _ = backup_client
    resp = client.get("/api/diagnostics/backup/download")
    assert resp.status_code == 422
    assert resp.json() == {"detail": "备份文件名无效"}


def test_backup_download_missing_file_is_404(backup_client):
    client, _ = backup_client
    resp = client.get("/api/diagnostics/backup/download", params={"filename": "nope.db"})
    assert resp.status_code == 404
    assert resp.json() == {"detail": "备份不存在"}


def test_backup_download_serves_existing_file_without_making_new_backup(backup_client, monkeypatch):
    client, backup_dir = backup_client
    target = backup_dir / "novel-20261225-000000.db"
    target.write_bytes(b"SQLite format 3 stub")

    def _boom():
        raise AssertionError("下载端点不得再现场调用 _make_backup()")

    monkeypatch.setattr(diagnostics, "_make_backup", _boom)

    resp = client.get("/api/diagnostics/backup/download", params={"filename": target.name})
    assert resp.status_code == 200, resp.text
    assert resp.content == b"SQLite format 3 stub"
    assert target.name in resp.headers.get("content-disposition", "")


def test_backup_download_does_not_escape_with_symlink_like_name(backup_client):
    """`..` 之外的路径分隔符同样不允许（只接受纯文件名）。"""
    client, backup_dir = backup_client
    (backup_dir / "ok.db").write_bytes(b"x")
    resp = client.get("/api/diagnostics/backup/download", params={"filename": "./ok.db"})
    assert resp.status_code == 422


def test_create_backup_download_url_carries_filename(tmp_path, monkeypatch):
    source = tmp_path / "source.db"
    backup_dir = tmp_path / "backups"
    conn = sqlite3.connect(source)
    try:
        conn.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, title TEXT)")
        conn.execute("INSERT INTO projects (title) VALUES (?)", ("备份验收",))
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(diagnostics, "_database_path", lambda: source)
    monkeypatch.setattr(diagnostics, "_BACKUP_DIR", backup_dir)

    created = diagnostics.create_backup()
    assert created["ok"] is True
    filename = created["filename"]
    assert filename.endswith(".db")
    assert created["download_url"] == f"/api/diagnostics/backup/download?filename={filename}"
    assert (backup_dir / filename).is_file()


# ---------------------------------------------------------------------------
# 3) 版本基线与 /healthz 新键
# ---------------------------------------------------------------------------


def test_healthz_keeps_legacy_keys_and_adds_new_ones(monkeypatch):
    monkeypatch.setenv("BUILD_ID", "qa-build-1")
    resp = TestClient(app).get("/healthz")
    assert resp.status_code == 200
    payload = resp.json()

    assert LEGACY_HEALTHZ_KEYS <= set(payload)
    assert NEW_HEALTHZ_KEYS <= set(payload)
    assert payload["version"] == version_mod.read_version()
    assert payload["version_source"] in {"file", "default"}
    assert payload["build_id"] == "qa-build-1"
    assert isinstance(payload["secrets_unreadable"], int)


def test_read_version_reads_repo_version_file():
    assert version_mod.read_version() == "1.0.0"
    assert version_mod.read_version_with_source() == ("1.0.0", "file")
    # 仓库根 VERSION 内容就是 1.0.0（包版本与 healthz 同源）
    version_file = version_mod.REPO_ROOT / "VERSION"
    assert version_file.read_text(encoding="utf-8").strip() == "1.0.0"


def test_read_version_falls_back_to_default_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(version_mod, "VERSION_FILE", tmp_path / "missing")
    assert version_mod.read_version_with_source() == (version_mod.DEFAULT_VERSION, "default")
    assert version_mod.read_version() == "0.0.0"


def test_resolve_build_id_uses_env_then_unknown(monkeypatch):
    monkeypatch.setenv("BUILD_ID", "env-build-7")
    assert version_mod.resolve_build_id() == "env-build-7"

    monkeypatch.delenv("BUILD_ID", raising=False)
    monkeypatch.setattr(version_mod.settings, "build_id", "")
    monkeypatch.setattr(version_mod, "_git_short_sha", lambda _root: "")
    assert version_mod.resolve_build_id() == "unknown"

    monkeypatch.setattr(version_mod, "_git_short_sha", lambda _root: "abc1234")
    assert version_mod.resolve_build_id() == "abc1234"


def test_healthz_ok_requires_traceable_build_id(monkeypatch):
    import time

    now = time.time()
    monkeypatch.setattr(health_mod, "latest_source_mtime", lambda: (now - 5.0, "app/a.py"))
    monkeypatch.setattr(health_mod, "git_info", lambda: ("abc1234", False))
    monkeypatch.setattr(version_mod, "resolve_build_id", lambda: version_mod.UNKNOWN_BUILD_ID)
    snap = health_mod.snapshot(started_at=now)
    assert snap["fresh"] is True
    assert snap["ok"] is False

    monkeypatch.setattr(version_mod, "resolve_build_id", lambda: "build-42")
    snap_ok = health_mod.snapshot(started_at=now)
    assert snap_ok["ok"] is True and snap_ok["build_id"] == "build-42"
