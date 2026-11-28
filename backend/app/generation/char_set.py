"""短篇终稿的字符级兜底：繁转简 + 清理汉字间夹带的英文。

模型偶发会写出「請 / 說 / 這」这类繁体字，或把英文夹进汉字——既有
「外婆的icates留在棉布上的针脚」这种粘连碎片，也有「修过 countless 水箱」
这种**独立的英文单词**（真机实测）。提示词无法百分百约束，短篇落库前统一
做确定性清理，保证读者看到的是干净的简体正文。
"""

from __future__ import annotations

import re

#: 「汉字 + 小写英文 + 汉字」：几乎只可能是模型串词，清掉英文部分。
_GLUED_LOWER_LATIN = re.compile(
    r"(?<=[\u4e00-\u9fff])([a-z]{2,})(?=[\u4e00-\u9fff])"
)
#: 「的 + 小写英文 + 汉字」：连同“的”一起清掉，避免留下「的留在」这种病句。
_DE_LOWER_LATIN = re.compile(r"的([a-z]{2,})(?=[\u4e00-\u9fff])")
#: 「分隔符 + 小写英文 + 汉字」：`_require人财物`、`-tool箱里的扳手`。
#: 模型偶发把工具名/变量名当正文吐出来，分隔符与英文一起清掉。
#: 分隔符前**不能是字母**：否则 `well-known`、`re-do` 这类复合词会被拆开删。
_SEP_LOWER_LATIN = re.compile(
    r"(?<![A-Za-z])[-_]([a-z]{2,})(?=[\u4e00-\u9fff])"
)
#: 「汉字 + 独立小写英文 + 汉字/中文标点」：删词连两侧空白。
#: 只认小写且必须两侧都落在中文语境里——`iPhone`、`5km`、行首的英文缩写
#: 都不会命中，避免误删品牌名与计量单位。
_STANDALONE_LOWER_LATIN = re.compile(
    r"(?<=[\u4e00-\u9fff])[ \t]*([a-z]{2,})[ \t]*"
    r"(?=[\u4e00-\u9fff，。！？；：、）】”’])"
)

#: 中文行文里本来就常见的缩写/品牌：命中也不删（`countless` 不在其中）。
LATIN_KEEP = frozenset({
    "ai", "ok", "app", "wifi", "gps", "dna", "cpu", "led", "id",
    "iphone", "ipad", "ios", "mac",
})

#: 现代题材里不该出现的古风自称（一律改成「我」）。
_ARCHAIC_SELFREF = ("老夫", "本座", "本官", "鄙人")
#: 「在下」只在**不是方位/动词短语**时替换。排除「在下面/在下层/在下水道/
#: 在下雨/在下文/在下半场/在下一节」这类 —— 模型真写串时的「在下（自称）」
#: 后面通常直接跟动词（在下来晚了、在下只能看一眼），用否定前瞻挡住名词。
_ARCHAIC_ZAIXIA = re.compile(
    r"在下(?![面层水方头午属级边游雨雪等一两旁侧身车楼文场半这那])"
)

#: 非中文文字系统：假名 / 谚文 / 西里尔 / 阿拉伯 / 泰文 / 希伯来 / 天城文。
#: 出现在英文词附近说明这段是日文、韩文、俄文等**多语种文本**，那里的小写
#: 罗马字是正常拼写（日文罗马字、转写），删掉就是在改别人的语言。
_OTHER_SCRIPT = re.compile(
    "[\u3040-\u30ff\uac00-\ud7af\u0400-\u04ff"
    "\u0600-\u06ff\u0e00-\u0e7f\u0590-\u05ff\u0900-\u097f]"
)
#: 判断「多语种文本」时看多宽的上下文（字）。
_OTHER_SCRIPT_WINDOW = 12

#: 单独成行的场景分隔线：整行只有三根及以上半角连字符（`---`）。
#: 模型偶尔把 markdown 的水平线原样吐进正文（真机实测 4 处），读者看到
#: 就是排版垃圾。只认整行，行内的破折号「——」、负号与列表符号都不动。
_SCENE_SEPARATOR_LINE = re.compile(r"[ \t]*-{3,}[ \t]*")
#: 删掉分隔线后可能留下连续空行，压回一个空行。
_BLANK_LINES = re.compile(r"\n{3,}")

#: 日文假名：含假名的句子按日文处理，不参与繁简转换（见 `to_simplified`）。
_KANA = re.compile("[\u3040-\u30ff]")
#: 按句末标点/换行切句，保留标点本身（零宽切分）。
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?\n])")

#: 英文词前紧挨着的「引语提示语」：说 / 道 / 问 / 喊了一声 / 回了句 …
#: 命中就说明这个词是**被引用的原话**（「他说 hello 就走了」），不能当串词删掉。
_SPEECH_CUE_BEFORE = re.compile(
    r"(?:说|道|问|喊|答|念|读|回|叫|骂|写道|写着|听到|嘟囔|嘀咕)"
    r"(?:了|着|过|完)?"
    r"(?:[一]?[声句个遍下])?"
    r"[：:，,、\s]*$"
)
#: 英文词后紧跟的「引语提示语」：`hello，他说。` / `sorry，她回了句`。
#: 要求词后先是引语分隔标点（，、；：），再在 6 字内出现提示语——这样
#: `server 机房，他说`（词后直接接汉字）不会被误当成引用。
#:
#: 提示语后还必须**紧跟句末/句读标点**（或文本结束）：真正的归属语长成
#: 「，他说。」「，她回了句，」，而 `countless，他说没修过` 里的「他说」
#: 带宾语、是新分句，不是对前一个词的归属，不能据此保留串词。
#:
#: 允许的归属语尾巴，两种形态：
#: 1. 「说完（这句）」——`完` 后接句读或 就/便/才（`hello，他说完就走。`）；
#: 2. 「说 / 说了 / 说了一句」——后面直接就是句读或结束。
#: `他说完没修`、`他说过要换` 都不满足（`完` 后接宾语、`过` 后接宾语），
#: 所以带宾语的「他说」仍按新分句处理，串词照删。
_SPEECH_CUE_AFTER = re.compile(
    r"^[ \t]*[，,、；;：:][^。！？\n]{0,6}?"
    r"(?:说|道|问|喊|答|念|读|回|叫|骂|嘟囔|嘀咕)"
    r"(?:"
    r"完(?:[一]?[声句个遍下])?(?=[。！？，；：、”』\n]|$|就|便|才)"
    r"|(?:了|着|过)?(?:[一]?[声句个遍下])?[ \t]*(?=[。！？，；：、”』\n]|$)"
    r")"
)


def to_simplified(text: str) -> tuple[str, dict]:
    """把文本里的繁体字转成简体；返回 (新文本, 留痕)。

    **含日文假名的句子原样保留**：zhconv 会把日文汉字当繁体转掉
    （「日本語」→「日本语」、「図書館」→「图书馆」），那是在改别人的语言。
    按句切分后逐句判断，中文句子照常转换。

    - `zhconv` 不可用时原样返回，并记 `reason=zhconv_unavailable`（不阻断生成）；
    - 没有变化时 `applied=False`；
    - 有变化时记录改动数与少量样本，便于事后核对。
    """
    if not text:
        return text, {"applied": False, "converted": 0}
    try:
        from zhconv import convert
    except Exception:  # noqa: BLE001 —— 依赖缺失不能拖垮正文生成
        return text, {"applied": False, "reason": "zhconv_unavailable"}
    try:
        parts: list[str] = []
        kept_japanese = 0
        for chunk in _SENTENCE_SPLIT.split(text):
            if chunk and _KANA.search(chunk):
                parts.append(chunk)
                kept_japanese += 1
                continue
            parts.append(convert(chunk, "zh-cn"))
        simplified = "".join(parts)
    except Exception:  # noqa: BLE001 —— 转换失败保留原文
        return text, {"applied": False, "reason": "convert_failed"}
    if simplified == text:
        return text, {"applied": False, "converted": 0}
    changed = [
        f"{src}->{dst}" for src, dst in zip(text, simplified) if src != dst
    ]
    info: dict = {
        "applied": True,
        "converted": len(changed),
        "samples": changed[:12],
    }
    if kept_japanese:
        info["japanese_kept"] = kept_japanese
    return simplified, info


def strip_archaic_selfref(text: str) -> tuple[str, dict]:
    """把现代题材里的古风自称改成「我」；返回 (新文本, 留痕)。

    真机实测：都市短篇里父亲张口就是「老夫只能查票据」（16 次），另一篇是
    「本座」「在下」。「在下」会与「在下面／在下水道」撞车，所以只在后面
    紧跟标点或空白时才替换，宁可少改，不能把词改坏。
    """
    if not text:
        return text, {"applied": False, "replaced": []}
    replaced: list[str] = []

    def _swap(match: re.Match) -> str:
        replaced.append(match.group(0))
        return "我"

    new = text
    for word in _ARCHAIC_SELFREF:
        if word in new:
            new = re.sub(word, _swap, new)
    new = _ARCHAIC_ZAIXIA.sub(_swap, new)
    if new == text:
        return text, {"applied": False, "replaced": []}
    return new, {
        "applied": True,
        "replaced": replaced[:12],
        "count": len(replaced),
    }


def strip_scene_separators(text: str) -> tuple[str, dict]:
    """删掉正文里单独成行的 `---` 场景分隔线；返回 (新文本, 留痕)。

    只删「整行只有连字符与空格」的行：`——` 破折号、`-3` 负数、列表符号
    都不命中。删完把连续空行压回一个，避免留下双空行。
    """
    if not text:
        return text, {"applied": False, "count": 0}
    lines = text.splitlines()
    kept = [ln for ln in lines if not _SCENE_SEPARATOR_LINE.fullmatch(ln)]
    removed = len(lines) - len(kept)
    if not removed:
        return text, {"applied": False, "count": 0}
    new = _BLANK_LINES.sub("\n\n", "\n".join(kept))
    return new, {"applied": True, "count": removed}


def strip_embedded_latin(text: str) -> tuple[str, dict]:
    """清掉中文行文里的**小写**英文：粘连碎片与独立单词都清，保留专名与引语。

    - 粘连形态（汉字-英文-汉字）：「外婆的icates留在」→「外婆留在」；
    - 独立单词（汉字 英文 汉字，可有空格）：「修过 countless 水箱」→
      「修过水箱」；两侧空白一并删掉，不留双空格；
    - 不动的：含大写的词（iPhone/OK）、数字+单位（5km）、`LATIN_KEEP`
      里的常见缩写（ai/app/wifi…）；
    - **不动被引用的原话**：词前紧挨说/道/问/喊了一声这类提示语
      （「他说 hello 就走了」），或词附近有假名等非中文文字系统时保留。

    先处理「的+英文」，连同“的”一起删，避免留下病句；其余只删英文本身。
    """
    if not text:
        return text, {"applied": False, "removed": []}
    removed: list[str] = []
    kept: list[str] = []

    def _near_other_script(src: str, start: int, end: int) -> bool:
        """词的前后窗口里有没有非中文文字系统（假名/谚文/西里尔…）。"""
        window = src[
            max(0, start - _OTHER_SCRIPT_WINDOW): end + _OTHER_SCRIPT_WINDOW
        ]
        return bool(_OTHER_SCRIPT.search(window))

    def _quoted_utterance(src: str, start: int, end: int) -> bool:
        """词前（或词后「，他说」）有引语提示语 → 被引用的原话，不是串词。"""
        prefix = src[max(0, start - _OTHER_SCRIPT_WINDOW):start]
        if _SPEECH_CUE_BEFORE.search(prefix):
            return True
        suffix = src[end:end + _OTHER_SCRIPT_WINDOW]
        return bool(_SPEECH_CUE_AFTER.search(suffix))

    def _keep_word(word: str) -> bool:
        return word.lower() in LATIN_KEEP

    def _drop_de(match: re.Match) -> str:
        if _keep_word(match.group(1)):
            kept.append("的" + match.group(1))
            return match.group(0)
        removed.append("的" + match.group(1))
        return ""

    def _drop_latin(match: re.Match) -> str:
        if _keep_word(match.group(1)):
            kept.append(match.group(1))
            return match.group(0)
        removed.append(match.group(1))
        return ""

    def _drop_standalone(match: re.Match) -> str:
        word = match.group(1)
        if (
            _keep_word(word)
            or _near_other_script(match.string, match.start(), match.end())
            or _quoted_utterance(match.string, match.start(), match.end())
        ):
            kept.append(word)
            return match.group(0)
        removed.append(word)
        return ""

    new = _DE_LOWER_LATIN.sub(_drop_de, text)
    new = _SEP_LOWER_LATIN.sub(_drop_latin, new)
    new = _GLUED_LOWER_LATIN.sub(_drop_latin, new)
    new = _STANDALONE_LOWER_LATIN.sub(_drop_standalone, new)
    if new == text:
        return text, {"applied": False, "removed": []}
    return new, {
        "applied": True,
        "removed": removed[:12],
        "kept": kept[:12],
        "count": len(removed),
    }
