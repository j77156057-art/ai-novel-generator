# -*- coding: utf-8 -*-
"""可生成的数值模拟模式包（ModePack v2）：协议 / 迁移 / 校验 / 运行时 / 扩展 / 自动模拟 / 工坊。"""
from __future__ import annotations

from app.mode_packs.demo import DEMO_PACK_ID, build_xiuxian_pack, demo_mode_pack
from app.mode_packs.engine import (
    ModeRuntimeError, available_actions, build_writer_projection,
    compute_context, initial_state, render_snapshot, resolve_action,
)
from app.mode_packs.expressions import FormulaError, evaluate_formula
from app.mode_packs.migrations import MigrationError, migrate_pack_payload
from app.mode_packs.schema import (
    HookDef, ModePack, ModePackPermissions, PanelDef, PROTOCOL_SUMMARY, SCHEMA_VERSION,
)
from app.mode_packs.simulate import simulate_pack
from app.mode_packs.validation import ValidationResult, validate_pack_dict

__all__ = [
    "DEMO_PACK_ID", "build_xiuxian_pack", "demo_mode_pack", "ModeRuntimeError",
    "available_actions", "build_writer_projection", "compute_context",
    "initial_state", "render_snapshot", "resolve_action", "FormulaError",
    "evaluate_formula", "ModePack", "PROTOCOL_SUMMARY", "SCHEMA_VERSION",
    "ModePackPermissions", "PanelDef", "HookDef", "MigrationError", "migrate_pack_payload",
    "simulate_pack", "ValidationResult", "validate_pack_dict",
]
