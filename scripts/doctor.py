#!/usr/bin/env python3
"""Read-only environment check for local development and self-hosted installs."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


@dataclass
class Check:
    name: str
    status: str
    detail: str
    action: str = ""


def command_version(command: str, args: list[str]) -> str | None:
    executable = shutil.which(command)
    if not executable:
        return None
    try:
        result = subprocess.run([executable, *args], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    output = (result.stdout or result.stderr).strip().splitlines()
    return output[0] if output else None


def env_keys(path: Path) -> set[str]:
    keys: set[str] = set()
    if not path.exists():
        return keys
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        if key and key.replace("_", "").isalnum():
            keys.add(key)
    return keys


def check_file(relative: str, *, required: bool = True) -> Check:
    exists = (ROOT / relative).exists()
    if exists:
        return Check(relative, "ok", "存在")
    return Check(relative, "fail" if required else "warn", "缺少", f"确认 {relative} 已提交或按 README 生成")


def check_port(port: int) -> Check:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.25)
    try:
        result = sock.connect_ex(("127.0.0.1", port))
    except OSError:
        result = 1
    finally:
        sock.close()
    if result == 0:
        return Check(f"端口 {port}", "ok", "已有服务监听")
    return Check(f"端口 {port}", "info", "当前未监听", "运行 start-dev.bat 或 scripts/start-backend.cmd")


def check_health() -> Check:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/healthz", timeout=1.5) as response:
            return Check("后端健康检查", "ok" if 200 <= response.status < 300 else "warn", f"HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        return Check("后端健康检查", "warn", f"HTTP {exc.code}", "检查后端日志")
    except (urllib.error.URLError, TimeoutError, OSError):
        return Check("后端健康检查", "info", "后端尚未启动", "先启动后端再复查")


def run() -> int:
    parser = argparse.ArgumentParser(description="AI Novel Generator read-only environment doctor")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--strict", action="store_true", help="把 warning 也视为失败")
    args = parser.parse_args()

    checks: list[Check] = []
    py = sys.version_info
    checks.append(Check("Python", "ok" if (py.major, py.minor) >= (3, 11) else "fail", f"{py.major}.{py.minor}.{py.micro}", "使用 Python 3.11–3.13"))
    node = command_version("node", ["--version"])
    npm = command_version("npm", ["--version"])
    checks.append(Check("Node.js", "ok" if node else "fail", node or "未找到", "安装 Node 18+"))
    checks.append(Check("npm", "ok" if npm else "fail", npm or "未找到", "安装 npm"))

    for relative in ("backend/app/main.py", "backend/requirements.txt", "backend/.env.example", "frontend/package.json", "frontend/package-lock.json", "start-dev.bat"):
        checks.append(check_file(relative))

    backend_python = ROOT / "backend" / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    checks.append(Check("backend 虚拟环境", "ok" if backend_python.exists() else "warn", "已找到" if backend_python.exists() else "未找到", "在 backend 创建 venv 并安装 requirements.txt"))
    checks.append(Check("frontend 依赖", "ok" if (ROOT / "frontend/node_modules").is_dir() else "warn", "已安装" if (ROOT / "frontend/node_modules").is_dir() else "未安装", "在 frontend 执行 npm ci"))

    env_path = ROOT / "backend" / ".env"
    if not env_path.exists():
        checks.append(Check("backend/.env", "warn", "未创建，离线模板仍可启动", "复制 backend/.env.example 为 backend/.env"))
    else:
        keys = env_keys(env_path)
        checks.append(Check("backend/.env", "ok", "已创建，密钥内容不会被输出"))
        checks.append(Check("数据库配置", "ok" if "DATABASE_URL" in keys else "warn", "已声明" if "DATABASE_URL" in keys else "使用默认 SQLite", "需要时在 backend/.env 声明 DATABASE_URL"))

    db = ROOT / "backend" / "novel_dev.db"
    checks.append(Check("SQLite 数据库", "ok" if db.exists() else "info", "已存在" if db.exists() else "首次启动时创建"))
    checks.append(check_port(8000))
    checks.append(check_port(5173))
    checks.append(check_health())

    if args.json:
        print(json.dumps([asdict(item) for item in checks], ensure_ascii=False, indent=2))
    else:
        print("AI Novel Generator 环境自检（只读）")
        print("=" * 42)
        for item in checks:
            marker = {"ok": "PASS", "fail": "FAIL", "warn": "WARN", "info": "INFO"}[item.status]
            print(f"[{marker:4}] {item.name}: {item.detail}")
            if item.action and item.status in {"fail", "warn"}:
                print(f"       建议：{item.action}")
        failed = sum(item.status == "fail" for item in checks)
        warned = sum(item.status == "warn" for item in checks)
        print("=" * 42)
        print(f"结果：{len(checks)} 项检查，失败 {failed}，警告 {warned}")

    failed = any(item.status == "fail" for item in checks)
    warned = any(item.status == "warn" for item in checks)
    return 1 if failed or (args.strict and warned) else 0


if __name__ == "__main__":
    raise SystemExit(run())
