"""场景条件化的文风参考档案。

全书平均值适合做总体验收，无法解释同一本书里日常、争执和高潮本来就
有不同节奏。本模块把参考语料切成与生成段接近的单元，按可解释的场景
信号建立多个小基线。它只保存统计分布，不保存原文，因此不会把参考
作品的句子变成生成模板。
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

from app.ai_detection.calibration import build_baseline, calibrate_features
from app.ai_detection.features import extract
from app.style.stylometry import cut_units


SCENE_MARKERS: dict[str, tuple[str, ...]] = {
    "日常": ("吃饭", "早餐", "晚饭", "买菜", "柜台", "家里", "厨房", "收拾"),
    "重逢": ("重逢", "多年不见", "好久不见", "回来了", "认出", "再见到"),
    "告别": ("告别", "离开", "送行", "最后一面", "车站", "登机", "回头"),
    "争执": ("争吵", "吵起来", "争执", "骂", "吼", "闭嘴", "别说了", "质问"),
    "亲密": ("拥抱", "牵手", "靠在", "亲吻", "喜欢", "爱你", "心跳"),
    "危机": ("危险", "逃", "追", "受伤", "刀", "枪", "爆炸", "救命", "倒计时"),
    "悬疑": ("秘密", "线索", "监控", "尸体", "真相", "黑影", "门缝", "不对劲"),
    "高潮": ("终于", "决定", "反转", "真相大白", "冲过去", "代价", "选择"),
}


def classify_scene(text: str, hint: str | None = None) -> dict:
    """Return a conservative scene label and evidence.

    Ties and weak matches fall back to ``general``. The label is a routing
    hint for calibration and never a hard genre decision.
    """
    source = " ".join(item for item in (hint or "", text or "") if item)
    scores = {
        name: sum(source.count(marker) for marker in markers)
        for name, markers in SCENE_MARKERS.items()
    }
    ranked = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
    if not ranked or ranked[0][1] <= 0:
        return {"scene": "general", "confidence": 0.0, "evidence": [], "scores": scores}
    winner, score = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0
    # A one-marker tie is too weak to choose a specialized profile.
    if score == second or (score == 1 and second == 0 and len(source) < 80):
        return {"scene": "general", "confidence": 0.0, "evidence": [], "scores": scores}
    evidence = [marker for marker in SCENE_MARKERS[winner] if marker in source][:4]
    confidence = round(min(1.0, score / max(2.0, score + second + 1.0)), 4)
    return {"scene": winner, "confidence": confidence, "evidence": evidence, "scores": scores}


def _reference_units(texts: Mapping[str, str] | Iterable[str], unit_chars: int) -> list[str]:
    values = texts.values() if isinstance(texts, Mapping) else texts
    units: list[str] = []
    for text in values:
        units.extend(cut_units(str(text or ""), unit_chars))
    return units


def build_scene_profiles(
    texts: Mapping[str, str] | Iterable[str],
    *,
    unit_chars: int = 3000,
    min_units: int = 3,
) -> dict:
    """Build ``general`` plus scene-specific baselines from reference text."""
    units = _reference_units(texts, unit_chars)
    grouped: dict[str, list[dict]] = {"general": []}
    for unit in units:
        features = extract(unit)
        grouped["general"].append(features)
        scene = classify_scene(unit)["scene"]
        if scene != "general":
            grouped.setdefault(scene, []).append(features)
    profiles: dict[str, dict] = {}
    for scene, rows in grouped.items():
        if len(rows) >= min_units:
            profile = build_baseline(rows)
            profile["scene"] = scene
            profile["unit_chars"] = int(unit_chars)
            profiles[scene] = profile
    return {
        "version": "scene-style-v1",
        "unit_chars": int(unit_chars),
        "unit_count": len(units),
        "profiles": profiles,
        "available_scenes": sorted(profiles),
    }


def calibrate_scene(
    text: str,
    scene_profiles: dict | None,
    *,
    hint: str | None = None,
) -> dict:
    """Select a scene profile and calibrate the current segment against it."""
    selection = classify_scene(text, hint)
    profiles = (scene_profiles or {}).get("profiles") or {}
    scene = selection["scene"] if selection["scene"] in profiles else "general"
    profile = profiles.get(scene)
    result = calibrate_features(extract(text), profile)
    result.update({
        "scene": scene,
        "scene_confidence": selection["confidence"],
        "scene_evidence": selection["evidence"],
        "fallback": scene != selection["scene"],
    })
    return result
