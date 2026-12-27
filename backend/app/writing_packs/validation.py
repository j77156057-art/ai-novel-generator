# -*- coding: utf-8 -*-
"""WritingPack v1 校验：Pydantic 结构校验 + 语义约束 + 中性样例自动预览自检。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from app.writing_packs.runtime import dry_run_errors, render_pack, sample_context
from app.writing_packs.schema import SCHEMA_VERSION, WritingPack


@dataclass
class ValidationResult:
    pack: WritingPack | None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and self.pack is not None

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "errors": list(self.errors), "warnings": list(self.warnings)}


def _format_pydantic_error(exc: ValidationError) -> list[str]:
    out: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()) if part not in ("workflow", "chapter_view", "setting_panel"))
        msg = str(err.get("msg") or "格式不合法")
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        if "extra_forbidden" in str(err.get("type") or ""):
            msg = f"不支持的字段（协议外属性一律拒绝）：{msg}"
        out.append(f"{loc}：{msg}" if loc else msg)
    return out


def validate_pack_dict(raw: Any) -> ValidationResult:
    if not isinstance(raw, dict):
        return ValidationResult(None, ["写作包必须是 JSON 对象"])
    version = raw.get("schema_version")
    if not version:
        return ValidationResult(None, [f"缺少 schema_version（当前仅支持 {SCHEMA_VERSION}）"])
    if version != SCHEMA_VERSION:
        return ValidationResult(None, [f"不支持的 schema_version：{version!r}（当前仅支持 {SCHEMA_VERSION}）"])
    try:
        pack = WritingPack.model_validate(raw)
    except ValidationError as exc:
        errors = _format_pydantic_error(exc)
        # 顶层必填项缺失时用中文点名，便于生成修复回灌。
        text = " ".join(errors)
        for key, label in (("surface", "surface（workflow/chapter_view/setting_panel）"),
                           ("id", "id"), ("name", "name"), ("description", "description"),
                           ("glyph", "glyph"), ("accent", "accent")):
            if key in raw or key in text:
                continue
            errors.append(f"缺少必填字段 {label}")
        return ValidationResult(None, errors or ["写作包结构校验失败"])
    warnings: list[str] = []
    if pack.surface == "chapter_view" and pack.chapter_view is not None:
        sources = {c.source for c in pack.chapter_view.columns}
        if not ({"chapter_no", "chapter_title"} & sources):
            warnings.append("章节视图没有包含章号/章名列，读者可能难以定位章节")
    if pack.surface == "workflow" and pack.workflow is not None and len(pack.workflow.steps) == 1:
        warnings.append("工作流只有 1 个步骤，检查清单可能不够覆盖完整流程")
    return ValidationResult(pack, [], warnings)


def validate_with_preview(raw: Any) -> dict[str, Any]:
    """完整校验 + 样例自动预览；返回可直接存记录/API 的结果。"""
    res = validate_pack_dict(raw)
    if not res.ok or res.pack is None:
        return {
            "ok": False, "errors": list(res.errors), "warnings": list(res.warnings),
            "preview": None, "pack": None,
        }
    pack_dict = res.pack.model_dump()
    preview_errors, preview = dry_run_errors(pack_dict)
    return {
        "ok": not preview_errors,
        "errors": list(res.errors) + list(preview_errors),
        "warnings": list(res.warnings),
        "preview": preview,
        "pack": pack_dict,
    }


def preview_pack(pack: Any) -> dict[str, Any]:
    """对已校验/记录中的包做样例预览（不做结构校验）。"""
    if hasattr(pack, "model_dump"):
        pack = pack.model_dump()
    errors, preview = dry_run_errors(pack)
    return {"ok": not errors, "errors": errors, "preview": preview}


def preview_for_pack_dict(raw: Any) -> dict[str, Any]:
    res = validate_pack_dict(raw)
    if not res.ok or res.pack is None:
        return {"ok": False, "errors": list(res.errors), "warnings": list(res.warnings), "preview": None}
    return {
        "ok": not (dry_run_errors(res.pack.model_dump())[0]),
        "errors": [],
        "warnings": list(res.warnings),
        "preview": render_pack(res.pack.model_dump(), sample_context(), revision="preview"),
    }


__all__ = [
    "ValidationResult", "validate_pack_dict", "validate_with_preview", "preview_pack",
    "preview_for_pack_dict",
]
