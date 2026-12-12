# -*- coding: utf-8 -*-
"""脱敏声纹样例：把参考书原文的句法/节奏给模型看，但不带专名与情节。

为什么单独一份、不复用 `sample_style_exemplars`：
- 原创项目要脱敏；云边没有专名表，采样结果会被 `_style_exemplars_for_profile`
  整批丢掉（实测 10 对 prompt 里 0 条样例）；
- 这里放的是**人工挑选 + 人工脱敏**的 5 段，覆盖对白/混合/叙述，
  只保留“句子怎么呼吸、对白怎么接、段落怎么排”，不把参考书人物带进来。

开关：环境变量 `DISABLE_VOICE_EXEMPLARS=1` 时返回空（A/B 的对照组用）。
"""
from __future__ import annotations

import json
import logging
import os
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

_DATA = Path(__file__).with_name("data") / "cloud_voice_exemplars.json"
_SOURCE_NOVEL_ID = 10


@lru_cache(maxsize=1)
def _load() -> dict:
    try:
        return json.loads(_DATA.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 —— 样例是增强，坏了就当没有
        logger.warning("声纹样例读取失败: %s", exc)
        return {"exemplars": []}


def voice_exemplars_for_project(project) -> list[dict]:
    """只对引用了云边（novel_id=10）的项目返回脱敏样例。"""
    if os.getenv("DISABLE_VOICE_EXEMPLARS") == "1":
        return []
    try:
        ids = {int(x) for x in (project.reference_novel_ids or [])}
    except (TypeError, ValueError):
        return []
    if _SOURCE_NOVEL_ID not in ids:
        return []
    data = _load()
    out: list[dict] = []
    for item in data.get("exemplars") or []:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        out.append({
            "novel_id": _SOURCE_NOVEL_ID,
            # 不给书名：原创路径下模型会照着书名编。
            "novel_title": "",
            "text": text,
            "para_kind": str(item.get("kind") or "mixed"),
            "scene": str(item.get("scene") or ""),
            "source": "curated_voice",
        })
    return out
