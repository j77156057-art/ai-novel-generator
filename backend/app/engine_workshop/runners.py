# -*- coding: utf-8 -*-
"""引擎工坊的执行器（Runner）：只允许在隔离 worktree 里按白名单改文件。

两类执行器：
- `AgentEditRunner`：调用助手模型，要求输出受限 JSON `{summary, edits:[{path,find,replace}]}`；
  只允许改白名单源文件 + 新增一个定向测试文件；未配置真实模型时明确失败（不伪装）。
- `DemoSqrtRunner`：本地确定性演示（不调用模型），仅支持「补运行时原语」里的 sqrt
  示例：真实修改 expressions.py / schema.py 并新增 pytest 定向测试，用于完整验证
  worktree → 门禁 → 审批链路；不是“真实模型能力”的展示。

Runner 本身不直接跑 git / gate / 应用补丁；它只做「在 worktree 内写文件」这一步，
之后由 service 统一收集变更、校验白名单、门禁与审批。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.engine_workshop.policy import (
    MAX_EDITS, MAX_REPLACEMENT_BYTES, PolicyError, is_allowed_new_test,
    is_frontend_new_test, normalize_rel_path,
)


class RunnerError(RuntimeError):
    """执行器无法产出合规补丁（模型未配置、输出不合约、编辑无法应用等）。"""


@dataclass
class RunnerOutcome:
    runner: str
    summary: str
    notes: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=lambda: {
        "calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
    })
    touched_files: list[str] = field(default_factory=list)


def _read_exact(path: Path) -> str:
    """按原始换行读取（不把 CRLF 归一化成 LF），保证 find/replace 不误改整文件换行。"""
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def _write_exact(path: Path, text: str) -> None:
    """按给定文本精确写入（newline="" 关闭平台换行转换）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def apply_edits(worktree: Path, edits: Any, *, source_files: list[str]) -> list[str]:
    """按 find/replace 在 worktree 内应用受限编辑；越界/不唯一/新文件已存在都拒绝。"""
    worktree = Path(worktree).resolve()
    if not isinstance(edits, list) or not edits:
        raise RunnerError("补丁必须包含 1 条以上 edits（find/replace 列表）")
    if len(edits) > MAX_EDITS:
        raise RunnerError(f"补丁 edits 过多（{len(edits)}；上限 {MAX_EDITS}）")
    allowed_sources = [normalize_rel_path(p) for p in source_files]
    total_bytes = 0
    touched: list[str] = []
    for idx, edit in enumerate(edits):
        if not isinstance(edit, dict):
            raise RunnerError(f"edits[{idx}] 必须是对象")
        try:
            path = normalize_rel_path(edit.get("path"))
        except PolicyError as exc:
            raise RunnerError(str(exc)) from exc
        find = edit.get("find", "")
        replace = edit.get("replace", "")
        if not isinstance(find, str) or not isinstance(replace, str):
            raise RunnerError(f"edits[{idx}] 的 find/replace 必须是字符串")
        total_bytes += len(replace.encode("utf-8"))
        if total_bytes > MAX_REPLACEMENT_BYTES:
            raise RunnerError("补丁替换内容总量过大")
        if path in allowed_sources:
            target = worktree / path
            if not target.is_file():
                raise RunnerError(f"目标源文件不存在：{path}")
            if not find:
                raise RunnerError(f"修改已有文件必须给出非空 find：{path}")
            if find == replace:
                raise RunnerError(f"edits[{idx}] 没有实际改动：{path}")
            try:
                text = _read_exact(target)
            except (OSError, UnicodeError) as exc:
                raise RunnerError(f"无法读取 {path}：{exc}") from exc
            matched_find, matched_replace = find, replace
            occurrences = text.count(matched_find)
            if occurrences == 0 and "\r\n" in text and "\r\n" not in find:
                # 目标文件是 CRLF，而执行器给的 find/replace 用 LF（或反之的常见情况）：
                # 按目标文件的换行风格匹配，写回时仍保持原有换行，不制造整文件 diff。
                alt_find = find.replace("\r\n", "\n").replace("\n", "\r\n")
                alt_replace = replace.replace("\r\n", "\n").replace("\n", "\r\n")
                if text.count(alt_find) == 1:
                    matched_find, matched_replace = alt_find, alt_replace
                    occurrences = 1
            if occurrences != 1:
                raise RunnerError(
                    f"edits[{idx}] 在 {path} 中找到 {occurrences} 处匹配（必须恰好 1 处）；"
                    "请提供更精确的 find 上下文"
                )
            _write_exact(target, text.replace(matched_find, matched_replace, 1))
            touched.append(path)
        elif is_allowed_new_test(path):
            target = worktree / path
            if target.exists():
                raise RunnerError(f"定向测试文件已存在，不能覆盖：{path}")
            if find:
                raise RunnerError(f"新增定向测试文件时 find 必须为空：{path}")
            if not replace.strip():
                raise RunnerError(f"新增定向测试文件内容不能为空：{path}")
            _write_exact(target, replace)
            touched.append(path)
        else:
            raise RunnerError(f"编辑路径不在允许范围：{path}")
    return sorted(set(touched))


# ── 离线演示执行器：把 sqrt 原语真正做进表达式 DSL ───────────────────────────

_SQRT_DEMO_TEST_TEMPLATE = '''# -*- coding: utf-8 -*-
"""引擎工坊离线演示补丁的定向测试：sqrt(x) 公式原语。"""
from __future__ import annotations

import pytest

from app.mode_packs.expressions import FormulaError, check_formula, evaluate_formula
from app.mode_packs.schema import FORMULA_FUNCTIONS


def test_sqrt_registered_as_safe_formula_function():
    assert "sqrt" in FORMULA_FUNCTIONS
    assert check_formula("sqrt(x) + 1", {"x"}, "test") is None
    assert check_formula("sqrt(ghost)", set(), "test") is not None


@pytest.mark.parametrize("value,expected", [(0, 0.0), (1, 1.0), (4, 2.0), (9, 3.0), (2.25, 1.5)])
def test_sqrt_evaluates_non_negative_values(value, expected):
    assert evaluate_formula("sqrt(x)", {"x": value}) == pytest.approx(expected)


def test_sqrt_negative_reports_formula_error():
    with pytest.raises(FormulaError, match="负数"):
        evaluate_formula("sqrt(x)", {"x": -1})


def test_sqrt_arity_is_checked():
    with pytest.raises(FormulaError, match="需要 1 个参数"):
        evaluate_formula("sqrt()", {})
    with pytest.raises(FormulaError, match="需要 1 个参数"):
        evaluate_formula("sqrt(1, 2)", {})
'''


class DemoSqrtRunner:
    """不调用模型的受限演示执行器；仅支持 runtime_primitive + sqrt/平方根需求。"""

    mode = "demo"

    def run(self, proposal: dict[str, Any], worktree: Path, *,
            source_files: list[str]) -> RunnerOutcome:
        if proposal.get("task_type") != "runtime_primitive":
            raise RunnerError(
                "离线演示执行器只支持「补运行时原语」任务；其他任务类型请配置助手模型（agent 执行器）。"
            )
        request = str(proposal.get("request") or "")
        if not re.search(r"sqrt|平方根", request, re.IGNORECASE):
            raise RunnerError(
                "离线演示执行器仅内置 sqrt（平方根）示例；请在需求里写明 sqrt/平方根，或使用助手模型执行器。"
            )
        normalized_sources = {normalize_rel_path(p) for p in source_files}
        required = {"backend/app/mode_packs/expressions.py", "backend/app/mode_packs/schema.py"}
        # target_file 若只指定了一个文件，演示补丁仍需要两处协同修改；不静默越界。
        if not required.issubset(normalized_sources):
            raise RunnerError(
                "离线演示 sqrt 需要同时修改 expressions.py 与 schema.py；请将 target_file 留空（自动）后重试。"
            )
        slug = re.sub(r"[^a-z0-9]+", "_", str(proposal.get("id") or "demo").lower()).strip("_")
        test_path = f"tests/test_engine_workshop_demo_{slug}.py"

        abs_find = (
            '        if name == "abs":\n'
            '            if len(args) != 1:\n'
            '                raise FormulaError(f"{self.where}abs() 需要 1 个参数")\n'
            '            return abs(args[0])\n'
        )
        abs_replace = (
            abs_find
            + '        if name == "sqrt":\n'
            '            if len(args) != 1:\n'
            '                raise FormulaError(f"{self.where}sqrt() 需要 1 个参数")\n'
            '            if args[0] < 0:\n'
            '                raise FormulaError(f"{self.where}sqrt() 参数不能为负数")\n'
            '            return math.sqrt(args[0])\n'
        )
        reg_find = '"min", "max", "abs", "round", "floor", "ceil", "clamp", "if", "iif",'
        reg_replace = '"min", "max", "abs", "sqrt", "round", "floor", "ceil", "clamp", "if", "iif",'
        doc_find = "clamp(x,lo,hi)/if(cond,a,b)"
        doc_replace = "clamp(x,lo,hi)/sqrt(x)/if(cond,a,b)"
        edits = [
            {"path": "backend/app/mode_packs/expressions.py", "find": abs_find, "replace": abs_replace},
            {"path": "backend/app/mode_packs/schema.py", "find": reg_find, "replace": reg_replace},
            {"path": "backend/app/mode_packs/schema.py", "find": doc_find, "replace": doc_replace},
            {"path": test_path, "find": "", "replace": _SQRT_DEMO_TEST_TEMPLATE},
        ]
        touched = apply_edits(worktree, edits, source_files=source_files)
        return RunnerOutcome(
            runner="demo",
            summary="新增 sqrt(x) 公式原语：非负数求平方根、负数报可读错误、限制 1 个参数；并新增定向 pytest 测试。",
            notes=[
                "离线演示执行器：本地确定性模板补丁（未调用真实模型）。",
                "修改范围仅限白名单：expressions.py、schema.py + 新增定向测试文件。",
            ],
            usage={"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            touched_files=touched,
        )


# ── 助手模型执行器：受限 JSON edits ─────────────────────────────────────────

def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start:end + 1])
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


_AGENT_SYSTEM = """\
你是「引擎工坊」的受限代码提案 Agent。你只能在隔离 worktree 里修改白名单源文件并新增定向测试；\
批准前不会影响主工作区，也绝不自动提交或推送。

输出格式（只输出一个 JSON 对象，不要 Markdown/解释）：
{"summary": "一句话说明改动", "edits": [{"path": "仓库相对路径", "find": "原文件中恰好出现一次的原文片段", "replace": "替换文本"}]}

规则：
1. 只能修改用户消息里【允许修改的源文件】列出的文件；只能新增一个定向测试文件（路径见提示），不能修改任何已有测试/其他文件。
2. 修改已有文件：find 必须非空且在目标文件中恰好出现一次；replace 不能与 find 相同；每次编辑保持最小、具体、可审阅。
3. 新增测试文件：find 必须为空字符串 ""，replace 是完整测试文件内容；不得覆盖已有文件。
4. 必须新增至少一个定向测试；测试应验证你新增/修复的行为（含边界/错误情形），不能弱化既有断言。
5. 后端测试用 pytest（tests/test_engine_workshop_*.py，import app.mode_packs...）；前端测试用 Vitest（frontend/tests/vitest/engineWorkshop*.test.ts，沿用现有挂载/桩写法；不要引入新依赖）。
6. 禁止：改 .env/密钥、真实数据库、backend/app/models.py、backend/app/db.py、认证/安全模块、CI、依赖清单；禁止外部网络/文件 I/O；禁止运行任意 shell/脚本；禁止无关重构/格式化全文件。
7. 若无法在当前白名单内安全完成，输出 {"summary":"无法完成","edits":[]} 并在 summary 说明原因；不要越界硬改。
8. 代码会被门禁（vue-tsc/vitest 或 pytest + 既有相关测试）自动验证；失败则提案失败，不会自动应用。
"""


class AgentEditRunner:
    """用助手模型产出受限 edits；只改 worktree 内白名单文件。"""

    mode = "agent"

    def __init__(self, provider_factory: Callable[[], Any] | None = None):
        self._provider_factory = provider_factory

    def _provider(self):
        if self._provider_factory is not None:
            return self._provider_factory()
        from app.llm.provider import build_role_provider
        return build_role_provider("assistant")

    def _prompt(self, proposal: dict[str, Any], worktree: Path, source_files: list[str],
                test_hint: list[str]) -> tuple[str, str]:
        task_type = str(proposal.get("task_type") or "")
        title = str(proposal.get("title") or "")
        request = str(proposal.get("request") or "")
        parts: list[str] = [
            f"【提案编号】{proposal.get('id')}",
            f"【任务类型】{task_type}",
            f"【标题】{title}",
            f"【需求】\n{request}",
            "【允许修改的源文件（只读上下文；find 必须逐字符来自这些内容）】",
        ]
        for rel in source_files:
            path = Path(worktree) / rel
            if not path.is_file():
                raise RunnerError(f"白名单源文件不存在：{rel}")
            content = _read_exact(path)
            parts.append(f"===== 文件开始：{rel}（{len(content.splitlines())} 行）=====\n{content}\n===== 文件结束：{rel} =====")
        parts.append(
            "【允许新增的定向测试文件（必须新增至少一个；find 为空，replace 为完整文件）】\n"
            + "\n".join(f"- {p}" for p in test_hint)
        )
        parts.append(
            "请输出一个 JSON 对象：{\"summary\": \"...\", \"edits\": [{\"path\": \"...\", \"find\": \"...\", \"replace\": \"...\"}]}。"
            "只改白名单源文件并新增定向测试；不要输出 JSON 以外的文字。"
        )
        return _AGENT_SYSTEM, "\n\n".join(parts)

    def run(self, proposal: dict[str, Any], worktree: Path, *,
            source_files: list[str]) -> RunnerOutcome:
        from app.llm.provider import LocalFallbackLLMProvider

        try:
            provider = self._provider()
        except Exception as exc:  # noqa: BLE001
            raise RunnerError(f"无法构造助手模型：{exc}") from exc
        if provider is None or isinstance(provider, LocalFallbackLLMProvider):
            raise RunnerError(
                "未配置可用的助手模型（当前是本地离线占位），无法让 Agent 生成引擎改动。"
                "请到「模型设置」配置助手模型；或选择「离线演示执行器（仅 sqrt 原语）」验证完整链路。"
            )
        task_type = str(proposal.get("task_type") or "")
        slug = re.sub(r"[^a-z0-9]+", "_", str(proposal.get("id") or "proposal").lower()).strip("_")
        hints: list[str] = []
        if task_type in {"runtime_primitive", "state_type"}:
            hints.append(f"tests/test_engine_workshop_{slug}.py")
        if task_type in {"mode_ui", "state_type"}:
            hints.append(f"frontend/tests/vitest/engineWorkshop_{slug}.test.ts")
        if not hints:
            hints = [f"tests/test_engine_workshop_{slug}.py"]

        system, user = self._prompt(proposal, worktree, source_files, hints)
        try:
            raw = str(provider.chat(system, user) or "")
        except Exception as exc:  # noqa: BLE001
            raise RunnerError(f"模型调用失败：{exc}") from exc
        usage = {"calls": 1, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        last = getattr(provider, "last_usage", None)
        if isinstance(last, dict):
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                try:
                    usage[key] = int(last.get(key) or 0)
                except (TypeError, ValueError):
                    pass
        payload = _extract_json_object(raw)
        if payload is None:
            raise RunnerError("模型输出不是合法 JSON 对象（只允许单个 JSON，不能带解释或 Markdown 代码块）")
        summary = str(payload.get("summary") or "").strip()
        edits = payload.get("edits")
        if not isinstance(edits, list) or not edits:
            raise RunnerError("模型未给出可执行 edits（" + (summary or "无说明") + "）；未改动 worktree")
        if not summary:
            summary = "助手模型提交的受限补丁"
        if len(summary) > 300:
            summary = summary[:299] + "…"
        try:
            touched = apply_edits(worktree, edits, source_files=source_files)
        except RunnerError:
            raise
        # 追加提示：模型可能新增多个测试文件或只改测试；白名单服务层会再次校验。
        return RunnerOutcome(
            runner="agent",
            summary=summary,
            notes=["由助手模型生成的受限 edits；已通过路径/唯一匹配/新测试命名校验，待门禁验证。"],
            usage=usage,
            touched_files=touched,
        )


__all__ = [
    "RunnerError", "RunnerOutcome", "apply_edits", "DemoSqrtRunner", "AgentEditRunner",
    "is_allowed_new_test", "is_frontend_new_test",
]
