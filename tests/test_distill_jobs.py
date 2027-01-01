"""蒸馏任务表（DistillRun）的保留面：只读端点 / 出参契约 / provider 选型 / 启动收割。

2027-01-01 旧文风蒸馏引擎彻底删除时同步收缩：`POST /distill`、
`POST /distill/resume`、`run_distill_job`、`extract_narrative_profile`、
`project_narrative` 与进度回调全部消失，原「提交端点 → 后台执行体 → success/
failed 落库」「progress 逐字节一致」共 12 条用例（含 `StubProvider` /
`BoomProvider` / `stub_llm` fixture）测的行为已不存在，整段删除。

仍然保留并被新流程复用的部分（书摘要 / 深画像任务也写同一张表）：

1. 静态子段路由不被 `/{project_id}` 遮蔽（`narrative-tiers` 踩过一次），
   且 `GET .../distill/jobs` 仍存在；
2. 任务列表按项目隔离 + id 降序；`GET .../distill/jobs/{id}` 跨项目 404；
3. `distill_run_to_dict` 出参形状与前端 `DistillJob` 契约逐字段对齐；
4. `resolve_distill_provider`（已迁 `app/llm/routing.py`）配了 distiller 就用它、
   否则回落 Writer、解析失败也回落；
5. 启动收割 `reap_stale_runs`：卡住的任务收成 failed、终态行永不改写、幂等。
"""
from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402

from _async_chat_stub import AsyncChatStub  # noqa: E402

import app.llm.provider as llm_provider_mod  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import DistillRun, Project  # noqa: E402
from app.style.jobs import (  # noqa: E402
    STATUS_FAILED,
    STATUS_SUCCESS,
)
from app.style.tier_config import TIER_FAST  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app as fastapi_app  # noqa: E402


# ====================================================================
# fixtures / 工具
# ====================================================================


@pytest.fixture(autouse=True)
def _clean_db():
    """每个用例重建库：**distill_runs 是被碾压风险最高的表**（它是新表）。"""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db_session():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


def test_static_sub_paths_are_not_shadowed(db_session):
    """路由顺序护栏：`narrative-tiers` 与 `distill/*` 都活着。

    `/{project_id}` 声明在 `/{project_id}/distill` **之后**才是安全的。这里的
    断言方式是：静态子段返回 200/404 的结构化结果，而不是被 `project_id: int`
    拒成 422。
    """
    client = TestClient(fastapi_app)
    r = client.get("/api/projects/narrative-tiers")
    assert r.status_code == 200, f"narrative-tiers 被遮蔽了：{r.status_code}"
    assert r.json()["tiers"]

    # 不存在的项目：404 说明路由走到了 handler，而不是被 path 参数类型拒掉
    r2 = client.get("/api/projects/999999/distill/jobs")
    assert r2.status_code == 404


def test_list_jobs_is_descending_and_project_scoped(db_session):
    """列表：按 project 隔离 + id 降序（前端取第一条即「最近一次」）。"""
    p1 = Project(title="甲", target_length=5000, mode="quick", status="created")
    p2 = Project(title="乙", target_length=5000, mode="quick", status="created")
    db_session.add_all([p1, p2])
    db_session.commit()

    from app.style.jobs import create_distill_run

    r1 = create_distill_run(db_session, p1.id, TIER_FAST)
    r2 = create_distill_run(db_session, p1.id, TIER_FAST)
    other = create_distill_run(db_session, p2.id, TIER_FAST)

    client = TestClient(fastapi_app)
    items = client.get(f"/api/projects/{p1.id}/distill/jobs").json()["items"]
    assert [i["id"] for i in items] == [r2.id, r1.id], "应为 id 降序且不含别的项目"
    assert other.id not in [i["id"] for i in items]

    # job 与 project 不匹配 → 404，不能凭 id 猜到别的项目在跑什么
    assert (
        client.get(f"/api/projects/{p1.id}/distill/jobs/{other.id}").status_code
        == 404
    )


def test_api_shape_matches_frontend_distill_job_contract(db_session):
    """出参形状与前端 `DistillJob` 逐字段对齐；pending 行不许显示 0%。

    这里钉住三件事：

    1. 键集与前端契约一致——包含「看护字段」`progress_at / expected_minutes /
       elapsed_minutes / health / health_note`。这五个是 99814bb 加的可观测字段，
       前端 `types.ts` 已声明、`AssistantWorkspace.vue` 真的在读（tag、stalled
       样式、进度条旁那句人话）；本断言早先漏了它们，属于契约锁过期。
    2. pending 行的 `progress_total` 必须是 0：前端靠 `total === 0` 判不确定态，
       改成 1 会从「不确定态」悄悄变成「已完成 0/1」。
    3. 派生字段在 pending 时的取值必须是「不知道就说不知道」，不能编：
       `health=queued`、`health_note` 带排队分钟数、`progress_at / expected_minutes
       / elapsed_minutes` 全为 null（没开跑、没语料可外推、没有起点）。
    """
    proj = Project(title="形状测试", target_length=5000, mode="quick", status="created")
    db_session.add(proj)
    db_session.commit()

    from app.style.jobs import create_distill_run, distill_run_to_dict

    run = create_distill_run(db_session, proj.id, TIER_FAST)
    shape = distill_run_to_dict(run)

    expected_keys = {
        "id", "project_id", "tier", "status", "stage", "progress_current",
        "progress_total", "n_chapters", "rule_count", "rejected", "error",
        "created_at", "started_at", "finished_at",
        # —— 产物种类（989aed6 全书摘要批 4 新增，前端 types.ts 已声明）——
        # narrative / book_digest（character_template 是历史值）；按书产物带 novel_id。
        "kind", "novel_id",
        # —— 看护字段（前端 DistillJob 契约的一部分）——
        "progress_at", "expected_minutes", "elapsed_minutes", "health",
        "health_note",
        # —— 蒸馏前调查结论（2026-12-07 新增，前端 types.ts 已声明）——
        "investigation",
    }
    assert set(shape) == expected_keys
    assert shape["progress_total"] == 0, "pending 行总数只能是 0（= 未探明）"
    assert shape["progress_current"] == 0
    assert shape["finished_at"] is None
    # 摘要三字段在失败/未跑时必须为 null，不许用 0 蒙混
    assert shape["n_chapters"] is None
    assert shape["rule_count"] is None
    assert shape["rejected"] is None
    # 看护字段：pending 就是排队，别的不该有值
    assert shape["health"] == "queued"
    assert shape["health_note"] and "已排队" in shape["health_note"]
    assert shape["progress_at"] is None
    assert shape["expected_minutes"] is None  # 本项目没参考语料，外推不出来
    assert shape["elapsed_minutes"] is None  # started_at 还没写


# —— provider 选型（`resolve_distill_provider` 已迁 `app/llm/routing.py`）——


class MarkerProvider(AsyncChatStub):
    """带标记的假 provider——用来断言「到底调的是哪一个」。

    不真打 LLM，只记 `MARK` 便于断言。
    """

    MARK = "marker"

    def __init__(self, mark: str) -> None:
        self.mark = mark
        self.calls = 0

    def chat(self, system: str, user: str, **kwargs) -> str:
        self.calls += 1
        return '{"人物描写手法": ["出场先写环境再写人（证据：医院里她抬起头）"]}'


def test_distill_uses_distiller_provider_when_configured(monkeypatch):
    """配了 distiller → `resolve_distill_provider` 返回的就是它。

    「蒸馏模型选择」从摆设变真生效的命门断言：以前界面能选但链路不读，
    用户配了也白配。旧版还有一段「端到端跑一遍旧蒸馏、断言调用落在 distiller
    上」——该执行体（`extract_narrative_profile`）已随旧引擎删除，只保留
    选型断言；新引擎里 `corpus_pipeline` / `character_deep` / `dimension_discovery`
    仍走这个函数。
    """
    import app.llm as llm_mod
    from app.llm.routing import resolve_distill_provider

    distiller = MarkerProvider("distiller")
    writer = MarkerProvider("writer")
    monkeypatch.setattr(llm_mod, "get_distiller_provider", lambda: distiller)
    monkeypatch.setattr(llm_provider_mod, "get_llm_provider", lambda: writer)

    chosen = resolve_distill_provider()
    assert chosen is distiller, "配了 distiller 却没用它 —— 蒸馏模型选择是摆设"


def test_distill_falls_back_to_writer_when_distiller_unconfigured(monkeypatch):
    """没配 distiller（provider 降级为 LocalFallback）→ 回落 Writer，老行为不变。

    少了这条回落，从没配过 distiller 的老用户会从「自己配的模型」静默退化成
    本地模板模型 —— 不报错、只是产出变差，是最难发现的那类回归。
    """
    import app.llm as llm_mod
    from app.llm.provider import LocalFallbackLLMProvider
    from app.llm.routing import resolve_distill_provider

    writer = MarkerProvider("writer")
    # 未配置时的真实返回值：build_role_provider 在 provider 空 / 无 key 时给兜底
    monkeypatch.setattr(llm_mod, "get_distiller_provider", LocalFallbackLLMProvider)
    monkeypatch.setattr(llm_provider_mod, "get_llm_provider", lambda: writer)

    assert resolve_distill_provider() is writer


def test_distill_falls_back_when_distiller_resolution_raises(monkeypatch):
    """配置损坏导致解析抛错 → 也不能让蒸馏链路整个炸掉，同样回落。"""
    import app.llm as llm_mod
    from app.llm.routing import resolve_distill_provider

    writer = MarkerProvider("writer")

    def _boom():
        raise RuntimeError("distiller 配置损坏（测试注入）")

    monkeypatch.setattr(llm_mod, "get_distiller_provider", _boom)
    monkeypatch.setattr(llm_provider_mod, "get_llm_provider", lambda: writer)

    assert resolve_distill_provider() is writer


# ====================================================================
# 4. 启动收割：卡住的后台任务必须被收掉（否则进度条永远转）
# ====================================================================


def test_reap_stale_runs_marks_running_and_pending_as_failed(db_session):
    """running / pending 都要被收割成 failed + 有原因 + 有终点时间戳。"""
    from app.style.jobs import REAPED_ERROR, create_distill_run, reap_stale_runs

    p = Project(title="收割测试", target_length=5000, mode="quick", status="created")
    db_session.add(p)
    db_session.commit()

    pending = create_distill_run(db_session, p.id, TIER_FAST)
    running = create_distill_run(db_session, p.id, TIER_FAST)
    running.status = "running"
    db_session.commit()

    reaped = reap_stale_runs(db_session)

    assert reaped == 2, f"两条未终态任务都该被收割，实际 {reaped}"
    db_session.expire_all()
    for rid in (pending.id, running.id):
        row = db_session.get(DistillRun, rid)
        assert row.status == STATUS_FAILED
        assert row.finished_at is not None, "收割后必须能算出「跑了多久」"
        assert row.started_at is not None, "pending 行没 started_at 也要补上"
        assert row.error == REAPED_ERROR


def test_reap_stale_runs_never_touches_terminal_rows(db_session):
    """**已终态的行绝不能被改写** —— 那是用户上一次蒸馏的结论，覆盖就找不回来。"""
    from app.style.jobs import create_distill_run, reap_stale_runs

    p = Project(title="收割测试2", target_length=5000, mode="quick", status="created")
    db_session.add(p)
    db_session.commit()

    ok = create_distill_run(db_session, p.id, TIER_FAST)
    ok.status = STATUS_SUCCESS
    ok.stage = "蒸馏完成"
    ok.rule_count = 12
    bad = create_distill_run(db_session, p.id, TIER_FAST)
    bad.status = STATUS_FAILED
    bad.error = "真失败（不是重启）"
    db_session.commit()

    assert reap_stale_runs(db_session) == 0, "没有未终态任务时不该收割任何行"

    db_session.expire_all()
    assert db_session.get(DistillRun, ok.id).status == STATUS_SUCCESS
    assert db_session.get(DistillRun, ok.id).rule_count == 12
    assert db_session.get(DistillRun, bad.id).status == STATUS_FAILED
    assert db_session.get(DistillRun, bad.id).error == "真失败（不是重启）", (
        "真实失败原因被重启收割覆盖了 —— 用户会去查根本不存在的配置问题"
    )


def test_reap_stale_runs_is_idempotent(db_session):
    """收割幂等：重复调用不会再动已经收掉的行（启动钩子可能被多次触发）。"""
    from app.style.jobs import create_distill_run, reap_stale_runs

    p = Project(title="收割测试3", target_length=5000, mode="quick", status="created")
    db_session.add(p)
    db_session.commit()

    create_distill_run(db_session, p.id, TIER_FAST)
    assert reap_stale_runs(db_session) == 1
    assert reap_stale_runs(db_session) == 0
