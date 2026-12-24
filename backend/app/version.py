# -*- coding: utf-8 -*-
"""版本号与构建标识（阶段 A · 私有化交付）。

两个来源，优先级固定：

- ``version``：仓库根 ``VERSION`` 文件（缺文件 / 读失败 / 内容为空 → ``"0.0.0"``）。
- ``build_id``：环境变量 ``BUILD_ID``（容器构建时注入）→ 回落
  ``git rev-parse --short HEAD`` → 再回落 ``"unknown"``（镜像里既没有 BUILD_ID
  也没有 git 时唯一诚实的答案）。

为什么 build_id 值得单独存在：容器镜像里的文件 mtime 是**构建时间**，
`/healthz` 老的 `started_at >= build_time` 判据在镜像里不再说明「进程跑的是不是
当前代码」（见 ``app/health.py`` 模块 docstring 的已知边界）。构建产物里带来的
build id 才是可比的——部署方拿它和 `docker image inspect` 的构建参数对一眼即可。

缓存策略：git 子进程只在进程内查一次（`/healthz` 是高频探针，每次都 fork 太贵）；
但缓存的 key 带上仓库路径 / 环境变量值，这样测试 monkeypatch
`os.environ["BUILD_ID"]` 或 `VERSION_FILE` 时不会读到旧值。
"""
from __future__ import annotations

import os
import subprocess
from functools import lru_cache
from pathlib import Path

from app.config import REPO_ROOT, settings

#: 版本号文件；测试可替换本属性后再调 `read_version()`。
VERSION_FILE = REPO_ROOT / "VERSION"
#: 兜底版本号（VERSION 缺失时）。
DEFAULT_VERSION = "0.0.0"
#: 兜底构建标识（既无 BUILD_ID 也无 git）。
UNKNOWN_BUILD_ID = "unknown"


@lru_cache(maxsize=8)
def _read_version_file(path_text: str) -> tuple[str, str]:
    """读 VERSION 文件，返回 ``(版本号, 来源)``，来源 ∈ ``{"file", "default"}``。"""
    try:
        text = Path(path_text).read_text(encoding="utf-8").strip()
    except OSError:
        return DEFAULT_VERSION, "default"
    if not text:
        return DEFAULT_VERSION, "default"
    return text, "file"


def read_version_with_source() -> tuple[str, str]:
    """返回 ``(版本号, 来源)``；来源是 ``"file"``（读到 VERSION）或 ``"default"``。"""
    return _read_version_file(str(VERSION_FILE))


def read_version() -> str:
    """仓库版本号；VERSION 缺失时返回 ``"0.0.0"``。"""
    return read_version_with_source()[0]


@lru_cache(maxsize=4)
def _git_short_sha(repo_root: str) -> str:
    """``git rev-parse --short HEAD``；git 不可用 / 非仓库 / 超时都返回空串。"""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root or None,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    return (result.stdout or "").strip()


def resolve_build_id() -> str:
    """构建标识：env ``BUILD_ID`` → git 短 sha → ``"unknown"``。"""
    env_value = str(os.environ.get("BUILD_ID") or "").strip()
    if not env_value:
        env_value = str(getattr(settings, "build_id", "") or "").strip()
    if env_value:
        return env_value
    sha = _git_short_sha(str(REPO_ROOT))
    return sha or UNKNOWN_BUILD_ID
