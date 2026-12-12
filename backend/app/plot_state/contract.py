# -*- coding: utf-8 -*-
"""剧情状态契约：给大纲生成/评审使用的硬规则文本。"""
from __future__ import annotations

from app.plot_state.schemas import CATEGORY_LABELS, CORE_CATEGORIES

#: 参考小说的统计区间（2026-12-09，6 本长篇，各抽 250 章）。
REFERENCE_TARGETS = {
    "avg_categories": "5–6 类/章",
    "avg_core_categories": "2–4 类/章",
    "relationship": "50–90%",
    "goal": "70–95%",
    "knowledge": "90%+",
    "power": "50–95%",
    "death": "90%+",
    "deadline": "50–65%",
    "reversal": "90%+",
}


def state_contract() -> str:
    """返回可直接拼进大纲提示词的契约文本。"""
    core = "、".join(CATEGORY_LABELS[item] for item in CORE_CATEGORIES)
    return "\n".join([
        "剧情推进契约（每章必须满足）：",
        f"1. 每章至少改变 2 类状态；状态维度：{', '.join(CATEGORY_LABELS.values())}。",
        f"2. 至少 1 类来自核心状态：{core}；不能只写期限、资源或地点。",
        "3. 每章写清：目标 → 阻碍 → 转折 → 代价/钩子；不能只解释规则。",
        "4. 每 10 章至少：3 次关系变化、3 次知识/真相揭示、2 次目标变化、2 次反转。",
        "5. 每卷至少：3–5 个重大状态变化、反派主动出招 ≥5 章、B/C 线各回归 ≥2 次。",
        "6. 流程章（只改变资源/期限/地点）每卷不得超过 20%，且不能连续 3 章。",
        "7. 新规则必须绑定一次状态变化；不能为了解释规则单独开一章。",
        "",
        "参考长篇的统计区间（用于校准，不是硬抄）：",
        "  " + "；".join(f"{key}={value}" for key, value in REFERENCE_TARGETS.items()),
    ])


STATE_CONTRACT = state_contract()
