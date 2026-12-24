# -*- coding: utf-8 -*-
"""口令登录的三个端点：`/api/auth/login`、`/api/auth/logout`、`/api/auth/session`。

会话本体在 `app/security/auth.py`（进程内 dict + 锁）；这里只管 HTTP 表面：
cookie 下发与清除、限流、审计日志（**不记口令**）、以及失败响应体统一成
`{"detail": "<中文短句>"}`（前端 `api/client.ts` 只解析 `detail`）。

默认（不设 `APP_PASSWORD`）不启用：`/login` 回 503 而不是 200，
避免把「没设口令」静默演成「谁都能登录」。
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app.config import settings
from app.schemas import StrictRequest
from app.security import auth as auth_mod

router = APIRouter(prefix="/api/auth", tags=["auth"])
_log = logging.getLogger(__name__)


class LoginIn(StrictRequest):
    """登录请求体（`extra="forbid"`：字段名拼错就是 422，不静默失效）。"""

    password: str = ""


def _iso(ts: float) -> str:
    """epoch → 带时区的 ISO 时间（秒精度，前端只展示不比较）。"""
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def client_ip(request: Request) -> str:
    """限流按这个键分桶。反代后面取 X-Forwarded-For 第一段，否则看 peer。"""
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if forwarded:
        return forwarded
    client = request.client
    return str(getattr(client, "host", "") or "")


def _cookie_secure(request: Request) -> bool:
    """是否给 cookie 带 `Secure`：显式配置为真，或本次请求本身就是 https。"""
    if bool(getattr(settings, "app_cookie_secure", False)):
        return True
    if str(getattr(getattr(request, "url", None), "scheme", "") or "") == "https":
        return True
    return (request.headers.get("x-forwarded-proto") or "").strip().lower() == "https"


@router.post("/login")
def login(body: LoginIn, request: Request) -> Response:
    """口令换会话 cookie。401 口令不对 / 429 试太多 / 503 未启用登录。"""
    if not auth_mod.auth_enabled():
        raise HTTPException(status_code=503, detail="未启用登录")
    ip = client_ip(request)
    if not auth_mod.login_allowed(ip):
        _log.warning("event=auth.login_ratelimited ip=%s", ip)
        raise HTTPException(status_code=429, detail="尝试过多，请稍后")
    if not auth_mod.verify_password(body.password):
        auth_mod.note_login_failure(ip)
        # 审计：只记 ip 与失败事实，**绝不**记口令本身（日志会被收集/截图）。
        _log.warning("event=auth.login.failed ip=%s", ip)
        raise HTTPException(status_code=401, detail="口令不对")
    auth_mod.clear_login_failures(ip)
    token, expires_at = auth_mod.create_session(ip=ip)
    max_age = max(int(expires_at - time.time()), 1)
    _log.info(
        "event=auth.login ip=%s pgid=%s expires_at=%s",
        ip, getattr(request.client, "port", None), _iso(expires_at),
    )
    response = JSONResponse({"ok": True, "expires_at": _iso(expires_at)})
    response.set_cookie(
        key=auth_mod.SESSION_COOKIE,
        value=token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
        path="/",
    )
    return response


@router.post("/logout")
def logout(request: Request) -> Response:
    """登出：服务端**真删**会话记录 + 清 cookie（只清 cookie 等于没退）。"""
    token = auth_mod.token_from_cookies(request.cookies)
    revoked = auth_mod.revoke_session(token)
    if revoked:
        _log.info("event=auth.logout ip=%s", client_ip(request))
    response = JSONResponse({"ok": True})
    response.delete_cookie(
        key=auth_mod.SESSION_COOKIE,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
    )
    return response


@router.get("/session")
def session(request: Request) -> dict:
    """当前会话状态。

    未登录由中间件直接 401（本路径不在白名单），所以能走到这里
    要么是已登录，要么是根本没启用门锁（此时回 `auth_enabled: false`，
    前端据此不去跳登录页）。
    """
    if not auth_mod.auth_enabled():
        return {"authenticated": True, "auth_enabled": False, "expires_at": None}
    token = auth_mod.token_from_cookies(request.cookies)
    record = auth_mod.get_session(token)
    if record is None:
        # 中间件已经拦过一次；直接调函数（测试 / 内部调用）时的兜底。
        raise HTTPException(status_code=401, detail=auth_mod.UNAUTHORIZED_DETAIL)
    return {
        "authenticated": True,
        "auth_enabled": True,
        "expires_at": _iso(record.expires_at),
    }
