"""短篇终稿的字符级兜底：繁转简 + 清理汉字间夹带的英文碎片。

模型偶发会写出「請 / 說 / 這」这类繁体字，或把英文碎片夹进汉字
（真机实测「外婆的icates留在棉布上的针脚」）。提示词无法百分百约束，
短篇落库前统一做确定性清理，保证读者看到的是干净的简体正文。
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
_SEP_LOWER_LATIN = re.compile(r"[-_]([a-z]{2,})(?=[\u4e00-\u9fff])")


def to_simplified(text: str) -> tuple[str, dict]:
    """把文本里的繁体字转成简体；返回 (新文本, 留痕)。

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
        simplified = convert(text, "zh-cn")
    except Exception:  # noqa: BLE001 —— 转换失败保留原文
        return text, {"applied": False, "reason": "convert_failed"}
    if simplified == text:
        return text, {"applied": False, "converted": 0}
    changed = [
        f"{src}->{dst}" for src, dst in zip(text, simplified) if src != dst
    ]
    return simplified, {
        "applied": True,
        "converted": len(changed),
        "samples": changed[:12],
    }


def strip_embedded_latin(text: str) -> tuple[str, dict]:
    """清掉夹在汉字之间的**小写**英文碎片；保留 iPhone/OK 这类含大写的词。

    只处理「汉字-英文-汉字」这种粘连形态：正常的品牌名（iPhone）或独立英文
    （OK）不在此列。先处理「的+英文」，连同“的”一起删，避免留下病句；
    其余小写英文碎片只删英文本身。
    """
    if not text:
        return text, {"applied": False, "removed": []}
    removed: list[str] = []

    def _drop_de(match: re.Match) -> str:
        removed.append("的" + match.group(1))
        return ""

    def _drop_latin(match: re.Match) -> str:
        removed.append(match.group(1))
        return ""

    new = _DE_LOWER_LATIN.sub(_drop_de, text)
    new = _SEP_LOWER_LATIN.sub(_drop_latin, new)
    new = _GLUED_LOWER_LATIN.sub(_drop_latin, new)
    if new == text:
        return text, {"applied": False, "removed": []}
    return new, {
        "applied": True,
        "removed": removed[:12],
        "count": len(removed),
    }
