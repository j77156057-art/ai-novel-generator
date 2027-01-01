# -*- coding: utf-8 -*-
"""LLM 返回 JSON 的容错解析（从 `style/narrative.py` 拆出，Round82）。

模型常把 JSON 包在 ```json … ``` 或解释文字里；旧提炼、禁词库、人物档案
解析都需要同一套容错，拆成独立模块避免各自复制一份。
"""
from __future__ import annotations

import json
import re

def _parse_extract_result(raw: str) -> dict:
    """解析 LLM 返回的 JSON，容错处理。"""
    import json
    import re

    # 尝试直接解析
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        pass

    # 尝试提取 JSON 块（LLM 有时会包在 ```json ... ``` 里）
    m = re.search(r"```(?:json)?\s*\n(.*?)\n```", raw, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except (json.JSONDecodeError, ValueError):
            pass

    # 尝试提取 { ... } 块
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except (json.JSONDecodeError, ValueError):
            pass

    return {}
