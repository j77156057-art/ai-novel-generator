# -*- coding: utf-8 -*-
"""引擎工坊的受限任务策略：任务类型、白名单文件、定向测试命名与变更集校验。

这是 L3 的安全边界之一：任务只能修改下列白名单里的现有源文件，并且**必须**
新增一个符合命名规则的定向测试文件；不允许新建/删除/改名源文件、不允许改
现有测试、不允许二进制、不允许路径逃逸。审批前、门禁前、应用前都会复用
同一套校验。
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

TASK_TYPES: dict[str, dict[str, Any]] = {
    "runtime_primitive": {
        "label": "补运行时原语",
        "description": "在安全公式 DSL / 数值引擎中补一个受限纯函数或引擎原语（例如 sqrt），并补定向测试。",
        "allowed_files": [
            "backend/app/mode_packs/expressions.py",
            "backend/app/mode_packs/schema.py",
        ],
        "default_target": "backend/app/mode_packs/expressions.py",
        "gate_profile": "backend",
    },
    "mode_ui": {
        "label": "修模式 UI",
        "description": "修复/改进模式包局的通用展示或交互（例如条形面板、日志可读性），并补前端定向测试。",
        "allowed_files": [
            "frontend/src/views/PackStageView.vue",
            "frontend/src/api/modePacks.ts",
            "frontend/src/views/ModeWorkshopView.vue",
        ],
        "default_target": "frontend/src/views/PackStageView.vue",
        "gate_profile": "frontend",
    },
    "state_type": {
        "label": "加通用状态类型",
        "description": "给数值状态增加一种通用展示/计算类型（跨 schema、引擎快照、舞台/类型定义），并补定向测试。",
        "allowed_files": [
            "backend/app/mode_packs/schema.py",
            "backend/app/mode_packs/engine.py",
            "frontend/src/views/PackStageView.vue",
            "frontend/src/api/modePacks.ts",
        ],
        "default_target": "backend/app/mode_packs/schema.py",
        "gate_profile": "auto",
    },
}

RUNNER_MODES: dict[str, dict[str, str]] = {
    "agent": {
        "label": "助手模型（受限补丁）",
        "description": "由配置的助手模型读取允许的源文件，生成受限 find/replace 补丁；未配置模型时明确失败，不伪装成功。",
    },
    "demo": {
        "label": "离线演示执行器（仅 sqrt 原语）",
        "description": "不调用模型：为「补运行时原语」任务生成一个本地确定性示例补丁（sqrt 纯函数 + 定向测试），用于在当前环境完整验证 worktree → 门禁 → 审批。",
    },
}

#: 允许 Agent/演示执行器新增的定向测试文件（仅新增，不允许改已有测试）。
BACKEND_NEW_TEST_RE = re.compile(r"^tests/test_engine_workshop_[a-z0-9_]+\.py$")
FRONTEND_NEW_TEST_RE = re.compile(
    r"^frontend/tests/vitest/engineWorkshop[A-Za-z0-9_]*\.test\.ts$"
)

MAX_REQUEST_CHARS = 1200
MAX_TITLE_CHARS = 60
MAX_DIFF_BYTES = 200 * 1024
MAX_EDITS = 24
MAX_REPLACEMENT_BYTES = 120 * 1024

#: 仅供 Agent 提示/文档展示的固定规则摘要（不是系统指令）。
SAFETY_SUMMARY = (
    "引擎工坊只接受三类受限任务：补运行时原语 / 修模式 UI / 加通用状态类型。"
    "执行器只能在隔离 worktree 内修改白名单源文件并新增定向测试；"
    "批准前不改主工作区；批准只把补丁应用到工作树，不自动 commit 或 push。"
    "禁止触碰真实数据库、models.py/db.py、认证/密钥、CI、真实库与任何模式包存档。"
)


class PolicyError(ValueError):
    """提案/变更违反白名单或测试要求。"""


def normalize_rel_path(path: Any) -> str:
    raw = str(path or "").strip().replace("\\", "/")
    if not raw:
        raise PolicyError("文件路径不能为空")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise PolicyError(f"不允许绝对路径：{raw}")
    pure = PurePosixPath(raw)
    if any(part in {"..", "."} for part in pure.parts):
        raise PolicyError(f"不允许路径穿越：{raw}")
    return pure.as_posix()


def task_meta(task_type: Any) -> dict[str, Any]:
    key = str(task_type or "")
    spec = TASK_TYPES.get(key)
    if spec is None:
        raise PolicyError(f"不支持的任务类型：{key!r}")
    return {"task_type": key, **spec}


def allowed_source_files(task_type: str, target_file: str | None = None) -> list[str]:
    spec = task_meta(task_type)
    allowed: list[str] = list(spec["allowed_files"])
    if target_file:
        normalized = normalize_rel_path(target_file)
        if normalized not in allowed:
            raise PolicyError(f"target_file 不在任务 {task_type} 的白名单内：{normalized}")
        return [normalized]
    return allowed


def agent_source_files(task_type: str, target_file: str | None = None) -> list[str]:
    """给 Agent 的上下文文件范围：显式 target 只读它；runtime/state_type 读全部白名单；mode_ui 取默认目标。

    state_type 天然跨层（schema / engine / 前端类型与舞台），自动模式下必须把全部白名单
    源文件交给 Agent，否则模型看不到需要同步修改的其它层；mode_ui 默认只给舞台组件，
    需要改 api/modePacks.ts 或 ModeWorkshopView 时由调用方显式选择 target_file。
    """
    spec = task_meta(task_type)
    if target_file:
        return allowed_source_files(task_type, target_file)
    if task_type in {"runtime_primitive", "state_type"}:
        return list(spec["allowed_files"])
    return [str(spec["default_target"])]


def is_backend_new_test(path: str) -> bool:
    return bool(BACKEND_NEW_TEST_RE.fullmatch(path))


def is_frontend_new_test(path: str) -> bool:
    return bool(FRONTEND_NEW_TEST_RE.fullmatch(path))


def is_allowed_new_test(path: str) -> bool:
    return is_backend_new_test(path) or is_frontend_new_test(path)


def validate_changed_entries(task_type: str, entries: list[dict[str, str]],
                             allowed_files: list[str] | None = None) -> dict[str, Any]:
    """校验变更集：只允许修改白名单源文件（M）+ 新增定向测试文件（A）。"""
    spec = task_meta(task_type)
    allowed = list(allowed_files if allowed_files is not None else spec["allowed_files"])
    sources: list[str] = []
    new_tests: list[str] = []
    for entry in entries:
        path = normalize_rel_path(entry.get("path"))
        status = str(entry.get("status") or "")
        if status == "M":
            if path not in allowed:
                raise PolicyError(f"变更了不在白名单里的源文件：{path}")
            sources.append(path)
        elif status == "A":
            if not is_allowed_new_test(path):
                raise PolicyError(
                    f"新增文件不符合定向测试命名：{path}（只允许 tests/test_engine_workshop_*.py "
                    "或 frontend/tests/vitest/engineWorkshop*.test.ts）"
                )
            new_tests.append(path)
        else:
            raise PolicyError(f"不允许的变更类型 {status}：{path}")
    if not sources:
        raise PolicyError("提案必须实际修改至少一个白名单源文件")
    if not new_tests:
        raise PolicyError("提案必须新增至少一个定向测试文件（只改现有测试不被允许）")
    return {
        "allowed_files": allowed,
        "source_files": sorted(set(sources)),
        "new_test_files": sorted(set(new_tests)),
        "changed_files": sorted(sources + new_tests),
    }


def gate_profiles_for_changes(changed: list[str]) -> list[str]:
    """按变更路径决定门禁域：后端改动跑后端；前端改动跑前端；两边都改都跑。"""
    profiles: list[str] = []
    if any(p.startswith("backend/") or p.startswith("tests/") for p in changed):
        profiles.append("backend")
    if any(p.startswith("frontend/") for p in changed):
        profiles.append("frontend")
    return profiles


__all__ = [
    "TASK_TYPES", "RUNNER_MODES", "BACKEND_NEW_TEST_RE", "FRONTEND_NEW_TEST_RE",
    "MAX_REQUEST_CHARS", "MAX_TITLE_CHARS", "MAX_DIFF_BYTES", "MAX_EDITS",
    "MAX_REPLACEMENT_BYTES", "SAFETY_SUMMARY", "PolicyError", "normalize_rel_path",
    "task_meta", "allowed_source_files", "agent_source_files", "is_backend_new_test",
    "is_frontend_new_test", "is_allowed_new_test", "validate_changed_entries",
    "gate_profiles_for_changes",
]
