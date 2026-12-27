"""作者性 shadow 指标（Round 9 P0）：只报告，不阻断、不自动改写、零 LLM。

五项指标（顺序固定）：

1. ``recap_restatement``     前情重述
2. ``setting_label_repetition`` 设定标签复读
3. ``ending_summary_uplift`` 章末总结 / 升华
4. ``rhythm_uniformity``     段落 / 句长均匀度（结构提示）
5. ``pov_exposition``        视角越界 / 全知解释（+ 已确认 POV 注意点覆盖）

## 纪律

- 纯确定性/半确定性统计与规则；**不调用模型、不写库、不改正文**；
- 每条结果：稳定 ID、原文证据（quote + 位置）、置信度、是否需要人工确认、豁免提示、局部建议；
- 阈值是保守起点（见 P0 规格 §3），不是“AI 作者身份”判定；
- 复用既有实现：``ai_flavor_catalog`` 的段尾升华/判断词/段长 CV，
  ``features.extract`` 的句长 CV 等，``narrative_signals`` 的主题明示词，
  ``replay_guard.scene_replay_check`` 的开头复述真机阈值；
- 语义判断（旧意象新义、对白是否改变关系、闲笔是否偏爱、留白是否故意）**不自动判**。
"""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai_detection import features as feature_mod
from app.authoriality.contract import _scope_matches, build_effective, normalize_chapter
from app.generation import ai_flavor_catalog as flavor_catalog
from app.generation import narrative_signals
from app.generation.replay_guard import scene_replay_check
from app.models import AuthorialContract, Generation, Project, StoryCard

SCHEMA_VERSION = 1
MODE = "shadow"
BLOCKING = False
MAX_EVIDENCE = 5
MAX_QUOTE_CHARS = 240

METRIC_LABELS: dict[str, str] = {
    "recap_restatement": "前情重述",
    "setting_label_repetition": "设定标签复读",
    "ending_summary_uplift": "章末总结 / 升华",
    "rhythm_uniformity": "段落 / 句长均匀度",
    "pov_exposition": "视角越界 / 全知解释",
}
METRIC_ORDER: tuple[str, ...] = tuple(METRIC_LABELS)

STATUSES = ("clear", "watch", "flagged", "insufficient_data")

SHADOW_DISCLAIMER = (
    "影子报告只根据确定性/半确定性文本信号给出原文证据与人工确认提示；"
    "不阻断生成、不自动改写，也不把任何信号或分数当作 AI 作者身份判定。"
)

#: 文本证据的归一化：只保留汉字/字母/数字并转小写（去标点与空白）。
_NON_WORD_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]+")
_SENT_RE = re.compile(r"[^。！？!?；…\n]+[。！？!?；…]*[”」』\"]*")
_QUOTE_SEG_RE = re.compile(r"“[^”]{0,400}”|「[^」]{0,400}」|『[^』]{0,400}』|\"[^\"]{1,400}\"")
_EDGE_PUNCT = " \t\r\n。！？!?…；;，,、\"'“”‘’「」『』"

# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat(timespec="seconds")


def _norm_compact(text: str) -> str:
    return _NON_WORD_RE.sub("", str(text or "")).lower()


def _plain(sentence: str) -> str:
    """去掉首尾标点/引号，供锚定句尾的正则复用（原文 quote 不裁剪）。"""
    return str(sentence or "").strip().strip(_EDGE_PUNCT)


def _clip(text: str, limit: int = MAX_QUOTE_CHARS) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)] + "…"


def _quote_ratio(sentence: str) -> float:
    text = str(sentence or "")
    if not text:
        return 0.0
    quoted = sum(len(match.group(0)) for match in _QUOTE_SEG_RE.finditer(text))
    return min(1.0, quoted / len(text))


def _is_dialogue_heavy(sentence: str) -> bool:
    return _quote_ratio(sentence) >= 0.5


def _iter_sentences(text: str) -> list[dict[str, Any]]:
    """按自然段 + 句末标点切句；返回 ``{text, paragraph, sentence, location}``。"""
    records: list[dict[str, Any]] = []
    source = str(text or "")
    for p_index, para in enumerate(re.split(r"\n+", source), start=1):
        para = para.strip()
        if not para:
            continue
        s_index = 0
        for match in _SENT_RE.finditer(para):
            raw = match.group(0).strip()
            if not raw:
                continue
            s_index += 1
            records.append(
                {
                    "text": raw,
                    "paragraph": p_index,
                    "sentence": s_index,
                    "location": f"第{p_index}段第{s_index}句",
                }
            )
    return records


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n+", str(text or "")) if p.strip()]


def _narrative_records(text: str) -> list[dict[str, Any]]:
    return [rec for rec in _iter_sentences(text) if not _is_dialogue_heavy(rec["text"])]


def _evidence_id(metric_id: str, quote: str, location: str, note: str = "") -> str:
    digest = hashlib.sha1(
        f"{metric_id}|{quote}|{location}|{note}".encode("utf-8")
    ).hexdigest()[:12]
    return f"ev_{digest}"


def _evidence(
    metric_id: str,
    quote: str,
    *,
    note: str,
    location: str | None = None,
    paragraph: int | None = None,
    sentence: int | None = None,
    **extra: Any,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": _evidence_id(metric_id, quote, location or "", note),
        "quote": _clip(quote),
        "note": note,
    }
    if location is not None:
        item["location"] = location
    if paragraph is not None:
        item["paragraph"] = int(paragraph)
    if sentence is not None:
        item["sentence"] = int(sentence)
    item.update(extra)
    return item


def _metric(
    metric_id: str,
    *,
    kind: str,
    status: str,
    value: float,
    unit: str,
    confidence: float,
    summary: str,
    evidence: list[dict[str, Any]],
    exemptions: list[str],
    suggestion: str,
    signals: dict[str, Any],
    notes: str = "",
) -> dict[str, Any]:
    if status not in STATUSES:
        raise ValueError(f"unknown shadow status {status!r}")
    clean_evidence = [item for item in evidence if isinstance(item, dict)]
    needs = status in ("watch", "flagged") and bool(clean_evidence)
    return {
        "id": metric_id,
        "label": METRIC_LABELS[metric_id],
        "kind": kind,
        "mode": MODE,
        "blocking": BLOCKING,
        "status": status,
        "value": round(float(value), 4),
        "unit": unit,
        "confidence": round(float(confidence), 3),
        "needs_human_confirmation": bool(needs),
        "summary": summary,
        "evidence": clean_evidence[:MAX_EVIDENCE],
        "exemptions": list(exemptions),
        "suggestion": suggestion,
        "signals": signals,
        "notes": notes,
    }


def _prior_label(prior: dict[str, Any], fallback_index: int) -> str:
    segment = prior.get("segment_no", fallback_index)
    label = str(prior.get("chapter_range") or "").strip()
    return f"第{segment}段" + (f"（{label}）" if label else "")


def _prior_compacts(prior_chapters: list[dict[str, Any]] | None, limit: int) -> list[dict[str, Any]]:
    rows = [p for p in (prior_chapters or []) if isinstance(p, dict) and str(p.get("text") or "").strip()]
    return rows[-limit:]


# ---------------------------------------------------------------------------
# 指标 1：前情重述
# ---------------------------------------------------------------------------

_RECAP_GRAM = 10
_RECAP_MIN_SENTENCE = 16
_RECAP_STRONG_RUN = 12
_RECAP_ALT_MATCHED = 14
_RECAP_ALT_COVERAGE = 0.35
_RECAP_FLAG_RATE = 0.06


def _longest_true_run(flags: list[bool]) -> int:
    best = run = 0
    for flag in flags:
        run = run + 1 if flag else 0
        if run > best:
            best = run
    return best


def _recap_metric(
    text: str, prior_chapters: list[dict[str, Any]] | None
) -> dict[str, Any]:
    priors = _prior_compacts(prior_chapters, 3)
    exemptions = [
        "有意的回环、角色复述/对质、引用前文原句（誓词、信笺、口头禅）会同样命中。",
        "必要的上一章回顾体/前情提要段可能是有意安排；纯对白复述不在本指标自动判断。",
    ]
    if not priors:
        return _metric(
            "recap_restatement",
            kind="deterministic",
            status="insufficient_data",
            value=0.0,
            unit="rate",
            confidence=0.0,
            summary="没有可比对的前序章节，不判断前情重述。",
            evidence=[],
            exemptions=exemptions,
            suggestion="无需处理；首次开篇或缺少前序正文时本条不计算。",
            signals={
                "prior_segments": [],
                "restated_sentences": 0,
                "narrative_sentences": 0,
                "restated_chars": 0,
                "narrative_chars": 0,
                "opening_replay": {"checked": False, "replay": False},
            },
            notes="仅与同项目最近 3 个前序章节比较；不把对白为主的句子当作前情交代。",
        )

    prior_meta: list[dict[str, Any]] = []
    for index, prior in enumerate(priors):
        compact = _norm_compact(prior.get("text") or "")
        grams = {compact[i : i + _RECAP_GRAM] for i in range(max(0, len(compact) - _RECAP_GRAM + 1))}
        prior_meta.append(
            {
                "index": index,
                "segment_no": prior.get("segment_no"),
                "chapter_range": prior.get("chapter_range"),
                "label": _prior_label(prior, index + 1),
                "grams": grams,
            }
        )

    all_records = _iter_sentences(text)
    narrative = [rec for rec in all_records if not _is_dialogue_heavy(rec["text"])]
    if not narrative:
        return _metric(
            "recap_restatement",
            kind="deterministic",
            status="insufficient_data",
            value=0.0,
            unit="rate",
            confidence=0.0,
            summary="正文没有可用于比对的前情叙述句（可能全为对白或正文为空）。",
            evidence=[],
            exemptions=exemptions,
            suggestion="无需处理；对白占满的正文不按本条判断。",
            signals={
                "prior_segments": [p["segment_no"] for p in prior_meta],
                "restated_sentences": 0,
                "narrative_sentences": 0,
                "restated_chars": 0,
                "narrative_chars": 0,
                "opening_replay": {"checked": False, "replay": False},
            },
            notes="对白为主的句子被排除；纯对白复述需要人工判断。",
        )

    narrative_chars = sum(len(rec["text"]) for rec in narrative)
    restated_chars = 0
    hits: list[dict[str, Any]] = []
    max_longest = 0
    for rec in narrative:
        compact = _norm_compact(rec["text"])
        if len(compact) < _RECAP_MIN_SENTENCE:
            continue
        best: dict[str, Any] | None = None
        for prior in prior_meta:
            grams = prior["grams"]
            covered = [False] * len(compact)
            if grams:
                for i in range(0, len(compact) - _RECAP_GRAM + 1):
                    if compact[i : i + _RECAP_GRAM] in grams:
                        for pos in range(i, i + _RECAP_GRAM):
                            covered[pos] = True
            matched = sum(1 for flag in covered if flag)
            longest = _longest_true_run(covered)
            coverage = matched / len(compact)
            is_hit = longest >= _RECAP_STRONG_RUN or (
                matched >= _RECAP_ALT_MATCHED and coverage >= _RECAP_ALT_COVERAGE
            )
            if not is_hit:
                continue
            candidate = {
                "prior": prior,
                "matched": matched,
                "longest": longest,
                "coverage": coverage,
            }
            if best is None or (candidate["longest"], candidate["matched"]) > (
                best["longest"],
                best["matched"],
            ):
                best = candidate
        if best is None:
            continue
        restated_chars += len(rec["text"])
        max_longest = max(max_longest, int(best["longest"]))
        hits.append({"record": rec, **best})

    evidence: list[dict[str, Any]] = []
    for hit in hits:
        rec = hit["record"]
        prior = hit["prior"]
        evidence.append(
            _evidence(
                "recap_restatement",
                rec["text"],
                note=(
                    f"与前序{prior['label']}有连续 {hit['longest']} 字重叠"
                    f"（覆盖 {hit['coverage']:.0%}，共 {hit['matched']} 字重合）；"
                    "像在重述已写过的前情。"
                ),
                location=rec["location"],
                paragraph=rec["paragraph"],
                sentence=rec["sentence"],
                matched_prior_segment=prior["segment_no"],
                overlap_chars=hit["matched"],
                longest_run=hit["longest"],
            )
        )

    replay_info: dict[str, Any] = {"checked": False, "replay": False}
    try:
        replay = scene_replay_check(text, [p.get("text") or "" for p in priors])
        against = replay.get("against")
        against_segment = None
        if isinstance(against, int) and 0 <= against < len(prior_meta):
            against_segment = prior_meta[against]["segment_no"]
        replay_info = {
            "checked": bool(replay.get("checked")),
            "replay": bool(replay.get("replay")),
            "hits": int(replay.get("hits") or 0),
            "coverage": float(replay.get("coverage") or 0.0),
            "strong_hits": int(replay.get("strong_hits") or 0),
            "against_segment_no": against_segment,
        }
        if replay.get("replay") and len(evidence) < MAX_EVIDENCE:
            sample_rec = narrative[0]
            samples = [str(s) for s in (replay.get("samples") or []) if str(s)]
            evidence.append(
                _evidence(
                    "recap_restatement",
                    sample_rec["text"],
                    note=(
                        "开头与前序章节共享大段复述片段（replay_guard 命中："
                        + f"共享 {replay_info['hits']} 个 8 字片段、覆盖率 {replay_info['coverage']:.1%}"
                        + (f"；样例：{('、'.join(samples[:3]))[:80]}" if samples else "")
                        + "）。"
                    ),
                    location=sample_rec["location"],
                    paragraph=sample_rec["paragraph"],
                    sentence=sample_rec["sentence"],
                    source="opening_replay",
                )
            )
    except Exception as exc:  # noqa: BLE001 —— 影子报告不能因辅助检查异常中断
        replay_info = {"checked": False, "replay": False, "error": type(exc).__name__}

    rate = restated_chars / narrative_chars if narrative_chars else 0.0
    hit_count = len(hits)
    replay_flagged = bool(replay_info.get("replay"))
    if hit_count == 0 and not replay_flagged:
        status = "clear"
        confidence = 0.70
        summary = "未发现与前序章节大段重合的前情重述句。"
        suggestion = "未发现需要局部处理的复述；保持从新时刻/新动作起笔即可。"
    else:
        if hit_count >= 2 or rate >= _RECAP_FLAG_RATE or (
            replay_flagged and int(replay_info.get("strong_hits") or 0) >= 3
        ):
            status = "flagged"
        else:
            status = "watch"
        strong = max_longest >= 16 or rate >= 0.12 or (
            replay_flagged and int(replay_info.get("strong_hits") or 0) >= 3
        )
        confidence = 0.86 if strong else 0.72
        summary = (
            f"发现 {hit_count} 句与前情大段重合（占比 {rate:.1%}）"
            + ("；开头另有场景复述信号。" if replay_flagged else "。")
        )
        suggestion = (
            "删去与前文重合的前情交代，直接从本章新发生的动作/对白起笔；"
            "如果此处是人物有意重提或引用原文，请人工确认后保留并写进作者性合约。"
        )

    return _metric(
        "recap_restatement",
        kind="deterministic",
        status=status,
        value=rate,
        unit="rate",
        confidence=confidence,
        summary=summary,
        evidence=evidence,
        exemptions=exemptions,
        suggestion=suggestion,
        signals={
            "prior_segments": [p["segment_no"] for p in prior_meta],
            "restated_sentences": hit_count,
            "narrative_sentences": len(narrative),
            "restated_chars": restated_chars,
            "narrative_chars": narrative_chars,
            "max_longest_run": max_longest,
            "opening_replay": replay_info,
        },
        notes="仅与最近 3 个前序章节比对；10 字片段连续覆盖 ≥12 字，或覆盖 ≥35% 且 ≥14 字匹配才计入。",
    )


# ---------------------------------------------------------------------------
# 指标 2：设定标签复读
# ---------------------------------------------------------------------------

_PLOT_BIBLE_LABEL_KEYS = (
    "role",
    "identity",
    "personality",
    "motivation",
    "appearance",
    "speech",
    "taboo",
    "background",
    "occupation",
    "title",
)
_CARD_SKIP_FIELDS = frozenset(
    {
        "sample_lines",
        "known_facts",
        "forbidden_knowledge",
        "belief",
        "current_goal",
        "first_appearance",
    }
)
_LABEL_STOP_RE = re.compile(
    r"(?:他|她|它|我|你|他们|她们|我们|你们|自己|别人|大家|有人|没人|什么|怎么|这样|那样|"
    r"这个|那个|这些|那些|一个|一位|一种|一些|身边|事情|东西|时候|地方|问题|样子|感觉|"
    r"似乎|也许|大概|可能|应该|可以|需要|不是|没有|已经|正在|因为|所以|但是|如果)"
)
_LABEL_LEAD_VERB_RE = re.compile(
    r"^(?:想要|想|希望|害怕|怕|为了|试图|打算|决心|一直|总想|只想|要|去|守住|查清|摆脱|"
    r"保护|找到|成为|查出|弄清|逃离|寻找|等待|复仇|证明)"
)
_LABEL_SPLIT_RE = re.compile(r"[，。；;、！？!?,\n\r/]+")
_LABEL_EDGE = " \t:：-—()（）[]【】“”\"'‘’「」『』"
_ASSERTIVE_RE = re.compile(
    r"(身为|作为|是个|是一名|是一位|向来|一向|素来|从来|总是|一贯|天生|生来|"
    r"出了名的?|有名的?|众所周知|谁都知道|大家都知道|人人都知道|性子|性格|脾气|"
    r"骨子里|最怕|最恨|最爱|只想|一心想|不过是个|无非是|不过是|就是|怕的是|"
    r"担心的是|放不下|原本就是|本来就是|天生就是|就是这样|就是这么|一向如此|"
    r"向来如此|是)"
)
_SETTING_FLAG_RATE = 0.10


def _label_candidates(value: Any, *, source: str) -> list[dict[str, str]]:
    """把一个设定字段值拆成 3–28 字候选标签（按标点、『的』与常见动机引导词）。"""
    raw = str(value or "").strip()
    if not raw:
        return []
    variants: list[str] = []
    for chunk in _LABEL_SPLIT_RE.split(raw):
        chunk = chunk.strip(_LABEL_EDGE)
        if not chunk:
            continue
        variants.append(chunk)
        if "的" in chunk:
            variants.extend(part.strip(_LABEL_EDGE) for part in chunk.split("的") if part.strip())
    out: list[dict[str, str]] = []
    for candidate in variants:
        candidate = candidate.strip(_LABEL_EDGE)
        if not candidate:
            continue
        forms = [candidate]
        stripped = _LABEL_LEAD_VERB_RE.sub("", candidate).strip(_LABEL_EDGE)
        if stripped and stripped != candidate:
            forms.append(stripped)
        for form in forms:
            if len(form) < 3 or len(form) > 28:
                continue
            if _LABEL_STOP_RE.search(form):
                continue
            norm = _norm_compact(form)
            if len(norm) < 3:
                continue
            out.append({"label": form, "norm": norm, "source": source})
    return out


def _obj_get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def collect_setting_labels(project: Any, story_cards: Iterable[Any] | None) -> list[dict[str, str]]:
    """只读收集可核对的设定标签：plot_bible 人物 + 启用中的 StoryCard 字段。

    不读正文；只用于“标签是否被反复解释”的比对。返回去重后的
    ``[{label, norm, source}]``（最多 160 条）。
    """
    found: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_value(value: Any, source: str) -> None:
        if not isinstance(value, str):
            return
        for item in _label_candidates(value, source=source):
            if item["norm"] in seen:
                continue
            seen.add(item["norm"])
            found.append(item)
            if len(found) >= 160:
                return

    bible = getattr(project, "plot_bible", None)
    if isinstance(bible, dict):
        characters = bible.get("characters")
        if isinstance(characters, list):
            for index, char in enumerate(characters):
                if not isinstance(char, dict):
                    continue
                name = str(char.get("name") or f"#{index + 1}").strip()
                for key in _PLOT_BIBLE_LABEL_KEYS:
                    add_value(char.get(key), f"plot_bible.characters[{name}].{key}")
                    if len(found) >= 160:
                        break

    for card in story_cards or []:
        if len(found) >= 160:
            break
        if not bool(_obj_get(card, "enabled", True)):
            continue
        kind = str(_obj_get(card, "kind", "") or "")
        title = str(_obj_get(card, "title", "") or "").strip()
        fields = _obj_get(card, "fields", None)
        if not isinstance(fields, dict):
            continue
        for key, value in fields.items():
            if len(found) >= 160:
                break
            if str(key) in _CARD_SKIP_FIELDS or not isinstance(value, str):
                continue
            add_value(value, f"story_card:{kind}:{title}.{key}")
    return found


def _setting_metric(
    text: str,
    prior_chapters: list[dict[str, Any]] | None,
    setting_labels: list[dict[str, Any] | str] | None,
) -> dict[str, Any]:
    exemptions = [
        "角色首次出场的必要身份/性格交代、类型文惯例会天然贴近标签；首次单次出现不判。",
        "不可靠叙述、角色口头禅或设定本身就是谜题需要复述时可能命中，必须人工确认。",
    ]
    labels: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in setting_labels or []:
        if isinstance(item, str):
            raw, source = item, "setting"
        elif isinstance(item, dict):
            raw, source = item.get("label"), str(item.get("source") or "setting")
        else:
            continue
        norm = _norm_compact(str(raw or ""))
        if len(norm) < 3 or norm in seen:
            continue
        seen.add(norm)
        labels.append({"label": str(raw).strip(), "norm": norm, "source": source})
    labels.sort(key=lambda item: len(item["norm"]), reverse=True)
    labels = labels[:160]

    if not labels:
        return _metric(
            "setting_label_repetition",
            kind="deterministic",
            status="insufficient_data",
            value=0.0,
            unit="rate",
            confidence=0.0,
            summary="未在剧情圣经/设定卡中找到可核对的设定标签，不判断标签复读。",
            evidence=[],
            exemptions=exemptions,
            suggestion="无需处理；补充人物/设定卡后可再计算。",
            signals={
                "labels_checked": 0,
                "established_labels": 0,
                "flagged_sentences": 0,
                "narrative_sentences": 0,
                "restated_chars": 0,
                "narrative_chars": 0,
                "hits_by_label": {},
            },
            notes="标签只来自 plot_bible.characters 与已启用 StoryCard 的静态设定字段；不读正文来反推设定。",
        )

    priors = _prior_compacts(prior_chapters, 5)
    prior_compact_rows = [
        {
            "segment_no": p.get("segment_no", index + 1),
            "chapter_range": p.get("chapter_range"),
            "compact": _norm_compact(p.get("text") or ""),
        }
        for index, p in enumerate(priors)
    ]
    narrative = _narrative_records(text)
    if not narrative:
        return _metric(
            "setting_label_repetition",
            kind="deterministic",
            status="insufficient_data",
            value=0.0,
            unit="rate",
            confidence=0.0,
            summary="正文没有可用于比对的叙述句（可能全为对白或正文为空）。",
            evidence=[],
            exemptions=exemptions,
            suggestion="无需处理；对白占满的正文不按本条判断。",
            signals={
                "labels_checked": len(labels),
                "established_labels": 0,
                "flagged_sentences": 0,
                "narrative_sentences": 0,
                "restated_chars": 0,
                "narrative_chars": 0,
                "hits_by_label": {},
            },
            notes="对白为主的句子被排除；纯对白中的标签复读需要人工判断。",
        )

    narrative_chars = sum(len(rec["text"]) for rec in narrative)
    records_compact = [_norm_compact(rec["text"]) for rec in narrative]
    current_counts = {
        label["norm"]: sum(1 for compact in records_compact if label["norm"] in compact)
        for label in labels
    }
    established_labels = 0
    prior_established_norms: set[str] = set()
    for label in labels:
        if any(label["norm"] in row["compact"] for row in prior_compact_rows):
            established_labels += 1
            prior_established_norms.add(label["norm"])

    seen_occurrence: dict[str, int] = {}
    flagged_chars = 0
    hits: list[dict[str, Any]] = []
    hits_by_label: dict[str, int] = {}
    for rec, compact in zip(narrative, records_compact):
        matches = [label for label in labels if label["norm"] in compact]
        if not matches:
            continue
        matched = max(matches, key=lambda item: len(item["norm"]))
        label = matched["label"]
        norm = matched["norm"]
        seen_occurrence[norm] = seen_occurrence.get(norm, 0) + 1
        occurrence_no = seen_occurrence[norm]
        prior_row: dict[str, Any] | None = None
        for row in reversed(prior_compact_rows):
            if norm in row["compact"]:
                prior_row = row
                break
        if prior_row is not None:
            established_by = "prior_chapter"
            qualifies = True
        elif current_counts.get(norm, 0) >= 2 and occurrence_no >= 2:
            established_by = "repeated_in_chapter"
            qualifies = True
        else:
            qualifies = False
            established_by = ""
        cue_match = _ASSERTIVE_RE.search(compact)
        if not qualifies or cue_match is None:
            continue
        flagged_chars += len(rec["text"])
        hits_by_label[label] = hits_by_label.get(label, 0) + 1
        prior_note = (
            f"前序第{prior_row['segment_no']}段已出现该设定标签"
            if prior_row is not None
            else "本章叙述中已重复出现该设定标签"
        )
        hits.append(
            {
                "record": rec,
                "label": label,
                "norm": norm,
                "established_by": established_by,
                "occurrence_no": occurrence_no,
                "cue": cue_match.group(0),
                "prior_segment": prior_row["segment_no"] if prior_row else None,
                "note": prior_note,
            }
        )

    evidence = [
        _evidence(
            "setting_label_repetition",
            hit["record"]["text"],
            note=(
                f"命中设定标签「{hit['label']}」：{hit['note']}，本句又用断言句"
                f"（「{hit['cue']}」）把它当作特征解释；当前是本章第 {hit['occurrence_no']} 次提到该标签。"
            ),
            location=hit["record"]["location"],
            paragraph=hit["record"]["paragraph"],
            sentence=hit["record"]["sentence"],
            matched_label=hit["label"],
            established_by=hit["established_by"],
            occurrence_no=hit["occurrence_no"],
            prior_segment=hit["prior_segment"],
            assertive_cue=hit["cue"],
        )
        for hit in hits
    ]
    rate = flagged_chars / narrative_chars if narrative_chars else 0.0
    hit_count = len(hits)
    if hit_count == 0:
        status = "clear"
        confidence = 0.68
        summary = f"未发现对已知设定标签的断言式重复解释（核对标签 {len(labels)} 个）。"
        suggestion = "未发现需要局部处理的标签复读；让设定继续通过动作与后果出现即可。"
    else:
        if hit_count >= 2 or rate >= _SETTING_FLAG_RATE:
            status = "flagged"
        else:
            status = "watch"
        confidence = max(
            0.78 if hit["established_by"] == "prior_chapter" else 0.64 for hit in hits
        )
        labels_text = "、".join(f"「{key}」" for key in list(hits_by_label)[:3])
        summary = (
            f"发现 {hit_count} 句用断言方式复述已知设定标签（{labels_text}，占比 {rate:.1%}）；"
            "像在反复贴标签而不是让设定在动作里出现。"
        )
        suggestion = (
            "删掉复述设定标签的解释句，改用具体动作、物件或他人反应体现；"
            "若确为首次必要说明或有意重复的母题，请人工确认保留。"
        )

    return _metric(
        "setting_label_repetition",
        kind="deterministic",
        status=status,
        value=rate,
        unit="rate",
        confidence=confidence,
        summary=summary,
        evidence=evidence,
        exemptions=exemptions,
        suggestion=suggestion,
        signals={
            "labels_checked": len(labels),
            "established_labels": established_labels,
            "flagged_sentences": hit_count,
            "narrative_sentences": len(narrative),
            "restated_chars": flagged_chars,
            "narrative_chars": narrative_chars,
            "hits_by_label": hits_by_label,
        },
        notes="只核对 plot_bible / StoryCard 的静态设定标签；命中需“前序已出现或本章重复 ≥2 次”+“断言/解释句式”。",
    )


# ---------------------------------------------------------------------------
# 指标 3：章末总结 / 升华
# ---------------------------------------------------------------------------

_FUTURE_CLOSURE_RE = re.compile(
    r"(?:从这一刻起|从此以后|从此|这一夜|那一夜|这一天|那一天|多年以后|往后的日子)"
    r"[^。！？\n]{0,16}(?:注定|再也|不再|不同|改变|无人入眠|开始|结束)"
)
_THESIS_RE = re.compile(
    r"(?:什么才是|所谓的|真正的)[^。！？\n]{0,12}(?:意义|代价|成长|爱|勇气|答案|自由|孤独)"
)
_ABSTRACT_POOL: tuple[str, ...] = tuple(
    dict.fromkeys(
        list(getattr(feature_mod, "ABSTRACT_WORDS", ()) or ())
        + list(getattr(narrative_signals, "_ABSTRACT_NOUNS", ()) or ())
    )
)
_ENDING_MIN_CHARS = 120
_ENDING_MIN_PARAGRAPHS = 2


def _ending_signals(plain: str) -> list[str]:
    signals: list[str] = []
    if flavor_catalog._UPLIFT_TAIL.search(plain):  # noqa: SLF001 —— 复用既有段尾升华词表
        signals.append("uplift_tail")
    abstract = next((word for word in _ABSTRACT_POOL if word in plain), None)
    judge_hits = [
        match.group(0)
        for match in flavor_catalog._JUDGE_MARKERS.finditer(plain)  # noqa: SLF001
        if match.group(0) not in ("说明", "表明")
    ]
    theme_hit = bool(narrative_signals._THEME_RE.search(plain))  # noqa: SLF001
    if abstract and (theme_hit or judge_hits):
        signals.append("theme_conclusion")
    if _FUTURE_CLOSURE_RE.search(plain):
        signals.append("future_closure")
    if _THESIS_RE.search(plain):
        signals.append("explicit_thesis")
    return signals


def _ending_metric(text: str, chapter_policy: dict[str, Any] | None = None) -> dict[str, Any]:
    exemptions = [
        "作者有意的反讽、主题回环、结尾引文/书信收束会同样命中；需人工确认。",
        "类型文的章节体裁惯例、终章/高潮的集中收束可能有意升华；不要自动删改。",
    ]
    context = {
        "chapter_role": (chapter_policy or {}).get("chapter_role", "normal"),
        "closure_level": (chapter_policy or {}).get("closure_level", "medium"),
    }
    source = str(text or "")
    paragraphs = _paragraphs(source)
    if len(source.strip()) < _ENDING_MIN_CHARS or not paragraphs:
        return _metric(
            "ending_summary_uplift",
            kind="deterministic",
            status="insufficient_data",
            value=0.0,
            unit="rate",
            confidence=0.0,
            summary="正文过短，不判断章末是否总结/升华。",
            evidence=[],
            exemptions=exemptions,
            suggestion="无需处理；样本不足。",
            signals={
                "flagged_sentences": 0,
                "ending_sentences": 0,
                "ending_paragraphs": [],
                "final_sentence_flagged": False,
                **context,
            },
            notes=f"少于 {_ENDING_MIN_CHARS} 字的正文不计算（避免把短诗/提纲误判）。",
        )

    last_para_no = len(paragraphs)
    ending_para_numbers = [last_para_no - 1, last_para_no] if last_para_no >= 2 else [last_para_no]
    ending_narrative = [
        rec for rec in _narrative_records(source) if rec["paragraph"] in ending_para_numbers
    ]
    if not ending_narrative:
        return _metric(
            "ending_summary_uplift",
            kind="deterministic",
            status="insufficient_data",
            value=0.0,
            unit="rate",
            confidence=0.0,
            summary="结尾以对白为主（或没有叙述句），不判断叙述者是否总结/升华。",
            evidence=[],
            exemptions=exemptions,
            suggestion="无需处理；对白收尾不按本条自动判断。",
            signals={
                "flagged_sentences": 0,
                "ending_sentences": 0,
                "ending_paragraphs": ending_para_numbers,
                "final_sentence_flagged": False,
                **context,
            },
            notes="仅检查正文最后 2 个自然段的叙述句。",
        )

    hits: list[dict[str, Any]] = []
    for rec in ending_narrative:
        signals = _ending_signals(_plain(rec["text"]))
        if signals:
            hits.append({"record": rec, "signals": signals})
    flagged_para_numbers = {hit["record"]["paragraph"] for hit in hits}
    final_paragraph_records = [r for r in ending_narrative if r["paragraph"] == last_para_no]
    final_record = final_paragraph_records[-1] if final_paragraph_records else None
    final_flagged = bool(
        final_record is not None
        and any(
            hit["record"]["paragraph"] == final_record["paragraph"]
            and hit["record"]["sentence"] == final_record["sentence"]
            for hit in hits
        )
    )
    hit_count = len(hits)
    ending_sentences = len(ending_narrative)
    rate = hit_count / ending_sentences if ending_sentences else 0.0

    evidence = [
        _evidence(
            "ending_summary_uplift",
            hit["record"]["text"],
            note=(
                "章末叙述句命中收束/升华信号："
                + "、".join(hit["signals"])
                + (
                    "；这是最后一段的收尾句。"
                    if final_record is not None
                    and hit["record"]["paragraph"] == final_record["paragraph"]
                    and hit["record"]["sentence"] == final_record["sentence"]
                    else "。"
                )
            ),
            location=hit["record"]["location"],
            paragraph=hit["record"]["paragraph"],
            sentence=hit["record"]["sentence"],
            signals=hit["signals"],
        )
        for hit in hits
    ]

    if hit_count == 0:
        status = "clear"
        confidence = 0.70
        summary = "章末叙述未命中总结/升华信号（停在具体动作、物件或对白上）。"
        suggestion = "未发现需要局部处理的收尾；保持现在的落点即可。"
    else:
        if final_flagged or hit_count >= 2:
            status = "flagged"
            confidence = 0.82
        else:
            status = "watch"
            confidence = 0.62
        summary = (
            f"结尾区 {ending_sentences} 句叙述中有 {hit_count} 句命中总结/升华"
            f"（占比 {rate:.1%}）"
            + ("；最后一句已经收束/拔高。" if final_flagged else "。")
        )
        suggestion = (
            "把结尾停在具体动作、物件、对白或不解释的画面上，删去替读者总结的句子；"
            "若确为有意的反讽/主题回环，请人工确认保留并写入作者性合约。"
        )

    return _metric(
        "ending_summary_uplift",
        kind="deterministic",
        status=status,
        value=rate,
        unit="rate",
        confidence=confidence,
        summary=summary,
        evidence=evidence,
        exemptions=exemptions,
        suggestion=suggestion,
        signals={
            "flagged_sentences": hit_count,
            "ending_sentences": ending_sentences,
            "ending_paragraphs": ending_para_numbers,
            "final_sentence_flagged": final_flagged,
            "flagged_paragraphs": sorted(flagged_para_numbers),
            **context,
        },
        notes="只检查正文最后 2 个自然段的叙述句；复用 ai_flavor_catalog 的段尾升华/判断词与 narrative_signals 的主题明示词。",
    )


# ---------------------------------------------------------------------------
# 指标 4：段落 / 句长均匀度
# ---------------------------------------------------------------------------

_RHYTHM_MIN_SENTENCES = 20
_RHYTHM_MIN_PARAGRAPHS = 6
_RHYTHM_MIN_ELIGIBLE_PARAGRAPHS = 5
_RHYTHM_MAX_DIALOGUE = 0.55
_RHYTHM_SENTENCE_CV_LOW = 0.35
_RHYTHM_SENTENCE_CV_STRICT = 0.22
_RHYTHM_PARA_CV_LOW = 0.28  # 与 ai_flavor_catalog `p_para_cv` 既有阈值一致
_RHYTHM_PARA_CV_STRICT = 0.18
_RHYTHM_SENTENCE_CV_REF = 0.60
_RHYTHM_PARA_CV_REF = 0.50
_RHYTHM_STRICT_SENTENCES = 30
_RHYTHM_STRICT_PARAGRAPHS = 8


def _rhythm_metric(text: str) -> dict[str, Any]:
    exemptions = [
        "短篇、大纲体、对白密集推动的章节可能天然句长均匀；对白占比 ≥55% 时本条不判断。",
        "诗歌、蒙太奇、刻意复沓的节奏可能是作者风格；结构统计只提示，不直接判定 AI 味。",
    ]
    stats = feature_mod.extract(text)
    paragraphs = flavor_catalog._paragraphs(text)  # noqa: SLF001
    para_cv, eligible_paragraphs = flavor_catalog._paragraph_cv(paragraphs)  # noqa: SLF001
    sentences = int(stats.get("sentences") or 0)
    paragraph_count = int(stats.get("paragraphs") or 0)
    sentence_cv = float(stats.get("sentence_cv") or 0.0)
    dialogue_ratio = float(stats.get("dialogue_ratio") or 0.0)
    raw_signals = {
        "sentences": sentences,
        "paragraphs": paragraph_count,
        "eligible_paragraphs": int(eligible_paragraphs),
        "sentence_cv": round(sentence_cv, 4),
        "paragraph_cv": round(para_cv, 4) if para_cv is not None else None,
        "dialogue_ratio": round(dialogue_ratio, 4),
        "uniformity_index": 0.0,
        "thresholds": {
            "sentence_cv_low": _RHYTHM_SENTENCE_CV_LOW,
            "sentence_cv_strict": _RHYTHM_SENTENCE_CV_STRICT,
            "paragraph_cv_low": _RHYTHM_PARA_CV_LOW,
            "paragraph_cv_strict": _RHYTHM_PARA_CV_STRICT,
            "min_sentences": _RHYTHM_MIN_SENTENCES,
            "min_eligible_paragraphs": _RHYTHM_MIN_ELIGIBLE_PARAGRAPHS,
            "max_dialogue_ratio": _RHYTHM_MAX_DIALOGUE,
        },
    }

    reasons: list[str] = []
    if sentences < _RHYTHM_MIN_SENTENCES:
        reasons.append(f"句数 {sentences} < {_RHYTHM_MIN_SENTENCES}")
    if para_cv is None or eligible_paragraphs < _RHYTHM_MIN_ELIGIBLE_PARAGRAPHS:
        reasons.append(f"≥10 字的段落 {eligible_paragraphs} < {_RHYTHM_MIN_ELIGIBLE_PARAGRAPHS}")
    if dialogue_ratio >= _RHYTHM_MAX_DIALOGUE:
        reasons.append(f"对白占比 {dialogue_ratio:.0%} ≥ {_RHYTHM_MAX_DIALOGUE:.0%}")
    if reasons:
        return _metric(
            "rhythm_uniformity",
            kind="semi_deterministic",
            status="insufficient_data",
            value=0.0,
            unit="index",
            confidence=0.0,
            summary="样本不足或对白占比过高，不判断节奏均匀度（" + "；".join(reasons) + "）。",
            evidence=[],
            exemptions=exemptions,
            suggestion="无需处理；本条在短章/对白密集章不计算，避免误伤。",
            signals=raw_signals,
            notes="结构统计需要 ≥20 句、≥5 个 ≥10 字段落、对白占比 <55%。",
        )

    assert para_cv is not None
    sentence_term = 1.0 - min(1.0, sentence_cv / _RHYTHM_SENTENCE_CV_REF)
    paragraph_term = 1.0 - min(1.0, para_cv / _RHYTHM_PARA_CV_REF)
    uniformity_index = round(0.5 * sentence_term + 0.5 * paragraph_term, 4)
    raw_signals["uniformity_index"] = uniformity_index
    low_rhythm = (
        sentence_cv < _RHYTHM_SENTENCE_CV_LOW and para_cv < _RHYTHM_PARA_CV_LOW
    )

    evidence: list[dict[str, Any]] = []
    if low_rhythm:
        records = _iter_sentences(text)
        if records:
            shortest = min(records, key=lambda rec: len(rec["text"]))
            longest = max(records, key=lambda rec: len(rec["text"]))
            evidence.append(
                _evidence(
                    "rhythm_uniformity",
                    shortest["text"],
                    note=f"全章最短句（{len(shortest['text'])} 字）——用于对照句长分布是否缺少这种起伏。",
                    location=shortest["location"],
                    paragraph=shortest["paragraph"],
                    sentence=shortest["sentence"],
                )
            )
            if longest["location"] != shortest["location"]:
                evidence.append(
                    _evidence(
                        "rhythm_uniformity",
                        longest["text"],
                        note=f"全章最长句（{len(longest['text'])} 字）。",
                        location=longest["location"],
                        paragraph=longest["paragraph"],
                        sentence=longest["sentence"],
                    )
                )

    strict = (
        sentence_cv < _RHYTHM_SENTENCE_CV_STRICT
        and para_cv < _RHYTHM_PARA_CV_STRICT
        and sentences >= _RHYTHM_STRICT_SENTENCES
        and eligible_paragraphs >= _RHYTHM_STRICT_PARAGRAPHS
    )
    if not low_rhythm:
        status = "clear"
        confidence = 0.65
        summary = (
            f"句长 CV {sentence_cv:.2f}／段长 CV {para_cv:.2f}，未同时落入过均匀阈值"
            "（仅结构统计提示，不代表没有 AI 味）。"
        )
        suggestion = "未发现需要局部处理的节奏信号；保持自然长短句变化即可。"
    else:
        status = "flagged" if strict else "watch"
        confidence = 0.72 if strict else 0.58
        summary = (
            f"句长 CV {sentence_cv:.2f}（<{_RHYTHM_SENTENCE_CV_LOW}）与段长 CV {para_cv:.2f}"
            f"（<{_RHYTHM_PARA_CV_LOW}）同时偏均匀，均匀度指数 {uniformity_index:.2f}；"
            "像是一路等长铺陈，缺少短句/长段起伏。"
        )
        suggestion = (
            "让关键反应落到短句或单句成段，铺陈与因果用较长展开句，并让段落长短有别；"
            "先人工确认这是否是有意风格（诗歌/复沓/短章可能天然均匀）。"
        )

    return _metric(
        "rhythm_uniformity",
        kind="semi_deterministic",
        status=status,
        value=uniformity_index,
        unit="index",
        confidence=confidence,
        summary=summary,
        evidence=evidence,
        exemptions=exemptions,
        suggestion=suggestion,
        signals=raw_signals,
        notes="阈值是保守起点：句长 CV<0.35 且段长 CV<0.28 才提示；需人工盲评校准，不能当作 AI 证据。",
    )


# ---------------------------------------------------------------------------
# 指标 5：POV 越界 / 全知解释
# ---------------------------------------------------------------------------

_OMNISCIENT_CUES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "unknown_to_character",
        re.compile(
            r"(?:他|她|他们|她们)(?:并)?不知道的是|"
            r"(?:他|她|他们|她们)(?:并)?不知道[，,][^。！？\n]{0,18}(?:命运|未来|即将|其实|真正)|"
            r"殊不知|"
            r"(?:他|她|他们|她们)(?:还|并)?不知道[^。！？\n]{0,10}(?:即将|将会|已经|其实)"
        ),
        "叙述者知道角色不知道的事",
    ),
    (
        "nobody_knew",
        re.compile(
            r"(?:谁|没人|没有人|无人)(?:也|都)?(?:没有想到|没料到|不知道|不曾想到|不曾料到)|"
            r"(?:所有人|众人|在场的人)(?:都)?(?:不知道|没想到|以为)"
        ),
        "叙述者替所有人断言未知/想法",
    ),
    (
        "future_narrator",
        re.compile(
            r"(?:多年|许多年|很多年|数年)以后|后来(?:他|她|他们|她们)才(?:知道|明白|意识到)"
        ),
        "叙述者跳进未来/事后总结",
    ),
    (
        "fate_narrator",
        re.compile(
            r"(?:仿佛|似乎)?(?:命运|宿命)(?:早已)?(?:注定|安排)|"
            r"(?:这一切|这一幕|这一刻)(?:，)?(?:仿佛|似乎)?(?:早已)?(?:注定|埋下伏笔)"
        ),
        "叙述者以命运/注定口吻俯视一切",
    ),
)


def _pov_metric(
    text: str,
    contract_entries: list[dict[str, Any]] | None,
    chapter: int,
    chapter_policy: dict[str, Any] | None,
) -> dict[str, Any]:
    exemptions = [
        "全知叙述/多视角/评书体/有意预叙与戏剧反讽可能天然使用这些句式；必须人工确认。",
        "角色原话引用、不可靠叙述、题材惯例（如宿命主题）也可能命中；纯对白句不参与自动判断。",
    ]
    source = str(text or "")
    narrative = _narrative_records(source)
    context = {
        "chapter_role": (chapter_policy or {}).get("chapter_role", "normal"),
        "closure_level": (chapter_policy or {}).get("closure_level", "medium"),
    }
    if not narrative:
        return _metric(
            "pov_exposition",
            kind="semi_deterministic",
            status="insufficient_data",
            value=0.0,
            unit="rate",
            confidence=0.0,
            summary="正文没有可用于检查的叙述句（可能全为对白或正文为空）。",
            evidence=[],
            exemptions=exemptions,
            suggestion="无需处理；对白占满的正文不按本条判断。",
            signals={
                "flagged_sentences": 0,
                "narrative_sentences": 0,
                "flagged_chars": 0,
                "narrative_chars": 0,
                "anchor_total": 0,
                "anchor_matched": 0,
                "anchor_coverage": 0.0,
                "anchor_missing": False,
                "cues_by_type": {},
                **context,
            },
            notes="叙述句=去掉对白占比 ≥50% 的句子；POV 语义是否偏移仍需文学评审/人工确认。",
        )

    narrative_chars = sum(len(rec["text"]) for rec in narrative)
    flagged_chars = 0
    cue_hits: list[dict[str, Any]] = []
    cues_by_type: dict[str, int] = {}
    for rec in narrative:
        plain = _plain(rec["text"])
        matched: list[dict[str, str]] = []
        for code, pattern, label in _OMNISCIENT_CUES:
            match = pattern.search(plain)
            if match:
                matched.append({"cue": code, "label": label, "matched": match.group(0)})
        if not matched:
            continue
        flagged_chars += len(rec["text"])
        for item in matched:
            cues_by_type[item["cue"]] = cues_by_type.get(item["cue"], 0) + 1
        cue_hits.append({"record": rec, "matched": matched})

    evidence: list[dict[str, Any]] = [
        _evidence(
            "pov_exposition",
            hit["record"]["text"],
            note="全知/越界线索："
            + "；".join(f"{item['label']}（「{item['matched']}」）" for item in hit["matched"])
            + "。",
            location=hit["record"]["location"],
            paragraph=hit["record"]["paragraph"],
            sentence=hit["record"]["sentence"],
            cues=[item["cue"] for item in hit["matched"]],
            matched_texts=[item["matched"] for item in hit["matched"]],
        )
        for hit in cue_hits
    ]

    # B. 已确认 POV 注意点覆盖（只查字面锚点；语义改写可能误报，所以置信度低）
    notices = [
        item
        for item in (contract_entries or [])
        if isinstance(item, dict)
        and item.get("kind") == "pov_notice"
        and item.get("status") in ("confirmed", "pinned")
        and _scope_matches(item, chapter)
    ]
    full_compact = _norm_compact(source)
    anchor_rows = []
    for entry in notices:
        anchor = str(entry.get("text") or "").strip()
        norm = _norm_compact(anchor)
        if len(norm) < 2:
            continue
        matched = norm in full_compact
        anchor_rows.append(
            {"id": entry.get("id"), "text": anchor, "matched": matched, "status": entry.get("status")}
        )
    anchor_total = len(anchor_rows)
    anchor_matched = sum(1 for row in anchor_rows if row["matched"])
    anchor_missing = anchor_total > 0 and anchor_matched == 0
    if anchor_missing and len(evidence) < MAX_EVIDENCE:
        for row in anchor_rows[: max(0, MAX_EVIDENCE - len(evidence))]:
            evidence.append(
                _evidence(
                    "pov_exposition",
                    row["text"],
                    note=(
                        "作者已确认的 POV 注意点未在正文中找到字面对应"
                        "（同义改写/代词替换可能误报，请人工核对后确认或修改合约）。"
                    ),
                    location="作者性合约 · pov_notice",
                    source="contract_anchor",
                    entry_id=row["id"],
                )
            )

    rate = flagged_chars / narrative_chars if narrative_chars else 0.0
    cue_count = len(cue_hits)
    if cue_count >= 2:
        status = "flagged"
        confidence = 0.86
    elif cue_count == 1 or anchor_missing:
        status = "watch"
        confidence = 0.76 if cue_count == 1 else 0.45
    else:
        status = "clear"
        confidence = 0.70

    if status == "clear":
        summary = "未发现明确的全知/越界叙述句式"
        summary += "；已确认 POV 注意点均有字面锚点。" if anchor_total and anchor_matched else "。"
        suggestion = "未发现需要局部处理的视角越界；继续保持当前视角可感知的动作、对白与身体反应即可。"
    else:
        parts = []
        if cue_count:
            parts.append(f"发现 {cue_count} 句全知/越界叙述（占比 {rate:.1%}）")
        if anchor_missing:
            parts.append(
                f"已确认的 {anchor_total} 条 POV 注意点在正文中未见字面锚点"
            )
        summary = "；".join(parts) + "；需要人工复核是否是有意全知/同义改写。"
        suggestion = (
            "改成当前 POV 此刻能感知的动作、对白、身体反应或物件细节，删去全知预告与作者代言；"
            "若确为作者确认的全知反讽/多视角段落，请人工确认并写入作者性合约后保留。"
        )

    return _metric(
        "pov_exposition",
        kind="semi_deterministic",
        status=status,
        value=rate,
        unit="rate",
        confidence=confidence,
        summary=summary,
        evidence=evidence,
        exemptions=exemptions,
        suggestion=suggestion,
        signals={
            "flagged_sentences": cue_count,
            "narrative_sentences": len(narrative),
            "flagged_chars": flagged_chars,
            "narrative_chars": narrative_chars,
            "cues_by_type": cues_by_type,
            "anchor_total": anchor_total,
            "anchor_matched": anchor_matched,
            "anchor_coverage": round(anchor_matched / anchor_total, 4) if anchor_total else 0.0,
            "anchor_missing": anchor_missing,
            "anchors": anchor_rows,
            **context,
        },
        notes=(
            "A 文本线索只收明确的全知/预知/命运口吻（不含一般第三人称心理）；"
            "B 只查已确认 pov_notice 的字面覆盖，忽略/误读与语义偏移仍留给文学评审。"
        ),
    )


def analyze_text(
    text: str,
    *,
    prior_chapters: list[dict[str, Any]] | None = None,
    setting_labels: list[dict[str, Any] | str] | None = None,
    contract_entries: list[dict[str, Any]] | None = None,
    chapter_policies: dict[str, Any] | None = None,
    chapter: int = 1,
    contract_revision: int = 0,
) -> dict[str, Any]:
    """纯函数：给正文/前文/设定标签/合约条目，算五项 shadow 指标。

    不读库、不写库、不调模型。`chapter` 为章节键（默认 1）；`prior_chapters`
    按时间正序，元素 ``{segment_no, chapter_range, text}``。
    """
    chapter = normalize_chapter(chapter)
    entries = copy.deepcopy(contract_entries) if isinstance(contract_entries, list) else []
    policies = copy.deepcopy(chapter_policies) if isinstance(chapter_policies, dict) else {}
    effective = build_effective(entries, policies, chapter)
    policy_context = {
        "chapter_role": effective["chapter_role"],
        "closure_level": effective["closure_level"],
        "linger_budget": effective["linger_budget"],
        "focus_count": effective["focus_count"],
        "chapter_policy_source": effective["chapter_policy_source"],
    }
    text = str(text or "")
    metrics = [
        _recap_metric(text, prior_chapters),
        _setting_metric(text, prior_chapters, setting_labels),
        _ending_metric(text, policy_context),
        _rhythm_metric(text),
        _pov_metric(text, entries, chapter, policy_context),
    ]
    summary = {status: 0 for status in STATUSES}
    for metric in metrics:
        summary[metric["status"]] += 1
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": MODE,
        "blocking": BLOCKING,
        "read_only": True,
        "contract_revision": int(contract_revision or 0),
        "chapter": chapter,
        "chapter_policy": policy_context,
        "human_review_required": any(item["needs_human_confirmation"] for item in metrics),
        "summary": summary,
        "metrics": metrics,
        "disclaimer": SHADOW_DISCLAIMER,
    }


# ---------------------------------------------------------------------------
# DB 装配（只读）
# ---------------------------------------------------------------------------


def generation_chapter(generation: Any) -> int:
    """把正文行的章节范围/段号换算为策略键（P0 取首个章号，缺失回退 segment_no）。"""
    label = str(getattr(generation, "chapter_range", None) or "")
    match = re.search(r"第\s*(\d+)\s*章", label)
    if match:
        try:
            chapter = int(match.group(1))
            if 1 <= chapter <= 9999:
                return chapter
        except ValueError:
            pass
    try:
        segment = int(getattr(generation, "segment_no", 1) or 1)
    except (TypeError, ValueError):
        segment = 1
    return max(1, min(9999, segment))


def _prior_chapter_rows(
    db: Session, project_id: int, generation: Any, *, limit: int = 5
) -> list[dict[str, Any]]:
    """取当前段之前、同项目最近至多 5 段的正文（每段取最新一行；按时间正序返回）。"""
    try:
        current_segment = int(generation.segment_no)
    except (TypeError, ValueError):
        return []
    rows = db.scalars(
        select(Generation)
        .where(
            Generation.project_id == project_id,
            Generation.id != generation.id,
            Generation.segment_no < current_segment,
        )
        .order_by(Generation.segment_no.desc(), Generation.id.desc())
    ).all()
    priors: list[dict[str, Any]] = []
    seen_segments: set[int] = set()
    for row in rows:
        if row.segment_no in seen_segments:
            continue
        if not str(row.text or "").strip():
            continue
        seen_segments.add(row.segment_no)
        priors.append(
            {
                "segment_no": row.segment_no,
                "chapter_range": row.chapter_range,
                "text": row.text,
            }
        )
        if len(priors) >= limit:
            break
    priors.reverse()
    return priors


def build_shadow_report(
    db: Session,
    project: Project,
    generation: Generation,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """只读组装：正文行 + 最近前文 + 设定标签 + 合约 → shadow 报告（不写库）。"""
    if generation.project_id != project.id:
        raise ValueError("正文不属于该项目")
    chapter = generation_chapter(generation)
    priors = _prior_chapter_rows(db, project.id, generation)
    cards = db.scalars(
        select(StoryCard)
        .where(StoryCard.project_id == project.id)
        .order_by(StoryCard.sort_order, StoryCard.id)
    ).all()
    labels = collect_setting_labels(project, cards)
    row = db.scalar(
        select(AuthorialContract).where(AuthorialContract.project_id == project.id)
    )
    entries = copy.deepcopy(row.entries) if row is not None and isinstance(row.entries, list) else []
    policies = (
        copy.deepcopy(row.chapter_policies)
        if row is not None and isinstance(row.chapter_policies, dict)
        else {}
    )
    revision = int(row.revision) if row is not None else 0
    report = analyze_text(
        generation.text or "",
        prior_chapters=priors,
        setting_labels=labels,
        contract_entries=entries,
        chapter_policies=policies,
        chapter=chapter,
        contract_revision=revision,
    )
    report.update(
        {
            "project_id": project.id,
            "generation_id": generation.id,
            "segment_no": generation.segment_no,
            "generated_at": _iso(now or _utcnow()),
        }
    )
    report["contract_used"] = {
        "revision": revision,
        "active_entries": sum(
            1
            for item in entries
            if isinstance(item, dict)
            and item.get("status") in ("confirmed", "pinned")
            and _scope_matches(item, chapter)
        ),
        "proposed_entries": sum(
            1 for item in entries if isinstance(item, dict) and item.get("status") == "proposed"
        ),
        "chapter_policy_source": report["chapter_policy"].get("chapter_policy_source", "default"),
    }
    return report


__all__ = [
    "METRIC_LABELS",
    "METRIC_ORDER",
    "MODE",
    "SCHEMA_VERSION",
    "SHADOW_DISCLAIMER",
    "STATUSES",
    "analyze_text",
    "build_shadow_report",
    "collect_setting_labels",
    "generation_chapter",
]
