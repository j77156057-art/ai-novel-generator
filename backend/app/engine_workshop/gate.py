# -*- coding: utf-8 -*-
"""引擎工坊门禁：只信任真实命令退出码 + 定向测试输出，不接受执行器/模型自报通过。

- 后端改动：在 worktree 里跑真实 pytest（模式包/旧文游局回归 + 新增定向测试），
  强制隔离 `DATABASE_URL` / `MODE_PACK_DIR` / `ENGINE_WORKSHOP_DIR` / `PYTEST_DEBUG_TEMPROOT`。
- 前端改动：在 worktree 里（临时挂 node_modules junction）跑 `vue-tsc --noEmit`
  + 模式包相关 Vitest + 新增定向测试。
- 所有输出截断、去 ANSI；service 存盘前会把绝对路径替换为占位符。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from app.engine_workshop.git_ops import ensure_node_modules_link, remove_node_modules_link
from app.engine_workshop.policy import (
    gate_profiles_for_changes, is_backend_new_test, is_frontend_new_test,
)

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _clean(text: str) -> str:
    return _ANSI_RE.sub("", str(text or "")).replace("\r\n", "\n").replace("\r", "\n")


def _tail(text: str, limit: int = 3000) -> str:
    clean = _clean(text).strip()
    if len(clean) <= limit:
        return clean
    return "…（前文省略）\n" + clean[-limit:]


def _summary_line(output: str) -> str:
    lines = [ln.strip() for ln in _clean(output).splitlines() if ln.strip()]
    count_re = re.compile(r"\b\d+\s+(?:passed|failed|errors?|skipped|deselected|tests?)\b", re.IGNORECASE)
    for line in reversed(lines):
        low = line.lower()
        if count_re.search(line) and not low.startswith(("warning", "warnings", "docs:")):
            # 跳过 vitest 的 Test Files 行时优先取 Tests 行；当前顺序里 Tests 在后，先命中即返回。
            return line[:240]
        if any(token in low for token in ("built in", "no test files")):
            return line[:240]
    return lines[-1][:240] if lines else ""


class RealGateRunner:
    """默认真实门禁执行器（可注入 Python 解释器 / 前端依赖目录 / node 可执行文件）。"""

    def __init__(self, *, deps_root: Path | None = None,
                 backend_timeout: int = 300, frontend_timeout: int = 240,
                 node_executable: str | None = None):
        self.deps_root = Path(deps_root).resolve() if deps_root else Path(__file__).resolve().parents[3]
        self.backend_timeout = int(backend_timeout)
        self.frontend_timeout = int(frontend_timeout)
        self.node_executable = node_executable

    def _run(self, cmd: list[str], *, cwd: Path, env: dict[str, str], timeout: int,
             name: str, display: str) -> tuple[dict[str, Any], str]:
        started = time.monotonic()
        try:
            proc = subprocess.run(
                cmd, cwd=str(cwd), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout,
            )
            duration_ms = int((time.monotonic() - started) * 1000)
            combined = _clean((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else ""))
            ok = proc.returncode == 0
            summary = _summary_line(combined) or (
                "命令通过" if ok else f"命令退出码 {proc.returncode}"
            )
            check = {
                "name": name, "ok": ok, "exit_code": proc.returncode,
                "summary": summary[:260], "duration_ms": duration_ms,
                "tail": _tail(combined, 3000), "command": display,
            }
            return check, combined
        except subprocess.TimeoutExpired as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            out = _clean(str(exc.stdout or "") + "\n" + str(exc.stderr or ""))
            check = {
                "name": name, "ok": False, "exit_code": -9,
                "summary": f"命令超时（{timeout}s）", "duration_ms": duration_ms,
                "tail": _tail(out, 3000), "command": display,
            }
            return check, out
        except OSError as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            check = {
                "name": name, "ok": False, "exit_code": -1,
                "summary": f"无法启动命令：{exc}", "duration_ms": duration_ms,
                "tail": "", "command": display,
            }
            return check, ""

    def _backend(self, worktree: Path, changed_files: list[str], gate_dir: Path,
                 executed: list[str]) -> dict[str, Any]:
        fixed = [
            "tests/test_mode_packs.py", "tests/test_mode_packs_api.py",
            "tests/test_play_sessions.py",
        ]
        targets = [t for t in fixed if (worktree / t).is_file()]
        new_tests = [p for p in changed_files if is_backend_new_test(p)]
        missing = [p for p in new_tests if not (worktree / p).is_file()]
        targets.extend(new_tests)
        if not targets:
            return {
                "name": "backend.pytest", "ok": False, "exit_code": -1,
                "summary": "没有可运行的后端定向测试", "duration_ms": 0,
                "tail": "", "command": "python -m pytest (no targets)",
            }
        if missing:
            return {
                "name": "backend.pytest", "ok": False, "exit_code": -1,
                "summary": f"新增的后端定向测试文件不存在：{', '.join(missing)}",
                "duration_ms": 0, "tail": "", "command": "python -m pytest",
            }
        env = dict(os.environ)
        env.update({
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "NO_COLOR": "1",
            "FORCE_COLOR": "0",
            "PYTEST_ADDOPTS": "",
            "DATABASE_URL": "sqlite:///" + (gate_dir / "gate.db").as_posix(),
            "MODE_PACK_DIR": str(gate_dir / "mode_packs"),
            "ENGINE_WORKSHOP_DIR": str(gate_dir / "engine_workshop"),
            "ENGINE_WORKSHOP_REPO": str(worktree),
            "PYTEST_DEBUG_TEMPROOT": str(gate_dir / "pytest-debug"),
        })
        env.pop("AI_NOVEL_TEST_DB_DIR", None)
        (gate_dir / "pytest-debug").mkdir(parents=True, exist_ok=True)
        (gate_dir / "mode_packs").mkdir(parents=True, exist_ok=True)
        (gate_dir / "engine_workshop").mkdir(parents=True, exist_ok=True)
        # -p no:warnings：门禁只看通过/失败；同时避免大段三方库 DeprecationWarning
        # 把真正有用的通过/失败摘要挤出截断后的尾部输出。
        # 注意 pytest.ini 的 addopts 已含 `-q`；这里不要再加 `-q`（会变 -qq 吞掉通过/失败汇总）。
        cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "no:warnings",
               "--color=no", "--tb=short", *targets]
        check, _ = self._run(
            cmd, cwd=worktree, env=env, timeout=self.backend_timeout,
            name="backend.pytest",
            display="python -m pytest -p no:cacheprovider -p no:warnings --tb=short " + " ".join(targets),
        )
        executed.extend(targets)
        return check

    def _frontend(self, worktree: Path, changed_files: list[str],
                  executed: list[str]) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = []
        front = worktree / "frontend"
        deps_front = self.deps_root / "frontend" / "node_modules"
        node = self.node_executable or shutil.which("node") or "node"
        link_created = False
        try:
            existing_link = (front / "node_modules").exists() or (front / "node_modules").is_symlink()
            link = ensure_node_modules_link(self.deps_root, worktree)
            if link is None:
                return [{
                    "name": "frontend.setup", "ok": False, "exit_code": -1,
                    "summary": "缺少 frontend/node_modules，无法在 worktree 运行前端门禁（未自动安装依赖）",
                    "duration_ms": 0, "tail": "", "command": "frontend gate setup",
                }]
            link_created = not existing_link
            vue_tsc = deps_front / "vue-tsc" / "bin" / "vue-tsc.js"
            vitest = deps_front / "vitest" / "vitest.mjs"
            env = dict(os.environ)
            env.update({"NO_COLOR": "1", "FORCE_COLOR": "0", "CI": "1"})
            new_tests = [p for p in changed_files if is_frontend_new_test(p)]
            vitest_targets = [
                t for t in (
                    "tests/vitest/modeWorkshop.test.ts",
                    "tests/vitest/packStage.test.ts",
                    "tests/vitest/playHub.test.ts",
                ) if (front / t).is_file()
            ]
            missing = [p for p in new_tests if not (worktree / p).is_file()]
            vitest_targets.extend(p[len("frontend/"):] for p in new_tests)
            if not vue_tsc.is_file():
                checks.append({
                    "name": "frontend.vue-tsc", "ok": False, "exit_code": -1,
                    "summary": "未找到 vue-tsc（frontend/node_modules 不完整）",
                    "duration_ms": 0, "tail": "", "command": "vue-tsc --noEmit",
                })
            else:
                ck, _ = self._run(
                    [node, str(vue_tsc), "--noEmit"], cwd=front, env=env,
                    timeout=self.frontend_timeout, name="frontend.vue-tsc",
                    display="vue-tsc --noEmit",
                )
                checks.append(ck)
            if missing:
                checks.append({
                    "name": "frontend.vitest", "ok": False, "exit_code": -1,
                    "summary": f"新增的前端定向测试文件不存在：{', '.join(missing)}",
                    "duration_ms": 0, "tail": "",
                    "command": "vitest run " + " ".join(vitest_targets),
                })
            elif not vitest.is_file():
                checks.append({
                    "name": "frontend.vitest", "ok": False, "exit_code": -1,
                    "summary": "未找到 vitest（frontend/node_modules 不完整）",
                    "duration_ms": 0, "tail": "", "command": "vitest run " + " ".join(vitest_targets),
                })
            else:
                ck, _ = self._run(
                    [node, str(vitest), "run", *vitest_targets], cwd=front, env=env,
                    timeout=self.frontend_timeout, name="frontend.vitest",
                    display="vitest run " + " ".join(vitest_targets),
                )
                checks.append(ck)
                executed.extend("frontend/" + t for t in vitest_targets)
            return checks
        finally:
            if link_created:
                remove_node_modules_link(worktree)

    def run(self, *, worktree: Path, changed_files: list[str], gate_dir: Path,
            base_repo: Path | None = None) -> dict[str, Any]:
        started = time.monotonic()
        worktree = Path(worktree).resolve()
        gate_dir = Path(gate_dir).resolve()
        gate_dir.mkdir(parents=True, exist_ok=True)
        profiles = gate_profiles_for_changes(list(changed_files))
        checks: list[dict[str, Any]] = []
        executed: list[str] = []
        if not profiles:
            checks.append({
                "name": "gate.scope", "ok": False, "exit_code": -1,
                "summary": "变更文件不在可门禁范围（未改后端/前端源文件）",
                "duration_ms": 0, "tail": "", "command": "gate scope",
            })
        if "backend" in profiles:
            checks.append(self._backend(worktree, list(changed_files), gate_dir / "backend", executed))
        if "frontend" in profiles:
            checks.extend(self._frontend(worktree, list(changed_files), executed))
        return {
            "ok": bool(checks) and all(bool(c.get("ok")) for c in checks),
            "profiles": profiles,
            "checks": checks,
            "new_tests": [p for p in changed_files if is_backend_new_test(p) or is_frontend_new_test(p)],
            "executed_tests": sorted(set(executed)),
            "duration_ms": int((time.monotonic() - started) * 1000),
        }


__all__ = ["RealGateRunner", "Callable"]
