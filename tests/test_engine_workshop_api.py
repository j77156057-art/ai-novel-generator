# -*- coding: utf-8 -*-
"""引擎工坊 HTTP API 测试（FastAPI TestClient + 临时 git 仓库 + 注入假门禁；不跑真实门禁）。"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.engine_workshop.runners import RunnerError, RunnerOutcome
from app.engine_workshop.service import EngineWorkshopService
from app.engine_workshop.store import EngineWorkshopStore
from app.routers import engine_workshop as ew_api

BASE = "/api/engine-workshop"
PROPOSALS = f"{BASE}/proposals"

ALLOWED_BASELINE = {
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
}


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=True,
    )


def seed_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "api@example.test")
    _git(repo, "config", "user.name", "API Tester")
    for rel, content in ALLOWED_BASELINE.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "baseline")
    return repo


def snapshot_state(repo: Path) -> dict:
    return {
        "head": _git(repo, "rev-parse", "HEAD").stdout.strip(),
        "status": _git(repo, "status", "--porcelain").stdout,
        "index": hashlib.sha256((repo / ".git" / "index").read_bytes()).hexdigest(),
        "staged": _git(repo, "diff", "--cached", "--name-only").stdout,
    }


class ApiFakeRunner:
    mode = "fake"

    def __init__(self, *, fail: str | None = None):
        self.fail = fail

    def run(self, proposal: dict, worktree: Path, *, source_files: list[str]) -> RunnerOutcome:
        if self.fail:
            raise RunnerError(self.fail)
        src = next((p for p in source_files if p.startswith("backend/")), source_files[0])
        target = worktree / src
        target.write_text(target.read_text(encoding="utf-8") + f"# api fake edit {proposal['id']}\n", encoding="utf-8")
        test_rel = f"tests/test_engine_workshop_api_{proposal['id'].replace('-', '_')}.py"
        (worktree / test_rel).write_text("# api fake test\n", encoding="utf-8")
        return RunnerOutcome(
            runner="fake", summary="api fake summary", notes=["api fake note"],
            usage={"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            touched_files=[src, test_rel],
        )


class ApiFakeGate:
    def __init__(self, *, ok: bool = True, path_tail: bool = False):
        self.ok = ok
        self.path_tail = path_tail

    def run(self, *, worktree: Path, changed_files: list[str], gate_dir: Path,
            base_repo: Path | None = None) -> dict:
        tail = f"worktree={worktree}; repo={base_repo}; gate={gate_dir}" if self.path_tail else ""
        return {
            "ok": self.ok, "profiles": ["backend"],
            "checks": [{"name": "backend.fake", "ok": self.ok,
                        "summary": "ok" if self.ok else "fake failed", "tail": tail if not self.ok else "",
                        "duration_ms": 1}],
            "new_tests": [p for p in changed_files if p.startswith("tests/test_engine_workshop_")],
            "executed_tests": list(changed_files), "duration_ms": 1,
        }


@pytest.fixture
def env(tmp_path):
    repo = seed_repo(tmp_path)
    holder: dict = {}

    def configure(*, runner=None, gate=None):
        svc = EngineWorkshopService(
            store=EngineWorkshopStore(tmp_path / "workshop"),
            base_repo=repo, runner=runner if runner is not None else ApiFakeRunner(),
            gate_runner=gate if gate is not None else ApiFakeGate(),
            deps_root=repo,
        )
        holder["svc"] = svc
        return svc

    configure()
    app = FastAPI()
    app.include_router(ew_api.router)
    app.dependency_overrides[ew_api.get_service] = lambda: holder["svc"]
    with TestClient(app) as client:
        yield {"client": client, "repo": repo, "configure": configure,
               "svc": lambda: holder["svc"], "tmp": tmp_path}


def _body(**over):
    body = {
        "task_type": "runtime_primitive", "title": "补一个运行时原语",
        "request": "给公式 DSL 补一个受限原语并新增定向测试", "runner_mode": "agent",
    }
    body.update(over)
    return body


def _create(client, **over):
    resp = client.post(PROPOSALS, json=_body(**over))
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_overview_create_get_and_validation(env):
    client = env["client"]
    ov = client.get(f"{BASE}/overview")
    assert ov.status_code == 200
    data = ov.json()
    assert data["base"]["git_ready"] is True and data["base"]["head"]
    assert {t["task_type"] for t in data["task_types"]} == {"runtime_primitive", "mode_ui", "state_type"}
    assert data["safety_summary"] and data["limits"]["max_diff_bytes"] == 200 * 1024
    assert str(env["tmp"]) not in json.dumps(data, ensure_ascii=False)

    created = _create(client, title="补 sqrt 公式原语", request="给公式 DSL 补 sqrt 原语并加定向测试")
    pid = created["id"]
    assert created["status"] == "draft" and created["revision"] == 1
    assert created["task_label"] == "补运行时原语"
    assert created["can_run"] is True and created["can_approve"] is False
    assert "patch" not in created and "base_hashes" not in created

    got = client.get(f"{PROPOSALS}/{pid}")
    assert got.status_code == 200 and got.json()["id"] == pid
    listed = client.get(f"{BASE}/overview").json()
    assert [p["id"] for p in listed["proposals"]] == [pid]
    assert listed["stats"] == {"draft": 1}
    assert client.get(f"{PROPOSALS}/ep-missing123").status_code == 404

    # 请求体 / 服务校验
    assert client.post(PROPOSALS, json=_body(task_type="rewrite_security")).status_code == 422
    assert client.post(PROPOSALS, json=_body(runner_mode="shell")).status_code == 422
    assert client.post(PROPOSALS, json=_body(title="x")).status_code == 422
    assert client.post(PROPOSALS, json=_body(request="abc")).status_code == 422
    assert client.post(PROPOSALS, json=_body(target_file="backend/app/models.py")).status_code == 422
    assert client.post(PROPOSALS, json=_body(task_type="mode_ui", runner_mode="demo")).status_code == 422
    assert client.post(PROPOSALS, json={**_body(), "junk": 1}).status_code == 422
    assert client.post(PROPOSALS, json={}).status_code == 422
    # 同源保护
    cross = client.post(PROPOSALS, json=_body(), headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 403
    # 失败请求不产生记录
    assert client.get(f"{BASE}/overview").json()["stats"] == {"draft": 1}


def test_run_approve_flow_applies_without_commit_and_guards(env):
    client, repo = env["client"], env["repo"]
    before = snapshot_state(repo)
    created = _create(client, task_type="runtime_primitive", title="补表达式", request="补一个受限原语并加定向测试")
    pid, rev1 = created["id"], created["revision"]
    # 跨站 run 拒绝
    assert client.post(f"{PROPOSALS}/{pid}/run", json={"revision": rev1},
                       headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}).status_code == 403

    run = client.post(f"{PROPOSALS}/{pid}/run", json={"revision": rev1})
    assert run.status_code == 200, run.text
    r = run.json()
    assert r["status"] == "pending_review" and r["revision"] == 2
    assert r["gate"]["ok"] is True and r["gate"]["checks"][0]["name"] == "backend.fake"
    assert r["diff"].startswith("diff --git") and "# api fake edit" in r["diff"]
    assert r["changed_files"][0] == {"status": "M", "path": "backend/app/mode_packs/expressions.py"}
    assert r["changed_files"][1]["status"] == "A"
    assert r["can_approve"] is True and r["can_run"] is False and r["can_reject"] is True
    assert snapshot_state(repo) == before, "待审批阶段不得改主工作区"
    # 运行中的 worktree/gate 临时目录已清理
    assert not (env["svc"]().store.worktrees_dir / pid).exists()
    assert not (env["svc"]().store.gates_dir / pid).exists()

    # 过期 revision / 未审批状态保护
    assert client.post(f"{PROPOSALS}/{pid}/approve", json={"revision": rev1}).status_code == 409
    assert client.post(f"{PROPOSALS}/{pid}/approve", json={"revision": 99}).status_code == 409
    # 批准
    approved = client.post(f"{PROPOSALS}/{pid}/approve", json={"revision": 2, "note": "审阅后批准"})
    assert approved.status_code == 200, approved.text
    a = approved.json()
    assert a["status"] == "approved" and a["revision"] == 3
    assert a["approved_at"] and a["approval_note"] == "审阅后批准"
    assert a["applied_files"] == ["backend/app/mode_packs/expressions.py",
                                  f"tests/test_engine_workshop_api_{pid.replace('-', '_')}.py"]
    assert a["can_approve"] is False and a["can_run"] is False
    # 工作树变了但未 commit / 未暂存 / 未 push
    after = snapshot_state(repo)
    assert after["head"] == before["head"]
    assert after["index"] == before["index"]
    assert after["staged"] == ""
    assert after["status"] != before["status"]
    assert "# api fake edit" in (repo / "backend/app/mode_packs/expressions.py").read_text(encoding="utf-8")
    assert (repo / f"tests/test_engine_workshop_api_{pid.replace('-', '_')}.py").is_file()
    # 终态保护
    assert client.post(f"{PROPOSALS}/{pid}/run", json={"revision": 3}).status_code == 409
    assert client.post(f"{PROPOSALS}/{pid}/approve", json={"revision": 3}).status_code == 409
    assert client.post(f"{PROPOSALS}/{pid}/reject", json={"revision": 3, "reason": "已批准"}).status_code == 409
    assert client.post(f"{PROPOSALS}/{pid}/abandon", json={"revision": 3}).status_code == 409


def test_gate_failure_blocks_approval_and_retry_then_reject_or_abandon(env):
    client, repo = env["client"], env["repo"]
    env["configure"](gate=ApiFakeGate(ok=False, path_tail=True))
    before = snapshot_state(repo)
    p = _create(client, title="门禁失败样例", request="补一个原语并新增定向测试")
    pid = p["id"]
    failed = client.post(f"{PROPOSALS}/{pid}/run", json={"revision": 1})
    assert failed.status_code == 200, failed.text
    f = failed.json()
    assert f["status"] == "failed" and f["revision"] == 2
    assert "门禁未通过" in f["error"] and f["gate"]["ok"] is False
    assert f["can_run"] is True and f["can_approve"] is False and f["can_reject"] is False
    assert snapshot_state(repo) == before
    # 失败证据脱敏：不泄漏绝对机器路径
    dumped = json.dumps(f, ensure_ascii=False)
    assert str(env["tmp"]) not in dumped and str(repo) not in dumped
    assert "<worktree>" in dumped or "<repo>" in dumped or "<workshop>" in dumped
    assert client.post(f"{PROPOSALS}/{pid}/approve", json={"revision": 2}).status_code == 409
    # 失败后可重试；这次门禁通过 → pending → 拒绝
    env["svc"]().gate_runner = ApiFakeGate(ok=True)
    passed = client.post(f"{PROPOSALS}/{pid}/run", json={"revision": 2})
    assert passed.status_code == 200 and passed.json()["status"] == "pending_review"
    rev = passed.json()["revision"]
    assert rev == 3
    # 拒绝理由校验
    assert client.post(f"{PROPOSALS}/{pid}/reject", json={"revision": rev, "reason": " "}).status_code == 422
    assert client.post(f"{PROPOSALS}/{pid}/reject", json={"revision": rev, "reason": "   "}).status_code == 422
    assert client.post(f"{PROPOSALS}/{pid}/reject", json={"revision": rev - 1, "reason": "过期"}).status_code == 409
    rejected = client.post(f"{PROPOSALS}/{pid}/reject", json={"revision": rev, "reason": "越界风险，不合并"})
    assert rejected.status_code == 200
    rj = rejected.json()
    assert rj["status"] == "rejected" and rj["revision"] == rev + 1
    assert rj["reject_reason"] == "越界风险，不合并" and rj["can_run"] is False
    assert snapshot_state(repo) == before
    assert client.post(f"{PROPOSALS}/{pid}/approve", json={"revision": rj["revision"]}).status_code == 409

    # 草稿放弃
    draft = _create(client, title="不运行的草稿", request="直接放弃的测试提案")
    wrong_rev = client.post(f"{PROPOSALS}/{draft['id']}/abandon", json={"revision": 9})
    assert wrong_rev.status_code == 409
    ab = client.post(f"{PROPOSALS}/{draft['id']}/abandon", json={"revision": draft["revision"]})
    assert ab.status_code == 200 and ab.json()["status"] == "abandoned" and ab.json()["revision"] == 2
    assert client.post(f"{PROPOSALS}/{draft['id']}/run", json={"revision": 2}).status_code == 409
    assert client.post(f"{PROPOSALS}/{draft['id']}/abandon", json={"revision": 2}).status_code == 409
    assert snapshot_state(repo) == before


def test_runner_failure_returns_failed_record_and_never_approves(env, tmp_path):
    client, repo = env["client"], env["repo"]
    env["configure"](runner=ApiFakeRunner(fail="模型/执行器模拟失败"))
    before = snapshot_state(repo)
    p = _create(client, title="执行器失败样例", request="执行器失败时不能产生可批准补丁")
    out = client.post(f"{PROPOSALS}/{p['id']}/run", json={"revision": 1})
    assert out.status_code == 200
    rec = out.json()
    assert rec["status"] == "failed" and "模型/执行器模拟失败" in rec["error"]
    assert rec["gate"] is None and rec["diff"] == "" and rec["can_approve"] is False
    assert snapshot_state(repo) == before
    # 批准失败记录一定是 4xx（而不是应用到主工作区）
    resp = client.post(f"{PROPOSALS}/{p['id']}/approve", json={"revision": rec["revision"]})
    assert resp.status_code == 409
    # 非 RuntimeError 的门禁异常也必须落为 failed（不能留 running）
    class ExplodingGate:
        def run(self, **kwargs):
            raise RuntimeError("gate exploded with /secret/path maybe")
    env["configure"](gate=ExplodingGate())
    p2 = _create(client, title="门禁异常样例", request="门禁抛异常时提案必须失败并清理")
    out2 = client.post(f"{PROPOSALS}/{p2['id']}/run", json={"revision": 1})
    assert out2.status_code == 200
    rec2 = out2.json()
    assert rec2["status"] == "failed" and "RuntimeError" in rec2["error"]
    assert rec2["can_approve"] is False
    assert not (env["svc"]().store.worktrees_dir / p2["id"]).exists()
    assert snapshot_state(repo) == before
