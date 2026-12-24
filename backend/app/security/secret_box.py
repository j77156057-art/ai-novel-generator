# -*- coding: utf-8 -*-
"""密钥静态加密（AppSetting 里的 api_key 落库前加密）。

形态：``enc:v1:<Fernet token>``。密钥从 ``APP_SECRET_KEY`` 派生
（``base64.urlsafe_b64encode(sha256(口令).digest())``），不落盘、不进日志。

三条硬规则（踩了就是数据损坏，不是「功能不完整」）：

1. **``APP_SECRET_KEY`` 留空 = 两个方向都直通**：不加密、不解密、不改任何值。
   默认部署因此与改造前逐字节等价（`tests/test_settings_roles.py` 断言库里
   就是明文 key）。
2. **``encrypt_value`` 幂等**：已有 ``enc:v1:`` 前缀的值原样返回——重复保存、
   重跑回填脚本都不会套两层。
3. **只加密 secret key，且绝不动 `kg.worker.*`**：`kg/batch_worker.py` 用
   SQL `AppSetting.value < cutoff` 做 ISO 时间字符串比较来清理心跳行，把时间戳
   加密成密文会让比较结果随机，心跳行清理直接崩。`is_secret_key` 因此只认
   ``web_search.api_key`` 与 ``*.api_key`` 结尾的键。

解密失败（口令换了 / 密文损坏）一律返回空串并累加 ``unreadable_count()``：
把密文当 key 发出去只会得到厂商 401，而「读成空」至少让 /healthz 上
``secrets_unreadable`` 有数、让设置页显示「未配置」——可诊断。
"""
from __future__ import annotations

import base64
import hashlib
import logging
import threading

from app.config import settings

_log = logging.getLogger(__name__)

#: 密文前缀（带版本号：将来换算法/换 KDF 时按前缀分流，老密文仍能解）。
PREFIX = "enc:v1:"

#: 命中这些后缀/精确键才加密（见模块 docstring 第 3 条）。
_SECRET_KEY_SUFFIX = "api_key"
_SECRET_KEY_EXACT = frozenset({"web_search.api_key"})

#: 已观察到无法解密的密文次数（进程级；`/healthz` 的 secrets_unreadable 数据源）。
_unreadable_lock = threading.Lock()
_unreadable = 0

#: 派生密钥缓存：key_text → Fernet 实例（settings 变了才重建）。
_fernet_lock = threading.Lock()
_fernet_cache: dict[str, object] = {}


def is_secret_key(key: str) -> bool:
    """这个 AppSetting 键的值是不是密钥（要不要加密/解密）。

    ``kg.worker.*`` 等时间戳键**不在**范围内——它们的值要参与 SQL 字符串比较。
    """
    name = str(key or "").strip()
    if not name:
        return False
    if name.startswith("kg.worker."):
        return False
    return name in _SECRET_KEY_EXACT or name.endswith(_SECRET_KEY_SUFFIX)


def is_encrypted(value: str) -> bool:
    """值是否已是本模块产出的密文。"""
    return str(value or "").startswith(PREFIX)


def _secret() -> str:
    """当前生效的口令（每次读 settings，便于测试与热改）。"""
    return str(getattr(settings, "app_secret_key", "") or "")


def _fernet():
    """按当前口令取 Fernet 实例；口令为空返回 ``None``（调用方直通）。"""
    secret = _secret()
    if not secret:
        return None
    with _fernet_lock:
        cached = _fernet_cache.get(secret)
        if cached is not None:
            return cached
    # 延迟导入：没设 APP_SECRET_KEY 的部署不需要加载 cryptography 的初始化开销。
    from cryptography.fernet import Fernet

    derived = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    fernet = Fernet(derived)
    with _fernet_lock:
        # 只留最近一把，避免长期运行积累历史口令的实例。
        _fernet_cache.clear()
        _fernet_cache[secret] = fernet
    return fernet


def _note_unreadable(reason: str) -> None:
    global _unreadable
    with _unreadable_lock:
        _unreadable += 1
    _log.warning("event=secret.unreadable reason=%s", reason)


def unreadable_count() -> int:
    """进程启动以来观察到的「解不开的密文」次数（0 = 一切正常）。"""
    with _unreadable_lock:
        return _unreadable


def reset_unreadable_count() -> None:
    """清零计数（测试 / 运维排查用）。"""
    global _unreadable
    with _unreadable_lock:
        _unreadable = 0


def encrypt_value(value: str) -> str:
    """加密一个值；不设 APP_SECRET_KEY 或值已加密时原样返回（幂等）。"""
    raw = "" if value is None else str(value)
    if not raw or raw.startswith(PREFIX):
        return raw
    fernet = _fernet()
    if fernet is None:
        return raw
    token = fernet.encrypt(raw.encode("utf-8")).decode("ascii")
    return f"{PREFIX}{token}"


def decrypt_value(value: str) -> str:
    """解密一个值；无前缀（老明文）原样返回，解不开返回空串并记数。"""
    raw = "" if value is None else str(value)
    if not raw.startswith(PREFIX):
        return raw
    fernet = _fernet()
    if fernet is None:
        # 口令为空 = 加密功能未启用。此时**不改值**（直通，便于诊断：
        # 设置页能看到这是个 enc: 开头的异常值），但要记一次不可读。
        _note_unreadable("app_secret_key_missing")
        return raw
    body = raw[len(PREFIX):]
    try:
        return fernet.decrypt(body.encode("ascii")).decode("utf-8")
    except Exception as exc:  # noqa: BLE001 —— 口令换过 / 密文损坏都走这里
        _note_unreadable(type(exc).__name__)
        return ""
