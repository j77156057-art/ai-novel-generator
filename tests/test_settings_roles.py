"""Settings 双角色（writer / assistant）分离测试（第 7 步交付 1 验收）。

覆盖 team-lead 派单列出的验收项：

  (a) GET /api/settings/llm 新增 `writer` / `assistant` 对象，各含九字段
      （provider/model/api_key_masked/has_key/base_url/max_tokens/timeout/
      is_fallback/label），且**原有顶层字段逐字保留**（旧前端不坏）；
  (b) PUT 带 `role` 时持久化到 `writer.*` / `assistant.*` 键、热生效
      **只重置该角色**的 provider 缓存（另一个角色的单例原样不动）；
  (c) PUT 不带 `role` 时 legacy 行为逐字不变（写 `llm.*` 键 +
      apply_runtime_config），且不接受角色模式新字段（400）；
  (d) 优先级链：显式 role 配置 > providers.yaml 默认 > 渠道 legacy 回退
      （dc39bbb 的 `_legacy_channel_field` 不破）；
  (e) 启动加载 `load_persisted_llm_config`：角色键优先、legacy 键兜底、
      writer 键镜像到 legacy 字段（Writer 单例真正热生效）；
  (f) 三角色统一可配 max_tokens / timeout / thinking / budget_floor；
      assistant / distiller 不接受 models 候选链；非 writer 配置**绝不**镜像
      legacy 字段。默认 = 思考 high + 地板 on（FULL 32768/300）。

不依赖真实网络：provider 工厂在空 key 下降级 LocalFallback，测试只断言
配置落点与缓存失效语义，不断言模型回复。
"""

from __future__ import annotations

import os
import sys

# ─── bootstrap ──────────────────────────────────────────────────────────
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402

import app.llm.provider as llm_provider_mod  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.llm.provider import LocalFallbackLLMProvider  # noqa: E402
from app.llm.registry import (  # noqa: E402
    ASSISTANT_ROLE,
    DISTILLER_ROLE,
    WRITER_ROLE,
    get_provider_registry,
    reset_provider_registry,
)
from app.models import AppSetting  # noqa: E402
from app.routers import settings as settings_router  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app as fastapi_app  # noqa: E402

# 本文件会改动的全部 settings 字段（快照/还原，测试必须与环境无关）：
# - 角色字段（writer_* / assistant_*）
# - legacy Writer 字段（llm_provider / llm_model / llm_base_url）
# - 五渠道 key / base_url / model / models（llm_models 不是 Settings 字段——
#   候选链只按渠道存，见 config.py；快照它会让 fixture 自己 500）
_SNAPSHOT_FIELDS: tuple[str, ...] = (
    "writer_provider", "writer_api_key", "writer_base_url", "writer_model",
    "writer_max_tokens", "writer_timeout",
    "assistant_provider", "assistant_api_key", "assistant_base_url",
    "assistant_model", "assistant_max_tokens", "assistant_timeout",
    "llm_provider", "llm_model", "llm_base_url",
    "zhipu_api_key", "zhipu_base_url", "zhipu_model", "zhipu_models",
    "openrouter_api_key", "openrouter_base_url", "openrouter_model", "openrouter_models",
    "siliconflow_api_key", "siliconflow_base_url", "siliconflow_model", "siliconflow_models",
    "minimax_api_key", "minimax_base_url", "minimax_model", "minimax_models",
    "dashscope_api_key", "dashscope_base_url", "dashscope_models",
    # 第 8 步新增：distiller 六字段 + 通用 OpenAI 渠道字段
    "distiller_provider", "distiller_api_key", "distiller_base_url",
    "distiller_model", "distiller_max_tokens", "distiller_timeout",
    "openai_api_key", "openai_base_url", "openai_model", "openai_models",
    # 第 9 步新增：三角色思考档 / 地板开关 + minimax 老键
    "writer_thinking", "writer_budget_floor",
    "assistant_thinking", "assistant_budget_floor",
    "distiller_thinking", "distiller_budget_floor",
    "minimax_reasoning_effort",
)


@pytest.fixture(autouse=True)
def _clean_state():
    """每个用例：清库 + 清双轨单例 + 清角色 settings；结束后原样还原。"""
    reset_provider_registry()
    llm_provider_mod.reset_provider_cache()
    llm_provider_mod.reset_assistant_provider_cache()
    llm_provider_mod.reset_distiller_provider_cache()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    snap = {f: getattr(settings, f) for f in _SNAPSHOT_FIELDS}
    for f in _SNAPSHOT_FIELDS:
        if f.endswith(("_api_key", "_base_url")):
            setattr(settings, f, "")
    yield
    for f, v in snap.items():
        setattr(settings, f, v)
    reset_provider_registry()
    llm_provider_mod.reset_provider_cache()
    llm_provider_mod.reset_assistant_provider_cache()
    llm_provider_mod.reset_distiller_provider_cache()


@pytest.fixture
def db_session():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


def _put(db, **kwargs) -> dict:
    """直接调 PUT router（与既有测试的调用方式一致）。"""
    body = settings_router.LlmConfigIn(**kwargs)
    return settings_router.put_llm_config(body=body, db=db)


def _get(db) -> dict:
    return settings_router.get_llm_config(db=db)


# ====================================================================
# (a) GET：双角色视图 + 旧字段逐字保留
# ====================================================================


def test_get_returns_writer_and_assistant_blocks_with_nine_fields(db_session):
    """GET 出参含 writer / assistant 两个角色对象，基础字段 + 预算/思考开关齐全。"""
    out = _get(db_session)
    for role in ("writer", "assistant"):
        assert role in out, f"GET 出参缺 {role} 角色对象"
        block = out[role]
        for field in ("provider", "model", "api_key_masked", "has_key",
                      "base_url", "max_tokens", "timeout", "is_fallback", "label",
                      "thinking", "budget_floor", "thinking_control"):
            assert field in block, f"{role} 对象缺字段 {field}"
        assert isinstance(block["has_key"], bool)
        assert isinstance(block["is_fallback"], bool)
        assert isinstance(block["budget_floor"], bool)
        assert block["thinking"], "思考档不能是空串（后端应已解析出默认 high）"


def test_get_keeps_all_legacy_top_level_fields(db_session):
    """旧前端的四个顶层字段（provider/model/keys/providers/effective）必须原样在。"""
    out = _get(db_session)
    for key in ("provider", "model", "keys", "providers", "effective"):
        assert key in out, f"GET 出参缺原有顶层字段 {key}（旧前端会坏）"
    # keys 只覆盖需要填 key 的五个渠道（local 无需 key，只在 providers 元数据里）
    # ——这是第 6 步的既有口径，逐字保留
    assert set(out["keys"]) == set(settings_router._KEY_FIELD)
    assert set(out["providers"]) == set(settings_router.PROVIDER_META)
    assert "local" in out["providers"] and "local" not in out["keys"]
    assert "label" in out["effective"] and "is_fallback" in out["effective"]


def test_get_role_block_masks_key_and_reports_has_key(db_session):
    """key 脱敏：has_key 为真时 api_key_masked 不得含完整 key。"""
    settings.assistant_provider = "zhipu"
    settings.assistant_api_key = "abcd1234efgh5678"
    settings.assistant_model = "glm-4-flash"
    llm_provider_mod.reset_assistant_provider_cache()
    reset_provider_registry()

    block = _get(db_session)["assistant"]
    assert block["has_key"] is True
    assert "abcd1234efgh5678" not in block["api_key_masked"]
    assert block["api_key_masked"].startswith("abcd") and block["api_key_masked"].endswith("5678")


def test_get_assistant_block_reflects_live_singleton(db_session):
    """角色对象的 model/label 取**生效单例**上的真实值，不是配置推断。"""
    settings.assistant_provider = "zhipu"
    settings.assistant_api_key = "live-singleton-key"
    settings.assistant_model = "glm-4-flash"
    llm_provider_mod.reset_assistant_provider_cache()
    reset_provider_registry()

    block = _get(db_session)["assistant"]
    assert block["provider"] == "zhipu"
    assert block["model"] == "glm-4-flash"
    assert block["is_fallback"] is False
    assert block["label"]  # 单例标签非空


# ====================================================================
# (b) PUT role=assistant：持久化 + 只失效 assistant 缓存
# ====================================================================


def test_put_assistant_role_persists_assistant_keys(db_session):
    """role=assistant → 写 `assistant.*` 键（不是 llm.* 单槽）。"""
    _put(db_session, provider="zhipu", role="assistant",
         api_key="assistant-key-1", model="glm-4-flash")

    assert db_session.get(AppSetting, "assistant.provider").value == "zhipu"
    assert db_session.get(AppSetting, "assistant.api_key").value == "assistant-key-1"
    assert db_session.get(AppSetting, "assistant.model").value == "glm-4-flash"
    # 双轨隔离：Assistant 的配置**绝不**写进 legacy 键
    assert db_session.get(AppSetting, "llm.provider") is None
    assert db_session.get(AppSetting, "llm.zhipu_api_key") is None
    # settings 字段同步（读取侧第 1 档 = 显式角色配置）
    assert settings.assistant_provider == "zhipu"
    assert settings.assistant_api_key == "assistant-key-1"
    assert settings.assistant_model == "glm-4-flash"


def test_put_assistant_role_invalidates_only_assistant_cache(db_session):
    """改 Assistant 只重置 assistant 单例；Writer 单例原样不动。"""
    settings.llm_provider = "zhipu"
    settings.zhipu_api_key = "writer-channel-key"
    settings.zhipu_model = "glm-4-flash"
    settings.assistant_provider = "zhipu"
    settings.assistant_api_key = "assistant-old-key"
    llm_provider_mod.reset_provider_cache()
    llm_provider_mod.reset_assistant_provider_cache()
    reset_provider_registry()

    writer_before = llm_provider_mod.get_llm_provider()
    assistant_before = llm_provider_mod.get_assistant_provider()
    assert writer_before is not assistant_before

    _put(db_session, provider="zhipu", role="assistant", api_key="assistant-new-key")

    # Writer 单例：对象不变（没被重建）
    assert llm_provider_mod._PROVIDER is writer_before
    # Assistant 单例：被 invalidate 后按**新配置**重建（不是旧对象复用，
    # 也不是停在 None——PUT 出参要回显角色视图，取单例时自然重建）
    rebuilt = llm_provider_mod.get_assistant_provider()
    assert rebuilt is not assistant_before
    assert rebuilt.api_key == "assistant-new-key"


def test_put_assistant_accepts_max_tokens_and_timeout(db_session):
    """Assistant 的 max_tokens / timeout 可配（与 Writer 红线相反，见下）。"""
    _put(db_session, provider="zhipu", role="assistant",
         api_key="k", max_tokens=2048, timeout=90)
    assert db_session.get(AppSetting, "assistant.max_tokens").value == "2048"
    assert db_session.get(AppSetting, "assistant.timeout").value == "90"
    assert settings.assistant_max_tokens == 2048
    assert settings.assistant_timeout == 90


def test_put_assistant_rejects_models_chain(db_session):
    """assistant 是单模型配置，不接受 models 候选链（400，不静默忽略）。"""
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        _put(db_session, provider="zhipu", role="assistant",
             api_key="k", models=["glm-4-flash", "glm-z1-flash"])
    assert exc.value.status_code == 400


def test_put_assistant_allows_clearing_base_url(db_session):
    """Assistant 的 base_url 可显式清空（"" = 回渠道默认，build_provider 安全）。"""
    settings.assistant_base_url = "https://assistant.example.com/v4"
    _put(db_session, provider="zhipu", role="assistant",
         api_key="k", base_url="   ")
    assert db_session.get(AppSetting, "assistant.base_url").value == ""
    assert settings.assistant_base_url == ""


# ====================================================================
# (b') PUT role=writer：持久化 + 镜像 legacy + 只失效 writer 缓存
# ====================================================================


def test_put_writer_role_persists_and_mirrors_legacy(db_session):
    """writer 角色键落库，并镜像到 llm.*（Writer 单例只读 legacy 字段）。"""
    _put(db_session, provider="zhipu", role="writer",
         api_key="writer-role-key", model="glm-4-plus")

    assert db_session.get(AppSetting, "writer.provider").value == "zhipu"
    assert db_session.get(AppSetting, "writer.api_key").value == "writer-role-key"
    assert db_session.get(AppSetting, "writer.model").value == "glm-4-plus"
    # 镜像：没有这几条，UI 显示已改而生成链路照旧（静默失效）
    assert db_session.get(AppSetting, "llm.provider").value == "zhipu"
    assert db_session.get(AppSetting, "llm.zhipu_api_key").value == "writer-role-key"
    assert db_session.get(AppSetting, "llm.model").value == "glm-4-plus"
    assert settings.llm_provider == "zhipu"
    assert settings.zhipu_api_key == "writer-role-key"
    assert settings.zhipu_model == "glm-4-plus"


def test_put_writer_role_invalidates_only_writer_cache(db_session):
    """改 Writer 只重置 writer 单例；Assistant 单例原样不动（对称隔离）。"""
    settings.llm_provider = "zhipu"
    settings.zhipu_api_key = "writer-old-key"
    settings.assistant_provider = "zhipu"
    settings.assistant_api_key = "assistant-keep-key"
    llm_provider_mod.reset_provider_cache()
    llm_provider_mod.reset_assistant_provider_cache()
    reset_provider_registry()

    writer_before = llm_provider_mod.get_llm_provider()
    assistant_before = llm_provider_mod.get_assistant_provider()

    _put(db_session, provider="zhipu", role="writer", api_key="writer-new-key")

    # Writer 单例：按新 key 重建（invalidate → 出参回显时按新 legacy 字段重建）
    rebuilt_writer = llm_provider_mod.get_llm_provider()
    assert rebuilt_writer is not writer_before
    assert rebuilt_writer.api_key == "writer-new-key"
    # Assistant 单例：原样不动（改 Writer 不得顺带重建 Assistant）
    assert llm_provider_mod.get_assistant_provider() is assistant_before


def test_put_writer_role_accepts_max_tokens_and_timeout(db_session):
    """红线已解除：writer 的 max_tokens / timeout 可配，并且能热生效。"""
    _put(db_session, provider="zhipu", role="writer",
         api_key="k", max_tokens=4096, timeout=240)

    assert db_session.get(AppSetting, "writer.max_tokens").value == "4096"
    assert db_session.get(AppSetting, "writer.timeout").value == "240"
    assert settings.writer_max_tokens == 4096
    assert settings.writer_timeout == 240
    # GET 取单例真实值：默认地板 on 会把 4096/240 抬到 FLOOR_FULL。
    from app.llm.thinking_models import FLOOR_FULL

    block = _get(db_session)["writer"]
    assert block["max_tokens"] == max(4096, FLOOR_FULL[0])
    assert block["timeout"] == max(240, FLOOR_FULL[1])


def test_put_writer_role_still_reports_singleton_values_on_get(db_session):
    """GET 的 writer 对象如实展示单例真实值（默认地板会抬到 FULL 32768/300）。"""
    settings.llm_provider = "zhipu"
    settings.zhipu_api_key = "writer-channel-key"
    llm_provider_mod.reset_provider_cache()
    reset_provider_registry()

    from app.config import _PROVIDERS_YAML
    from app.llm.thinking_models import FLOOR_FULL

    block = _get(db_session)["writer"]
    # 不硬编码历史数字：口径 = yaml 默认值，地板 on 时再抬到 FLOOR_FULL。
    assert block["max_tokens"] == max(_PROVIDERS_YAML["writer"]["max_tokens"], FLOOR_FULL[0])
    assert block["timeout"] == max(_PROVIDERS_YAML["writer"]["timeout"], FLOOR_FULL[1])


# ====================================================================
# (c) legacy 模式：第 6 步行为逐字不变
# ====================================================================


def test_put_legacy_mode_writes_llm_keys_and_hot_reloads(db_session):
    """不带 role → 写 llm.* 键 + apply_runtime_config（第 6 步行为）。"""
    out = _put(db_session, provider="zhipu", api_key="legacy-key", model="glm-4-flash")

    assert db_session.get(AppSetting, "llm.provider").value == "zhipu"
    assert db_session.get(AppSetting, "llm.zhipu_api_key").value == "legacy-key"
    assert db_session.get(AppSetting, "llm.model").value == "glm-4-flash"
    assert settings.llm_provider == "zhipu"
    assert settings.zhipu_api_key == "legacy-key"
    # 不写角色键
    assert db_session.get(AppSetting, "writer.provider") is None
    assert db_session.get(AppSetting, "assistant.provider") is None
    # 出参仍是完整配置视图（旧前端照常读）
    assert out["provider"] == "zhipu"
    assert "writer" in out and "assistant" in out


def test_put_legacy_mode_rejects_role_only_fields(db_session):
    """legacy 模式携带角色专属字段 → 400（不静默忽略）。"""
    from fastapi import HTTPException

    for bad in ({"base_url": "https://x.example.com"}, {"max_tokens": 100},
                {"timeout": 30}, {"thinking": "high"}, {"budget_floor": False}):
        with pytest.raises(HTTPException) as exc:
            _put(db_session, provider="zhipu", api_key="k", **bad)
        assert exc.value.status_code == 400
        assert "角色" in str(exc.value.detail)


def test_put_legacy_mode_empty_api_key_keeps_previous(db_session):
    """legacy 口径：api_key 空 = 不改该 key（不写成空把自己锁死）。"""
    _put(db_session, provider="zhipu", api_key="first-key")
    _put(db_session, provider="zhipu", model="glm-4-plus")
    assert db_session.get(AppSetting, "llm.zhipu_api_key").value == "first-key"


def test_put_rejects_unknown_provider(db_session):
    """未知渠道 → 400（两种模式都一样）。"""
    from fastapi import HTTPException

    for kwargs in ({"provider": "not-a-channel"}, {"provider": "not-a-channel", "role": "writer"}):
        with pytest.raises(HTTPException) as exc:
            _put(db_session, api_key="k", **kwargs)
        assert exc.value.status_code == 400


# ====================================================================
# (d) 优先级链：显式 role > yaml 默认 > 渠道 legacy 回退
# ====================================================================


def test_explicit_assistant_config_beats_legacy_channel_key(db_session):
    """assistant_api_key 显式配置 → 优先于渠道 legacy key（dc39bbb 回退不被误用）。"""
    settings.zhipu_api_key = "legacy-channel-key"
    settings.zhipu_base_url = "https://legacy.example.com/v4"
    _put(db_session, provider="zhipu", role="assistant",
         api_key="explicit-assistant-key", model="glm-4-flash")

    cfg = settings.get_provider_config("assistant")
    assert cfg["api_key"] == "explicit-assistant-key"
    block = _get(db_session)["assistant"]
    assert block["has_key"] is True


def test_assistant_legacy_fallback_still_works_after_role_put(db_session):
    """角色显式留空 key 时仍走渠道回退（_legacy_channel_field 行为不破）。"""
    settings.assistant_provider = "zhipu"
    settings.assistant_api_key = ""
    settings.zhipu_api_key = "legacy-channel-key"
    settings.zhipu_model = "glm-4-flash"
    llm_provider_mod.reset_assistant_provider_cache()
    reset_provider_registry()

    cfg = settings.get_provider_config("assistant")
    assert cfg["api_key"] == "legacy-channel-key"
    provider = llm_provider_mod.build_assistant_provider()
    assert not isinstance(provider, LocalFallbackLLMProvider), (
        "渠道回退失效 → Assistant 又降级本地兜底（模型从来没被调用）"
    )


def test_writer_role_block_uses_legacy_chain_when_role_config_empty(db_session):
    """writer_provider 为空 → writer 视图回退 legacy 生效配置（不显示空）。"""
    settings.llm_provider = "zhipu"
    settings.zhipu_api_key = "writer-channel-key"
    settings.zhipu_model = "glm-4-flash"
    llm_provider_mod.reset_provider_cache()
    reset_provider_registry()

    block = _get(db_session)["writer"]
    assert block["provider"] == "zhipu"
    assert block["model"] == "glm-4-flash"
    assert block["has_key"] is True


# ====================================================================
# (e) 启动加载：角色键优先 → legacy 键 → writer 镜像
# ====================================================================


def _seed_setting(db, key: str, value: str) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value


def test_load_persisted_config_applies_role_keys_first(db_session):
    """启动加载：assistant 角色键覆盖 settings（优先级最高）。"""
    _seed_setting(db_session, "assistant.provider", "minimax")
    _seed_setting(db_session, "assistant.api_key", "startup-assistant-key")
    _seed_setting(db_session, "assistant.model", "MiniMax-M3.1-Flash-Preview")
    _seed_setting(db_session, "assistant.timeout", "45")
    db_session.commit()

    settings_router.load_persisted_llm_config(db_session)

    assert settings.assistant_provider == "minimax"
    assert settings.assistant_api_key == "startup-assistant-key"
    assert settings.assistant_model == "MiniMax-M3.1-Flash-Preview"
    assert settings.assistant_timeout == 45


def test_load_persisted_config_mirrors_writer_keys_to_legacy(db_session):
    """启动加载：writer 角色键镜像到 legacy 字段（重启后仍然生效）。"""
    _seed_setting(db_session, "writer.provider", "zhipu")
    _seed_setting(db_session, "writer.api_key", "startup-writer-key")
    _seed_setting(db_session, "writer.model", "glm-4-plus")
    db_session.commit()

    settings_router.load_persisted_llm_config(db_session)

    assert settings.writer_provider == "zhipu"
    assert settings.writer_api_key == "startup-writer-key"
    # 镜像面（Writer 单例的实际口径）
    assert settings.llm_provider == "zhipu"
    assert settings.zhipu_api_key == "startup-writer-key"
    assert settings.zhipu_model == "glm-4-plus"


def test_load_persisted_config_keeps_legacy_keys_working(db_session):
    """启动加载：没有角色键时，legacy 键照旧生效（第 6 步行为不破）。"""
    _seed_setting(db_session, "llm.provider", "zhipu")
    _seed_setting(db_session, "llm.zhipu_api_key", "legacy-startup-key")
    _seed_setting(db_session, "llm.model", "glm-4-flash")
    db_session.commit()

    settings_router.load_persisted_llm_config(db_session)

    assert settings.llm_provider == "zhipu"
    assert settings.zhipu_api_key == "legacy-startup-key"
    assert settings.zhipu_model == "glm-4-flash"


def test_load_persisted_config_ignores_dirty_int_values(db_session):
    """脏数据（max_tokens 非数字）不当成配置，保持 yaml/env 默认。"""
    _seed_setting(db_session, "assistant.max_tokens", "not-a-number")
    db_session.commit()

    settings_router.load_persisted_llm_config(db_session)

    assert settings.assistant_max_tokens == 131072  # yaml 默认，未被脏数据污染


# ====================================================================
# (f) 测试端点：带 role 的连通性测试
# ====================================================================


def test_llm_test_endpoint_with_role_local(db_session):
    """POST /api/settings/llm/test 带 role=local → ok + role 回显，不联网。"""
    out = settings_router.test_llm_config(
        body=settings_router.LlmTestIn(provider="local", role="assistant"), db=db_session
    )
    assert out["ok"] is True
    assert out["role"] == "assistant"


def test_llm_test_endpoint_role_requires_matching_channel(db_session):
    """表单渠道 ≠ 角色已存渠道 → 不拿 A 渠道的 key 测 B 渠道（回退为空）。"""
    _put(db_session, provider="zhipu", role="assistant", api_key="zhipu-key")
    out = settings_router.test_llm_config(
        body=settings_router.LlmTestIn(provider="minimax", role="assistant"),
        db=db_session,
    )
    # 不报 ok：没有 minimax 的 key 可测（zhipu 的 key 不会被借去测 minimax）
    assert out["ok"] is False
    assert "key" in out["error"]


# ====================================================================
# HTTP 层：StrictRequest / Literal 校验
# ====================================================================


def test_put_rejects_unknown_role_over_http(db_session):
    """role=admin → 422（Literal 白名单，不静默按 legacy 处理）。"""
    with TestClient(fastapi_app) as client:
        resp = client.put("/api/settings/llm", json={
            "provider": "zhipu", "role": "admin", "api_key": "k",
        })
        assert resp.status_code == 422


def test_put_rejects_extra_fields_over_http(db_session):
    """未知字段 → 422（StrictRequest，与其它端点一致）。"""
    with TestClient(fastapi_app) as client:
        resp = client.put("/api/settings/llm", json={
            "provider": "zhipu", "role": "assistant", "api_key": "k",
            "write_segment": 3,
        })
        assert resp.status_code == 422


def test_get_llm_over_http_returns_both_roles(db_session):
    """端到端：GET /api/settings/llm 200 且含双角色视图。"""
    with TestClient(fastapi_app) as client:
        resp = client.get("/api/settings/llm")
        assert resp.status_code == 200
        body = resp.json()
        assert body["writer"]["provider"]
        assert body["assistant"]["provider"]


# ====================================================================
# (g) 第 8 步：第三个角色 distiller（文风档案抽取用）
# ====================================================================


def test_get_returns_distiller_block_with_nine_fields(db_session):
    """GET 出参新增 `distiller` 角色对象，九字段齐全（与另两个角色同形）。"""
    out = _get(db_session)
    assert "distiller" in out, "GET 出参缺 distiller 角色对象"
    block = out["distiller"]
    for field in ("provider", "model", "api_key_masked", "has_key",
                  "base_url", "max_tokens", "timeout", "is_fallback", "label"):
        assert field in block, f"distiller 对象缺字段 {field}"
    assert isinstance(block["has_key"], bool)
    assert isinstance(block["is_fallback"], bool)


def test_distiller_default_timeout_is_longer_than_assistant(db_session):
    """蒸馏是长任务：默认 timeout 必须明显大于 Assistant（否则必然超时）。"""
    cfg = settings.get_provider_config("distiller")
    cfg_a = settings.get_provider_config("assistant")
    assert cfg["timeout"] > cfg_a["timeout"], (
        "distiller 默认 timeout 不大于 assistant —— 长任务会用诊断的超时跑，必然超时"
    )


def test_put_distiller_role_persists_distiller_keys_and_never_mirrors_legacy(db_session):
    """role=distiller → 写 `distiller.*` 键，**绝不**写 legacy（隔离底线同 Assistant）。"""
    _put(db_session, provider="zhipu", role="distiller",
         api_key="distiller-key-1", model="glm-4-flash")

    assert db_session.get(AppSetting, "distiller.provider").value == "zhipu"
    assert db_session.get(AppSetting, "distiller.api_key").value == "distiller-key-1"
    assert db_session.get(AppSetting, "distiller.model").value == "glm-4-flash"
    for legacy_key in ("llm.provider", "llm.zhipu_api_key", "llm.model"):
        assert db_session.get(AppSetting, legacy_key) is None, (
            f"distiller 配置镜像到了 legacy 键 {legacy_key}——第三条轨道不许改写 Writer 字段"
        )
    assert settings.distiller_provider == "zhipu"
    assert settings.distiller_api_key == "distiller-key-1"


def test_put_distiller_accepts_limits_but_rejects_chain(db_session):
    """distiller 与 assistant 同侧：可改 max_tokens/timeout，不接受 models 链。"""
    from fastapi import HTTPException

    _put(db_session, provider="zhipu", role="distiller",
         api_key="k", max_tokens=4096, timeout=300)
    assert db_session.get(AppSetting, "distiller.max_tokens").value == "4096"
    assert db_session.get(AppSetting, "distiller.timeout").value == "300"
    assert settings.distiller_max_tokens == 4096
    assert settings.distiller_timeout == 300

    with pytest.raises(HTTPException) as exc:
        _put(db_session, provider="zhipu", role="distiller",
             api_key="k", models=["glm-4-flash", "glm-z1-flash"])
    assert exc.value.status_code == 400


def test_put_distiller_invalidates_only_distiller_cache(db_session):
    """改 distiller 只重置本角色单例：writer / assistant 单例原样不动。"""
    settings.llm_provider = "zhipu"
    settings.zhipu_api_key = "writer-channel-key"
    settings.assistant_provider = "zhipu"
    settings.assistant_api_key = "assistant-keep-key"
    settings.distiller_provider = "zhipu"
    settings.distiller_api_key = "distiller-old-key"
    llm_provider_mod.reset_provider_cache()
    llm_provider_mod.reset_assistant_provider_cache()
    llm_provider_mod.reset_distiller_provider_cache()
    reset_provider_registry()

    writer_before = llm_provider_mod.get_llm_provider()
    assistant_before = llm_provider_mod.get_assistant_provider()
    distiller_before = llm_provider_mod.get_distiller_provider()

    _put(db_session, provider="zhipu", role="distiller", api_key="distiller-new-key")

    assert llm_provider_mod.get_llm_provider() is writer_before
    assert llm_provider_mod.get_assistant_provider() is assistant_before
    rebuilt = llm_provider_mod.get_distiller_provider()
    assert rebuilt is not distiller_before
    assert rebuilt.api_key == "distiller-new-key"


def test_distiller_provider_is_wired_into_registry(db_session):
    """registry.get('distiller') 能取到单例（蒸馏链路接线的唯一前提）。"""
    settings.distiller_provider = "zhipu"
    settings.distiller_api_key = "distiller-registry-key"
    settings.distiller_model = "glm-4-flash"
    llm_provider_mod.reset_distiller_provider_cache()
    reset_provider_registry()

    provider = get_provider_registry().get(DISTILLER_ROLE)
    assert not isinstance(provider, LocalFallbackLLMProvider), (
        "distiller 单例降级成本地兜底 —— 蒸馏链路会静默拿不到真实模型"
    )
    assert provider.api_key == "distiller-registry-key"


# ====================================================================
# (h) 第 8 步：通用 OpenAI 兼容渠道
# ====================================================================


def test_openai_channel_builds_provider_with_custom_base_url(db_session):
    """渠道 'openai' 走 OpenAI 协议实现，端点优先取传入的 base_url。"""
    from app.llm.provider import GenericOpenAIChatProvider

    settings.openai_base_url = "https://official.example.com/v1"
    custom = llm_provider_mod.build_provider(
        "openai", "sk-test", "gpt-4o-mini", "https://my-gateway.example.com/v1"
    )
    assert isinstance(custom, GenericOpenAIChatProvider)
    assert custom.base_url == "https://my-gateway.example.com/v1"

    # 不传端点 → 回落该渠道的默认地址（不是空串，否则请求会打到相对路径）
    fallback = llm_provider_mod.build_provider("openai", "sk-test", "gpt-4o-mini")
    assert fallback.base_url == "https://official.example.com/v1"


def test_put_openai_role_persists_base_url(db_session):
    """PUT role=distiller + provider=openai：端点与 key 都按角色落库。"""
    out = _put(db_session, provider="openai", role="distiller",
               api_key="sk-openai", model="gpt-4o-mini",
               base_url="https://my-gateway.example.com/v1")

    assert db_session.get(AppSetting, "distiller.base_url").value == "https://my-gateway.example.com/v1"
    assert settings.distiller_base_url == "https://my-gateway.example.com/v1"
    assert out["distiller"]["provider"] == "openai"
    assert out["distiller"]["base_url"] == "https://my-gateway.example.com/v1"


def test_openai_channel_is_accepted_over_http(db_session):
    """HTTP 层：provider=openai + role=distiller 不被 400/422 拒。"""
    with TestClient(fastapi_app) as client:
        resp = client.put("/api/settings/llm", json={
            "provider": "openai", "role": "distiller", "api_key": "sk-x",
            "model": "gpt-4o-mini", "base_url": "https://my-gateway.example.com/v1",
            "timeout": 240,
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["distiller"]["provider"] == "openai"


def _writer_singleton_after(**overrides) -> object:
    """按给定 settings 覆盖重建 Writer 单例（每次都先清缓存）。"""
    for field, value in overrides.items():
        setattr(settings, field, value)
    llm_provider_mod.reset_provider_cache()
    reset_provider_registry()
    return llm_provider_mod.get_llm_provider()


def test_writer_singleton_supports_openai_channel(db_session):
    """Writer 单例认得 'openai' 渠道：否则生成会静默降级成本地兜底模板。

    这条是需求闭环的守门测试——「通用 OpenAI 接口」若在 Writer 单例里没有
    分支，UI 显示已生效而正文其实是模板生成的（静默失效，极难排查）。
    """
    from app.llm.provider import GenericOpenAIChatProvider

    settings.llm_base_url = ""
    provider = _writer_singleton_after(
        llm_provider="openai",
        openai_api_key="sk-writer-openai",
        openai_base_url="https://my-gateway.example.com/v1",
        openai_model="gpt-4o-mini",
        openai_models="gpt-4o-mini,gpt-4o",
    )
    assert isinstance(provider, GenericOpenAIChatProvider), (
        "Writer 单例不认 openai 渠道 → 生成会降级 LocalFallback（需求半残）"
    )
    assert not isinstance(provider, LocalFallbackLLMProvider)
    assert provider.base_url == "https://my-gateway.example.com/v1"
    assert provider.model == "gpt-4o-mini"
    # 模型链与其余渠道同口径：读该渠道的 CSV（限流时按序切换）
    assert provider._models == ["gpt-4o-mini", "gpt-4o"]

    # 显式 llm_base_url 优先（与 dashscope 分支 `llm_base_url or dashscope_base_url` 同形）
    overridden = _writer_singleton_after(llm_base_url="https://override.example.com/v1")
    assert isinstance(overridden, GenericOpenAIChatProvider)
    assert overridden.base_url == "https://override.example.com/v1"


def test_writer_singleton_non_openai_channels_are_untouched(db_session):
    """新分支对既有渠道零影响：判据为假 → 走原有分支（行为逐字节不变）。"""
    from app.llm.provider import DashScopeChatProvider, ZhipuChatProvider

    settings.llm_base_url = ""

    zhipu = _writer_singleton_after(
        llm_provider="zhipu", zhipu_api_key="zk", zhipu_model="glm-4-flash",
    )
    assert isinstance(zhipu, ZhipuChatProvider)

    dashscope = _writer_singleton_after(
        llm_provider="dashscope", dashscope_api_key="dk", llm_model="qwen-plus",
    )
    assert isinstance(dashscope, DashScopeChatProvider)

    # 未知渠道 / openai 但没配 key：仍走 LocalFallback 兜底（与既有分支同判据形态）
    unknown = _writer_singleton_after(llm_provider="totally-unknown")
    assert isinstance(unknown, LocalFallbackLLMProvider)
    no_key = _writer_singleton_after(llm_provider="openai", openai_api_key="")
    assert isinstance(no_key, LocalFallbackLLMProvider)


# ====================================================================
# (i) 模型清单三处一致（下拉 / 运行时切换链 / 兜底模型不能漂移）
# ====================================================================


def test_model_lists_are_consistent_across_three_sources(db_session):
    """PROVIDER_META.default_models == config 的 *_models CSV == _default_model_for 首项。

    三处不一致的后果很具体：下拉里能选的模型不在运行时切换链上（或反过来），
    界面显示与真实生成链路对不上。
    """
    from app.llm.provider import _default_model_for

    models_field = settings_router._MODELS_FIELD
    for provider, meta in settings_router.PROVIDER_META.items():
        if provider == "local":
            # 本地兜底没有「渠道模型链」的概念：不参与本一致性校验
            continue
        defaults = meta["default_models"]
        assert defaults, f"{provider} 的 default_models 不能为空"
        # 1) 兜底模型 = 下拉首项
        assert _default_model_for(provider) == defaults[0], (
            f"{provider}: _default_model_for 与 default_models 首项不一致"
        )
        # 2) 运行时切换链 CSV = 下拉清单（有 CSV 的渠道）
        if provider in models_field:
            # 渠道键可能带连字符（command-code），Settings 的属性用下划线，
            # 必须先归一化再取 *_model_list 属性（返回已切分的 list）。
            field = f"{provider.replace('-', '_')}_model_list"
            csv_list = getattr(settings, field)
            assert csv_list == defaults, (
                f"{provider}: config 的 {models_field[provider]} 与 PROVIDER_META 不一致"
                f"（{csv_list} != {defaults}）"
            )


def test_default_model_field_points_at_an_existing_settings_field(db_session):
    """_MODEL_FIELD / _KEY_FIELD 指向的 settings 字段必须真实存在（否则热生效静默失效）。"""
    for mapping_name, mapping in (
        ("_KEY_FIELD", settings_router._KEY_FIELD),
        ("_MODEL_FIELD", settings_router._MODEL_FIELD),
        ("_MODELS_FIELD", settings_router._MODELS_FIELD),
    ):
        for provider, field in mapping.items():
            assert hasattr(settings, field), (
                f"{mapping_name}[{provider!r}] 指向的 settings 字段 {field!r} 不存在"
            )


# ====================================================================
# (j) 思考档 / 预算地板开关（三角色独立可配，默认「都取高的那一档」）
# ====================================================================


def test_default_thinking_is_high_for_every_role(db_session):
    """用户原话「之前经常因为没给高导致撞墙」：默认必须取高。"""
    for role in ("writer", "assistant", "distiller"):
        assert settings.effective_thinking(role) == "high", (
            f"{role} 默认思考档不是 high —— 又会撞预算墙"
        )


def test_opencode_go_default_thinking_is_off_but_explicit_level_wins(db_session):
    """OpenCode Go 默认关思考（实测开思考 185s 且截断）；显式保存 high 仍可开。"""
    for role in ("writer", "assistant", "distiller"):
        assert settings.effective_thinking(role, "opencode-go") == "off", role
    # 其它渠道保持历史默认 high，不被这次调整带偏
    assert settings.effective_thinking("assistant", "zhipu") == "high"

    settings.assistant_provider = "opencode-go"
    settings.assistant_api_key = "k"
    settings.assistant_model = "deepseek-v4.1-flash"
    settings.assistant_thinking = ""
    llm_provider_mod.reset_assistant_provider_cache()
    reset_provider_registry()
    block = _get(db_session)["assistant"]
    assert block["thinking"] == "off"
    assert block["thinking_control"]["mode"] == "disable"
    assert block["thinking_control"]["levels"] == ("off", "default")
    assert block["thinking_control"]["default"] == "off"

    # 作者显式选了「渠道默认 / high」——仍按用户选择开思考，默认不覆盖显式值
    settings.assistant_thinking = "high"
    assert settings.effective_thinking("assistant", "opencode-go") == "high"
    settings.assistant_thinking = "default"
    assert settings.effective_thinking("assistant", "opencode-go") == "default"
    settings.assistant_thinking = ""


def test_minimax_legacy_effort_is_fallback_only(db_session):
    """老键 MINIMAX_REASONING_EFFORT：只对 minimax 兜底，角色显式值优先。"""
    settings.minimax_reasoning_effort = "low"
    assert settings.effective_thinking("writer", "minimax") == "low"
    assert settings.effective_thinking("assistant", "minimax") == "low"
    # 非 minimax 渠道不读这个老键（否则 zhipu 也会被迫走 low）
    assert settings.effective_thinking("assistant", "zhipu") == "high"

    settings.assistant_thinking = "medium"
    assert settings.effective_thinking("assistant", "minimax") == "medium", (
        "角色显式档位被 MINIMAX_REASONING_EFFORT 盖住了 —— 新键必须优先"
    )


def test_put_role_persists_thinking_and_budget_floor(db_session):
    _put(db_session, provider="zhipu", role="assistant", api_key="k",
         thinking="medium", budget_floor=False, max_tokens=2048, timeout=60)

    assert db_session.get(AppSetting, "assistant.thinking").value == "medium"
    assert db_session.get(AppSetting, "assistant.budget_floor").value == "off"
    assert settings.assistant_thinking == "medium"
    assert settings.assistant_budget_floor is False

    block = _get(db_session)["assistant"]
    assert block["thinking"] == "medium"
    assert block["budget_floor"] is False


def test_put_role_rejects_unknown_thinking_level(db_session):
    """未知档位当场 400，不回退成默认（静默回退会让人以为选上了）。"""
    from fastapi import HTTPException

    for bad in ("", "turbo", "very-high"):
        with pytest.raises(HTTPException) as exc:
            _put(db_session, provider="zhipu", role="assistant",
                 api_key="k", thinking=bad)
        assert exc.value.status_code == 400
        assert "thinking" in str(exc.value.detail)


def test_put_role_rejects_out_of_range_budget(db_session):
    """越界数字当场 400（0 / 超过上限都不接受）。"""
    from fastapi import HTTPException

    for bad in ({"max_tokens": 0}, {"max_tokens": 131073},
                {"timeout": 0}, {"timeout": 3601}):
        with pytest.raises(HTTPException) as exc:
            _put(db_session, provider="zhipu", role="assistant", api_key="k", **bad)
        assert exc.value.status_code == 400


def test_put_role_floor_off_requires_both_values(db_session):
    """关地板 = 严格按用户值：缺任一数字就 400（留空让默认值顶上等于没关）。"""
    from fastapi import HTTPException

    for bad in ({"budget_floor": False},
                {"budget_floor": False, "max_tokens": 2048},
                {"budget_floor": False, "timeout": 60}):
        with pytest.raises(HTTPException) as exc:
            _put(db_session, provider="zhipu", role="assistant", api_key="k", **bad)
        assert exc.value.status_code == 400
        assert "budget_floor" in str(exc.value.detail)


def test_build_role_provider_applies_full_floor_by_default(db_session):
    """地板 on（默认）：配置 1024/60 也抬到 FLOOR_FULL 32768/300。"""
    from app.llm.thinking_models import FLOOR_FULL

    settings.assistant_provider = "zhipu"
    settings.assistant_api_key = "k"
    settings.assistant_model = "glm-4-flash"
    settings.assistant_max_tokens = 1024
    settings.assistant_timeout = 60
    settings.assistant_budget_floor = True
    llm_provider_mod.reset_assistant_provider_cache()

    provider = llm_provider_mod.build_assistant_provider()
    assert provider.max_tokens == FLOOR_FULL[0]
    assert provider.timeout == FLOOR_FULL[1]
    assert provider.stream_timeout == FLOOR_FULL[1]


def test_build_role_provider_floor_off_keeps_user_values(db_session):
    """地板 off：2048/60 原样保留，一个数字都不抬。"""
    settings.assistant_provider = "zhipu"
    settings.assistant_api_key = "k"
    settings.assistant_model = "glm-4-flash"
    settings.assistant_max_tokens = 2048
    settings.assistant_timeout = 60
    settings.assistant_budget_floor = False
    llm_provider_mod.reset_assistant_provider_cache()

    provider = llm_provider_mod.build_assistant_provider()
    assert provider.max_tokens == 2048
    assert provider.timeout == 60
    assert provider.stream_timeout == 60


def test_minimax_provider_internal_floor_respects_switch(db_session):
    """地板 off 时 MiniMax 内部也不抬；思考档仍然生效（reasoning_effort=high）。"""
    settings.assistant_provider = "minimax"
    settings.assistant_api_key = "k"
    settings.assistant_model = "MiniMax-M3.1-Flash-Preview"
    settings.assistant_max_tokens = 2048
    settings.assistant_timeout = 60
    settings.assistant_budget_floor = False
    llm_provider_mod.reset_assistant_provider_cache()

    provider = llm_provider_mod.build_assistant_provider()
    assert provider.max_tokens == 2048
    assert provider.timeout == 60
    assert provider.extra_body.get("reasoning_effort") == "high"


def test_writer_singleton_applies_full_floor_by_default(db_session):
    """Writer 默认路径同样吃地板：2048/60 → 32768/300。"""
    from app.llm.thinking_models import FLOOR_FULL

    provider = _writer_singleton_after(
        llm_provider="zhipu", zhipu_api_key="zk", zhipu_model="glm-4-flash",
        writer_max_tokens=2048, writer_timeout=60, writer_budget_floor=True,
    )
    assert provider.max_tokens == FLOOR_FULL[0]
    assert provider.timeout == FLOOR_FULL[1]
    assert provider.stream_timeout == FLOOR_FULL[1]


def test_writer_singleton_floor_off_keeps_user_values(db_session):
    provider = _writer_singleton_after(
        llm_provider="zhipu", zhipu_api_key="zk", zhipu_model="glm-4-flash",
        writer_max_tokens=2048, writer_timeout=60, writer_budget_floor=False,
    )
    assert provider.max_tokens == 2048
    assert provider.timeout == 60
    # stream_timeout 是独立字段（writer_stream_timeout），不跟 timeout 联动
    assert provider.stream_timeout == settings.writer_stream_timeout


def test_writer_minimax_thinking_reaches_provider(db_session):
    """Writer 的 thinking 以前从不接线：high 必须真的进请求体。"""
    provider = _writer_singleton_after(
        llm_provider="minimax",
        minimax_api_key="mk",
        minimax_model="MiniMax-M3.1-Flash-Preview",
    )
    assert provider.extra_body.get("reasoning_effort") == "high"


def test_get_role_block_exposes_thinking_control(db_session):
    """只读控件也拿到契约：前端下拉直接用 levels，不在界面上重写渠道知识。"""
    settings.assistant_provider = "minimax"
    settings.assistant_api_key = "k"
    settings.assistant_model = "MiniMax-M3.1-Flash-Preview"
    llm_provider_mod.reset_assistant_provider_cache()
    reset_provider_registry()

    ctl = _get(db_session)["assistant"]["thinking_control"]
    assert ctl["mode"] == "effort"
    assert ctl["field"] == "reasoning_effort"
    assert "high" in ctl["levels"]


def test_load_persisted_config_applies_budget_switches(db_session):
    """重启后地板开关与思考档必须恢复（否则等于每次重启都回到默认高档）。"""
    _seed_setting(db_session, "writer.budget_floor", "off")
    _seed_setting(db_session, "assistant.thinking", "low")
    db_session.commit()

    settings_router.load_persisted_llm_config(db_session)

    assert settings.writer_budget_floor is False
    assert settings.assistant_thinking == "low"


def test_load_persisted_config_ignores_dirty_budget_values(db_session):
    """脏值（maybe / 未知档位）跳过，保持 yaml/env 默认。"""
    _seed_setting(db_session, "assistant.budget_floor", "maybe")
    _seed_setting(db_session, "distiller.thinking", "ultra")
    db_session.commit()

    settings_router.load_persisted_llm_config(db_session)

    assert settings.assistant_budget_floor is True
    assert settings.distiller_thinking == ""
