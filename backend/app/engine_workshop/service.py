# -*- coding: utf-8 -*-
"""引擎工坊服务：受限提案状态机 + 隔离 worktree + 门禁 + 人工审批。

状态机：
  draft ──run──► running ──gate pass──► pending_review ──approve──► approved
                    │                         └────reject────► rejected
                    └──runner/gate fail──► failed ──run（可重试）──► ...
  draft/failed ──abandon──► abandoned

安全边界（与 `git_ops.py` / `policy.py` 配合）：
- 只在隔离 worktree 内执行执行器与门禁；提案运行结束即清理 worktree；
- 执行器的改动必须通过白名单变更集校验（只改允许源文件 + 新增定向测试）；
- 门禁由真实命令退出码决定（不接受执行器自报）；门禁失败只能重试/放弃，不能批准；
- 批准（approve）只把已保存的补丁应用到基地仓库**工作树**：先逐文件校验基线哈希、
  再 `git apply --check`、再 apply；不改 HEAD/index、不 commit、不 push；
- 基线哈希不一致 / 补丁应用冲突 → 409，主工作区不变，提案仍待审批可重新生成；
- 提案记录不含绝对 worktree/gate 路径；错误与门禁输出做路径脱敏。
"""
from __future__ import annotations

import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.engine_workshop import git_ops, policy
from app.engine_workshop.gate import RealGateRunner
from app.engine_workshop.runners import (
    AgentEditRunner, DemoSqrtRunner, RunnerError, RunnerOutcome,
)
from app.engine_workshop.store import EngineWorkshopStore, EngineWorkshopStoreError

_RUN_LOCK = threading.RLock()
_DEFAULT_DEPS_ROOT = Path(__file__).resolve().parents[3]
_ACTIVE = {"draft", "failed"}
_PENDING = "pending_review"


class EngineWorkshopError(Exception):
    def __init__(self, status_code: int, message: str, detail: Any | None = None):
        super().__init__(message)
        self.status_code = int(status_code)
        self.message = message
        self.detail = detail if detail is not None else message


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_rmtree(path: Path, parent: Path) -> bool:
    """只删除 parent 之内的运行临时目录；越界一律拒绝。"""
    try:
        path = Path(path).resolve()
        parent = Path(parent).resolve()
        path.relative_to(parent)
        if path == parent:
            return False
    except (OSError, ValueError):
        return False
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    return not path.exists()


class EngineWorkshopService:
    def __init__(self, *, store: EngineWorkshopStore | None = None,
                 base_repo: str | Path | None = None,
                 runner: Any | None = None,
                 gate_runner: Any | None = None,
                 deps_root: str | Path | None = None,
                 agent_runner: Any | None = None):
        from app.config import settings

        self.store = store or EngineWorkshopStore()
        if base_repo is not None:
            self.base_repo = Path(base_repo).resolve()
        else:
            raw = str(getattr(settings, "engine_workshop_repo", "") or "").strip()
            self.base_repo = Path(raw).resolve() if raw else _DEFAULT_DEPS_ROOT
        self.runner = runner  # 测试/特殊调用可注入覆盖执行器
        self.agent_runner = agent_runner
        self.gate_runner = gate_runner or RealGateRunner(deps_root=deps_root or _DEFAULT_DEPS_ROOT)

    # ── 脱敏与公共视图 ────────────────────────────────────────────────────
    def _sanitize(self, value: Any, extra_roots: tuple[Path | str, ...] = ()) -> str:
        text = str(value or "")
        roots: set[str] = {str(self.base_repo), str(self.store.root)}
        for item in extra_roots:
            roots.add(str(item))
        for root in sorted(roots, key=len, reverse=True):
            if not root:
                continue
            for variant in {root, root.replace("\\", "/"), root.replace("/", "\\")}:
                if not variant:
                    continue
                placeholder = "<worktree>" if "worktree" in variant.lower() else (
                    "<repo>" if str(self.base_repo) in variant or variant == str(self.base_repo) else "<workshop>"
                )
                text = text.replace(variant, placeholder)
        return text

    def _sanitize_gate(self, gate: Any, extra_roots: tuple[Path | str, ...] = ()) -> Any:
        if not isinstance(gate, dict):
            return gate
        out: dict[str, Any] = {}
        for key, value in gate.items():
            if key in {"checks", "new_tests", "executed_tests", "profiles"} and isinstance(value, list):
                out[key] = value
            elif isinstance(value, str):
                out[key] = self._sanitize(value, extra_roots)
            else:
                out[key] = value
        checks: list[Any] = []
        for check in gate.get("checks") or []:
            if not isinstance(check, dict):
                checks.append(check)
                continue
            ck = dict(check)
            for field in ("summary", "tail", "command", "name"):
                if isinstance(ck.get(field), str):
                    ck[field] = self._sanitize(ck[field], extra_roots)
            checks.append(ck)
        if "checks" in gate:
            out["checks"] = checks
        return out

    def _public(self, record: dict[str, Any]) -> dict[str, Any]:
        out = {
            key: value for key, value in record.items()
            if key not in {"patch", "base_hashes", "allowed_files"}
        }
        # 公共字段里可能含路径的文本做脱敏
        for key in ("summary", "error"):
            if isinstance(out.get(key), str):
                out[key] = self._sanitize(out[key])
        if isinstance(out.get("notes"), list):
            out["notes"] = [self._sanitize(n) for n in out["notes"]]
        status = str(record.get("status") or "draft")
        out["can_run"] = status in _ACTIVE
        out["can_approve"] = status == _PENDING
        out["can_reject"] = status == _PENDING
        out["can_abandon"] = status in _ACTIVE
        out["task_label"] = policy.TASK_TYPES.get(str(record.get("task_type")), {}).get("label", str(record.get("task_type") or ""))
        runner_mode = str(record.get("runner_mode") or "agent")
        out["runner_label"] = policy.RUNNER_MODES.get(runner_mode, {}).get("label", runner_mode)
        return out

    # ── 读取 ───────────────────────────────────────────────────────────────
    def overview(self) -> dict[str, Any]:
        try:
            records = self.store.list()
        except EngineWorkshopStoreError as exc:
            raise EngineWorkshopError(500, str(exc)) from exc
        counts: dict[str, int] = {}
        for rec in records:
            st = str(rec.get("status") or "draft")
            counts[st] = counts.get(st, 0) + 1
        return {
            "proposals": [self._public(rec) for rec in records],
            "task_types": [
                {
                    "task_type": key,
                    "label": spec["label"],
                    "description": spec["description"],
                    "allowed_files": list(spec["allowed_files"]),
                    "default_target": spec["default_target"],
                    "gate_profile": spec["gate_profile"],
                }
                for key, spec in policy.TASK_TYPES.items()
            ],
            "runner_modes": [
                {"mode": key, "label": spec["label"], "description": spec["description"]}
                for key, spec in policy.RUNNER_MODES.items()
            ],
            "safety_summary": policy.SAFETY_SUMMARY,
            "base": git_ops.git_info(self.base_repo),
            "stats": counts,
            "limits": {
                "max_title_chars": policy.MAX_TITLE_CHARS,
                "max_request_chars": policy.MAX_REQUEST_CHARS,
                "max_diff_bytes": policy.MAX_DIFF_BYTES,
            },
        }

    def _require(self, proposal_id: str) -> dict[str, Any]:
        try:
            record = self.store.get(proposal_id)
        except EngineWorkshopStoreError as exc:
            raise EngineWorkshopError(500, str(exc)) from exc
        if record is None:
            raise EngineWorkshopError(404, f"找不到引擎提案 {proposal_id}")
        return record

    def get_proposal(self, proposal_id: str) -> dict[str, Any]:
        return self._public(self._require(proposal_id))

    # ── 创建 ───────────────────────────────────────────────────────────────
    def create_proposal(self, *, task_type: str, title: str, request: str,
                        target_file: str | None = None, runner_mode: str = "agent") -> dict[str, Any]:
        try:
            spec = policy.task_meta(task_type)
        except policy.PolicyError as exc:
            raise EngineWorkshopError(422, str(exc)) from exc
        task_key = str(task_type)
        title_text = str(title or "").strip()
        request_text = str(request or "").strip()
        if not (2 <= len(title_text) <= policy.MAX_TITLE_CHARS):
            raise EngineWorkshopError(422, f"标题需为 2–{policy.MAX_TITLE_CHARS} 个字符")
        if not (4 <= len(request_text) <= policy.MAX_REQUEST_CHARS):
            raise EngineWorkshopError(422, f"需求需为 4–{policy.MAX_REQUEST_CHARS} 个字符")
        mode = str(runner_mode or "agent").strip()
        if mode not in policy.RUNNER_MODES:
            raise EngineWorkshopError(422, f"不支持的执行器：{mode!r}")
        if mode == "demo" and task_key != "runtime_primitive":
            raise EngineWorkshopError(422, "离线演示执行器仅支持「补运行时原语」任务；其他任务请用助手模型执行器")
        target: str | None = None
        if target_file is not None and str(target_file).strip():
            try:
                normalized = policy.normalize_rel_path(target_file)
            except policy.PolicyError as exc:
                raise EngineWorkshopError(422, str(exc)) from exc
            if normalized not in spec["allowed_files"]:
                raise EngineWorkshopError(422, f"target_file 不在任务白名单内：{normalized}")
            target = normalized
        info = git_ops.git_info(self.base_repo)
        if not info.get("git_ready"):
            raise EngineWorkshopError(422, f"基地 git 仓库不可用，无法创建隔离提案：{info.get('error') or '未知原因'}")
        now = _now()
        pid = self.store.new_id()
        try:
            allowed = policy.allowed_source_files(task_key, target)
        except policy.PolicyError as exc:
            raise EngineWorkshopError(422, str(exc)) from exc
        record: dict[str, Any] = {
            "id": pid, "task_type": task_key, "title": title_text, "request": request_text,
            "target_file": target, "runner_mode": mode, "allowed_files": allowed,
            "status": "draft", "revision": 1,
            "created_at": now, "updated_at": now,
            "base_head": str(info.get("head") or ""), "base_commit": None,
            "summary": "", "notes": [], "usage": {},
            "runner_info": {"mode": mode, "label": policy.RUNNER_MODES[mode]["label"]},
            "changed_files": [], "source_files": [], "new_test_files": [],
            "diff": "", "patch": "", "base_hashes": {}, "gate": None,
            "error": "", "applied_files": [],
            "approved_at": None, "approval_note": "",
            "rejected_at": None, "reject_reason": "",
            "abandoned_at": None, "run_count": 0, "last_run_at": None,
        }
        try:
            saved = self.store.put(record)
        except EngineWorkshopStoreError as exc:
            raise EngineWorkshopError(500, str(exc)) from exc
        return self._public(saved)

    # ── 运行：worktree → 执行器 → 白名单校验 → 门禁 ─────────────────────────
    def _pick_runner(self, record: dict[str, Any], override: Any | None = None) -> Any:
        if override is not None:
            return override
        if self.runner is not None:
            return self.runner
        if str(record.get("runner_mode")) == "demo":
            return DemoSqrtRunner()
        return self.agent_runner or AgentEditRunner()

    def run_proposal(self, proposal_id: str, revision: int, *,
                     runner: Any | None = None) -> dict[str, Any]:
        with _RUN_LOCK:
            record = self._require(proposal_id)
            if int(revision) != int(record.get("revision") or 0):
                raise EngineWorkshopError(
                    409, f"提案已更新到 r{record.get('revision')}，请刷新后再运行（你提交的是 r{revision}）",
                )
            status = str(record.get("status") or "draft")
            if status not in _ACTIVE:
                raise EngineWorkshopError(
                    409, f"当前状态为「{self._public(record)['status']}」，只有草稿或失败的提案可以运行",
                )
            record["status"] = "running"
            record["revision"] = int(record.get("revision") or 0) + 1
            record["updated_at"] = _now()
            record["error"] = ""
            record["summary"] = ""
            record["notes"] = []
            record["gate"] = None
            record["diff"] = ""
            record["patch"] = ""
            record["base_hashes"] = {}
            record["changed_files"] = []
            record["source_files"] = []
            record["new_test_files"] = []
            record["applied_files"] = []
            record["run_count"] = int(record.get("run_count") or 0) + 1
            record["last_run_at"] = _now()
            try:
                self.store.put(record)
            except EngineWorkshopStoreError as exc:
                raise EngineWorkshopError(500, str(exc)) from exc

            pid = proposal_id
            worktree_path = self.store.worktrees_dir / pid
            gate_dir = self.store.gates_dir / pid
            worktree_created = False
            cleanup_warning = ""
            try:
                # 清理上次中断可能留下的运行目录（严格限定在工坊目录内）。
                _safe_rmtree(gate_dir, self.store.gates_dir)
                if worktree_path.exists():
                    git_ops.remove_worktree(self.base_repo, worktree_path)
                gate_dir.mkdir(parents=True, exist_ok=True)

                snap = git_ops.snapshot_working_tree(self.base_repo)
                baseline = snap["baseline_commit"]
                record["base_commit"] = baseline
                record["base_head"] = snap["head"]

                git_ops.add_worktree(self.base_repo, worktree_path, baseline)
                worktree_created = True
                worktree = worktree_path.resolve()
                task_type = str(record.get("task_type") or "")
                allowed = policy.allowed_source_files(task_type, record.get("target_file"))
                # 基线文件哈希 = worktree 刚检出（未执行执行器前）的原始字节哈希；
                # 审批前拿它比对基地仓库当前文件，防止覆盖提案生成后的用户编辑。
                pre_file_hashes = {
                    rel: git_ops.file_sha256(worktree / rel)
                    for rel in allowed
                }
                chosen = self._pick_runner(record, runner)
                is_agent = isinstance(chosen, AgentEditRunner)
                context_files = policy.agent_source_files(task_type, record.get("target_file")) if is_agent else allowed
                outcome = chosen.run(record, worktree, source_files=context_files)
                if isinstance(outcome, dict):
                    outcome = RunnerOutcome(
                        runner=str(outcome.get("runner") or getattr(chosen, "mode", "custom")),
                        summary=str(outcome.get("summary") or ""),
                        notes=list(outcome.get("notes") or []),
                        usage=dict(outcome.get("usage") or {}),
                        touched_files=list(outcome.get("touched_files") or []),
                    )
                record["summary"] = self._sanitize(outcome.summary)
                record["notes"] = [self._sanitize(n) for n in outcome.notes]
                record["usage"] = dict(outcome.usage or {})
                record["runner_info"] = {
                    "mode": str(getattr(chosen, "mode", record.get("runner_mode") or "custom")),
                    "label": policy.RUNNER_MODES.get(str(record.get("runner_mode")), {}).get("label", "受限执行器"),
                    "touched_files": list(outcome.touched_files or []),
                }

                changes = git_ops.stage_and_collect(worktree, baseline)
                entries = changes["entries"]
                info = policy.validate_changed_entries(task_type, entries, allowed_files=allowed)
                diff = git_ops.diff_text(worktree, baseline)
                if not diff.strip():
                    raise policy.PolicyError("执行器没有产生任何文件变更")
                if len(diff.encode("utf-8")) > policy.MAX_DIFF_BYTES:
                    raise policy.PolicyError("补丁体积超过上限（200 KB），请缩小改动范围")
                record["changed_files"] = entries
                record["source_files"] = info["source_files"]
                record["new_test_files"] = info["new_test_files"]
                record["diff"] = diff
                record["patch"] = diff
                pre_hashes: dict[str, str | None] = {}
                for entry in entries:
                    path = entry["path"]
                    if entry["status"] == "A":
                        pre_hashes[path] = None
                    else:
                        expected_hash = pre_file_hashes.get(path)
                        if not expected_hash:
                            raise policy.PolicyError(f"无法记录基线文件哈希：{path}")
                        pre_hashes[path] = expected_hash
                record["base_hashes"] = pre_hashes

                gate = self.gate_runner.run(
                    worktree=worktree, changed_files=info["changed_files"],
                    gate_dir=gate_dir, base_repo=self.base_repo,
                )
                if not isinstance(gate, dict) or "ok" not in gate:
                    raise RunnerError("门禁返回格式无效（缺少 ok）")
                gate = self._sanitize_gate(gate, (worktree, gate_dir))
                record["gate"] = gate
                if gate.get("ok") is True:
                    record["status"] = _PENDING
                    record["error"] = ""
                else:
                    record["status"] = "failed"
                    failed = [
                        str(c.get("name") or "check")
                        for c in (gate.get("checks") or [])
                        if isinstance(c, dict) and not c.get("ok")
                    ]
                    record["error"] = self._sanitize(
                        "门禁未通过：" + ("、".join(failed) if failed else "存在未通过的检查")
                        + "。提案未进入待审批，主工作区未改动；可查看失败输出后重试或放弃。",
                        (worktree, gate_dir),
                    )
            except (RunnerError, policy.PolicyError, git_ops.GitError) as exc:
                record["status"] = "failed"
                record["error"] = self._sanitize(str(exc), (worktree_path, gate_dir))
            except Exception as exc:  # noqa: BLE001 —— 任何异常都必须落为 failed，不能留下 running
                record["status"] = "failed"
                record["error"] = self._sanitize(
                    f"提案运行失败（{type(exc).__name__}）：{exc}", (worktree_path, gate_dir),
                )
            finally:
                # 运行结束即清理 worktree 与门禁临时 DB（补丁/门禁证据已存记录）。
                try:
                    git_ops.remove_node_modules_link(worktree_path)
                    if worktree_created or worktree_path.exists():
                        git_ops.remove_worktree(self.base_repo, worktree_path)
                except Exception as exc:  # noqa: BLE001
                    cleanup_warning = self._sanitize(f"worktree 清理提示：{exc}", (worktree_path,))
                try:
                    _safe_rmtree(gate_dir, self.store.gates_dir)
                except Exception:  # noqa: BLE001
                    pass
            if cleanup_warning:
                notes = list(record.get("notes") or [])
                notes.append(cleanup_warning)
                record["notes"] = notes
            record["updated_at"] = _now()
            try:
                saved = self.store.put(record)
            except EngineWorkshopStoreError as exc:
                raise EngineWorkshopError(500, str(exc)) from exc
            return self._public(saved)

    # ── 审批 / 拒绝 / 放弃 ─────────────────────────────────────────────────
    def _check_revision(self, record: dict[str, Any], revision: int) -> None:
        if int(revision) != int(record.get("revision") or 0):
            raise EngineWorkshopError(
                409, f"提案已更新到 r{record.get('revision')}，请刷新后再操作（你提交的是 r{revision}）",
            )

    def approve_proposal(self, proposal_id: str, revision: int, note: str = "") -> dict[str, Any]:
        with _RUN_LOCK:
            record = self._require(proposal_id)
            self._check_revision(record, revision)
            status = str(record.get("status") or "")
            if status != _PENDING:
                raise EngineWorkshopError(
                    409, f"只有待审批（pending_review）的提案可以批准；当前状态：{status}",
                )
            entries = list(record.get("changed_files") or [])
            try:
                info = policy.validate_changed_entries(
                    str(record.get("task_type") or ""), entries,
                    allowed_files=list(record.get("allowed_files") or []) or None,
                )
            except policy.PolicyError as exc:
                raise EngineWorkshopError(409, f"提案变更集未通过白名单复核：{exc}") from exc
            patch = str(record.get("patch") or "")
            hashes = record.get("base_hashes") if isinstance(record.get("base_hashes"), dict) else {}
            paths = [entry["path"] for entry in entries]
            if not patch.strip() or set(hashes) != set(paths):
                raise EngineWorkshopError(409, "提案缺少完整补丁/基线哈希，无法安全应用；请重新运行生成")
            note_text = str(note or "").strip()
            if len(note_text) > 400:
                raise EngineWorkshopError(422, "批准备注过长（最多 400 字）")
            try:
                applied = git_ops.apply_patch_to_working_tree(self.base_repo, patch, hashes)
            except git_ops.GitApplyConflict as exc:
                raise EngineWorkshopError(409, self._sanitize(str(exc))) from exc
            except git_ops.GitError as exc:
                raise EngineWorkshopError(500, self._sanitize(str(exc))) from exc
            now = _now()
            record["status"] = "approved"
            record["revision"] = int(record.get("revision") or 0) + 1
            record["approved_at"] = now
            record["approval_note"] = self._sanitize(note_text)
            record["applied_files"] = list(applied)
            record["updated_at"] = now
            record["error"] = ""
            try:
                saved = self.store.put(record)
            except EngineWorkshopStoreError as exc:
                raise EngineWorkshopError(500, str(exc)) from exc
            return self._public(saved)

    def reject_proposal(self, proposal_id: str, revision: int, reason: str) -> dict[str, Any]:
        with _RUN_LOCK:
            record = self._require(proposal_id)
            self._check_revision(record, revision)
            status = str(record.get("status") or "")
            if status != _PENDING:
                raise EngineWorkshopError(409, f"只有待审批的提案可以拒绝；当前状态：{status}")
            reason_text = str(reason or "").strip()
            if not (2 <= len(reason_text) <= 500):
                raise EngineWorkshopError(422, "拒绝理由需为 2–500 个字符，写清原因便于审计")
            now = _now()
            record["status"] = "rejected"
            record["revision"] = int(record.get("revision") or 0) + 1
            record["rejected_at"] = now
            record["reject_reason"] = self._sanitize(reason_text)
            record["updated_at"] = now
            record["error"] = ""
            try:
                saved = self.store.put(record)
            except EngineWorkshopStoreError as exc:
                raise EngineWorkshopError(500, str(exc)) from exc
            return self._public(saved)

    def abandon_proposal(self, proposal_id: str, revision: int) -> dict[str, Any]:
        with _RUN_LOCK:
            record = self._require(proposal_id)
            self._check_revision(record, revision)
            status = str(record.get("status") or "")
            if status not in _ACTIVE:
                raise EngineWorkshopError(409, f"只有草稿或失败的提案可以放弃；当前状态：{status}")
            now = _now()
            record["status"] = "abandoned"
            record["revision"] = int(record.get("revision") or 0) + 1
            record["abandoned_at"] = now
            record["updated_at"] = now
            record["error"] = ""
            try:
                saved = self.store.put(record)
            except EngineWorkshopStoreError as exc:
                raise EngineWorkshopError(500, str(exc)) from exc
            return self._public(saved)


__all__ = ["EngineWorkshopError", "EngineWorkshopService", "_RUN_LOCK"]
