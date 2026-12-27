# -*- coding: utf-8 -*-
"""ModePack 版本迁移：旧规则包 → 当前 schema（只做内存迁移，不改历史存档文件）。

迁移纪律：
- 每次输入都深拷贝，绝不就地改调用方字典；
- 只接受明确登记的旧版本（当前：mode-pack.v1 → mode-pack.v2）；未知/更高版本明确报错；
- 迁移是确定性的、只补新版本引入的默认字段，不猜测玩法、不改数值与规则。
"""
from __future__ import annotations

import copy
from typing import Any, Callable

from app.mode_packs.schema import SCHEMA_VERSION

#: v1 没有权限声明字段；迁移时默认拒绝所有扩展能力（最小权限）。
_V2_SAFE_PERMISSIONS: dict[str, bool] = {
    "custom_panels": False,
    "rule_hooks": False,
    "scripts": False,
    "network": False,
    "filesystem": False,
}


class MigrationError(ValueError):
    """模式包版本缺失、未知或高于当前运行时。"""


def _v1_to_v2(raw: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(raw)
    out["schema_version"] = "mode-pack.v2"
    if "permissions" not in out:
        out["permissions"] = dict(_V2_SAFE_PERMISSIONS)
    # v1 没有 panels / hooks；不补空数组也可以（v2 默认空），保持导出的包更干净。
    return out


#: 起始版本 → 迁移函数。每一步必须把 schema_version 设置为下一个版本。
_MIGRATIONS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "mode-pack.v1": _v1_to_v2,
}


def migrate_pack_payload(raw: Any) -> dict[str, Any]:
    """返回当前 schema 的深拷贝；无法迁移时抛 MigrationError。"""
    if not isinstance(raw, dict):
        raise MigrationError("模式包必须是一个 JSON 对象")
    data = copy.deepcopy(raw)
    version = data.get("schema_version")
    if version is None:
        raise MigrationError(
            f"模式包缺少 schema_version（当前为 {SCHEMA_VERSION}；支持从 mode-pack.v1 迁移）"
        )
    if not isinstance(version, str):
        raise MigrationError("模式包 schema_version 必须是字符串")
    seen: set[str] = set()
    while version != SCHEMA_VERSION:
        if version in seen:
            raise MigrationError(f"模式包版本迁移出现环：{version}")
        if len(seen) > 8:
            raise MigrationError("模式包版本迁移步骤过多")
        step = _MIGRATIONS.get(version)
        if step is None:
            raise MigrationError(
                f"不支持的模式包版本 {version!r}（当前 {SCHEMA_VERSION}；"
                "仅支持从 mode-pack.v1 迁移）"
            )
        seen.add(version)
        data = step(data)
        version = data.get("schema_version")
    return data


def supported_source_versions() -> list[str]:
    return ["mode-pack.v1", SCHEMA_VERSION]


__all__ = ["MigrationError", "migrate_pack_payload", "supported_source_versions"]
