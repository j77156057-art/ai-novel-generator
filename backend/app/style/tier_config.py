# -*- coding: utf-8 -*-
"""提炼档位配置（从 `style/narrative.py` 拆出，Round81）。

档位是**配置与展示**的公共契约：API 选档列表、指纹/断点 scope、
后台成本估算都只读这里，不依赖旧蒸馏执行体。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from typing import Any

from app.style.narrative_dimensions import NARRATIVE_DIMENSIONS

#: 采样比例：从全文章节中采样的百分比（0.30 = 30%）。
SAMPLE_RATIO = 0.30

#: 采样结果的字数下限（不足时扩容到该值，避免对白/声音样本被砍掉）。
MIN_SAMPLE_CHARS = 300_000

#: 第一档（完整）：生产用。百分比采样 + 全维度 + 语料自证的角色名归一化。
TIER_FULL = "full"
#: 第二档（平衡）：试跑/中篇。固定 30 章 + 全维度，不做角色名归一化。
TIER_BALANCED = "balanced"
#: 第三档（快速）：冒烟/短篇。固定 30 章 + 精简维度，清洗全关。
TIER_FAST = "fast"

#: 默认档位。**必须是完整档**——不传 tier 时行为与引入档位之前逐字节一致
#: （SAMPLE_RATIO=0.15 / 全维度 / 开归一化），不破坏已验证过的产出。
DEFAULT_TIER = TIER_FULL


#: 各档的**相对**耗时档位提示。
#:
#: ## 为什么三档都不给「约 N 分钟」
#:
#: 设计记录全文只有**一处**计时（第 81 行）：
#!
#:     语料 2《网文参考书丙》833 章 → 采样 764 章 → 耗时 42 分钟
#:
#: 也就是说：唯一有实测支撑的耗时是**语料 2（833 章）**的 42 分钟。
#! 语料 1（603 章）那段**从头到尾没有任何计时记录**，「64 分钟」在 docs 里
#! 零命中（grep 到的 64 都是 764 / 2644 / 421 这类别的数字）。
#:
#: 曾一度把完整档写成「实测 603 章语料约 64 分钟」——那是把 brief 里的二手
#: 分钟数配上 docs 里语料 1 的章数拼出来的组合，仓库里查不到出处，而且
#: **603 章 64 分钟比 833 章 42 分钟还慢**，与docs 唯一的计时直接矛盾。
#! 界面上的耗时提示是给用户的时间承诺，不能挂在一个自相矛盾的数上。
#:
#: 相对档位（最高/中等/最低）是从**配置事实**推导的（采样量 + 维度数 +
#: 角色声音调用次数），不会撒谎。将来有了某一档某一语料的真实计时，
#: 再往这里补「约 N 分钟（语料 X，N 章，实测）」并注明出处。
#:
#: 键是档位 key，新增档位时必须在这里补一项，否则 `to_public_dict` 会抛 KeyError
#: ——宁可响亮地失败，也不要静默给错提示。
_COST_HINTS: dict[str, str] = {
    TIER_FULL: "最高（完整提炼：读全本、全维度、含角色名归一化）",
    TIER_BALANCED: "中等（固定 30 章，维度齐全，省掉角色名归一化）",
    TIER_FAST: "最低（固定 30 章 + 精简维度，只验证管线）",
}


@dataclass(frozen=True)
class NarrativeTier:
    """一个提炼档位的完整配置。

    刻意做成**显式注册表**而不是散落的 if/else 常量：档位是要展示给用户选的
    （前端拿 name + description 直接渲染），也是要被测试逐项断言的
    （"三档真的不同" 不能只比对标签）。散落的 if/else 没法列举、没法渲染。
    """

    key: str
    name: str
    description: str
    #: "percentage" → 按 `sample_ratio` 采样；"fixed_chapters" → 固定 `fixed_chapters` 章
    sampling_mode: str
    #: sampling_mode == "percentage" 时生效
    sample_ratio: float | None = None
    #: sampling_mode == "fixed_chapters" 时生效
    fixed_chapters: int | None = None
    #: 本档要提炼的维度白名单（**子集**，不是全集——全集就是"没做子集"）
    dimensions: tuple[str, ...] = ()
    #: 是否启用「语料词频自证」的角色名归一化（小落→安小落、宫爵→南宫爵）
    normalize_character_names: bool = False
    #: 伪角色清洗强度："full"（虚词黑名单 + 频率自证）/ "partial"（仅黑名单）/ "none"
    fake_character_cleaning: str = "none"
    #: 角色声音提取方式："targeted"（主要角色逐个 + 配角分批）/ "single_batch"（单批浅层）
    voice_mode: str = "targeted"
    #: 采样章数的**显式覆盖**（None = 用档位原本的采样口径）。
    #:
    #: 语义：0 = 全本（整本语料全部灌进去）；N > 0 = 最多取 N 章。
    #: 这是「助理按用户要求改采样量」的唯一入口——它必须进指纹，
    #: 否则把 833 章改成 200 章后仍会命中旧档案（静默返回旧结果）。
    sample_cap: int | None = None

    @property
    def dimension_count(self) -> int:
        """本档维度数（测试断言用，避免各处硬编码数字）。"""
        return len(self.dimensions)

    def fingerprint_payload(self) -> dict[str, Any]:
        """进入指纹的**有效配置**——改任一项都必须让旧缓存失效。"""
        return {
            "tier": self.key,
            "sampling_mode": self.sampling_mode,
            "sample_ratio": self.sample_ratio,
            "fixed_chapters": self.fixed_chapters,
            "dimensions": list(self.dimensions),
            "normalize_character_names": self.normalize_character_names,
            "fake_character_cleaning": self.fake_character_cleaning,
            "voice_mode": self.voice_mode,
            "sample_cap": self.sample_cap,
        }

    def to_public_dict(self) -> dict[str, Any]:
        """给 API / 前端展示用的形状（不含内部实现细节）。"""
        return {
            "key": self.key,
            "name": self.name,
            "description": self.description,
            "sampling_mode": self.sampling_mode,
            "sample_ratio": self.sample_ratio,
            "fixed_chapters": self.fixed_chapters,
            "dimension_count": self.dimension_count,
            "dimensions": list(self.dimensions),
            "normalize_character_names": self.normalize_character_names,
            "fake_character_cleaning": self.fake_character_cleaning,
            # 采样覆盖：0 = 全本；None = 按档位默认口径
            "sample_cap": self.sample_cap,
            # 相对耗时档位（非实测分钟数，理由见 _COST_HINTS 注释）
            "cost_hint": _COST_HINTS[self.key],
        }


#: 快速档砍掉的维度（都在 v5/v8 引入的增量能力里）。砍这些 = 每片少几次
#: LLM 调用，维度数 14 → 11（与停用「高频场景模板」之前的快速档同为 11 维）。
_FAST_TIER_DROP_DIMENSIONS = (
    "节拍序列", "潜台词模式", "幽默手法",
    # v9 缺口维度同样不进快速档：快速档只验证管线，维度越少越快。
    "比喻与修辞", "用词偏好", "段落过渡", "语气正式度",
)


TIER_REGISTRY: dict[str, NarrativeTier] = {
    TIER_FULL: NarrativeTier(
        key=TIER_FULL,
        name="完整",
        description="生产用。读全本（全书每一章），全维度，含语料自证的角色名归一化与全量伪角色清洗。最准也最慢。",
        sampling_mode="percentage",
        # 1.0 = 全本。完整档不再按 30% 抽样——抽样只能看到每个故事弧的片段，
        # 长篇的铺垫/回收经常隔着几百章，抽掉一半就断链。比例轴保留是为了
        # 让 sample_cap / 其它档位仍能复用它；完整档固定取满。
        sample_ratio=1.0,
        dimensions=tuple(NARRATIVE_DIMENSIONS),
        normalize_character_names=True,
        fake_character_cleaning="full",
        voice_mode="targeted",
    ),
    TIER_BALANCED: NarrativeTier(
        key=TIER_BALANCED,
        name="平衡",
        description="试跑 / 中篇用。固定 30 章，维度与完整档齐，不做角色名归一化（简称可能有噪声）。",
        sampling_mode="fixed_chapters",
        fixed_chapters=30,
        dimensions=tuple(NARRATIVE_DIMENSIONS),
        normalize_character_names=False,
        fake_character_cleaning="partial",
        voice_mode="targeted",
    ),
    TIER_FAST: NarrativeTier(
        key=TIER_FAST,
        name="快速",
        description="冒烟 / 短篇用。固定 30 章，精简维度，角色名不归一化也不清洗。只验证管线通不通。",
        sampling_mode="fixed_chapters",
        fixed_chapters=30,
        dimensions=tuple(
            d for d in NARRATIVE_DIMENSIONS if d not in _FAST_TIER_DROP_DIMENSIONS
        ),
        normalize_character_names=False,
        fake_character_cleaning="none",
        voice_mode="single_batch",
    ),
}


def resolve_tier(tier: str | None) -> NarrativeTier:
    """把用户传的档位 key 解析成配置对象。

    Args:
        tier: 档位 key；None / 空串 → 默认档（完整档）。

    Returns:
        对应的 NarrativeTier。

    Raises:
        ValueError: 未知档位 key。**不静默回落默认档**——用户选了「快速」却
            悄悄跑成完整档，是本项目已经踩过两次的同类坑（静默返回错结果）。
    """
    if not tier:
        return TIER_REGISTRY[DEFAULT_TIER]
    key = str(tier).strip().lower()
    if key not in TIER_REGISTRY:
        valid = "、".join(sorted(TIER_REGISTRY))
        raise ValueError(f"未知提炼档位 {tier!r}，可选：{valid}")
    return TIER_REGISTRY[key]


def tier_with_sampling(tier: NarrativeTier, sample_cap: int | None) -> NarrativeTier:
    """给档位叠加「采样章数覆盖」。

    ``sample_cap`` 语义：``0`` = 全本（整本语料全部灌进去）；``N > 0`` = 最多
    取 N 章；``None`` = 不改。覆盖值会进指纹，改完必须重跑提炼才会生效。
    """
    if sample_cap is None:
        return tier
    cap = int(sample_cap)
    if cap < 0:
        raise ValueError("采样章数不能为负（0 表示全本）")
    return replace(tier, sample_cap=cap)


def list_tiers() -> list[dict[str, Any]]:
    """按「完整 → 平衡 → 快速」的顺序列出全部档位（前端选档用）。"""
    order = [TIER_FULL, TIER_BALANCED, TIER_FAST]
    return [TIER_REGISTRY[k].to_public_dict() for k in order if k in TIER_REGISTRY]

def _tier_signature(tier: NarrativeTier) -> str:
    """档位配置的稳定短哈希。

    进指纹用：改了某档的维度白名单 / 采样章数 / 清洗强度，旧缓存必须失效
    （配置变了却复用旧结果 = 又一次静默返回旧结果）。
    """
    blob = json.dumps(tier.fingerprint_payload(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]
