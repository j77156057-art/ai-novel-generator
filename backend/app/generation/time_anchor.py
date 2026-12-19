"""跨章时间锚点闸门：本章开头的时间表述不能倒退，也不能与章纲冲突。

## 为什么需要（2026-12-03 第 12 章真机）

第 11 章开头是「第七天一早」，第 12 章却从「第二天上午九点」起笔，
同段还写「你昨晚上说」——上一章的早晨对话被当成了昨晚。时间锚点是
读者最容易出戏的地方，但现有闸门（复述/结构/时代）都不看「第几天」。

## 两道判据

1. 章纲给了绝对时间（如「第七天上午」）：开头若写相对时间（第二天/次日）
   或写了别的绝对天数，判冲突；
2. 章纲没给绝对时间：开头绝对天数 **小于** 上一章的天数，判冲突。

只改**开头几段**的时间表述，其余正文逐字保留；改写不达标一律保留原稿。
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

#: 只看开头这么多字找时间锚点。400 字约覆盖前 3 个自然段——章首不再强制
#: 第一段写时间，锚点允许出现在第二三段。
OPENING_CHARS = 400

#: 改写窗口：从开头累计到这么多字（至少 2 段、最多 4 段）。
REWRITE_WINDOW_CHARS = 420

#: 改写接受的整章字数区间（相对原文）。
REWRITE_MIN_RATIO = 0.90
REWRITE_MAX_RATIO = 1.15

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_ABS_RE = re.compile(r"第([0-9零〇一二两三四五六七八九十百]+)[天日]")
_REL_RE = re.compile(r"(次日|翌日|第二天|隔天|转天|隔日)")
_PERIODS = ("凌晨", "清晨", "早晨", "一早", "早上", "上午", "中午", "午后", "下午", "傍晚", "晚上", "深夜")
_PERIOD = re.compile("|".join(_PERIODS))
_RANK = dict(zip(_PERIODS, (0, 1, 1, 1, 1, 2, 3, 4, 4, 5, 6, 7)))
_NONLINEAR = re.compile(r"倒叙|插叙|回忆|回想|闪回|回到第|时间倒回|另一条时间线|与此同时|平行叙事")


def _cn_to_int(raw: str) -> int | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)
    if "百" in raw:
        return None
    if "十" in raw:
        left, _, right = raw.partition("十")
        tens = 1 if left == "" else _CN_DIGITS.get(left)
        ones = 0 if right == "" else _CN_DIGITS.get(right)
        if tens is None or ones is None:
            return None
        return tens * 10 + ones
    if len(raw) == 1 and raw in _CN_DIGITS:
        return _CN_DIGITS[raw]
    if all(c in _CN_DIGITS for c in raw):
        return int("".join(str(_CN_DIGITS[c]) for c in raw))
    return None


def find_day_phrase(text: str) -> dict | None:
    """找出文本里的时间锚点：优先绝对「第X天/日」，其次相对「次日/第二天」。"""
    if not text:
        return None
    m = _ABS_RE.search(text)
    if m:
        day = _cn_to_int(m.group(1))
        if day is not None:
            result = {"kind": "absolute", "day": day, "raw": m.group(0)}
            period = _PERIOD.match(text, m.end())
            if period:
                result["period"] = period.group()
            return result
    m = _REL_RE.search(text)
    if m:
        return {"kind": "relative", "day": None, "raw": m.group(0)}
    return None


def _scene_anchor(text):
    opening = text.strip()[:OPENING_CHARS]
    if _NONLINEAR.search(opening):
        return None
    opening = re.sub(r"“[^”]*(?:”|$)|「[^」]*(?:」|$)|\"[^\"]*(?:\"|$)", "", opening)
    for line in opening.splitlines():
        line = re.sub(r"^第[\d零〇一二两三四五六七八九十百]+章[\s·：、-]*", "", line.strip())
        if _ABS_RE.match(line) or _REL_RE.match(line):
            return find_day_phrase(re.split(r"[。；，]", line, maxsplit=1)[0])
    return None


def time_anchor_check(
    new_text: str,
    prior_texts,
    outline_text: str | None,
) -> dict:
    """比对本章开头与上一章/章纲的时间锚点。

    返回 `{"checked", "conflict", "reason", "prev_day", "expected_day",
    "opening"}`；`conflict=True` 表示需要定向改写开头。
    """
    result = {
        "version": "time-anchor-v1",
        "checked": False,
        "conflict": False,
        "reason": None,
        "prev_day": None,
        "expected_day": None,
        "opening": None,
        "outline_text": (outline_text or ""),
    }
    text = (new_text or "").strip()
    priors = [t for t in (prior_texts or []) if (t or "").strip()]
    if not text or not priors:
        return result
    if _NONLINEAR.search(outline_text or ""):
        return result
    result["checked"] = True
    prev = _scene_anchor(priors[-1])
    if prev and prev["kind"] == "absolute":
        result["prev_day"] = prev["day"]
        result["prev_anchor"] = prev["raw"] + prev.get("period", "")
    expected = find_day_phrase(outline_text or "")
    if expected and expected["kind"] == "absolute":
        result["expected_day"] = expected["day"]
    opening = _scene_anchor(text)
    result["opening"] = opening

    reason = None
    if opening:
        if expected and expected["kind"] == "absolute":
            if opening["kind"] == "relative":
                reason = (
                    f"开头用相对时间「{opening['raw']}」，"
                    f"章纲要求第{expected['day']}天")
            elif opening["day"] != expected["day"]:
                reason = (
                    f"开头写「{opening['raw']}」，"
                    f"章纲要求第{expected['day']}天")
        if reason is None and opening["kind"] == "absolute" \
                and result["prev_day"] is not None \
                and opening["raw"] != "第二天" and opening["day"] < result["prev_day"]:
            reason = (
                f"开头写「{opening['raw']}」，"
                f"上一章已是第{result['prev_day']}天")
        # 仅比较同一明确绝对日的时段。相对的“第二天”可能已经跨日。
        if not reason and opening.get("period") and opening["raw"] != "第二天":
            for ref, label in ((expected, "章纲"), (prev, "上一章")):
                if (ref and ref.get("period") and opening["day"] == ref["day"]
                        and _RANK[opening["period"]] < _RANK[ref["period"]]):
                    reason = (f"开头写「{opening['raw']}{opening['period']}」，"
                              f"{label}已到「{ref['raw']}{ref['period']}」")
                    break
    if reason:
        result["conflict"] = True
        result["reason"] = reason
    return result


def _strip_thinking(text: str) -> str:
    if "<｜end▁of▁thinking｜>" in text:
        return text.rsplit("<｜end▁of▁thinking｜>", 1)[-1].strip()
    return (text or "").strip()


def _split_paras(text: str) -> list[str]:
    return [p for p in (text or "").split("\n") if p.strip()]


def _outline_anchor_text(outline_text: str, expected_day: int) -> str:
    """从章纲里取锚点附近的原文（如「第七天上午」），没有就退回「第N天」。"""
    m = _ABS_RE.search(outline_text or "")
    if m and _cn_to_int(m.group(1)) == expected_day:
        period = _PERIOD.match(outline_text, m.end())
        return m.group() + (period.group() if period else "")
    return f"第{expected_day}天"


def time_anchor_rewrite_once(
    provider,
    text: str,
    check: dict,
    max_chars: int | None,
) -> tuple[str, dict]:
    """只重写开头几段的时间表述，其余正文逐字保留。

    接受条件：改写稿不再冲突、整章字数在原文 90%–115%、不超篇幅硬上限。
    """
    if not check.get("conflict"):
        return text, {"applied": False, "reason": "未检测到时间冲突"}
    if not text.strip():
        return text, {"applied": False, "reason": "正文为空"}

    from app.style.consistency import length_limits

    paras = _split_paras(text)
    if len(paras) < 3:
        return text, {"applied": False, "reason": "正文段落过少"}

    take, acc = 0, 0
    for idx, para in enumerate(paras[:4], start=1):
        take = idx
        acc += len(para)
        if idx >= 2 and acc >= REWRITE_WINDOW_CHARS:
            break
    boundary = list(re.finditer(r"(?m)^[^\r\n]*\S[^\r\n]*", text))[take - 1].end()
    head, rest = text[:boundary], text[boundary:]
    if len(rest) < 200:
        return text, {"applied": False, "reason": "开头窗口过大"}

    limit = length_limits(max_chars)
    lo = max(1, int(len(text) * REWRITE_MIN_RATIO))
    hi = min(int(limit["max"]), max(lo + 1, int(len(text) * REWRITE_MAX_RATIO)))
    expected_day = check.get("expected_day")
    anchor = _outline_anchor_text(
        check.get("outline_text") or "", expected_day) if expected_day else None
    if not anchor:
        anchor = check.get("prev_anchor") or f"第{check.get('prev_day')}天"
    if (expected_day and expected_day == check.get("prev_day") and not _PERIOD.search(anchor)
            and check.get("prev_anchor")):
        anchor = check["prev_anchor"]
    prev_day = check.get("prev_day")
    token_m = _ABS_RE.search(anchor)
    expected_token = (
        token_m.group(0) if token_m else
        (f"第{expected_day}天" if expected_day is not None else None))

    user = f"""本章开头的时间表述与前文矛盾：{check.get('reason')}。

上一章已经写到{f'第{prev_day}天' if prev_day else '后段'}；本章开头应接在
「{anchor}」之后（章纲锚点）。请**只重写下面的开头段落**：

1. 把开头的时间改成「{anchor}」；
2. 若开头写「昨晚 / 昨天」而上一章结束时还是当天早晨或上午，改成「早上 / 上午」；
3. 不改情节、人物、物件与对白内容，不新增事件；
4. 段落数保持 {take} 段上下（最多相差 1 段），只输出改写后的开头段落；
5. 不要解释，不要标题，不要输出后面的正文。

【需要改写的开头】
{head}"""

    system = "你是中文小说编辑，只改开头的时间表述，不改情节与对白。"
    try:
        prov = provider.variant(thinking_off=True, max_tokens=131072)
    except Exception:  # noqa: BLE001
        prov = provider

    last: dict = {"applied": False, "reason": "未执行"}
    for attempt in (1, 2):
        user_try = user if attempt == 1 else user + (
            f"\n\n【重试】上一次输出不合格（{last.get('reason')}）。"
            f"这次只输出 {take} 段改写后的开头，时间必须是「{anchor}」，不要输出其余正文。")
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
        got_paras = _split_paras(got)
        if not (take - 1 <= len(got_paras) <= take + 1):
            last = {"applied": False,
                    "reason": f"段落数不符 {len(got_paras)}（期望 {take}）"}
            continue
        if not (len(head) * 0.5 <= len(got) <= len(head) * 2.0):
            last = {"applied": False,
                    "reason": f"开头长度异常 {len(got)}（原文 {len(head)}）"}
            continue
        if expected_token and expected_token not in got:
            last = {"applied": False,
                    "reason": f"改写后仍没有正确时间锚点（需含「{expected_token}」）"}
            continue

        merged = got.rstrip() + rest
        if len(merged) < lo or len(merged) > hi:
            last = {"applied": False,
                    "reason": f"整章字数越界 {len(merged)}（允许 {lo}–{hi}）"}
            continue
        after = time_anchor_check(merged, [check.get("prev_anchor") or "无明确时间"], check.get("outline_text"))
        fixed = after.get("opening") or {}
        if (after.get("conflict") or not fixed or fixed["raw"] != expected_token
                or (_PERIOD.search(anchor) and not fixed.get("period"))):
            last = {"applied": False, "reason": "改写后仍冲突", "after": after}
            continue

        logger.info(
            "时间锚点改写采纳：%s（第 %s 次尝试）",
            check.get("reason"), attempt)
        return merged, {
            "applied": True,
            "before": check,
            "after": after,
            "attempt": attempt,
        }
    return text, last
