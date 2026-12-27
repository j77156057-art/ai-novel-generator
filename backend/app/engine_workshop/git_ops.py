# -*- coding: utf-8 -*-
"""引擎工坊的 git 隔离操作：工作树基线快照 → 临时 worktree → 收集补丁 → 门禁 → 审批应用。

设计要点：
- **不修改主分支、不暂存/提交用户工作区、不 push**。基线快照用临时 index
  （`GIT_INDEX_FILE` 指向临时文件）+ `git write-tree` + `git commit-tree` 生成
  悬空 commit，把当前已跟踪 + 未跟踪但未忽略的改动都纳入 worktree；用户自己的
  `.git/index` 与 HEAD 完全不动。
- worktree 跑完即移除；补丁与门禁证据存到提案记录里，审批时只把已审查的 patch
  用 `git apply` 应用到基线仓库的**工作树**（不提交、不 push），应用前逐文件
  校验内容哈希，发现基线变化就拒绝（409），避免覆盖用户新改动。
- 所有命令使用参数数组、无 shell；路径一律只接受仓库相对路径。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Iterable

_GIT_TIMEOUT = 180


class GitError(RuntimeError):
    """git 操作失败（可读消息；不包含密钥/环境）。"""


class GitApplyConflict(GitError):
    """审批应用补丁时基线已变化或补丁无法干净应用。"""


def _env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.update({
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_PAGER": "cat",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_AUTHOR_NAME": "Engine Workshop",
        "GIT_AUTHOR_EMAIL": "engine-workshop@local",
        "GIT_COMMITTER_NAME": "Engine Workshop",
        "GIT_COMMITTER_EMAIL": "engine-workshop@local",
        # 无论用户全局 core.autocrlf 怎么设，工坊的基线快照/补丁/哈希都按原始字节处理，
        # 避免 LF↔CRLF 转换导致「基线哈希不匹配」或补丁上下文找不到。
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "core.autocrlf",
        "GIT_CONFIG_VALUE_0": "false",
        "GIT_CONFIG_KEY_1": "core.safecrlf",
        "GIT_CONFIG_VALUE_1": "false",
    })
    if extra:
        env.update(extra)
    return env


def run_git(repo: Path, args: list[str], *, env_extra: dict[str, str] | None = None,
            check: bool = True, timeout: int = _GIT_TIMEOUT,
            input_text: str | None = None) -> subprocess.CompletedProcess:
    repo = Path(repo).resolve()
    cmd = ["git", "-C", str(repo), *args]
    # 一律走二进制 + 显式 UTF-8 编解码：Windows 上 text=True 的 stdin 会把 LF 补丁
    # 自动翻成 CRLF，导致 `git apply` 上下文匹配失败。
    payload = input_text.encode("utf-8") if input_text is not None else None
    try:
        proc = subprocess.run(
            cmd, capture_output=True, input=payload, timeout=timeout, env=_env(env_extra),
        )
        stdout = (proc.stdout or b"").decode("utf-8", errors="replace")
        stderr = (proc.stderr or b"").decode("utf-8", errors="replace")
    except FileNotFoundError as exc:
        raise GitError("找不到 git 命令；无法使用隔离 worktree") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {' '.join(args[:2])} 超时（{timeout}s）") from exc
    if check and proc.returncode != 0:
        detail = (stderr or stdout or "").strip().splitlines()
        tail = "；".join(detail[-3:]) if detail else f"exit {proc.returncode}"
        raise GitError(f"git {' '.join(args[:2])} 失败：{tail[:500]}")
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def _git_bytes(repo: Path, args: list[str], *, timeout: int = _GIT_TIMEOUT) -> subprocess.CompletedProcess:
    repo = Path(repo).resolve()
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, timeout=timeout, env=_env(),
    )


def git_head(repo: Path) -> str:
    return run_git(repo, ["rev-parse", "--verify", "HEAD"]).stdout.strip()


def git_info(repo: Path) -> dict[str, Any]:
    """只读基地信息（给 overview 展示；不暴露绝对路径）。"""
    repo = Path(repo).resolve()
    try:
        if not repo.exists():
            return {"git_ready": False, "error": "基地仓库目录不存在"}
        inside = run_git(repo, ["rev-parse", "--is-inside-work-tree"], check=False)
        if inside.returncode != 0 or inside.stdout.strip() != "true":
            return {"git_ready": False, "error": "当前基地不是 git 仓库，无法创建隔离 worktree"}
        head = git_head(repo)
        branch = run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"], check=False).stdout.strip()
        if branch == "HEAD":
            branch = ""
        return {"git_ready": True, "branch": branch, "head": head, "head_short": head[:10]}
    except GitError as exc:
        return {"git_ready": False, "error": str(exc)}


def snapshot_working_tree(repo: Path) -> dict[str, str]:
    """把当前工作树（已跟踪 + 未跟踪未忽略文件）快照成悬空基线 commit。

    返回 `{baseline_commit, head}`。用户的 HEAD / index / 工作区不变；仅在对象库留下
    悬空对象，不会出现在任何分支上。
    """
    repo = Path(repo).resolve()
    info = git_info(repo)
    if not info.get("git_ready"):
        raise GitError(str(info.get("error") or "基地 git 不可用"))
    head = str(info["head"])
    tmpdir = Path(tempfile.mkdtemp(prefix="engine-workshop-index-"))
    index_path = tmpdir / "index"
    env_extra = {"GIT_INDEX_FILE": str(index_path)}
    try:
        run_git(repo, ["read-tree", head], env_extra=env_extra)
        run_git(repo, ["add", "-A", "--", "."], env_extra=env_extra, timeout=240)
        tree = run_git(repo, ["write-tree"], env_extra=env_extra).stdout.strip()
        if not tree:
            raise GitError("无法生成基线 tree")
        commit = run_git(
            repo,
            ["commit-tree", tree, "-p", head, "-m", "engine-workshop baseline snapshot"],
            env_extra=env_extra,
        ).stdout.strip()
        if not commit:
            raise GitError("无法生成基线 commit")
        return {"baseline_commit": commit, "head": head}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def add_worktree(repo: Path, worktree_path: Path, commit: str) -> Path:
    worktree_path = Path(worktree_path).resolve()
    worktree_path.parent.mkdir(parents=True, exist_ok=True)
    if worktree_path.exists():
        remove_worktree(repo, worktree_path)
    run_git(repo, ["worktree", "add", "--detach", str(worktree_path), commit], timeout=180)
    return worktree_path


def remove_worktree(repo: Path, worktree_path: Path) -> None:
    """移除工坊自己创建的 worktree；不触碰基地工作区。"""
    worktree_path = Path(worktree_path)
    if worktree_path.exists():
        proc = run_git(repo, ["worktree", "remove", "--force", str(worktree_path)], check=False)
        if proc.returncode != 0 and worktree_path.exists():
            # 清掉 worktree 内部可能的 node_modules junction（只删除链接本身）。
            link = worktree_path / "frontend" / "node_modules"
            if link.exists() or link.is_symlink():
                _remove_link(link)
            shutil.rmtree(worktree_path, ignore_errors=True)
    run_git(repo, ["worktree", "prune"], check=False)


def _remove_link(path: Path) -> None:
    """只移除目录 junction/符号链接，绝不递归删除链接目标。"""
    try:
        if os.path.lexists(path):
            os.rmdir(path)
    except OSError:
        try:
            os.unlink(path)
        except OSError:
            pass


def ensure_node_modules_link(deps_root: Path, worktree: Path) -> Path | None:
    """为 worktree 的 frontend 临时挂上 node_modules 目录链接（不进入 git diff）。"""
    deps = Path(deps_root).resolve() / "frontend" / "node_modules"
    if not deps.is_dir():
        return None
    link = Path(worktree).resolve() / "frontend" / "node_modules"
    if link.exists() or link.is_symlink():
        return link
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        import _winapi  # type: ignore[import-not-found]
        _winapi.CreateJunction(str(deps), str(link))
        return link
    except Exception:  # noqa: BLE001
        pass
    try:
        os.symlink(str(deps), str(link), target_is_directory=True)
        return link
    except OSError:
        return None


def remove_node_modules_link(worktree: Path) -> None:
    _remove_link(Path(worktree) / "frontend" / "node_modules")


def stage_and_collect(worktree: Path, baseline: str) -> dict[str, Any]:
    """暂存 worktree 内全部变更并收集 name-status / numstat（拒绝二进制与重命名）。"""
    run_git(worktree, ["add", "-A", "--", "."], timeout=180)
    ns = run_git(
        worktree,
        ["diff", "--cached", "--name-status", "--find-renames", "--no-ext-diff", baseline, "--"],
    ).stdout
    num = run_git(
        worktree,
        ["diff", "--cached", "--numstat", "--find-renames", "--no-ext-diff", baseline, "--"],
    ).stdout
    binary_paths: set[str] = set()
    for line in num.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) >= 3 and (parts[0] == "-" or parts[1] == "-"):
            binary_paths.add(parts[-1].replace("\\", "/"))
    entries: list[dict[str, str]] = []
    for line in ns.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            raise GitError("无法解析变更列表")
        status = parts[0]
        path = parts[-1].replace("\\", "/")
        if status[0] in {"R", "C"}:
            raise GitError(f"不允许重命名/复制文件：{path}")
        if status not in {"M", "A"}:
            raise GitError(f"不允许的变更类型 {status}：{path}")
        if path in binary_paths:
            raise GitError(f"不允许二进制变更：{path}")
        entries.append({"status": status, "path": path})
    entries.sort(key=lambda item: item["path"])
    return {"entries": entries, "binary": sorted(binary_paths)}


def diff_text(worktree: Path, baseline: str) -> str:
    proc = run_git(
        worktree,
        ["diff", "--cached", "--no-color", "--no-ext-diff", "--find-renames",
         "--src-prefix=a/", "--dst-prefix=b/", baseline, "--"],
    )
    return proc.stdout


def baseline_hashes(worktree: Path, baseline: str, paths: Iterable[str]) -> dict[str, str | None]:
    """返回路径在基线 commit 中的 sha256；基线中不存在（新增文件）→ None。"""
    out: dict[str, str | None] = {}
    for path in paths:
        proc = _git_bytes(Path(worktree), ["show", f"{baseline}:{path}"])
        out[path] = hashlib.sha256(proc.stdout).hexdigest() if proc.returncode == 0 else None
    return out


def file_sha256(path: Path) -> str | None:
    p = Path(path)
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def apply_patch_to_working_tree(repo: Path, patch_text: str,
                                expected_before: dict[str, str | None]) -> list[str]:
    """把已审批的补丁应用到基地仓库**工作树**（不暂存、不提交、不 push）。

    应用前逐个校验 pending 文件的当前 sha256 是否仍等于生成补丁时的基线哈希；
    任一文件已变化 → GitApplyConflict，不写入任何文件。`git apply --check` 先验证
    可干净应用，再真正应用。
    """
    repo = Path(repo).resolve()
    patch = str(patch_text or "")
    if not patch.strip():
        raise GitApplyConflict("提案没有可应用的补丁")
    if len(patch.encode("utf-8")) > 300 * 1024:
        raise GitApplyConflict("补丁过大，拒绝应用")
    for path, expected in expected_before.items():
        rel = Path(path)
        if rel.is_absolute() or ".." in rel.parts:
            raise GitApplyConflict(f"非法路径：{path}")
        target = repo / rel
        current = file_sha256(target)
        if expected is None:
            if current is not None:
                raise GitApplyConflict(f"基线已变化：{path} 已存在（审批前被创建）")
        else:
            if current is None:
                raise GitApplyConflict(f"基线已变化：{path} 已不存在")
            if current != expected:
                raise GitApplyConflict(f"基线已变化：{path} 在提案生成后被修改；请重新生成提案")
    check = run_git(repo, ["apply", "--check", "--whitespace=nowarn", "-"], check=False,
                    input_text=patch, timeout=60)
    if check.returncode != 0:
        detail = (check.stderr or check.stdout or "").strip().splitlines()
        raise GitApplyConflict("补丁无法干净应用：" + ("；".join(detail[-2:])[:400] if detail else "上下文不匹配"))
    applied = run_git(repo, ["apply", "--whitespace=nowarn", "-"], check=False,
                      input_text=patch, timeout=60)
    if applied.returncode != 0:
        detail = (applied.stderr or applied.stdout or "").strip().splitlines()
        raise GitApplyConflict("补丁应用失败：" + ("；".join(detail[-2:])[:400] if detail else "未知错误"))
    return list(expected_before.keys())


__all__ = [
    "GitError", "GitApplyConflict", "run_git", "git_info", "git_head",
    "snapshot_working_tree", "add_worktree", "remove_worktree",
    "ensure_node_modules_link", "remove_node_modules_link", "stage_and_collect",
    "diff_text", "baseline_hashes", "file_sha256", "apply_patch_to_working_tree",
]
