# -*- coding: utf-8 -*-
"""叙事档案指纹与语料内容 hash（从 `style/narrative.py` 拆出，Round82）。

- `NARRATIVE_VERSION`：档案形状修订号；
- `narrative_fingerprint`：语料 + 版本 + 档位 + 已采纳维度；
- `corpus_content_hash`：语料正文内容 sha256（文风档案库复用判据）。

它们只依赖档位配置、章节采样与维度发现账本，不依赖旧蒸馏执行体。
"""
from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from app.style.chapter_sampling import _load_novel_chapters, _source_ids_hash
from app.style.tier_config import NarrativeTier, _tier_signature, resolve_tier

if TYPE_CHECKING:  # pragma: no cover
    pass

NARRATIVE_VERSION = 9

def narrative_fingerprint(
    source_ids: list[int], tier: str | NarrativeTier | None = None,
    db: Session | None = None,
) -> dict:
    """叙事档案的失效判据：语料集合 + 提炼版本号 + **档位** + **已采纳维度**。

    ## 为什么档位必须在指纹里（本项目已踩过两次的同类坑）

    之前指纹只按 `source_ids` + `narrative_version` 算。用户从完整档切到快速档时，
    指纹**没变** → `project_narrative` 认为缓存有效 → 直接返回完整档的旧结果。
    用户「选了快速档」却拿到完整档产出，**且没有任何报错**——最难查的那类 bug。

    所以指纹里除了档位 key，还带档位**配置的哈希**（`_tier_signature`）：
    改了某档的维度白名单 / 采样章数 / 清洗强度，旧缓存同样会失效。

    ## 为什么已采纳维度也要进指纹（2026-12-07）

    平台自动发现的维度被采纳后，语料/版本/档位三项都没变 → 指纹不变 →
    缓存判定有效 → 新维度**永远不会**被提炼。这与「换档位却拿到旧档」是同一类
    静默错误。`db` 为 None 时该键为空串，指纹与引入本参数之前完全一致
    （老项目缓存不会因升级集体失效）。

    Args:
        source_ids: 参考语料 novel_id 列表。
        tier: 档位 key 或配置对象；None → 默认完整档。
        db: 可选 session；给了才把「已采纳维度」算进指纹。
    """
    cfg = tier if isinstance(tier, NarrativeTier) else resolve_tier(tier)
    from app.style.dimension_discovery import adopted_dimensions_fingerprint

    return {
        "source_ids": sorted(int(i) for i in source_ids),
        "narrative_version": NARRATIVE_VERSION,
        "tier": cfg.key,
        "tier_signature": _tier_signature(cfg),
        "adopted_dims": adopted_dimensions_fingerprint(db),
    }

def corpus_content_hash(source_ids: list[int], db: Session) -> str:
    """语料**正文内容**的稳定 sha256 —— 文风档案库复用判据的最后一块拼图。

    ## 为什么需要它（defect-C 回归修复）

    文风档案库若只按 `source_ids` 复用，会有个隐蔽 bug：同一本语料被重新导入 / 清洗后
    **正文变了**，但 novel_id 没变，于是复用查找仍会命中旧档案 → 产出 stale 文风、
    且**没有任何报错**。把正文内容也揉进哈希，正文没变才命中，正文变了就当未命中
    → 重新提炼，这正是 defect-C 要防的静默退化。

    ## 归一方式

    按 novel_id 升序遍历；每本按 (chapter_no, idx) 升序取 chunk text，逐段 strip 后
    拼成大字符串再 sha256。段间加分隔符，避免「甲乙」与「甲+乙」撞哈希；首尾空白差异
    不影响结果。
    """
    import hashlib

    h = hashlib.sha256()
    for nid in sorted(int(i) for i in source_ids):
        chapters = _load_novel_chapters(db, nid)
        for _, text in chapters:
            h.update((text or "").strip().encode("utf-8"))
            h.update(b"\x1f")
    return h.hexdigest()
