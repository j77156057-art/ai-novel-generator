# -*- coding: utf-8 -*-
"""阶段三：引擎工坊（受限任务 / worktree 隔离 / 门禁 / 审批）。

全部用 pytest tmp_path 的临时 git 仓库；不触碰当前工作区的 git HEAD / index /
文件，也不跑真实门禁（真实门禁 + 真实 sqrt 演示的浏览器 E2E 在隔离预览仓库验证）。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.engine_workshop import git_ops, policy
from app.engine_workshop.gate import RealGateRunner
from app.engine_workshop.runners import (
    AgentEditRunner, DemoSqrtRunner, RunnerError, RunnerOutcome, apply_edits,
)
from app.engine_workshop.service import EngineWorkshopError, EngineWorkshopService
from app.engine_workshop.store import EngineWorkshopStore
from app.llm.provider import LocalFallbackLLMProvider

REPO_ROOT = Path(__file__).resolve().parents[1]

BASE_FILES: dict[str, str] = {
    "backend/app/mode_packs/expressions.py": "# expressions baseline\n",
    "backend/app/mode_packs/schema.py": "# schema baseline\n",
    "backend/app/mode_packs/engine.py": "# engine baseline\n",
    "frontend/src/views/PackStageView.vue": "<template>baseline</template>\n",
    "frontend/src/api/modePacks.ts": "// baseline types\n",
    "tests/test_mode_packs.py": "# baseline tests\n",
    "tests/test_mode_packs_api.py": "# baseline api tests\n",
    "tests/test_play_sessions.py": "# baseline old tests\n",
    "frontend/tests/vitest/modeWorkshop.test.ts": "// baseline\n",
    "frontend/tests/vitest/packStage.test.ts": "// baseline\n",
    "frontend/tests/vitest/playHub.test.ts": "// baseline\n",
    "pytest.ini": "[pytest]\n",
    ".gitignore": "ignored.txt\nignored_dir/\n",
    "backend/app/models.py": "# protected models baseline\n",
    "backend/app/db.py": "# protected db baseline\n",
    ".env": "SECRET_SHOULD_STAY_UNTRACKED=1\n",
}


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=check,
    )


def seed_repo(tmp_path: Path, *, real_demo: bool = False, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "tester@example.test")
    _git(repo, "config", "user.name", "Tester")
    for rel, content in BASE_FILES.items():
        if rel == ".env":
            continue
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    if real_demo:
        # 复制完整 backend/app 包，让审批后的临时仓库真的可以 import 并执行新原语。
        shutil.copytree(
            REPO_ROOT / "backend" / "app", repo / "backend" / "app",
            dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "baseline commit")
    # 模拟「工作区有未提交改动 + 未跟踪但未忽略文件 + 被忽略文件」的真实状态。
    exp = repo / "backend/app/mode_packs/expressions.py"
    exp.write_text(exp.read_text(encoding="utf-8") + "# uncommitted working tree marker\n", encoding="utf-8")
    (repo / "tests" / "test_untracked_baseline.py").write_text("# untracked baseline marker\n", encoding="utf-8")
    (repo / "ignored.txt").write_text("ignored file not in snapshot\n", encoding="utf-8")
    (repo / "ignored_dir").mkdir(exist_ok=True)
    (repo / "ignored_dir" / "blob.txt").write_text("ignored dir\n", encoding="utf-8")
    return repo


def repo_state(repo: Path) -> dict:
    return {
        "head": _git(repo, "rev-parse", "HEAD").stdout.strip(),
        "status": _git(repo, "status", "--porcelain").stdout,
        "index": hashlib.sha256((repo / ".git" / "index").read_bytes()).hexdigest(),
        "staged": _git(repo, "diff", "--cached", "--name-only").stdout,
        "files": {
            rel: hashlib.sha256((repo / rel).read_bytes()).hexdigest()
            for rel in sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*")
                              if p.is_file() and ".git" not in p.parts)
        },
    }


class FakeRunner:
    """测试用受限执行器：直接在 worktree 里改白名单源文件/新增测试。"""

    mode = "fake"

    def __init__(self, *, fail: str | None = None, domain: str = "backend",
                 forbidden: bool = False, skip_source: bool = False,
                 skip_test: bool = False, edit_existing_test: bool = False):
        self.fail = fail
        self.domain = domain
        self.forbidden = forbidden
        self.skip_source = skip_source
        self.skip_test = skip_test
        self.edit_existing_test = edit_existing_test

    def run(self, proposal: dict, worktree: Path, *, source_files: list[str]) -> RunnerOutcome:
        if self.fail:
            raise RunnerError(self.fail)
        touched: list[str] = []
        pid_slug = str(proposal["id"]).replace("-", "_")
        if not self.skip_source:
            if self.domain == "frontend":
                src = next((p for p in source_files if p.startswith("frontend/")), source_files[0])
            else:
                src = next((p for p in source_files if p.startswith("backend/")), source_files[0])
            target = worktree / src
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(target.read_text(encoding="utf-8") + f"# fake edit {proposal['id']}\n", encoding="utf-8")
            touched.append(src)
        if not self.skip_test:
            if self.domain == "frontend":
                test_rel = f"frontend/tests/vitest/engineWorkshop_{pid_slug}.test.ts"
                content = "// fake frontend test\n"
            else:
                test_rel = f"tests/test_engine_workshop_fake_{pid_slug}.py"
                content = "# fake backend test\n"
            target = worktree / test_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            touched.append(test_rel)
        if self.edit_existing_test:
            test_rel = "tests/test_mode_packs.py"
            (worktree / test_rel).write_text("# weakened existing tests\n", encoding="utf-8")
            touched.append(test_rel)
        if self.forbidden:
            (worktree / "backend/app/models.py").write_text("# forbidden edit\n", encoding="utf-8")
            touched.append("backend/app/models.py")
        return RunnerOutcome(
            runner="fake", summary="fake summary：修改白名单源文件并新增定向测试",
            notes=["fake runner note"], usage={"calls": 0, "prompt_tokens": 0,
                                              "completion_tokens": 0, "total_tokens": 0},
            touched_files=sorted(set(touched)),
        )


class FakeGate:
    def __init__(self, *, ok: bool = True, tail_with_paths: bool = False,
                 raise_error: str | None = None):
        self.ok = ok
        self.tail_with_paths = tail_with_paths
        self.raise_error = raise_error

    def run(self, *, worktree: Path, changed_files: list[str], gate_dir: Path,
            base_repo: Path | None = None) -> dict:
        if self.raise_error:
            raise RuntimeError(self.raise_error)
        profiles = policy.gate_profiles_for_changes(list(changed_files))
        tail = ""
        if self.tail_with_paths:
            tail = f"failed at worktree={worktree} repo={base_repo} gate={gate_dir}"
        checks = []
        for profile in profiles or ["none"]:
            checks.append({
                "name": f"{profile}.gate", "ok": self.ok,
                "summary": "fake gate passed" if self.ok else f"fake {profile} gate failed",
                "tail": tail if not self.ok else "", "duration_ms": 3,
            })
        return {
            "ok": bool(self.ok), "profiles": profiles, "checks": checks,
            "new_tests": [p for p in changed_files if policy.is_allowed_new_test(p)],
            "executed_tests": list(changed_files), "duration_ms": 3,
        }


def make_service(tmp_path: Path, repo: Path, *, runner=None, gate=None,
                 agent_runner=None) -> EngineWorkshopService:
    store = EngineWorkshopStore(tmp_path / "engine_workshop_state")
    return EngineWorkshopService(
        store=store, base_repo=repo, runner=runner if runner is not None else FakeRunner(),
        gate_runner=gate if gate is not None else FakeGate(),
        agent_runner=agent_runner, deps_root=repo,
    )


def create_ready(svc: EngineWorkshopService, *, task_type: str = "runtime_primitive",
                 title: str = "补运行时原语", request: str = "补一个受限原语并加测试",
                 target_file: str | None = None, runner_mode: str = "agent") -> dict:
    return svc.create_proposal(
        task_type=task_type, title=title, request=request,
        target_file=target_file, runner_mode=runner_mode,
    )


# ── git 隔离原语 ─────────────────────────────────────────────────────────

class TestGitIsolation:
    def test_snapshot_includes_uncommitted_and_untracked_but_not_ignored_without_touching_main(
            self, tmp_path):
        repo = seed_repo(tmp_path, name="repo_snapshot")
        before = repo_state(repo)
        snap = git_ops.snapshot_working_tree(repo)
        assert snap["head"] == before["head"]
        assert snap["baseline_commit"] != before["head"]
        # 用户 HEAD / index / 工作区状态完全不变
        after = repo_state(repo)
        assert after["head"] == before["head"]
        assert after["index"] == before["index"]
        assert after["status"] == before["status"]
        assert after["files"] == before["files"]

        wt = tmp_path / "wt_snapshot"
        try:
            git_ops.add_worktree(repo, wt, snap["baseline_commit"])
            text = (wt / "backend/app/mode_packs/expressions.py").read_text(encoding="utf-8")
            assert "# uncommitted working tree marker" in text
            assert (wt / "tests/test_untracked_baseline.py").is_file()
            assert not (wt / "ignored.txt").exists()
            assert not (wt / "ignored_dir").exists()
            assert not (wt / ".env").exists()  # .env 未入库/被忽略，不会进入 worktree
            # worktree 自己的初始状态对基线干净
            assert _git(wt, "status", "--porcelain").stdout == ""
        finally:
            git_ops.remove_worktree(repo, wt)
        assert not wt.exists()
        assert repo_state(repo)["status"] == before["status"]

    def test_apply_patch_checks_baseline_hash_and_never_stages_or_commits(self, tmp_path):
        repo = seed_repo(tmp_path, name="repo_apply")
        before = repo_state(repo)
        snap = git_ops.snapshot_working_tree(repo)
        wt = tmp_path / "wt_apply"
        git_ops.add_worktree(repo, wt, snap["baseline_commit"])
        try:
            src = wt / "backend/app/mode_packs/expressions.py"
            src.write_text(src.read_text(encoding="utf-8") + "# patched via workshop\n", encoding="utf-8")
            new_test = wt / "tests/test_engine_workshop_apply.py"
            new_test.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
            changes = git_ops.stage_and_collect(wt, snap["baseline_commit"])
            entries = changes["entries"]
            assert {"status": "M", "path": "backend/app/mode_packs/expressions.py"} in entries
            assert {"status": "A", "path": "tests/test_engine_workshop_apply.py"} in entries
            patch = git_ops.diff_text(wt, snap["baseline_commit"])
            hashes = git_ops.baseline_hashes(wt, snap["baseline_commit"], [e["path"] for e in entries])
            assert hashes["tests/test_engine_workshop_apply.py"] is None
            assert hashes["backend/app/mode_packs/expressions.py"] is not None
        finally:
            git_ops.remove_worktree(repo, wt)

        # 基线漂移：先改基地文件 → 拒绝应用，且不产生新文件/二次修改
        original = (repo / "backend/app/mode_packs/expressions.py").read_text(encoding="utf-8")
        (repo / "backend/app/mode_packs/expressions.py").write_text(original + "# user edit after proposal\n", encoding="utf-8")
        with pytest.raises(git_ops.GitApplyConflict, match="基线已变化"):
            git_ops.apply_patch_to_working_tree(repo, patch, hashes)
        assert not (repo / "tests/test_engine_workshop_apply.py").exists()
        assert "# patched via workshop" not in (repo / "backend/app/mode_packs/expressions.py").read_text(encoding="utf-8")
        # 还原用户编辑后再应用成功
        (repo / "backend/app/mode_packs/expressions.py").write_text(original, encoding="utf-8")
        applied = git_ops.apply_patch_to_working_tree(repo, patch, hashes)
        assert set(applied) == {"backend/app/mode_packs/expressions.py", "tests/test_engine_workshop_apply.py"}
        assert "# patched via workshop" in (repo / "backend/app/mode_packs/expressions.py").read_text(encoding="utf-8")
        assert (repo / "tests/test_engine_workshop_apply.py").is_file()
        state = repo_state(repo)
        assert state["head"] == before["head"], "批准不能 commit"
        assert state["staged"] == "", "批准不能暂存（用户 index 应保持原样）"
        assert state["index"] == before["index"]
        assert "tests/test_engine_workshop_apply.py" in state["status"]
        # 再次应用同一补丁：基线哈希不匹配 → 冲突
        with pytest.raises(git_ops.GitApplyConflict):
            git_ops.apply_patch_to_working_tree(repo, patch, hashes)

    def test_stage_and_collect_rejects_binary_delete_and_rename(self, tmp_path):
        repo = seed_repo(tmp_path, name="repo_collect")
        snap = git_ops.snapshot_working_tree(repo)
        wt = tmp_path / "wt_collect"
        git_ops.add_worktree(repo, wt, snap["baseline_commit"])
        try:
            (wt / "tests/test_engine_workshop_bin.py").write_bytes(b"abc\x00\xff\xfe")
            with pytest.raises(git_ops.GitError, match="二进制"):
                git_ops.stage_and_collect(wt, snap["baseline_commit"])
            (wt / "tests/test_engine_workshop_bin.py").unlink()
            _git(wt, "reset", "-q", "--hard", snap["baseline_commit"])
            (wt / "tests/test_mode_packs.py").unlink()
            with pytest.raises(git_ops.GitError, match="不允许的变更类型"):
                git_ops.stage_and_collect(wt, snap["baseline_commit"])
            _git(wt, "reset", "-q", "--hard", snap["baseline_commit"])
            _git(wt, "mv", "tests/test_mode_packs.py", "tests/test_engine_workshop_moved.py")
            with pytest.raises(git_ops.GitError, match="重命名|不允许"):
                git_ops.stage_and_collect(wt, snap["baseline_commit"])
        finally:
            git_ops.remove_worktree(repo, wt)


# ── 白名单 / 执行器 ────────────────────────────────────────────────────────

class TestPolicyAndRunners:
    def test_policy_allows_only_whitelisted_source_edits_plus_new_targeted_tests(self):
        ok = policy.validate_changed_entries("runtime_primitive", [
            {"status": "M", "path": "backend/app/mode_packs/expressions.py"},
            {"status": "A", "path": "tests/test_engine_workshop_sqrt.py"},
        ])
        assert ok["source_files"] == ["backend/app/mode_packs/expressions.py"]
        assert ok["new_test_files"] == ["tests/test_engine_workshop_sqrt.py"]
        assert policy.gate_profiles_for_changes(ok["changed_files"]) == ["backend"]

        cases = [
            ([{"status": "M", "path": "backend/app/models.py"},
              {"status": "A", "path": "tests/test_engine_workshop_x.py"}], "白名单"),
            ([{"status": "M", "path": "backend/app/mode_packs/expressions.py"},
              {"status": "M", "path": "tests/test_mode_packs.py"}], "白名单"),
            ([{"status": "M", "path": "backend/app/mode_packs/expressions.py"}], "必须新增"),
            ([{"status": "A", "path": "tests/test_engine_workshop_only.py"}], "必须实际修改"),
            ([{"status": "M", "path": "backend/app/mode_packs/expressions.py"},
              {"status": "A", "path": "tests/other_test.py"}], "命名"),
            ([{"status": "M", "path": "backend/app/mode_packs/expressions.py"},
              {"status": "A", "path": "backend/app/mode_packs/new_module.py"}], "命名"),
            ([{"status": "M", "path": "backend/app/mode_packs/expressions.py"},
              {"status": "A", "path": "tests/test_engine_workshop_x.py"},
              {"status": "D", "path": "backend/app/mode_packs/schema.py"}], "变更类型"),
        ]
        for entries, needle in cases:
            with pytest.raises(policy.PolicyError, match=needle):
                policy.validate_changed_entries("runtime_primitive", entries)

    def test_policy_task_whitelists_and_targets(self):
        assert policy.normalize_rel_path("frontend\\src\\views\\PackStageView.vue") == "frontend/src/views/PackStageView.vue"
        with pytest.raises(policy.PolicyError, match="绝对路径|穿越"):
            policy.normalize_rel_path("../escape.py")
        with pytest.raises(policy.PolicyError, match="白名单"):
            policy.allowed_source_files("runtime_primitive", "backend/app/models.py")
        with pytest.raises(policy.PolicyError, match="不支持"):
            policy.task_meta("rewrite_security")
        # 前端任务只允许前端测试；state_type 可跨前后端
        front = policy.validate_changed_entries("mode_ui", [
            {"status": "M", "path": "frontend/src/views/PackStageView.vue"},
            {"status": "A", "path": "frontend/tests/vitest/engineWorkshop_bar.test.ts"},
        ])
        assert policy.gate_profiles_for_changes(front["changed_files"]) == ["frontend"]
        state = policy.validate_changed_entries("state_type", [
            {"status": "M", "path": "backend/app/mode_packs/schema.py"},
            {"status": "M", "path": "backend/app/mode_packs/engine.py"},
            {"status": "M", "path": "frontend/src/views/PackStageView.vue"},
            {"status": "A", "path": "tests/test_engine_workshop_state.py"},
            {"status": "A", "path": "frontend/tests/vitest/engineWorkshop_state.test.ts"},
        ])
        assert policy.gate_profiles_for_changes(state["changed_files"]) == ["backend", "frontend"]
        # Agent 上下文范围：runtime/state_type 自动模式给全部白名单（跨文件同步），
        # mode_ui 自动模式只给默认舞台组件；显式 target_file 一律只给该文件。
        assert policy.agent_source_files("runtime_primitive") == policy.TASK_TYPES["runtime_primitive"]["allowed_files"]
        assert policy.agent_source_files("state_type") == policy.TASK_TYPES["state_type"]["allowed_files"]
        assert policy.agent_source_files("mode_ui") == ["frontend/src/views/PackStageView.vue"]
        assert policy.agent_source_files("mode_ui", "frontend/src/views/ModeWorkshopView.vue") == [
            "frontend/src/views/ModeWorkshopView.vue"
        ]

    def test_apply_edits_requires_unique_match_and_valid_paths(self, tmp_path):
        work = tmp_path / "work"
        work.mkdir()
        (work / "src.py").write_text("alpha = 1\nbeta = 2\n", encoding="utf-8")
        touched = apply_edits(work, [{"path": "src.py", "find": "alpha = 1", "replace": "alpha = 10"}], source_files=["src.py"])
        assert touched == ["src.py"]
        assert "alpha = 10" in (work / "src.py").read_text(encoding="utf-8")
        with pytest.raises(RunnerError, match="恰好 1 处|恰好 1|必须恰好"):
            apply_edits(work, [{"path": "src.py", "find": "nope", "replace": "x"}], source_files=["src.py"])
        with pytest.raises(RunnerError, match="恰好"):
            apply_edits(work, [{"path": "src.py", "find": "=", "replace": "=="}], source_files=["src.py"])
        with pytest.raises(RunnerError, match="不在允许范围"):
            apply_edits(work, [{"path": "backend/app/models.py", "find": "x", "replace": "y"}], source_files=["src.py"])
        with pytest.raises(RunnerError, match="已存在"):
            (work / "tests").mkdir(exist_ok=True)
            (work / "tests/test_engine_workshop_existing.py").write_text("old", encoding="utf-8")
            apply_edits(work, [{"path": "tests/test_engine_workshop_existing.py", "find": "", "replace": "new"}], source_files=["src.py"])
        with pytest.raises(RunnerError, match="find 必须为空"):
            apply_edits(work, [{"path": "tests/test_engine_workshop_new.py", "find": "x", "replace": "new"}], source_files=["src.py"])

    def test_demo_sqrt_runner_edits_only_when_supported(self, tmp_path):
        work = tmp_path / "work"
        for rel in ("backend/app/mode_packs/expressions.py", "backend/app/mode_packs/schema.py"):
            target = work / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
        runner = DemoSqrtRunner()
        sources = ["backend/app/mode_packs/expressions.py", "backend/app/mode_packs/schema.py"]
        with pytest.raises(RunnerError, match="runtime_primitive|补运行时原语"):
            runner.run({"id": "ep-test123456", "task_type": "mode_ui", "request": "sqrt"}, work, source_files=sources)
        with pytest.raises(RunnerError, match="sqrt|平方根"):
            runner.run({"id": "ep-test123456", "task_type": "runtime_primitive", "request": "补一个随机函数"}, work, source_files=sources)
        with pytest.raises(RunnerError, match="需要同时修改"):
            runner.run({"id": "ep-test123456", "task_type": "runtime_primitive", "request": "加 sqrt"},
                       work, source_files=["backend/app/mode_packs/expressions.py"])
        outcome = runner.run(
            {"id": "ep-test123456", "task_type": "runtime_primitive", "request": "为公式 DSL 补 sqrt 原语并加测试"},
            work, source_files=sources,
        )
        assert "sqrt" in outcome.summary and outcome.usage["calls"] == 0
        exp = (work / "backend/app/mode_packs/expressions.py").read_text(encoding="utf-8")
        sch = (work / "backend/app/mode_packs/schema.py").read_text(encoding="utf-8")
        assert 'if name == "sqrt":' in exp and "math.sqrt(args[0])" in exp
        assert '"sqrt"' in sch and "sqrt(x)" in sch
        test_file = work / "tests/test_engine_workshop_demo_ep_test123456.py"
        assert test_file.is_file() and "sqrt" in test_file.read_text(encoding="utf-8")
        assert sorted(outcome.touched_files) == sorted(sources + ["tests/test_engine_workshop_demo_ep_test123456.py"])

    def test_agent_runner_applies_valid_edits_and_reports_unavailable(self, tmp_path):
        work = tmp_path / "work"
        work.mkdir()
        (work / "src.py").write_text("def value():\n    return 1\n", encoding="utf-8")
        proposal = {"id": "ep-agent12345", "task_type": "runtime_primitive",
                    "title": "改原语", "request": "让 value 返回 2 并加测试"}

        class FakeProvider:
            def __init__(self, reply):
                self.reply = reply
                self.last_usage = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
                self.system = ""
                self.user = ""

            def chat(self, system, user, *args, **kwargs):
                self.system, self.user = system, user
                return self.reply

        reply = json.dumps({
            "summary": "value 返回 2",
            "edits": [
                {"path": "src.py", "find": "return 1", "replace": "return 2"},
                {"path": "tests/test_engine_workshop_agent12345.py", "find": "",
                 "replace": "def test_value():\n    assert True\n"},
            ],
        }, ensure_ascii=False)
        provider = FakeProvider(reply)
        runner = AgentEditRunner(provider_factory=lambda: provider)
        outcome = runner.run(proposal, work, source_files=["src.py"])
        assert outcome.runner == "agent" and outcome.usage == {"calls": 1, "prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
        assert "return 2" in (work / "src.py").read_text(encoding="utf-8")
        assert (work / "tests/test_engine_workshop_agent12345.py").is_file()
        assert "只改白名单源文件" in provider.user and "return 1" in provider.user
        # 非法 JSON / 越界路径 / 未配置模型：明确错误，不产生“成功”假象
        with pytest.raises(RunnerError, match="合法 JSON"):
            AgentEditRunner(provider_factory=lambda: FakeProvider("not json")).run(proposal, work, source_files=["src.py"])
        bad = json.dumps({"summary": "x", "edits": [{"path": "backend/app/models.py", "find": "a", "replace": "b"}]})
        with pytest.raises(RunnerError, match="不在允许范围"):
            AgentEditRunner(provider_factory=lambda: FakeProvider(bad)).run(proposal, work, source_files=["src.py"])
        with pytest.raises(RunnerError, match="未配置可用|未配置"):
            AgentEditRunner(provider_factory=lambda: LocalFallbackLLMProvider()).run(proposal, work, source_files=["src.py"])

        class Broken:
            def chat(self, *args, **kwargs):
                raise RuntimeError("upstream 503")

        with pytest.raises(RunnerError, match="模型调用失败"):
            AgentEditRunner(provider_factory=lambda: Broken()).run(proposal, work, source_files=["src.py"])


# ── 服务状态机 / worktree / 门禁 / 审批 ────────────────────────────────────

class TestEngineWorkshopService:
    def test_create_validation_and_overview(self, tmp_path):
        repo = seed_repo(tmp_path)
        svc = make_service(tmp_path, repo)
        ov = svc.overview()
        assert ov["base"]["git_ready"] is True
        assert {t["task_type"] for t in ov["task_types"]} == {"runtime_primitive", "mode_ui", "state_type"}
        assert {r["mode"] for r in ov["runner_modes"]} == {"agent", "demo"}
        assert ov["stats"] == {} and ov["proposals"] == []
        assert str(tmp_path) not in json.dumps(ov, ensure_ascii=False)
        with pytest.raises(EngineWorkshopError) as ei:
            create_ready(svc, task_type="rewrite_security")
        assert ei.value.status_code == 422
        with pytest.raises(EngineWorkshopError):
            create_ready(svc, title="x")
        with pytest.raises(EngineWorkshopError):
            create_ready(svc, request="abc")
        with pytest.raises(EngineWorkshopError, match="不在任务白名单"):
            create_ready(svc, target_file="backend/app/models.py")
        with pytest.raises(EngineWorkshopError, match="离线演示"):
            create_ready(svc, task_type="mode_ui", runner_mode="demo")
        with pytest.raises(EngineWorkshopError, match="穿越"):
            create_ready(svc, task_type="state_type", title="测试", runner_mode="agent", target_file="../x")
        p = create_ready(svc, title="补运行时原语", request="补一个受限原语并加测试")
        assert p["status"] == "draft" and p["revision"] == 1 and p["can_run"] is True
        assert p["can_approve"] is False
        assert "patch" not in p and "base_hashes" not in p and "allowed_files" not in p
        with pytest.raises(EngineWorkshopError) as ei:
            svc.get_proposal("ep-doesnotexist")
        assert ei.value.status_code == 404

    def test_run_success_pending_review_cleans_worktree_and_leaves_base_untouched(self, tmp_path):
        repo = seed_repo(tmp_path)
        svc = make_service(tmp_path, repo)
        before = repo_state(repo)
        p = create_ready(svc)
        run = svc.run_proposal(p["id"], 1)
        assert run["status"] == "pending_review" and run["revision"] == 2
        assert run["gate"]["ok"] is True and run["gate"]["profiles"] == ["backend"]
        assert run["summary"].startswith("fake summary")
        assert run["changed_files"] == [
            {"status": "M", "path": "backend/app/mode_packs/expressions.py"},
            {"status": "A", "path": f"tests/test_engine_workshop_fake_{p['id'].replace('-', '_')}.py"},
        ]
        assert run["new_test_files"] == [f"tests/test_engine_workshop_fake_{p['id'].replace('-', '_')}.py"]
        assert "diff --git a/backend/app/mode_packs/expressions.py" in run["diff"]
        assert "fake edit" in run["diff"]
        assert run["base_commit"] and run["base_commit"] != before["head"]
        assert run["can_approve"] is True and run["can_run"] is False
        assert not (svc.store.worktrees_dir / p["id"]).exists()
        assert not (svc.store.gates_dir / p["id"]).exists()
        # 运行阶段完全不改基地：文件/HEAD/index/status 全同
        assert repo_state(repo) == before
        # 公共响应不泄漏绝对路径
        dumped = json.dumps(run, ensure_ascii=False)
        assert str(tmp_path) not in dumped and str(repo) not in dumped and str(svc.store.root) not in dumped
        # 列表/读取一致
        listed = svc.overview()["proposals"]
        assert len(listed) == 1 and listed[0]["id"] == p["id"] and listed[0]["status"] == "pending_review"

    def test_approve_applies_patch_to_worktree_only_and_second_approve_conflicts(self, tmp_path):
        repo = seed_repo(tmp_path)
        svc = make_service(tmp_path, repo)
        before = repo_state(repo)
        p = create_ready(svc, task_type="runtime_primitive", title="补表达式", request="补一个原语并加测试")
        run = svc.run_proposal(p["id"], 1)
        approved = svc.approve_proposal(p["id"], run["revision"], note="人工审阅通过")
        assert approved["status"] == "approved" and approved["revision"] == 3
        assert approved["approved_at"] and approved["approval_note"] == "人工审阅通过"
        assert approved["applied_files"] == ["backend/app/mode_packs/expressions.py",
                                             f"tests/test_engine_workshop_fake_{p['id'].replace('-', '_')}.py"]
        assert approved["can_run"] is False and approved["can_approve"] is False
        # 文件真的变了，但 HEAD / index / staged 不变；没有 commit / push
        state = repo_state(repo)
        assert state["head"] == before["head"]
        assert state["index"] == before["index"]
        assert state["staged"] == ""
        assert "# fake edit" in (repo / "backend/app/mode_packs/expressions.py").read_text(encoding="utf-8")
        assert (repo / f"tests/test_engine_workshop_fake_{p['id'].replace('-', '_')}.py").is_file()
        assert state["status"] != before["status"]
        # 未涉及的文件/状态保持原样
        assert (repo / "backend/app/models.py").read_text(encoding="utf-8") == "# protected models baseline\n"
        assert (repo / "tests/test_untracked_baseline.py").is_file()
        with pytest.raises(EngineWorkshopError) as ei:
            svc.approve_proposal(p["id"], approved["revision"])
        assert ei.value.status_code == 409

    def test_reject_and_abandon_flows(self, tmp_path):
        repo = seed_repo(tmp_path)
        svc = make_service(tmp_path, repo)
        before = repo_state(repo)
        p = create_ready(svc)
        run = svc.run_proposal(p["id"], 1)
        with pytest.raises(EngineWorkshopError) as ei:
            svc.reject_proposal(p["id"], run["revision"], " ")
        assert ei.value.status_code == 422
        rejected = svc.reject_proposal(p["id"], run["revision"], "越界风险，不合并")
        assert rejected["status"] == "rejected" and rejected["revision"] == 3
        assert rejected["reject_reason"] == "越界风险，不合并"
        assert rejected["can_reject"] is False and rejected["can_run"] is False
        assert repo_state(repo) == before
        with pytest.raises(EngineWorkshopError) as ei:
            svc.approve_proposal(p["id"], rejected["revision"])
        assert ei.value.status_code == 409
        # 草稿放弃
        draft = create_ready(svc, title="未运行草稿", request="先放着以后再运行")
        abandoned = svc.abandon_proposal(draft["id"], draft["revision"])
        assert abandoned["status"] == "abandoned" and abandoned["revision"] == 2
        with pytest.raises(EngineWorkshopError) as ei:
            svc.run_proposal(draft["id"], abandoned["revision"])
        assert ei.value.status_code == 409
        assert repo_state(repo) == before

    def test_failed_runner_can_retry_and_failed_gate_blocks_approval_with_sanitized_evidence(self, tmp_path):
        repo = seed_repo(tmp_path)
        gate = FakeGate(ok=False, tail_with_paths=True)
        svc = make_service(tmp_path, repo, runner=FakeRunner(fail="执行器模拟失败"), gate=gate)
        before = repo_state(repo)
        p = create_ready(svc)
        failed = svc.run_proposal(p["id"], 1)
        assert failed["status"] == "failed" and failed["revision"] == 2
        assert "执行器模拟失败" in failed["error"]
        assert failed["diff"] == "" and failed["gate"] is None
        assert failed["can_run"] is True and failed["can_approve"] is False
        assert not (svc.store.worktrees_dir / p["id"]).exists()
        assert repo_state(repo) == before
        with pytest.raises(EngineWorkshopError) as ei:
            svc.approve_proposal(p["id"], failed["revision"])
        assert ei.value.status_code == 409

        # 失败重试：FakeRunner 成功但门禁失败；证据保留且脱敏
        svc.runner = FakeRunner()
        gate_failed = svc.run_proposal(p["id"], failed["revision"])
        assert gate_failed["status"] == "failed" and gate_failed["revision"] == 3
        assert "门禁未通过" in gate_failed["error"]
        assert gate_failed["gate"]["ok"] is False and gate_failed["diff"]
        assert gate_failed["can_approve"] is False
        dumped = json.dumps(gate_failed, ensure_ascii=False)
        assert str(tmp_path) not in dumped and str(repo) not in dumped and str(svc.store.root) not in dumped
        assert "<worktree>" in json.dumps(gate_failed["gate"], ensure_ascii=False) or "<workshop>" in json.dumps(gate_failed["gate"], ensure_ascii=False)
        assert repo_state(repo) == before, "门禁失败后主工作区必须保持原样"
        with pytest.raises(EngineWorkshopError):
            svc.approve_proposal(p["id"], gate_failed["revision"])

        # 再重试（门禁通过）→ pending → approve；证明 failed 可重跑
        svc.gate_runner = FakeGate(ok=True)
        passed = svc.run_proposal(p["id"], gate_failed["revision"])
        assert passed["status"] == "pending_review" and passed["revision"] == 4
        ok = svc.approve_proposal(p["id"], passed["revision"])
        assert ok["status"] == "approved"
        assert "# fake edit" in (repo / "backend/app/mode_packs/expressions.py").read_text(encoding="utf-8")

    def test_policy_violations_from_runner_fail_without_approval(self, tmp_path):
        repo = seed_repo(tmp_path)
        before = repo_state(repo)
        cases = [
            (FakeRunner(forbidden=True), "白名单"),
            (FakeRunner(skip_test=True), "必须新增"),
            (FakeRunner(skip_source=True), "必须实际修改"),
            (FakeRunner(edit_existing_test=True), "白名单"),
        ]
        for idx, (runner, needle) in enumerate(cases):
            svc = make_service(tmp_path / f"case{idx}", repo, runner=runner)
            p = create_ready(svc, title=f"违规提案{idx}", request="测试白名单拦截")
            out = svc.run_proposal(p["id"], 1)
            assert out["status"] == "failed", (runner.__dict__, out["error"])
            assert needle in out["error"], (needle, out["error"])
            assert out["can_approve"] is False and out["gate"] is None
            assert not (svc.store.worktrees_dir / p["id"]).exists()
            assert repo_state(repo) == before

    def test_stale_revision_conflicts_and_baseline_drift_blocks_approval(self, tmp_path):
        repo = seed_repo(tmp_path)
        svc = make_service(tmp_path, repo)
        p = create_ready(svc)
        with pytest.raises(EngineWorkshopError) as ei:
            svc.run_proposal(p["id"], 99)
        assert ei.value.status_code == 409
        assert svc.get_proposal(p["id"])["status"] == "draft"
        run = svc.run_proposal(p["id"], 1)
        with pytest.raises(EngineWorkshopError) as ei:
            svc.approve_proposal(p["id"], 1)
        assert ei.value.status_code == 409
        # 外部改动基线文件（用户自己编辑）→ 批准必须 409，且不应用新测试/不覆盖用户改动
        base_file = repo / "backend/app/mode_packs/expressions.py"
        user_edit = base_file.read_text(encoding="utf-8") + "# USER EDIT AFTER PROPOSAL\n"
        base_file.write_text(user_edit, encoding="utf-8")
        state_after_user = repo_state(repo)
        with pytest.raises(EngineWorkshopError) as ei:
            svc.approve_proposal(p["id"], run["revision"], note="尝试批准")
        assert ei.value.status_code == 409 and "基线已变化" in ei.value.message
        assert base_file.read_text(encoding="utf-8") == user_edit
        assert not (repo / f"tests/test_engine_workshop_fake_{p['id'].replace('-', '_')}.py").exists()
        assert repo_state(repo) == state_after_user
        still = svc.get_proposal(p["id"])
        assert still["status"] == "pending_review" and still["revision"] == run["revision"]
        # 仍可以拒绝
        rej = svc.reject_proposal(p["id"], run["revision"], "基线已变化，重新提案")
        assert rej["status"] == "rejected"

    def test_agent_runner_unavailable_fails_honestly_and_offline_demo_full_flow_in_temp_repo(self, tmp_path):
        repo = seed_repo(tmp_path, name="repo_demo", real_demo=True)
        before = repo_state(repo)
        # 1) agent 模式但只有 LocalFallback → failed，不假装成功
        svc_unavail = make_service(tmp_path / "unavail", repo,
                                   runner=None, gate=FakeGate(ok=True),
                                   agent_runner=AgentEditRunner(provider_factory=lambda: LocalFallbackLLMProvider()))
        svc_unavail.runner = None
        p0 = create_ready(svc_unavail, title="补 sqrt 原语", request="补一个 sqrt 原语并加测试", runner_mode="agent")
        f0 = svc_unavail.run_proposal(p0["id"], 1)
        assert f0["status"] == "failed" and "未配置可用的助手模型" in f0["error"]
        assert repo_state(repo) == before

        # 2) 离线演示执行器：真实修改 expressions.py / schema.py 并新增定向测试，FakeGate 通过后审批
        svc = make_service(tmp_path / "demo", repo, runner=None, gate=FakeGate(ok=True))
        svc.runner = None
        p = create_ready(svc, task_type="runtime_primitive",
                         title="补 sqrt 公式原语",
                         request="为公式 DSL 补一个 sqrt(x) 纯函数原语，负数报可读错误，并补定向测试。",
                         runner_mode="demo")
        run = svc.run_proposal(p["id"], 1)
        assert run["status"] == "pending_review", run["error"]
        assert run["changed_files"] == [
            {"status": "M", "path": "backend/app/mode_packs/expressions.py"},
            {"status": "M", "path": "backend/app/mode_packs/schema.py"},
            {"status": "A", "path": f"tests/test_engine_workshop_demo_{p['id'].replace('-', '_')}.py"},
        ]
        assert repo_state(repo) == before, "待审批时主工作区必须保持原样"
        assert 'if name == "sqrt":' not in (repo / "backend/app/mode_packs/expressions.py").read_text(encoding="utf-8")
        approved = svc.approve_proposal(p["id"], run["revision"])
        assert approved["status"] == "approved"
        exp = (repo / "backend/app/mode_packs/expressions.py").read_text(encoding="utf-8")
        sch = (repo / "backend/app/mode_packs/schema.py").read_text(encoding="utf-8")
        assert 'if name == "sqrt":' in exp and "math.sqrt(args[0])" in exp
        assert '"sqrt"' in sch
        new_test = repo / f"tests/test_engine_workshop_demo_{p['id'].replace('-', '_')}.py"
        assert new_test.is_file() and "sqrt" in new_test.read_text(encoding="utf-8")
        after = repo_state(repo)
        assert after["head"] == before["head"] and after["staged"] == "" and after["index"] == before["index"]
        assert not (svc.store.worktrees_dir / p["id"]).exists()
        # 临时目录里的新逻辑实际可执行：在新解释器/导入路径下求值 sqrt(9)=3
        code = (
            "import sys; sys.path.insert(0, %s); "
            "from app.mode_packs.expressions import evaluate_formula; "
            "print(evaluate_formula('sqrt(x)', {'x': 9}))"
        ) % json.dumps(str(repo / "backend"))
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0 and proc.stdout.strip() == "3.0", (proc.stdout, proc.stderr)

    def test_public_gate_default_and_base_info(self, tmp_path):
        repo = seed_repo(tmp_path)
        gate = RealGateRunner(deps_root=repo, backend_timeout=5, frontend_timeout=5)
        # 仅检查默认门禁构造不触发外网/真实数据库；不在此运行真实 pytest（由预览 E2E 验证）
        assert gate.backend_timeout == 5 and gate.frontend_timeout == 5
        svc = make_service(tmp_path, repo)
        assert svc.gate_runner is not None
