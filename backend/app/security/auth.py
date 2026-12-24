# -*- coding: utf-8 -*-
"""登录门锁：口令校验 + 进程内会话 + 纯 ASGI 鉴权中间件。

设计要点（每条都是踩过/权衡过的，改动前先读）：

* **纯 ASGI 中间件，不用 `BaseHTTPMiddleware`**：后者会把响应重新包一层
  `StreamingResponse` 并接管 `receive`，与 SSE 端点（`routers/assistant.py`
  的流式问答、`routers/drafts.py` 的流式补全）抢同一份消息队列，会把流掐断。
  这里只做「放行 or 401」，不碰响应体。
* **始终注册、默认直通**：`__call__` 第一行就是 `if not auth_enabled()`，
  不读 body、不改 scope。不设 `APP_PASSWORD` 时行为与没有这个中间件逐字节等价
  （5510 条既有断言按原样跑）。
* **白名单三条**（`is_public_path`，见下）：
  1. `/healthz`（探针要能匿名判活）与 `/api/auth/login`（登录入口本身）—— 恒定放行；
  2. `OPTIONS` 任意路径 —— CORS 预检不带 cookie；
  3. **SPA 壳与静态资源**（`GET`/`HEAD` 且路径不以 `/api/` 开头）—— 同源托管下
     index.html / assets 也在本进程后面，不放行它，浏览器连登录页都加载不出来
     （`LoginView` 永远没机会跑）。壳子里没有任何业务数据，**数据仍然全部在
     `/api/*` 后面要登录**。
  但**运维面照旧要登录**：`/docs`、`/redoc`、`/openapi.json`、
  `/docs/oauth2-redirect`、`/health`（`PROTECTED_SHELL_PATHS`）——完整的接口清单
  与内部存活探针不该匿名可见，即便它们不是 `/api/` 前缀。
* **会话在进程内**：`dict[token, SessionRecord]` + `threading.Lock`。单进程
  单 worker 的私有化部署够用；多 worker 需要粘性会话或换共享存储
  （见 docs/DEPLOY.md「已知边界」）。
* **口令比较不泄露时间信息**：两侧各做一次 sha256 再 `hmac.compare_digest`
  （长度不同也常数时间）。
* **登录失败限流**：每 IP 60 秒内 5 次失败后直接 429，不再比对口令。
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Mapping

from starlette.responses import JSONResponse

from app.config import settings

_log = logging.getLogger(__name__)

#: 会话 cookie 名。改它等于让所有已登录会话立刻失效。
SESSION_COOKIE = "novel_session"

#: 最多同时保留几条会话（超出淘汰最旧——多开几个标签页够用，不无限涨内存）。
MAX_SESSIONS = 8

#: 单 IP 窗口内允许的失败次数与窗口长度（秒）。
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 60.0

#: 恒定放行的路径（**只此两条**，与请求方法无关，见模块 docstring 第 1 条）。
PUBLIC_PATHS = ("/healthz", "/api/auth/login")

#: 走 SPA 壳放行、但**必须**留在门锁后面的路径（运维面，见 docstring 第 3 条）。
#: 单列成常量而不是散在条件里：漏一个就是把接口清单或内部探针匿名暴露出去。
PROTECTED_SHELL_PATHS = (
    "/docs",
    "/redoc",
    "/openapi.json",
    "/docs/oauth2-redirect",
    "/health",
)

#: 只有这些方法能走「SPA 壳」放行（写操作一律不过去）。
SHELL_METHODS = ("GET", "HEAD")

#: 未登录时统一的失败响应体（`frontend/src/api/client.ts` 只解析 `detail`）。
UNAUTHORIZED_DETAIL = "需要登录"


@dataclass(frozen=True)
class SessionRecord:
    """一条已登录会话（token 本身是 dict 的 key，不重复存）。"""

    created_at: float
    expires_at: float
    ip: str = ""


_sessions: dict[str, SessionRecord] = {}
_sessions_lock = threading.Lock()

#: ip → 最近失败时间戳列表（滑动窗口，读时顺手裁剪）。
_failures: dict[str, list[float]] = {}
_failures_lock = threading.Lock()


# ---------------------------------------------------------------------------
# 开关与口令
# ---------------------------------------------------------------------------


def auth_enabled() -> bool:
    """是否启用登录门锁（= APP_PASSWORD 非空）。"""
    return bool(str(getattr(settings, "app_password", "") or ""))


def session_ttl_seconds() -> float:
    """会话有效期（秒）。非法/非正数回落 12 小时（不因为一个脏值锁死所有人）。"""
    raw = getattr(settings, "app_session_ttl_hours", 12)
    try:
        hours = float(raw)
    except (TypeError, ValueError):
        hours = 12.0
    if hours <= 0:
        hours = 12.0
    return hours * 3600.0


def verify_password(password: str) -> bool:
    """口令比对：两侧 sha256 后 `compare_digest`（长度不等也不泄露时间）。"""
    expected = str(getattr(settings, "app_password", "") or "")
    if not expected:
        return False
    given = hashlib.sha256(str(password or "").encode("utf-8")).digest()
    want = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(given, want)


# ---------------------------------------------------------------------------
# 会话存储
# ---------------------------------------------------------------------------


def _purge_expired_locked(now: float) -> None:
    for token in [t for t, rec in _sessions.items() if rec.expires_at <= now]:
        _sessions.pop(token, None)


def _evict_oldest_locked(count: int) -> int:
    """淘汰 `count` 条最旧会话，返回实际淘汰条数。"""
    removed = 0
    for token, _rec in sorted(_sessions.items(), key=lambda item: item[1].created_at)[:max(count, 0)]:
        _sessions.pop(token, None)
        removed += 1
    return removed


def create_session(ip: str = "", now: float | None = None) -> tuple[str, float]:
    """新建一条会话，返回 ``(token, expires_at_epoch)``。"""
    ts = time.time() if now is None else float(now)
    token = secrets.token_urlsafe(32)
    expires_at = ts + session_ttl_seconds()
    with _sessions_lock:
        _purge_expired_locked(ts)
        if len(_sessions) >= MAX_SESSIONS:
            _evict_oldest_locked(len(_sessions) - MAX_SESSIONS + 1)
        _sessions[token] = SessionRecord(created_at=ts, expires_at=expires_at, ip=str(ip or ""))
    return token, expires_at


def get_session(token: str, now: float | None = None) -> SessionRecord | None:
    """取会话；不存在 / 已过期返回 ``None``（顺带清掉过期项）。"""
    if not token:
        return None
    ts = time.time() if now is None else float(now)
    with _sessions_lock:
        record = _sessions.get(token)
        if record is None:
            return None
        if record.expires_at <= ts:
            _sessions.pop(token, None)
            return None
        return record


def revoke_session(token: str) -> bool:
    """作废一条会话（登出）。返回是否真的删掉了一条。"""
    if not token:
        return False
    with _sessions_lock:
        return _sessions.pop(token, None) is not None


def clear_sessions() -> int:
    """清空全部会话（停用门锁 / 测试用），返回清掉的条数。"""
    with _sessions_lock:
        count = len(_sessions)
        _sessions.clear()
    return count


def active_session_count(now: float | None = None) -> int:
    """当前有效会话条数（先把过期的清掉再数）。"""
    ts = time.time() if now is None else float(now)
    with _sessions_lock:
        _purge_expired_locked(ts)
        return len(_sessions)


# ---------------------------------------------------------------------------
# 登录失败限流（按 IP 滑动窗口）
# ---------------------------------------------------------------------------


def _ip_key(ip: str) -> str:
    return str(ip or "").strip() or "-"


def _prune_failures_locked(ip: str, now: float) -> list[float]:
    key = _ip_key(ip)
    hits = [t for t in _failures.get(key, []) if now - t < LOGIN_WINDOW_SECONDS]
    if hits:
        _failures[key] = hits
    else:
        _failures.pop(key, None)
    return hits


def login_allowed(ip: str, now: float | None = None) -> bool:
    """这个 IP 现在还能不能尝试登录。"""
    ts = time.time() if now is None else float(now)
    with _failures_lock:
        return len(_prune_failures_locked(ip, ts)) < LOGIN_MAX_ATTEMPTS


def note_login_failure(ip: str, now: float | None = None) -> None:
    """记一次失败（窗口内累积到阈值就会 429）。"""
    ts = time.time() if now is None else float(now)
    key = _ip_key(ip)
    with _failures_lock:
        hits = _prune_failures_locked(ip, ts)
        hits.append(ts)
        _failures[key] = hits


def clear_login_failures(ip: str) -> None:
    """登录成功后清掉该 IP 的失败记录。"""
    with _failures_lock:
        _failures.pop(_ip_key(ip), None)


def reset_login_failures() -> None:
    """清空所有 IP 的失败记录（测试 / 运维排查用）。"""
    with _failures_lock:
        _failures.clear()


# ---------------------------------------------------------------------------
# 中间件
# ---------------------------------------------------------------------------


def is_public_path(path: str, method: str = "GET") -> bool:
    """这个请求是否**不需要登录**（白名单三条，见模块 docstring）。

    Args:
        path: 请求路径（`scope["path"]`）。
        method: HTTP 方法；默认 `GET` 便于单独判路径时不传。

    Returns:
        True = 放行；False = 走会话校验（没有有效会话就 401）。
    """
    target = str(path or "")
    # 1) 恒定放行：探针与登录入口
    if target in PUBLIC_PATHS:
        return True
    # 3) SPA 壳与静态资源：只放 GET/HEAD，且不碰 `/api`（数据面）与运维面
    verb = str(method or "GET").upper()
    if verb not in SHELL_METHODS:
        return False
    if target == "/api" or target.startswith("/api/"):
        return False
    return target not in PROTECTED_SHELL_PATHS


def token_from_cookies(cookies: Mapping[str, Any] | None) -> str:
    """从 cookie 映射里取会话 token（缺失返回空串）。"""
    if not cookies:
        return ""
    value = cookies.get(SESSION_COOKIE)
    return str(value or "")


def _header(scope: dict[str, Any], name: bytes) -> bytes:
    """从 ASGI scope 的 headers 里取第一条同名头（value 为空时返回 b""）。"""
    for key, value in scope.get("headers") or []:
        if key == name:
            return value
    return b""


def _token_from_cookie_header(raw: bytes) -> str:
    """从原始 `Cookie:` 头里抠出会话 token（不引依赖，手写够稳）。"""
    if not raw:
        return ""
    try:
        text = raw.decode("latin-1")
    except (UnicodeDecodeError, AttributeError):
        return ""
    for chunk in text.split(";"):
        name, _, value = chunk.strip().partition("=")
        if name.strip() == SESSION_COOKIE:
            return value.strip().strip('"')
    return ""


class AuthMiddleware:
    """纯 ASGI 鉴权中间件：未登录一律 401 `{"detail": "需要登录"}`。

    只判断「放行还是拦」，不读请求体、不改响应体——这是它与 SSE 能共存的前提。
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        # 默认直通：不设 APP_PASSWORD 时零副作用（第一行，先于任何 scope 读取）。
        if not auth_enabled():
            return await self.app(scope, receive, send)
        # lifespan / websocket 等非 HTTP 作用域不走本门锁。
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        method = str(scope.get("method") or "").upper()
        path = str(scope.get("path") or "")
        # CORS 预检不带 cookie，恒放行；其余看白名单三条（见模块 docstring）。
        if method == "OPTIONS" or is_public_path(path, method):
            return await self.app(scope, receive, send)
        token = _token_from_cookie_header(_header(scope, b"cookie"))
        if token and get_session(token) is not None:
            return await self.app(scope, receive, send)
        response = JSONResponse({"detail": UNAUTHORIZED_DETAIL}, status_code=401)
        await response(scope, receive, send)
