# -*- coding: utf-8 -*-
"""零 LLM 的确定性文体指标（从 `style/narrative.py` 拆出，Round82）。

旧蒸馏用它把硬指标塞进提炼 prompt；生成侧/一致性检查也用它做可核对基准。
本模块只依赖 `stylometry` 与正则，不依赖旧蒸馏执行体。
"""
from __future__ import annotations

import re

from app.style import stylometry

def build_deterministic_features(chunk_text: str) -> dict:
    """v2.230：零 LLM 的确定性文体指标。

    这些数字 L1 stylometry 在整本书上算过一遍（20 个特征），但叙事提炼
    分片跑时手上没有片级数字，只能让 LLM「读一遍再描述风格」。结果是
    LLM 用形容词复述本来可以精确计算的东西（「句子长短交错」「对白较多」）。

    这里给每个片算一份硬指标，两个用途：
    1. 作为事实前缀塞进 extract prompt——LLM 只解释「为什么这样写」，
       不再从零发现数字，输出有锚点、不会瞎编
    2. 「文笔量化审计」维度直接由它生成（零 LLM），该维度不再让 LLM 输出

    指标选择原则：只保留**能明确区分作者指纹**的，不加装饰性统计。

    Args:
        chunk_text: 单个片的正文。

    Returns:
        可直接 JSON 序列化的字典。空文本时返回空字典。
    """
    if not chunk_text or not chunk_text.strip():
        return {}

    paras = [p.strip() for p in chunk_text.split("\n") if p.strip()]
    if not paras:
        return {}
    sents = stylometry.split_sentences(chunk_text)
    sent_lens = [len(s) for s in sents] or [0]
    para_lens = [len(p) for p in paras]
    n = len(chunk_text)
    per1k = 1000.0 / n if n else 0.0

    # 对白：引号内容。
    # 不加长度上限：旧写法 `{1,500}` 会让超过 500 字的整段对白**一条都不匹配**，
    # 直接从「对白句数 / 平均长度 / 占正文比」里消失（P2-2 实测对白占比偏低）。
    # 该修正只影响此后新蒸馏的片；已有档案里的历史片数字保持原样，不重算。
    dialogues = re.findall(r"[“「]([^”」]+)[”」]", chunk_text)
    dlg_lens = [len(d) for d in dialogues]
    dlg_chars = sum(dlg_lens)

    # 情绪：直陈（形容词贴标签）vs 动作承载（生理反应）
    emo_words = ("愤怒", "惊讶", "高兴", "难过", "紧张", "痛苦", "兴奋",
                 "失望", "恐惧", "悲伤", "惊恐", "恼怒", "羞愧", "欣慰")
    phys_words = ("咬牙", "握拳", "瞳孔", "呼吸", "脸色", "脚步", "手指",
                  "背脊", "心头一", "身子一", "嗓子", "喉咙")
    emo_cnt = sum(chunk_text.count(w) for w in emo_words)
    phys_cnt = sum(chunk_text.count(w) for w in phys_words)

    # 场景：地点词 / 环境词
    loc_words = ("广场", "大厅", "房间", "街道", "院子", "殿", "阁", "楼",
                 "树林", "山", "城", "巷")
    env_words = ("阳光", "月光", "灯火", "空气", "气息", "风声", "雨",
                 "光线", "阴影", "烛火")
    loc_cnt = sum(chunk_text.count(w) for w in loc_words)
    env_cnt = sum(chunk_text.count(w) for w in env_words)

    # 段落形态
    short_paras = sum(1 for p in paras if len(re.findall(r"[。！？…]", p)) <= 2)
    dlg_lead = sum(1 for p in paras if p.startswith(("“", "「")))

    mean_sl = sum(sent_lens) / len(sent_lens)
    variance = sum((x - mean_sl) ** 2 for x in sent_lens) / len(sent_lens)
    short_runs = re.findall(r"1+", ",".join("1" if x <= 5 else "0" for x in sent_lens))

    # 口径警告（短句率差三倍的根因）：
    # 这里的「短句」= 整句长度 <= 5，len(s) 含句末标点；不是全文统计里常见的
    # 「<15 字」。novel 7 实测：片级 ≤5 中位 14.7%；全文 <15 为 41.0%。
    # 差三倍是「阈值 5 vs 15」和「片级中位 vs 全文汇总」两个口径叠加的结果，
    # 两者不可直接对账。保留 ≤15 一列只为以后比较，不替换 ≤5。
    le5 = sum(1 for x in sent_lens if x <= 5) / len(sent_lens)
    le15 = sum(1 for x in sent_lens if x <= 15) / len(sent_lens)
    # 笑点密度（v8）：语料自己有多少笑点，是搞怪基调的可核对基准。
    # 第 33 章实测 0.00/千字、参考语料 0.97/千字——没有这个数，模型
    # 会把「搞怪」执行成「多写对白」。
    humor = stylometry.humor_profile(chunk_text)
    return {
        "句长": {
            "均值": round(mean_sl, 1),
            "标准差": round(variance ** 0.5, 1),
            "短句占比": round(le5, 3),
            "短句15占比": round(le15, 3),
            "最长连续短句": max((len(r) for r in short_runs), default=0),
        },
        "段落": {
            "段数": len(paras),
            "段长均值": round(sum(para_lens) / len(para_lens), 1),
            "一两句短段占比": round(short_paras / len(paras), 3),
            "对白开头段占比": round(dlg_lead / len(paras), 3),
        },
        "对白": {
            "句数": len(dialogues),
            "平均长度": round(dlg_chars / len(dlg_lens), 1) if dlg_lens else 0,
            "短对白占比": round(sum(1 for x in dlg_lens if x <= 10) / len(dlg_lens), 3) if dlg_lens else 0,
            "长对白占比": round(sum(1 for x in dlg_lens if x >= 50) / len(dlg_lens), 3) if dlg_lens else 0,
            "占正文比": round(dlg_chars / n, 3) if n else 0,
        },
        "情绪": {
            "直陈密度每千字": round(emo_cnt * per1k, 2),
            "动作承载密度每千字": round(phys_cnt * per1k, 2),
            "直陈除以动作": round(emo_cnt / phys_cnt, 2) if phys_cnt else None,
        },
        "场景": {
            "地点词每千字": round(loc_cnt * per1k, 2),
            "环境词每千字": round(env_cnt * per1k, 2),
        },
        "悬念": {
            "问号每千字": round(chunk_text.count("？") * per1k, 2),
            "省略号每千字": round(chunk_text.count("…") * per1k, 2),
        },
        "幽默": {
            "笑点密度千字": humor["笑点密度千字"],
            "叙述笑点占比": humor["叙述笑点占比"],
            "纯对白段占比": humor["纯对白段占比"],
            "叙述单句段占比": humor["叙述单句段占比"],
        },
    }


#: 规则末尾的原文证据段：「（证据：…）」或半角括号/冒号。
#:
#: 证据只用于审计与回查——**渲染进提示词就是泄漏**：它是参考书原句，带具体
#: 人物的动作与台词（实测项目 11 的 system 提示词因此出现 51 个专名 / 96 次）。
#: 档案本身保留证据，只在渲染时剥掉。
_EVIDENCE_TAIL_RE = re.compile(r"\s*[（(]\s*证据\s*[:：][\s\S]*$")


def strip_rule_evidence(text: str) -> str:
    """去掉规则末尾的「（证据：原文）」引用；不是字符串/没有证据时原样返回。"""
    if not text:
        return text
    return _EVIDENCE_TAIL_RE.sub("", str(text)).strip()
