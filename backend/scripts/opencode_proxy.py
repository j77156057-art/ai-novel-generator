# -*- coding: utf-8 -*-
"""opencode go ↔ 标准 OpenAI 的本地转发代理（给 Trae 这类不能加自定义请求头的客户端用）。

## 为什么需要它

opencode go 的端点要求两个 Trae 不会自动发送的东西：

- `x-opencode-session: <任意稳定串>`（缺失直接 400 MissingSessionID）；
- 浏览器风格 `User-Agent`（urllib 默认 UA 会被 Cloudflare 拦成 403）。

Trae 的「自定义模型」只认标准 OpenAI 协议（Base URL + Key），发不出这两个头，
所以在本机起一个只做转发的小代理，由它补头；Trae 只要把 Base URL 指到
`http://127.0.0.1:8849/v1` 即可。

## 用法

    # 在 backend 目录（用项目 venv 的 python 即可，纯标准库）
    .\\venv\\Scripts\\python.exe scripts\\opencode_proxy.py

    # 可选环境变量
    #   OC_PROXY_PORT=8849        监听端口（只绑 127.0.0.1）
    #   OC_API_KEY=oc_sk-...      代理侧统一注入 key（不给就用客户端传来的 Bearer）
    #   OC_SESSION_ID=novel-trae  固定 session（默认每个进程随机生成一个）
    #   OC_FORCE_THINKING_OFF=1   请求里没有 thinking 字段时补 {"type":"disabled"}

Trae 里新增自定义模型：

    名称          deepseek-v4.1-flash (opencode)
    Base URL      http://127.0.0.1:8849/v1
    API Key       oc_sk-...
    模型 ID       deepseek-v4.1-flash

## 边界

- 只监听 127.0.0.1；不记录请求体与 key（日志只留方法、路径、状态码）。
- 只转发 `/v1/models` 与 `/v1/chat/completions`；其它路径 404，避免被当成通用代理。
- 流式响应原样透传；非流式按 Content-Length 返回。
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

#: 上游根（不含 /v1）：客户端请求 /v1/... 原样拼在后面。
UPSTREAM = "https://opencode.ai/inference/go/openai"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
ALLOWED_PATHS = {"/v1/models", "/v1/chat/completions"}
SESSION_ID = os.environ.get("OC_SESSION_ID") or f"novel-trae-{uuid.uuid4().hex}"
FORCE_THINKING_OFF = os.environ.get("OC_FORCE_THINKING_OFF", "") == "1"
ENV_KEY = os.environ.get("OC_API_KEY", "").strip()


def _log(line: str) -> None:
    """pythonw（无控制台）下 sys.stderr 可能为 None，静默跳过。"""
    try:
        if sys.stderr is not None:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        _log("[opencode-proxy] " + (fmt % args))

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length > 0 else b""

    def _forward(self, method: str, path: str, body: bytes) -> None:
        key = ENV_KEY or (self.headers.get("Authorization") or "").strip()
        if not key:
            self._send_json(401, {"error": "缺少 Authorization: Bearer <oc_sk-...>"})
            return
        if not key.lower().startswith("bearer "):
            key = f"Bearer {key}"

        if FORCE_THINKING_OFF and body:
            try:
                payload = json.loads(body)
            except ValueError:
                payload = None
            if isinstance(payload, dict) and "thinking" not in payload:
                payload["thinking"] = {"type": "disabled"}
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        req = urllib.request.Request(
            f"{UPSTREAM}{path}", data=body or None, method=method
        )
        req.add_header("Authorization", key)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", self.headers.get("Accept") or "*/*")
        req.add_header("User-Agent", BROWSER_UA)
        req.add_header("x-opencode-session", self.headers.get("x-opencode-session") or SESSION_ID)

        try:
            upstream = urllib.request.urlopen(req, timeout=600)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {"error": raw.decode("utf-8", "replace")[:800]}
            self._send_json(exc.code, payload)
            return
        except Exception as exc:  # noqa: BLE001
            self._send_json(502, {"error": f"转发失败：{type(exc).__name__}: {exc}"})
            return

        content_type = upstream.headers.get("Content-Type", "application/json")
        is_stream = "text/event-stream" in content_type
        if is_stream:
            # 流式：不设 Content-Length，靠关闭连接结束响应（SSE 客户端都认）。
            self.close_connection = True
            self.send_response(upstream.status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                while True:
                    chunk = upstream.read(4096)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            finally:
                upstream.close()
            return

        payload = upstream.read()
        self.send_response(upstream.status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
        upstream.close()

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path not in ALLOWED_PATHS:
            self._send_json(404, {"error": f"不转发 {path}；只支持 {sorted(ALLOWED_PATHS)}"})
            return
        self._forward("GET", path, b"")

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path not in ALLOWED_PATHS:
            self._send_json(404, {"error": f"不转发 {path}；只支持 {sorted(ALLOWED_PATHS)}"})
            return
        self._forward("POST", path, self._read_body())


def main() -> None:
    port = int(os.environ.get("OC_PROXY_PORT") or 8849)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if sys.stdout is not None:
        print(
            f"opencode proxy: http://127.0.0.1:{port}/v1  "
            f"(session={SESSION_ID}, env_key={'yes' if ENV_KEY else 'no'})",
            flush=True,
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
