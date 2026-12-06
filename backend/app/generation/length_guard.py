# -*- coding: utf-8 -*-
"""篇幅上限的落库闸：压缩后仍超 120% 的终稿不得成为正式正文。

为什么单独一层：压缩本身在 `_rewrite_rounds` 末尾复用现成
`_compression_round` 跑过一次（`path="compression"`）。这里只做写库前的
最后一道判定——把「压缩后仍超」从一句留痕升级成阻断，且与生成链共用
`quality.length_path` 那一把尺，不新增常量、不改 `LENGTH_LIMIT_RATIO`。

下限（<80%）不在这里处理：仍按既有口径只留痕，本轮只补上限这一侧。
"""
from __future__ import annotations

from app.style.consistency import char_count, hanzi_count, length_limits

#: 短篇允许的超限倍数（相对 1.2× 硬上限，即约 3× 目标字数）。
#: 超过这个量视为跑飞，仍走 `LengthBlocked`；1.2×–3× 之间只告警不拦截。
SHORT_LENGTH_ACCEPT_MULTIPLIER = 2.5


class LengthBlocked(RuntimeError):
    """终稿超过篇幅上限、压缩后仍未压回：这一段不保存。

    与 `StructureBlocked` 同一条纪律——在 `_commit_segment` 写库前抛，本章
    不产生 Generation 行。异常自带 `to_dict()`，路由把它翻成 422 + blocked 明细。
    """

    def __init__(self, *, segment_no: int, label: str, evidence: dict):
        self.segment_no = segment_no
        self.label = label
        self.evidence = evidence
        super().__init__(
            f"第 {segment_no} 段（{label}）没有保存：终稿 {evidence['chars']} 字，"
            f"超过上限 {evidence['limit']} 字，压缩后仍然超"
        )

    def to_dict(self) -> dict:
        return {
            "status": "blocked",
            "blocked_by": "length_over_limit",
            "segment_no": self.segment_no,
            "chapter_label": self.label,
            **self.evidence,
        }


class LengthShrunk(RuntimeError):
    """重写把正文写短到地板以下：这一段不保存，旧正文不动。

    用户口径（2026-12-02）：重写**可以写多，不能写少**；写多了作者自己拆。
    上限不再自动压缩/拦截，但「写少」必须失败关闭，否则一次重写就可能把
    3000 字的章压成 2000 字。
    """

    def __init__(self, *, segment_no: int, label: str, evidence: dict):
        self.segment_no = segment_no
        self.label = label
        self.evidence = evidence
        super().__init__(
            f"第 {segment_no} 段（{label}）没有保存：重写后 {evidence['chars']} 字，"
            f"低于原文 {evidence['before_chars']} 字的地板 "
            f"{evidence['floor_ratio']:.0%}"
        )

    def to_dict(self) -> dict:
        return {
            "status": "blocked",
            "blocked_by": "length_under_floor",
            "segment_no": self.segment_no,
            "chapter_label": self.label,
            **self.evidence,
        }


def _is_short(project) -> bool:
    return (
        str(getattr(project, "work_type", None) or "serial").strip().lower()
        == "short"
    )


def length_block_evidence(project, text: str,
                          quality: dict | None) -> dict | None:
    """终稿超上限的证据；未超返回 None。

    上限优先取生成链已算好的 `quality.length_path.limit`（与压缩轮同一把尺）；
    缺省（直连 engine 的旧调用）才按项目既有 `generation_length` 现算。

    短篇（`work_type=short`）**放宽**：模型写短篇时经常超字数，但整篇被拒
    比篇幅略长更糟。超过 1.2× 目标仍接受（由 engine 记 warning），只有超过
    上限的 `SHORT_LENGTH_ACCEPT_MULTIPLIER` 倍才按异常拦截，防跑飞。
    """
    path = (quality or {}).get("length_path") or {}
    limit = path.get("limit")
    if limit is None:
        budget = getattr(project, "generation_length", None)
        if not budget:
            return None
        limit = length_limits(budget)["max"]
    # 与下限同一个数：`char_count` = len(text)，含标点与换行。
    chars = char_count(text)
    if chars <= int(limit):
        return None
    if _is_short(project) and chars <= int(limit) * SHORT_LENGTH_ACCEPT_MULTIPLIER:
        return None
    return {
        "chars": chars,
        "hanzi": hanzi_count(text),
        "limit": int(limit),
        "path": path.get("path"),
        "compression_accepted": bool(path.get("compression_accepted")),
        "still_over_limit": True,
    }
