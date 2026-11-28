"""日志脱敏过滤器：把日志行里可能出现的密钥洗成掩码。

## 为什么需要它（而不是只靠调用方自觉）

`_http_error_brief()` 与搜索渠道的错误体已经在**产生时**脱敏了，但日志是
「谁都能写」的：任何一处 `logger.warning("...%s", exc)` 都可能把厂商回显的
key 带进日志文件。逐个调用点去改是不可维护的——新加一行日志就漏一次。

所以在 logging 层加一道**兜底**：所有经 root logger 输出的记录，在格式化前
把 message 与 args 里的密钥形态洗掉。这样即使某个调用点忘了脱敏，日志里也
不会出现明文 key。

## 为什么挂在 root handler 上而不是 logger 上

`logging.basicConfig()` 在 `app/main.py` 里给 root 配了 handler；uvicorn 也有
自己的 handler。过滤器挂在 **handler** 上才能覆盖「所有 logger → 该 handler」
的全部记录（挂在某个 logger 上只影响它自己及其子 logger）。

## 边界

- 只处理 `record.msg` 与 `record.args`，不碰 `exc_info` 的 traceback 文本
  （traceback 里出现密钥的概率极低，且改写它会破坏堆栈可读性）；
- 幂等：已脱敏的 `95ef***WNaP` 不会被二次处理。
"""
from __future__ import annotations

import logging
from collections.abc import Mapping

from app.text_values import redact_secrets


def _redact_mapping(value: Mapping) -> dict:
    """把 mapping 里的字符串值逐个脱敏（键名不动）。"""
    return {
        k: _redact_value(v) for k, v in value.items()
    }


def _redact_value(value: object) -> object:
    """单个日志参数脱敏。

    异常对象也要处理：`logger.error("...%s", exc)` 是极常见的写法，而
    `str(exc)` 可能带着厂商回显的 key。异常只会用 `%s` 格式化，转成字符串
    不会破坏格式（数字 / 对象原样返回，`%d` 之类照常工作）。
    """
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, BaseException):
        return redact_secrets(str(value))
    return value


class SecretRedactingFilter(logging.Filter):
    """把日志记录里的密钥形态替换成掩码（就地改 record，不新建记录）。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = redact_secrets(record.msg)
            if record.args:
                if isinstance(record.args, Mapping):
                    record.args = _redact_mapping(record.args)
                elif isinstance(record.args, tuple):
                    # logging 的 `logger.warning("%(err)s", {"err": ...})` 会把
                    # mapping 包成单元素 tuple，所以 tuple 里也要处理 mapping。
                    record.args = tuple(
                        _redact_mapping(a) if isinstance(a, Mapping)
                        else _redact_value(a)
                        for a in record.args
                    )
        except Exception:  # noqa: BLE001 —— 脱敏失败绝不能吞掉日志本身
            pass
        return True


def install_secret_redaction() -> None:
    """给 root logger 的每个 handler 装上脱敏过滤器（幂等）。

    在 `app/main.py` 的 `logging.basicConfig()` 之后调用一次。重复调用不会
    重复添加（按类型判重），测试里反复 import 也不会堆过滤器。
    """
    root = logging.getLogger()
    for handler in root.handlers:
        if not any(isinstance(f, SecretRedactingFilter) for f in handler.filters):
            handler.addFilter(SecretRedactingFilter())
