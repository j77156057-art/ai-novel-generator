"""从版本仍有效的正文里观察语气。只保留形式特征，不给演员看原话和旁白。"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
import re

from app.ai_detection.plot_progress import digest
from app.generation.dialogue_dynamics import extract_attributed_dialogue


@dataclass(frozen=True)
class Observation:
    chapter: int
    version: str
    length: int
    features: tuple[str, ...]


def _features(line):
    """仅描述可直接数出的现象。不从语尾反推人物性别、性格或亲疏。"""
    if "您" in line:
        yield "用「您」"
    if re.search(r"咱(?:们|俩)", line):
        yield "把两个人说成「咱们」或「咱俩」"
    if re.match(r"(?:嗯|哎|诶|嗳|欸|喂|唉|哦|啊)[，、,。…！!?？]", line):
        yield "先应半声再开口"
    if re.search(r"…|——", line):
        yield "话到半截会停一下"
    if re.search(r"(?:[，,。！!]|\A)(?:算了|不对|我是说|我的意思是|等等|得了)[，,。！!…]", line):
        yield "说到一半会改口"
    if line.endswith(("?", "？")):
        yield "常以问句收尾"
    suffix = re.search(r"([吧呀嘛呗啊啦呐哦呢哟喽])[，。！？!?…]*$", line)
    if suffix:
        yield "句尾用过「" + suffix[1] + "」"


def _turns(text, names, addresses):
    """只认说话标签，以及明确的「甲对乙说」或可唯一回指的直接称呼。"""
    names = {n for n in names if n and n in text}
    if not names:
        return
    for row in extract_attributed_dialogue(text, list(names), include_addressee=True):
        speaker, line = row["speaker"], row["quote"]
        targets = {row["listener"]} if row["listener"] else set()
        vocative = re.match(r"^([\w·]{1,12})[，,！!？?…]", line)
        if vocative:
            address = vocative[1]
            if address in names:
                targets.add(address)
            targets.update(b for (a, b), row in addresses.items() if a == speaker and row["value"] == address)
        if len(targets) > 1 or speaker in targets or not line:
            continue
        yield speaker, next(iter(targets), None), line


class DialogueMemory:
    """按说话人和听众分别统计。只有写作需要时才计算，不改动原章的存档格式。"""

    def __init__(self, names):
        self.names = {n for n in names if isinstance(n, str) and 1 <= len(n) <= 24}
        self.samples = defaultdict(lambda: deque(maxlen=12))

    def observe(self, text, chapter, addresses, participants):
        # 没有角色卡时也可以从本章已确证的参与人识别说话人。
        names = self.names | participants
        for speaker, listener, line in _turns(text, names, addresses):
            words = re.sub(r"\W+", "", line)
            samples = self.samples[speaker, listener]
            version = digest(words)
            if not words or any(s.version == version for s in samples):
                continue
            samples.append(Observation(chapter, version, len(words), tuple(_features(line))))

    def recall(self, who, audience):
        """面向演员的投影。没有明确听众的习惯只在跨章重复出现时给出。"""
        entries = []
        for (speaker, listener), samples in self.samples.items():
            if speaker != who or (listener and listener not in audience):
                continue
            if len(samples) < 2 or (not listener and samples[0].chapter == samples[-1].chapter):
                continue
            counts = Counter(f for sample in samples for f in sample.features)
            patterns = [f for f, n in counts.most_common() if n >= 2 and 2 * n >= len(samples)]
            if len(samples) >= 3 and all(s.length <= 9 for s in samples):
                patterns.append("几次都说得很短")
            if not patterns:
                continue
            entries.append(dict(to=listener, cues=patterns[:3], count=len(samples), through=samples[-1].chapter))
        return sorted(entries, key=lambda r: (not r["to"], -r["through"], -r["count"]))[:3]

    def hint(self, context):
        names = {n for a, b in self.samples for n in (a, b) if n and n in context}
        rows = []
        for name in sorted(names, key=lambda n: (context.find(n), -len(n), n)):
            for item in self.recall(name, names):
                target = "对" + item["to"] if item["to"] else "（听众未明）"
                rows.append(f"- {name}{target}，到第{item['through']}章的{item['count']}句里，"
                            + "、".join(item["cues"]) + "。")
        if not rows:
            return ""
        return ("【前文说话习惯】只作参考。换了听众、有人在场或心境变了，称呼和节奏也可变。"
                "不要照搬旧句、逢句加尾音或给旁人套同一说法。\n" + "\n".join(rows[:6]))
