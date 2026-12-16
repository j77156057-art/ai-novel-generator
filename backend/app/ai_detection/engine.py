"""隐性 AI 味检测引擎。

输出 shadow report。默认只报告，不阻断生成。阈值按参考语料的 MAD 计算，
并把每个结论拆成维度、置信度、证据和修复方向，便于后续人工/模型复核。
"""
from __future__ import annotations

from .calibration import build_baseline, robust_z
from .features import extract

DIMENSIONS = {
    "template_language": ("模板化语言", "template_per_k", "high"),
    "ornament_overload": ("修饰与抽象词堆叠", "abstract_per_k", "high"),
    "mechanical_metaphor": ("机械比喻", "simile_per_k", "medium"),
    "uniform_rhythm": ("节奏过度均匀", "sentence_cv", "medium"),
    "emotion_summary": ("情绪总结替代行动", "emotion_per_k", "medium"),
    "voice_convergence": ("角色对白趋同", "speaker_similarity", "high"),
    "scene_stagnation": ("场景有变化但状态停滞", "stagnation_score", "high"),
    "promise_gap": ("悬念承诺与兑现失配", None, "high"),
    "outline_vagueness": ("大纲推进空泛", None, "high"),
}
REPAIR_HINTS = {
    "template_language": "删掉作者总结句，把判断放回人物动作和后果中。",
    "ornament_overload": "每段保留推动动作的修饰词，抽象词改成可见的物件、动作或声音。",
    "mechanical_metaphor": "逐个检查本体和喻体是否有现场共同点，无法验证就删。",
    "uniform_rhythm": "让关键反应使用短句，铺陈和因果使用展开句，避免段段同长。",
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


def detect(text: str, *, reference_texts: list[str] | None = None, baseline: dict | None = None, outline: list[dict] | None = None, mode: str = "shadow") -> dict:
    current = extract(text, outline=outline)
    refs = [str(item or "") for item in (reference_texts or []) if str(item or "").strip()]
    reference_features = [extract(item) for item in refs]
    profile = baseline or (build_baseline(reference_features) if reference_features else None)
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
            z = round(score, 4)
        else:
            value = float(current.get(feature) or 0.0)
            # 少于 3 个参考样本时不把离群值当成稳定基线，避免“只拿一本书
            # 校准”就产生夸张分数。绝对规则仍可通过现有 ai_flavor_catalog
            # 提示，隐性引擎等更多语料或人工反馈再提升置信度。
            z = (
                robust_z(value, profile, feature)
                if profile and int(profile.get("sample_count") or 0) >= 3
                else 0.0
            )
            # 句长 CV 低于参考侧才是风险，其他特征高于参考侧是风险。
            if key == "uniform_rhythm":
                z = -z
            score = max(0.0, min(1.0, (z - 2.0) / 3.0))
        if score >= 0.35:
            evidence = _evidence(current, feature or "outline")
            findings.append({"id": key, "label": label, "severity": severity, "score": round(score, 4), "confidence": round(min(0.99, 0.45 + score * 0.45 + (0.1 if refs else 0.0)), 4), "feature": feature, "evidence": evidence, "suggestion": REPAIR_HINTS[key]})
    overall = round(sum(item["score"] for item in findings) / max(1, len(DIMENSIONS)), 4)
    return {"engine": "implicit-ai-flavor-v1", "mode": mode, "status": "shadow", "overall_score": overall, "risk_level": "high" if overall >= 0.32 else "review" if overall >= 0.15 else "low", "features": current, "baseline": profile, "findings": findings, "reference_sample_count": len(refs), "disclaimer": "这是基于参考分布和可解释信号的辅助判断，不等同于文本来源鉴定。"}
