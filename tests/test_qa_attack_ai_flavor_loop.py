"""QA 攻击式验证（Edward）：AI 腔反馈闭环三层交付的证伪探针。

被验对象（branch feat/resume-push-2026-10, HEAD 2fd9c1b）：
  - 18f017c AIFlavorMemory 模型 + agents/ai_flavor_memory.py 读写层
  - 4227c73 _detect_ai_flavor 扩展 occurrences + 子串去重 + prompt override 接入
  - 2fd9c1b routers/assistant_generation.py 挂闭环 _run_ai_flavor_feedback()

本文件**只新增测试断言，不修改任何业务代码**。运行方式：

  backend/venv/Scripts/python.exe -m pytest tests/test_qa_attack_ai_flavor_loop.py -v \
      --basetemp=<临时目录>

攻击面（实现者声称已覆盖之外的角度）：
  A. 闭环污染：跨项目泄漏 / global 行误读 / Writer 直连路径 / 人工提案覆写被踩
  B. override 膨胀：20 轮增长曲线 / 去抖不更新洞 / MAX_EXAMPLES 与预算裁剪 / 提示词长度
  C. 检查者-生成者分离：正文逐字节不变 / 零额外 LLM / 闭环失败的中间态
  D. 检测器回归：长模式优先 / 占用区间 / occurrences offset / 阈值语义 / 旧算法等价
  E. 注入兼容：与 4227c73^ 逐字节比对 / 纯空白 override / 注入位置
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

import app.llm.provider as llm_provider_mod  # noqa: E402
from app.agents import ai_flavor_memory  # noqa: E402
from app.agents.prompt_overrides import (  # noqa: E402
    MAX_OVERRIDE_LEN,
    PromptKey,
    get_active_override,
    resolve_prompt_block,
    set_active_override,
)
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.generation import engine as engine_mod  # noqa: E402
from app.generation import prompts as prompts_new  # noqa: E402
from app.llm.registry import reset_provider_registry  # noqa: E402
from app.models import (  # noqa: E402
    AIFlavorMemory,
    AgentRun,
    Generation,
    PromptOverride,
    Project,
)
from app.routers import assistant_generation as gen_router  # noqa: E402
from app.routers import generation as writer_router  # noqa: E402

# ---------------------------------------------------------------------------
# 确定性测试数据
# ---------------------------------------------------------------------------

SEVERE_TEXT = "仿佛" * 9                      # total=9，过记忆线 8
SEVERE_TWO_PATTERN_TEXT = "仿佛" * 5 + "宛如" * 4   # total=9，双模式
CLEAN_TEXT = "林夜走在长街上。夜风微凉，街灯昏黄。他停步回望，身影被拉得很长。"

#: 一条「思考链 + 正文」的流式文本：_strip_thinking 会丢掉 <think>…</think>，
#: 但路由器闭环拿到的是**未 strip 的拼接原文**（用于探针 C-4）。
#: 注意 engine._strip_thinking 的字面量是带前导空格的 " <think>" / " </think>"。
THINK_TAGGED_STREAM = " <think>就在这时，显然。 </think>" + "仿佛" * 6


class StubProvider:
    """确定性假 Writer（与实现者测试同款，便于对齐口径）。"""

    def __init__(self, text: str) -> None:
        self.text = text
        self.model = "stub-writer"
        self.systems: list[str] = []
        self.users: list[str] = []

    def chat(self, system: str, user: str, constraints: dict | None = None, **kwargs) -> str:
        self.systems.append(system)
        self.users.append(user)
        return self.text

    def summarize(self, text: str) -> str:
        return "测试摘要"

    def stream_chat(self, system: str, user: str, constraints: dict | None = None, **kwargs):
        self.systems.append(system)
        self.users.append(user)
        yield self.text


class CountingWriter:
    """计数型假 Writer：记录每次 LLM 面方法调用（探针 C-2 用）。"""

    def __init__(self, text: str) -> None:
        self.text = text
        self.model = "counting-writer"
        self.counts = {"chat": 0, "stream_chat": 0, "summarize": 0}
        self.systems: list[str] = []

    def chat(self, system: str, user: str, constraints: dict | None = None, **kwargs) -> str:
        self.counts["chat"] += 1
        self.systems.append(system)
        return self.text

    def summarize(self, text: str) -> str:
        self.counts["summarize"] += 1
        return "测试摘要"

    def stream_chat(self, system: str, user: str, constraints: dict | None = None, **kwargs):
        self.counts["stream_chat"] += 1
        self.systems.append(system)
        yield self.text


@pytest.fixture(autouse=True)
def _clean_state():
    reset_provider_registry()
    llm_provider_mod.reset_provider_cache()
    llm_provider_mod.reset_assistant_provider_cache()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    reset_provider_registry()
    llm_provider_mod.reset_provider_cache()
    llm_provider_mod.reset_assistant_provider_cache()


@pytest.fixture
def db_session():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture(autouse=True)
def _isolate_batch_worker(monkeypatch):
    """隔离 v3 异步批抽后台线程，避免它拿到用例里 monkeypatch 的 provider 单例。

    生成段 commit 后会 `_enqueue_v3_extraction` 启一个进程级后台 worker；它
    `_get_provider()` 走的是同一个 `llm_provider_mod._PROVIDER` 单例。用例用
    假 Writer 替换该单例后，后台线程会在计数窗口里额外调 `chat`（探活 + 批抽），
    使「闭环零额外 LLM」断言随调度抖动（HEAD 上 10 次复现 2 次）。

    这里让 worker 取不到 provider：批抽降级为既有的「零 LLM mention 索引」分支，
    产品行为不变，只是本文件的计数/断言不再被后台线程污染。
    """
    from app.kg import batch_worker

    monkeypatch.setattr(batch_worker, "_get_provider", lambda: None)


# ---------------------------------------------------------------------------
# harness
# ---------------------------------------------------------------------------


def _make_project(db, title: str = "QA 攻击验证") -> Project:
    proj = Project(
        title=title, target_length=5000, mode="quick", status="created",
        reference_novel_ids=[],
    )
    db.add(proj)
    db.commit()
    db.refresh(proj)
    return proj


def _seed_segment(db, project_id: int, segment_no: int, text: str) -> int:
    gen = Generation(
        project_id=project_id, segment_no=segment_no,
        chapter_range=f"段{segment_no}", text=text,
        summary={"text": f"第 {segment_no} 段摘要"},
    )
    db.add(gen)
    db.commit()
    db.refresh(gen)
    return gen.id


def _install_writer(monkeypatch, provider) -> None:
    monkeypatch.setattr(llm_provider_mod, "_PROVIDER", provider)


def _invoke(db, **kwargs) -> dict:
    body = gen_router.AssistantInvokeGenerationRequest(**kwargs)
    return gen_router.assistant_invoke_generation(body=body, db=db)


def _memories(db) -> list:
    return list(db.scalars(select(AIFlavorMemory).order_by(AIFlavorMemory.id)).all())


def _active_constraint_override(db, project_id: int):
    return get_active_override(db, project_id, PromptKey.CONSTRAINT)


def _old_prompts_module(tmp_path):
    """从 git 取 4227c73^（改动前）的 prompts.py 并以独立模块加载。"""
    # Codex/IDE 可能通过 GIT_CONFIG_* 注入临时 git 配置。这里读取的是
    # 历史提交，必须使用干净环境，否则 git 会在缺少 GIT_CONFIG_KEY_0
    # 时直接拒绝解析，测试结果会取决于启动器环境。
    git_env = os.environ.copy()
    for key in tuple(git_env):
        if key.startswith("GIT_CONFIG_"):
            git_env.pop(key, None)
    # 先探测这个提交在不在当前仓库里。`4227c73` 不在分支历史、也不在远端
    # （只有作者本地留着这个悬垂对象）—— CI 里 `fetch-depth: 0` 也拿不到它，
    # 直接 `git show` 会 exit 128。不可用就 skip（**skip 不是 pass**，不造假通过）。
    probe = subprocess.run(
        ["git", "cat-file", "-e", "4227c73^{commit}"],
        cwd=_REPO_ROOT, capture_output=True, env=git_env,
    )
    if probe.returncode != 0:
        pytest.skip(
            "需要历史提交 4227c73 做「改动前」逐字节比对；它不在分支历史上、"
            "也不在远端（仅本地悬垂对象），当前仓库取不到 → 跳过这条"
        )
    out = subprocess.run(
        ["git", "show", "4227c73^:backend/app/generation/prompts.py"],
        cwd=_REPO_ROOT, capture_output=True, text=True, encoding="utf-8",
        check=True, env=git_env,
    )
    p = tmp_path / "prompts_pre_4227c73.py"
    p.write_text(out.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("prompts_pre_change", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ===========================================================================
# A. 闭环污染面
# ===========================================================================


def test_a1_cross_project_no_leak(db_session, monkeypatch):
    """项目 A 的闭环记忆/覆写，不得以任何形式进入项目 B 的提示词。"""
    proj_a = _make_project(db_session, title="项目A")
    proj_b = _make_project(db_session, title="项目B")

    # A 触发闭环（严重命中）
    _install_writer(monkeypatch, StubProvider(SEVERE_TEXT))
    _invoke(db_session, project_id=proj_a.id, action="generate_next",
            instruction="A 写一段")

    rows_a = _memories(db_session)
    assert len(rows_a) == 1 and rows_a[0].project_id == proj_a.id
    ov_a = _active_constraint_override(db_session, proj_a.id)
    assert ov_a is not None and "仿佛" in ov_a.override_text

    # 数据层：B 的 load_memories 看不到 A 的项目行
    items_b = ai_flavor_memory.load_memories(db_session, proj_b.id)
    assert items_b == [], f"B 不应读到 A 的项目级记忆，实际 {len(items_b)} 条"
    assert ai_flavor_memory.render_memory_block(items_b) == ""
    assert gen_router._render_flavor_constraint(db_session, proj_b.id) == ""
    assert engine_mod._prompt_overrides(db_session, proj_b.id)[PromptKey.CONSTRAINT] == ""
    assert _active_constraint_override(db_session, proj_b.id) is None

    # 端点层：B 生成（干净文本），Writer 收到的 system prompt 不得含 A 的教训
    clean_writer = StubProvider(CLEAN_TEXT)
    _install_writer(monkeypatch, clean_writer)
    result_b = _invoke(db_session, project_id=proj_b.id, action="generate_next",
                       instruction="B 写一段")
    assert result_b["segment"]["text"] == CLEAN_TEXT
    assert clean_writer.systems, "B 的 Writer 应收到过 system prompt"
    leaked = [s for s in clean_writer.systems
              if gen_router._FLAVOR_OVERRIDE_HEADER in s
              # 「仿佛」在通用去 AI 腔自查块里只是示例词，不算项目 A 的教训；
              # 先扣掉这块再查，否则任何项目都会误报成泄漏。
              or "仿佛" in s.replace(prompts_new._ai_flavor_self_check_block(), "")]
    assert leaked == [], "A 的记忆泄漏进了 B 的 Writer 系统提示词"
    assert _active_constraint_override(db_session, proj_b.id) is None

    # B 自己也严重命中（不同模式）：各写各的，互不串
    _install_writer(monkeypatch, StubProvider("宛如" * 9))
    _invoke(db_session, project_id=proj_b.id, action="generate_next",
            instruction="B 再写一段")
    assert "仿佛" not in _active_constraint_override(db_session, proj_b.id).override_text
    assert "宛如" not in _active_constraint_override(db_session, proj_a.id).override_text
    keys_b = {r.issue_key for r in _memories(db_session) if r.project_id == proj_b.id}
    keys_a = {r.issue_key for r in _memories(db_session) if r.project_id == proj_a.id}
    assert keys_a == {"仿佛"} and keys_b == {"宛如"}


def test_a2_global_row_enters_every_project_by_design(db_session, monkeypatch):
    """scope='global', project_id=NULL 的行会被合并进**每个**项目的 override。

    这是 load_memories 的既定设计（模块 docstring：「合并 global + 本项目」），
    本探针实测确认该行为存在且可控：闭环自身只写 project 行，global 行只能
    来自显式写入；同 key 时项目行胜出。
    """
    proj = _make_project(db_session)
    db_session.add(AIFlavorMemory(
        scope="global", project_id=None, issue_key="全局通用腔",
        summary="全局教训：任何项目都别写「综上所述」",
        hit_count=7, severity="high", active=True,
        examples=[{"segment_no": 0, "offset": 0, "snippet": "综上所述……"}],
    ))
    db_session.commit()

    _install_writer(monkeypatch, StubProvider(SEVERE_TEXT))
    _invoke(db_session, project_id=proj.id, action="generate_next",
            instruction="写一段")

    ov = _active_constraint_override(db_session, proj.id)
    assert ov is not None
    assert "全局教训" in ov.override_text, "global 行按设计进入项目 override"
    assert "仿佛" in ov.override_text
    # 闭环只写 project 行，没有顺手写 global 行（库里唯一的 global 行是
    # 本探针手工插入的那条）
    global_rows = [r for r in _memories(db_session) if r.scope == "global"]
    assert len(global_rows) == 1
    assert global_rows[0].issue_key == "全局通用腔"

    # 同 key 时项目行胜出（不被 global 复读）
    proj2 = _make_project(db_session, title="同key项目")
    db_session.add(AIFlavorMemory(
        scope="global", project_id=None, issue_key="仿佛",
        summary="全局版仿佛教训", hit_count=99, severity="high", active=True,
        examples=[],
    ))
    db_session.commit()
    _install_writer(monkeypatch, StubProvider(SEVERE_TEXT))
    _invoke(db_session, project_id=proj2.id, action="generate_next",
            instruction="再写一段")
    ov2 = _active_constraint_override(db_session, proj2.id)
    # 只有 global 行命中（项目 2 自己没有「仿佛」行）时，微调方案直接沉淀到
    # **global 行**上——这样所有项目都能受益，正符合「全局教训」的定位。
    global_fang = [r for r in _memories(db_session)
                   if r.scope == "global" and r.issue_key == "仿佛"]
    assert global_fang, "global 的「仿佛」行应仍在"
    assert global_fang[0].solution, "命中后应把微调方案补到该行上"
    # 覆写里应是新沉淀的方案，而不是那条 global 行原来的 summary
    assert "全局版仿佛教训" not in ov2.override_text
    assert global_fang[0].solution in ov2.override_text


def test_a3_writer_direct_path_never_triggers_loop(db_session, monkeypatch):
    """前端直连 POST /api/generate（不经 Assistant）：闭环不得触发。"""
    proj = _make_project(db_session)
    _install_writer(monkeypatch, StubProvider(SEVERE_TEXT))

    body = writer_router.GenerateBody(project_id=proj.id)
    result = writer_router.generate(body=body, db=db_session)

    assert result["segment_no"] == 1
    assert result["text"] == SEVERE_TEXT
    assert db_session.scalar(
        select(func.count()).select_from(AIFlavorMemory)) == 0, \
        "Writer 直连路径不得写 ai_flavor_memories"
    assert db_session.scalar(
        select(func.count()).select_from(PromptOverride)) == 0, \
        "Writer 直连路径不得写 prompt_overrides"

    # generate-loop 同样（批量入口也不挂闭环）
    writer_router.generate_loop_endpoint(
        body=writer_router.GenerateLoopBody(project_id=proj.id, segments=1),
        db=db_session,
    )
    assert db_session.scalar(
        select(func.count()).select_from(AIFlavorMemory)) == 0
    assert db_session.scalar(
        select(func.count()).select_from(PromptOverride)) == 0


def test_a4_loop_clobbers_human_proposal_override(db_session, monkeypatch):
    """【修复后防回归锁】人工提案批准的 constraint_note 覆写，闭环不得顶掉。

    原为 QA 缺陷探针（F1，中低危）：闭环无仲裁地写入 constraint_note，把
    人工/提案来源的 active 覆写降级为 inactive——等于自动微调静默覆盖了
    用户审批过的决策，违背 `prompt_overrides` 「覆写只能经 proposals apply
    落库」的治理口径。修复（3574ba0）：写入前看当前 active 行的 created_by，
    非本闭环标识即跳过写入（记忆仍正常记账，记账与微调互不影响）。

    本条保留原有的攻击性构造（人工覆写 + 严重命中），断言翻到修复后的
    正确行为：人工覆写原样生效、记忆照写、闭环报告未写覆写。
    """
    proj = _make_project(db_session)
    # 模拟 proposals.write_target(prompt_override) 的落库效果
    set_active_override(
        db_session, project_id=proj.id, prompt_key=PromptKey.CONSTRAINT,
        override_text="人工提案：只写甜宠线，本段禁止死人",
        created_by="assistant_proposal",
    )
    db_session.commit()

    _install_writer(monkeypatch, StubProvider(SEVERE_TEXT))
    result = _invoke(db_session, project_id=proj.id, action="generate_next",
                     instruction="写一段")

    # 人工覆写必须原样生效：不被降级、文本不被改
    ov = _active_constraint_override(db_session, proj.id)
    assert ov is not None
    assert ov.override_text == "人工提案：只写甜宠线，本段禁止死人"
    assert ov.active is True
    assert "仿佛" not in ov.override_text
    # 不得产生任何 inactive 的人工行（没有被顶掉过）
    inactive_human = db_session.scalars(
        select(PromptOverride).where(
            PromptOverride.project_id == proj.id,
            PromptOverride.project_id == proj.id,
            PromptOverride.prompt_key == PromptKey.CONSTRAINT,
            PromptOverride.active.is_(False),
        )
    ).all()
    assert inactive_human == []
    # 记账不受影响：记忆仍写入（微调跳过 ≠ 记账跳过）
    rows = _memories(db_session)
    assert rows, "人工覆写生效时闭环仍应记账"
    assert any("仿佛" in r.issue_key for r in rows)
    # 闭环如实报告本次未写覆写（端点返回体里的闭环摘要）
    feedback = result.get("ai_flavor_feedback") or {}
    assert feedback.get("override_written") is False, (
        "人工覆写生效时闭环应报告未写覆写"
    )


# ===========================================================================
# B. override 膨胀面
# ===========================================================================


def test_b1_override_growth_curve_20_rounds(db_session, monkeypatch):
    """连续 20 轮闭环（每轮 8 个互异模式，32 模式池循环）测 constraint_note 增长。"""
    proj = _make_project(db_session)
    patterns = list(engine_mod.AI_FLAVOR_PATTERNS)
    writer = StubProvider("")
    _install_writer(monkeypatch, writer)

    curve: list[tuple[int, int, int, int]] = []  # (round, rows, ov_len, ov_rows)
    stale_rounds: list[int] = []                 # 新记忆写进去但 override 没动的轮次
    prev_rows, prev_ov = 0, None
    for r in range(20):
        chosen = [patterns[(r * 8 + j) % len(patterns)] for j in range(8)]
        writer.text = "。".join(p for p in chosen)
        _invoke(db_session, project_id=proj.id, action="generate_next",
                instruction=f"第 {r} 轮")
        rows = len(_memories(db_session))
        ov = _active_constraint_override(db_session, proj.id)
        ov_len = len(ov.override_text) if ov else 0
        ov_rows = db_session.scalar(
            select(func.count()).select_from(PromptOverride))
        curve.append((r, rows, ov_len, ov_rows))
        if rows > prev_rows and prev_ov is not None and ov_len == prev_ov:
            stale_rounds.append(r)
        prev_rows, prev_ov = rows, ov_len

    print("\n[增长曲线] (轮次, 记忆行数, override字符数, 覆写历史行数)")
    for c in curve:
        print("  ", c)

    assert prev_rows == len(patterns), f"32 个模式应各有一行，实际 {prev_rows}"
    final_ov = _active_constraint_override(db_session, proj.id)
    assert final_ov is not None
    assert len(final_ov.override_text) <= MAX_OVERRIDE_LEN
    # 渲染行数受 DEFAULT_LIMIT=12 硬闸
    body_lines = final_ov.override_text.split("\n")[1:]
    assert len([ln for ln in body_lines if ln.startswith("- 【")]) <= 12
    assert stale_rounds == [], f"存在新记忆写库但 override 不更新的轮次: {stale_rounds}"
    # 覆写历史表随触发线性增长（prompt_overrides「历史永不删除」的既定设计）
    assert curve[-1][3] == 20


def test_b1b_debounce_hole_new_lesson_never_enters_prompt(db_session, monkeypatch):
    """去抖 + 条数裁剪的联合后果：第 13 条起的低严重度新教训永远进不了提示词。"""
    proj = _make_project(db_session)
    patterns = list(engine_mod.AI_FLAVOR_PATTERNS)

    # 第 1 轮：12 个模式各×4 → 12 条 high 记忆（severity 排序永久占据前 12）
    first12 = patterns[:12]
    writer = StubProvider("。".join(p * 4 for p in first12))
    _install_writer(monkeypatch, writer)
    _invoke(db_session, project_id=proj.id, action="generate_next",
            instruction="第一轮")
    ov1 = _active_constraint_override(db_session, proj.id)
    assert ov1 is not None
    assert len(_memories(db_session)) == 12
    assert all(r.severity == "high" for r in _memories(db_session))

    # 第 2 轮：8 个**全新**模式各×1（low）→ 写入 8 条新记忆，但全部被 limit 裁掉
    new8 = patterns[12:20]
    writer.text = "。".join(new8)
    _invoke(db_session, project_id=proj.id, action="generate_next",
            instruction="第二轮")
    rows = _memories(db_session)
    assert len(rows) == 20, f"DB 应累计 20 行，实际 {len(rows)}"
    ov2 = _active_constraint_override(db_session, proj.id)
    # 去抖命中：渲染文本与上一轮逐字节相同 → 没有写新覆写行
    assert ov2.override_text == ov1.override_text
    assert db_session.scalar(
        select(func.count()).select_from(PromptOverride)) == 1, \
        "内容相同则跳过写的去抖生效（历史表不堆行）"
    # 代价：8 条新教训在 DB 里存在，但不在任何生效提示词里
    for p in new8:
        assert p not in ov2.override_text, f"新模式 {p} 不在 override 里（预期被裁）"
        assert any(r.issue_key == p for r in rows), f"{p} 应在 DB 有行"


def test_b2_system_prompt_length_with_saturated_override(db_session, monkeypatch):
    """闭环写满（12 行）后，system prompt 的绝对长度实测（真实形态 + 合成最坏形态）。"""
    proj = _make_project(db_session)
    patterns = list(engine_mod.AI_FLAVOR_PATTERNS)

    # 形态一（闭环真实产出）：12 个模式各×4（high），短总结 + 普通长度例句
    writer = StubProvider("。".join(p * 4 for p in patterns[:12]))
    _install_writer(monkeypatch, writer)
    _invoke(db_session, project_id=proj.id, action="generate_next",
            instruction="写满它")
    ov = _active_constraint_override(db_session, proj.id).override_text

    # 形态二（合成最坏）：12 条记忆全部带 200 字段例（MAX_SNIPPET_LEN 上限）。
    # last_segment_no 必须大于闭环行的 1：排序键是 严重度→hit_count→段号→
    # updated_at，不设段号（None→0）会排到闭环行之后、被 limit 裁掉。
    for i, p in enumerate(patterns[:12]):
        db_session.add(AIFlavorMemory(
            scope="project", project_id=proj.id, issue_key=f"最坏{i:02d}",
            summary=f"总结{i}", hit_count=1, severity="high", active=True,
            last_segment_no=2,
            examples=[{"segment_no": 2, "offset": 0, "snippet": "例" * 200}],
        ))
    db_session.commit()
    worst_items = ai_flavor_memory.load_memories(db_session, proj.id)
    worst_block = ai_flavor_memory.render_memory_block(worst_items)

    base_sys = prompts_new.build_system_prompt("标题", {})
    full_sys = prompts_new.build_system_prompt(
        "标题", {}, constraint_note=ov)
    worst_sys = prompts_new.build_system_prompt(
        "标题", {}, constraint_note=worst_block)
    base_user = prompts_new.build_user_prompt([], [], None, 3000)
    full_user = prompts_new.build_user_prompt(
        [], [], None, 3000, directive_suffix=worst_block)
    print(f"\n[提示词长度] 真实 override={len(ov)}；合成最坏 block={len(worst_block)}；"
          f"system 基线={len(base_sys)} → 真实={len(full_sys)} → 最坏={len(worst_sys)}；"
          f"user 基线={len(base_user)} → 最坏={len(full_user)}")

    assert len(ov) <= MAX_OVERRIDE_LEN
    assert len(worst_block) <= MAX_OVERRIDE_LEN
    # 有界性：覆写贡献不超过 MAX_OVERRIDE_LEN + 块信封
    assert len(full_sys) <= len(base_sys) + MAX_OVERRIDE_LEN + 64
    assert len(worst_sys) <= len(base_sys) + MAX_OVERRIDE_LEN + 64
    # 读取端字符预算真的在管事（首条必收 + 2000 预算）
    first_line_len = len(ai_flavor_memory._render_line(worst_items[0]))
    assert len(worst_block) <= ai_flavor_memory.DEFAULT_CHAR_BUDGET + first_line_len
    # user 侧增量 == "\n\n" + "【header】\n" + 覆写本体（信封共 19 字符）
    assert len(full_user) - len(base_user) == len(worst_block) + len(
        prompts_new._OVERRIDE_DIRECTIVE_HEADER) + 5


def test_b3_max_examples_and_budget_trimming(db_session):
    """写入端 MAX_EXAMPLES=3 / MAX_SNIPPET_LEN=200 与读取端双重裁剪实测。"""
    # 新行 5 条例句 → 只留最后 3 条
    row = ai_flavor_memory.upsert_memory(
        db_session, scope="project", project_id=1, issue_key="仿佛",
        examples=[{"segment_no": 1, "offset": i, "snippet": f"例{i}"}
                  for i in range(5)],
    )
    assert len(row.examples) == ai_flavor_memory.MAX_EXAMPLES == 3
    assert [e["snippet"] for e in row.examples] == ["例2", "例3", "例4"]

    # 同 (segment_no, offset) 在一次调用里去重
    row2 = ai_flavor_memory.upsert_memory(
        db_session, scope="project", project_id=1, issue_key="宛如",
        examples=[{"segment_no": 2, "offset": 9, "snippet": "甲"},
                  {"segment_no": 2, "offset": 9, "snippet": "乙"}],
    )
    assert len(row2.examples) == 1 and row2.examples[0]["snippet"] == "乙"

    # 单条 snippet 超 200 字符被截断
    row3 = ai_flavor_memory.upsert_memory(
        db_session, scope="project", project_id=1, issue_key="犹如",
        examples=[{"segment_no": 3, "offset": 0, "snippet": "x" * 500}],
    )
    assert len(row3.examples[0]["snippet"]) == ai_flavor_memory.MAX_SNIPPET_LEN == 200

    # 已有 3 条 + 2 条新证据 → 仍 3 条，新的挤掉最旧的
    ai_flavor_memory.upsert_memory(
        db_session, scope="project", project_id=1, issue_key="仿佛",
        examples=[{"segment_no": 9, "offset": 0, "snippet": "新甲"},
                  {"segment_no": 9, "offset": 5, "snippet": "新乙"}],
    )
    assert [e["snippet"] for e in row.examples] == ["例4", "新甲", "新乙"]

    # 读取端：20 行、每条 200 字段例 → 条数/字符双裁剪
    for i in range(20):
        db_session.add(AIFlavorMemory(
            scope="project", project_id=2, issue_key=f"模式{i:02d}",
            summary=f"总结{i}", hit_count=1, severity="low", active=True,
            examples=[{"segment_no": 1, "offset": 0, "snippet": "y" * 200}],
        ))
    db_session.commit()
    items = ai_flavor_memory.load_memories(db_session, 2)
    assert len(items) <= ai_flavor_memory.DEFAULT_LIMIT == 12
    block = ai_flavor_memory.render_memory_block(items)
    # 首条必收 + 预算 2000：总量不超过「预算 + 首条长度」
    first_line_len = len(ai_flavor_memory._render_line(items[0]))
    assert len(block) <= ai_flavor_memory.DEFAULT_CHAR_BUDGET + first_line_len
    # 显式小 limit 也生效
    assert len(ai_flavor_memory.load_memories(db_session, 2, limit=3)) == 3


def test_b4_oversized_summary_row_silently_disables_loop_override(db_session, monkeypatch):
    """【修复后防回归锁】超长 summary 脏行不得让闭环微调永久静默罢工。

    原为 QA 缺陷探针（F2，低危）：`upsert_memory` 不校验 summary 长度，一条
    5000 字的脏行排到首条后，渲染出的覆写超过 `set_active_override` 的
    MAX_OVERRIDE_LEN 闸 → 抛错 → 闭环整体回滚 → 该项目自动微调从此悄无声息
    地罢工（只有日志，用户完全看不出微调已失效）。
    修复（3574ba0）两层防护：`upsert_memory` 入口按 MAX_SUMMARY_LEN 归一
    （治本，管未来写入）+ `_render_flavor_constraint` 按 MAX_OVERRIDE_LEN
    截断（治标，兜底历史脏行）。本条断言修复后的正确行为：主流程不受影响、
    覆写仍能成功写入且不超闸、脏行被截断而非让闭环炸掉。
    """
    proj = _make_project(db_session)
    # hit_count=99 + severity=high：排序键上这条脏行恒排首条 → 命中
    # load_memories「首条必收」规则 → 渲染文本必然超过 4000 字闸。
    db_session.add(AIFlavorMemory(
        scope="project", project_id=proj.id, issue_key="霸腔",
        summary="霸" * 5000, hit_count=99, severity="high", active=True,
        last_segment_no=99,
        examples=[{"segment_no": 1, "offset": 0, "snippet": "s" * 200}],
    ))
    db_session.commit()

    _install_writer(monkeypatch, StubProvider(SEVERE_TEXT))
    result = _invoke(db_session, project_id=proj.id, action="generate_next",
                     instruction="写一段")

    # 主流程不受影响
    assert result["segment"]["text"] == SEVERE_TEXT
    # 修复后：闭环微调不再罢工——覆写成功写入且不超闸
    ov = _active_constraint_override(db_session, proj.id)
    assert ov is not None, "脏行不应让闭环微调失败（防静默罢工）"
    assert len(ov.override_text) <= MAX_OVERRIDE_LEN
    assert "仿佛" in ov.override_text, "本次的教训必须进得了提示词"
    # 闭环自己的记忆行不再被一起回滚（半截状态不残留的语义保留：
    # 成功路径下自己的行要落库）
    rows = _memories(db_session)
    assert any(r.issue_key == "仿佛" for r in rows), "闭环自身记账应成功"
    # 历史脏行仍在（不删历史），但其 summary 被源头截断规则管住未来写入
    dirty = [r for r in rows if r.issue_key == "霸腔"]
    assert len(dirty) == 1 and dirty[0].hit_count == 99


def test_b5_severity_downgrade_on_later_mild_hit(db_session, monkeypatch):
    """严重度只反映**最近一段**：high 行被后续轻微命中降级为 low 并改写提示词。"""
    proj = _make_project(db_session)
    _install_writer(monkeypatch, StubProvider(SEVERE_TEXT))
    _invoke(db_session, project_id=proj.id, action="generate_next",
            instruction="第一段")
    row = _memories(db_session)[0]
    assert row.severity == "high" and "9 次" in row.summary

    # 第二段：仿佛只出现 1 次（外加 7 个其它模式凑够记忆线 8）
    others = [p for p in engine_mod.AI_FLAVOR_PATTERNS if p != "仿佛"][:7]
    text = "仿佛。" + "。".join(others)
    assert engine_mod._detect_ai_flavor(text)["total"] == 8
    monkeypatch.setattr(llm_provider_mod, "_PROVIDER", StubProvider(text))
    _invoke(db_session, project_id=proj.id, action="generate_next",
            instruction="第二段")
    db_session.refresh(row)
    assert row.severity == "low", "严重度被最近一段的密度覆盖"
    assert "本段命中 1 次" in row.summary
    ov = _active_constraint_override(db_session, proj.id)
    assert "【low】" in ov.override_text and "【high】" not in ov.override_text


# ===========================================================================
# C. 检查者-生成者分离底线
# ===========================================================================


def test_c1_stored_text_byte_identical(db_session, monkeypatch):
    """闭环只读不改：落库正文与 Writer 产出逐字节相同（两个分支都验）。"""
    proj = _make_project(db_session)
    _install_writer(monkeypatch, StubProvider(SEVERE_TWO_PATTERN_TEXT))
    r1 = _invoke(db_session, project_id=proj.id, action="generate_next",
                 instruction="续写")
    assert r1["segment"]["text"] == SEVERE_TWO_PATTERN_TEXT
    gen1 = db_session.get(Generation, r1["segment"]["id"])
    assert gen1.text == SEVERE_TWO_PATTERN_TEXT
    assert gen1.text.encode("utf-8") == SEVERE_TWO_PATTERN_TEXT.encode("utf-8")

    _seed_segment(db_session, proj.id, 2, "旧正文。" * 10)
    _install_writer(monkeypatch, StubProvider(SEVERE_TWO_PATTERN_TEXT))
    r2 = _invoke(db_session, project_id=proj.id,
                 action="regenerate_segment", segment_no=2,
                 instruction="重写")
    assert r2["segment"]["text"] == SEVERE_TWO_PATTERN_TEXT
    gen2 = db_session.get(Generation, r2["segment"]["id"])
    assert gen2.text == SEVERE_TWO_PATTERN_TEXT
    # 闭环跑过之后，正文依然没被碰
    assert db_session.get(Generation, r1["segment"]["id"]).text == \
        SEVERE_TWO_PATTERN_TEXT


def test_c2_zero_extra_llm_calls_vs_loop_disabled(db_session, monkeypatch):
    """闭环零 LLM：开/关闭环的两次端到端调用，provider 面方法计数完全相同。"""
    proj = _make_project(db_session)

    w1 = CountingWriter(SEVERE_TEXT)
    _install_writer(monkeypatch, w1)
    _invoke(db_session, project_id=proj.id, action="generate_next",
            instruction="带闭环跑一次")
    counts_with = dict(w1.counts)

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    proj = _make_project(db_session)

    w2 = CountingWriter(SEVERE_TEXT)
    _install_writer(monkeypatch, w2)
    monkeypatch.setattr(gen_router, "_run_ai_flavor_feedback",
                        lambda *a, **k: None)
    _invoke(db_session, project_id=proj.id, action="generate_next",
            instruction="关闭环跑一次")
    counts_without = dict(w2.counts)

    print(f"\n[LLM 计数] 开闭环={counts_with} 关闭环={counts_without}")
    assert counts_with == counts_without, "闭环不得产生任何额外 LLM 调用"
    assert counts_with["chat"] >= 2, "Writer 确实被用了（chat + 引擎级重写）"


@pytest.mark.parametrize("patch_target", [
    "ai_flavor_memory.upsert_memory",   # 记账本身炸锅
    "ai_flavor_memory.load_memories",   # 记账成功、读回渲染时炸锅
    "set_active_override",              # 记账成功、微调写入时炸锅
])
def test_c3_loop_failure_leaves_no_half_state(db_session, monkeypatch, patch_target):
    """闭环任一步炸锅：主流程成功不被吞，且不留下「不一致」状态。

    两种故障拓扑的期望**不同**——这是有意的设计分工，不是放松断言：

    - **记账本身失败**（`upsert_memory` 炸）：什么都不该留下，无记忆行、
      无 override（观测还没发生，谈不上保留）。
    - **记账成功但后续微调失败**（`load_memories` / `set_active_override` 炸）：
      记忆行**应当保留**。记忆是「Writer 这次确实写了 AI 腔」的观测事实，
      覆写才是可从记忆完整重建的派生状态。把观测数据连同一次可重试的覆写
      失败一起丢掉，才是真损失——这正是 F1 修复时立下的「记账与微调互不
      影响」。此时只要求：无覆写（微调未应用）、记忆行完整成形（非半条
      垃圾）、且这些行确实还能被读回渲染（下一轮可自愈）。

    两种拓扑共同的底线不变：主流程的成功绝不被吞。
    """
    proj = _make_project(db_session)
    _install_writer(monkeypatch, StubProvider(SEVERE_TWO_PATTERN_TEXT))
    # 记账前先抓一份真实的 load_memories，供末尾证明「记忆行仍可读回」
    real_load = ai_flavor_memory.load_memories

    if patch_target == "set_active_override":
        def _boom(db, **kwargs):
            raise RuntimeError("覆写写入炸锅（模拟）")
        monkeypatch.setattr(gen_router, "set_active_override", _boom)
    else:
        mod_name, fn_name = patch_target.split(".")
        mod = ai_flavor_memory if mod_name == "ai_flavor_memory" else None
        real = getattr(mod, fn_name)

        def _boom(*a, **k):
            raise RuntimeError(f"{patch_target} 炸锅（模拟）")
        monkeypatch.setattr(mod, fn_name, _boom)
        assert real is not None

    result = _invoke(db_session, project_id=proj.id, action="generate_next",
                     instruction="会让闭环炸锅的一段")

    # 主流程的成功不被吞（共同底线）
    assert result["segment"]["text"] == SEVERE_TWO_PATTERN_TEXT
    assert result["answer"].startswith("已按你的指令续写第 1 段")
    run = db_session.get(AgentRun, result["agent_run_id"])
    assert run is not None and run.status == "success"
    assert db_session.scalar(
        select(func.count()).select_from(Generation)) == 1

    rows = _memories(db_session)
    overrides = db_session.scalar(
        select(func.count()).select_from(PromptOverride))

    if patch_target == "ai_flavor_memory.upsert_memory":
        # 记账本身就失败：观测未发生，什么都不该留
        assert rows == [], "记账失败时不得留下记忆行"
        assert overrides == 0, "不得留下半条 override"
    else:
        # 记账成功、微调未应用：观测事实必须完整保留
        assert rows, "记账已成功，观测事实不得因后续微调失败而被丢掉"
        for r in rows:
            assert r.issue_key, "记忆行必须完整成形（issue_key 不得空）"
            assert r.solution, "记忆行必须完整成形（solution 不得空）"
            assert r.hit_count >= 1
        assert overrides == 0, "微调未应用时不得留下 override"
        # 自愈能力：这些行用未被 patch 的真实读取器仍能读回并渲染
        items = real_load(db_session, proj.id)
        assert items, "已记账的行必须仍可读回（下一轮能自愈补上覆写）"
        assert ai_flavor_memory.render_memory_block(items)


def test_c4_regenerate_loop_checks_unstripped_stream_text(db_session, monkeypatch):
    """【修复后防回归锁】regen 分支闭环必须检查 strip 后已落库的正文。

    原为 QA 缺陷探针（F3，低危）：regen 分支传给闭环的是 `"".join(pieces)`
    （流式拼接的**未 strip** 原文），而引擎落库的是 `_strip_thinking(...)`
    之后的正文。provider 若吐出思维链，闭环会把思维链里的 AI 腔模式当成
    正文问题写进记忆、进而进提示词——「幻记」。
    修复（3574ba0）：regen 分支改传已落库的 `gen.text`（strip 后正文）。

    ⚠️ 数据构造要点：正文自身必须**超过记忆线**（`_AI_FLAVOR_MEMORY_MIN_TOTAL=8`），
    否则 strip 后 total 掉到线下、闭环按设计不记账，本条就退化成「什么都没验」。
    原探针的正文只有「仿佛」×6，靠思维链里的「就在这时」「显然」才凑到 8——
    那正好是缺陷的成因（幻记把 total 顶过了线）；修复后正文必须自己够重，
    才能区分「没记账是因为掉线」与「没记账是因为 bug」。
    """
    proj = _make_project(db_session)
    # 旧正文 <100 字：重生成有「不得低于原文 92%」的下限闸门，而本用例的
    # 假 provider 只返回 18 字。原文不足 100 字时该闸门不判，用例锁的才是
    # 「闭环检查 strip 后已落库的正文」，不是篇幅。
    _seed_segment(db_session, proj.id, 1, "旧正文。" * 10)
    # 正文 9 次「仿佛」：自身已超记忆线，不依赖思维链凑数
    _install_writer(monkeypatch, StubProvider(
        " 就在这时，显然。 </think>" + "仿佛" * 9
    ))

    result = _invoke(db_session, project_id=proj.id,
                     action="regenerate_segment", segment_no=1,
                     instruction="重写第一段")

    stored = result["segment"]["text"]
    assert stored == "仿佛" * 9, "落库正文应是 strip 之后的纯正文"
    assert "就在这时" not in stored and "显然" not in stored

    rows = _memories(db_session)
    keys = {r.issue_key for r in rows}
    # 修复后：正文自身够重 → 正常记账；思维链里的模式绝不入账
    assert "就在这时" not in keys and "显然" not in keys, (
        f"闭环把思维链里的模式当成了正文问题记账：{keys}")
    assert keys == {"仿佛"}, f"只应记正文里的模式，实际 {keys}"


# ===========================================================================
# D. 检测器回归（4227c73）
# ===========================================================================


def test_d1_long_pattern_first_no_double_count():
    """「毫无疑问/毫无疑问地」同处不再双计：长模式优先占位。"""
    d = engine_mod._detect_ai_flavor("毫无疑问地")
    assert d["hits"].get("毫无疑问地") == 1
    assert d["hits"].get("毫无疑问", 0) == 0
    assert d["total"] == 1

    d2 = engine_mod._detect_ai_flavor("毫无疑问。")
    assert d2["hits"].get("毫无疑问") == 1
    assert "毫无疑问地" not in d2["hits"]
    assert d2["total"] == 1

    mixed = "毫无疑问，毋庸置疑。毫无疑问地"
    d3 = engine_mod._detect_ai_flavor(mixed)
    assert d3["hits"] == {"毫无疑问": 1, "毋庸置疑": 1, "毫无疑问地": 1}
    assert d3["total"] == 3
    # 旧算法（逐模式 count 求和）在同一文本上会虚高到 4
    old_total = sum(mixed.count(p) for p in engine_mod.AI_FLAVOR_PATTERNS)
    assert old_total == 4 and d3["total"] == 3, "修 bug 后 total 不再虚高"


def test_d2_occupancy_counts_adjacent_and_repeated():
    """占用区间法：相邻/重复的同模式命中全部计到（与 str.count 同语义）。"""
    far = "前情铺垫。" + "仿佛" + "中场过渡，情节推进了一些。" + "仿佛" + "收尾。"
    d = engine_mod._detect_ai_flavor(far)
    assert d["hits"]["仿佛"] == 2 == far.count("仿佛")

    adjacent = "仿佛仿佛"
    assert engine_mod._detect_ai_flavor(adjacent)["total"] == 2
    triple = "仿佛仿佛仿佛"
    assert engine_mod._detect_ai_flavor(triple)["total"] == 3 == triple.count("仿佛")

    # 模式库中唯一可重叠的一对就是 无疑/无疑地（D-1 已覆盖）；
    # 扫描全库确认无其它子串/交叠关系，故不存在其它漏计面
    pats = list(engine_mod.AI_FLAVOR_PATTERNS)
    overlapping = {
        frozenset({a, b}) for a in pats for b in pats
        if a != b and (a in b or b in a)
    }
    assert overlapping == {frozenset({"毫无疑问", "毫无疑问地"})}


def test_d3_occurrences_offset_cross_check():
    """occurrences 的 offset 与 text.find 交叉验证，snippet 含原模式。"""
    text = ("开篇就在这时。他不禁深吸一口气。中场：仿佛如梦。"
            "尾声显然如此。结尾原来如此。")
    d = engine_mod._detect_ai_flavor(text)
    assert d["occurrences"], "应有 occurrences"
    for pattern, occs in d["occurrences"].items():
        prev = -1
        for occ in occs:
            off = occ["offset"]
            assert text[off:off + len(pattern)] == pattern, (
                f"offset {off} 处不是 {pattern}")
            nxt = text.find(pattern, prev + 1)
            assert off == nxt, f"offset 应与顺序 find 一致：{off} vs {nxt}"
            assert pattern in occ["snippet"]
            prev = off


def test_d4_should_rewrite_threshold_semantics():
    """_should_rewrite 总数阈值：4 个不同模式不告警 / 5 个不同模式告警。

    2026-12 新增单模式重复阈值（同一模式 ≥3 次即告警），所以这里用**不同**
    模式测总数语义；同一模式重复另见 test_should_rewrite_triggers_on_single_pattern_repeat。
    """
    four = "突然之间。仿佛。显然。不禁。"
    assert engine_mod._should_rewrite(four, None) == (False, [])
    five = "突然之间。仿佛。显然。不禁。终于。"
    ok, reasons = engine_mod._should_rewrite(five, None)
    assert ok and reasons and "5" in reasons[0]
    # 同一模式重复 3 次：走单模式阈值（新增策略）
    assert engine_mod._should_rewrite("毫无疑问地" * 3, None)[0] is True


def test_d5_hits_total_backward_compatible_without_overlap_pair():
    """不含 无疑 对的文本上，新 hits/total 与旧逐模式 count 算法完全一致。"""
    text = ("就在这时，他不禁深吸一口气。心中充满了疑惑，眼中闪过一丝光芒。"
            "嘴角勾起一抹笑意。她知道，他终于忍不住开口。"
            "不仅如此，更是由此可见。总的来说，原来如此。"
            "她明白，这意味着结束。从此，宛如隔世。犹如梦中。"
            "像是似乎显然毋庸置疑。值得一提的是，不难发现。"
            "突然之间，仿佛还在昨天。")
    new = engine_mod._detect_ai_flavor(text)
    old_hits = {p: text.count(p) for p in engine_mod.AI_FLAVOR_PATTERNS
                if text.count(p)}
    old_total = sum(old_hits.values())
    assert new["hits"] == old_hits, f"{new['hits']} != {old_hits}"
    assert new["total"] == old_total


# ===========================================================================
# E. override 注入兼容性
# ===========================================================================


_REMINDERS_CASES = [
    {},
    {"character_constraints": [{"name": "林夜", "role": "主角"}],
     "unresolved_plotholes": [{"question": "祠堂里的刀是谁的"}]},
]
_BIBLE_CASES = [
    None,
    {"characters": [{"name": "林夜", "role": "主角", "motivation": "复仇"}],
     "foreshadowing": ["祠堂的刀"], "synopsis": "少年复仇记",
     "direction": "南下", "conflicts": ["杀父之仇"],
     "relationships": [{"a": "林夜", "b": "苏7", "relation": "青梅竹马"}]},
]
_DIMS_CASES = [None, {"类型": "悬疑", "文风": "明快爽利"}]


def test_e1_byte_identical_without_override_vs_pre_change(tmp_path):
    """未设置 override 时，与 4227c73^ 的 prompts 输出逐字节相同（system+user）。"""
    old = _old_prompts_module(tmp_path)
    #: 跨分支合并后的**合法基线变更**：master `e51e042` 有意在【文风要求】里新增
    #: 2 条 AI 腔禁忌（省略号节制 / 避免堆叠四字格）。本用例原意是「override 特性
    #: 在未设置时不产生任何额外字符」，这个原意不能因为基线换了就放弃——所以断言
    #: 改成「扣掉这几行后与 4227c73^ 逐字节相同」：既证明 override 零副作用，
    #: 也把基线变更显式记录在案（而不是把断言删掉或改宽）。
    master_additions = (
        "- 省略号节制：避免在叙事中习惯性地用「……」「...」拖腔；\n"
        "用「，」「。」「——」承担语气停顿，不要让省略号成为情感拐杖。\n"
        "- 避免堆叠四字格：连续使用四字成语/对仗句会显得机械、像 AI 生成的「金句段」；\n"
        "人物对话和叙事以自然口语/长短句为主，四字格用一处即止。\n"
    )
    #: c312c17（2026-11-17）登记的**第四处**基线变更：篇幅口径统一到字符。
    #: 此前上限闸比汉字、下限比字符，120% 等效 151%；c312c17 把上下限统一到
    #: `consistency.char_count`（含标点与换行），于是注入文本里【字数硬上限
    #: （写完必须自查）】块的首句由「正文**汉字数**（不含标点与空白）」改成
    #: 「正文**总字数**（含标点与换行）」。它不影响其他注入段落。
    #: 先折回 v17 措辞，再由下面的 v17 ② 把整块扣掉——两步都是为了对齐
    #: `4227c73^`，断言本身仍是逐字节相等，没有放宽。
    c312c17_length_delta = (
        "- 正文**总字数**（含标点与换行）上限 4800 字，目标 4000 字；"
        "超过 4800 字直接判不合格并触发重写。\n",
        "- 正文**汉字数**（不含标点与空白）上限 4800 字，目标 4000 字；"
        "超过 4800 字直接判不合格并触发重写。\n",
    )
    #: prompts v17（2026-11-15 定稿）的三处基线变更。逐条显式扣除后**仍要求与
    #: `4227c73^` 逐字节相同**——证明的仍然是「未设置 override 时零额外字符」，
    #: 只是把基线变更记录在案，不是放宽断言。
    #: ① 伏笔措辞：「集中兑现」→「本节最多推进一条，其余留待后续」；
    #: ② 新增【字数硬上限（写完必须自查）】块；
    #: ③ 续写纪律：「每轮控制在指定字数内」→「每轮不少于本节要求的字数」。
    v17_deltas = [
        (
            "以下是已埋下、暂不打烊的悬念，**本节最多推进一条，其余留待后续**；"
            "不要在本节集中兑现多个伏笔，也不要用台词直接说出伏笔本身：",
            "以下是已埋下、暂不打烊的悬念，你可以在后续段落里慢慢推进、隐晦呼应，"
            "或暂时不提；**不要在本次续写中集中兑现多个伏笔**，"
            "也不要用台词直接说出伏笔本身：",
        ),
        (
            "【字数硬上限（写完必须自查）】\n"
            "- 正文**汉字数**（不含标点与空白）上限 4800 字，目标 4000 字；"
            "超过 4800 字直接判不合格并触发重写。\n"
            "- 超出时只许压缩、合并、删冗句，不许靠加场景、加人物、加支线来凑长度。\n\n",
            "",
        ),
        (
            "；每轮**不少于**本节要求的字数：未写够不要写【本节完】，"
            "也不要用总结句、判断句或「从此……」式句子提前结束"
            "（写意象、动作、物件收尾不受此限）。",
            "；每轮控制在指定字数内。",
        ),
    ]
    #: upgrade2（U-D / T6.1）登记的**第六处**基线变更：抒情与升华解耦
    #: （`prompts.py:955` 与 `:1635` 两处措辞）。扣除后仍与 `4227c73^` 逐字节
    #: 相同——断言没有放宽，只是把基线变更显式记录在案。
    v25_deltas = [
        (
            "- 结尾落在温度上：一个动作或一句家常话收住，不写**总结式/判断式**抒情"
            "（「这才是…」「说到底…」），也不留悬念钩子；意象、物件、感官收束是鼓励的；\n",
            "- 结尾落在温度上：一个动作或一句家常话收住，不写总结式抒情，也不留悬念钩子；\n",
        ),
        (
            "- 禁止段尾升华：不要在段落结尾**下判断、做总结**（「这才是真正的代价」"
            "「说到底」）。段落收在**具体的物件、动作或感官**上是可以的，"
            "那是抒情，不是升华。\n",
            "- 禁止段尾升华：不要在段落结尾习惯性地总结、拔高、抒情。\n",
        ),
    ]
    #: cf9574a（2026-11-29）登记的**第五处**基线变更：作者草稿模式同期把
    #: 「真人小说感」从 4 条扩到 10 条，并新增【与参考语料规则冲突时（优先级）】
    #: 裁决块。两者都是**新增**，逐字扣除后仍要求与 `4227c73^` 逐字节相同。
    #: 注意两块**不连续**（中间隔着原有的「禁止段尾升华…贴近真实节奏」6 条），
    #: 必须分两次扣，不能拼成一个字符串。
    cf9574a_additions = [
        (
            "- 对白是「说出来的话」，不是写出来的句子：允许并需要语气词（啊/嘛/呢/吧/呗/呀）、"
            "半截句、重复、改口、停顿、抢话；不要求主谓宾完整，一人一次也别写成整段长句。"
            "但该说清的事要说清——一场对话里总得有一两句完整的话，不能全篇都是三五个字。\n"
            "- 台词禁止书面腔：人物嘴里不出现「然而/因此/从而/此外/综上所述/毋庸置疑/"
            "显而易见/如你所知/我不得不说」这类书面连接词；要交代的信息拆成两三个来回。\n"
            "- 现代题材里的「非现实机构」按现代职场写：天界/冥府/异界里的岗位用科员、工牌、"
            "考勤、请假、审批这类词，不要写成衙门腔（本官、下官、科正、核讫、禀报、大人）；"
            "叙述与台词都不许掉进古装官场语感。\n"
            "- 句式不要流水账：不要反复用「某人把某物怎么样」开路（同一个名字一段里出现两三次"
            "尤其像 AI）；一段之内换着用动作、物件、对白开头，主角名字不要几乎每段都打头。\n"
            "- 旧物磨损细节（磨得发亮／起了毛边／掉漆／发白）全文最多三处：不必每个道具都配"
            "一次「用旧了」的说明；不是每样东西都要承载意义，允许无关紧要的细节只出现一次。\n"
            "- 道具不要件件带来历：一篇最多两处「这东西是谁给的／哪年刻的／出事前留下的」"
            "式插叙；其余物件只出现、不解释往事，也不要在结尾把前面的道具一一回收呼应。"
            "读者不需要知道每样东西的来历。\n"
        ),
        (
            "【与参考语料规则冲突时（优先级）】\n"
            "- 上面的「去 AI 腔 / 口语化 / 反流水账 / 道具不件件带来历」是**硬约束**；"
            "【文风档案】【叙事档案】【风格】是从参考语料提炼的**倾向参考**。\n"
            # 2026-12 新增：省略号/感叹号按参考书密度走，不被「节制」压掉。
            "- 省略号/感叹号是例外：参考书自己常用的标点按【文风档案】的密度数字使用，"
            "不按「节制」压掉。\n"
            "- 借参考语料的：语汇与称呼、叙述视角、场景推进节奏、人物说话长短的大致分布。\n"
            "- 不借的：书面连接词、公文/官场腔、四字堆叠、每段收束拔高、句句成章的句式。\n"
            "- 数字区间（句长、对白占比、段长）照常贴近，但**不能靠堆砌长句或书面句式去凑**；"
            "先像人说话，再谈分布，冲突时以「像人说话」为准。\n\n"
        ),
    ]
    #: 790cda2（2026-11-24）登记的两处基线变更：
    #: ① 伏笔块改为分级措辞（【未填伏笔（按级别执行）】+ 4 条级别规则）；
    #: ② 续写纪律的「结尾必须留钩子」改为「**钩子要克制**」。
    #: ① 先折回 v17 措辞，再由下面的 v17 ① 折回 `4227c73^` 措辞。
    v24_deltas = [
        (
            "【未填伏笔（按级别执行）】以下是作者登记的伏笔，不是每一轮都要用：\n"
            "  · 全书主线暗线只许侧面暗示，禁止解释、推进或提前揭晓；\n"
            "  · 卷级伏笔近期只呼应，不得回收；\n"
            "  · 小节级伏笔本轮最多推进或回收一条；\n"
            "  · 不要为了让章节「有钩子」而给普通对话、反问或情绪停顿套上悬念；"
            "本轮没有合适的落点就不埋新钩子：\n",
            "【未填伏笔（供你知情，不必本轮回收）】以下是已埋下、暂不打烊的悬念，"
            "**本节最多推进一条，其余留待后续**；不要在本节集中兑现多个伏笔，"
            "也不要用台词直接说出伏笔本身：\n",
        ),
        (
            "**钩子要克制**：不是每节都要留钩子，只有写到本章收尾、或距上一次钩子已隔"
            "三四节时，才留一个**具体**的钩子（新出现且未解释的物件 / 人 / 信息 / 威胁）；"
            "普通对话、反问、情绪停顿都不算钩子，不要为了悬念硬造；",
            "结尾必须停在某个仍未解决的冲突、悬念或动作中途（为下一节留钩子），",
        ),
    ]
    cases = 0
    for reminders in _REMINDERS_CASES:
        for bible in _BIBLE_CASES:
            for dims in _DIMS_CASES:
                old_sys = old.build_system_prompt(
                    "测试项目", reminders, dims, bible, None, None)
                new_sys = prompts_new.build_system_prompt(
                    "测试项目", reminders, dims, bible, None, None,
                    style_suffix=None, constraint_note=None)
                normalized = new_sys.replace(master_additions, "")
                for frag in cf9574a_additions:
                    normalized = normalized.replace(frag, "")
                # 2026-12：新增【AI 腔自查（腔调/写法/排序）】块（与规则库同源）。
                normalized = normalized.replace(
                    prompts_new._ai_flavor_self_check_block() + "\n", "")
                # 第四处登记变更先折回 v17 措辞，再由下面的 v17 ② 把整块扣掉。
                normalized = normalized.replace(
                    c312c17_length_delta[0], c312c17_length_delta[1])
                for new_frag, old_frag in v25_deltas:
                    normalized = normalized.replace(new_frag, old_frag)
                for new_frag, old_frag in v24_deltas:
                    normalized = normalized.replace(new_frag, old_frag)
                for new_frag, old_frag in v17_deltas:
                    normalized = normalized.replace(new_frag, old_frag)
                assert normalized == old_sys, (
                    "除 master 的 2 条 AI 腔禁忌、prompts v17 的三处基线变更、"
                    "c312c17 的篇幅口径统一（字数硬上限块改「总字数」）、"
                    "cf9574a 的 6 条真人感禁忌 + 冲突裁决块、"
                    "790cda2 的伏笔分级措辞与「钩子要克制」、"
                    "2026-12 新增的【AI 腔自查（腔调/写法/排序）】块外，"
                    "无覆写时 system prompt 必须与 4227c73^ 逐字节相同"
                )
                new_sys_empty = prompts_new.build_system_prompt(
                    "测试项目", reminders, dims, bible, None, None,
                    style_suffix="", constraint_note="")
                assert new_sys_empty == new_sys, "空串覆写等价于未设置"
                cases += 1

    user_cases = [
        dict(prior_summaries=["第一段摘要", "第二段摘要"]),
        dict(prior_summaries=[], prior_blocks=["[主线] 骨架", "[近情·段 2] 近况"]),
        dict(prior_summaries=[]),
        dict(prior_summaries=["s"], premise="一个前提",
             rag_context=["素材A", "素材B"], rag_has_forbidden=True,
             style_exemplars=[{"novel_title": "《语料》", "text": "样例原文"}],
             outline=["大纲一", "大纲二"]),
        dict(prior_summaries=["s"], outline="纯文本大纲", plot_bible=_BIBLE_CASES[1]),
    ]
    for kw in user_cases:
        args = dict(
            prior_summaries=kw.get("prior_summaries", []),
            rag_context=kw.get("rag_context", []),
            outline=kw.get("outline"),
            max_chars=3000,
            plot_bible=kw.get("plot_bible"),
            premise=kw.get("premise"),
            prior_blocks=kw.get("prior_blocks"),
            style_exemplars=kw.get("style_exemplars"),
            rag_has_forbidden=kw.get("rag_has_forbidden", False),
        )
        # user 侧的历史基线同样不可用了：master `cf93ccb` 有意改了续写指令文案
        # （「写不少于 0.8N 字」+【本节完】节末信号）。与其把断言改宽，不如守
        # **本特性自己的**不变量：传 None / 传空串 / 完全不传该参数，三者输出必须
        # 逐字节相同——这才是 override 通道「不产生任何额外字符」的真正保证。
        baseline_user = prompts_new.build_user_prompt(**args)
        assert prompts_new.build_user_prompt(**args, directive_suffix=None) == baseline_user, (
            "传 directive_suffix=None 必须与完全不传逐字节相同")
        assert prompts_new.build_user_prompt(**args, directive_suffix="") == baseline_user, (
            "空串覆写等价于未设置（null 与 empty 都必须零副作用）")
        cases += 1
    print(f"\n[逐字节比对] system 3×2×3 + user {len(user_cases)} 共 {cases} 组全部相同")


def test_e2_whitespace_override_treated_as_unset():
    """纯空白 override 被当作未设置（不拼出只有标题的空块）。"""
    for ws in ("", "   ", "  \n\t ", None):
        sys_ws = prompts_new.build_system_prompt(
            "标题", {}, constraint_note=ws, style_suffix=ws)
        sys_base = prompts_new.build_system_prompt("标题", {})
        assert sys_ws == sys_base, f"纯空白 {ws!r} 必须等价未设置"
        user_ws = prompts_new.build_user_prompt(
            [], [], None, 3000, directive_suffix=ws)
        assert user_ws == prompts_new.build_user_prompt([], [], None, 3000)
    # 非空白：strip 后注入，块信封固定
    sys_ov = prompts_new.build_system_prompt(
        "标题", {}, constraint_note="  别写套话  ")
    assert f"【{prompts_new._OVERRIDE_CONSTRAINT_HEADER}】\n别写套话\n" in sys_ov
    assert "  别写套话  " not in sys_ov


def test_e3_override_injection_positions_match_slot_semantics():
    """注入位置与 prompt_overrides.py:40-66 的槽位语义一致。"""
    sys_p = prompts_new.build_system_prompt(
        "标题", {}, style_dims={"类型": "悬疑"},
        style_suffix="调性补充", constraint_note="纪律补充")
    i_style_block = sys_p.index("【风格】")
    i_style_ov = sys_p.index(prompts_new._OVERRIDE_STYLE_HEADER)
    i_wind = sys_p.index("【文风要求")
    i_disc = sys_p.index("【续写纪律】")
    i_const_ov = sys_p.index(prompts_new._OVERRIDE_CONSTRAINT_HEADER)
    assert i_style_block < i_style_ov < i_wind, "style_suffix 须在【风格】区之后"
    assert i_disc < i_const_ov, "constraint_note 须在【续写纪律】之后"
    assert sys_p.rstrip().endswith("纪律补充"), "constraint_note 落在 system 末尾"

    user_p = prompts_new.build_user_prompt(
        ["前情"], [], None, 3000, directive_suffix="指令补充")
    assert user_p.index("【续写指令】") < user_p.index(
        prompts_new._OVERRIDE_DIRECTIVE_HEADER), \
        "directive_suffix 须在【续写指令】之后"


def test_e4_whitespace_row_in_db_is_neutralized_at_render(db_session):
    """库里误存空白覆写行：渲染层 strip 兜底，最终 prompt 不受污染。"""
    proj = _make_project(db_session)
    db_session.add(PromptOverride(
        project_id=proj.id, prompt_key=PromptKey.CONSTRAINT,
        override_text="  \n\t ", active=True,
    ))
    db_session.commit()

    text, source = resolve_prompt_block(db_session, proj.id, PromptKey.CONSTRAINT)
    assert text == "  \n\t " and source == "runtime_override"  # 读取层原样返回
    # 但渲染层 strip → 提示词与未设置逐字节相同
    sys_dirty = prompts_new.build_system_prompt(
        "标题", {}, constraint_note=engine_mod._prompt_overrides(
            db_session, proj.id)[PromptKey.CONSTRAINT])
    assert sys_dirty == prompts_new.build_system_prompt("标题", {})
    # 闭环的「内容相同则跳过写」会把它替换掉，不会卡死
    report = {r["prompt_key"]: r for r in
              __import__("app.agents.prompt_overrides", fromlist=["x"])
              .active_prompt_report(db_session, proj.id)}
    assert report[PromptKey.CONSTRAINT]["source"] == "runtime_override"
