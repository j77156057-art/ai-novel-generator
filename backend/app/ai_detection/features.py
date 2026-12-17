"""隐性 AI 味的可复现文本和叙事特征。

特征尽量使用可解释的计数和分布。它们是信号，不是“AI 真值”，最终分数
必须结合题材/文风参考基线和证据片段阅读。
"""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from typing import Iterable

SENTENCE_RE = re.compile(r'[^。！？!?；\n]+[。！？!?；]*[”」』"]*')
NARRATION_QUOTES = re.compile(r'“[^”\n]*”|「[^」\n]*」|"[^"\n]*"|『[^』\n]*』')
HAN = re.compile(r"[\u4e00-\u9fff]")
QUOTE_RE = re.compile(r"[“「『\"]([^”」』\"]{1,160})[”」』\"]")
SIMILE_RE = re.compile(r"仿佛|彷佛|宛如|犹如|好似|如同|像是|像一|像在|像个|似乎|仿似")
ABSTRACT_WORDS = (
    "意义", "价值", "命运", "真相", "答案", "本质", "未来", "希望", "绝望",
    "孤独", "温柔", "悲伤", "痛苦", "情绪", "氛围", "关系", "成长", "选择",
    "记忆", "信念", "责任", "代价", "宿命", "灵魂", "时代", "世界", "内心",
)
ADJ_WORDS = (
    "巨大", "深深", "强烈", "复杂", "微妙", "无尽", "漫长", "短暂", "冰冷", "温柔",
    "明亮", "昏暗", "苍白", "灿烂", "沉重", "坚定", "茫然", "紧张", "尴尬",
    "不可思议", "意味深长", "若有所思", "不动声色", "毫不犹豫",
)
TEMPLATE_WORDS = (
    "显然", "毫无疑问", "不禁", "突然之间", "就在这时", "与此同时", "这一刻",
    "说到底", "归根结底", "意味深长", "不由得", "仿佛", "宛如", "不得不说",
    "从某种意义上", "换句话说", "总而言之", "不可否认",
)
EMOTION_WORDS = (
    "开心", "高兴", "难过", "悲伤", "愤怒", "害怕", "紧张", "焦虑", "失望", "欣慰",
    "激动", "委屈", "孤独", "温柔", "爱", "喜欢", "讨厌", "担心", "心疼", "惊讶",
)
ACTION_WORDS = (
    "走", "跑", "追", "停", "拿", "放", "推", "拉", "抬", "转身", "坐", "站", "打开",
    "关上", "握", "松开", "冲", "躲", "撞", "抓", "递", "撕", "烧", "砸", "答应",
    "拒绝", "离开", "回来", "决定", "发现", "改变", "取出", "交给", "抢走",
)
CAUSAL_WORDS = ("因此", "于是", "后来", "结果", "只好", "却", "但", "直到", "因为", "所以", "终于")
PAYOFF_WORDS = ("原来", "终于", "真相", "揭开", "兑现", "回到", "再次", "多年后", "其实", "那天")
QUESTION_RE = re.compile(r"[^。！？!?\n]{0,80}[？?]")


def _sentences(text: str) -> list[str]:
    return [m.group(0).strip() for m in SENTENCE_RE.finditer(text or "") if m.group(0).strip()]


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n+", text or "") if p.strip()]


def _narration_rhythm(text: str) -> dict:
    # 排除成对引语，防止短促的问答把叙述句长拉低。跨行未闭合引语仍有误差。
    prose = NARRATION_QUOTES.sub("", text)
    lengths = [len(s.strip()) for s in re.split(r"[。！？；!?]+|\n", prose) if HAN.search(s)]
    n = len(lengths)
    # 以较长的句子为分隔，统计互相独立的短句串，单次急促的场景不计作反复。
    bursts = 0
    run = 0
    for length in lengths:
        run = run + 1 if length <= 10 else 0
        if run == 3:
            bursts += 1
    return {
        "narration_sentences": n,
        "short_bursts": bursts,
        "narration_mean": round(statistics.fmean(lengths), 3) if n >= 12 else None,
        "narration_short": round(sum(x <= 10 for x in lengths) / n, 4) if n >= 12 else None,
        "narration_long": round(sum(x >= 30 for x in lengths) / n, 4) if n >= 12 else None,
    }


def _density(count: int, chars: int) -> float:
    return round(count / max(1, chars) * 1000, 3)


def _count_words(text: str, words: Iterable[str]) -> int:
    return sum((text or "").count(word) for word in words)


def _cv(values: list[int | float]) -> float | None:
    if len(values) < 4:
        return None
    mean = statistics.fmean(values)
    return round(statistics.pstdev(values) / mean, 4) if mean else None


def _entropy(values: Iterable[str]) -> float:
    counts = Counter(values)
    total = sum(counts.values())
    if total <= 1:
        return 0.0
    return round(-sum((n / total) * math.log2(n / total) for n in counts.values()), 4)


def _dialogue(text: str) -> tuple[int, list[str]]:
    quotes = [m.group(1).strip() for m in QUOTE_RE.finditer(text or "")]
    return sum(len(item) for item in quotes), quotes


def _speaker_similarity(quotes: list[str]) -> float:
    """对白声纹趋同的保守信号。

    没有说话人标注时，使用相邻对白的字符 2-gram Jaccard。它不能证明角色
    相同，只在大量对白都高度相似时提示人工复核。
    """
    # 两句重复对白已经足以给出“需要复核”的信号。少于两句没有可比较样本。
    if len(quotes) < 2:
        return 0.0
    def grams(s: str) -> set[str]:
        compact = re.sub(r"\s+", "", s)
        return {compact[i:i + 2] for i in range(max(0, len(compact) - 1))}
    scores = []
    for left, right in zip(quotes, quotes[1:]):
        a, b = grams(left), grams(right)
        if a or b:
            scores.append(len(a & b) / max(1, len(a | b)))
    return round(statistics.fmean(scores), 4) if scores else 0.0


def _window_stagnation(paragraphs: list[str], window: int = 5) -> float:
    """连续窗口的词汇新鲜度低且动作/因果不足时的停滞信号。"""
    if len(paragraphs) < window + 1:
        return 0.0
    scores = []
    for i in range(1, len(paragraphs) - window + 1):
        current = paragraphs[i:i + window]
        chars = set("".join(current))
        prior = set(paragraphs[i - 1])
        novelty = len(chars - prior) / max(1, len(chars))
        action = _count_words("".join(current), ACTION_WORDS)
        causal = _count_words("".join(current), CAUSAL_WORDS)
        scores.append(max(0.0, 1.0 - novelty) * (1.0 if action + causal < 3 else 0.35))
    return round(statistics.fmean(scores), 4) if scores else 0.0


def extract(text: str, *, outline: list[dict] | None = None) -> dict:
    text = str(text or "")
    chars = max(1, len(text))
    sentences = _sentences(text)
    paragraphs = _paragraphs(text)
    dialogue_chars, quotes = _dialogue(text)
    sentence_lengths = [len(s) for s in sentences]
    paragraph_lengths = [len(p) for p in paragraphs]
    similes = _count_words(text, ("仿佛", "彷佛", "宛如", "犹如", "好似", "如同", "像是", "像一", "像在", "像个", "似乎", "仿似"))
    abstract = _count_words(text, ABSTRACT_WORDS)
    adjectives = _count_words(text, ADJ_WORDS)
    emotion = _count_words(text, EMOTION_WORDS)
    action = _count_words(text, ACTION_WORDS)
    causal = _count_words(text, CAUSAL_WORDS)
    questions = len(QUESTION_RE.findall(text))
    template_hits = _count_words(text, TEMPLATE_WORDS)
    sentence_punct = [re.search(r"[。！？!?；]$", s).group(0) if re.search(r"[。！？!?；]$", s) else "其他" for s in sentences]
    paragraph_starts = [p[:4] for p in paragraphs if p]
    repeated_starts = sum(n - 1 for n in Counter(paragraph_starts).values() if n > 1)
    open_questions = questions
    payoffs = _count_words(text, PAYOFF_WORDS)
    outline_result = analyze_outline(outline or []) if outline else None
    return {
        "chars": len(text),
        **_narration_rhythm(text),
        "sentences": len(sentences),
        "paragraphs": len(paragraphs),
        "sentence_mean": round(statistics.fmean(sentence_lengths), 3) if sentence_lengths else 0.0,
        "sentence_cv": _cv(sentence_lengths) or 0.0,
        "short_sentence_ratio": round(sum(n <= 8 for n in sentence_lengths) / max(1, len(sentence_lengths)), 4),
        "long_sentence_ratio": round(sum(n >= 40 for n in sentence_lengths) / max(1, len(sentence_lengths)), 4),
        "paragraph_cv": _cv(paragraph_lengths) or 0.0,
        "punctuation_entropy": _entropy(sentence_punct),
        "dialogue_ratio": round(dialogue_chars / chars, 4),
        "dialogue_count": len(quotes),
        "speaker_similarity": _speaker_similarity(quotes),
        "simile_per_k": _density(similes, chars),
        "abstract_per_k": _density(abstract, chars),
        "modifier_per_k": _density(adjectives, chars),
        "emotion_per_k": _density(emotion, chars),
        "action_per_k": _density(action, chars),
        "causal_per_k": _density(causal, chars),
        "template_per_k": _density(template_hits, chars),
        "question_per_k": _density(open_questions, chars),
        "payoff_per_k": _density(payoffs, chars),
        "repeated_paragraph_starts": repeated_starts,
        "stagnation_score": _window_stagnation(paragraphs),
        "uplift_tail_ratio": round(sum(bool(re.search(r"(意义|代价|命运|这才是|归根结底)[^。！？\n]{0,15}[。！？]?$", p)) for p in paragraphs) / max(1, len(paragraphs)), 4),
        "template_hits": {w: text.count(w) for w in TEMPLATE_WORDS if text.count(w)},
        "simile_examples": [text[max(0, m.start() - 18):m.end() + 18] for m in SIMILE_RE.finditer(text)][:8],
        "outline": outline_result,
    }


def analyze_outline(units: list[dict]) -> dict:
    """分析大纲是否只换场景、缺少目标和后果。

    每个单元可包含 goal/conflict/decision/consequence/location/status_change/
    hook/payoff。缺省字段不会伪造通过，只会降低置信度。
    """
    rows = [u for u in units if isinstance(u, dict)]
    if not rows:
        return {"units": 0, "score": None, "evidence": []}
    complete = sum(all(str(u.get(k) or "").strip() for k in ("goal", "conflict", "decision", "consequence")) for u in rows)
    changed = sum(bool(u.get("status_change") or u.get("consequence")) for u in rows)
    locations = [str(u.get("location") or "") for u in rows]
    location_only = sum(i and locations[i] == locations[i - 1] and not (u.get("status_change") or u.get("consequence")) for i, u in enumerate(rows))
    hooks = sum(bool(u.get("hook")) for u in rows)
    payoffs = sum(bool(u.get("payoff")) for u in rows)
    score = round((complete / len(rows) * 0.35 + changed / len(rows) * 0.35 + min(1.0, (hooks + payoffs) / max(1, len(rows)) * 2) * 0.3), 4)
    evidence = []
    if complete < len(rows) * 0.6:
        evidence.append("多数剧情单元缺少目标—冲突—决定—后果链")
    if location_only >= max(1, len(rows) // 3):
        evidence.append("连续单元更换场景但状态没有变化")
    if hooks and payoffs == 0:
        evidence.append("有悬念承诺但没有登记兑现")
    return {"units": len(rows), "score": score, "complete_chain_ratio": round(complete / len(rows), 4), "state_change_ratio": round(changed / len(rows), 4), "location_only_units": int(location_only), "hook_count": hooks, "payoff_count": payoffs, "evidence": evidence}
