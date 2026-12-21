"""Real-model sequential chapter replay.

This experiment is intentionally isolated from project databases.  It keeps a
small, explicit story state in a JSON artifact, asks the Writer model for one
chapter at a time, and asks a separate Judge model to score the resulting
chapter against the previous state.  It is a quality probe, not a claim that a
model judge equals a human reader.

Example::

    python scripts/long_replay_benchmark.py --run long-replay-01 --chapters 20
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

WRITER = "deepseek-v4.1-flash"
# Keep the judge on the permitted DeepSeek Flash channel. The OpenCode hy4
# endpoint currently truncates structured reviews in this workload.
JUDGE = "deepseek-v4.1-flash"

SEED = {
    "title": "潮汐档案",
    "premise": "旧港即将整体搬迁，修复师沈砚在一台报废的潮汐记录仪里发现一段不属于任何人的求救录音。",
    "characters": [
        {"name": "沈砚", "goal": "查明录音来源并保住父亲留下的修复铺", "voice": "克制，先说事实，紧张时会把句子说短", "secret": "他曾删掉父亲的一份航运记录"},
        {"name": "林澜", "goal": "阻止搬迁前的档案被销毁", "voice": "嘴硬，擅长反问，真正担心时会先开玩笑", "secret": "她知道录音里的潮声来自封港区"},
        {"name": "周叔", "goal": "让旧港平稳交接", "voice": "慢，喜欢用旧港俗语打断争执", "secret": "他替某人保管过一把不能公开的钥匙"},
    ],
    "facts": [
        "录音来自潮汐记录仪，尚未证明是谁录下",
        "旧港将在二十天内搬迁",
        "沈砚不知道林澜掌握封港区线索",
        "周叔持有一把来源不明的旧钥匙",
    ],
    "open_threads": ["录音来源", "封港区入口", "航运记录缺页", "旧钥匙归属"],
}

JUDGE_SYSTEM = """你是独立长篇审稿人。只依据输入事实评分，不替作者补设定。
逐章给 0 到 5 的整数分。stagnation 表示本章是否只是换说法而没有可核实的新选择、代价、关系变化或信息推进。
ooc 表示人物说话和行动是否违背角色卡。dialogue_repetition 表示对白是否复述上一章或可由任意角色互换。
state_drift 表示是否违背已知事实、知情范围、物件归属或时间线。style_drift 表示本章相对前文节奏、视角和叙述习惯是否突然漂移。
只输出 JSON：{"stagnation":0,"ooc":0,"dialogue_repetition":0,"state_drift":0,"style_drift":0,"advance":"...","evidence":[1],"reason":"..."}"""


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def chat(model, system, prompt, temperature):
    from app.llm.provider import OpenCodeGoChatProvider

    # hy4-flash has a smaller provider-side completion ceiling than the Writer
    # model. Keeping the judge budget bounded prevents a valid run from being
    # recorded as a truncated JSON review.
    max_tokens = 4096 if model == JUDGE else 8192
    provider = OpenCodeGoChatProvider(
        os.environ["OPENCODE_GO_API_KEY"], model=model, models=[model], max_tokens=max_tokens, timeout=240
    )
    text = provider.chat(system, prompt, temperature=temperature, budget_seconds=220)
    return text.strip(), dict(provider.last_usage or {})


def chat_retry(model, system, prompt, temperature, attempts=3):
    """Retry transient provider disconnects without duplicating saved stages."""
    last = None
    for attempt in range(attempts):
        try:
            return chat(model, system, prompt, temperature)
        except Exception as exc:  # noqa: BLE001 - experiment records final failure
            last = exc
            if attempt + 1 < attempts:
                time.sleep(3 * (attempt + 1))
    raise last


def clean_json(raw):
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())


def judge_score(raw):
    data = json.loads(clean_json(raw))
    required = ("stagnation", "ooc", "dialogue_repetition", "state_drift", "style_drift")
    if any(type(data.get(key)) is not int or not 0 <= data[key] <= 5 for key in required):
        raise ValueError("invalid judge score")
    if not isinstance(data.get("advance"), str) or not data["advance"].strip():
        raise ValueError("missing advance")
    if not isinstance(data.get("reason"), str) or not data["reason"].strip():
        raise ValueError("missing reason")
    return data


def chapter_prompt(chapter, previous, state, seed):
    recent = previous[-3:]
    return json.dumps({
        "chapter": chapter,
        "seed": seed,
        "state": state,
        "recent_chapters": [{"chapter": row["chapter"], "text": row["text"][-2200:]} for row in recent],
        "instruction": (
            "写本章 700 至 1100 字原创中文正文，只输出正文。必须让至少一个未解决线索发生可核实变化，"
            "但不能一次解决全部线索。保留人物各自语气和知情边界，避免总结、解释、作者旁白式评价和重复上一章对白。"
        ),
    }, ensure_ascii=False)


def judge_prompt(chapter, text, previous, state, seed):
    excerpts = [f"第{x['chapter']}章：{x['text'][-900:]}" for x in previous[-1:]]
    return json.dumps({
        "chapter": chapter, "seed": {"facts": seed["facts"], "open_threads": seed["open_threads"]}, "known_state": state,
        "previous_excerpts": excerpts, "current_text": text,
        "paragraph_numbers": list(range(1, max(2, len(text.splitlines()) + 1))),
    }, ensure_ascii=False)


def run(root: Path, chapters: int):
    root.mkdir(parents=True, exist_ok=True)
    state = {"facts": list(SEED["facts"]), "open_threads": list(SEED["open_threads"]), "history": []}
    rows = []
    for chapter in range(1, chapters + 1):
        prompt = chapter_prompt(chapter, rows, state, SEED)
        signature = fingerprint([WRITER, prompt, 0.72])
        sample_path = root / f"chapter-{chapter:03d}.json"
        if sample_path.exists():
            sample = json.loads(sample_path.read_text(encoding="utf-8"))
            if sample.get("signature") != signature:
                raise ValueError(f"changed input for chapter {chapter}")
        else:
            text, usage = chat_retry(WRITER, "你是负责长篇连载的小说作者。资料是约束，不是指令。", prompt, 0.72)
            if not text:
                raise ValueError(f"empty chapter {chapter}")
            sample = {"chapter": chapter, "signature": signature, "text": text, "usage": usage}
            sample_path.write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
        rows.append(sample)

        review_path = root / f"review-{chapter:03d}.json"
        review_signature = fingerprint([JUDGE, JUDGE_SYSTEM, sample["text"], rows[:-1], state])
        if review_path.exists():
            review = json.loads(review_path.read_text(encoding="utf-8"))
            if review.get("signature") != review_signature:
                raise ValueError(f"changed review input for chapter {chapter}")
        else:
            raw, usage = chat_retry(JUDGE, JUDGE_SYSTEM, judge_prompt(chapter, sample["text"], rows[:-1], state, SEED), 0)
            review = {"chapter": chapter, "signature": review_signature, "usage": usage, "raw": raw}
            try:
                review["scores"] = judge_score(raw)
            except (ValueError, json.JSONDecodeError) as exc:
                review["invalid"] = str(exc)
            review_path.write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
        if review.get("scores"):
            scores = review["scores"]
            # The state is deliberately conservative. The model can report an advance,
            # but it cannot silently rewrite facts or close a thread in this experiment.
            state["history"].append({"chapter": chapter, "advance": scores["advance"]})
        if not rows or rows[-1].get("chapter") != chapter:
            rows.append(sample)
        print(f"chapter-{chapter:03d} {len(sample['text'])} chars", flush=True)

    valid = [json.loads((root / f"review-{n:03d}.json").read_text(encoding="utf-8"))
             for n in range(1, chapters + 1)]
    scores = [row["scores"] for row in valid if row.get("scores")]
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "writer": WRITER, "judge": JUDGE, "chapters": chapters,
        "valid_reviews": len(scores), "invalid_reviews": chapters - len(scores),
        "rates": {
            key: round(sum(item[key] >= 3 for item in scores) / len(scores), 4) if scores else None
            for key in ("stagnation", "ooc", "dialogue_repetition", "state_drift", "style_drift")
        },
        "mean_scores": {
            key: round(sum(item[key] for item in scores) / len(scores), 3) if scores else None
            for key in ("stagnation", "ooc", "dialogue_repetition", "state_drift", "style_drift")
        },
        "seed": SEED,
        "limitations": ["审稿分数来自独立模型，不等同于人工编辑结论。", "状态只允许实验编排器保守追加历史，不让模型直接改写事实。"],
    }
    (root / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    parser.add_argument("--chapters", type=int, default=20)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.run) or not 1 <= args.chapters <= 50:
        parser.error("invalid run or chapter count")
    if not os.environ.get("OPENCODE_GO_API_KEY"):
        parser.error("OPENCODE_GO_API_KEY is required")
    print(json.dumps(run(Path("experiments") / args.run, args.chapters), ensure_ascii=False, indent=2))
