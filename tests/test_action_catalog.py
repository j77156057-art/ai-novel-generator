"""动作目录的约束回归。

收敛方案把「哪些操作能由助手做」变成数据，这里守住三条底线：

1. 破坏性操作必须 requires_confirmation（2026-12-08 批次二起允许 propose_write：
   助手可以提卡，但用户必须在卡上二次确认；写路径仍由用户点确认后触发）；
2. 档 3 操作也必须登记在目录里（否则助手看不见，用户仍要回菜单找）；
3. 匹配是确定性、可解释的：同一问句命中哪些操作要稳定，空查询不命中。

第 4 条（2026-12-08 新增）：**目录里声明的 endpoint 必须真实存在**。
目录是助手回答「这个操作在哪做」的依据；端点写错时助手会把用户指到一个
404 上，而且这种漂移在纯文本断言里看不出来（旧文案写错也照样「有值」）。
"""

import re

from app.agents.action_catalog import (
    ACTIONS,
    actions_prompt_block,
    list_actions,
    match_actions,
    model_tool_names,
)


def test_destructive_actions_require_confirmation():
    """破坏性操作可以放权给助手提卡，但必须强制二次确认。

    仍有两个例外保持 frontend_only：凭证（模型密钥）与开发用播种数据。
    """
    for spec in ACTIONS:
        if spec.category != "destructive":
            continue
        assert spec.policy in ("frontend_only", "propose_write"), spec.key
        assert spec.requires_confirmation is True, spec.key

    by_key = {s.key: s for s in ACTIONS}
    assert by_key["llm_config_save"].policy == "frontend_only"
    assert by_key["novel_seed"].policy == "frontend_only"


def test_no_unwired_frontend_only_left_except_guarded_ones():
    """除凭证 / 播种外，不应再有「只能去页面点」的写操作。"""
    frontend_only = {s.key for s in ACTIONS if s.policy == "frontend_only"}
    assert frontend_only == {"llm_config_save", "novel_seed"}


def test_tier3_actions_are_registered_and_visible():
    """档 3（破坏性/批量/配置）必须出现在目录里，只是策略为 frontend_only。"""
    tier3 = [s for s in ACTIONS if s.category == "destructive" or s.batch or s.touches_config]
    assert tier3, "档 3 操作不应为空"
    visible = {item["key"] for item in list_actions()}
    assert {s.key for s in tier3} <= visible


def test_match_actions_is_deterministic_and_policy_aware():
    assert match_actions("") == []
    assert match_actions("随便聊聊天气") == []

    write_hits = match_actions("帮我把这段重写一下")
    assert "invoke_generation" in [s.key for s in write_hits]
    assert all(s.policy != "auto_read" for s in write_hits if s.key == "invoke_generation")

    rollback_hits = match_actions("能不能回滚到快照")
    keys = [s.key for s in rollback_hits]
    assert "snapshot_rollback" in keys
    rollback = next(s for s in rollback_hits if s.key == "snapshot_rollback")
    assert rollback.policy == "propose_write"
    assert rollback.requires_confirmation is True


def test_kg_and_distill_reads_are_wired_to_tools():
    """原先 unwired_read 的只读能力已全部接到白名单内的只读工具。"""
    by_key = {s.key: s for s in ACTIONS}
    expected = {
        "kg_worldview": "get_kg_worldview",
        "kg_timeline": "get_kg_timeline",
        "kg_story_context": "get_story_context",
        "style_distill_detail": "get_style_distill_detail",
        "text_gate": "get_text_gate_no_generation",
        "project_diagnosis": "run_diagnosis",
        "diagnostic_skills": "list_diagnostic_skills",
        "diagnostic_task": "run_diagnostic_task",
        "body_repair_card": "prepare_body_repair",
        "assistant_runs": "list_assistant_runs",
        "proposal_list": "list_proposals",
        "version_list": "list_versions",
        "prompt_active": "get_active_prompts",
        "snapshot_list": "list_snapshots",
    }
    for key, tool in expected.items():
        spec = by_key[key]
        assert spec.policy == "auto_read", key
        assert spec.read_tool == tool, key
        assert tool in model_tool_names(), tool
    assert "kg_worldview" in [s.key for s in match_actions("这个世界观有什么设定")]


def test_prompt_block_explains_confirmation_for_write_actions():
    """放权后提示词要说「只能提出、需确认」，而不是「只能去前端页面」。"""
    block = actions_prompt_block("能不能回滚到快照")
    assert "只能提出" in block
    assert "只能由用户在前端页面操作" not in block


def test_declared_endpoints_exist_in_the_app():
    """目录里每个 endpoint 都必须能在 FastAPI 路由表里找到（方法 + 路径）。

    为什么必须守：`frontend_entry` 是给人看的文案，写错了只是「说得不准」；
    `endpoint` 是助手告诉用户「去点哪个接口」的坐标，写错了用户会撞 404。
    实测漂移过两次：`/api/generation/generate-loop`（真实是 `/api/generate-loop`）、
    `/api/projects/{id}/kg-v3/exemptions/{exemption_id}`（真实按 rule+entity 查参删除）。
    """
    from app.main import app as fastapi_app

    def norm(path: str) -> str:
        # 路径参数名不参与匹配：`{project_id}` 与 `{pid}` 是同一个位置。
        return re.sub(r"\{[^}]+\}", "{}", path)

    routes = {
        (method, norm(route.path))
        for route in fastapi_app.routes
        for method in (getattr(route, "methods", None) or ())
        if method in ("GET", "POST", "PUT", "PATCH", "DELETE")
    }

    missing = [
        (spec.key, spec.method.upper(), spec.endpoint)
        for spec in ACTIONS
        if spec.endpoint
        and (spec.method.upper(), norm(spec.endpoint)) not in routes
    ]
    assert not missing, f"目录声明的端点在后端不存在：{missing}"


def test_card_control_tools_are_visible_to_model():
    """提卡控制工具必须真的下发给模型。

    2026-12-09 实测：两者都不对应任何 ActionSpec 的 read_tool，按旧的收集规则
    不会进入 `model_tool_names()` → 模型看不到 `list_actions` / `propose_operation`，
    「帮我改第 3 章章纲」只得到一段讨论、永远不出确认卡。
    """
    from app.agents.registry import describe_tools

    names = model_tool_names()
    assert "list_actions" in names
    assert "propose_operation" in names
    got = {item["function"]["name"] for item in describe_tools(only=names)}
    assert {"list_actions", "propose_operation"} <= got


def test_narrative_rebuild_points_users_to_the_background_job():
    """`narrative_rebuild` 的入口必须指向后台任务，不能指向同步阻塞端点。

    为什么单独守这一条：`POST /api/projects/{id}/build-narrative` 是**同步**
    端点，完整档在 833 章语料上实测 42 分钟 —— 接进页面就是代理超时 + 白屏。
    真正该给用户的入口是 `POST /api/projects/{id}/distill`（后台任务 +
    job_id 轮询 + 断点续跑），两者最终都调 `project_narrative`，产出一致。

    这条断言防的是「后来者看到 endpoint 是 build-narrative，就照着它去接前端」。
    """
    spec = next(s for s in ACTIONS if s.key == "narrative_rebuild")

    # 入口文案必须指向后台提炼那条路，且不能再说「未接」。
    assert "提炼" in spec.frontend_entry, spec.frontend_entry
    assert "未接" not in spec.frontend_entry, spec.frontend_entry
    # summary 必须说清它与「启动文风提炼」是同一件事，否则助手会当成两个功能。
    assert "文风提炼" in spec.summary, spec.summary
    assert "后台" in spec.summary, spec.summary


def test_legacy_actions_hidden_when_engine_frozen(monkeypatch):
    """Phase 4：旧引擎冻结时目录不再向助手暴露旧写动作。"""
    from app.config import settings

    old = {"narrative_rebuild", "style_narrative_repair",
           "character_template_apply", "character_template_clear"}
    monkeypatch.setattr(settings, "legacy_engine_frozen", False, raising=False)
    keys = {item["key"] for item in list_actions()}
    assert old <= keys
    monkeypatch.setattr(settings, "legacy_engine_frozen", True, raising=False)
    keys_frozen = {item["key"] for item in list_actions()}
    assert not (old & keys_frozen)
    for item in match_actions("重建文风档案"):
        assert item.key not in old
