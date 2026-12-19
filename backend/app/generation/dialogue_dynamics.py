"""Render scene-specific interaction guidance and conservative dialogue checks.

The checks in this module deliberately look for repeated *patterns* with enough
evidence. A character is not considered flat merely because a line has no
filler word, and a quiet exchange is not forced to become louder or more
colloquial. The result is a review signal for the writer and editor, never a
replacement for a literary decision.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any


# One capture shared by runtime, voice review and literary adjudication.
QUOTE_RE = re.compile(r'[“「『"]([^”」』"\r\n]{1,500})[”」』"]')
_TAG = r"(?:又|才|忙|笑着|小声|低声|轻声|冷声|反|追|忽然)?(?:说道|问道|答道|笑道|喊道|开口道|说|问|答|开口|道)"
_FILLER = re.compile(r"^[嗯啊哦唉哎呃喂哈呀嘛呐](?=[，,、。！？!?\s]|$)")
_PUNCT = re.compile(r"[\s，,。！？!?、…：:；;—]")


def extract_attributed_dialogue(text: str, names: list[str], *, include_addressee=False) -> list[dict[str, Any]]:
    """Only direct speech tags. Do not infer speakers from turn order or nearby names."""
    roster = sorted({name.strip() for name in names if name and name.strip()}, key=lambda n: (-len(n), n))
    if not roster:
        return []
    choices = "|".join(map(re.escape, roster))
    direction = (rf"(?:(?:向|朝着?|对着?|冲着?|转向)(?P<to>{choices})[，,]?)?" if include_addressee else "")
    tag = rf"(?P<who>{choices})" + direction + _TAG
    before = re.compile(r'(?:^|[。！？!?；;，,：:」』”"\s])' + tag + r"[：:，, \t]*$")
    after = re.compile(r"[ \t]*" + tag + r"(?=[。，！？!?；;,\r\n]|$)")
    lines = []
    for m in QUOTE_RE.finditer(text):
        lead = before.search(text, max(0, m.start() - 80), m.start())
        tail = after.match(text, m.end())
        if not (lead or tail) or (lead and tail and lead["who"] != tail["who"]):
            continue
        line = m[1].strip()
        if line:
            row = dict(speaker=(lead or tail)["who"], quote=line,
                       start=lead.start("who") if lead else m.start(),
                       end=tail.end() if tail else m.end())
            if include_addressee:
                targets = {match["to"] for match in (lead, tail) if match and match["to"]}
                if len(targets) > 1 or row["speaker"] in targets:
                    continue
                row["listener"] = next(iter(targets), None)
                # “明早，”甲对乙说，“九点。” 两截共用一处标签，不能算两次独立观察。
                if lines and lines[-1]["end"] > row["start"] and lines[-1]["speaker"] == row["speaker"]:
                    lines[-1].update(quote=lines[-1]["quote"] + line, end=row["end"])
                    continue
            lines.append(row)
    return lines


def _short_exchange(lines, text):
    # Four short turns alone are common in lively scenes. Require repeated
    # question/answer roles and either echoing or a third round.
    for i in range(len(lines) - 3):
        run = []
        for item in lines[i:i + 6]:
            if run:
                gap = text[run[-1]["end"]:item["start"]]
                if gap.strip(" \r\n\t。，,") or re.search(r"\n[ \t\r]*\n", gap):
                    break
                if (item["speaker"] == run[-1]["speaker"]
                        or len(run) >= 2 and item["speaker"] != run[-2]["speaker"]):
                    break
            quote = item["quote"]
            if len(_PUNCT.sub("", quote)) > 10 or quote.endswith(("？", "?")) != (len(run) % 2 == 0):
                break
            run.append(item)
        if len(run) >= 4:
            words = [_PUNCT.sub("", item["quote"]) for item in run]
            echoes = all(a == b for a, b in zip(words[::2], words[1::2]))
            if echoes or (len(run) == 6 and len({w[-1:] for w in words[::2]}) == 1):
                return run
    return []


def dialogue_checks(text: str, characters: list[dict[str, Any]]) -> tuple[dict, dict]:
    """Return separate rhythm and shared-voice warnings from one attribution pass."""
    lines = extract_attributed_dialogue(text, [c.get("name") for c in characters])
    grouped = defaultdict(list)
    for item in lines:
        grouped[item["speaker"]].append(item["quote"])
    patterns = []
    collisions = []
    templates = defaultdict(list)
    for speaker, quotes in grouped.items():
        if len(quotes) < 3:
            continue
        for kind, label, key, tip in (
            ("repeated_filler", "反复用同一个语气词起句",
             lambda q: q[0] if _FILLER.match(q) else "",
             "保留能表明态度的语气词，看看其余几次是否可以直接接对方的话。"),
            ("repeated_opening", "反复用相同句式开口", lambda q: q[:3],
             "检查是否有意重复。若没有，让人物回应上一句里最在意的那个词。"),
            ("repeated_ending", "反复用相同方式收尾", lambda q: q[-3:],
             "保留人物有意的口头习惯，看看对方的反应有没有改变他最后的措辞。"),
        ):
            groups = defaultdict(list)
            for quote in quotes:
                words = _PUNCT.sub("", quote)
                if kind != "repeated_filler" and len(words) < 4:
                    continue
                part = key(quote if kind == "repeated_filler" else words)
                if part:
                    groups[part].append(quote)
            for part, samples in groups.items():
                if len(samples) < max(3, len(quotes) * .6):
                    continue
                patterns.append(dict(type=kind, speaker=speaker, pattern=part, reason=label,
                                     quotes=samples[:3], suggestion=tip))
                if kind != "repeated_filler":
                    templates[kind, part].append((speaker, samples[0]))
                break

    for (_, part), matches in templates.items():
        if len(matches) >= 2:
            collisions.append(dict(characters=[name for name, _ in matches[:3]], pattern=part,
                                   quotes=[q for _, q in matches[:3]], reason="多名角色反复共用同一对白句式",
                                   suggestion="遮住姓名，检查谁在试探、谁在遮掩。若非有意呼应，让他们各自做出选择。"))
    run = _short_exchange(lines, text)
    if run:
        patterns.insert(0, dict(type="mechanical_exchange", reason="连续短问答的节奏重复",
                                characters=[line["speaker"] for line in run[:2]],
                                quotes=[line["quote"] for line in run],
                                suggestion="核对每轮问答是否改变局面。保留有意的追问，合并只复述问题的回答。"))

    def result(rows):
        return dict(status="warn" if rows else "pass", score=.62 if rows else 1.0,
                    reasons=list(dict.fromkeys(row["reason"] for row in rows[:12])),
                    evidence=rows[:12], attributed_count=len(lines),
                    speakers={k: len(v) for k, v in grouped.items()})

    return result(patterns), result(collisions)


def dialogue_humanity_check(text: str, characters: list[dict[str, Any]]) -> dict:
    return dialogue_checks(text, characters)[0]


def build_interaction_block(plot_bible: Any, scene: str | None, *, max_pairs: int = 3) -> str:
    """Describe only relationships explicitly named in the scene and plot bible.

    This is a prompt aid, not a plot generator. It never invents intimacy,
    conflict, history, or dialogue tics from a broad relationship label.
    """
    if not isinstance(plot_bible, dict) or not str(scene or "").strip():
        return ""
    characters = plot_bible.get("characters") or []
    names = []
    for item in characters:
        name = str(item.get("name") or "").strip() if isinstance(item, dict) else str(item or "").strip()
        if name and name in scene:
            names.append(name)
    active = set(names)
    if len(active) < 2:
        return ""
    rows = []
    seen = set()
    for relation in plot_bible.get("relationships") or []:
        if not isinstance(relation, dict):
            continue
        a = str(relation.get("a") or relation.get("source") or "").strip()
        b = str(relation.get("b") or relation.get("target") or "").strip()
        label = str(relation.get("relation") or relation.get("type") or "").strip()
        key = frozenset((a, b))
        if not a or not b or not label or a not in active or b not in active or key in seen:
            continue
        seen.add(key)
        rows.append(f"- {a} ↔ {b}（{label}）")
        if len(rows) >= max(1, max_pairs):
            break
    if not rows:
        return ""
    audience = (
        "第三个人在场时，想想哪句话只说给一个人听，旁人听见会怎样改变下一步。"
        if len(active) > 2 else ""
    )
    return (
        "【本场人物互动】以下关系来自作者设定，只约束人物之间的既有关系，不替他们编造往事。\n"
        + "\n".join(rows)
        + "\n动笔前默想，换一个听众，这个人还会这样称呼、这样回答吗？遮住姓名，能从他在意的事辨认出他吗？"
        "挑一次真正改变回应的瞬间：对方随口的一个词，可能让人收回玩笑、改口，或嘴上拒绝而手已经接过去。"
        + audience
        + "有时接连几句短话就够了。能用沉默、纸条或动作回应的人，不必开口解释。"
        "语气词可用来试探、撒娇、掩饰或突然疏远，按人物自然使用，不均摊、不设每句配额。"
        "不要复述关系标签，也不要为了显得口语而堆叠语气词。"
    )
