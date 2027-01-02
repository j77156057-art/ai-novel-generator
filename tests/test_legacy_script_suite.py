"""把 `backend/` 下老式 `sys.exit()` 测试脚本纳入门禁。

## 为什么需要这一层

`backend/tests/` 与 `backend/test_*.py` 里的 44 个文件**不是 pytest 用例**：它们
在模块级跑断言、末尾 `sys.exit(0/1)`。pytest 直接收会 `INTERNALERROR: SystemExit`，
所以它们长期游离在门禁之外。

代价已经真实发生过：`provider.chat()` 在 v2.6 加了 `stop_sequences` 之后，其中
`test_p0_regression.py` / `test_summary_tree.py` **静默失效**——门禁一直绿，没人知道
它们已经断了。这正是本文件要堵的洞。

## 做法

每个脚本一个参数化用例，用子进程跑，断言退出码 0。脚本本身一行不改（它们自带
`check()` 计数与退出码语义），改了反而容易破坏原有断言。

## 安全措施

1. 每个子进程的 `DATABASE_URL` 指向临时库（尊重 settings 的脚本走临时库）；
2. `cwd` 固定为 `backend/`（脚本内部有相对路径假设）；
3. **真实库守卫**：跑前跑后核对 `novel_demo.db` / `novel_dev.db` 的大小与 mtime，
   任何一个变了就让本文件失败。防的是将来有人把某个脚本改成写真实库——
   那种改动在这里会被当场抓住，而不是默默污染数据。
"""
from __future__ import annotations
import tempfile

import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import _db_logical_fingerprint  # noqa: E402

_BACKEND = Path(__file__).resolve().parent.parent / "backend"
_REPO = _BACKEND.parent
#: 子进程用的解释器：**跟随跑 pytest 的那个解释器**，不要写死某个 venv 路径。
#:
#: 2026-12-24 修复：原先是 `_BACKEND / "venv" / "Scripts" / "python.exe"`，把
#: 「Windows + backend/venv 存在」两个环境假设都写进了门禁。venv 不入库
#: （`git ls-files backend/venv` 为空），所以在 worktree 与 CI（ubuntu）上
#: 230 条参数化用例**全部**在 `assert _PY.exists()` 处失败——门禁恒红，且失败
#: 原因（找不到解释器）与脚本本身无关，会掩盖真实回归。
#:
#: 用 `sys.executable` 与 `tests/test_db_isolation.py:75` 已有的子进程写法一致：
#: 父进程能 import app，子进程就同样能，不引入第二套环境。
_PY = Path(sys.executable)
_TIMEOUT = 180
#: 临时库目录。**每个脚本一个独立文件**——否则某个脚本 drop_all/create_all 会串味到下一个。
_TMP_DIR = Path(tempfile.gettempdir()) / "legacy_gate"

#: 脚本可能打开的真实库（相对 backend/）。跑前跑后必须原样。
_REAL_DBS = ("novel_demo.db", "novel_dev.db")

#: 已由根 pytest 真正收集的 backend/tests 文件。它们是 pytest 风格，被当子进程
#: 直跑只会 import 后 exit 0（假绿），所以这里排除、由 pytest.ini 的 testpaths
#: 负责执行断言。新增同类文件时两边同步。
_PYTEST_COLLECTED = {
    "test_auto_evolution_wiring.py",
    "test_continuity.py",
    "test_continuity_repair.py",
    "test_continuity_scan.py",
    "test_corpus_pipeline.py",
    "test_deletion_test.py",
    "test_dialogue_turn_split.py",
    "test_engine_units.py",
    "test_eval_lenses.py",
    "test_generation_status.py",
    "test_genre_profile.py",
    "test_item_identity.py",
    "test_item_ledger.py",
    "test_object_continuity.py",
    "test_object_ledger.py",
    "test_kg_entity_book_scope.py",
    "test_metaphor_audit.py",
    "test_opening_variety.py",
    "test_outline_repair.py",
    "test_outline_state_generator.py",
    "test_plot_novelty.py",
    "test_plot_state.py",
    "test_prose_contract.py",
    "test_qa_repair_job.py",
    "test_rule_cards.py",
    "test_rule_feedback.py",
    "test_scene_types.py",
    "test_segment_chapter_assignment.py",
    "test_semantic_repair.py",
    "test_story_capacity.py",
    "test_story_plan.py",
    "test_story_quality.py",
    "test_structure_check_reasons.py",
    "test_style_attribution.py",
    "test_style_deep_dims.py",
    "test_voice_cards.py",
    "test_voice_exemplars.py",
    # 批次 1/2 新增（2026-12-25）：pytest 风格，已由根收集真正执行，
    # 不能再被当子进程白跑一次。**新增同类文件时两边同步。**
    "test_ai_flavor_catalog.py",
    "test_deslop_guard.py",
    "test_deslop_rounds.py",
    "test_deslop_restore.py",
    "test_qa_core3_deslop.py",
    # 2027-01-01 旧文风蒸馏引擎彻底删除：`test_evidence_quotes.py` /
    # `test_stat_evidence.py` 只测已删的 `app.style.narrative._validate_evidence`
    # 与 `_is_statistical_evidence`，整文件删除，白名单同步去掉，否则会因
    # 文件不存在在 `_discover()` 里静默少跑而不报（且 pytest 收集直接报错）。
}

#: 已知有缺陷的老脚本：**仍然跑**（让真实库守卫覆盖到它），但不作为通过条件。
#: 用 `xfail(strict=False)`：不阻塞门禁；若有人把它修好，会以 XPASS 显现。
#:
#: 2026-11-30 起为空，两条都已修好：
#:
#: - `concurrent_assistant_qa.py`：20 线程并发实测 8/8 通过、0 错误
#:   （elapsed 0.7–1.4s）。它本该撞 `database is locked` 却不再撞——sqlite 的
#:   busy timeout（5s）足以让 20 个短事务排队；早期失败来自旧实现的 provider
#:   缓存竞争，已不可复现。
#: - `test_v30_integration.py`：三处断言过期，逐条核对后修正（见该文件注释）：
#:   ① 5262dcb 把同步/流式续写收敛到共享主链 `_after_commit`，入队点从 3 变 2；
#:   ② 2026-10-29 起 `check_foreshadow_expiry` 要求「回收章晚于埋下章 + 正文有
#:      章号证据」，原夹具 `pf=1/planted=1` 违反该判据（判成未知不报，是正确行为）。
#:   实测 34/34 通过，且**不调真实 LLM**（`flush_project` 在无 provider 时降级跳过）。
_KNOWN_BROKEN: dict[str, str] = {}


#: 显式排除：仍以 skip 出现在门禁里（理由可见），不是静默丢掉。
#:
#: 2026-11-30 起为空：`test_v30_stress.py` 已修好。它的合成语料原先用全局
#: `random`，落库与入队各调一次 `synth_text` 会得到**不同文本**，写侧文本归属门
#: 逐字比对判 `text_mismatch`，整批产物被隔离（100 段时实体表为 0）。改为按段号
#: 确定的局部随机源后，正文与入队文本逐字一致、抽取角色与正文同源，实测
#: 7/7 通过（100+1000+3000 段约 75s，仍在 180s 超时内）。
_EXCLUDED: dict[str, str] = {}


def _discover() -> list[Path]:
    """收集待跑脚本（绝对路径）。

    三组：
      1. `backend/tests/test_*.py` —— 老式 sys.exit 脚本（v3.0 KG 等）；
         pytest 风格、已进根收集的文件（`_PYTEST_COLLECTED`）不在此列
      2. `backend/test_*.py`       —— 更早的一批
      3. `tests/concurrent_*.py`   —— 并发压测脚本。**必须纳入**：它们曾因
         `from app.db import engine` + `drop_all` 且无 DATABASE_URL 覆盖，
         在 backend/ 下直接跑就能清掉真实库（与 2026-10-17 事故同类暴露面）。
    """
    found: list[Path] = []
    # 递归：脚本放进子目录（如 `tests/stress/`）也要自动进参数表，避免静默漏跑。
    found += [p for p in sorted((_BACKEND / "tests").rglob("test_*.py"))
              if p.name not in _PYTEST_COLLECTED]
    found += sorted(_BACKEND.glob("test_*.py"))
    found += sorted((_REPO / "tests").glob("concurrent_*.py"))
    return found


def _params() -> list:
    out = []
    for p in _discover():
        rel = p.relative_to(_REPO).as_posix().replace("/", "·")
        if p.name in _EXCLUDED:
            out.append(pytest.param(
                p, marks=pytest.mark.skip(reason=_EXCLUDED[p.name]), id=rel))
            continue
        reason = _KNOWN_BROKEN.get(p.name)
        if reason:
            out.append(pytest.param(
                p, marks=pytest.mark.xfail(reason=reason, strict=False), id=rel))
        else:
            out.append(pytest.param(p, id=rel))
    return out


SCRIPTS = _params()


def _db_fingerprint() -> dict[str, dict | None]:
    """真实库的**逻辑**指纹（schema + 行数 + 小表内容，跳过 kg.worker.* 心跳）。

    不能用整文件字节：别的会话在跑生成/回填时，KG worker 每 15s 写一次心跳，
    整库 sha256 必变。口径见 `conftest._db_logical_fingerprint`。
    """
    out: dict[str, dict | None] = {}
    for name in _REAL_DBS:
        p = _BACKEND / name
        if p.exists():
            out[name] = _db_logical_fingerprint(str(p))
    return out


@pytest.fixture(scope="module")
def real_db_untouched():
    """真实库守卫：本文件跑完后，真实库除心跳外必须一字未变。

    2026-12-24 补：原先只比对 `before` 里已存在的库，**新建**的真实库不在检测
    范围内。实测抓到 `backend/test_m3_relations.py:117` 硬编码
    `create_engine("sqlite:///novel_demo.db")`——SQLAlchemy 连不存在的 sqlite
    文件会直接创建它，于是子进程在 `backend/` 下凭空造出一个真实库文件
    （0 字节）。这个脚本此前因解释器路径失效从没真正跑过，修复路径后第一次
    跑通就暴露了。`created` 一栏专门抓这种「从无到有」。
    """
    before = _db_fingerprint()
    yield
    after = _db_fingerprint()
    changed = [k for k in before if before[k] != after.get(k)]
    created = [k for k in after if k not in before]
    assert not changed and not created, (
        f"真实库被测试脚本改动了：changed={changed} created={created}。\n"
        f"改动前 {before} / 改动后 {after}\n"
        "门禁绝不允许写真实库——请让脚本改用临时库（DATABASE_URL 或 :memory:）。\n"
        "（ps. schema / 行数 / 小表内容任一变化都算；只有 app_settings 的 "
        "kg.worker.* 心跳行被忽略。created 指脚本新建了原本不存在的真实库文件，"
        "常见成因是 create_engine 硬编码相对路径——sqlite 会自动创建该文件。）"
    )


@pytest.mark.parametrize("script", SCRIPTS)
def test_legacy_script_passes(script: Path, real_db_untouched):
    """该脚本必须以退出码 0 结束（其内部 check() 计数决定 0/1）。"""
    assert _PY.exists(), f"找不到解释器：{_PY}"
    label = script.relative_to(_REPO).as_posix()
    _TMP_DIR.mkdir(parents=True, exist_ok=True)
    db_file = _TMP_DIR / (script.stem + ".db")
    # 连同 -wal / -shm 一起删：上一次超时留下的 WAL 可能仍被锁住，
    # 只删主库文件会让下一次子进程在打开库时死等。
    for suffix in ("", "-wal", "-shm"):
        stale = db_file.with_name(db_file.name + suffix)
        if stale.exists():
            try:
                stale.unlink()
            except OSError:
                pass
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
    env["PYTHONIOENCODING"] = "utf-8"
    # 脚本按路径执行时 sys.path[0] 是脚本所在目录（backend/tests），不是 backend/。
    # 自带 sys.path 插入的老脚本能 import app，pytest 风格的几个（test_kg_canon_source
    # 等）没有这一步 → ModuleNotFoundError。用 PYTHONPATH 补上，脚本一行不改。
    env["PYTHONPATH"] = str(_BACKEND) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    try:
        r = subprocess.run(
            [str(_PY), str(script)], cwd=str(_BACKEND), env=env,
            capture_output=True, timeout=_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"{label} 超时（>{_TIMEOUT}s）——可能死锁或等待外部服务")

    if r.returncode != 0:
        out = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
        err = (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        tail = "\n".join((out[-12:] + err[-12:]))
        pytest.fail(f"{label} 退出码 {r.returncode}\n--- 输出尾部 ---\n{tail}")
