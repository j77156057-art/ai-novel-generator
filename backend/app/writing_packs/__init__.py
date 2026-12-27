# -*- coding: utf-8 -*-
"""创作工坊（写作包）：把「包 + 工坊」推广到写作工作流 / 章节视图 / 设定面板。"""
from __future__ import annotations

from app.writing_packs.demo import BUILTIN_PACK_IDS, builtin_packs
from app.writing_packs.schema import PROTOCOL_SUMMARY, SCHEMA_VERSION, SURFACES, WritingPack
from app.writing_packs.store import WritingPackStore
from app.writing_packs.validation import validate_pack_dict, validate_with_preview

__all__ = [
    "BUILTIN_PACK_IDS", "builtin_packs", "PROTOCOL_SUMMARY", "SCHEMA_VERSION",
    "SURFACES", "WritingPack", "WritingPackStore", "validate_pack_dict",
    "validate_with_preview",
]
