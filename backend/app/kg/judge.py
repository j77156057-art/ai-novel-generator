"""v3.0 独立 Judge Agent：只读 KG 校验生成结果。

与 v2.6 哨兵（sentinel.py）的关系：
- 哨兵：零 LLM、基于 Fact 账本 + 规则，覆盖死人说话/死人出场/境界倒退
- Judge（本模块）：基于 **v3.0 KG 表**（kg_entities/events/character_state/foreshadows/
  entity_knowledge/mentions），覆盖哨兵没做的 4 类 + 文本级泄密 + Step 1 质量信号：
    1. 瞬移 teleportation —— 角色 location 状态与事件地点矛盾（跨段瞬移）
    2. 预知外挂 unauthorized_knowledge —— 角色引用了尚未学到的事实
    3. 秘密外泄 secret_leak —— 说出仍属秘密的事实文本且无学习记录（known_kind=secret 消费方）
    4. 时间穿越 impossible_sequences —— 事件顺序与 in_story_date/时间锚矛盾
    5. 伏笔超期 foreshadow_expiry —— planned_payoff 过期未回收
    6. 语言一致性 language_mix —— 生成文本混入非中文字符（德语/日文等）

设计纪律（继承哨兵）：
- **只标红，绝不自动改写。** 产出带证据的告警，判断权留给人。
- 漏报优于误报：每条规则保守优先，取不到依据就不判。
- 失败静默兜底：Judge 不阻断生成主链（调用方 try 兜住）。

接入：engine._merge_segment_into_graph 在 sentinel 之后调 judge_segment。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from sqlalchemy import or_, select

from app.kg.era_convert import extract_era_name, parse_story_time
from app.kg.knowledge_match import normalize_fact
from app.models import (
    Generation, KgCharacterState, KgEntity, KgEntityKnowledge, KgEvent, KgForeshadow, KgMention,
)


# --------------------------------------------------------------------------- #
# 词表与模式
# --------------------------------------------------------------------------- #

#: 说话动词（预知/瞬移判定的锚点）
_SPEAK_VERBS = "说道|问道|答道|笑道|喝道|低声道|道|说|问|答|喊|骂|告诉|透露"

#: 地点移动动词（瞬移判定）
_MOVE_VERBS = (
    "赶到|来到|抵达|飞往|赶往|回到|去了|前往|来到|走到|跑到|瞬移|传送|出现在"
)

#: 拉丁字母/假名/谚文等非中文字符（语言一致性）。
#: 拉丁段含扩展字符（À-ÿ）——德语 draußen 的 ß 在 ÿ 范围，不含则被切成 drau+en。
#: 只认**连续 2 个以上**，避免单个字母（化学式/编号）误报。
#: 假名（぀-ヿ）+ 谚文（가-힯）是明确的外语字符集；汉字（一-鿿）是中文，绝不进这里。
_FOREIGN_RUN = re.compile(r"[A-Za-zÀ-ÿ]{2,}|[぀-ヿ]{1,}|[가-힯]{2,}")
#: 常见合法拉丁串白名单（品牌/单位/编号，不算混语言）
_LATIN_OK = {
    "DNA", "RNA", "APP", "CEO", "CTO", "CFO", "OK", "VIP", "PDF", "USB", "WiFi",
    "GDP", "MBA", "PhD", "vs", "etc", "iPhone", "iPad", "Mac", "iOS",
}


@dataclass
class JudgeFinding:
    """一条 Judge 告警。只报告，不改正文。"""

    rule: str
    severity: str          # err（硬冲突）| warn（可疑）
    entity: str
    message: str
    evidence: list[str] = field(default_factory=list)
    #: 这条告警**没有正文证据可核**（空库 / 无 Generation 行 / 读取失败），
    #: 是只按数值不变式判出来的。用于区分「真超期」与「没法验证」。
    evidence_unavailable: bool = False

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "entity": self.entity,
            "message": self.message,
            "evidence": self.evidence,
            "evidence_unavailable": self.evidence_unavailable,
        }


#: 规则清单（下发给前端，说明哪条在跑）
RULES: dict[str, tuple[str, str]] = {
    "teleportation": ("err", "角色状态地点与事件地点矛盾（跨段瞬移）"),
    "unauthorized_knowledge": ("err", "角色引用了尚未学到的事实（预知外挂）"),
    "secret_leak": ("warn", "角色说出了仍属秘密的事实文本（秘密外泄）"),
    "impossible_sequences": ("err", "事件顺序与故事内时间矛盾（时间穿越）"),
    "foreshadow_expiry": ("warn", "伏笔超过计划回收章未揭晓"),
    "language_mix": ("warn", "生成文本混入非中文字符串"),
}


# --------------------------------------------------------------------------- #
# 各规则判定
# --------------------------------------------------------------------------- #

def _book_cond(model, novel_id: int | None) -> list:
    """事件/实体的书维度过滤：指定书 + 项目级（novel_id IS NULL）。

    项目挂两本书时，若只按 project_id 取事件，会把别书的历史事件混进本段的
    巡检（瞬移/年号倒序/伏笔超期都会误报）。

    `novel_id is None` 表示本项目当前没有指定书（原创 / 未设续写书）——
    这时**只审项目级事实**（`novel_id IS NULL`）。不能让 None 变成「不过滤」：
    续写项目的 KG 里同时躺着参考书的几万条实体与伏笔，不过滤会把
    《网文参考书丁》的伏笔当成这本书的伏笔报警（项目 6 实测超期 3123 章）。
    """
    if novel_id is None:
        return [model.novel_id.is_(None)]
    # 注意：不能用 `IN (novel_id, None)`——SQL 里 `IN (..., NULL)` 不会命中
    # `novel_id IS NULL` 的项目级行，必须显式 OR。
    return [or_(model.novel_id == novel_id, model.novel_id.is_(None))]


def check_teleportation(db, project_id: int, text: str, segment_no: int,
                        novel_id: int | None = None) -> list[JudgeFinding]:
    """瞬移：本段角色出现在某地点，但其最近一次 location 状态是别处，且无移动动词衔接。

    判据（保守）：
    - 角色最近一条 location 状态 ≠ 本段事件 location
    - 本段文本里该角色附近没有移动动词（赶到/来到/回到…）
    移动动词在则不算瞬移（正常移动）。
    """
    findings: list[JudgeFinding] = []
    # 最近 location 状态：每角色取 segment_no 最大的一条
    latest_loc: dict[int, KgCharacterState] = {}
    for st in db.scalars(
        select(KgCharacterState).where(
            KgCharacterState.project_id == project_id,
            KgCharacterState.state_type == "location",
            KgCharacterState.is_current.is_(True),  # 只跟当前版本状态比
        ).order_by(KgCharacterState.segment_no)
    ):
        latest_loc[st.character_id] = st

    # 本段提到的事件地点
    seg_events = db.scalars(
        select(KgEvent).where(
            KgEvent.project_id == project_id,
            KgEvent.segment_no == segment_no,
            KgEvent.location_id.isnot(None),
            KgEvent.is_current.is_(True),
            *_book_cond(KgEvent, novel_id),
        )
    ).all()
    if not seg_events or not latest_loc:
        return findings

    # 收集本段实体（mention 反查）
    mentioned_entities = {
        m.entity_id for m in db.scalars(
            select(KgMention).where(
                KgMention.project_id == project_id, KgMention.segment_no == segment_no,
                KgMention.is_current.is_(True),
            )
        )
    }

    for ev in seg_events:
        # 本段事件主体（subject）在 mention 里 + 有 location 状态
        subj_id = ev.subject_id
        if subj_id is None or subj_id not in mentioned_entities:
            continue
        st = latest_loc.get(subj_id)
        if st is None or ev.location_id == st.character_id:
            continue
        # 角色的 location 状态存的 new_value 是地点名，事件 location_id 是地点实体 id
        loc_ent = db.get(KgEntity, ev.location_id)
        state_loc = db.get(KgEntity, st.character_id)  # 状态关联的地点实体
        # 状态行 new_value 是字符串地点名；事件 location 是实体。两者名字比对：
        if loc_ent and state_loc:
            if st.new_value and loc_ent.canonical_name in (st.new_value or ""):
                continue  # 一致，非瞬移
        # 本段有没有移动动词衔接？有则正常移动
        if any(mv in text for mv in _MOVE_VERBS.split("|")):
            continue
        ent = db.get(KgEntity, subj_id)
        if ent is None:
            continue
        findings.append(JudgeFinding(
            rule="teleportation",
            severity="err",
            entity=ent.canonical_name,
            message=f"{ent.canonical_name} 出现在 {loc_ent.canonical_name if loc_ent else '地点未知'}，"
                    f"但最近已知状态在 {st.new_value or '地点未知'}，中间也没有移动的描写",
            evidence=[f"第 {st.segment_no} 段的状态：{st.new_value or '地点未知'}",
                      f"第 {segment_no} 段的事件：{ev.summary}"],
        ))
    return findings


def check_unauthorized_knowledge(db, project_id: int, text: str, segment_no: int,
                                 novel_id: int | None = None) -> list[JudgeFinding]:
    """预知外挂：角色引用了某事实，但其 knowledge 记录显示尚未学到。

    判据（保守）：
    - 本段角色 X 在说话（_SPEAK_VERBS 命中且邻近 X）
    - X 的台词/叙述里出现了某秘密实体 S 的名字
    - kg_entity_knowledge 里没有 X→S 的学习记录（learned_at ≤ segment_no）
    """
    findings: list[JudgeFinding] = []
    # 本段提到的角色（只认当前版本提及；同章旧稿的提及只留档）
    mentions = db.scalars(
        select(KgMention).where(
            KgMention.project_id == project_id, KgMention.segment_no == segment_no,
            KgMention.is_current.is_(True),
            *_book_cond(KgMention, novel_id),
        )
    ).all()
    mentioned = {m.entity_id for m in mentions}
    # 秘密实体（attrs.secrets 非空 的 character + 全部 entity 名字）
    secret_entities = db.scalars(
        select(KgEntity).where(
            KgEntity.project_id == project_id, KgEntity.kind == "character",
            *_book_cond(KgEntity, novel_id),
        )
    ).all()
    # 已知学习关系：(entity_id -> {known_entity_id})，仅 learned_at ≤ 当前段。
    # 知识表没有 novel_id 列，改按「知识归属实体」的书过滤——否则别书的
    # 学习记录会让本书角色被误判成「已知」，或者相反。
    learned: dict[int, set[int]] = {}
    for k in db.scalars(
        select(KgEntityKnowledge)
        .join(KgEntity, KgEntity.id == KgEntityKnowledge.entity_id)
        .where(KgEntityKnowledge.project_id == project_id,
               *_book_cond(KgEntity, novel_id))
    ):
        if (k.learned_at_chapter is None) or True:  # chapter 粒度粗，先全收
            learned.setdefault(k.entity_id, set()).add(k.known_entity_id)

    # 只在「有 knowledge 记录的项目」上判——否则全项目无记录会满屏误报
    if not learned:
        return findings

    for ent in secret_entities:
        if ent.id not in mentioned:
            continue
        # 该角色是否是**说话人**：说话动词必须在其名字**右侧**（"林悠然说道"），
        # 而不是前后窗口都算——否则宾语（"顾辰逸的父亲"）也会被当成说话人，与主语互报。
        name = ent.canonical_name
        idx = text.find(name)
        if idx < 0:
            continue
        after = text[idx + len(name): idx + len(name) + 8]  # 名字后 8 字内找说话动词
        if not any(sv in after for sv in _SPEAK_VERBS.split("|")):
            continue
        # 该角色提到的其它角色/秘密，是否在其知识集里
        for other in secret_entities:
            if other.id == ent.id or other.id not in mentioned:
                continue
            if other.canonical_name not in text:
                continue
            # other 是否 ent 尚未学到的？
            if other.id in learned.get(ent.id, set()):
                continue
            # 保守：只在「other 是秘密人物」（attrs.secrets 涉及 ent）时判
            # 否则普通两人对话会被误判为预知
            ent_secrets = (ent.attrs or {}).get("secrets") or []
            if not ent_secrets:
                continue
            findings.append(JudgeFinding(
                rule="unauthorized_knowledge",
                severity="err",
                entity=ent.canonical_name,
                message=f"{ent.canonical_name} 提到了 {other.canonical_name}，"
                        f"但没有记录显示他/她学到过这件事",
                evidence=[f"这个角色身上的秘密：{'、'.join(str(s) for s in ent_secrets)}",
                          f"没有「{ent.canonical_name} 知道 {other.canonical_name}」的记录"],
            ))
            break  # 每角色最多一条，避免刷屏
    return findings


def check_secret_leak(db, project_id: int, text: str, segment_no: int,
                      novel_id: int | None = None) -> list[JudgeFinding]:
    """秘密外泄：kg_entity_knowledge 里 known_kind=secret 的**文本秘密**
    出现在本段说话内容里，但该角色从未被记录学到过这条秘密。

    与 unauthorized_knowledge 的分工：
    - 那条判「实体级预知」（已知谁、未学过）——err
    - 这条判「文本级泄密」（秘密短句被说出且无学习行）——warn
      （秘密文本匹配保守：含标点变体也算命中，短句 6 字以下不判——
       过短的秘密文本极易在正常叙述里撞车，宁可漏报）

    known_text 的原始出处是抽取时 LLM 记录的秘密内容；项目里没有任何
    secret 行 → 整体不判（与 unauthorized_knowledge 同款守门）。
    """
    findings: list[JudgeFinding] = []
    # 本段提到的角色（说话人候选）
    mentioned = {
        m.entity_id for m in db.scalars(
            select(KgMention).where(
                KgMention.project_id == project_id, KgMention.segment_no == segment_no,
                KgMention.is_current.is_(True),
                *_book_cond(KgMention, novel_id),
            )
        )
    }
    if not mentioned:
        return findings
    # 项目里所有 secret 情报行（known_entity_id=None + known_text 有值）
    # 按知识归属实体的书过滤：别书的秘密文本不能当成本段的泄密候选。
    secret_rows = db.scalars(
        select(KgEntityKnowledge)
        .join(KgEntity, KgEntity.id == KgEntityKnowledge.entity_id)
        .where(
            KgEntityKnowledge.project_id == project_id,
            KgEntityKnowledge.known_kind == "secret",
            *_book_cond(KgEntity, novel_id),
        )
    ).all()
    if not secret_rows:
        return findings
    # 知道秘密的（holder）集合 + 每条秘密的规范化文本
    normalized: list[tuple[KgEntityKnowledge, str]] = []
    for row in secret_rows:
        t = (row.known_text or "").strip()
        if len(t) < 6:
            continue
        normalized.append((row, normalize_fact(t)))
    if not normalized:
        return findings
    for speaker_id in mentioned:
        speaker = db.get(KgEntity, speaker_id)
        if speaker is None:
            continue
        name = speaker.canonical_name
        idx = text.find(name)
        if idx < 0:
            continue
        after = text[idx + len(name): idx + len(name) + 8]
        if not any(sv in after for sv in _SPEAK_VERBS.split("|")):
            continue
        # 该角色已学到的秘密文本集合（entity_id == speaker 且 known_kind=secret）
        known_texts: set[str] = set()
        for k in db.scalars(
            select(KgEntityKnowledge).where(
                KgEntityKnowledge.project_id == project_id,
                KgEntityKnowledge.entity_id == speaker_id,
                KgEntityKnowledge.known_kind == "secret",
            )
        ):
            if k.known_text:
                known_texts.add(normalize_fact(k.known_text))
        for row, ntext in normalized:
            if row.entity_id == speaker_id:
                continue  # 自己的秘密自己说（陈述我的秘密）不算外泄
            if ntext in known_texts:
                continue  # 已学到
            if ntext and ntext in normalize_fact(text):
                findings.append(JudgeFinding(
                    rule="secret_leak",
                    severity="warn",
                    entity=speaker.canonical_name,
                    message=f"{speaker.canonical_name} 说出了秘密「{(row.known_text or '').strip()[:40]}」，"
                            f"但没有记录显示他/她学到过这条秘密",
                    evidence=[f"秘密原文：{(row.known_text or '').strip()}",
                              f"出现在第 {segment_no} 段"],
                ))
                break  # 每说话人最多一条，避免刷屏
    return findings


def check_impossible_sequences(db, project_id: int, text: str, segment_no: int,
                               novel_id: int | None = None) -> list[JudgeFinding]:
    """时间穿越：事件 sequence 顺序与故事内时间矛盾。

    判据（保守）：事件按 sequence 递增时，故事内时间不应倒退。
    支持两种时间量纲——
      1) 公元年：'2020年3月'（正则取 4 位年份）
      2) 年号纪年：'贞观三年秋'（era_convert 换算公元年，贞观三年=629）

    量纲统一由 era_convert.parse_story_time 完成；本函数只做**相邻同 era 比较**
    （口径 C，见设计记录）：
      - 相邻事件的 era 相同才比 year——换年号（贞观→永徽）是正常历史推进，不比
      - 任一事件解析失败即断链，从下一个成功事件重新起比（宁漏勿错）
      - 年号事件的 era 键是年号名；公元年事件 era=None，与年号事件互不相邻成链

    同名年号（建元=西汉/东晋/南齐）由 era_convert.era_year 按起止区间消歧，
    取不到唯一公元年 → None → 断链，不猜。
    """
    findings: list[JudgeFinding] = []
    events = db.scalars(
        select(KgEvent).where(
            KgEvent.project_id == project_id,
            KgEvent.in_story_date.isnot(None),
            KgEvent.is_current.is_(True),
            *_book_cond(KgEvent, novel_id),
        ).order_by(KgEvent.sequence)
    ).all()
    prev: tuple[str | None, int, int, str] | None = None   # (era, year, sequence, summary)
    for ev in events:
        date = ev.in_story_date or ""
        year = parse_story_time(date)
        if year is None:
            prev = None          # 解析失败 → 断链
            continue
        era = extract_era_name(date)
        if prev is not None and prev[0] == era and year < prev[1]:
            findings.append(JudgeFinding(
                rule="impossible_sequences",
                severity="err",
                entity=f"第 {prev[2]} 条 → 第 {ev.sequence} 条",
                message=f"第 {prev[2]} 条事件发生在 {prev[1]} 年，第 {ev.sequence} 条发生在 {year} 年，"
                        f"但两条的先后顺序反了",
                evidence=[f"第 {prev[2]} 条：{prev[1]} 年（{prev[3]}）",
                          f"第 {ev.sequence} 条：{year} 年（{(ev.summary or '')[:40]}）"],
            ))
        prev = (era, year, ev.sequence, (ev.summary or "")[:40])
    return findings


def _project_written_text(db, project_id: int) -> tuple[str, bool]:
    """这个项目已写正文的全文（章号证据用）与「正文是否可用」。

    返回 `(text, available)`：**取不到**（读取失败 / 没有 Generation 行 /
    全为空串）时 `available=False`。调用方必须区分这两种情况：
    「正文可用且确无回收章证据」⇒ 静音；「正文取不到」⇒ 不能当成「没有」，
    要按数值不变式照报并标 `evidence_unavailable`。
    """
    try:
        rows = db.scalars(
            select(Generation.text).where(
                Generation.project_id == project_id,
                Generation.text.isnot(None),
            ).order_by(Generation.segment_no)
        ).all()
    except Exception:  # noqa: BLE001 —— 读取失败：证据不可用，不是「没有证据」
        return "", False
    joined = "\n".join(str(r or "") for r in rows)
    return joined, bool(joined.strip())


def check_foreshadow_expiry(db, project_id: int, text: str, segment_no: int,
                            current_chapter: int | None = None,
                            novel_id: int | None = None,
                            text_available: bool | None = None) -> list[JudgeFinding]:
    """伏笔超期：planned_payoff_chapter 已过仍未 paid_off。

    判据：status ∈ {planted, developing} 且 planned_payoff_chapter < current_chapter。
    current_chapter 缺省用 events 的最大 chapter 估算。

    ## ⚠️ 回收章必须先过判据（2026-10-29）

    `planned_payoff_chapter = 0`（第 0 章不存在）比任何 current_chapter 都小
    ⇒ 直接命中「已超期」。实测老账本里这样的行有 **84 条**，
    报出来的是「计划第 0 章回收，已超期 9 章仍未揭晓」——**纯噪音**。

    另有 `50/30/12` 这类值：抽取提示的 JSON 示例里写着 `"planned_payoff_chapter": 50`，
    模型照抄示例（实测 18 条全填 50）。

    ⇒ 告警前先问「这个回收章**说得通吗**」（数值不变式 + 正文证据，
    判据见 `app/kg/foreshadow_quality.py`）。说不通的 ⇒ **当未知，不报**。

    ## 证据三态（2026-11-15）：不许把「没法验证」当成「不存在」

    - 正文**可用且确有**回收章证据 → 报（保持降噪后的真告警）；
    - 正文**可用且确无**回收章证据 → 静音（84 条 `pf=0` 噪音靠这条消失）；
    - 正文**取不到**（空库 / 无 Generation 行 / 读取失败）→ **按数值不变式照报**，
      并在 finding 上置 `evidence_unavailable=True`，让人一眼分出
      「真超期」与「没法验证」，而不是把这条检查变成恒为 0。
    """
    findings: list[JudgeFinding] = []
    if current_chapter is None:
        from sqlalchemy import func

        current_chapter = db.scalar(
            select(func.max(KgEvent.chapter)).where(
                KgEvent.project_id == project_id,
                KgEvent.is_current.is_(True),
                *_book_cond(KgEvent, novel_id),
            )
        ) or 0
    # 回收章证据：显式区分「可用」与「取不到」。
    # `text_available=False` ⇒ 不做正文证据判（只走数值不变式）；
    # 未显式给出时：调用方传了非空正文就用它，否则自读项目正文。
    if text_available is False:
        _evidence_text: str | None = None
    else:
        _evidence_text = text if isinstance(text, str) and text.strip() else None
        if _evidence_text is None:
            _db_text, _db_ok = _project_written_text(db, project_id)
            if _db_ok or text_available is True:
                _evidence_text = _db_text
    _evidence_unavailable = _evidence_text is None

    def _payoff_of(fs):
        try:
            from app.kg.foreshadow_quality import sanitize_payoff_chapter

            # 证据不可用必须传 None（跳过证据判），不能传 ""；
            # 传 "" 会把所有章号判成「无证据」⇒ 静默丢弃 ⇒ 恒为 0 的检查项。
            return sanitize_payoff_chapter(
                fs.planned_payoff_chapter, fs.planted_chapter, _evidence_text
            )
        except Exception:  # noqa: BLE001 —— 判不出来就当未知
            return None

    for fs in db.scalars(
        select(KgForeshadow).where(
            KgForeshadow.project_id == project_id,
            KgForeshadow.status.in_(["planted", "developing"]),
            KgForeshadow.planned_payoff_chapter.isnot(None),
            *_book_cond(KgForeshadow, novel_id),
        )
    ):
        payoff = _payoff_of(fs)
        if payoff is None:
            # 回收章说不通（`0` / 不晚于埋下章 / 正文无证据）⇒ 当未知，不报。
            continue
        if payoff < current_chapter:
            overdue = current_chapter - payoff
            message = (f"伏笔「{fs.name}」计划第 {payoff} 章回收，"
                       f"已超期 {overdue} 章仍未揭晓")
            evidence = [f"埋下于第 {fs.planted_chapter} 章", f"计划第 {payoff} 章回收",
                        f"当前写到第 {current_chapter} 章"]
            if _evidence_unavailable:
                message += "（暂时读不到正文，只按章号推算；正文补齐后请再复核一次）"
                evidence.append("正文暂时读不到")
            findings.append(JudgeFinding(
                rule="foreshadow_expiry",
                severity="warn",
                entity=fs.name,
                message=message,
                evidence=evidence,
                evidence_unavailable=_evidence_unavailable,
            ))
    return findings


def check_language_mix(text: str) -> list[JudgeFinding]:
    """语言一致性：生成文本混入非中文字符串（Step 1 实测 nemotron 出德语 draußen）。

    判据：连续 2+ 拉丁字母（不在白名单）或假名/谚文。只 warn。
    """
    findings: list[JudgeFinding] = []
    if not text:
        return findings
    hits: list[str] = []
    for m in _FOREIGN_RUN.finditer(text):
        s = m.group(0)
        if s in _LATIN_OK:
            continue
        # 假名/谚文单独字符也可能误报（罕见汉字边界），要求长度≥1 且非中文常用
        if re.match(r"[぀-ヿ一-鿿가-힯]", s) and len(s) < 2:
            continue
        hits.append(s)
    if hits:
        # 去重保序，最多报 5 个
        seen: list[str] = []
        for h in hits:
            if h not in seen:
                seen.append(h)
            if len(seen) >= 5:
                break
        findings.append(JudgeFinding(
            rule="language_mix",
            severity="warn",
            entity="生成文本",
            message=f"检测到非中文混入：{', '.join(seen)}",
            evidence=[f"命中片段: {', '.join(seen)}"],
        ))
    return findings


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #

def _load_exemptions(db, project_id: int) -> set[tuple[str, str]]:
    """加载作者豁免（Fact type=exemption，key=exempt:rule:entity）。

    豁免的告警 Judge 不再报（用户已认定是故意的）。
    """
    from app.models import Fact

    try:
        rows = db.scalars(select(Fact).where(
            Fact.project_id == project_id, Fact.type == "exemption"
        )).all()
        return {(r.props.get("rule") or "", r.props.get("entity") or "") for r in rows}
    except Exception:  # noqa: BLE001 —— 豁免读取失败当无豁免
        return set()


#: Judge 告警的 Fact 类型。**必须落库**（与哨兵 T_ALERT 同理）：只放在单次
#: 生成响应里的告警，用户当时没看就永远丢了，也就无法复核「上次那条是不是误报」。
#: 所有事实消费方都按显式类型过滤，新类型不会漏进提示词或提醒。
T_JUDGE_ALERT = "kg_judge"


def save_judge_findings(db, project_id: int, findings: list[dict], *,
                        segment_no: int,
                        novel_id: int | None = None) -> int:
    """把本段 Judge findings 落进事实表（哨兵 save_findings 同款语义）。

    findings 是 judge_segment 返回的已序列化 dict 列表。
    先清后写：同段重跑（重新生成）时旧告警被替换，不累积陈旧条目——
    「段落改好了、旧告警还挂着」比没有告警更糟。
    key = `{rule}:{entity}:{segment_no}:{idx}`：同段同规则同实体各条分开
    （idx 是 finding 在本段的序号），重跑时整段替换。
    """
    from app.models import Fact

    old = db.scalars(select(Fact).where(
        Fact.project_id == project_id, Fact.type == T_JUDGE_ALERT
    )).all()
    for row in old:
        # 只清本段的：其它段的告警是历史记录
        if row.last_segment == segment_no:
            db.delete(row)
    n = 0
    for idx, f in enumerate(findings):
        rule = f.get("rule") or ""
        entity = f.get("entity") or ""
        db.add(Fact(
            project_id=project_id, type=T_JUDGE_ALERT,
            key=f"{rule}:{entity}:{segment_no}:{idx}",
            props={
                "rule": rule, "entity": entity,
                "severity": f.get("severity") or "warn",
                "message": f.get("message") or "",
                "evidence": f.get("evidence") or [],
                # 证据不可用的告警要能被查询侧一眼分辨，不能只写在文案里
                "evidence_unavailable": bool(f.get("evidence_unavailable")),
                "segment_no": segment_no,
                # 记下这条告警属于哪本书：读侧据此过滤别书的历史告警
                # （NULL = 项目级 / 加列前的旧行）。
                "novel_id": novel_id,
            },
            source="judge_v3", confidence="high",
            first_segment=segment_no, last_segment=segment_no,
        ))
        n += 1
    db.commit()
    return n


def load_judge_findings(db, project_id: int) -> list[dict]:
    """读回落库的 Judge 告警（按段号倒序——最近的先看）。"""
    from app.models import Fact

    rows = db.scalars(select(Fact).where(
        Fact.project_id == project_id, Fact.type == T_JUDGE_ALERT
    )).all()
    out = [{
        "rule": (r.props or {}).get("rule") or "",
        "severity": (r.props or {}).get("severity") or "warn",
        "segment_no": r.last_segment,
        "entity": (r.props or {}).get("entity") or "",
        "message": (r.props or {}).get("message") or "",
        "evidence": (r.props or {}).get("evidence") or [],
        "evidence_unavailable": bool((r.props or {}).get("evidence_unavailable")),
        "novel_id": (r.props or {}).get("novel_id"),
    } for r in rows]
    out.sort(key=lambda d: (d["segment_no"] or 0), reverse=True)
    return out


def judge_segment(db, project_id: int, text: str, segment_no: int,
                  current_chapter: int | None = None,
                  novel_id: int | None = None) -> dict:
    """审计一段：跑全部规则，返回 {findings, rules}。

    只读 KG，不改正文、不推进状态（状态推进由 sentinel + batch_worker 负责）。
    作者豁免的 (rule, entity) 不再报。失败静默兜底（调用方 try）。
    ``novel_id``：项目当前书；事件表按书过滤，避免两本书的事件混在一起巡检。

    2026-12-24：原先 6 条规则各自 `except Exception: pass`，导致**规则崩了与
    规则没发现问题在输出上完全不可区分**——巡检报告显示「无告警」时，无法
    判断是真没问题还是某条规则抛异常了。现在仍保持「单规则失败不影响其他
    规则」（这是有意设计），但每处失败都记 warning 并带规则名与异常栈，
    让「规则失效」可查。
    """
    findings: list[JudgeFinding] = []
    log = logging.getLogger(__name__)

    def _run(rule: str, fn, *args, **kwargs) -> None:
        try:
            findings.extend(fn(*args, **kwargs))
        except Exception:  # noqa: BLE001 —— 单规则失败不影响其他
            log.warning(
                "KG 巡检规则 %s 抛异常（段 %s / 项目 %s）：该规则本段未生效，"
                "findings 里缺少它的结果——请勿当作「无告警」",
                rule, segment_no, project_id, exc_info=True,
            )

    _run("check_teleportation", check_teleportation, db, project_id, text,
         segment_no, novel_id=novel_id)
    _run("check_unauthorized_knowledge", check_unauthorized_knowledge, db,
         project_id, text, segment_no, novel_id=novel_id)
    _run("check_secret_leak", check_secret_leak, db, project_id, text,
         segment_no, novel_id=novel_id)
    _run("check_impossible_sequences", check_impossible_sequences, db,
         project_id, text, segment_no, novel_id=novel_id)
    _run("check_foreshadow_expiry", check_foreshadow_expiry, db, project_id,
         text, segment_no, current_chapter, novel_id=novel_id)
    _run("check_language_mix", check_language_mix, text)

    # 作者豁免过滤：(rule, entity) 被豁免的告警不报
    exempt = _load_exemptions(db, project_id)
    if exempt:
        findings = [f for f in findings if (f.rule, f.entity) not in exempt]

    return {
        "findings": [f.to_dict() for f in findings],
        "rules": {name: {"severity": sev, "desc": desc} for name, (sev, desc) in RULES.items()},
    }
