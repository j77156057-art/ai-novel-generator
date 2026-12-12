# -*- coding: utf-8 -*-
"""比喻质量审计：不只数密度，还判「用得对不对」。

用户反馈（2026-12-10）：“比喻运用的不好，乱七八糟的”。此前的 `simile_guard`
只量密度（超过参考 p90 才改），于是这几类句子一直能留下来：

- 抽象比喻：`像在报天气预报`、`像在斟酌`、`像怕被谁看见`——比喻没有落到
  可见的物件/动作上，只在解释心理；
- 陈词滥调：`喉咙里像堵了块什么`、`心跳快了半拍`；
- 装饰性收尾：段末/篇末补一个`形状像一小片没晒干的地图`，删掉不影响信息；
- 意象对不上：`六月的镇子像一只扣在灶台上的搪瓷盆`——本体和喻体没有共同点。

本模块只做**确定性标记**，不改正文；改写由 `simile_guard.simile_rewrite_once`
执行（能删就删，不能删就改成动作/物件，不换另一个比喻）。
"""
from __future__ import annotations

import json
import logging
import re

#: 所有比喻词（与 `stylometry._METAPHOR` / `simile_guard.SIMILE_RE` 同源）。
SIMILE = re.compile(r"仿佛|彷佛|宛如|犹如|好似|如同|像")

#: 抽象/心理型比喻：喻体不是可见物，而是在解释“像在做什么/像知道什么”。
_ABSTRACT = re.compile(
    r"像(?:是)?(?:在)?(?:怕|想|知道|明白|等|斟酌|交代|报|说|做|要|准备|装|"
    r"故意|舍不得|不放心|听见|看见|已经|还|不)"
)

#: 常见陈词滥调（出现即标记，不依赖密度）。
_CLICHE = (
    "喉咙里像堵", "喉咙像堵", "心跳快了半拍", "心跳漏了一拍",
    "心里像", "像针扎", "像刀割", "像石头落地", "像被雷劈",
    "像一盆冷水", "像吃了苍蝇", "像打翻了五味瓶", "像压了块石头",
    "像做梦", "像演电影", "像电视剧", "像小说", "像故事",
    "站着说话不腰疼",
)

#: 句末标点（切句用）。
_SENT_END = re.compile(r"(?<=[。！？!?…])")


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in (text or "").split("\n") if p.strip()]


def _sentences(para: str) -> list[str]:
    return [s.strip() for s in _SENT_END.split(para) if s.strip()]


def audit_metaphors(text: str) -> dict:
    """标记「用得不好」的比喻句。返回纯数据，不改正文。"""
    paras = _paragraphs(text)
    issues: list[dict] = []
    seen: set[str] = set()
    for pi, para in enumerate(paras):
        sents = _sentences(para)
        for si, sent in enumerate(sents):
            if not SIMILE.search(sent) or sent in seen:
                continue
            kind = ""
            reason = ""
            if _ABSTRACT.search(sent):
                kind = "abstract"
                reason = "比喻在解释心理/行为，没有落到可见物件或动作"
            elif any(word in sent for word in _CLICHE):
                kind = "cliche"
                reason = "常见陈词滥调"
            elif pi == len(paras) - 1 and si == len(sents) - 1:
                kind = "decorative_tail"
                reason = "篇末装饰性比喻，删掉不影响信息"
            if not kind:
                continue
            seen.add(sent)
            issues.append({
                "kind": kind,
                "reason": reason,
                "sentence": sent,
                "paragraph": pi + 1,
            })
    return {
        "version": "metaphor-audit-v1",
        "count": len(issues),
        "issues": issues,
        "samples": [item["sentence"] for item in issues[:8]],
    }


#: 语义审校最多送多少句候选（正文通常 1800–4000 字，12–16 句足够覆盖）。
SEMANTIC_MAX_CANDIDATES = 16


def _extract_json(raw: str) -> dict | None:
    """从模型输出里抠出第一个 JSON 对象（容忍代码块/前后解释）。"""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _semantic_candidates(text: str) -> list[str]:
    """提取待语义审校的比喻句；已由确定性审计命中的句子不重复送。"""
    deterministic = {item["sentence"] for item in audit_metaphors(text)["issues"]}
    out: list[str] = []
    seen: set[str] = set()
    for para in _paragraphs(text):
        for sent in _sentences(para):
            if sent in deterministic or sent in seen:
                continue
            if not SIMILE.search(sent) or not (6 <= len(sent) <= 160):
                continue
            seen.add(sent)
            out.append(sent)
    return out


def semantic_metaphor_audit(
    provider,
    text: str,
    *,
    max_candidates: int = SEMANTIC_MAX_CANDIDATES,
) -> dict:
    """语义审校“错喻”：本体和喻体没有共同点、喻体与场景无关、直说更清楚。

    只送**候选比喻句**（已由确定性审计排除的抽象/陈词/装饰句不重复），
    让模型返回不合格的编号与原因。失败返回 `checked=False`，绝不阻断生成。
    """
    candidates = _semantic_candidates(text)[:max_candidates]
    if not candidates:
        return {"version": "metaphor-semantic-v1", "checked": False,
                "count": 0, "bad": [], "candidates": [],
                "reason": "no_candidates"}

    numbered = "\n".join(f"{i}. {s}" for i, s in enumerate(candidates, 1))
    user = f"""你是中文小说编辑。下面正文里有一些比喻句（候选已编号）。请挑出“用坏了”的比喻，
标准从宽——**宁可多挑，不要漏掉**。用户宁愿少一个比喻，也不想读到一个硬凑的：

1. 本体和喻体没有直接共同点，读者要停一下才能对上；
2. 喻体不在当前场景里，像从别的文章借来的；
3. 删掉这个比喻后，句子更清楚、更像人话；
4. 只是在解释心理/关系，或为了写景硬凑。

只有“准确、必要、喻体就在场景里”的比喻才保留。
只输出 JSON：{{"bad":[{{"id":1,"reason":"..."}}]}}；没有就输出 {{"bad":[]}}。

【候选比喻】
{numbered}

【正文（供上下文判断）】
{text}"""
    system = "你是中文小说编辑，只判断比喻是否准确，不改写正文。"
    try:
        raw = provider.chat(system, user, temperature=0.0) or ""
    except TypeError:
        try:
            raw = provider.chat(system, user) or ""
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning("比喻语义审校调用失败: %s", exc)
            return {"version": "metaphor-semantic-v1", "checked": False,
                    "count": 0, "bad": [], "candidates": candidates,
                    "error": f"{type(exc).__name__}: {exc}"}
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("比喻语义审校调用失败: %s", exc)
        return {"version": "metaphor-semantic-v1", "checked": False,
                "count": 0, "bad": [], "candidates": candidates,
                "error": f"{type(exc).__name__}: {exc}"}

    data = _extract_json(raw)
    if data is None:
        return {"version": "metaphor-semantic-v1", "checked": False,
                "count": 0, "bad": [], "candidates": candidates,
                "error": "invalid_json", "raw": (raw or "")[:200]}

    bad: list[dict] = []
    for item in data.get("bad") or []:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if not (1 <= idx <= len(candidates)):
            continue
        bad.append({
            "id": idx,
            "sentence": candidates[idx - 1],
            "reason": str(item.get("reason") or "").strip(),
        })
    return {
        "version": "metaphor-semantic-v1",
        "checked": True,
        "count": len(bad),
        "bad": bad,
        "candidates": candidates,
        "samples": [item["sentence"] for item in bad],
    }
