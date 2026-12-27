# -*- coding: utf-8 -*-
"""模式工坊的「包作者 Agent」：自然语言 → ModePack。

两条路径：
1. 配置了真实模型：调用 assistant/provider 的 chat，把协议 + 示范包（或现有包）
   给模型；输出经 Pydantic + 语义校验 + 自动模拟；失败时把具体错误回灌给模型
   让其修复，最多 `max_attempts` 次。
2. 离线（本项目默认无 key）：确定性模板编译器兜底，支持修仙宗门示范、
   以及「增加魔道值」这类内置关键词扩展示例；不假装是真实模型生成。

两种路径输出同一种 `AuthoringResult`，生成结果都进入同一套校验/模拟/启用门禁。
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.llm.provider import LocalFallbackLLMProvider, build_role_provider
from app.mode_packs.demo import DEMO_PACK_ID, build_xiuxian_pack
from app.mode_packs.schema import PACK_ID_PATTERN, PROTOCOL_SUMMARY
from app.mode_packs.simulate import simulate_pack
from app.mode_packs.validation import validate_pack_dict

_CULTIVATION_RE = re.compile(
    r"修仙|修真|宗门|灵根|渡劫|炼丹|飞升|仙侠|修炼|修士|仙门|境界|闭关|丹药|灵气|寿元"
)
_DEMON_RE = re.compile(r"魔道|魔功|入魔|魔气|正邪|心魔值|魔修")
_EDIT_RE = re.compile(r"增加|添加|加入|新增|加上|扩展|补充|改|调整|提高|降低|减少|去掉|删除|移除")


@dataclass
class AuthoringResult:
    ok: bool
    source: str
    pack: dict[str, Any] | None = None
    validation: dict[str, Any] = field(default_factory=lambda: {
        "ok": False, "errors": [], "warnings": [],
    })
    simulation: dict[str, Any] | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str = ""
    usage: dict[str, int] = field(default_factory=lambda: {
        "calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
    })

    def public_meta(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "attempts": self.attempts,
            "notes": self.notes,
            "usage": self.usage,
        }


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


def _clean_pack_id(raw: Any, fallback_name: str, *, fixed: str | None = None) -> str:
    if fixed:
        return fixed
    text = str(raw or "").strip().lower()
    text = re.sub(r"[^a-z0-9-]+", "-", text).strip("-")
    if re.fullmatch(PACK_ID_PATTERN, text or ""):
        return text
    ascii_name = re.sub(r"[^a-z0-9]+", "-", fallback_name.lower()).strip("-")
    if ascii_name:
        candidate = "mode-" + ascii_name[:36]
        if re.fullmatch(PACK_ID_PATTERN, candidate):
            return candidate
    return "mode-custom"


def _apply_demon_extension(pack: dict[str, Any]) -> list[str]:
    """确定性的「增加魔道值」示范扩展；返回实际改动列表（空 = 无法离线处理）。"""
    changes: list[str] = []
    attrs = pack.get("attributes") or []
    ids = {str(a.get("id")) for a in attrs if isinstance(a, dict)}
    derived = pack.get("derived") or []
    derived_ids = {str(d.get("id")) for d in derived if isinstance(d, dict)}
    if "demonic_aura" not in ids and "demonic_aura" not in derived_ids:
        group_ids = {str(g.get("id")) for g in pack.get("groups") or [] if isinstance(g, dict)}
        if "risk" not in group_ids:
            return changes
        attrs.append({
            "id": "demonic_aura", "label": "魔道值", "group": "risk",
            "initial": 0, "min": 0, "max": 100, "display": "bar", "unit": "",
            "description": "参悟魔功、以杀止杀累积的魔性；过高会动摇心境并堕入魔道。",
        })
        changes.append("新增属性「魔道值」（风险组）")
    # 心境稳定公式：加入魔道值折扣（只改 demo 已知派生）。
    for item in derived:
        if isinstance(item, dict) and item.get("id") == "mind_stability":
            formula = str(item.get("formula") or "")
            if "demonic_aura" not in formula and "karma * 0.08" in formula:
                item["formula"] = formula.replace(
                    "karma * 0.08", "karma * 0.08 - demonic_aura * 0.12", 1
                )
                changes.append("心境稳定公式扣除 0.12 × 魔道值")
    # 历练伏杀与冲关失败会沾魔性。
    actions = pack.get("actions") or []
    for action in actions:
        if not isinstance(action, dict):
            continue
        if action.get("id") == "explore":
            for outcome in action.get("outcomes") or []:
                if isinstance(outcome, dict) and outcome.get("id") == "wound":
                    effects = outcome.setdefault("effects", [])
                    if not any(e.get("target") == "demonic_aura" for e in effects if isinstance(e, dict)):
                        effects.append({"target": "demonic_aura", "add": "4"})
                        changes.append("历练伏杀结果附带 +4 魔道值")
        if action.get("id") == "breakthrough":
            for outcome in action.get("outcomes") or []:
                if isinstance(outcome, dict) and outcome.get("id") == "fail":
                    effects = outcome.setdefault("effects", [])
                    if not any(e.get("target") == "demonic_aura" for e in effects if isinstance(e, dict)):
                        effects.append({"target": "demonic_aura", "add": "3"})
                        changes.append("冲关受创附带 +3 魔道值")
    # 写作投影加入魔道值。
    projection = pack.get("writer_projection")
    if isinstance(projection, dict):
        focus = projection.setdefault("focus", [])
        if isinstance(focus, list) and "demonic_aura" not in focus and len(focus) < 12:
            focus.append("demonic_aura")
            changes.append("写作投影加入魔道值")
    endings = pack.get("endings") or []
    if isinstance(endings, list) and not any(
        isinstance(e, dict) and e.get("id") == "demonic_fall" for e in endings
    ):
        endings.insert(0, {
            "id": "demonic_fall", "title": "堕入魔道", "tone": "bad",
            "when": "demonic_aura >= 80",
            "summary": "魔性侵骨，昔日同门只能持剑相向；你终于在血与火里成了另一种传说。",
        })
        changes.append("新增结局「堕入魔道」（魔道值 ≥ 80）")
    # v2：自定义面板（权限声明 + 只读指标绑定）。
    permissions = pack.get("permissions")
    if not isinstance(permissions, dict):
        permissions = {}
        pack["permissions"] = permissions
    for key, value in (("custom_panels", False), ("rule_hooks", False),
                       ("scripts", False), ("network", False), ("filesystem", False)):
        permissions.setdefault(key, value)
    panels = pack.get("panels")
    if not isinstance(panels, list):
        panels = []
        pack["panels"] = panels
    if not any(
        isinstance(panel, dict) and "demonic_aura" in (panel.get("metrics") or [])
        for panel in panels
    ):
        body_panel = next(
            (panel for panel in panels if isinstance(panel, dict)
             and panel.get("id") == "body_mind"),
            None,
        )
        if body_panel is not None and len(body_panel.get("metrics") or []) < 8:
            body_panel.setdefault("metrics", []).append("demonic_aura")
            permissions["custom_panels"] = True
            changes.append("自定义面板「身心状态」加入魔道值")
        elif len(panels) < 4:
            panels.append({
                "id": "demon_state",
                "title": "魔道状态",
                "subtitle": "魔气侵染与道心",
                "style": "bars",
                "metrics": ["demonic_aura", "inner_demon", "mind_stability"],
                "footnote": "魔道值越高，心境稳定越差；过高会堕入魔道。",
            })
            permissions["custom_panels"] = True
            changes.append("新增自定义面板「魔道状态」（魔道值 / 心魔 / 心境稳定）")
    # v2：局部规则钩子（受限 DSL + 效果，不是任意脚本）。
    hooks = pack.get("hooks")
    if not isinstance(hooks, list):
        hooks = []
        pack["hooks"] = hooks
    if not any(isinstance(h, dict) and h.get("id") == "demonic_erosion" for h in hooks):
        hooks.append({
            "id": "demonic_erosion",
            "label": "魔性侵蚀",
            "on": "after_action",
            "when": "demonic_aura >= 30",
            "effects": [{"target": "inner_demon", "add": "2"}],
            "message": "魔气在经脉里翻涌，侵蚀道心（心魔 +2）。",
        })
        permissions["rule_hooks"] = True
        changes.append("新增规则钩子「魔性侵蚀」：每次行动后若魔道值 ≥ 30，心魔 +2（local rule hook，非任意脚本）")
    if changes:
        pack["description"] = str(pack.get("description") or "").rstrip("。") + "（已加入魔道值扩展）"
    return changes


def _local_compose(prompt: str, existing_pack: dict[str, Any] | None) -> AuthoringResult:
    notes: list[str] = []
    if existing_pack is not None:
        if not _DEMON_RE.search(prompt):
            return AuthoringResult(
                ok=False, source="local_template",
                error="当前未配置可用模型，离线示范只支持为内置修仙模式增加「魔道值」扩展；"
                      "更自由的自然语言修改请在模型设置里配置助手模型后重试。",
                notes=["离线模式未调用模型，未生成任何变化。"],
            )
        candidate = copy.deepcopy(existing_pack)
        changes = _apply_demon_extension(candidate)
        if not changes:
            return AuthoringResult(
                ok=False, source="local_template",
                error="当前模式包不是内置修仙模板，或已经包含魔道扩展；"
                      "离线示范无法继续修改，请配置助手模型后重试。",
                notes=["离线模式未调用模型，未生成任何变化。"],
            )
        notes.extend(changes)
        notes.append("离线模板生成（未调用真实模型）：确定性扩展示例，不是开放式自然语言理解。")
        raw = candidate
    else:
        if not _CULTIVATION_RE.search(prompt):
            return AuthoringResult(
                ok=False, source="local_template",
                error="当前未配置可用模型，离线示范仅支持「修仙 / 宗门模拟器」；"
                      "其他题材的自然语言生成请在模型设置里配置助手模型后重试。",
                notes=["离线模式未调用模型，未生成任何模式包。"],
            )
        raw = build_xiuxian_pack()
        if _DEMON_RE.search(prompt):
            changes = _apply_demon_extension(raw)
            if changes:
                notes.extend(changes)
                raw["name"] = "魔道修仙宗门模拟器"
        notes.append("离线模板生成（未调用真实模型）：基于内置修仙 ModePack 示范模板；任意自然语言定制请配置助手模型。")
    validation = validate_pack_dict(raw)
    if not validation.ok or validation.pack is None:
        return AuthoringResult(
            ok=False, source="local_template", validation={
                "ok": False, "errors": validation.errors, "warnings": validation.warnings,
            },
            error="离线模板未通过校验：" + "；".join(validation.errors[:5]), notes=notes,
        )
    sim = simulate_pack(validation.pack, runs=12)
    attempts = [{
        "attempt": 1, "ok": True, "phase": "local_template",
        "errors": [], "simulation_ok": bool(sim.get("ok")),
    }]
    return AuthoringResult(
        ok=bool(sim.get("ok")),
        source="local_template",
        pack=validation.pack.model_dump(),
        validation={"ok": True, "errors": [], "warnings": validation.warnings},
        simulation=sim,
        attempts=attempts,
        notes=notes,
        error="" if sim.get("ok") else "离线模板自动模拟未通过",
    )


def _system_prompt(editing: bool) -> str:
    return (
        "你是一个「文游模式包设计 Agent」。玩家用自然语言提出一个可玩的数值模拟玩法，"
        "你必须输出一个完整、可执行、可自动模拟的 ModePack v2 JSON 规则包。\n"
        "只输出一个 JSON 对象；不要 Markdown 代码块，不要解释文字。\n"
        "设计原则：\n"
        "1. 数值真值全部由规则包和确定性引擎负责，写作模型只叙事，所以规则必须闭合、可计算。\n"
        "2. 20–30 个基础属性 + 4–8 个派生属性，按 3–6 个组组织；属性要有真实用途，不能是摆设。\n"
        "3. 6–12 个动作：至少 1 个零条件动作保证永不卡死；每个动作有效果；概率/分支用 outcomes 的 weight 表达式。\n"
        "4. 3–8 个结局：按顺序判断，至少有一个条件型结局和兜底；动作费用与恢复要形成取舍。\n"
        "5. 写清楚 writer_projection.focus 与 instruction，只投影少量关键状态。\n"
        "6. 填 autoplay.priority（可选但推荐）：设计者预期的行动优先顺序，让自动玩家能走通主线；"
        "例如优先高价值动作、再补资源、再休整。\n"
        "7. 公式只能用协议允许的变量：基础属性、派生属性（声明在前的）、turn、turns_left；"
        "可用函数 min/max/abs/round/floor/ceil/clamp/if。不要用字符串、列表、随机函数或 Python 关键字语法。\n"
        "8. 每次输出必须完整（编辑时也输出完整新包，不是 diff），且不得出现协议外字段。\n"
        "9. v2 可选扩展：如确有必要，可声明 permissions + panels（自定义展示面板，只绑定属性 id）或 permissions + hooks（after_action 局部规则钩子，只做 DSL 条件 + 受限效果）；"
        "不使用时不要写这些字段（默认全关闭）。绝不允许 scripts/network/filesystem 为 true；不要试图输出脚本、HTML、网络或文件路径。"
        "现有包改版时保留其已有的 permissions/panels/hooks（除非玩家明确要求修改）。\n\n"
        + PROTOCOL_SUMMARY
    )


def _example_block() -> str:
    # 用压缩 JSON 控制提示词体积；示范只作为结构/写法参考，不要求照抄题材。
    return json.dumps(build_xiuxian_pack(), ensure_ascii=False, separators=(",", ":"))


def _repair_feedback(errors: list[str]) -> str:
    lines = ["【上一次输出未通过校验/模拟，请修正后重新输出完整 JSON 对象】"]
    lines.extend(f"- {item}" for item in errors[:14])
    if len(errors) > 14:
        lines.append(f"- …另有 {len(errors) - 14} 条")
    lines.append("不要只输出解释或 diff；保持输出为单个 JSON 对象。")
    return "\n".join(lines)


def _llm_authoring(prompt: str, existing_pack: dict[str, Any] | None, provider: Any,
                   *, max_attempts: int, simulate_runs: int,
                   fixed_id: str | None) -> AuthoringResult:
    editing = existing_pack is not None
    system = _system_prompt(editing)
    base_user_parts: list[str] = []
    if editing:
        base_user_parts.append(
            "【现有模式包（完整 JSON）】\n"
            + json.dumps(existing_pack, ensure_ascii=False, separators=(",", ":"))
        )
        base_user_parts.append(
            "【玩家的修改要求】\n" + prompt
            + f"\n请输出修改后的完整 ModePack JSON；id 必须保持为 {fixed_id or existing_pack.get('id')}。"
        )
    else:
        base_user_parts.append(
            "【玩家想要的玩法】\n" + prompt
            + "\n请从零设计一个完整可玩的 ModePack JSON。"
        )
        base_user_parts.append(
            "【结构参考：内置修仙示范包（可改题材/属性/动作，不要照抄成相同玩法）】\n"
            + _example_block()
        )
    base_user = "\n\n".join(base_user_parts)

    usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    attempts: list[dict[str, Any]] = []
    notes: list[str] = []
    last_errors: list[str] = []
    user = base_user
    for attempt_no in range(1, max(1, int(max_attempts)) + 1):
        try:
            raw = str(provider.chat(system, user) or "")
            usage["calls"] += 1
            last_usage = getattr(provider, "last_usage", None)
            if isinstance(last_usage, dict):
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    try:
                        usage[key] += int(last_usage.get(key) or 0)
                    except (TypeError, ValueError):
                        pass
        except Exception as exc:  # noqa: BLE001 —— 渠道/网络错误交给上层决定是否兜底
            return AuthoringResult(
                ok=False, source="llm", error=f"模型调用失败：{exc}",
                attempts=attempts, usage=usage, notes=["模型调用异常，未完成生成。"],
            )
        payload = _extract_json_object(raw)
        if payload is None:
            last_errors = ["模型输出不是合法 JSON 对象（只允许单个 JSON，不能带解释或 Markdown）"]
            attempts.append({
                "attempt": attempt_no, "ok": False, "phase": "parse",
                "errors": last_errors, "simulation_ok": None,
            })
            if attempt_no < max_attempts:
                user = base_user + "\n\n" + _repair_feedback(last_errors)
            continue

        if editing:
            payload["id"] = fixed_id or existing_pack.get("id")
        else:
            payload["id"] = _clean_pack_id(
                payload.get("id"), str(payload.get("name") or "mode-custom"),
                fixed=fixed_id,
            )
        validation = validate_pack_dict(payload)
        if not validation.ok or validation.pack is None:
            last_errors = list(validation.errors[:20])
            attempts.append({
                "attempt": attempt_no, "ok": False, "phase": "validate",
                "errors": last_errors, "simulation_ok": None,
            })
            if attempt_no < max_attempts:
                user = base_user + "\n\n" + _repair_feedback(last_errors)
            continue

        sim = simulate_pack(validation.pack, runs=simulate_runs)
        if not sim.get("ok"):
            sim_errors = [str(a.get("message") or a) for a in (sim.get("anomalies") or [])[:10]]
            for check in sim.get("checks") or []:
                if not check.get("ok"):
                    sim_errors.append(f"{check.get('label')}: {check.get('detail')}")
            last_errors = sim_errors or ["自动模拟未通过"]
            attempts.append({
                "attempt": attempt_no, "ok": False, "phase": "simulate",
                "errors": last_errors, "simulation_ok": False,
            })
            notes.append(
                f"第 {attempt_no} 次输出通过 schema，但自动模拟发现 {len(last_errors)} 个问题；"
                "已把异常回灌给 Agent 继续修复。"
            )
            if attempt_no < max_attempts:
                user = base_user + "\n\n" + _repair_feedback(last_errors)
            continue

        attempts.append({
            "attempt": attempt_no, "ok": True, "phase": "complete",
            "errors": [], "simulation_ok": True,
        })
        repaired = attempt_no > 1
        if repaired:
            notes.append(f"Agent 第 {attempt_no} 次尝试通过校验与自动模拟（前 {attempt_no - 1} 次失败后自动修复）。")
        return AuthoringResult(
            ok=True, source="llm", pack=validation.pack.model_dump(),
            validation={"ok": True, "errors": [], "warnings": validation.warnings},
            simulation=sim, attempts=attempts, notes=notes, usage=usage, error="",
        )

    return AuthoringResult(
        ok=False, source="llm", attempts=attempts, usage=usage, notes=notes,
        validation={"ok": False, "errors": last_errors, "warnings": []},
        error="模型连续输出了不合规/不可运行的模式包，已保留具体错误供查看："
              + "；".join(last_errors[:5]),
    )


def author_mode_pack(prompt: str, *, existing_pack: dict[str, Any] | None = None,
                     provider: Any = None, max_attempts: int = 3,
                     simulate_runs: int = 12, mode_pack_id: str | None = None) -> AuthoringResult:
    """生成/修改模式包（不落盘）。调用方负责处理后端的唯一 id 与存储。"""
    text = str(prompt or "").strip()
    if len(text) < 2:
        return AuthoringResult(ok=False, source="none", error="请把想要的玩法写得更具体一些（至少 2 个字）。")
    if len(text) > 1600:
        return AuthoringResult(ok=False, source="none", error="需求描述过长（最多 1600 字），请简短说明核心玩法。")

    fixed_id: str | None = None
    if existing_pack is not None:
        fixed_id = str(existing_pack.get("id") or "").strip() or None
        if mode_pack_id:
            fixed_id = mode_pack_id
    elif mode_pack_id:
        fixed_id = mode_pack_id

    used_provider = provider
    if used_provider is None:
        try:
            used_provider = build_role_provider("assistant")
        except Exception as exc:  # noqa: BLE001
            result = _local_compose(text, existing_pack)
            result.notes.insert(0, f"构造助手模型失败（{exc}），已回退离线示范模板。")
            result.source = "local_fallback"
            return result

    if isinstance(used_provider, LocalFallbackLLMProvider):
        return _local_compose(text, existing_pack)

    result = _llm_authoring(
        text, existing_pack, used_provider,
        max_attempts=max(1, min(int(max_attempts), 4)),
        simulate_runs=max(4, min(int(simulate_runs), 60)),
        fixed_id=fixed_id,
    )
    if result.ok:
        return result
    # 仅「调用层异常」时回退离线模板；模型输出连续不合规不算不可用，
    # 不能把模型输出的错误悄悄伪装成模板成功，保留原始失败与尝试记录供查看。
    if result.source == "llm" and str(result.error or "").startswith("模型调用失败"):
        fallback = _local_compose(text, existing_pack)
        if fallback.ok:
            fallback.notes.insert(0, f"真实模型不可用（{result.error}），已回退离线示范模板。")
            fallback.source = "local_fallback"
            return fallback
    return result


__all__ = ["AuthoringResult", "author_mode_pack"]
