"""规则卡写库证据门禁（P1）。

## 为什么需要

R55 数据质量基线：book 级规则卡 158 张里 102 张 active，恰好全部能定位到
`source.evidence` 的逐字引文；但这是**当前巧合**，抽取/补卡链路并没有强制。
只要模型给出一条没有原文依据的规则，它仍会以 active 进入生成。

本模块在 pipeline 末尾统一核验：

- 取整本语料（去空白归一化）；
- 从 `source.evidence`（high/low/quote…）提取候选引文；
- 引文要能定位（容忍存库时的 `/`、换行、省略号拼接）；
- 无引文或定位失败 → 降级为 `weak`（`weak` 不参与生成检索），
  并在 `source.evidence_gate` 记录原因；
- `manual_` 开头的用户手建卡不在此管辖。
"""
from __future__ import annotations

import logging
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import NovelChunk, StyleRuleCard

log = logging.getLogger(__name__)

#: 引文最短可定位片段（中文短句 6 字即可有意义；再短容易误判）。
MIN_SEGMENT = 6
#: 引文字段长度上限（超过视为整段/异常，不作为引文）。
MAX_QUOTE_CHARS = 400


def _norm(text: object) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def corpus_text(db: Session, novel_id: int) -> str:
    """整本正文（去空白归一化前）。"""
    row = db.query(func.group_concat(NovelChunk.text, "")).filter(
        NovelChunk.novel_id == novel_id
    ).scalar()
    return str(row or "")


def collect_quotes(value: object, out: list[str], depth: int = 0) -> None:
    """从 source JSON 中提取引文候选（只认已知证据键，避免把规则正文当证据）。"""
    if depth > 4:
        return
    if isinstance(value, str):
        text = value.strip()
        if 6 <= len(text) <= MAX_QUOTE_CHARS:
            out.append(text)
        return
    if isinstance(value, dict):
        for key in ("quote", "quotes", "evidence", "text", "rule", "sample",
                    "high", "low", "pair", "original", "rewritten"):
            if key in value:
                collect_quotes(value[key], out, depth + 1)
        return
    if isinstance(value, list):
        for item in value[:20]:
            collect_quotes(item, out, depth + 1)


def quote_located(quote: str, text_n: str) -> bool:
    """引文可定位：容忍分隔符/省略号拼接（与 R55 审计同口径）。"""
    q = _norm(quote)
    if len(q) >= MIN_SEGMENT and q in text_n:
        return True
    for seg in re.split(r"[|/]|…+|\.{3,}", q):
        seg = seg.strip()
        if len(seg) >= MIN_SEGMENT and seg in text_n:
            return True
    return False


def enforce_card_evidence(db: Session, novel_id: int) -> dict:
    """核验本书全部书级卡；无证据/不可定位 → weak。返回计数与明细。"""
    text_n = _norm(corpus_text(db, novel_id))
    cards = db.scalars(
        select(StyleRuleCard).where(StyleRuleCard.project_id == 0)
    ).all()
    summary = {"checked": 0, "active": 0, "demoted_no_quote": 0,
               "demoted_not_located": 0, "located": 0, "skipped_manual": 0}
    changed = False
    for card in cards:
        source = card.source if isinstance(card.source, dict) else {}
        try:
            card_novel = int(source.get("novel_id") or 0)
        except (TypeError, ValueError):
            card_novel = 0
        if card_novel != int(novel_id):
            continue
        if str(card.card_id or "").startswith("manual_"):
            summary["skipped_manual"] += 1
            continue
        summary["checked"] += 1
        quotes: list[str] = []
        collect_quotes(source, quotes)
        located = [q for q in quotes if quote_located(q, text_n)]
        if quotes and located:
            gate = {"status": "located", "quotes": len(quotes),
                    "located": len(located)}
            summary["located"] += 1
        elif quotes:
            gate = {"status": "not_located", "quotes": len(quotes)}
            summary["demoted_not_located"] += 1
            card.status = "weak"
        else:
            gate = {"status": "no_quote"}
            summary["demoted_no_quote"] += 1
            card.status = "weak"
        if gate["status"] != "located":
            changed = True
        new_source = dict(source)
        new_source["evidence_gate"] = gate
        card.source = new_source
        changed = True
    if changed:
        db.commit()
    summary["active"] = sum(
        1 for card in cards
        if card.status == "active"
        and not str(card.card_id or "").startswith("manual_")
        and (card.source or {}).get("evidence_gate", {}).get("status") == "located"
    )
    return summary
