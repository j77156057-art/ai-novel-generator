"""opencode go 接入设置页与 Writer/角色链路的回归（2026-12-09）。

背景：provider 类与 build_provider 早已支持 opencode-go，但设置页渠道表
（PROVIDER_META）与 Writer 的 legacy 渠道分支都缺这一项 —— 表现为「代码里
有、界面选不到」，以及即使绕过界面写库，Writer 也会静默落回本地模板。
"""

from app.config import settings
from app.llm.provider import (
    OpenCodeGoChatProvider,
    _build_channel_provider,
    build_role_provider,
)
from app.routers import settings as settings_router


def test_provider_meta_and_settings_mappings():
    meta = settings_router.PROVIDER_META["opencode-go"]
    assert meta["default_models"] == ["deepseek-v4.1-flash"]
    assert settings_router._KEY_FIELD["opencode-go"] == "opencode_go_api_key"
    assert settings_router._MODEL_FIELD["opencode-go"] == "opencode_go_model"
    assert settings_router._MODELS_FIELD["opencode-go"] == "opencode_go_models"
    assert settings.opencode_go_model_list == ["deepseek-v4.1-flash"]


def test_writer_legacy_channel_builds_opencode(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "opencode-go")
    monkeypatch.setattr(settings, "opencode_go_api_key", "oc_sk_test")
    monkeypatch.setattr(settings, "opencode_go_model", "deepseek-v4.1-flash")

    p = _build_channel_provider()

    assert isinstance(p, OpenCodeGoChatProvider)
    assert p.base_url == "https://opencode.ai/inference/go/openai/v1"
    assert p.model == "deepseek-v4.1-flash"
    assert p.extra_headers["x-opencode-session"]
    assert p.extra_headers["User-Agent"].startswith("Mozilla/5.0")


def test_assistant_role_builds_opencode(monkeypatch):
    monkeypatch.setattr(settings, "assistant_provider", "opencode-go")
    monkeypatch.setattr(settings, "assistant_api_key", "oc_sk_test")
    monkeypatch.setattr(settings, "assistant_model", "deepseek-v4.1-flash")

    p = build_role_provider("assistant")

    assert isinstance(p, OpenCodeGoChatProvider)
    assert p.model == "deepseek-v4.1-flash"
