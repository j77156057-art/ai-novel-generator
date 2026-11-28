"""跨渠道陈旧模型链 / 单次失败留痕的回归。

背景（2026-11-23）：项目 11 生成后处理出现 10 次「MiniMax 模型链全部失败，
最后错误: HTTP Error 400」。真因是 legacy `llm.models` 里留着上一个渠道的
`deepseek/deepseek-v4.1-flash`，启动加载时被映射进 MiniMax 的候选链——第二个
候选在 MiniMax 端点必然 400，把首个模型的真实错误盖掉。
"""
from __future__ import annotations

import io
from types import SimpleNamespace
from urllib.error import HTTPError

from app.config import settings
from app.llm.provider import (
    MiniMaxChatProvider,
    _http_error_brief,
    _thinking_off_allowed,
    reset_provider_cache,
)
from app.routers.settings import load_persisted_llm_config


class _FakeResult:
    def __init__(self, rows) -> None:
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    """只服务 `load_persisted_llm_config` 的 `db.execute(select(...))`。"""

    def __init__(self, rows) -> None:
        self._rows = rows

    def execute(self, *_args, **_kwargs):
        return _FakeResult(self._rows)


def _restore(snapshot: dict) -> None:
    for name in [n for n in vars(settings) if n not in snapshot]:
        delattr(settings, name)
    vars(settings).update(snapshot)
    reset_provider_cache()


def test_writer_explicit_model_ignores_stale_legacy_chain():
    """writer 显式选过模型时，legacy `llm.models` 不得污染该渠道候选链。"""
    snapshot = dict(vars(settings))
    try:
        settings.llm_provider = "command-code"
        settings.minimax_model = "MiniMax-M3.1-Flash"
        settings.minimax_models = "MiniMax-M3.1-Flash-Preview"
        settings.minimax_api_key = "test-key"

        rows = [
            SimpleNamespace(key="llm.provider", value="minimax"),
            SimpleNamespace(key="llm.model", value="MiniMax-M3.1-Flash-Preview"),
            # 上一个渠道留下的陈旧链。
            SimpleNamespace(key="llm.models", value="deepseek/deepseek-v4.1-flash"),
            SimpleNamespace(key="writer.provider", value="minimax"),
            SimpleNamespace(key="writer.model", value="MiniMax-M3.1-Flash-Preview"),
        ]
        load_persisted_llm_config(_FakeSession(rows))

        assert settings.llm_provider == "minimax"
        assert settings.minimax_model == "MiniMax-M3.1-Flash-Preview"
        # 陈旧链没有被映射进 minimax_models。
        assert "deepseek" not in settings.minimax_models

        reset_provider_cache()
        chain = settings.minimax_model_list
        assert all("deepseek" not in m for m in chain), chain
    finally:
        _restore(snapshot)


def test_legacy_chain_still_applies_without_writer_model():
    """没有 writer 显式模型时，legacy 链的原有行为保持不变。"""
    snapshot = dict(vars(settings))
    try:
        settings.llm_provider = "command-code"
        settings.command_code_models = "deepseek/deepseek-v4.1-flash"
        rows = [
            SimpleNamespace(key="llm.provider", value="command-code"),
            SimpleNamespace(key="llm.models", value="deepseek/deepseek-v4.1-flash,other/model"),
        ]
        load_persisted_llm_config(_FakeSession(rows))
        assert settings.command_code_models == "deepseek/deepseek-v4.1-flash,other/model"
    finally:
        _restore(snapshot)


def test_thinking_off_is_not_sent_to_minimax_m31():
    """MiniMax-M3.1 关不掉思考：不发 disabled，改为压到最低档 low。"""
    assert _thinking_off_allowed("MiniMax-M3.1-Flash-Preview") is False

    prov = MiniMaxChatProvider("test-key", "http://127.0.0.1:9/v1", "MiniMax-M3.1-Flash-Preview")
    variant = prov.variant(thinking_off=True, max_tokens=16000)
    assert "thinking" not in (variant.extra_body or {})
    assert variant.extra_body.get("reasoning_effort") == "low"
    assert variant.max_tokens == 16000

    # 即使写手角色配的是 high，校正/改写变体也必须压到 low。
    high = MiniMaxChatProvider(
        "test-key", "http://127.0.0.1:9/v1", "MiniMax-M3.1-Flash-Preview",
        reasoning_effort="high",
    )
    assert high.variant(thinking_off=True).extra_body.get("reasoning_effort") == "low"

    # 老 M3 是 off_capable，仍按旧行为发 disabled，不加 effort。
    assert _thinking_off_allowed("MiniMax-M3") is True
    old = MiniMaxChatProvider("test-key", "http://127.0.0.1:9/v1", "MiniMax-M3")
    old_variant = old.variant(thinking_off=True)
    assert old_variant.extra_body.get("thinking") == {"type": "disabled"}
    assert "reasoning_effort" not in old_variant.extra_body


def test_rewrite_style_retries_without_temperature_on_type_error():
    """老 provider 的 chat 不接 temperature：文风改写不能因此整段放弃。"""
    from app.generation.rewrite import rewrite_style

    class _NoTempProvider:
        def __init__(self) -> None:
            self.calls = 0

        def chat(self, system: str, user: str):  # 只接受旧签名
            self.calls += 1
            return "他慢慢走进屋里看了一圈。桌上摆着一只旧茶杯。窗外雨下得很小。他坐下来一直没说话。"

    provider = _NoTempProvider()
    text = "他走进屋里看了看。桌上放着一只旧茶杯。窗外雨下得很小。他坐下没说话。"
    _out, info = rewrite_style(text, provider)
    assert provider.calls == 1
    assert info.get("reason") != "调用失败: TypeError"


def test_http_error_brief_reads_body_once():
    """400 的响应体要进错误摘要，且 body 只读一次后仍能被限流识别复用。"""
    err = HTTPError(
        "http://example.test/chat/completions",
        400,
        "Bad Request",
        {},
        io.BytesIO(b'{"error":{"message":"invalid max_tokens"}}'),
    )
    brief = _http_error_brief(err)
    assert "HTTP 400" in brief
    assert "invalid max_tokens" in brief

    # 第二次读取走缓存，不返回空串。
    assert "invalid max_tokens" in _http_error_brief(err)


def test_secret_masking_is_single_implementation():
    """密钥脱敏只有一处实现：设置页与探测接口必须给出同一个掩码。

    背景（2026-11-26）：`/api/assistant/probe-thinking` 把 `_resolve_probe_target`
    的返回值原样回给前端，`api_key` 是**明文**；而 `/api/settings/llm` 显示的是
    `95ef***WNaP`。同一份数据两套口径，等于把渠道密钥泄露给任何能调接口的人。
    """
    from app.routers.assistant_probe import _public_target
    from app.routers.settings import _mask
    from app.text_values import mask_secret

    key = "95ef0720518b40349b97a021c17c62e3.E2AXOMPCXHOsWNaP"
    assert mask_secret(key) == "95ef***WNaP"
    assert _mask(key) == mask_secret(key)
    # 短 key 不能靠「前 4 + 后 4」拼出原文。
    assert mask_secret("short") == "***"
    assert mask_secret("") == ""

    target = {"provider": "zhipu", "base_url": "https://x", "api_key": key,
              "model": "glm-4-flash", "source": "explicit"}
    public = _public_target(target)
    assert public["api_key"] == "95ef***WNaP"
    # 其余字段照常下发（前端要靠它们显示「探测的是哪个渠道/模型」）。
    assert public["provider"] == "zhipu"
    assert public["model"] == "glm-4-flash"
    # 不能就地改掉调用方的 target：探测本身还要用真 key 发请求。
    assert target["api_key"] == key


def test_redact_secrets_scrubs_key_shapes_in_free_text():
    """自由文本里的密钥形态必须被洗掉，键名与其余内容保留。

    背景（2026-11-26）：`_http_error_brief()` 把厂商响应体截 300 字拼进
    `logger.error` 与 `RuntimeError`；部分厂商会在错误体里回显收到的 key。
    这段文本是**自由文本**，key 可能夹在任意位置，只能按形态认。
    """
    from app.text_values import redact_secrets

    # Bearer 头：保留键名，只洗 token。
    assert redact_secrets("Authorization: Bearer sk-abcdef1234567890") == (
        "Authorization: Bearer ***"
    )
    # 裸 sk- 前缀（OpenAI / OpenRouter / MiniMax）。
    assert "sk-abcdef1234567890" not in redact_secrets(
        '{"error":"invalid key sk-abcdef1234567890"}'
    )
    # 智谱形态：32 位 hex + "." + 后缀。
    zhipu = "95ef0720518b40349b97a021c17c62e3.E2AXOMPCXHOsWNaP"
    assert zhipu not in redact_secrets(f"bad key {zhipu} rejected")
    # JSON / 表单回显：保留键名与分隔符。
    assert redact_secrets('{"api_key": "abcdef1234567890"}') == '{"api_key": ***}'
    assert redact_secrets("x-api-key=abcdef1234567890") == "x-api-key=***"

    # 非密钥内容原样保留（不能把正常错误信息洗没了）。
    plain = "HTTP 400: invalid max_tokens (must be <= 8192)"
    assert redact_secrets(plain) == plain
    # 幂等：已脱敏的掩码不会被二次处理。
    masked = "95ef***WNaP"
    assert redact_secrets(masked) == masked
    assert redact_secrets("") == ""


def test_http_error_brief_redacts_key_echoed_in_body():
    """厂商在 400 响应体里回显 key 时，错误摘要里不能出现明文。"""
    key = "sk-abcdef1234567890abcdef"
    err = HTTPError(
        "http://example.test/chat/completions",
        400,
        "Bad Request",
        {},
        io.BytesIO(
            ('{"error":{"message":"invalid api_key ' + key + '"}}').encode()
        ),
    )
    brief = _http_error_brief(err)
    assert key not in brief
    assert "HTTP 400" in brief
    # 真因仍要保留：脱敏不能把「为什么失败」一起洗掉。
    assert "invalid api_key" in brief


def test_log_filter_scrubs_secrets_in_message_and_args():
    """日志兜底：任何 logger 写出的密钥形态都会被 handler 过滤器洗掉。

    这是「新加一行日志就漏一次」的兜底——不依赖调用方记得脱敏。
    直接构造 LogRecord 测 filter 本身：不依赖 logging 配置，也不会因为
    propagate / handler 差异而漏测。
    """
    import logging

    from app.log_redaction import SecretRedactingFilter

    key = "sk-abcdef1234567890abcdef"
    flt = SecretRedactingFilter()

    # 1) 密钥在 args 里（`logger.warning("...%s", exc)` 的常见形态）
    rec = logging.LogRecord(
        "test", logging.WARNING, __file__, 1,
        "调用失败：%s", (f"invalid key {key}",), None,
    )
    assert flt.filter(rec) is True
    assert key not in rec.getMessage()
    assert "调用失败" in rec.getMessage()

    # 2) 密钥直接拼进 message
    rec2 = logging.LogRecord(
        "test", logging.WARNING, __file__, 1,
        f"直接拼进 message 的 {key}", None, None,
    )
    flt.filter(rec2)
    assert key not in rec2.getMessage()

    # 3) dict 形态的 args（`logger.warning("%(err)s", {"err": ...})`）。
    #    logging 会把 mapping 包成单元素 tuple，这里按真实形态构造。
    rec3 = logging.LogRecord(
        "test", logging.WARNING, __file__, 1,
        "%(err)s", ({"err": f"Bearer {key}"},), None,
    )
    flt.filter(rec3)
    assert key not in rec3.getMessage()

    # 4) 非字符串 args 原样保留（不能把数字 / 对象洗坏）
    rec4 = logging.LogRecord(
        "test", logging.WARNING, __file__, 1, "耗时 %d ms", (123,), None,
    )
    flt.filter(rec4)
    assert rec4.getMessage() == "耗时 123 ms"

    # 5) 异常对象作为 args（`logger.error("...%s", exc)` 的常见形态）：
    #    str(exc) 里带 key 时也要洗掉。
    rec5 = logging.LogRecord(
        "test", logging.ERROR, __file__, 1,
        "调用失败: %s", (RuntimeError(f"invalid key {key}"),), None,
    )
    flt.filter(rec5)
    assert key not in rec5.getMessage()
    assert "调用失败" in rec5.getMessage()
