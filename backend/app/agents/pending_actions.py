"""待确认动作（pending action）的字段契约与构造器。

## 为什么单独成模块

助手页瘦身后只有一条对话流。agent 在回答里附上「结论 + 证据」，遇到需要
**写操作**（提提案 / 调动生成）时不自己动手，而是在对话流里插一张**待确认
卡片**；用户点确认后，前端拿卡片里服务端给好的 `endpoint` + `method` + `body`
原样发请求。

两个结构性理由让本模块独立于 `app/routers/assistant.py`：

1. **静态扫描约束**：`tests/test_assistant_readonly.py::test_assistant_router_has_no_write_path`
   对 `routers/assistant.py` 做源码级断言，要求 `"/proposals"` 与 `"/versions"`
   两个子串**不出现在该文件里**（assistant router 不得暴露 EditProposal /
   Version 写入端点）。把端点表放进 `assistant.py` 会直接打破这条既有回归。
2. **方向**：本模块只被 router 单向依赖，不 import 任何 router / 业务模块，
   与 `assistant_shared` 的分层约定一致。

## 契约（服务端负责拼好请求体）

```python
{
    "kind": "proposal" | "invoke_generation",
    "title": "一句话说明要做什么",
    "detail": {...},        # 前端渲染所需的全部字段（前端不自己拼请求）
    "endpoint": "/api/assistant/proposals",
    "method": "POST",
    "body": {...},          # 完整的请求体，前端原样回传
}
```

**服务端负责把请求体拼好**，前端不参与构造——避免前后端各拼一半导致漂移。

## 纪律：只「提出」，不执行

本模块**不**发任何 HTTP 请求、**不**碰 db。写操作的唯一执行路径仍是用户点
确认后由前端调既有端点（`POST /api/assistant/proposals` 创建 pending 提案，
再走 approve → apply；`POST /api/assistant/invoke-generation` 调动生成）。
`regenerate_segment` 会覆盖已有段落，属于危险动作，卡片用
`detail.destructive=True` + 文案双重标注，让前端能与「新建提案」区分开。

本轮只实现 `invoke_generation` 的**提出**：`proposal` 类型的 body 绕不开
`after_text`——那是用户要敲下的新正文，服务端替用户写就是越权
（见 `assistant_proposals.CreateProposalRequest` 的红线之二）。因此
`proposal` 的构造器保留并被测试覆盖，但**本轮不由 `/qa` 自动提出**。
"""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from app.agents.card_collect import collect_pending_cards

# ====================================================================
# 契约常量
# ====================================================================

PENDING_ACTION_KINDS: tuple[str, ...] = (
    "proposal", "invoke_generation", "ingest_attachment", "choice",
    "action_proposal",
    # ---- 批次二（2026-12-08）：写操作全部放权给 agent，统一走确认卡片 ----
    # 这些操作此前只能在前端页面点；现在 agent 可以**提出**，用户点确认后
    # 由前端原样回传服务端拼好的端点与请求体。破坏性操作额外要求用户在卡上
    # 输入 confirm_phrase（二次确认），不合成一次点击。
    "snapshot_rollback",
    "snapshot_rollback_group",
    "version_restore",
    "proposal_apply",
    "proposal_apply_selected",
    "distill_start",
    "distill_resume",
    "lens_distill_start",
    "rule_induction_start",
    "persona_save",
    "voice_cards_build",
    "style_narrative_repair",
    "distill_apply",
    "kg_rebuild",
    "kg_worker_requeue",
    "kg_worker_recover",
    "kg_worker_backfill",
    "kg_exemption_delete",
    "bible_character_remove",
    "corpus_clean",
    "genre_pack_research",
    "character_deep_start",
    # 章纲编辑（2026-12-08 补写）：单章改写 / 单章清空。
    "chapter_outline_put",
    "chapter_outline_remove",
    # 素材包与设定卡（2026-12-08 收敛项目资产）：增 / 改 / 删。
    "material_add",
    "material_update",
    "material_delete",
    "story_card_add",
    "story_card_update",
    "story_card_delete",
    # 力量体系 / 副本结构 / 人物模板（2026-12-08 收敛项目资产的第二段）。
    "power_system_save",
    "power_system_clear",
    "dungeons_save",
    "dungeons_clear",
    "character_template_apply",
    "character_template_clear",
    # 角色卡 / 全书摘要 / 流派方法包（2026-12-09 收敛剩余隐藏页）。
    "character_card_save",
    "book_digest_start",
    "genre_pack_save",
    "genre_pack_toggle",
    "genre_pack_delete",
)

#: kind → 用户确认后前端实际调用的端点（模板；带 `{}` 的须由调用方给路径参数）。
#:
#: 唯一真源。卡片里的 `endpoint` 只能从这里取，不接受调用方传入——
#: 否则「agent 说要提案、前端打到 /invoke-generation」这类漂移无从发现。
_ENDPOINT_BY_KIND: Mapping[str, str] = {
    "ingest_attachment": "/api/assistant/attachments/ingest",
    "proposal": "/api/assistant/proposals",
    "invoke_generation": "/api/assistant/invoke-generation",
    # 动作提案：确认后**创建**一条待批的动作提案行（不是执行它）——
    # 执行仍然是人再点一次「批准 / 执行」之后的事。
    "action_proposal": "/api/assistant/action-proposals",
    # ---- 批次二 ----
    "snapshot_rollback": "/api/assistant/snapshots/rollback",
    "snapshot_rollback_group": "/api/assistant/snapshots/rollback-group",
    "version_restore": "/api/assistant/versions/{version_id}/restore",
    "proposal_apply": "/api/assistant/proposals/{proposal_id}/apply",
    "proposal_apply_selected": "/api/assistant/proposals/apply-selected",
    "distill_start": "/api/projects/{project_id}/distill",
    "distill_resume": "/api/projects/{project_id}/distill/resume",
    # 镜头蒸馏与文风提炼共用 POST /distill，靠 body.kind 区分产物。
    "lens_distill_start": "/api/projects/{project_id}/distill",
    "rule_induction_start": "/api/projects/{project_id}/rule-induction",
    "persona_save": "/api/projects/{project_id}/style-narrative/personas",
    "voice_cards_build": "/api/projects/{project_id}/voice-cards",
    "style_narrative_repair": "/api/projects/{project_id}/style-narrative/repair",
    "distill_apply": "/api/projects/{project_id}/style-distills/apply",
    "kg_rebuild": "/api/projects/{project_id}/build-kg-from-generations",
    "kg_worker_requeue": "/api/projects/{project_id}/kg-v3/worker/requeue",
    "kg_worker_recover": "/api/projects/{project_id}/kg-v3/worker/recover",
    "kg_worker_backfill": "/api/projects/{project_id}/kg-v3/worker/backfill",
    "kg_exemption_delete": "/api/projects/{project_id}/kg-v3/exemptions",
    "bible_character_remove": "/api/projects/{project_id}/bible/characters/remove",
    "corpus_clean": "/api/assistant/clean-corpus",
    "genre_pack_research": "/api/genre-packs/research",
    "character_deep_start": "/api/projects/{project_id}/character-profiles/deep",
    # 章纲编辑：单章 PUT / 单章 DELETE（DELETE 的指纹走 query）。
    "chapter_outline_put": "/api/projects/{project_id}/chapter-outline/{chapter}",
    "chapter_outline_remove": "/api/projects/{project_id}/chapter-outline/{chapter}",
    # 素材包 / 设定卡
    "material_add": "/api/projects/{project_id}/materials",
    "material_update": "/api/projects/{project_id}/materials/{material_id}",
    "material_delete": "/api/projects/{project_id}/materials/{material_id}",
    "story_card_add": "/api/projects/{project_id}/story-cards",
    "story_card_update": "/api/projects/{project_id}/story-cards/{card_id}",
    "story_card_delete": "/api/projects/{project_id}/story-cards/{card_id}",
    # 力量体系 / 副本结构：都走整表保存（POST），清空用空结构。
    "power_system_save": "/api/projects/{project_id}/power-system",
    "power_system_clear": "/api/projects/{project_id}/power-system",
    "dungeons_save": "/api/projects/{project_id}/dungeons",
    "dungeons_clear": "/api/projects/{project_id}/dungeons",
    # 人物模板：应用 POST / 取消应用 DELETE（都只动项目引用，不删模板库）。
    "character_template_apply": "/api/projects/{project_id}/character-templates/apply",
    "character_template_clear": "/api/projects/{project_id}/character-template",
    # 角色卡：整张卡保存（端点按角色名 upsert）。
    "character_card_save": "/api/projects/{project_id}/character-cards",
    # 全书摘要：提交后台任务（立即返回 job_id）。
    "book_digest_start": "/api/projects/{project_id}/digests",
    # 流派方法包：保存（upsert）/ 启停 / 删除。
    "genre_pack_save": "/api/genre-packs",
    "genre_pack_toggle": "/api/genre-packs/{pack_id}",
    "genre_pack_delete": "/api/genre-packs/{pack_id}",
}

#: kind → HTTP 方法。除删除豁免是 DELETE，其余都 POST。
_METHOD_BY_KIND: Mapping[str, str] = {
    "ingest_attachment": "POST",
    "proposal": "POST",
    "invoke_generation": "POST",
    "action_proposal": "POST",
    "snapshot_rollback": "POST",
    "snapshot_rollback_group": "POST",
    "version_restore": "POST",
    "proposal_apply": "POST",
    "proposal_apply_selected": "POST",
    "distill_start": "POST",
    "distill_resume": "POST",
    "lens_distill_start": "POST",
    "rule_induction_start": "POST",
    "persona_save": "POST",
    "voice_cards_build": "POST",
    "style_narrative_repair": "POST",
    "distill_apply": "POST",
    "kg_rebuild": "POST",
    "kg_worker_requeue": "POST",
    "kg_worker_recover": "POST",
    "kg_worker_backfill": "POST",
    "kg_exemption_delete": "DELETE",
    "bible_character_remove": "POST",
    "corpus_clean": "POST",
    "genre_pack_research": "POST",
    "character_deep_start": "POST",
    "chapter_outline_put": "PUT",
    "chapter_outline_remove": "DELETE",
    "material_add": "POST",
    "material_update": "PATCH",
    "material_delete": "DELETE",
    "story_card_add": "POST",
    "story_card_update": "PATCH",
    "story_card_delete": "DELETE",
    "power_system_save": "POST",
    "power_system_clear": "POST",
    "dungeons_save": "POST",
    "dungeons_clear": "POST",
    "character_template_apply": "POST",
    "character_template_clear": "DELETE",
    "character_card_save": "POST",
    "book_digest_start": "POST",
    "genre_pack_save": "POST",
    "genre_pack_toggle": "PATCH",
    "genre_pack_delete": "DELETE",
}

#: 需要用户在卡上输入确认词的 kind（破坏性 / 覆盖型）。
#:
#: 与 `detail.destructive` 是同一语义的两个落点：前者供前端渲染二次确认，
#: 后者供前端做危险色标。两者都由服务端写死，模型不得覆盖。
_DESTRUCTIVE_KINDS: frozenset[str] = frozenset({
    "snapshot_rollback",
    "snapshot_rollback_group",
    "version_restore",
    "proposal_apply",
    "proposal_apply_selected",
    "kg_rebuild",
    "kg_exemption_delete",
    "bible_character_remove",
    "chapter_outline_remove",
    "material_delete",
    "story_card_delete",
    "power_system_clear",
    "dungeons_clear",
    "genre_pack_delete",
})


# ====================================================================
# 构造器
# ====================================================================


def build_pending_action(
    *,
    kind: str,
    title: str,
    detail: Mapping[str, Any],
    body: Mapping[str, Any],
    path_params: Mapping[str, Any] | None = None,
    query: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """组装一张待确认卡片，并对每个字段 fail loud 校验。

    校验不是形式主义：卡片是**服务端替前端做的决定**，一旦 kind 与 endpoint
    对不上、body 不是 dict、title 为空，用户点确认时才会以一个语义错乱的
    请求打出去——那时排查成本远高于在这里抛错。

    Args:
        kind: `PENDING_ACTION_KINDS` 之一。
        title: 一句话说明要做什么（用户据此判断要不要点确认）。
        detail: 前端渲染所需的全部字段。本函数**不**校验其内部结构
            （各 kind 自负），只要求是可 JSON 序列化的 mapping。
        body: 完整请求体，前端原样回传。
        path_params: 端点模板里的路径参数（如 project_id / version_id）。
            模板带 `{}` 却没给会直接报错，而不是把 `{version_id}` 发给后端。
        query: 附加到端点的查询参数（如删除豁免的 rule / entity）。

    Returns:
        符合契约的卡片 dict。

    Raises:
        ValueError: kind 未知、title 为空、detail/body 不是 mapping、
            body 含非 JSON 可序列化值，或端点模板缺路径参数。
    """
    if kind not in _ENDPOINT_BY_KIND:
        raise ValueError(
            f"未知的 pending action kind {kind!r}；"
            f"合法取值 {list(PENDING_ACTION_KINDS)}"
        )
    if not (title or "").strip():
        raise ValueError("pending action 的 title 不能为空：用户靠它判断要不要点确认")
    if not isinstance(detail, Mapping):
        raise ValueError(f"detail 必须是 mapping，收到 {type(detail).__name__}")
    if not isinstance(body, Mapping):
        raise ValueError(f"body 必须是 mapping，收到 {type(body).__name__}")

    payload = dict(body)
    try:
        import json

        json.dumps(payload, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"body 不可 JSON 序列化：{exc}") from exc

    endpoint = _ENDPOINT_BY_KIND[kind]
    if "{" in endpoint:
        # 路径参数是身份信息（版本 id / 提案 id / 项目 id），必须由服务端在
        # 构造卡时填好；漏填会让前端把一个带占位符的地址发出去。
        try:
            endpoint = endpoint.format(**dict(path_params or {}))
        except KeyError as exc:
            raise ValueError(
                f"{kind}: 端点 {endpoint!r} 缺少路径参数 {exc.args[0]!r}"
            ) from exc
    if query:
        from urllib.parse import urlencode

        pairs = {k: v for k, v in query.items() if v is not None}
        if pairs:
            endpoint = f"{endpoint}?{urlencode(pairs)}"

    card_detail = dict(detail)
    if kind in _DESTRUCTIVE_KINDS:
        # 破坏性操作的二次确认由服务端写死：模型不能把「输入确认词」这一步
        # 说成「点一下就好」。
        card_detail["destructive"] = True
        card_detail.setdefault("confirm_phrase", "确认执行")
    elif card_detail.get("destructive") is True:
        # 非破坏性 kind 也不允许出现「标了危险却没给确认词」的半截状态。
        card_detail.setdefault("confirm_phrase", "确认执行")

    return {
        "kind": kind,
        "title": title.strip(),
        "detail": card_detail,
        "endpoint": endpoint,
        "method": _METHOD_BY_KIND[kind],
        "body": payload,
    }


def build_operation_card(
    *,
    kind: str,
    title: str,
    detail: Mapping[str, Any],
    body: Mapping[str, Any],
    path_params: Mapping[str, Any] | None = None,
    query: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """批次二统一入口：构造一张「写操作」待确认卡。

    与 `build_pending_action` 的唯一区别是语义：本函数只服务
    `propose_operation`（模型驱动），把「破坏性判定 + 确认词」集中在这里，
    调用方（registry）不需要自己记得给 destructive 卡补 confirm_phrase。
    """
    if kind not in _DESTRUCTIVE_KINDS and kind not in _ENDPOINT_BY_KIND:
        raise ValueError(f"未登记的写操作 kind {kind!r}")
    return build_pending_action(
        kind=kind,
        title=title,
        detail=detail,
        body=body,
        path_params=path_params,
        query=query,
    )


def collect_operation_cards(
    tool_results: Mapping[str, Any] | None, project_id: int
) -> list[dict[str, Any]]:
    """从工具结果里收集 `propose_operation` 产出的卡片。

    工具循环里同名工具可能被调用多次（key 带 `:1` 之类的后缀），所以按
    前缀匹配而不是写死名字。只收 `ok=True` 且 body.project_id 属于本项目
    的卡：跨项目的卡点确认必然 404，等于骗用户点一次。
    """
    cards: list[dict[str, Any]] = []
    for name, value in (tool_results or {}).items():
        if not str(name).startswith("propose_operation"):
            continue
        if not isinstance(value, Mapping):
            continue
        card = value.get("pending_action") or value.get("card")
        if not isinstance(card, Mapping):
            continue
        body = card.get("body")
        if not isinstance(body, Mapping):
            continue
        if body.get("project_id") not in (None, project_id):
            continue
        cards.append(dict(card))
    return cards


# ====================================================================
# invoke_generation 卡片的提出（确定性，不调模型）
# ====================================================================
#
# 为什么用确定性关键词而不是让模型吐结构化输出：
# - 卡片会触发写操作，**误提**的代价是用户被无意义的确认弹窗打断；
#   漏提的代价只是少一次自动化（用户仍可自己发起），两者不对称 → 宁可漏不可错。
#   （F4 后这条不对称被**部分**修正：漏提的本质代价不是「少一次自动化」，
#   而是「模型在回答里吐了一段无处落地的新正文，读起来像已经改好了」——
#   这是误导。故 `_REWRITE_MARKERS` 收词放宽，但仍不收单字「改」这类
#   在疑问句里高频出现的词。见该常量的注释。）
# - `AssistantInvokeGenerationRequest` 要求 `instruction` 非空且是
#   「用户原话/意图」。我们直接把用户 query 原样回传，恰好满足该契约，
#   也让审计链里的 `AgentRun.note` 留着用户自己的措辞。

#: 触发「重写已有段」的动词。命中后必须同时解析出段号，否则不提卡
#: （段号缺失 → 前端确认后必然 404，提卡等于骗用户点一次必然失败的按钮）。
#:
#: 「改成 / 改为 / 修改 / 替换」这四个是中文里最高频的「改这段」说法，
#: 之前漏掉：用户说「把第 2 段改成张伟走进了会议室」时一张卡都不弹，
#: 模型直接在回答里吐了一大段新正文。虽然没写库（红线没破），但读起来
#: 像「已经替你改好了」，实际无处落地——是**误导**，比不弹卡更糟。
#: 漏提一次的代价因此被上调：不再只看作「少一次自动化」，而是「给了
#: 一句无处落地的承诺」，故下表在保持祈使语义的前提下尽量收全。
#:
#: 收词边界：
#: - 收**双字及以上、明确是祈使**的说法；
#: - 不收单字「改」——「这段改得怎么样」「改了哪几段」是提问，
#:   收了就会对大量疑问句误弹卡；
#: - 「修改」会命中「怎么修改第 2 段」这类问法，属于已知的可接受误提
#:   （卡片要用户点确认才执行，取消即无事发生）。
_REWRITE_MARKERS: tuple[str, ...] = (
    "重写",
    "重生成",
    "重新生成",
    "重新写",
    "改写",
    "重做",
    "重写一遍",
    # —— 补进来的高频说法（F4）——
    "改成",
    "改为",
    "修改",
    "替换",
    "重新改",
    "改掉",
    "换掉",
    "改一改",
    "改一下",
)

#: 触发「续写下一段」的动词。刻意不含单字「写」——「这段写得好吗」是提问，
#: 不是指令；宁可漏提。
_CONTINUE_MARKERS: tuple[str, ...] = (
    "续写",
    "接着写",
    "往下写",
    "接着往下写",
    "继续写",
    "继续生成",
    "写下一段",
    "生成下一段",
    "下一段",
    "后面追加",
    "追加到后面",
)

#: 阿拉伯数字段号：`第 3 段` / `第3段` / `segment 3` / `seg=3`。
_SEGMENT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"第\s*(\d+)\s*段"),
    re.compile(r"segment[\s_]*(\d+)", re.IGNORECASE),
    re.compile(r"seg\s*[=:]\s*(\d+)", re.IGNORECASE),
)

#: 汉字数字段号：`第三段` / `第十段`。中文语境下比阿拉伯数字更常见。
_CN_SEGMENT_PATTERN = re.compile(r"第\s*([零一二两三四五六七八九十]{1,3})\s*段")

_CN_DIGITS: Mapping[str, int] = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def _cn_number_to_int(text: str) -> int | None:
    """汉字数字（1-99）→ int；无法解析时返回 None。

    只覆盖到 99：段号超过 99 的中文写法（第一百零三段）在现实里不存在，
    为它维护一套解析器不值得。解析不了就不提卡（fail closed）。
    """
    if not text:
        return None
    if "十" not in text:
        total = 0
        for ch in text:
            if ch not in _CN_DIGITS:
                return None
            total = total * 10 + _CN_DIGITS[ch]
        return total
    head, _, tail = text.partition("十")
    tens = 1 if head == "" else _CN_DIGITS.get(head)
    if tens is None:
        return None
    if tail == "":
        return tens * 10
    if len(tail) != 1 or tail not in _CN_DIGITS:
        return None
    return tens * 10 + _CN_DIGITS[tail]


def extract_segment_no(query: str) -> int | None:
    """从用户 query 里解析段号；解析不出返回 None。

    多个模式命中时取**最小**的段号：用户说「对比第 2 段和第 5 段」是在提问，
    不是在要求重写——真要重写时只会指一段。取最小只是确定性的兜底，
    真正的闸门是 `_REWRITE_MARKERS` 必须同时命中。
    """
    found: list[int] = []
    for pattern in _SEGMENT_PATTERNS:
        for match in pattern.finditer(query or ""):
            found.append(int(match.group(1)))
    for match in _CN_SEGMENT_PATTERN.finditer(query or ""):
        value = _cn_number_to_int(match.group(1))
        if value is not None:
            found.append(value)
    return min(found) if found else None


def collect_text_edit_cards(tool_results: Mapping[str, Any] | None,
                            project_id: int) -> list[dict[str, Any]]:
    """从工具结果里把「改写」卡收进对话流（只收**可信**的那些）。

    只认 `propose_text_edit` / `propose_text_fix` 等 `propose_*` 工具产出、
    端点为提案创建端点、且 body.project_id 属于本项目的卡。按工具名前缀收
    而不是写死名字：agent 换用另一个起草工具时卡不会静默丢失。
    """
    return collect_pending_cards(
        tool_results, project_id,
        kind="proposal", endpoint="/api/assistant/proposals",
    )


def build_text_edit_proposal_action(
    *,
    project_id: int,
    proposal_type: str,
    target_kind: str,
    target_id: str,
    draft: str,
    reason: str = "",
    risk_level: str | None = None,
    from_issue: str | None = None,
    evidence: list[Mapping[str, Any]] | None = None,
    target_chars: int = 0,
    before_text: str | None = None,
) -> dict[str, Any]:
    """组装一张「改写」待确认卡（**不落库**），带一份**可编辑的草稿**。

    ## 为什么有草稿

    提案的 `after_text` **必须由用户填写** —— 服务端替用户写新正文就是越权。
    但 agent 能起草「改哪儿、改成什么」的大致样子，把它给用户当**草稿**，
    用户在卡上改或原样确认 —— 落库的是**用户确认时看到的那一版**，不是 agent 的原版。

    `detail.draft_field` 告诉前端「body 里哪个字段是可编辑的草稿」——
    前端只覆盖**用户输入的那一个字段**，协议字段仍由服务端下发。
    """
    if not (draft or "").strip():
        raise ValueError('草稿不能为空：改写提案要说明改成什么')
    from app.agents import proposals as proposal_lib

    # 编码校验必须早于卡片：乱码草稿不能出现在「点确认就写入」的卡上。
    # 明确拒绝整份 JSON 目标里的非法 JSON / 非对象，别等确认时才 422。
    draft_text = proposal_lib.ensure_encoding_clean(str(draft), field="草稿 after_text")
    if proposal_type == "fact_resolution" or target_kind == "project_plot_bible":
        import json

        try:
            parsed = json.loads(draft_text)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"整份剧情圣经草稿必须是合法 JSON 对象：{exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("整份剧情圣经草稿必须是 JSON 对象（plot_bible 是 dict）")
        # JSON 转义 \ufffd 解析后才是真正的替换字符；对规范文本再查一次。
        proposal_lib.ensure_encoding_clean(
            json.dumps(parsed, ensure_ascii=False), field="草稿 after_text",
        )
    change = proposal_lib.describe_proposal_change(
        before_text, draft_text, proposal_type=str(proposal_type), target_kind=str(target_kind),
    )
    body: dict[str, Any] = {
        "project_id": int(project_id),
        "type": str(proposal_type),
        "target_kind": str(target_kind),
        "target_id": str(target_id),
        "after_text": str(draft),
        "reason": str(reason or ""),
    }
    if risk_level:
        body["risk_level"] = str(risk_level)
    if from_issue:
        # 关联的诊断结论：服务端已经按 issue id 取好了建议与证据，
        # 这里只把引用带上（写路径会用它再核一遍）。
        body["from_issue"] = str(from_issue)
    if evidence:
        body["evidence"] = [dict(e) for e in evidence]
    return build_pending_action(
        kind="proposal",
        title="改写一段内容（草稿可以先改）",
        detail={
            "type": str(proposal_type),
            "target_kind": str(target_kind),
            "target_id": str(target_id),
            "draft_field": "after_text",
            "draft_editable": True,
            "draft_notice": "这是助手的草稿，可以直接改；确认后才会存成待批提案。",
            "requires_confirmation": True,
            "from_issue": str(from_issue) if from_issue else "",
            # 原文多长：用户要能一眼看出「这一改是不是把大半段删了」。
            "target_chars": int(target_chars or 0),
            # 整份文本改动面：编码已校验 + 告诉用户实际改了几处，避免盲确认。
            "diff_summary": str(change["summary"]),
            **({"changed_fields": int(change["changed_count"])}
               if change.get("kind") == "json" else {}),
        },
        body=body,
    )


def build_action_proposal_action(
    *,
    project_id: int,
    kind: str,
    title: str,
    detail: Mapping[str, Any] | None = None,
    action_endpoint: str,
    action_method: str = "POST",
    action_body: Mapping[str, Any] | None = None,
    params: Mapping[str, Any] | None = None,
    risk_level: str = "low",
    options: list[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """组装一张「动作提案」待确认卡（**不落库**）。

    这张卡的语义是「要不要提这个动作」：用户点确认 → 前端把 body 原样发给
    `/api/assistant/action-proposals` → 服务端**创建**一条 pending 的动作提案行。
    执行那个动作是**再点一次**的事（批准 → 执行），仍然不合成一键。

    为什么要「提」和「做」分成两次点击：审批是人的判断，执行是系统的动作；
    合成一次就取消了「先看清楚要做什么再决定」这一步。

    `options`：**需要用户决断的参数**（蒸馏用哪一档…）做成选项，跟这张卡
    合在一起而不是弹两张卡 —— 两张卡要人来对应，顺序一错就批错动作。
    每个选项的 `body_patch` 必须是**嵌好的**（作用在请求体的哪个位置由服务端
    决定），前端只做「合并 + 发送」，不参与构造。
    """
    body = {
        "project_id": int(project_id),
        "kind": str(kind),
        "title": str(title),
        "detail": dict(detail or {}),
        "action_endpoint": str(action_endpoint),
        "action_method": str(action_method),
        "action_body": dict(action_body or {}),
        "params": dict(params or {}),
        "risk_level": str(risk_level),
    }
    card_detail: dict[str, Any] = {
        "action_kind": kind,
        "risk_level": risk_level,
        "action_endpoint": action_endpoint,
        "requires_confirmation": True,
        **dict(detail or {}),
    }
    if options:
        card_detail["options"] = [dict(o) for o in options]
    return build_pending_action(
        kind="action_proposal",
        title=title,
        detail=card_detail,
        body=body,
    )


def propose_invoke_generation(
    *,
    project_id: int,
    query: str,
    has_segment: Callable[[int], bool],
) -> dict[str, Any] | None:
    """用户话里带明确生成指令时，提出一张 `invoke_generation` 待确认卡片。

    判定顺序（顺序本身是不变量）：

    1. **先查重写**：命中 `_REWRITE_MARKERS` 时必须解析出段号，且该段必须
       真实存在——否则不提卡。理由：`/invoke-generation` 对不存在的段号
       返回 404，提一张必然失败的卡等于骗用户点确认。
    2. **再查续写**：命中 `_CONTINUE_MARKERS` 且没有可解析的段号时，提
       `generate_next` 卡（段号由引擎分配，请求体里不能带 `segment_no`——
       `AssistantInvokeGenerationRequest` 的校验器会 422）。
    3. 都不命中 → 返回 None，调用方得到空列表。

    `has_segment` 由调用方注入（router 有 db，规则模块没有）：本模块保持
    纯函数、可离线测试，也避免在「判定是否提卡」这条路径上引入 db 依赖。

    Args:
        project_id: 路由层已校验存在的项目 id。
        query: 用户原话，原样进 `instruction`（审计链需要它）。
        has_segment: 段号 → 该段是否存在于本项目。

    Returns:
        卡片 dict，或 None（不该提卡）。
    """
    text = (query or "").strip()
    from app.agents.creative_intent import discussion_only
    if not text or discussion_only(text):
        return None

    segment_no = extract_segment_no(text)

    if any(marker in text for marker in _REWRITE_MARKERS):
        if segment_no is None:
            # 「重写一下」但没说哪段 → 不提卡。前端确认后必然 422。
            return None
        if not has_segment(segment_no):
            # 段不存在 → 确认后必然 404，同样不提。
            return None
        body: dict[str, Any] = {
            "project_id": project_id,
            "action": "regenerate_segment",
            "segment_no": segment_no,
            "instruction": text,
        }
        return build_pending_action(
            kind="invoke_generation",
            title=f"重写第 {segment_no} 段（会覆盖该段现有正文，确认后才执行）",
            detail={
                "action": "regenerate_segment",
                "segment_no": segment_no,
                "project_id": project_id,
                # 危险动作标记：前端据此与「新建提案」做视觉区分，
                # 且必须配合文案（不能只靠颜色单独传达，见前端双编码约定）。
                "destructive": True,
                "risk_hint": "该段现有正文将被替换；git 可回滚，但请先确认内容",
                "instruction": text,
            },
            body=body,
        )

    if any(marker in text for marker in _CONTINUE_MARKERS) and segment_no is None:
        body = {
            "project_id": project_id,
            "action": "generate_next",
            "instruction": text,
        }
        return build_pending_action(
            kind="invoke_generation",
            title="续写下一段（确认后才执行）",
            detail={
                "action": "generate_next",
                "segment_no": None,
                "project_id": project_id,
                "destructive": False,
                "risk_hint": "新增一段，不覆盖任何现有正文",
                "instruction": text,
            },
            body=body,
        )

    return None
