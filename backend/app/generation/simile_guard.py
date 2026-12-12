"""比喻密度闸门：比喻超出档案上界时，只改含比喻的句子，其余正文逐字保留。

## 为什么单独做（2026-12-03 第 14 章）

第 14 章严格度 71.0，最大单项失分是「比喻密度」1.27（档案中位 0.67、上界 1.67）
只拿到 10 分。节奏校正只调句读，不碰用词，所以这一项永远修不到。
AI 腔规则库里的 `p_simile` 阈值是 8/千字（防 AI 滥用），远高于档案上界，
不会触发；这里按**项目档案自己**的 p90 判定。

## 边界

- 只有密度 **超过档案 p90** 才触发；p90 以内（含只多一个比喻）不动；
- 只改含比喻词的句子，不新增/删除情节与对白；
- 改写后必须降到上界以下、整体严格度不下降、字数/段数/对白量不异常，否则保留原稿。
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

#: 与 `stylometry._METAPHOR` / `ai_flavor_catalog._SIMILE_MARKERS` 同源：
#: 命中这些词才算一次比喻。**必须含单独的「像」**——实测用户指认的
#: 「像在报天气预报」「像站着说话不腰疼」全是单「像」，旧集合只收
#: 「像一/像是/就像」，这些句子既不算密度、也不会进改写样例。
SIMILE_RE = re.compile(r"仿佛|彷佛|宛如|犹如|好似|如同|像")

#: 至少这么多处才值得为它跑一次改写（只多一个比喻是正常写法）。
MIN_HITS = 2

#: 改写接受的整章字数区间（相对原文）。
REWRITE_MIN_RATIO = 0.92
REWRITE_MAX_RATIO = 1.15

#: 提示里最多列出多少句比喻供模型定位。
SAMPLE_LIMIT = 8


def band_strict(vec: dict, bands: dict) -> float:
    """与 `engine._strict_style_score` 同口径：各项到档案中位的相对贴合度。"""
    scores: list[float] = []
    for key, f in bands.items():
        if not isinstance(f, dict):
            continue
        v = vec.get(key)
        p50, p90 = f.get("p50"), f.get("p90")
        if v is None or p50 is None:
            continue
        if p50 <= 0:
            scores.append(100.0 if v <= (p90 or 0) else 0.0)
        else:
            scores.append(max(0.0, 100.0 * (1 - abs(v - p50) / p50)))
    return sum(scores) / len(scores) if scores else 100.0


def simile_check(text: str, bands: dict) -> dict:
    """量比喻密度，并审计「用得不好」的比喻（抽象/陈词/装饰性收尾）。

    密度没超档案上界、但存在质量问题的比喻时，`exceeded` 也为 True——
    用户反馈的不是“比喻太多”，而是“比喻乱七八糟”；只按密度判会全部漏掉。
    """
    from app.generation.metaphor_audit import audit_metaphors
    from app.style import stylometry

    band = bands.get("比喻密度") if isinstance(bands, dict) else None
    vec = stylometry.features(text or "", unit_chars=3000)
    value = vec.get("比喻密度")
    p50 = (band or {}).get("p50")
    p90 = (band or {}).get("p90")
    hits = len(SIMILE_RE.findall(text or ""))
    density_exceeded = bool(
        isinstance(band, dict) and value is not None and p90 is not None
        and hits >= MIN_HITS and float(value) > float(p90)
    )
    bad = audit_metaphors(text or "")
    return {
        "version": "simile-guard-v2",
        "checked": bool(band) or bool(bad["count"]),
        "exceeded": bool(density_exceeded or bad["count"]),
        "reason": (
            "density" if density_exceeded
            else "quality" if bad["count"]
            else ""
        ),
        "density": None if value is None else round(float(value), 3),
        "p50": None if p50 is None else round(float(p50), 3),
        "p90": None if p90 is None else round(float(p90), 3),
        "hits": hits,
        "bad": bad,
        "bad_count": bad["count"],
        "bad_samples": bad["samples"],
        "vec": vec,
    }


def _strip_thinking(text: str) -> str:
    if "<｜end▁of▁thinking｜>" in text:
        return text.rsplit("<｜end▁of▁thinking｜>", 1)[-1].strip()
    return (text or "").strip()


def _simile_samples(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?])", text or "")
    hits = [p.strip() for p in parts if SIMILE_RE.search(p)]
    return hits[:SAMPLE_LIMIT]


def simile_rewrite_once(
    provider,
    text: str,
    check: dict,
    bands: dict,
    max_chars: int | None,
) -> tuple[str, dict]:
    """只改含比喻的句子：能删就删，不能删改成直接描写；不达标保留原稿。"""
    if not check.get("exceeded"):
        return text, {"applied": False, "reason": "比喻密度与质量都在界内"}
    if not text.strip():
        return text, {"applied": False, "reason": "正文为空"}

    from app.generation.metaphor_audit import audit_metaphors
    from app.generation.repetition import analyze_repetition
    from app.style import stylometry
    from app.style.consistency import length_limits

    limit = length_limits(max_chars)
    lo = max(1, int(len(text) * REWRITE_MIN_RATIO))
    hi = min(int(limit["max"]), max(lo + 1, int(len(text) * REWRITE_MAX_RATIO)))
    before_vec = check.get("vec") or {}
    before_strict = band_strict(before_vec, bands)
    before_paras = len(stylometry.paragraphs(text))
    before_dialogue = stylometry.dialogue_char_count(text)
    bad_before = int(check.get("bad_count") or 0)
    p90_raw = check.get("p90")
    has_p90 = isinstance(p90_raw, (int, float)) and float(p90_raw) > 0
    p90 = float(p90_raw or 0)
    target = (
        max(0.0, min(p90 * 0.9, float(check.get("density") or 0) * 0.75))
        if has_p90 else 0.0
    )
    samples = "\n".join(
        f"- {s}" for s in (check.get("bad_samples") or [])
    ) or "\n".join(f"- {s}" for s in _simile_samples(text)) or "（见正文）"

    if bad_before:
        intro = f"""下面这些比喻被判定为“不准确/多余”（共 {bad_before} 句）：
请只改这些句子：

1. **能删就删**；不能删就改成直接的动作、物件或事实描写，**不要换另一个比喻**；
2. 意象对不上（本体和喻体没有共同点）的，直接删掉，不要硬修；
3. 不新增、不删除情节、人物、物件与对白；对白一个字都不要改；
4. 其余句子逐字保留，段落数不变；
5. 整章字数控制在 {lo}–{hi} 字；
6. 只输出完整正文，不要解释，不要标题，不要代码块。"""
    else:
        intro = f"""下面这段正文的比喻密度偏高：每 3000 字 {check.get('density')} 处，
参考上界 {check.get('p90')}（中位 {check.get('p50')}）。请只改含比喻的句子：

1. 把这些句子里的比喻改成直接的动作、物件或事实描写，不要换一个比喻；
2. 不新增、不删除情节、人物、物件与对白；对白一个字都不要改；
3. 其余句子逐字保留，段落数不变；
4. 整章字数控制在 {lo}–{hi} 字；
5. 只输出完整正文，不要解释，不要标题，不要代码块。"""

    user = f"""{intro}

【需要处理的比喻句】
{samples}

【正文】
{text}"""
    system = "你是中文小说编辑，只处理不准确/过密的比喻，不改情节与对白。"

    try:
        prov = provider.variant(thinking_off=True, max_tokens=131072)
    except Exception:  # noqa: BLE001
        prov = provider

    last: dict = {"applied": False, "reason": "未执行"}
    for attempt in (1, 2):
        retry_tail = (
            f"这次必须输出完整正文，字数 {lo}–{hi}；有问题的比喻必须"
            f"从 {bad_before} 句降到 0 句，能删就删。"
            if bad_before else
            f"这次必须输出完整正文，字数 {lo}–{hi}；比喻每 3000 字不超过 {target:.2f} 处。"
        )
        user_try = user if attempt == 1 else user + (
            f"\n\n【重试】上一次输出不合格（{last.get('reason')}）。" + retry_tail)
        try:
            try:
                got = (prov.chat(system, user_try, temperature=0.3) or "").strip()
            except TypeError:
                got = (prov.chat(system, user_try) or "").strip()
        except Exception as exc:  # noqa: BLE001
            last = {"applied": False, "reason": f"调用失败 {type(exc).__name__}"}
            continue

        got = _strip_thinking(got)
        if not got:
            last = {"applied": False, "reason": "空输出"}
            continue
        if len(got) < lo or len(got) > hi:
            last = {"applied": False,
                    "reason": f"字数越界 {len(got)}（允许 {lo}–{hi}）"}
            continue
        after_paras = len(stylometry.paragraphs(got))
        if not (before_paras * 0.9 <= after_paras <= before_paras * 1.1):
            last = {"applied": False,
                    "reason": f"段数变化过大 {before_paras} → {after_paras}"}
            continue
        if stylometry.dialogue_char_count(got) < before_dialogue * 0.9:
            last = {"applied": False, "reason": "对白被删减"}
            continue
        if not analyze_repetition(got).metrics.ends_complete:
            last = {"applied": False, "reason": "改写稿疑似未收尾"}
            continue

        after_vec = stylometry.features(got, unit_chars=3000)
        after_density = float(after_vec.get("比喻密度") or 0.0)
        after_bad = int(audit_metaphors(got)["count"])
        if bad_before and after_bad >= bad_before:
            last = {"applied": False,
                    "reason": f"有问题的比喻没有减少（{bad_before} → {after_bad}）"}
            continue
        if has_p90 and after_density > max(p90 * 0.95, target * 1.05):
            last = {"applied": False,
                    "reason": f"比喻密度仍偏高 {after_density:.2f}（目标 ≤{target:.2f}）"}
            continue
        after_strict = band_strict(after_vec, bands)
        # 质量修正优先：删掉一个坏比喻本来就会让「整体贴合度」轻微下降，
        # 用 0.5 的旧门槛会把所有有效改写都拒掉（实测 76.2 → 72.0）。
        allowed_drop = 5.0 if bad_before else 0.5
        if after_strict < before_strict - allowed_drop:
            last = {"applied": False,
                    "reason": f"整体贴合度下降 {before_strict:.1f} → {after_strict:.1f}"}
            continue

        logger.info(
            "比喻改写采纳：密度 %.2f → %.2f，问题比喻 %d → %d，整体 %.1f → %.1f（第 %s 次尝试）",
            float(check.get("density") or 0), after_density,
            bad_before, after_bad, before_strict, after_strict, attempt)
        return got, {
            "applied": True,
            "attempt": attempt,
            "before_density": check.get("density"),
            "after_density": round(after_density, 3),
            "before_bad": bad_before,
            "after_bad": after_bad,
            "before_strict": round(before_strict, 1),
            "after_strict": round(after_strict, 1),
        }
    return text, last
