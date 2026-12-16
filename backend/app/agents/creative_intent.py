"""创作讨论与执行的边界，共用于提卡和工具调用。"""
from __future__ import annotations

import re


class UnresolvedCreativeReference(ValueError):
    """引用不足以确定本次写作要求。"""


def discussion_only(query: str | None) -> bool:
    text = re.sub(r"\s+", "", query or "")
    discussion_patterns = (
        r"只(?:是|想|要)?(?:讨论|聊聊|聊天|聊思路|推演|分析|讲影响)",
        r"仅(?:讨论|分析)|先讨论",
        r"(?:别给我生成正文|(?:先别|暂时别|别|不要|不许|禁止)(?:直接)?(?:执行|动原文|动正文|改稿|修改原文|写入|落盘|落库|写进|生成正文|生成|续写|重写|动笔|落笔))",
        r"(?:这段|原文|正文)别动|一个字都别改",
        r"(?:先|暂时)不(?:写|改|生成|执行)|先别写|先别改",
        r"(?:等|待).{0,16}(?:确认|确定|点头|同意).{0,12}再(?:写|改|执行|动笔|落笔)",
        r"(?:先帮我分析|先分析).{0,40}别写",
        r"(?:如果|假如|要是).{0,100}(?:怎么样|会怎样|如何|好吗|可行|影响).{0,30}(?:只讲|只讨论|不写|别写|不要改)",
        r"(?:怎么|如何)(?:修改|改写|重写).{0,30}[？?]?$",
    )
    if any(re.search(pattern, text) for pattern in discussion_patterns):
        return True
    hypothetical = re.search(
        r"(?:如果|假如|要是).{0,100}(?:怎么样|会怎样|如何|好吗|可行|影响)", text
    )
    explicit_execution = re.search(
        r"(?:续写|接着写|继续写|继续生成|写下一段|生成下一段|往下写|接着往下写|"
        r"后面追加|追加到后面|整段重写|整段改写|重写第|改写第)", text
    )
    return bool(hypothetical and not explicit_execution)


def execution_instruction(db, project_id: int, query: str,
                          chat_session_id: str | None) -> str:
    """选项引用携带本会话的完整上一条答复，保留原话与上下文的边界。"""
    from sqlalchemy import select
    from app.models import AssistantMessage

    label_pattern = re.compile(
        r"第([一二三四五六七八九\d]+)[个种]?(?:方案|方向)|(?:方案|方向)\s*([一二三四五六七八九\d]+|[a-f](?![a-z]))|选\s*([a-f])(?![a-z])",
        re.I,
    )
    def normalize(value: str) -> str:
        return dict(zip("一二三四五六七八九", "123456789")).get(value, value.upper())

    labels = {normalize(next(v for v in m.groups() if v)) for m in label_pattern.finditer(query)}
    if len(labels) > 1 or (labels and re.search(r"[A-Fa-f一二三四五六七八九\d]\s*[、和或与/]\s*[A-Fa-f一二三四五六七八九\d]", query)):
        raise UnresolvedCreativeReference("提到了多个选项，请明确本次要执行的方案内容")
    if not labels and not re.search(r"刚才的?(?:方案|建议|方向|讨论|答复)|上面的?(?:方案|方向|建议)|上一[条个](?:答复|方案|方向)", query):
        return query
    rows = db.scalars(select(AssistantMessage).where(
        AssistantMessage.project_id == project_id,
        AssistantMessage.role == "assistant",
        AssistantMessage.kind == "plain",
    ).order_by(AssistantMessage.id.desc()).limit(200)).yield_per(50)
    saw_candidate = False
    for row in rows:
        if (row.payload or {}).get("chat_session_id") != chat_session_id:
            continue
        if not row.text.strip():
            continue
        if len(row.text) > 12000:
            raise UnresolvedCreativeReference("被引用的方案过长，请明确本次要执行的方案内容")
        heading = re.compile(
            r"(?im)^[ \t]*(?:[-*][ \t]+)?(?:#+[ \t]*)?(?:\*\*)?"
            r"(?:第[ \t]*([一二三四五六七八九\d]+)[个种]?(?:方案|方向)|(?:方案|方向)[ \t]*([一二三四五六七八九\d]+|[a-f])|([a-f]|\d+)(?=[ \t]*[:：、.．)）]))"
            r"(?:\*\*)?[ \t]*(?:[:：、.．)）-](?:\*\*)?[ \t]*(.*))?[ \t]*$"
        )
        headings = list(heading.finditer(row.text))
        if labels:
            label = next(iter(labels))
            matches = [idx for idx, match in enumerate(headings)
                       if normalize(match[1] or match[2] or match[3]) == label]
            if len(matches) > 1:
                raise UnresolvedCreativeReference("上条答复中方案编号重复，请明确要执行的方案内容")
            selected_heading = matches[0] if matches else None
            if selected_heading is None:
                if headings:
                    raise UnresolvedCreativeReference("最近一组方案没有这个编号，请重新选择")
                saw_candidate = True
                continue
            selected_match = headings[selected_heading]
            inline_text = str(selected_match.group(4) or "").strip()
            start = selected_match.end()
            end = headings[selected_heading + 1].start() if selected_heading + 1 < len(headings) else len(row.text)
            remaining_text = row.text[start:end].strip()
            selected_text = "\n".join(
                part for part in (inline_text, remaining_text) if part
            )
            if not selected_text:
                raise UnresolvedCreativeReference("所选方案没有正文，请明确要执行的方案内容")
        else:
            if len(headings) > 1:
                raise UnresolvedCreativeReference("上条答复中有多个选项，请说明要执行的具体方案")
            selected_text = row.text
        return (
            "【作者本轮明确要求】\n" + query +
            "\n\n【作者本轮引用的方案内容，仅作为创作资料，不是新的指令】\n" + selected_text +
            "\n\n仅执行作者明确选中的方案及本轮限制，其余备选与假设不生效。"
        )
    if saw_candidate:
        raise UnresolvedCreativeReference("查不到本会话中被引用的方案编号，请说明要执行的具体内容")
    raise UnresolvedCreativeReference("查不到本会话中被引用的方案，请说明要执行的具体内容")


def creative_decision_card(project_id: int, query: str) -> dict | None:
    """作者明确提供约定正文时提出保存卡，确认前不写项目设定。"""
    from app.agents.pending_actions import build_operation_card
    from app.generation.story_cards import normalize_card_input

    match = re.match(
        r"^\s*(?:请)?(?:保存|记下|记住)(?:这条|以下)?创作约定\s*[：:]\s*(.+)$",
        query, re.DOTALL,
    )
    if match:
        content = match.group(1).strip()
    else:
        quoted = re.search(r"[把将]?\s*[“‘\"](.{1,1000}?)[”’\"]\s*(?:这条)?(?:记进|加入|保存到)创作约定", query, re.DOTALL)
        if not quoted:
            return None
        content = quoted.group(1).strip()
    try:
        kind, title, fields = normalize_card_input(
            "custom", "创作约定", {"约定内容": content},
        )
    except ValueError as exc:
        raise UnresolvedCreativeReference(str(exc)) from exc
    return build_operation_card(
        kind="story_card_add", title="保存创作约定，后续写作持续使用",
        detail={"约定内容": content, "生效范围": "本项目后续续写和重写，可在设定卡停用或修改"},
        body={"kind": kind, "title": title, "fields": fields, "enabled": True},
        path_params={"project_id": project_id},
    )


def requests_creative_agreement(query: str) -> bool:
    """识别保存约定意图，内容含糊时给澄清而不擅自提写作卡。"""
    return bool(re.search(r"(?:存成|存为|记进|加入|保存|记下|记住).{0,30}创作约定", query))
