# -*- coding: utf-8 -*-
"""同源托管前端构建产物（单容器交付用）。

私有化交付里不想再养一个 nginx：前端 `vite build` 的产物由后端同一个进程发出去，
浏览器眼里只有一个来源（cookie 天然同源，不需要 CORS、不需要管 SameSite=None）。

挂载规则（`mount_spa`）：

- **只在前端产物目录真的存在时注册**，否则什么都不做——开发时（Vite dev :5173
  代理 /api）与只跑后端的部署完全不受影响。
- catch-all 是 `GET /{full_path:path}`，**必须最后注册**（`main.py` 里放在最后一个
  `include_router` 之后），否则会抢在具体路由前面把 `/api/...` 吃掉。
- `full_path` 以 `api/` 开头 → 404 `{"detail": "接口不存在"}`（不是文件也不是首页；
  把 `/api/typo` 变成 200 的 index.html 会让前端拿到一坨 HTML 去 JSON.parse）。
- 其余：命中 dist 里的真实文件就发它；否则回 `index.html`（history 模式路由）。
- 目录穿越（`../`）在 `Path.resolve()` 之后校验仍在本目录内——`full_path` 可能带
  `%2e%2e`，不做这一步等于把整个磁盘开放下载。
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response

from app.config import REPO_ROOT, settings

_log = logging.getLogger(__name__)

#: 默认产物目录（仓库根 frontend/dist）。
DEFAULT_DIST_DIR = REPO_ROOT / "frontend" / "dist"


def resolve_dist_dir(dist_dir: Path | str | None = None, fallback: Path | str | None = None) -> Path:
    """解析前端产物目录：显式参数 > `STATIC_DIR` > `frontend/dist`。

    相对路径按仓库根（`REPO_ROOT`）解析，与 `SEED_DIR` 同口径——不依赖进程的
    启动目录（从仓库根启动和 `cd backend` 启动必须落到同一个地方）。
    """
    configured = dist_dir if dist_dir else str(getattr(settings, "static_dir", "") or "")
    if not configured:
        configured = fallback if fallback else DEFAULT_DIST_DIR
    path = Path(configured)
    return path if path.is_absolute() else (REPO_ROOT / path)


def mount_spa(app: FastAPI, dist_dir: Path | str | None = None) -> bool:
    """把前端产物挂到 `app` 上；返回是否真的挂上了。

    Args:
        app: FastAPI 应用（必须在所有 `include_router` 之后调用）。
        dist_dir: 产物目录；留空读 `STATIC_DIR`，再留空用仓库根 `frontend/dist`。

    Returns:
        True = 已注册 catch-all；False = 目录/首页不存在，未注册任何东西。
    """
    directory = resolve_dist_dir(dist_dir)
    index_file = directory / "index.html"
    if not directory.is_dir() or not index_file.is_file():
        _log.info("event=spa.mount skipped path=%s reason=no_index", directory)
        return False
    root = directory.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str) -> Response:  # noqa: D401 - 路由函数
        """静态文件优先，其次 index.html；`api/` 前缀一律 404。"""
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="接口不存在")
        candidate_path = full_path.lstrip("/")
        if candidate_path:
            candidate = (root / candidate_path).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                raise HTTPException(status_code=404, detail="资源不存在") from None
            if candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(index_file)

    return True
