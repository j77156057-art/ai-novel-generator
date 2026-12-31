"""提炼链路共享的 LLM 路由（从旧 `style.narrative` 拆出，供新引擎直接使用）。

新引擎（corpus_pipeline / 深度画像 / 维度发现）不该为了选 provider 而 import
整个旧 narrative 模块；这里只保留「distiller 优先、缺配置回落 Writer」这一条规则。
旧模块保留同名 wrapper 以兼容尚未迁移的调用方。
"""
from __future__ import annotations

import logging


def resolve_distill_provider():
    """提炼链路用哪个 provider：优先 distiller 角色，没配则回落 Writer。

    `build_distiller_provider()` 在没填 provider / 没填 api_key 时会返回
    `LocalFallbackLLMProvider`；直接用它提炼会静默降级成本地模板。因此只有
    解析结果不是 LocalFallback 才使用 distiller，否则走原 Writer 单例。
    """
    from app.llm import get_distiller_provider
    from app.llm.provider import LocalFallbackLLMProvider, get_llm_provider

    try:
        candidate = get_distiller_provider()
    except Exception as exc:  # noqa: BLE001 —— 配置异常不让提炼链路整体失败
        logging.getLogger(__name__).warning(
            "distiller provider 解析失败，回落 Writer provider：%s: %s",
            type(exc).__name__, exc,
        )
        candidate = None
    if candidate is not None and not isinstance(candidate, LocalFallbackLLMProvider):
        return candidate
    return get_llm_provider()
