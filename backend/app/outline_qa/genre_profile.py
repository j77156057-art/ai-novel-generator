# -*- coding: utf-8 -*-
"""按题材调整章纲 QA 的判定口径。

四个模块共用一份 profile；解析顺序：

1. `project.plot_bible["qa_profile"]`（项目级覆盖，优先级最高）；
2. 内置题材族 profile（言情 / 悬疑；其余回落到默认）；
3. `DEFAULT_PROFILE`。

题材族来自 `wizard_story.family_of_genre`，与流派包用的是同一套分类。
"""
from __future__ import annotations

from typing import Any

from app.wizard_story import family_of_genre

STATE_KEYS = ("relationship", "knowledge", "goal", "power")

DEFAULT_PROFILE: dict[str, Any] = {
    "name": "default",
    "min_state_types": 2,
    "state_weights": {
        "relationship": 1.0, "knowledge": 1.0, "goal": 1.0, "power": 1.0,
    },
    "new_info_weight": 1.0,
    "similarity_threshold": 0.30,
    "reader_persona": "追更网文读者，最烦原地解释、重复桥段和没有新事件的章节",
    "promise_types": ["主线悬念", "人物身世", "关系转折"],
    "score_focus": "新信息、决定与关系/状态变化",
}

BUILTIN_PROFILES: dict[str, dict[str, Any]] = {
    "romance": {
        "name": "言情",
        "min_state_types": 1,
        "state_weights": {
            "relationship": 2.0, "knowledge": 1.0,
            "goal": 1.0, "power": 0.0,
        },
        "new_info_weight": 0.5,
        "similarity_threshold": 0.35,
        "reader_persona": (
            "追更言情读者，最烦拖沓误会、重复吃醋、反复确认心意；"
            "但接受慢热，只要每一章关系有实质变化"
        ),
        "promise_types": ["感情确认", "误会", "身世", "承诺"],
        "score_focus": "关系变化与情感推进（情绪章只要改变关系就算有效）",
    },
    "mystery": {
        "name": "悬疑",
        "min_state_types": 1,
        "state_weights": {
            "relationship": 1.0, "knowledge": 2.0,
            "goal": 1.0, "power": 0.0,
        },
        "new_info_weight": 1.5,
        "similarity_threshold": 0.30,
        "reader_persona": (
            "追更悬疑读者，最烦提前说破真相、重复确认已知线索、"
            "主角靠巧合推进；允许一章只推理，但必须给出新线索或排除旧可能"
        ),
        "promise_types": ["真凶", "动机", "失踪真相", "规则"],
        "score_focus": "线索增量与推理推进（确认已知线索不算新信息）",
    },
}


def _clamp(value: Any, low: float, high: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def normalize_profile(raw: dict[str, Any] | None) -> dict[str, Any]:
    """校验并补全一份 profile；非法值回落到默认。"""
    profile = {
        **DEFAULT_PROFILE,
        "state_weights": dict(DEFAULT_PROFILE["state_weights"]),
        "promise_types": list(DEFAULT_PROFILE["promise_types"]),
    }
    if not isinstance(raw, dict):
        return profile
    if raw.get("name"):
        profile["name"] = str(raw["name"])
    profile["min_state_types"] = int(_clamp(
        raw.get("min_state_types", profile["min_state_types"]), 1, 4,
        profile["min_state_types"]))
    profile["new_info_weight"] = _clamp(
        raw.get("new_info_weight", profile["new_info_weight"]), 0.0, 3.0,
        profile["new_info_weight"])
    profile["similarity_threshold"] = _clamp(
        raw.get("similarity_threshold", profile["similarity_threshold"]),
        0.2, 0.8, profile["similarity_threshold"])
    weights = raw.get("state_weights")
    if isinstance(weights, dict):
        for key in STATE_KEYS:
            if key in weights:
                profile["state_weights"][key] = _clamp(
                    weights[key], 0.0, 3.0, profile["state_weights"][key])
    for key in ("reader_persona", "score_focus"):
        if raw.get(key):
            profile[key] = str(raw[key])
    promises = raw.get("promise_types")
    if isinstance(promises, list) and promises:
        profile["promise_types"] = [
            str(item) for item in promises if str(item).strip()
        ][:8]
    return profile


def profile_for_genre(genre: str | None) -> dict[str, Any]:
    """题材名 → 内置 profile；认不出返回默认。"""
    family = family_of_genre(genre or "")
    return normalize_profile(BUILTIN_PROFILES.get(family))


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = {**base, **override}
    if isinstance(override.get("state_weights"), dict):
        merged["state_weights"] = {
            **base.get("state_weights", {}), **override["state_weights"],
        }
    return merged


def _pack_profile(db, genre: str | None) -> dict[str, Any] | None:
    """从启用中的自定义流派包里找 qa_profile；按流派名/题材族匹配。"""
    try:
        from app.methods.custom import active_packs
    except Exception:  # noqa: BLE001 —— 方法包不可用时不影响 QA
        return None
    family = family_of_genre(genre or "")
    for pack in active_packs(db):
        profile = pack.get("qa_profile")
        if not isinstance(profile, dict) or not profile:
            continue
        blob = " ".join(
            [str(pack.get("title") or "")]
            + [str(item) for item in (pack.get("match") or [])]
        )
        if (genre and genre in blob) or (
            family and family in (pack.get("families") or [])
        ):
            return profile
    return None


def resolve_profile(project, db=None) -> dict[str, Any]:
    """项目级覆盖 > 自定义流派包 > 题材族内置 > 默认。"""
    bible = getattr(project, "plot_bible", None)
    bible = bible if isinstance(bible, dict) else {}
    genre = getattr(project, "genre", None)
    base = profile_for_genre(genre)
    if db is not None:
        pack_profile = _pack_profile(db, genre)
        if pack_profile:
            base = _merge(base, pack_profile)
    override = bible.get("qa_profile")
    if isinstance(override, dict) and override:
        base = _merge(base, override)
    return normalize_profile(base)
