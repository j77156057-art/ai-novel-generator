"""隐性 AI 味检测引擎。

输出 shadow report。默认只报告，不阻断生成。阈值按参考语料的 MAD 计算，
并把每个结论拆成维度、置信度、证据和修复方向，便于后续人工/模型复核。
"""
from __future__ import annotations

from .calibration import build_baseline, calibrate_features, robust_z
from .features import extract

DIMENSIONS = {
    "template_language": ("模板化语言", "template_per_k", "high"),
    "ornament_overload": ("抽象词密集", "abstract_per_k", "medium"),
    "modifier_overload": ("修饰词密集", "modifier_per_k", "medium"),
    "mechanical_metaphor": ("比喻标记密集", "simile_per_k", "medium"),
    "uniform_rhythm": ("节奏过度均匀", "sentence_cv", "medium"),
    "fragmented_rhythm": ("叙述反复切成短句", "narration_short", "medium"),
    "emotion_summary": ("情绪词密集", "emotion_per_k", "medium"),
    "voice_convergence": ("相邻对白相似", "speaker_similarity", "medium"),
    "scene_stagnation": ("段间用字重复，需检查推进", "stagnation_score", "medium"),
    "promise_gap": ("悬念承诺与兑现失配", None, "high"),
    "outline_vagueness": ("大纲推进空泛", None, "high"),
}
REPAIR_HINTS = {
    "template_language": "删掉作者总结句，把判断放回人物动作和后果中。",
    "ornament_overload": "每段保留推动动作的修饰词，抽象词改成可见的物件、动作或声音。",
    "modifier_overload": "检查相邻修饰词是否重复表达同一种质感，保留最准确的一个。",
    "mechanical_metaphor": "逐个检查本体和喻体是否有现场共同点，无法验证就删。",
    "uniform_rhythm": "让关键反应使用短句，铺陈和因果使用展开句，避免段段同长。",
    "fragmented_rhythm": "保留抢答和紧急动作。检查同一动作是否拆成多句，可把原因、动作与结果连起来。",
    "emotion_summary": "减少情绪标签，补一个人物做出的选择或身体反应。",
    "voice_convergence": "给每个角色保留不同的句长、回避方式和口头禅，避免轮流解释。",
    "scene_stagnation": "本场必须留下一个可验证的状态变化、代价、关系变化或新信息。",
    "promise_gap": "登记每个问题的责任人、兑现章节和兑现证据，避免只抛钩子。",
    "outline_vagueness": "为每个单元补齐目标、冲突、决定和后果，再检查后果是否改变下一单元。",
}


def _evidence(features: dict, key: str) -> list[str]:
    if key == "template_per_k":
        return [f"模板词 {name}×{count}" for name, count in (features.get("template_hits") or {}).items()][:5]
    if key == "simile_per_k":
        return list(features.get("simile_examples") or [])[:4]
    if key == "outline":
        return list((features.get("outline") or {}).get("evidence") or [])
    return []


def detect(
    text: str,
    *,
    reference_texts: list[str] | None = None,
    baseline: dict | None = None,
    outline: list[dict] | None = None,
    mode: str = "shadow",
    scene_hint: str | None = None,
) -> dict:
    current = extract(text, outline=outline)
    refs = [str(item or "") for item in (reference_texts or []) if str(item or "").strip()]
    profile = baseline
    if profile is None and refs:
        profile = build_baseline([extract(item) for item in refs])
    samples = (profile or {}).get("sample_count", 0)
    eligible = samples >= 3 and (profile or {}).get("book_count", 3) >= 3
    findings = []
    for key, (label, feature, severity) in DIMENSIONS.items():
        if feature is None:
            if key == "promise_gap":
                outline_data = current.get("outline") or {}
                if outline_data.get("hook_count", 0) and not outline_data.get("payoff_count", 0):
                    score = 1.0
                else:
                    score = 0.0
            else:
                outline_data = current.get("outline") or {}
                score = max(0.0, 1.0 - float(outline_data.get("score") or 0.0)) if outline_data.get("score") is not None else 0.0
        elif key == "fragmented_rhythm":
            stats = (profile or {}).get("features", {})
            keys = ("narration_short", "narration_mean", "narration_long")
            if not eligible or any(current[k] is None or stats.get(k, {}).get("count", 0) < 6
                                   for k in keys):
                continue
            value = current[feature]
            if (current["short_bursts"] < 2 or value <= stats[feature]["q3"]
                    or current["narration_mean"] >= stats["narration_mean"]["q1"]
                    or current["narration_long"] >= stats["narration_long"]["q1"]):
                continue
            score = 0.5
        else:
            if not eligible or current["sentences"] < 4:
                continue
            if feature == "speaker_similarity" and current["dialogue_count"] < 4:
                continue
            value = float(current[feature])
            z = robust_z(value, profile, feature)
            # 句长 CV 低于参考侧才是风险，其他特征高于参考侧是风险。
            if key == "uniform_rhythm":
                z = -z
            score = max(0.0, min(1.0, (z - 2.0) / 3.0))
        if score >= 0.35:
            evidence = _evidence(current, feature or "outline")
            if feature:
                median = profile["features"][feature]["median"]
                evidence.append(f"当前 {value:g}，参考中位数 {median:g}")
            if key == "fragmented_rhythm":
                evidence.append(f"去引语后共 {current['narration_sentences']} 句，"
                                f"连续短句出现 {current['short_bursts']} 组，"
                                f"句均 {current['narration_mean']:.1f} 字，"
                                f"≥30 字占 {current['narration_long']:.1%}")
            findings.append({
                "id": key, "label": label, "severity": severity, "score": round(score, 4),
                "confidence": round(0.45 + score * 0.45, 4), "feature": feature,
                "evidence": evidence, "suggestion": REPAIR_HINTS[key],
            })
    overall = round(sum(item["score"] for item in findings) / max(1, len(DIMENSIONS)), 4)
    # Calibration is deliberately reported beside findings.  The detector asks
    # whether a signal resembles an implicit AI habit, while calibration records
    # whether the current draft moved away from the selected human corpus.  A
    # style rule can therefore be judged by both execution and outcome.
    calibration = calibrate_features(current, profile)
    scene_calibration = None
    if refs:
        try:
            from app.style.scene_profiles import build_scene_profiles, calibrate_scene

            scene_calibration = calibrate_scene(
                text,
                build_scene_profiles(refs),
                hint=scene_hint,
            )
        except Exception:
            # Scene routing is an optional refinement. Keep the global detector
            # available when a legacy or very short corpus cannot be grouped.
            scene_calibration = None
    return {
        "engine": "implicit-ai-flavor-v1", "mode": mode, "status": "shadow",
        "overall_score": overall,
        "risk_level": "high" if overall >= 0.32 else "review" if overall >= 0.15 else "low",
        "features": current, "baseline": profile, "findings": findings,
        "calibration": calibration,
        "scene_calibration": scene_calibration,
        "reference_sample_count": samples,
        "disclaimer": "这是基于参考分布和可解释信号的辅助判断，不等同于文本来源鉴定。",
    }
