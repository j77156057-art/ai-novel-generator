# -*- coding: utf-8 -*-
"""登录门锁（阶段 A · T02）验收测试：独立复核「默认直通 + 白名单 + 会话 + 限流」。

口径来自架构定案（不是照抄实现）：

* 不设 ``APP_PASSWORD`` ⇒ 与没有这个中间件等价：``/api/*`` 不 401，登录页 503；
* ``is_public_path`` 三条白名单：PUBLIC_PATHS 恒放行；GET/HEAD 且非 ``/api`` 前缀且
  不在 ``PROTECTED_SHELL_PATHS`` 才走 SPA 壳放行；其余全拦；
* 端点：login / logout / session 的状态码与 cookie 属性；
* 会话：token_urlsafe(32)、TTL 12h、上限 8 淘汰最旧、登出服务端真删；
* 限流：同 IP 5 次/60s → 429 ``{"detail":"尝试过多，请稍后"}``；
* 弱口令（非空且 <8 字符）在构造 ``Settings`` 时就抛错。

⚠️ 不改既有断言，不改生产代码。本文件只在用例内用 ``monkeypatch.setattr(settings,
"app_password", ...)`` 切换「设了口令」的形态（``auth_enabled()`` 每次实时读
settings，无模块级缓存），fixture 结束时还原为默认空口令。
"""
from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings, settings  # noqa: E402
from app.main import app  # noqa: E402
from app.security import auth as auth_mod  # noqa: E402

#: 测试口令（≥8 字符，避免踩弱口令校验）。
PASSWORD = "correct-horse-9"
#: 统一 401 响应体（前端只解析 detail）。
UNAUTHORIZED = {"detail": "需要登录"}


@pytest.fixture(autouse=True)
def _clean_auth_state(monkeypatch):
    """每个用例：默认关闭门锁 + 清会话/限流计数；结束后原样清干净。"""
    auth_mod.clear_sessions()
    auth_mod.reset_login_failures()
    monkeypatch.setattr(settings, "app_password", "")
    yield
    auth_mod.clear_sessions()
    auth_mod.reset_login_failures()


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def locked_client(monkeypatch, client):
    """已启用门锁（设了 APP_PASSWORD）的客户端。"""
    monkeypatch.setattr(settings, "app_password", PASSWORD)
    return client


# ---------------------------------------------------------------------------
# 1) 默认（未设口令）等价性
# ---------------------------------------------------------------------------


def test_default_without_password_is_passthrough(client):
    """不设 APP_PASSWORD：/api 不拦、/docs 照旧、登录端点 503、logout 幂等 200。"""
    session = client.get("/api/auth/session")
    assert session.status_code == 200, session.text
    body = session.json()
    assert body["auth_enabled"] is False
    assert body["authenticated"] is True
    assert body["expires_at"] is None

    # 任意 /api 路径不因为中间件变 401（未注册路由仍是 404）
    unknown = client.get("/api/definitely-not-a-route-qa")
    assert unknown.status_code == 404, unknown.text

    # 运维面在默认形态下也不受影响
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/healthz").status_code == 200

    # 未启用登录时 /login 回 503，不能静默演成「谁都能登录」
    login = client.post("/api/auth/login", json={"password": PASSWORD})
    assert login.status_code == 503
    assert login.json() == {"detail": "未启用登录"}

    logout = client.post("/api/auth/logout")
    assert logout.status_code == 200
    assert logout.json() == {"ok": True}


def test_auth_enabled_tracks_settings():
    assert auth_mod.auth_enabled() is False
    settings.app_password = "abcdefgh"
    try:
        assert auth_mod.auth_enabled() is True
    finally:
        settings.app_password = ""


# ---------------------------------------------------------------------------
# 2) 白名单矩阵（is_public_path 三条）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path,method,expected",
    [
        # ① PUBLIC_PATHS：恒定放行（与请求方法无关）
        ("/healthz", "GET", True),
        ("/healthz", "POST", True),
        ("/api/auth/login", "POST", True),
        ("/api/auth/login", "GET", True),
        # ② SPA 壳 / 静态资源：GET/HEAD 且非 /api 前缀且不在受保护清单
        ("/", "GET", True),
        ("/login", "GET", True),
        ("/assets/index-abc123.js", "GET", True),
        ("/favicon.ico", "GET", True),
        ("/projects/3", "HEAD", True),
        # ③ SPA 壳的写方法不放行
        ("/", "POST", False),
        ("/projects/3", "DELETE", False),
        # ④ 运维面照旧要登录（即便不是 /api 前缀）
        ("/docs", "GET", False),
        ("/redoc", "GET", False),
        ("/openapi.json", "GET", False),
        ("/docs/oauth2-redirect", "GET", False),
        ("/health", "GET", False),
        # ⑤ 数据面：/api 前缀一律要登录
        ("/api", "GET", False),
        ("/api/", "GET", False),
        ("/api/projects", "GET", False),
        ("/api/auth/session", "GET", False),
        ("/api/auth/logout", "POST", False),
        ("/api/diagnostics/backup/download", "GET", False),
    ],
)
def test_is_public_path_matrix(path, method, expected):
    assert auth_mod.is_public_path(path, method) is expected, (path, method)


def test_is_public_path_default_method_is_get():
    assert auth_mod.is_public_path("/") is True
    assert auth_mod.is_public_path("/docs") is False


def test_whitelist_constants_are_exact():
    """白名单内容本身是契约：多一条等于把某个面匿名暴露出去。"""
    assert tuple(auth_mod.PUBLIC_PATHS) == ("/healthz", "/api/auth/login")
    assert tuple(auth_mod.PROTECTED_SHELL_PATHS) == (
        "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect", "/health",
    )
    assert auth_mod.SESSION_COOKIE == "novel_session"
    assert auth_mod.MAX_SESSIONS == 8


# ---------------------------------------------------------------------------
# 3) 中间件形态与门锁行为
# ---------------------------------------------------------------------------


def test_middleware_is_pure_asgi_not_base_http():
    """必须是纯 ASGI 中间件（BaseHTTPMiddleware 会掐断 SSE 流）。"""
    from starlette.middleware.base import BaseHTTPMiddleware

    assert not issubclass(auth_mod.AuthMiddleware, BaseHTTPMiddleware)
    assert any(m.cls is auth_mod.AuthMiddleware for m in app.user_middleware)


def test_locked_api_requires_session(locked_client):
    resp = locked_client.get("/api/auth/session")
    assert resp.status_code == 401
    assert resp.json() == UNAUTHORIZED

    # 未注册的 /api 路径也被门锁先拦住（不泄露路由是否存在）
    assert locked_client.get("/api/definitely-not-a-route-qa").status_code == 401

    # 运维面也拦
    for path in ("/docs", "/redoc", "/openapi.json", "/health"):
        assert locked_client.get(path).status_code == 401, path

    # 探针与 SPA 壳放行
    assert locked_client.get("/healthz").status_code == 200
    assert locked_client.get("/").status_code != 401
    assert locked_client.get("/assets/app.js").status_code != 401

    # CORS 预检（OPTIONS）不带 cookie，不得 401
    assert locked_client.options("/api/projects").status_code != 401


def test_login_sets_cookie_and_grants_access(monkeypatch, locked_client):
    wrong = locked_client.post("/api/auth/login", json={"password": "wrong-password"})
    assert wrong.status_code == 401
    assert wrong.json() == {"detail": "口令不对"}

    ok = locked_client.post("/api/auth/login", json={"password": PASSWORD})
    assert ok.status_code == 200, ok.text
    payload = ok.json()
    assert payload["ok"] is True and isinstance(payload["expires_at"], str)

    set_cookie = ok.headers.get("set-cookie", "")
    assert "novel_session=" in set_cookie
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()
    assert "path=/" in set_cookie.lower()

    # cookie 在 client 上生效后，会话端点 200 且标明已启用门锁
    session = locked_client.get("/api/auth/session")
    assert session.status_code == 200, session.text
    body = session.json()
    assert body["authenticated"] is True and body["auth_enabled"] is True
    assert isinstance(body["expires_at"], str)

    # 已有会话的请求不再被拦（未注册路由 = 404 而不是 401）
    assert locked_client.get("/api/definitely-not-a-route-qa").status_code == 404


def test_login_body_rejects_unknown_fields(locked_client):
    """StrictRequest：字段名拼错就是 422，不静默当成空口令。"""
    resp = locked_client.post("/api/auth/login", json={"passwrod": PASSWORD})
    assert resp.status_code == 422


def test_login_without_body_is_401_not_500(locked_client):
    resp = locked_client.post("/api/auth/login", json={})
    assert resp.status_code == 401
    assert resp.json() == {"detail": "口令不对"}


def test_logout_revokes_session_server_side(locked_client):
    assert locked_client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
    token = locked_client.cookies.get("novel_session")
    assert token and auth_mod.get_session(token) is not None

    out = locked_client.post("/api/auth/logout")
    assert out.status_code == 200
    assert out.json() == {"ok": True}
    cookie_header = out.headers.get("set-cookie", "")
    assert "novel_session=" in cookie_header
    assert "max-age=0" in cookie_header.lower()

    # 服务端记录真的删了（不是只清了浏览器 cookie）
    assert auth_mod.get_session(token) is None

    # 重放旧 token 依旧 401
    replay = TestClient(app).get("/api/auth/session", cookies={"novel_session": token})
    assert replay.status_code == 401


def test_cookie_header_parses_token_among_others(locked_client):
    """Cookie 头里混着别的 cookie 也要能取到 token。"""
    locked_client.post("/api/auth/login", json={"password": PASSWORD})
    token = locked_client.cookies.get("novel_session")
    fresh = TestClient(app)
    resp = fresh.get(
        "/api/auth/session",
        cookies={"theme": "dark", "novel_session": token, "x": "1"},
    )
    assert resp.status_code == 200


def test_rate_limit_after_five_failures(monkeypatch, locked_client):
    attacker_ip = {"x-forwarded-for": "203.0.113.9"}
    for _ in range(auth_mod.LOGIN_MAX_ATTEMPTS):
        resp = locked_client.post(
            "/api/auth/login", json={"password": "wrong-password"}, headers=attacker_ip
        )
        assert resp.status_code == 401

    # 第 6 次：即便口令正确也先撞 429（限流在比对之前）
    blocked = locked_client.post(
        "/api/auth/login", json={"password": PASSWORD}, headers=attacker_ip
    )
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "尝试过多，请稍后"}

    # 另一个 IP 不受牵连
    other = locked_client.post(
        "/api/auth/login",
        json={"password": PASSWORD},
        headers={"x-forwarded-for": "203.0.113.10"},
    )
    assert other.status_code == 200


def test_successful_login_clears_failures(locked_client):
    ip = {"x-forwarded-for": "203.0.113.20"}
    for _ in range(2):
        assert locked_client.post(
            "/api/auth/login", json={"password": "nope-nope"}, headers=ip
        ).status_code == 401
    assert locked_client.post("/api/auth/login", json={"password": PASSWORD}, headers=ip).status_code == 200
    assert auth_mod.login_allowed("203.0.113.20") is True


# ---------------------------------------------------------------------------
# 4) 会话本体（TTL / 上限 / token 强度）
# ---------------------------------------------------------------------------


def test_session_token_shape_and_ttl(monkeypatch):
    monkeypatch.setattr(settings, "app_session_ttl_hours", 12)
    token, expires_at = auth_mod.create_session(ip="10.0.0.1", now=1000.0)
    assert len(token) >= 43  # token_urlsafe(32) 约 43 字符
    assert expires_at == pytest.approx(1000.0 + 12 * 3600.0)
    assert auth_mod.get_session(token, now=1000.0 + 11 * 3600.0) is not None
    assert auth_mod.get_session(token, now=expires_at) is None
    # 过期项被顺手清掉
    assert auth_mod.active_session_count(now=expires_at + 1) == 0


def test_session_capacity_evicts_oldest():
    tokens = []
    for i in range(auth_mod.MAX_SESSIONS + 2):
        token, _ = auth_mod.create_session(now=1000.0 + i)
        tokens.append(token)
    assert auth_mod.active_session_count(now=1000.0 + 10) == auth_mod.MAX_SESSIONS
    assert auth_mod.get_session(tokens[0], now=1000.0 + 10) is None
    assert auth_mod.get_session(tokens[1], now=1000.0 + 10) is None
    assert auth_mod.get_session(tokens[-1], now=1000.0 + 10) is not None


def test_tokens_are_unique_and_not_guessable():
    tokens = {auth_mod.create_session(now=1000.0 + i)[0] for i in range(5)}
    assert len(tokens) == 5
    assert all(len(t) >= 43 and " " not in t for t in tokens)


def test_revoke_session_reports_whether_removed():
    token, _ = auth_mod.create_session()
    assert auth_mod.revoke_session(token) is True
    assert auth_mod.revoke_session(token) is False
    assert auth_mod.revoke_session("") is False


def test_bad_session_ttl_falls_back_to_12h(monkeypatch):
    for bad in ("abc", 0, -3, None):
        monkeypatch.setattr(settings, "app_session_ttl_hours", bad)
        assert auth_mod.session_ttl_seconds() == 12 * 3600.0


# ---------------------------------------------------------------------------
# 5) 口令校验与弱口令 fail-fast
# ---------------------------------------------------------------------------


def test_verify_password_is_false_when_disabled():
    assert auth_mod.verify_password("") is False
    assert auth_mod.verify_password("anything") is False


def test_weak_password_fails_settings_construction():
    with pytest.raises(Exception) as caught:
        Settings(_env_file=None, app_password="1234567")
    assert "APP_PASSWORD" in str(caught.value)

    # 8 字符是最低线；留空 = 不启用
    assert Settings(_env_file=None, app_password="12345678").app_password == "12345678"
    assert Settings(_env_file=None, app_password="").app_password == ""
    assert Settings(_env_file=None, app_secret_key="").app_secret_key == ""
