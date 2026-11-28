"""文本型配置值的解析（全项目唯一实现）。"""
from __future__ import annotations

import re

#: 密钥样式的兜底正则。用于**自由文本**（厂商错误体、异常消息、日志行）里
#: 把可能被回显的 key 洗掉——这类文本我们无法预知厂商会怎么拼，只能按形态认。
#:
#: 覆盖的形态（都来自本项目实际接入的渠道）：
#: - `sk-...` / `sk-or-v1-...` / `sk-cp-...`（OpenAI / OpenRouter / MiniMax）
#: - `Bearer <token>`（几乎所有渠道的鉴权头回显）
#: - 32 位 hex + `.` + 8 位以上（智谱 `95ef...WNaP` 的形态）
#: - `api_key=...` / `"api_key": "..."` / `x-api-key: ...`（JSON 或表单回显）
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\b[0-9a-fA-F]{32}\.[A-Za-z0-9]{8,}"),
    re.compile(
        r"(?i)([\"']?(?:api[_-]?key|x-api-key|access[_-]?token|secret)[\"']?\s*[:=]\s*)"
        r"[\"']?[A-Za-z0-9._\-]{8,}[\"']?"
    ),
)


def mask_secret(value: str | None) -> str:
    """把 API key 之类的密钥脱敏成「前 4 + *** + 后 4」。

    为什么要有唯一实现：`/api/settings/llm`、`/api/settings/web-search` 各自
    抄过一份 `_mask`，而 `/api/assistant/probe-*` 直接把 `target` 原样返回，
    于是同一个 key 在设置页是 `95ef***WNaP`、在探测接口是明文。脱敏必须只有
    一处实现，新增接口才不会又漏一个。
    """
    key = (value or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "***"
    return f"{key[:4]}***{key[-4:]}"


def redact_secrets(text: str | None) -> str:
    """把自由文本里**可能被回显的密钥**洗成掩码，其余内容原样保留。

    为什么需要它（而不是只用 `mask_secret`）：`mask_secret` 处理的是「我知道
    这个字段就是 key」；而厂商错误体、异常消息、日志行是**自由文本**，key 可能
    夹在任意位置（`{"error":"invalid key sk-abc..."}`、`Bearer xxx`）。这类文本
    会进服务端日志、也会经 `/api/settings/*/test` 的 `error` 字段回给前端，
    必须在**产生时**就洗掉，而不是指望每个消费方都记得脱敏。

    设计取舍：
    - 只认**形态**，不认具体值——不需要知道当前配置了哪些 key，因此对
      「用户刚换掉、但旧 key 还在错误体里」的情况同样有效；
    - 保留 `Bearer` / `api_key=` 这类**键名**，只替换值：日志仍能看出
      「这里原本有个 key」，排查时不会误以为字段缺失；
    - 幂等：已脱敏的 `95ef***WNaP` 不会被二次处理（`***` 不匹配任何模式）。
    """
    if not text:
        return ""
    out = str(text)
    # Bearer 头：保留 "Bearer "，只洗 token。
    out = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)} ***", out)
    # 裸 sk- 前缀的 key。
    out = _SECRET_PATTERNS[1].sub("sk-***", out)
    # 智谱形态：32 位 hex + "." + 后缀。
    out = _SECRET_PATTERNS[2].sub("***", out)
    # `api_key=xxx` / `"api_key": "xxx"`：保留键名与分隔符。
    out = _SECRET_PATTERNS[3].sub(lambda m: f"{m.group(1)}***", out)
    return out


def parse_bool(value: str | None) -> bool | None:
    """把配置里的布尔串解析成 bool；脏值返回 None（调用方跳过）。

    支持 `on/off`、`true/false`、`1/0`、`yes/no`（大小写、首尾空白都容忍）。
    """
    raw = (value or "").strip().lower()
    if raw in {"on", "true", "1", "yes"}:
        return True
    if raw in {"off", "false", "0", "no"}:
        return False
    return None
