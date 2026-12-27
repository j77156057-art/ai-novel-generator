# -*- coding: utf-8 -*-
"""写作包生成/修改：真实助手模型（JSON + 校验/预览失败回灌修复）+ 离线示范模板。

与 ModePack 的 author 同口径：
- 未配置模型（LocalFallback）→ 离线模板，并在记录里明确标注 `local_template`；
- 模型调用层异常（网络/渠道）→ 尝试离线模板兜底并标注 `local_fallback`；
- 模型连续输出不合规/预览不通过 → 保留尝试记录与错误，不把失败伪装成模板成功。
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.llm.provider import LocalFallbackLLMProvider, build_role_provider
from app.writing_packs.demo import LocalComposeError, builtin_packs, compose_local
from app.writing_packs.schema import PROTOCOL_SUMMARY, WritingPack
from app.writing_packs.validation import validate_with_preview

MAX_PROMPT_CHARS = 1200


@dataclass
class AuthoringResult:
    ok: bool
    source: str = "none"
    pack: dict[str, Any] | None = None
    validation: dict[str, Any] | None = None
    preview: dict[str, Any] | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str = ""
    usage: dict[str, int] = field(default_factory=lambda: {
        "calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
    })

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok, "source": self.source, "error": self.error,
            "attempts": self.attempts, "notes": self.notes, "usage": self.usage,
            "validation": self.validation, "preview": self.preview,
        }


_AGENT_SYSTEM = """\
你是「创作工坊」的写作包设计 Agent。你只设计声明式、只读的 WritingPack v1 包；\
不得写数据库、不得改正文/章纲/设定、不得注入提示词、不得执行脚本/联网/写文件。

输出要求：只输出一个合法 JSON 对象（WritingPack），不要 Markdown 代码块、不要解释文字。
协议摘要：
""" + PROTOCOL_SUMMARY + """

硬性规则：
1. 只能使用协议里的字段；surface 只能是 workflow / chapter_view / setting_panel 之一，且只提供对应段。
2. 章节视图列只能引用受控 source；设定面板分组只能引用受控 source / fields / display（见上）。
3. 不要编造不存在的字段、HTML、脚本、公式或额外属性；不要输出 id/name 以外的元数据。
4. 编辑现有包时必须保留其 surface，返回修改后的完整 JSON。
5. 若需求无法用只读写作包安全表达，输出 {"error":"原因"}（不要硬改成越界方案）。
"""


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start:end + 1])
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _clean_id(raw: Any, fallback: str) -> str:
    text = re.sub(r"[^a-z0-9-]+", "-", str(raw or "").strip().lower()).strip("-")
    if re.fullmatch(r"[a-z][a-z0-9-]{1,47}", text):
        return text
    ascii_name = re.sub(r"[^a-z0-9]+", "-", fallback.lower()).strip("-")
    if re.fullmatch(r"[a-z][a-z0-9-]{1,47}", ascii_name):
        return ascii_name
    return "writing-custom"


def _repair_feedback(errors: list[str]) -> str:
    lines = "\n".join(f"- {e}" for e in errors[:12])
    return (
        "上一次输出没有通过校验/预览自检，请只修正这些问题后重新输出完整 JSON（不要解释）：\n"
        + lines
        + "\n可对照的协议：\n" + PROTOCOL_SUMMARY
    )


def _example_block() -> str:
    examples = builtin_packs()
    return json.dumps(examples[:1] + examples[2:], ensure_ascii=False, separators=(",", ":"))


def _local_compose(prompt: str, existing_pack: dict[str, Any] | None, *,
                   fixed_id: str | None, source: str = "local_template",
                   prefix_note: str = "") -> AuthoringResult:
    try:
        pack, notes = compose_local(prompt, existing_pack)
    except LocalComposeError as exc:
        return AuthoringResult(ok=False, source="none", error=str(exc), notes=([prefix_note] if prefix_note else []))
    pack = copy.deepcopy(pack)
    if fixed_id:
        pack["id"] = fixed_id
    checked = validate_with_preview(pack)
    if not checked["ok"]:
        return AuthoringResult(
            ok=False, source="none",
            error="离线示范模板未通过校验/预览自检：" + "；".join(checked["errors"][:5]),
            validation={"ok": False, "errors": checked["errors"], "warnings": checked["warnings"]},
            attempts=[{"attempt": 1, "ok": False, "phase": "local_template", "errors": checked["errors"],
                       "preview_ok": False}],
        )
    all_notes = list(notes)
    if prefix_note:
        all_notes.insert(0, prefix_note)
    return AuthoringResult(
        ok=True, source=source, pack=checked["pack"],
        validation={"ok": True, "errors": [], "warnings": checked["warnings"]},
        preview=checked["preview"],
        attempts=[{"attempt": 1, "ok": True, "phase": "local_template", "errors": [], "preview_ok": True}],
        notes=all_notes,
    )


def _llm_authoring(prompt: str, existing_pack: dict[str, Any] | None, provider: Any,
                   *, max_attempts: int, fixed_id: str | None) -> AuthoringResult:
    editing = existing_pack is not None
    parts: list[str] = []
    if editing:
        parts.append("【现有写作包（完整 JSON）】\n" + json.dumps(existing_pack, ensure_ascii=False, separators=(",", ":")))
        parts.append(
            "【作者的修改要求】\n" + prompt
            + f"\n请输出修改后的完整 WritingPack JSON；id 必须保持为 {fixed_id or existing_pack.get('id')}；"
              f"surface 必须保持为 {existing_pack.get('surface')}。"
        )
    else:
        parts.append("【作者想要的写作包】\n" + prompt + "\n请从零设计一个完整的 WritingPack JSON。")
        parts.append("【结构参考：内置写作包示例（只读清单/视图；可换题材与字段，不要照抄）】\n" + _example_block())
    base_user = "\n\n".join(parts)

    usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    attempts: list[dict[str, Any]] = []
    notes: list[str] = []
    last_errors: list[str] = ["未开始生成"]
    user = base_user
    for attempt_no in range(1, max(1, min(int(max_attempts), 4)) + 1):
        try:
            raw = str(provider.chat(_AGENT_SYSTEM, user) or "")
            usage["calls"] += 1
            last_usage = getattr(provider, "last_usage", None)
            if isinstance(last_usage, dict):
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    try:
                        usage[key] += int(last_usage.get(key) or 0)
                    except (TypeError, ValueError):
                        pass
        except Exception as exc:  # noqa: BLE001
            return AuthoringResult(
                ok=False, source="llm", error=f"模型调用失败：{exc}", attempts=attempts,
                usage=usage, notes=["模型调用异常，未完成写作包生成。"],
            )
        payload = _extract_json_object(raw)
        if payload is None:
            last_errors = ["模型输出不是合法 JSON 对象（只允许单个 JSON，不能带解释或 Markdown）"]
            attempts.append({"attempt": attempt_no, "ok": False, "phase": "parse",
                             "errors": last_errors, "preview_ok": None})
            if attempt_no < max_attempts:
                user = base_user + "\n\n" + _repair_feedback(last_errors)
            continue
        if payload.get("error") and not payload.get("surface"):
            msg = f"模型表示无法按协议完成：{str(payload.get('error'))[:200]}"
            attempts.append({"attempt": attempt_no, "ok": False, "phase": "declined",
                             "errors": [msg], "preview_ok": None})
            return AuthoringResult(ok=False, source="llm", error=msg, attempts=attempts,
                                   usage=usage, validation={"ok": False, "errors": [msg], "warnings": []})
        if editing:
            if payload.get("surface") != existing_pack.get("surface"):
                payload["surface"] = existing_pack.get("surface")
            payload["id"] = fixed_id or existing_pack.get("id")
        else:
            payload["id"] = fixed_id or _clean_id(payload.get("id"), str(payload.get("name") or "writing-custom"))
        checked = validate_with_preview(payload)
        if not checked["ok"]:
            last_errors = list(checked["errors"][:20]) or ["校验/预览自检未通过"]
            attempts.append({"attempt": attempt_no, "ok": False, "phase": "validate",
                             "errors": last_errors, "preview_ok": False})
            if attempt_no < max_attempts:
                user = base_user + "\n\n" + _repair_feedback(last_errors)
            continue
        attempts.append({"attempt": attempt_no, "ok": True, "phase": "complete",
                         "errors": [], "preview_ok": True})
        if attempt_no > 1:
            notes.append(f"Agent 第 {attempt_no} 次尝试通过校验与预览自检（前 {attempt_no - 1} 次失败后自动修复）。")
        notes.append("由助手模型生成 WritingPack；仅只读展示/清单，不写数据库、不改提示词。")
        return AuthoringResult(
            ok=True, source="llm", pack=checked["pack"],
            validation={"ok": True, "errors": [], "warnings": checked["warnings"]},
            preview=checked["preview"], attempts=attempts, notes=notes, usage=usage,
        )

    return AuthoringResult(
        ok=False, source="llm", attempts=attempts, usage=usage, notes=notes,
        validation={"ok": False, "errors": last_errors, "warnings": []},
        error="模型连续输出了不合规/预览不通过的写作包，已保留具体错误供查看：" + "；".join(last_errors[:5]),
    )


def author_writing_pack(prompt: str, *, existing_pack: dict[str, Any] | None = None,
                        provider: Any = None, max_attempts: int = 3,
                        pack_id: str | None = None) -> AuthoringResult:
    """生成/修改写作包（不落盘）；调用方负责唯一 id、revision、启用项目。"""
    text = str(prompt or "").strip()
    if len(text) < 2:
        return AuthoringResult(ok=False, source="none", error="请把想要的写作包写得更具体一些（至少 2 个字）。")
    if len(text) > MAX_PROMPT_CHARS:
        return AuthoringResult(ok=False, source="none", error=f"需求描述过长（最多 {MAX_PROMPT_CHARS} 字），请简短说明。")
    fixed_id = pack_id
    if existing_pack is not None and not fixed_id:
        fixed_id = str(existing_pack.get("id") or "").strip() or None
    if provider is None:
        try:
            provider = build_role_provider("assistant")
        except Exception as exc:  # noqa: BLE001
            return _local_compose(
                text, existing_pack, fixed_id=fixed_id, source="local_fallback",
                prefix_note=f"构造助手模型失败（{exc}），已回退离线示范模板。",
            )
    if isinstance(provider, LocalFallbackLLMProvider):
        return _local_compose(text, existing_pack, fixed_id=fixed_id, source="local_template")
    result = _llm_authoring(text, existing_pack, provider, max_attempts=max_attempts, fixed_id=fixed_id)
    if result.ok:
        return result
    if result.source == "llm" and str(result.error or "").startswith("模型调用失败"):
        fallback = _local_compose(
            text, existing_pack, fixed_id=fixed_id, source="local_fallback",
            prefix_note=f"真实模型不可用（{result.error}），已回退离线示范模板。",
        )
        if fallback.ok:
            fallback.attempts = list(result.attempts) + list(fallback.attempts)
            fallback.usage = dict(result.usage)
            return fallback
    return result


__all__ = ["AuthoringResult", "author_writing_pack", "MAX_PROMPT_CHARS", "WritingPack"]
