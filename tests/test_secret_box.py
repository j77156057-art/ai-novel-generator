# -*- coding: utf-8 -*-
"""密钥静态加密（阶段 A · T03）验收测试：独立复核 secret_box 与读写点接线。

口径（架构定案）：

* 形态 ``enc:v1:<Fernet token>``，密钥 = ``b64url(sha256(APP_SECRET_KEY))``；
* ``encrypt_value`` 幂等（已有前缀原样返回）；无前缀的值 ``decrypt_value`` 原样透传；
* ``APP_SECRET_KEY`` 留空 ⇒ 两个方向都直通（默认部署与改造前等价）；
* 解不开（换过口令 / 密文被篡改）返回 ``""`` 并累加 ``unreadable_count()``；
* ``is_secret_key``：``== "web_search.api_key"`` 或 ``endswith("api_key")``，
  **显式排除** ``kg.worker.*``（心跳时间戳要参与 SQL 字符串比较）；
* 写点：``routers/settings.py:_set``、``routers/web_search_settings.py:_set``；
  读点：``settings.py:_current`` / ``load_persisted_llm_config``、
  ``web_search/service.py:_db_value``。
"""
from __future__ import annotations

import base64
import hashlib
import os
import sqlite3
import subprocess
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import SessionLocal, engine  # noqa: E402
from app.models import AppSetting  # noqa: E402
from app.routers import settings as settings_router  # noqa: E402
from app.routers import web_search_settings as ws_settings_router  # noqa: E402
from app.security import secret_box  # noqa: E402
from app.web_search import service as web_search_service  # noqa: E402

SECRET = "unit-test-secret-key"
PLAINTEXT = "sk-live-0123456789abcdef"
#: 回填脚本位置（用例用子进程跑它，验证退出码与幂等）。
_REPO_ROOT = os.path.abspath(os.path.join(_BACKEND, ".."))
_ENCRYPT_SCRIPT = os.path.join(_REPO_ROOT, "scripts", "encrypt_settings.py")

#: 会被 load_persisted_llm_config 改到的 settings 字段（用例结束还原）。
_SNAPSHOT_FIELDS = (
    "writer_api_key", "writer_provider", "writer_model", "writer_base_url",
    "llm_provider", "llm_model", "llm_base_url",
    "openai_api_key", "openai_model", "openai_base_url",
)


@pytest.fixture(autouse=True)
def _clean_secret_state(monkeypatch):
    """默认无口令（直通）+ 清不可读计数 + 清 key 实例缓存。"""
    monkeypatch.setattr(settings, "app_secret_key", "")
    secret_box.reset_unreadable_count()
    secret_box._fernet_cache.clear()
    yield
    secret_box.reset_unreadable_count()
    secret_box._fernet_cache.clear()


@pytest.fixture
def db_session():
    """拿一个可回滚的会话（`_set` 只 flush 不 commit，回滚即无残留）。"""
    AppSetting.__table__.create(bind=engine, checkfirst=True)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


# ---------------------------------------------------------------------------
# 1) 纯函数：加解密 / 幂等 / 透传
# ---------------------------------------------------------------------------


def test_encrypt_then_decrypt_roundtrip(monkeypatch):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    token = secret_box.encrypt_value(PLAINTEXT)
    assert token.startswith("enc:v1:")
    assert PLAINTEXT not in token
    assert secret_box.decrypt_value(token) == PLAINTEXT
    assert secret_box.is_encrypted(token) is True


def test_encrypt_is_idempotent(monkeypatch):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    once = secret_box.encrypt_value(PLAINTEXT)
    twice = secret_box.encrypt_value(once)
    assert twice == once
    assert secret_box.decrypt_value(twice) == PLAINTEXT


def test_empty_values_are_left_alone(monkeypatch):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    assert secret_box.encrypt_value("") == ""
    assert secret_box.encrypt_value(None) == ""
    assert secret_box.decrypt_value("") == ""
    assert secret_box.decrypt_value(None) == ""


def test_plaintext_without_prefix_passes_through(monkeypatch):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    assert secret_box.decrypt_value(PLAINTEXT) == PLAINTEXT
    assert secret_box.unreadable_count() == 0


def test_empty_secret_key_passes_through_both_directions(monkeypatch):
    """未设 APP_SECRET_KEY：加密不生效（明文落库），解密也不改值。"""
    monkeypatch.setattr(settings, "app_secret_key", "")
    assert secret_box.encrypt_value(PLAINTEXT) == PLAINTEXT

    # 已有密文但口令被清空：不改值、但记一次不可读（/healthz 有数可查）
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    encrypted = secret_box.encrypt_value(PLAINTEXT)
    secret_box.reset_unreadable_count()
    monkeypatch.setattr(settings, "app_secret_key", "")
    assert secret_box.decrypt_value(encrypted) == encrypted
    assert secret_box.unreadable_count() == 1


def test_wrong_secret_key_returns_empty_and_counts(monkeypatch):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    encrypted = secret_box.encrypt_value(PLAINTEXT)
    secret_box.reset_unreadable_count()

    monkeypatch.setattr(settings, "app_secret_key", "another-secret-key")
    assert secret_box.decrypt_value(encrypted) == ""
    assert secret_box.unreadable_count() == 1


def test_tampered_ciphertext_returns_empty_and_counts(monkeypatch):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    encrypted = secret_box.encrypt_value(PLAINTEXT)
    secret_box.reset_unreadable_count()

    tampered = encrypted[:-4] + ("AAAA" if not encrypted.endswith("AAAA") else "BBBB")
    assert secret_box.decrypt_value(tampered) == ""
    assert secret_box.unreadable_count() == 1


def test_broken_prefix_payload_returns_empty(monkeypatch):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    assert secret_box.decrypt_value("enc:v1:not-a-fernet-token") == ""
    assert secret_box.decrypt_value("enc:v1:") == ""
    assert secret_box.unreadable_count() == 2


def test_derived_key_matches_documented_derivation(monkeypatch):
    """密文必须能被「b64url(sha256(APP_SECRET_KEY))」这把 Fernet 解开（可互操作）。"""
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    derived = base64.urlsafe_b64encode(hashlib.sha256(SECRET.encode("utf-8")).digest())
    body = secret_box.encrypt_value(PLAINTEXT)[len("enc:v1:"):]
    assert Fernet(derived).decrypt(body.encode("ascii")).decode("utf-8") == PLAINTEXT


def test_reset_unreadable_count(monkeypatch):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    secret_box.decrypt_value("enc:v1:garbage")
    assert secret_box.unreadable_count() == 1
    secret_box.reset_unreadable_count()
    assert secret_box.unreadable_count() == 0


# ---------------------------------------------------------------------------
# 2) is_secret_key 边界（kg.worker.* 绝不能加密）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key,expected",
    [
        ("web_search.api_key", True),
        ("llm.openai_api_key", True),
        ("llm.zhipu_api_key", True),
        ("writer.api_key", True),
        ("assistant.api_key", True),
        ("distiller.api_key", True),
        ("api_key", True),
        # 心跳/时间戳键：参与 SQL 字符串比较，绝不加密
        ("kg.worker.heartbeat", False),
        ("kg.worker.api_key", False),
        ("kg.worker.1.api_key", False),
        # 非密钥键
        ("llm.provider", False),
        ("llm.model", False),
        ("web_search.provider", False),
        ("llm.api_key_extra", False),
        ("", False),
        ("   ", False),
    ],
)
def test_is_secret_key_matrix(key, expected):
    assert secret_box.is_secret_key(key) is expected, key


def test_is_secret_key_rejects_non_string_and_whitespace():
    assert secret_box.is_secret_key(None) is False
    assert secret_box.is_secret_key("  web_search.api_key  ") is True


# ---------------------------------------------------------------------------
# 3) 写点：且只在设了口令时加密
# ---------------------------------------------------------------------------


def test_settings_set_encrypts_secret_keys_only(monkeypatch, db_session):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)

    settings_router._set(db_session, "llm.qa_probe_api_key", PLAINTEXT)
    db_session.flush()
    stored_key = db_session.get(AppSetting, "llm.qa_probe_api_key").value
    assert stored_key.startswith("enc:v1:")
    assert secret_box.decrypt_value(stored_key) == PLAINTEXT

    settings_router._set(db_session, "llm.qa_probe_model", "some-model")
    db_session.flush()
    assert db_session.get(AppSetting, "llm.qa_probe_model").value == "some-model"

    # kg.worker.* 不加密（值是时间戳字符串）
    stamp = "2026-12-25T01:02:03+00:00"
    settings_router._set(db_session, "kg.worker.qa_probe_api_key", stamp)
    db_session.flush()
    assert db_session.get(AppSetting, "kg.worker.qa_probe_api_key").value == stamp


def test_settings_set_writes_plaintext_when_disabled(monkeypatch, db_session):
    monkeypatch.setattr(settings, "app_secret_key", "")
    settings_router._set(db_session, "llm.qa_plain_api_key", PLAINTEXT)
    db_session.flush()
    assert db_session.get(AppSetting, "llm.qa_plain_api_key").value == PLAINTEXT


def test_web_search_set_encrypts_api_key(monkeypatch, db_session):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    ws_settings_router._set(db_session, "web_search.api_key", PLAINTEXT)
    db_session.flush()
    stored = db_session.get(AppSetting, "web_search.api_key").value
    assert stored.startswith("enc:v1:")
    assert secret_box.decrypt_value(stored) == PLAINTEXT

    ws_settings_router._set(db_session, "web_search.provider", "tavily")
    db_session.flush()
    assert db_session.get(AppSetting, "web_search.provider").value == "tavily"


# ---------------------------------------------------------------------------
# 4) 读点：写进去的密文要能读回明文（且非密钥键一字不动）
# ---------------------------------------------------------------------------


def test_web_search_service_reads_decrypted_key(monkeypatch, db_session):
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    ws_settings_router._set(db_session, "web_search.api_key", PLAINTEXT)
    db_session.flush()

    assert web_search_service._db_value(db_session, "web_search.api_key") == PLAINTEXT

    ws_settings_router._set(db_session, "web_search.provider", "tavily")
    db_session.flush()
    assert web_search_service._db_value(db_session, "web_search.provider") == "tavily"
    assert web_search_service._db_value(db_session, "missing.key") is None


def test_settings_current_shows_masked_plaintext_not_ciphertext(monkeypatch, db_session):
    """`_current` 先解密再脱敏：看到的前 4 位应是明文 key 的前 4 位。"""
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    settings_router._set(db_session, "llm.openai_api_key", PLAINTEXT)
    db_session.flush()

    current = settings_router._current(db_session)
    masked = current["keys"]["openai"]["masked"]
    assert current["keys"]["openai"]["has"] is True
    assert masked and not masked.startswith("enc:"), masked
    assert masked.startswith(PLAINTEXT[:4]), masked


def test_load_persisted_llm_config_decrypts_role_key(monkeypatch, db_session):
    """启动加载：库里 `writer.api_key` 是密文时，落进 settings 的必须是明文。"""
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    snap = {name: getattr(settings, name) for name in _SNAPSHOT_FIELDS}
    try:
        settings_router._set(db_session, "writer.provider", "openai")
        settings_router._set(db_session, "writer.model", "gpt-qa")
        settings_router._set(db_session, "writer.api_key", PLAINTEXT)
        db_session.flush()
        assert db_session.get(AppSetting, "writer.api_key").value.startswith("enc:v1:")

        settings_router.load_persisted_llm_config(db_session)
        assert settings.writer_api_key == PLAINTEXT
        assert settings.writer_provider == "openai"
        assert settings.writer_model == "gpt-qa"
    finally:
        for name, value in snap.items():
            setattr(settings, name, value)


# ---------------------------------------------------------------------------
# 5) 回填脚本 scripts/encrypt_settings.py：默认预演、--apply 才写、幂等、无口令退出 2
# ---------------------------------------------------------------------------




def _seed_script_db(path):
    """建一张只有 app_settings(key, value) 的最小库，塞一条明文 key + 一条普通键。"""
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?)",
            ("llm.openai_api_key", PLAINTEXT),
        )
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?)",
            ("llm.provider", "openai"),
        )
        conn.commit()
    finally:
        conn.close()


def _run_encrypt_script(db_path, secret, *args):
    env = dict(os.environ)
    env["DATABASE_URL"] = "sqlite:///" + str(db_path).replace("\\", "/")
    env["APP_SECRET_KEY"] = secret
    return subprocess.run(
        [sys.executable, _ENCRYPT_SCRIPT, *args],
        cwd=_REPO_ROOT, env=env, capture_output=True, text=True, timeout=120,
    )


def _db_value(db_path, key):
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def test_encrypt_script_exits_2_without_secret_key(tmp_path):
    db = tmp_path / "seed.db"
    _seed_script_db(db)
    result = _run_encrypt_script(db, "")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "APP_SECRET_KEY" in result.stdout
    # 没口令时绝不能动库
    assert _db_value(db, "llm.openai_api_key") == PLAINTEXT


def test_encrypt_script_dry_run_then_apply_is_idempotent(tmp_path, monkeypatch):
    db = tmp_path / "seed.db"
    _seed_script_db(db)

    dry = _run_encrypt_script(db, SECRET)
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert "预演" in dry.stdout
    assert _db_value(db, "llm.openai_api_key") == PLAINTEXT  # 默认不写库

    applied = _run_encrypt_script(db, SECRET, "--apply")
    assert applied.returncode == 0, applied.stdout + applied.stderr
    stored = _db_value(db, "llm.openai_api_key")
    assert stored.startswith("enc:v1:")
    # 与进程内实现同一把密钥可互解
    monkeypatch.setattr(settings, "app_secret_key", SECRET)
    assert secret_box.decrypt_value(stored) == PLAINTEXT
    # 非密钥键一字不动
    assert _db_value(db, "llm.provider") == "openai"

    again = _run_encrypt_script(db, SECRET, "--apply")
    assert again.returncode == 0
    assert _db_value(db, "llm.openai_api_key") == stored  # 幂等：不套第二层
    assert "待加密 0 个" in again.stdout
