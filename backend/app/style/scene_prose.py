"""写前确定场景，写后按同一份统计检查。仅对白碎段参与结构硬判。"""
from __future__ import annotations

import math
import re

from app.style import stylometry
from app.style.scene_profiles import classify_scene


DIALOGUE = "极短纯对白段占比"
_ACTION = re.compile(
    r"^(他|她|我|你|[\u4e00-\u9fff]{2,3}?)(?:又|再|随后|接着)?"
    r"(?:把|拿起|放下|抬起|转身|推开|走到|伸手|低头|点头|摇头|看了|摸了|打开|关上)"
)
_SIMILE = re.compile(
    r"仿佛|彷佛|宛如|犹如|好似|如同|(?<![好图录像影肖摄塑雕偶头画很])像(?![素貌征])"
)
_ADVICE = {
    "dialogue": "删去无信息的接话，让关键回答改变对方的下一步。换人换段，保留说话人归属。",
    "actions": "略去可推知的过渡动作，写清谁因何改变了局面，保留动作的后果。",
    "similes": "留最贴近视角人物经验的意象，其余换成具体可感的事实。",
    "rhythm": "把同一因果链写完整，转折或决定处再用短句停顿。",
}


def measure(text: str) -> dict:
    """段号从一开始。对白切断叙述连续串，段落换行本身不切断。"""
    paras = stylometry.paragraphs(text)
    positions = []
    runs = {key: 0 for key in ("dialogue", "actions", "rhythm")}
    peaks = dict(runs)
    spans = {}
    starts = {}

    def step(key, matches, index):
        if not matches:
            runs[key] = 0
            return
        if not runs[key]:
            starts[key] = index
        runs[key] += 1
        if runs[key] > peaks[key]:
            peaks[key] = runs[key]
            spans[key] = [starts[key], index]

    subject = None
    hits = []
    chars = 0
    for index, para in enumerate(paras, 1):
        short = (stylometry._pure_dialogue_paragraph(para) or 99) <= 4
        step("dialogue", short, index)
        if short:
            positions.append(index)
        # 用分隔符替换对白，防止将台词两侧的叙述拼出新的动作或比喻。
        masked = stylometry._mask_dialogue(para)
        for part in re.split(r'([“”「」『』"])', masked):
            if not part:
                continue
            if part in '“”「」『』"':
                subject = None
                runs["actions"] = runs["rhythm"] = 0
                continue
            for sentence in stylometry.sentences(part):
                size = stylometry.cjk_len(sentence)
                if not size:
                    continue
                chars += size
                hits.extend(index for _ in _SIMILE.finditer(sentence))
                step("rhythm", size <= 8, index)
                match = _ACTION.match(sentence.strip())
                actor = match.group(1) if match else None
                if actor != subject:
                    runs["actions"] = 0
                step("actions", actor is not None, index)
                subject = actor
    # 看最密的一组三段，间隔一个动作段的机械问答也能抓到。
    cluster = min(zip(positions, positions[1:], positions[2:]),
                  key=lambda group: group[-1] - group[0], default=())
    return {
        **peaks, "spans": spans, "short_count": len(positions),
        "cluster": list(cluster) if cluster and cluster[-1] - cluster[0] < 6 else [],
        "short_positions": positions[:12],
        "ratio": round(len(positions) / max(len(paras), 1), 4),
        "similes": round(len(hits) * 1000 / max(chars, 1), 2),
        "simile_count": len(hits), "simile_positions": hits[:6],
    }


def reference_row(body: str) -> dict:
    stats = measure(body)
    return {"scene": classify_scene(body)["scene"],
            **{key: stats[key] for key in (*_ADVICE, "ratio")}}


def scene_hint(outline: str | None, instruction: str | None) -> str:
    # 分开分类，避免通用指令中的“保留决定与后果”将章纲误判成高潮。
    if classify_scene(outline or "")["scene"] != "general":
        return outline
    return instruction or ""


def policy_for(hint: str, rows: list[dict], *, relaxed_ratio: float = 0) -> dict:
    scene = classify_scene(hint)["scene"]
    same = [r for r in rows if r["scene"] == scene] if scene != "general" else []
    # 小样本不用单章极值。无参考时允许短促场景留出更多抢答和短句。
    samples = same if len(same) >= 8 else rows if len(rows) >= 8 else []
    source = "scene" if samples is same else "book" if samples else "default"
    fast = scene in {"危机", "争执", "高潮"}
    limits = dict(dialogue=5 if fast else 3, ratio=.18 if fast else .12,
                  actions=3, rhythm=7 if fast else 5, similes=5.0)
    if samples:
        # 最近秩 p90，保留正常一问一答，防止异常参考章无限抬高阈值。
        bounds = dict(dialogue=(2, 7), ratio=(.04, .30), actions=(2, 6),
                      rhythm=(4, 12), similes=(2.0, 15.0))
        for key, (low, high) in bounds.items():
            values = sorted(r[key] for r in samples)
            limits[key] = min(high, max(low, values[math.ceil(.9 * len(values)) - 1]))
    limits["ratio"] = max(relaxed_ratio, limits["ratio"])
    return {"version": 1, "scene": scene, "source": source,
            "samples": len(samples), "limits": limits}


def guidance(policy: dict) -> str:
    limits = policy["limits"]
    scene = policy["scene"] if policy["scene"] != "general" else "综合场景"
    source = {"scene": "同场景参考章", "book": "全书参考章", "default": "通用经验"}[policy["source"]]
    if policy.get("authorial_waiver"):
        dialogue_rule = (
            "自然应答可以独立成段，换人换段。"
            "作者已确认本章需要留白/误解：极短对白不再按段数或占比硬判，"
            "只在沉默、回避或关系变化真正需要时使用；无信息的重复接话仍应删去。"
        )
    else:
        dialogue_rule = (
            "自然应答可以独立成段，换人换段。"
            f"避免连续超过{limits['dialogue']}段极短对白。"
        )
    return (
        f"【本章行文 · {scene} · {source}】{dialogue_rule}"
        "以下只作提醒，不必凑数。"
        f"同一人物连续动作起句超过{limits['actions']}句时，{_ADVICE['actions']}"
        f"叙述连续短句超过{limits['rhythm']}句时，{_ADVICE['rhythm']}"
        f"叙述明喻超过每千字{limits['similes']:g}处时，{_ADVICE['similes']}"
    )


def diagnose(text: str, policy: dict) -> dict:
    stats = measure(text)
    limits = policy["limits"]
    issues = []
    for key, advice in _ADVICE.items():
        hard = False
        waived = False
        if key == "dialogue":
            if stats[key] > limits[key]:
                evidence = f"连续{stats[key]}段极短对白，超过{limits[key]}段"
                positions = stats["spans"][key]
                hard = True
            elif stats["short_count"] >= 4 and stats["ratio"] > limits["ratio"]:
                evidence = f"极短对白占{stats['ratio']:.1%}，超过参考值{limits['ratio']:.1%}"
                positions = stats["cluster"] or stats["short_positions"]
                hard = bool(stats["cluster"]) or stats["ratio"] >= 2 * limits["ratio"]
                if stats["cluster"]:
                    evidence += "，六段内有三次短答"
                elif not hard:
                    advice = "短答分散，保留有意义的停顿，不必为降低占比改写。"
            else:
                continue
        elif key == "similes":
            if stats["simile_count"] < 3 or stats[key] <= limits[key]:
                continue
            evidence = f"疑似明喻每千叙述字{stats[key]:g}处"
            positions = stats["simile_positions"]
        else:
            if stats[key] <= limits[key]:
                continue
            evidence = f"连续{stats[key]}句" + ("同主语动作起句" if key == "actions" else "短叙述")
            positions = stats["spans"][key]
        where = "、".join(map(str, dict.fromkeys(positions)))
        waived = bool(key == "dialogue" and hard and policy.get("authorial_waiver"))
        if waived:
            hard = False
            advice = "作者已确认本章的留白/误解：仅记录，不据此硬判或强制改写。"
        issue = {"kind": key, "positions": positions, "hard": hard,
                 "reason": f"第{where}段附近{evidence}。{advice}"}
        if waived:
            issue["waived"] = True
        issues.append(issue)
    return {"policy": policy, "metrics": stats, "issues": issues}
