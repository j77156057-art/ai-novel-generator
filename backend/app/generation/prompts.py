"""M4 提示词组装。

- build_system_prompt：固化人设/风格 + M3.3 约束（未填坑 + 角色约束），
  这是防漂移的核心——角色与悬念始终挂在系统层，不被前情淹没。
- build_user_prompt：前情提要（段级总结链）+ 检索上下文（RAG）+ 大纲 + 续写指令。

提示里的【前情提要】【检索上下文】【大纲】标记同时被 LocalFallbackLLMProvider
解析回显，保证离线可验证约束进入生成环。
"""

import logging
import re
from typing import Any

#: 提示词版本（与 `consistency.GEN_GATE_VERSION` 的闸门口径对齐，逐章记进
#: `quality_json.prompt_revision`）。存在意义是让「这一章是在哪套提示下生成的」
#: 可事后区分——闸门版本只管判了什么，提示版本管模型收到了什么指令。
#:
#: v10：句数配额 + 段数按 4,000 目标折算的 189 硬限 + 「极短纯对白段必须为 0」+
#:      「不得靠删内容抬段均」与闸门（非零章 p90=3.2%、段数 ≥70、汉字 ≤4800）
#:      并存但未对齐。
#: v11（2026-11-14）：提示与闸门口径对齐——可长到值与 4800 取小、段数上限只留
#:      「汉字数 ÷ 21」一条折算（不低于档案下限）、超长时压缩第一并明确允许删、
#:      极短纯对白段上限读闸门现推值、句数声明为中心值且不得突破硬上限。
#: v12（2026-11-14）：新增**对白配比参考线**（非硬判罚）——参考书章级
#:      `对白字占比` 的 p25/p50/p75 + 本书最近一卷实测值写进 user 尾部提示，
#:      让卷 2 已漂到 40.8%（参考 p50 26.9%）的对白占比有可见的收敛方向。
#:      判罚项与阈值不变；分位由 engine 从档案现推，无档案时退回配置/常量表。
#: v13（2026-11-14）：①删掉「段数上限 = max(档案下限, 汉字数÷21)」——该上限
#:      既不在闸门判、也没被执行（第 29 章按它该 ≤184 段，实际 324 段），
#:      提示不再说没人执行的话；`段长均值` 同步不再写「参考带」，只记录不设目标。
#:      ②段长缺口拆成 `段均句数 × 句长均值` 后，主因 `句长均值` 以参考线进提示
#:      （卷口径 p10/p50/p90 + 本书最近 14 章实测），非硬判罚。判罚阈值不变。
#: v14（2026-11-15）：三处写死值改档案现推，判罚项/阈值不动——
#:      ①句子分布（≤5 字短句至少 N 句、≥40 字长句至少 M 句）不再读常量表：
#:      总句数按「目标汉字数 × 参考书章级『句数 ÷ 汉字数』p50」折算（无任何
#:      手写换算，唯该项删档时退回字符/汉字 1.3 并留痕），N/M 取参考书
#:      **卷口径**短句/长句占比 p10；档案缺失退回配置并记 fallback_reason。
#:      ②「对白按每 10 句配比 5/2/2/2」改为参考书**章级**陈述/问句/感叹/叹词
#:      分位折算的句数，比例不再手写。
#:      ③`_VOICE_GENERIC_MARKERS` 降级为配置项 `voice_generic_markers`
#:      （无法由频次分位生成，原表作退回值），已登记写死值审计文档。
#: v15（2026-11-15）：删指令、换注入口径，判罚项/阈值不动——
#:      ①删掉「≤5 字短句至少 N 句 / ≥40 字长句至少 M 句」：第 31 章实到约 17 / 8 句，
#:      既没被执行、闸门也不判；短句/长句只保留 `_gate_block` 的 p10–p90 百分比区间。
#:      ②非时间线模式下不再注入整条大纲（全部章条目），改为只注入**本章大纲条目**：
#:      越章材料（大纲五拍提前写掉第 4/5 章）正是整条大纲入 prompt 造成的。
#: v16（2026-11-15）：初稿取到外部素材时，user prompt 末尾追加统一块头
#:      「【外部资料 · 仅作素材】」；**没取到素材时提示逐字不变**（不加任何字符）。
#:      素材轮本身走 tools（模板在 engine），不改变本章大纲与人物设定。
#: v17（2026-11-15）：`era_guard_enabled` 默认打开后，system 会按项目基线追加一段
#:      ≤300 字的时代约束（既有 `era_constraint` 机制，不是判罚）；基线判不出时不追加。
#:      生成指令、判罚阈值、素材块均未改。
#: v18（2026-11-15）：两批措辞改动合并登记——
#:      ①字数措辞：初稿下限从 3200 抬到合格带下沿（3400），并显式写出
#:        「初稿合格带 3400–4800」，避免模型写到 3200 后被补完判偏短；
#:        补完触发线仍是 3304，判罚上限仍是 4800，阈值未动。
#:      ②逐章推进三条要求：属性 / 阵容 / 时间锚点各一条，全部对应
#:        `progress_ledger` 的留痕，不新增判罚项。
#: v19（2026-11-22）：对白配比从参考线改为**硬约束**——
#:      ①`_gate_block` 的对白带改读 `active_gate_limits()`（下限=参考线 p25），
#:        不再印常量表里的 6%，并写明「低于下限判不合格」；
#:      ②`_dialogue_reference_block` 改成「硬约束」措辞，给出本章硬下限、
#:        最近若干章低于下限时明确要求把对白拉起来；
#:      ③判罚项由 engine 注入 `judge["对白字占比"]`，无参考书时不注入（旧行为）。
#: v20（2026-11-22）：对白工艺与声纹样本——
#:      ①角色行支持 `sample_lines` 渲染成「台词参考」（已有字段，本次开始真正喂样本）；
#:      ②user 尾部新增【对白工艺（硬要求）】：引导方式去「X道：」、每角色至少 2 条
#:        声纹台词、对话要有错位、对白平均长度与短应答占比。
#: v21（2026-11-22）：本章大纲点名的角色注入「必须出场并开口」块，防止该出场的人
#:      整章消失（真机：第 1 章大纲有苏见月，正文 0 次提及）。
#: v22（2026-11-22）：注入【不得复述已写场景】块——最近两章的标签/摘要/大纲列成
#:      「禁止重写」清单（真机：第 3 章开头把第 2 章的子时搬货整场戏又演了一遍）。
#: v23（2026-11-24）：新增短篇模式（`work_type=short`）——
#:      system/user 允许完整收束、禁止钩子与【本节完】；伏笔只保留小节级暗示；
#:      多部分时只有最后一部分允许给结局。连载项目的提示逐字不变。
#: v24（2026-11-25）：长篇口语化后的失衡修正（判罚阈值不动）——
#:      ①【对白配比硬约束】补上限侧：对白字占比要落在 p25–p75，明显高于 p75
#:        时把最碎的对白改成动作/神态/环境，别把整章写成剧本（下限判罚不变）。
#:      ②【对白工艺】补一句：≤4 字短应答一律并入相邻段、不得单独成段
#:        （连载闸门「极短纯对白段占比」上限为 0，真机 11% 判不过）。
#: v25：按场景与参考章校准短应答和叙述节奏。
#: v26：已确认的大纲按章投影伏笔、知情边界与回收要求。
PROMPT_REVISION = "prompt-v26"

#: 物品持有块的标题 / 优先级说明。生成与重写共用同一份渲染，避免两条路径各拼一份、
#: 重写时漏块或块文本漂移。
ITEM_HOLDING_HEADER = "【物品持有事实（已写内容最新一段；续写须与此一致）】"
ITEM_HOLDING_PRIORITY_NOTE = (
    "（本块只补「物品在谁手上」，不改动也不覆盖【剧情圣经】与【世界观事实】"
    "的既有约束。三者冲突时按「作者设定 > 世界观事实 > 本块」取信，"
    "行文中回避正面矛盾，不要静默改写物品归属。）"
)


def render_item_holding_section(item_holding_block: str | None) -> str:
    """把物品持有事实渲染成完整段落（标题 + 明细 + 优先级说明）。

    生成（`build_user_prompt`）与 AI 味重写（`engine._rewrite_prompt`）共用这一个
    函数：重写必须携带与初稿**逐字相同**的块，不能另拼一份。
    """
    if not item_holding_block:
        return ""
    return "\n".join([
        ITEM_HOLDING_HEADER,
        item_holding_block,
        ITEM_HOLDING_PRIORITY_NOTE,
    ])


def _style_block(style_dims: dict | None) -> str:
    if not style_dims:
        return "（未指定风格维度，默认自然叙事。)"
    items = []
    for k, v in style_dims.items():
        if isinstance(v, (list, tuple)):
            v = "、".join(str(x) for x in v)
        items.append(f"- {k}：{v}")
    return "风格维度预设：\n" + "\n".join(items)


def _archive_feature(style_profile: dict | None, key: str) -> dict | None:
    """从档案桶里取某特征的 p10/p50/p90（优先 3000 字 medium 桶）。"""
    buckets = (style_profile or {}).get("buckets") or {}
    for name in ("medium", "short", "long"):
        feat = (buckets.get(name) or {}).get("feat") or {}
        row = feat.get(key)
        if isinstance(row, dict):
            return row
    return None


def _profile_block(style_profile: dict | None, *, compact: bool = False) -> str:
    """把参考语料的实测档案渲染成静态提示块。

    `compact=True`（有语感合同时）：只保留「上限」与标点/用词粒度，去掉
    句长/对白/段均句数。原因：档案是**分块统计口径**（含标点碎片，句长
    18.1），合同是**整句口径**（25.0）；两套数字同时出现会打架，模型会
    按更短的 18 字写。上限（比喻/情绪/段尾）继续生效，正是合同缺的那部分。

    **必须是静态的**：`describe()` 是纯确定性函数（同一档案两次调用逐字节相同，
    `verify_stylometry` D 段有闸门），档案本身又按指纹缓存，所以这段文本整轮生成
    保持不变，放在 system 里不会击穿提示词缓存。

    与【风格】的分工：【风格】是用户选的文风（质朴平实/幽默诙谐…），是**倾向**；
    这里是**参考语料实测出来的数字**，是可验收的。两者冲突时以数字为准 ——
    因为只有数字能事后核对。
    """
    if not style_profile:
        return ""
    from app.style.stylometry import describe

    body = describe(style_profile)
    if compact:
        # 只保留 AI 腔上限与可执行粒度；句长/对白/段均交给语感合同。
        keep = [
            line for line in body.splitlines()
            if line.startswith("【文体基线】")
            or "上限（超出即偏 AI 腔）" in line
            or "每千字标点" in line
            or "用词粒度" in line
        ]
        body = "\n".join(keep)
    excerpts = style_profile.get("style_excerpts") or []
    if isinstance(excerpts, list) and excerpts:
        limit = 2 if compact else 4
        lines = ["【参考书片段（只体会语感，不要照抄人物、地名、情节）】"]
        for ex in excerpts[:limit]:
            if not isinstance(ex, dict):
                continue
            text = str(ex.get("text") or "").strip()
            if text:
                lines.append(f"- {ex.get('kind') or '片段'}：{text[:700]}")
        if len(lines) > 1:
            body = (body + "\n" if body else "") + "\n".join(lines)
    if not body:
        return ""
    health = style_profile.get("corpus_health") or {}
    cleaned = style_profile.get("clean")
    flagged = [
        f"《{k}》检出并已剔除注入串「{v['marks'][0]['text']}」{v['marks'][0]['count']} 处"
        for k, v in health.items()
        if v.get("marks")
    ]
    if flagged and cleaned:
        note = "（拟合前已做语料体检：" + "；".join(flagged) + "）"
    elif flagged and not cleaned:
        note = (
            "（注意：参考语料检出疑似注入串但**未剔除**，"
            "下述数字已被污染，仅作弱参考）"
        )
    else:
        note = ""
    return (
        "\n【文风档案：从参考语料实测，按下列数字贴近】"
        "以下是统计出来的客观区间，不是修辞建议；生成时优先满足这些数字特征：\n"
        f"{body}\n"
        + (f"{note}\n" if note else "")
    )


def world_items_block(world_state: dict | None, *, limit: int = 5) -> str:
    """把 `writer_snapshot.world_state` 里的物件名渲染成「本场关键物件」块（L5）。

    upgrade2 / U-D 的第五条联动链：`play_world`（排演世界状态）→ 正文的抒情素材。
    「意象式收束」本来会被鼓励，但模型没有真实道具可用，只能凭空造 —— 这里把
    作者排演里**已经公开过**的物件名交过去（≤5 个），让它有据可依。

    纪律：
    - 只取**物件名**（`item` / `resource` 两类，`depleted` 的不列）；不取数值、
      持有者、原因 —— 更不取秘密（`world_state` 已是 `project_public` 的公开投影，
      这里不做任何二次扩展）；
    - 无 snapshot / 无物件 → 返回 **`""`** → 调用方 `_inline_block("")` 逐字节无变化。
    """
    if not isinstance(world_state, dict):
        return ""
    objects = world_state.get("objects")
    if not isinstance(objects, dict):
        return ""
    names: list[str] = []
    for kind in ("item", "resource"):
        bucket = objects.get(kind)
        if not isinstance(bucket, dict):
            continue
        for name in sorted(bucket):
            entry = bucket.get(name)
            if not isinstance(name, str) or not name.strip():
                continue
            if isinstance(entry, dict) and entry.get("depleted"):
                continue
            if name in names:
                continue
            names.append(name)
            if len(names) >= limit:
                break
        if len(names) >= limit:
            break
    if not names:
        return ""
    lines = "\n".join(f"- {name}" for name in names)
    return (
        "【本场关键物件（来自作者选定的排演，可作抒情素材）】\n"
        f"{lines}\n"
        "这些物件是已发生的公开事实：写作时可用于意象收束、动作与触感，"
        "不必每件都写进正文，也不要清点成清单或逐一交代来历。\n"
    )


def _merge_named(bible_items: list, kg_items: list) -> list:
    """按 name 合并角色：bible（用户构思）优先，KG 里 bible 没有的补在后面。"""
    merged: list = []
    seen: set[str] = set()
    for c in list(bible_items) + list(kg_items):
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        key = name or str(c)
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(c)
    return merged


def _merge_text(bible_items: list, kg_items: list) -> list:
    """按文本合并伏笔：去重保序，bible 在前。

    兼容两种 bible 形状（老项目是字符串，新圣经是分档对象）：
    - `main` 档**只输出「主线暗线存在」这一句**，标题与真相都不进提示词——
      标题往往就是答案，写进去等于提前剧透；
    - `arc` / `chapter` 取 `name` / `title`。
    """
    merged: list = []
    seen: set[str] = set()
    for f in list(bible_items) + list(kg_items):
        if isinstance(f, dict):
            if str(f.get("tier") or "").strip() == "main":
                text = "全书主线暗线（只可侧面暗示，禁止解释 / 提前揭晓）"
            else:
                text = str(f.get("name") or f.get("title") or "").strip()
        else:
            text = str(f).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        merged.append(text)
    return merged


def foreshadow_titles(items: list) -> list[str]:
    """把剧情圣经的 `foreshadowing`（字符串或分档对象）转成可注入的标题列表。

    `main` 档整条剔除：它由台账的「暗示点」负责注入，标题不能出现在提示词里。
    """
    titles: list[str] = []
    for item in items or []:
        if isinstance(item, dict):
            if str(item.get("tier") or "").strip() == "main":
                continue
            text = str(item.get("name") or item.get("title") or "").strip()
        else:
            text = str(item).strip()
        if text and text not in titles:
            titles.append(text)
    return titles


def merged_constraint_items(
    reminders: dict, plot_bible: dict | None
) -> tuple[list[dict], list[str]]:
    """「角色 / 伏笔」约束的**唯一合并口径**——system 提示块与 constraints 共用。

    权威顺序（评审 A 的 Q6）：plot_bible（用户构思 / bible）在前，图谱抽取在后。
    两处必须共用本函数，否则会出现「system 里列了、user 尾部那份自称完整的锁定名单里没列」
    这种自相矛盾的提示词——最高权威层被漏掉，模型会以为游离在约束之外。

    **bible 删除权威**（kg-cascade-protocol 阶段 2-3）：bible.characters **显式列了**
    名字时，未列入的 KG 角色约束整条剔除——用户在 bible 里删掉「顾辰逸」后，
    旧抽取事实再把他说成锁定角色，会与新设定矛盾（旧段不可改，但未来段必须只认新设定）。

    **空列表 ≠ 未宣告**（B3，2026-11-11）：`"characters": []` 是作者显式声明
    「本项目现在没有任何角色」，必须把 KG 角色约束全部剔除；只有**没有**
    `characters` 键（老项目 bible 只有 relationships/foreshadowing）才不过滤。
    旧实现用 `if bible_chars` 把两者混为一谈，删光角色后旧 KG 角色会回流。
    """
    bible = plot_bible if isinstance(plot_bible, dict) else None
    has_roster = bible is not None and "characters" in bible
    raw_chars = bible.get("characters") if bible else []
    bible_chars = raw_chars if isinstance(raw_chars, list) else []
    kg_chars = reminders.get("character_constraints") or []
    # 作者侧台账优先：`reminders["foreshadow_ledger"]` 一旦由引擎写入（哪怕是空
    # 列表，表示「台账存在但都回收了」），就不再读旧字符串字段，避免双权威。
    if "foreshadow_ledger" in reminders:
        bible_fores = list(reminders.get("foreshadow_ledger") or [])
    else:
        bible_fores = (bible.get("foreshadowing") or []) if bible else []
    kg_fores = [h.get("question") for h in (reminders.get("unresolved_plotholes") or [])]
    # 只过滤 **KG 抽来的**伏笔里的对话碎片：抽取器会把台词当悬念
    # （实测 19 条里 14 条是「“你把我当什么？”」这类），它们照原样进 system
    # 约束块会白占位置，还可能让模型误以为那是要推进的悬念。
    # **用户自己在剧情 bible 里写的伏笔一个字都不动**（那是权威）。
    if kg_fores:
        from app.kg.foreshadow_quality import split_quality

        _keep, _junk = split_quality([str(f) for f in kg_fores if f])
        if _junk:
            logging.getLogger(__name__).info(
                "伏笔约束：剔除 %d 条疑似对话碎片的 KG 伏笔（保留 %d 条）",
                len(_junk), len(_keep),
            )
        kg_fores = _keep
    if has_roster:
        declared: set[str] = {
            str((c.get("name") if isinstance(c, dict) else c) or "").strip()
            for c in bible_chars
        }
        declared.discard("")
        if declared:
            kg_chars = [
                c for c in kg_chars
                if not isinstance(c, dict)
                or not str(c.get("name") or "").strip()
                or str(c.get("name")).strip() in declared
            ]
        else:
            # 显式空清册：本项目现在没有任何角色 → 不再带任何 KG 角色约束。
            kg_chars = []
    return _merge_named(bible_chars, kg_chars), _merge_text(bible_fores, kg_fores)


def _narrative_block(style_narrative: dict | None,
                     allowed_novel_ids: set[int] | list[int] | None = None,
                     *, opening: bool = False,
                     mode: str = "original",
                     timeline: dict | None = None,
                     entity_names: set[str] | None = None,
                     used_rules: list[dict] | None = None) -> str:
    """把叙事档案渲染成静态提示块，进 system prompt。

    与【文风档案】的分工：【文风档案】是统计数字（L1 表层），【叙事档案】是
    LLM 提炼的叙事手法规则（L2/L3 认知层）。两者互补——数字管「像不像」，
    规则管「怎么写」。

    `allowed_novel_ids` 用于来源隔离：续写项目只渲染续写书自己的规则，
    原创项目按当前参考书集合渲染；None 表示不过滤（兼容旧调用）。

    `opening`：首段（`is_opening`）时降权「越来越精简」的漂移趋势，并加一句
    篇幅优先——开篇需要铺陈，不能让参考语料的后期收缩趋势把开篇写成短摘要。
    档案本身不改，只在渲染层过滤。

    `mode`：渲染用途（original / continuation / dialogue），决定配额与声音排序。
    传错由 `describe_narrative` 抛 ValueError，不静默落回原创。
    `timeline`：KG 侧剧情时间线；续写必填，缺了由 `describe_narrative` 报错。
    """
    if not style_narrative:
        return ""
    from app.style.narrative import describe_narrative
    body = describe_narrative(
        style_narrative, allowed_novel_ids=allowed_novel_ids, opening=opening,
        mode=mode, timeline=timeline, entity_names=entity_names,
        used_rules=used_rules,
    )
    if not body:
        return ""
    return body + "\n"


def _author_habit_section(block: str) -> str:
    """作者本人写作习惯 → system 提示块。

    与【文风档案】的分工：【文风档案】是**参考书**的实测数字，教「像那本书」；
    这里是**作者自己写过的正文**统计出来的习惯，教「像你自己」。
    两者可以同时存在：先贴近参考书，再收敛到作者本人的手感。

    为空时输出空串，与旧版逐字节相同。
    """
    body = (block or "").strip()
    if not body:
        return ""
    return (
        "\n【作者本人写作习惯：从你写过的正文统计，优先贴近】\n"
        "以下是作者自己写出来的客观特征，不是修辞建议。"
        "与上面的参考书档案冲突时，以这里为准——这是作者本人的手感。\n"
        f"{body}\n"
    )


def _dungeon_block(plot_bible: dict | None, chapter: int | None) -> str:
    """副本块（L4）：无限流 / 规则怪谈的结构骨架。

    副本存在 `plot_bible["dungeons"]`（数组，零迁移）。给了 `chapter` 时只渲染
    覆盖本章的副本，避免把全书副本表都塞进提示词。没有副本时返回空串，
    与旧版逐字节相同。
    """
    try:
        from app.generation.dungeons import render_block

        body = render_block(plot_bible, chapter=chapter)
    except Exception:  # noqa: BLE001 —— 副本块是增强，取不到就不注入
        return ""
    if not body:
        return ""
    return (
        "\n【副本结构（作者设定；本章须与之一致）】\n"
        "每个副本是一个独立闭环：背景、准入、规则、通路、结算、代价继承。\n"
        "本章只写覆盖本章的副本；不要提前使用后续副本的规则、道具或真相。\n"
        f"{body}\n"
    )


def _method_pack_block(text: str | None) -> str:
    """题材方法包块（L2）：按「时刻」注入该题材该读的方法。

    与【文风档案】的分工：文风档案是**参考书**的实测数字，教「像那本书」；
    方法包是**题材**的结构方法，教「这类故事该怎么搭」。两者互不替代。

    为空时输出空串，与旧版逐字节相同。
    """
    body = (text or "").strip()
    if not body:
        return ""
    return (
        "\n【题材方法（这类故事的结构方法，不是剧情）】\n"
        "以下是这个题材的通用写法，用来决定「怎么搭」；"
        "具体人物、地名、情节仍按本书设定，不要照搬方法里的例子。\n"
        f"{body}\n"
    )


def _catalog_skeleton_block(text: str | None) -> str:
    """目录骨架常驻块（设计稿 §5.12.1）：只给路径名 + 条数，不塞规则正文。

    固定落在【文风要求】/文风硬指标之后、【续写纪律】之前：这是原创档的常驻
    导航块，作者写正文时先看到验收口径，再看到「可以自己查什么」。骨架自身
    已按「通用→结构→技法」排序，这里只补一句用途说明，避免模型把条数当成
    正文素材。

    **路径键映射（2026-11-13）**：骨架渲染的是中文标签，而 `browse/search`
    的 `path/l1` 以英文键为主。工具侧已对中文标签做归一，照标签拼路径不会再
    空转；这里仍追加一张从 `catalog_paths` 常量生成的对照表，让模型优先用
    英文键做精确对照，不猜键名。
    """
    if not text:
        return ""
    return (
        "\n【检索目录（导航用）】下面只列出规则分布，供你决定查哪一类；"
        "不要把路径名或条数写进正文。\n"
        f"{text}\n"
        f"{_catalog_path_keys()}\n"
    )


def _catalog_path_keys() -> str:
    """五级目录的「英文键=中文标签」速查（优先用左值，中文标签也可直接使用）。"""
    try:
        from app.retrieval.catalog_paths import (
            L1_LABELS, L2_LABELS, L3_LABELS, L4_LABELS,
        )
    except Exception:  # noqa: BLE001 —— 映射表只是导航增强，缺了不影响正文
        return ""
    l1 = " / ".join(f"{k}={v}" for k, v in L1_LABELS.items())
    l2 = " / ".join(f"{k}={v}" for k, v in L2_LABELS.items())
    l3 = " / ".join(f"{k}={v}" for k, v in L3_LABELS.items())
    l4 = " / ".join(f"{k}={v}" for k, v in L4_LABELS.items())
    return (
        "【路径键（优先用英文键；中文标签也会被工具归一，可直接使用）】\n"
        f"l1：{l1}\n"
        f"L2 场景域：{l2}\n"
        f"L3 节拍：{l3}\n"
        f"L4 技法：{l4}\n"
        "层级拼法：结构卡 `style/<L2键>/<L3键>`，技法卡 `style/<L2键>/<L4键>`；"
        "不确定就先 `browse(level=1)` → `browse(level=2, path=\"style\")` 拿真实键。"
    )


#: 提示词覆写（runtime override）块标题。三个标题与
#: `app.agents.prompt_overrides.PromptKey` 的三个槽位一一对应，**落点语义沿用
#: 该文件 :40-66 的既有定义，不自创**：
#: - style_suffix     → 【风格】区（风格维度 / 文风档案 / 叙事档案）之后；
#: - constraint_note  → 【续写纪律】之后；
#: - directive_suffix → 【续写指令】之后。
#: 标题显式标注「作者助理微调 / 非参考语料规则」：覆写来自助理 agent 的自动
#: 微调，不是参考作者的行为规则——不能让模型把覆写误读成【文风档案】那种
#: 从参考语料实测出来的规则。
_OVERRIDE_STYLE_HEADER = "风格补充（作者助理微调，非参考语料规则）"
_OVERRIDE_CONSTRAINT_HEADER = "续写纪律补充（作者助理微调）"
_OVERRIDE_DIRECTIVE_HEADER = "续写指令补充（作者助理微调）"


def _override_section(header: str, text: str | None) -> str:
    """渲染一条提示词覆写块；空文本返回 `""`（拼接结果逐字节不变）。

    `resolve_prompt_block()` 未读到覆写时返回空串，此时本函数必须不产生
    任何字符——这是「老项目零影响」的唯一兼容底线。纯空白同样按未设置处理，
    避免库里误存空白行时拼出只有标题的空块。
    """
    body = (text or "").strip()
    if not body:
        return ""
    return f"【{header}】\n{body}\n"


def _inline_block(text: str | None) -> str:
    """渲染一段自带标题的约束块；空文本返回 `""`（逐字节兼容）。"""
    body = (text or "").strip()
    return f"{body}\n\n" if body else ""


def _dialogue_rule(row: dict) -> str:
    maximum = float(row.get("max") or 0)
    if row.get("policy"):
        return f"达到4段时占比≤{maximum:.1%}，连续不超过{row['policy']['limits']['dialogue']}段"
    return f"≤{maximum:.1%}" if maximum > 0 else "0 段（当前闸门上限为 0）"


def _gate_block() -> str:
    """生成侧硬指标块：数字必须与 `consistency.GEN_GATE_LIMITS` 同源。

    为什么写死在 system 里：三章实测的句长 12–14 / CV 0.50–0.55 / 段均 11 /
    问号 15–20，都发生在「档案数字已经出现在提示里」的情况下。说明光有数字
    不够，还得把它写成**可核对的验收项**并与 `style_check` 的闸门同阈值——
    否则模型会把“长短句交错”读成修辞建议，继续按短句惯性写。

    阈值从常量读，不在这里另抄一份：改闸门就同步改提示，杜绝两套口径。
    """
    from app.style.consistency import (
        ARCHIVE_CHAPTER_PERCENTILES, GEN_GATE_LIMITS, active_dialogue_mix_reference,
        active_dialogue_optional, active_full_limits, active_gate_limits,
        active_rhythm_reference,
    )

    cp = ARCHIVE_CHAPTER_PERCENTILES

    def _p(key: str, field: str = "p50") -> float:
        """对白档位：章级分位（与闸门新增项同一张表，不另抄数字）。"""
        return float(cp[key][field])

    def _target(key: str, unit: str = "") -> str:
        limit = GEN_GATE_LIMITS.get(key) or {}
        lo, hi = limit.get("min"), limit.get("max")
        if lo is not None and hi is not None:
            return f"{lo}–{hi}{unit}"
        if lo is not None:
            return f"≥{lo}{unit}"
        return f"≤{hi}{unit}"

    short = GEN_GATE_LIMITS.get("短句占比") or {}
    long40 = GEN_GATE_LIMITS.get("长句占比") or {}
    long_mid = GEN_GATE_LIMITS.get("长句31_39占比") or {}
    # v23：对白字占比进单章硬判，下限由 engine 按参考线 p25 注入；
    # 提示必须读**当前生效**的判罚带，否则会印出常量表里的旧下限（6%）。
    # 对白豁免的题材整块不写对白硬指标（见下方 `dialogue_optional`）。
    dialogue_optional = active_dialogue_optional()
    _active = active_gate_limits()
    dlg = (
        _active["对白字占比"] if "对白字占比" in _active
        else (GEN_GATE_LIMITS.get("对白字占比") or {})
    )
    # 极短纯对白段上限读**当前闸门**（v10 起为参考书非零章 p90），不写死 0：
    # 常量表里该项是退回值 0，直接读它会让提示要求「必须为 0」而闸门实际允许 3.2%。
    jit = active_gate_limits().get("极短纯对白段占比") or {}
    nar = GEN_GATE_LIMITS.get("叙述单句段占比") or {}
    nar_band = f"{float(nar.get('min') or 0):.0%}–{float(nar.get('max') or 0):.0%}"
    # 段均句数与并段护栏取**同一份**参考带（`active_full_limits`）：档案可推时
    # 是章级 p10–p90，否则退回块级表。提示词里不再写「一段 2–3 句」这种手拍句数。
    spc = active_full_limits().get("段均句数") or {}
    spc_lo, spc_hi = spc.get("min"), spc.get("max")
    if spc_lo is not None and spc_hi is not None:
        spc_band = f"{float(spc_lo):g}–{float(spc_hi):g}"
    elif spc_lo is not None:
        spc_band = f"≥{float(spc_lo):g}"
    elif spc_hi is not None:
        spc_band = f"≤{float(spc_hi):g}"
    else:
        spc_band = "按档案"
    # v14：短句/长句的展示区间也跟参考档案走（卷口径 p10–p90），
    # 否则「短句 6%–25%」会和配额里的「至少 12.3%」自相矛盾。
    rhythm = active_rhythm_reference() or {}
    short_r = rhythm.get("短句占比") or {}
    long_r = rhythm.get("长句占比") or {}
    if short_r.get("p10") is not None and short_r.get("p90") is not None:
        short_band = f"{float(short_r['p10']):.0%}–{float(short_r['p90']):.0%}"
    else:
        short_band = f"{short.get('min', 0):.0%}–{short.get('max', 0):.0%}"
    if long_r.get("p10") is not None and long_r.get("p90") is not None:
        long_band = f"{float(long_r['p10']):.0%}–{float(long_r['p90']):.0%}"
    else:
        long_band = f"{long40.get('min', 0):.0%}–{long40.get('max', 0):.0%}"
    jit_rule = _dialogue_rule(jit)
    # 对白现在只判下限（≥22%），没有上限带；不能再拼成「22%–0%」。
    # 对白豁免的题材（荒野求生/硬科幻/纯心理）两项都是 None：此时不写数字，
    # 改成「不设对白占比要求」，否则 `f"≤{None:.0%}"` 会直接抛 TypeError。
    dlg_lo, dlg_hi = dlg.get("min"), dlg.get("max")
    if dialogue_optional:
        dlg_band = ""
    elif dlg_lo is not None and dlg_hi is not None:
        dlg_band = f"{dlg_lo:.0%}–{dlg_hi:.0%}"
    elif dlg_lo is not None:
        dlg_band = f"≥{dlg_lo:.0%}"
    elif dlg_hi is not None:
        dlg_band = f"≤{dlg_hi:.0%}"
    else:
        dlg_band = ""
    # v14：对白句类配比不再手写「5/2/2/2」，改为参考书**章级**分位折算到每 10 句。
    # 指标：对白陈述句占比 p50、对白问句占比 p25/p90、对白感叹句占比首个非零分位、
    # 对白叹词起头占比首个非零分位；无活动参考时退成不带数字的定性句（不写死）。
    mix = active_dialogue_mix_reference() or {}
    if mix:
        n_stmt = max(0, round(10 * float(mix.get("陈述p50") or 0)))
        n_q_lo = int(10 * float(mix.get("问句p25") or 0))
        n_q_hi = max(n_q_lo + 1, round(10 * float(mix.get("问句p90") or 0)))
        n_exc = max(1, int(-(-(10 * float(mix.get("感叹p25") or 0)) // 1)))
        n_tan = max(1, int(-(-(10 * float(mix.get("叹词p50") or 0)) // 1)))
        mix_line = (
            f"对白按每 10 句配比（参考书章级分位折算，仅参考，勿凑数）：陈述约 {n_stmt} 句、"
            f"问句 {n_q_lo}–{n_q_hi} 句、感叹 ≥{n_exc} 句、叹词起头 ≥{n_tan} 句，"
            f"连续追问 ≤{n_q_hi} 轮；不要靠删对白来降问号。"
        )
    else:
        mix_line = (
            "对白按陈述为主、问句与感叹穿插来配比，连续追问不要成串；"
            "不要靠删对白来降问号。"
        )
    return (
        "【文风硬指标（与参考档案同一统计口径，写完必须自查）】\n"
        f"- 句长平均 {_target('句长均值', ' 字')}；句长 CV {_target('句长CV')}："
        "长短必须拉开，不能整段都是中短句。\n"
        f"- ≤4 字短句占 {short_band}（参考卷口径）："
        "**≤4 字的对白不得单独成段**：要么与说话人的"
        "神态/动作同段（“丫头，走吧。”老周把烟摁灭），要么补一句旁人反应；"
        f"叙述单句段是参考书的正常结构（{nar_band}），不要为凑段均把它并掉。\n"
        f"- 长句：≥40 字句 {long_band}（参考卷口径）；"
        f"31–39 字句占 {long_mid.get('min', 0):.0%}–{long_mid.get('max', 0):.0%}。"
        "长句要展开成分句递进，不是加逗号凑长度；长短必须在同一段内交替。\n"
        f"- 段均 {_target('段长均值', ' 字')}；段均句数 {spc_band} 句，"
        "不要把一句话拆成一段，也不要把多句硬并成一段。\n"
        + (
            f"- 对白字占比 {dlg_band}（**低于下限即判不合格，会触发重写**）；"
            if dlg_band
            else "- 对白字占比不设要求（这类故事靠叙述推进，对白多少都行）；"
        )
        + f"问号 {_target('问号每千字', ' 个/千字')}。"
        f"{mix_line}\n"
        # 对白豁免的题材不写「对白校准」整块：那里全是「对白要够多、够碎、够不平」
        # 的硬要求，与「这类故事靠叙述推进」直接冲突，会把模型往加对白的方向推。
        + (
            "【对白校准（2026-11-13 档案实测，与闸门同一把尺；碎与平都要治）】\n"
            f"- 不碎：极短纯对白段（整段只有引号、且 ≤4 字）{jit_rule}；"
            "说话人改变时另起一段，不为凑字数逐句补动作。\n"
            "- 不平：按人物身份和当下目的选择语气。群聊或通话只写影响判断的消息和反应。"
            "感叹、叹词和打断只在有情绪依据时出现，配比仅作参考。\n\n"
            if dlg_band
            else ""
        )
    )


def _length_block(max_chars: int | None = None) -> str:
    """字数硬上限块（v5）：必须出现在首遍 system，不能只靠参数。

    口径与闸门同源：`consistency.char_count` 的字符数（含标点与换行），超过
    目标 ×1.2 判违规。数字从 `length_limits()` 取，不在这里另抄一份。
    """
    from app.style.consistency import LENGTH_LIMIT_RATIO, length_limits

    lim = length_limits(max_chars)
    return (
        "【字数硬上限（写完必须自查）】\n"
        f"- 正文**总字数**（含标点与换行）上限 {lim['max']} 字，"
        f"目标 {lim['target']} 字；超过 {lim['max']} 字直接判不合格并触发重写。\n"
        f"- 超出时只许压缩、合并、删冗句，不许靠加场景、加人物、加支线来凑长度。\n\n"
    )


def _short_length_block(max_chars: int | None = None) -> str:
    """短篇篇幅块（**软目标**，不是连载的硬上限）。

    用户明确「篇幅超标没关系」后，短篇的提示不再写「超过 X 直接不合格」——
    模型为了躲硬上限会删情节，或用硬上限当扩写许可。这里只给整篇预算，
    并明确优先保证完整性、不要为凑字数加支线。
    """
    from app.style.consistency import length_limits

    lim = length_limits(max_chars)
    return (
        "【篇幅（短篇口径）】\n"
        f"- 整篇目标约 {lim['target']} 字；这是预算，不是必须逐字命中的硬指标。\n"
        "- 优先把故事写完整：该发生的事、关系变化、结尾都要落地；\n"
        "- 不要为了凑字数加支线、加人物或重复场景；写到目标附近且故事完整，就直接收束。\n\n"
    )


def _chapter_quota_block(
    max_chars: int | None, min_chars: int | None = None, *, short: bool = False
) -> str:
    """user 侧可执行配额块：目标字数、极短纯对白段、消息段中位。

    为什么放在 user 而不是只放 system：system 的硬指标块离「请续写……」最近的一句
    仍然是风格口径，且与叙事档案同块竞争注意力。user 尾部是模型最后读到的位置，
    这里复述的必须是**可数的绝对量**，否则模型仍可以用「删字」而不是「并段」
    把段均比值做达标。

    **不再给段数上限**（v13）：旧口径的 `max(档案段数下限, 汉字数÷21)` 既不在闸门
    判、也没被执行（第 29 章按它该 ≤184 段，实际 324 段）。段长/段数一律只记录，
    由参考线（句长均值、对白配比）引导收敛，不设硬目标。

    **不再给绝对句数下限**（v15）：v14 的「≤5 字短句至少 N 句 / ≥40 字长句至少
    M 句」同样没被执行（第 31 章实到约 17 / 8 句，闸门也不判）。短句/长句只保留
    `_gate_block` 里参考书 p10–p90 的百分比区间，不再折算成绝对句数。

    所有数字来源：
    - 目标汉字数与上限：`length_limits(max_chars)`；
    - 极短纯对白段上限：`active_gate_limits()`（档案现推，与单章闸门同一份）；
    - 消息/对白段字数中位：`ARCHIVE_CHAPTER_PERCENTILES["消息段字数中位"]["p10"]`。
    """
    from app.style.consistency import (
        ARCHIVE_CHAPTER_PERCENTILES,
        active_gate_limits,
        length_limits,
    )

    lim = length_limits(max_chars)
    target = int(lim["target"])
    gate = active_gate_limits()
    # 极短纯对白段上限读当前闸门现推值（v10 起为参考书非零章 p90），不许写死 0。
    jit = gate.get("极短纯对白段占比") or {}
    jit_rule = _dialogue_rule(jit)
    dialogue_waiver = bool(
        isinstance(jit.get("policy"), dict) and jit["policy"].get("authorial_waiver")
    )
    if dialogue_waiver:
        dialogue_line = (
            "- **极短纯对白段（整段只有引号、且 ≤4 字）**：作者已确认本章的留白/误解，"
            "短答可以独立成段，不再按段数或占比硬判；只在真正承载沉默、回避或关系变化时使用，"
            "删去无信息的重复接话，也不为凑指标堆短答。"
        )
    else:
        dialogue_line = (
            f"- **极短纯对白段（整段只有引号、且 ≤4 字）{jit_rule}**："
            "换人换段，删去无信息的重复接话。"
        )
    msg_med = float(
        ARCHIVE_CHAPTER_PERCENTILES["消息段字数中位"]["p10"]
    )
    lines = [
        "【本篇配额（可执行；写完按段自查，超了就是不合格）】"
        if short else
        "【本章配额（可执行；写完按段自查，超了就是不合格）】",
        (
            f"- 目标 {target} 个汉字；初稿合格带 {int(min_chars)}–{lim['max']} 个汉字"
            "（按正文汉字数统计，写完可自查）。"
            if isinstance(min_chars, int) and min_chars > 0
            else f"- 目标 {target} 个汉字。"
        ),
        dialogue_line,
        "- 短句**不限于对白**：动作、拟声、停顿、单字应答构成的叙述短句同样计入"
        "文风硬指标里的短句区间，不必靠单独成段的短对白凑数。",
        f"- 消息/对白段字数中位参考 {msg_med:g} 字，优先保证人物说话自然。",
        (
            "- 篇幅以「故事完整」为先：超过目标较多只会记录告警，"
            "不要为了压字数删掉关键情节或结尾。"
            if short else
            f"- 若正文汉字数已超过 {lim['max']} 硬上限，则以压缩为第一目标，"
            "允许删短句、删对白、删可割舍情节（篇幅要求，与段均无关）。"
        ),
    ]
    # v15：**删掉「≤5 字短句至少 N 句 / ≥40 字长句至少 M 句」**（照删「段数上限
    # 189」的同一原则）。第 31 章实测短句约 17 句、长句约 8 句，离 v14 折算的
    # 30 / 20 差得远，说明这条绝对句数既没被执行、闸门也不判——写着不执行的指令
    # 只会制造「已经在管」的假象。短句/长句改为**只给 `_gate_block` 的 p10–p90
    # 参考区间**（同一次修订、同一份 `rhythm_reference`），不再折算绝对句数。
    if jit.get("policy"):
        from app.style.scene_prose import guidance
        lines.append(guidance(jit["policy"]))
    return "\n".join(lines)


def _dialogue_reference_block(short: bool = False) -> str:
    """对白配比参考 + **硬约束**（v23）。

    数字来源：`active_dialogue_reference()`——engine 从参考档案的章级分位现推
    p25/p50/p75，并附带本书最近一卷的实测值；未写入时退回
    `ARCHIVE_BLOCK_PERCENTILES["对白字占比"]`（此时不写本书实测）。

    v23 起不再是「只给方向」：**章级 p25**（`hard_floor`）同时是
    `generation_gate` 的单章下限，低于它即判不合格并触发重写。提示必须把
    这件事说透，否则模型仍会按「对白可写可不写」的惯性，把第 1 章写成
    7.8% 的叙述体。
    """
    from app.style.consistency import (
        ARCHIVE_BLOCK_PERCENTILES, active_dialogue_reference,
    )

    ref = active_dialogue_reference() or {}
    static = ARCHIVE_BLOCK_PERCENTILES["对白字占比"]
    p25 = float(ref.get("p25", static["p25"]))
    p50 = float(ref.get("p50", static["p50"]))
    p75 = float(ref.get("p75", static["p75"]))
    floor = float(ref.get("hard_floor", p25))
    window = int(ref.get("window") or 0)
    scale = f"卷口径（连续 {window} 章块）" if window else "章级"
    origin = (
        "由参考档案现推，换参考书自动重算"
        if ref.get("source") else "静态参考值（未取到当前参考书分位）"
    )
    lines = [
        "【对白配比硬约束（低于下限即判不合格）】",
        f"- 参考书{scale}「对白字占比」：p25 {p25:.1%} / p50 {p50:.1%} / "
        f"p75 {p75:.1%}（{origin}）。",
        f"- {'本篇' if short else '本章'}**硬下限 {floor:.1%}**"
        "（参考书章级 p25）：低于它会被判不合格并重写。"
        "场景里该说话的地方必须让人物开口，用一来一回的对话推进；"
        "不要用「他想了想」「事情并不简单」这类叙述代替人物台词。",
        f"- 上限同样是参考线：**明显高于 p75 {p75:.1%} 就是失衡**。"
        "整章对白多到像剧本时，把最碎的那部分对白改成「动作 + 神态 + 旁人反应」，"
        f"让占比落回 p25 {p25:.1%}–p75 {p75:.1%}（p50 {p50:.1%} 附近最好）；"
        f"硬下限 {floor:.1%} 仍必须守住。",
    ]
    recent = ref.get("book_recent_ratio")
    n = int(ref.get("book_recent_chapters") or 0)
    if isinstance(recent, (int, float)) and n:
        recent = float(recent)
        diff = recent - p50
        gap = f"{abs(diff) * 100:.1f} 个百分点"
        if recent < floor:
            lines.append(
                f"- 本书最近 {n} 章实测 {recent:.1%}，**低于硬下限 {floor:.1%}**"
                f"（差 {(floor - recent) * 100:.1f} 个百分点）。"
                f"{'本篇' if short else '本章'}必须把对白拉起来："
                "优先写人物之间的成段对话（每个场景至少一轮完整的你来我往），"
                "把纯叙述的信息改成由角色说出来。"
            )
        else:
            trend = "明显高于" if diff > 0 else ("低于" if diff < 0 else "接近")
            lines.append(
                f"- 本书最近 {n} 章实测 {recent:.1%}，{trend}参考 p50 "
                f"{p50:.1%}（{gap}）。"
            )
            if diff > 0:
                lines.append(
                    "- 处理方式：不要再抬高对白字占比。同样的信息量优先写成"
                    "「动作 + 神态 + 旁人反应」的叙述，或把对白压短后补叙述；"
                    f"但仍不得低于硬下限 {floor:.1%}。"
                )
    return "\n".join(lines)


def _sentence_reference_block() -> str:
    """句长参考线（v13，**非硬判罚**）。

    为什么是「句长均值」而不是「段长均值」：把段长缺口拆成
    `段长均值 = 段均句数 × 句长均值` 后，句长偏离参考带最远，且是最近一次
    下滑的主因（卷 2 → 第 29 章约 57%）。段长本身仍只记录、不设目标——
    给它定参考带等于重新引入段落结构目标。

    数字来源：`active_sentence_reference()`——engine 从参考档案的**卷口径**
    （连续 `volume_chapters` 章块）分位现推 p10/p50/p90，并附带本书最近
    14 章实测值；未写入时退回 `ARCHIVE_BLOCK_PERCENTILES["句长均值"]`
    （此时不写本书实测）。措辞里不出现「必须」「不合格」。
    """
    from app.style.consistency import (
        ARCHIVE_BLOCK_PERCENTILES, active_sentence_reference,
    )

    ref = active_sentence_reference() or {}
    static = ARCHIVE_BLOCK_PERCENTILES["句长均值"]
    p10 = float(ref.get("p10", static["p10"]))
    p50 = float(ref.get("p50", static["p50"]))
    p90 = float(ref.get("p90", static["p90"]))
    window = int(ref.get("window") or 0)
    scale = f"卷口径（连续 {window} 章块）" if window else "章级"
    origin = (
        "由参考档案现推，换参考书自动重算"
        if ref.get("source") else "静态参考值（未取到当前参考书分位）"
    )
    lines = [
        "【句长参考线（非硬判罚，只做校准）】",
        f"- 参考书{scale}「句长均值」：p10 {p10:.1f} / p50 {p50:.1f} / "
        f"p90 {p90:.1f} 字（{origin}）。",
    ]
    recent = ref.get("book_recent_mean")
    n = int(ref.get("book_recent_chapters") or 0)
    if isinstance(recent, (int, float)) and n:
        recent = float(recent)
        diff = recent - p50
        trend = "明显短于" if diff < 0 else ("长于" if diff > 0 else "接近")
        lines.append(
            f"- 本书最近 {n} 章实测 {recent:.1f} 字，{trend}参考 p50 "
            f"{p50:.1f} 字（差 {abs(diff):.1f} 字）。"
        )
        if diff < 0:
            lines.append(
                "- 处理方式：把同一场景里的连续动作、神态与叙述并成一句，"
                "不要一句一断；长句用逗号分层，而不是拆成多个短句。"
                "此项不判违规，只看是否向参考带收敛。"
            )
    return "\n".join(lines)


#: 首段角色卡遮罩：这些措辞一出现，等于把后续底牌（幕后主使 / 阴谋 / 身份反转）
#: 提前摊开。首段只保留姓名与不剧透的身份，命中即降级为「不展开」。
_OPENING_SPOILER_MARKERS = (
    "幕后", "主使", "主谋", "黑手", "真凶", "凶手", "内鬼", "卧底",
    "阴谋", "推动", "计划", "其实是", "原来是", "身份是", "底牌",
)
_OPENING_SPOILER_MASK = "（涉及后续揭底，本节不展开）"

#: premise 里一旦出现这些词，说明已经讲到结局 / 底牌；首段只保留它之前的高概念。
_OPENING_PREMISE_STOPWORDS = (
    "真相", "阴谋", "结局", "最终", "幕后", "计划", "反转", "复仇",
)


def _is_opening_spoiler(text: str | None) -> bool:
    value = str(text or "")
    return any(marker in value for marker in _OPENING_SPOILER_MARKERS)


#: 温情类基调的识别词：向导「情感基调」的取值，或用户在 premise 里写明的意图。
_WARM_TONE_MARKERS = (
    "温情", "治愈", "亲情", "陪伴", "暖", "日常", "家庭", "守候",
)

#: 搞怪类基调的识别词：向导「情感基调」的取值，或用户在 premise 里写明的意图。
#:
#: 刻意不用「轻松」这种宽泛词单独命中——它常出现在「轻松带冷幽默」这类组合里，
#: 单用会把「节奏轻快」误判成「要写喜剧」。组合词（冷幽默/黑色幽默）保留，
#: 因为它们本身就是明确的喜剧信号。
_HUMOR_TONE_MARKERS = (
    "幽默", "搞怪", "搞笑", "喜剧", "荒诞", "吐槽", "沙雕", "无厘头",
    "诙谐", "戏谑", "逗趣", "反差萌", "冷幽默", "黑色幽默",
)


def tone_directive(premise: str | None) -> str:
    """从 premise（含向导「创作问答」里的情感基调）识别基调，返回硬约束文本。

    识别两类基调，**搞怪优先于温情**（同时出现时以更具体的喜剧意图为准）：

    - 搞怪 / 幽默：模型默认会把「死亡倒计时」「追捕」这类设定写成冷峻正剧，
      参考语料却是「口语吐槽 + 荒诞反差」，不显式要求就会丢掉喜剧底色；
    - 温情 / 治愈：模型默认会把它写成事件驱动的悬疑或职场戏，实测（项目 18）
      正文里「登记 25 / 窗口 9 / 规矩 4」全是机关流程语言，真正的情感落点
      只剩结尾两行。

    识别不到就返回空串，不改变原有行为。
    """
    text = str(premise or "")
    if any(word in text for word in _HUMOR_TONE_MARKERS):
        return (
            "【情感基调：搞怪（硬约束）】\n"
            "- 这一篇的底色是「好笑」，不是「沉重」：冲突、危机、误会都要往荒诞和"
            "反差上写，让读者在紧张里笑出来；不要写成冷峻克制的正剧；\n"
            "- **笑点主要长在叙述里，不是长在对白里**：靠主角的内心吐槽、荒诞比喻、"
            "错位反应、一本正经的胡说制造笑点。对白保持口语，但**不要靠堆对白、"
            "堆问句来制造热闹**——那是剧本，不是小说；\n"
            "- **不要写成剧本式对白流**：整段只有引号的纯对白段要少（参考语料不到 1%），"
            "一句话独立成段的叙述段要多（参考语料约四成）；对白前后必须带动作、神态、"
            "旁人反应或环境声，让读者看得见场景，而不是只听见声音；\n"
            "- 每 300 字至少一处可指认的荒诞细节（离谱的比喻、一本正经的胡说、"
            "反差动作），不靠形容词说「很好笑」；\n"
            "- 主角的内心活动允许自嘲、吐槽、网络化比喻；情绪不直陈，用"
            "「一万匹草泥马」这类夸张意象外化，而不是写「他感到很无语」；\n"
            "- 对白要口语、要抢话、要答非所问；允许语气词、半截句、重复、改口，"
            "人物可以一本正经地说离谱的话，也可以互相拆台；但一场对话里要有一两句"
            "完整的话，不能全是三五个字的短句；\n"
            "- 严肃设定（死亡、倒计时、追捕）照常推进，但叙述口吻保持轻快："
            "用吐槽消解沉重，不是把沉重写成段子，也不是回避代价；\n"
            "- 不要为了搞笑牺牲逻辑与人物：笑点必须长在情节和人物性格上，"
            "不能靠降智、装傻或硬塞网络梗；\n"
            "- 结尾可以留钩子，但钩子也要带一点荒诞感或反差，不要写成阴森恐怖。"
        )
    if not any(word in text for word in _WARM_TONE_MARKERS):
        return ""
    return (
        "【情感基调：温情（硬约束）】\n"
        "- 这一篇要写的是「暖」，不是事件：冲突来自关系里的误会、体面与克制，"
        "不要用事故、追捕、悬疑谜团开场或推进；\n"
        "- 情绪必须落在可触摸的东西上：食物、天气、旧物、手上的动作、没说出口的一句话；"
        "每 300 字至少一个具体的物件或动作，不允许整段只写流程与对话推进；\n"
        "- 允许慢：可以用一整段写一顿饭、一次修理、一段路，不必每段都有转折或钩子；\n"
        "- 制度、公文、流程只能当背景道具，不能成为主叙述语言；写「办事」不超过三句就要回到人；\n"
        "- 不要为了「暖」把设定现实化：前提里若已有奇幻/架空设定（天界、冥府、"
        "异世界、时间错位等），必须原样保留并作为情节骨架兑现，只把情绪与细节写实；"
        "不要把这类职业、机构改写成现实单位的办事流程。前提里没有这类设定时，"
        "不要凭空添加；\n"
        "- 结尾落在温度上：一个动作或一句家常话收住，不写**总结式/判断式**抒情（「这才是…」「说到底…」），也不留悬念钩子；意象、物件、感官收束是鼓励的；\n"
        "- 现代题材一律用正常人称，禁止「老夫 / 本座 / 在下 / 本官」这类古风自称。"
    )


#: 多视角写法的关键词。`pov_directive` 与 `wizard._wants_pov` 共用这一份，
#: 避免「提示里认多视角、圣经里不认」两套口径。
_MULTI_POV_WORDS: tuple[str, ...] = (
    "多视角", "群像", "双视角", "双线叙事", "多线叙事", "POV",
)


def _is_multi_pov_text(text: str | None) -> bool:
    """文本里是否写了多视角写法（供 `pov_directive` 与圣经提示共用）。"""
    blob = str(text or "")
    return any(word in blob for word in _MULTI_POV_WORDS)


def pov_directive(premise: str | None, chapter_pov: str | None = None) -> str:
    """从 premise 的「写法」里识别人称，返回硬约束；识别不到返回空串。

    真机实测（项目 24）：premise 明写「写法：第一人称 / 沉浸 / 心理流」，
    成稿仍是第三人称（「他」35 次 / 「我」4 次）。一行描述压不过模型的默认
    叙事习惯，必须单独提成硬约束；第二轮 A 组恢复第一人称也说明这属于运气。

    覆盖四种：第一人称 / 第三人称 / 多视角（群像）/ 第二人称。
    向导的「多视角 · 群像」选项此前没有任何约束，模型会退回默认第三人称，
    群像线因此塌成单主角——这里补上。

    `chapter_pov`（可选）：本章章纲标注的视角人物。多视角项目里它决定
    「这一章用谁的视角」，比「全文多视角」更具体，优先级最高。
    """
    text = str(premise or "")
    first = "第一人称" in text
    third = "第三人称" in text
    multi = _is_multi_pov_text(text)
    second = "第二人称" in text
    # 本章指定了视角人物：这是最具体的约束，直接给出，不再让模型自己挑。
    if chapter_pov:
        name = str(chapter_pov).strip()
        return (
            f"【本章视角：{name}（硬约束）】\n"
            f"- 本章**只用「{name}」的视角**叙述：他/她看不到、听不到、"
            "不知道的事，本章不能写；\n"
            f"- 其他人物只能通过「{name}」的观察、对话与推测出现，"
            "不能直接进入他们的内心；\n"
            "- 不要写成全知旁白，也不要在本章中途切到别人的视角；\n"
            f"- 章末可以留一个「{name}」尚未理解的细节，但不要替读者解释。"
        )
    # 互斥优先级：第二人称 > 多视角 > 第一人称 > 第三人称。
    # 多视角优先于单人称：用户同时写「多视角」和「第三人称」时，
    # 他要的是「每个视角内部用第三人称」，不是退回单主角。
    if second:
        return (
            "【叙述人称：第二人称（硬约束）】\n"
            "- 全文用「你」称呼主角：主角的所见、所想、所做都写成「你……」，"
            "读者被直接放进主角的位置；\n"
            "- 其他人物用姓名或称谓指代，不要也用「你」；\n"
            "- 不要中途切回「他/我」来讲主角，也不要写成「你（主角）」这种混合视角。"
        )
    if multi:
        return (
            "【叙述人称：多视角（硬约束）】\n"
            "- 全文在**多个视角人物**之间切换，每个视角内部用第三人称（姓名指代）；\n"
            "- 每次切换视角必须**另起一段**，并在段首用姓名或动作明确「现在是谁在看」，"
            "不要让读者猜；\n"
            "- 同一场景内不要来回跳视角；一个视角至少写完整一个动作单元再切；\n"
            "- 每个视角人物都要有自己的目标与信息盲区，不能只是「换个镜头看主角」；\n"
            "- 不要写成全知旁白：任何视角里都不能出现该视角人物不可能知道的信息。"
        )
    if first and not third:
        return (
            "【叙述人称：第一人称（硬约束）】\n"
            "- 全文只能用「我」的视角叙述：主角的所见、所想、所做都写成「我……」，"
            "不得改用「他/她」来讲主角；\n"
            "- 其他人物用姓名或称谓指代；别人在引语里怎么称呼不受限；\n"
            "- 不要中途切换视角，也不要写成「他（主角）……」这种混合视角。"
        )
    if third and not first:
        return (
            "【叙述人称：第三人称（硬约束）】\n"
            "- 全文用第三人称叙述，主角统一用姓名指代，不要用「我」来讲主角的经历；\n"
            "- 「我」只允许出现在人物引语与第一人称的内心独白里；\n"
            "- 不要中途切换视角，也不要写全知旁白替人物下结论。"
        )
    return ""


#: 向导「主角」这一步的占位答案：用户把命名权交给模型，而不是给了一个名字。
_PROTAGONIST_PLACEHOLDER = re.compile(
    r"主角\s*[：:]\s*(?:按自己的设定来|按你的设定|由你设定|自拟|你来定)"
)


def protagonist_directive(premise: str | None) -> str:
    """「主角：按自己的设定来」时，强制模型给主角起具体名字。

    真机实测（项目 25）：这个占位答案原样进了 prompt，模型直接把「主角」
    当人名写进正文（「主角把搪瓷杯从橱柜最里头摸出来」）。授权语必须翻译成
    「自拟姓名」，并明确禁止用标签指代人物。
    """
    if not _PROTAGONIST_PLACEHOLDER.search(str(premise or "")):
        return ""
    return (
        "【人物命名（硬约束）】\n"
        "- 主角要有具体的人名（姓名或固定称呼），第一次出场就交代清楚，之后统一使用；\n"
        "- 全文不得用「主角」「主人公」「人物」这类标签指代任何角色，"
        "也不要只写身份（「那个男人」「父亲」）通篇不落名字；\n"
        "- 「按自己的设定来」是给作者的授权语，不要把它或「主角」写进正文。"
    )


def _opening_premise(premise: str) -> str:
    """首段只留高概念：截到第一个「讲结局 / 抖底牌」的句子之前。"""
    sentences = [s for s in re.split(r"(?<=[。！？!?])", premise) if s.strip()]
    kept: list[str] = []
    for sentence in sentences:
        if any(word in sentence for word in _OPENING_PREMISE_STOPWORDS):
            break
        kept.append(sentence)
    return "".join(kept).strip() or sentences[0].strip()


def _as_text_list(value) -> list[str]:
    """把 voice 里的字符串/数组统一成非空文本列表。"""
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(x).strip() for x in value if str(x).strip()]
    return []


def _voice_clauses(voice) -> list[str]:
    """把 characters[].voice 压成角色行里的几个短句。"""
    if not isinstance(voice, dict):
        return []
    bits: list[str] = []
    self_ref = str(voice.get("self_ref") or "").strip()
    if self_ref:
        bits.append("自称：" + self_ref)
    address = voice.get("address")
    if isinstance(address, dict):
        pairs = [
            f"{k}→{v}" for k, v in address.items()
            if str(k).strip() and str(v).strip()
        ][:4]
        if pairs:
            bits.append("称呼：" + "、".join(pairs))
    tics = _as_text_list(voice.get("tics"))[:3]
    if tics:
        bits.append("口头禅：" + "、".join(f"“{x}”" for x in tics))
    for key, label in (("sentence", "句长/节奏"), ("under_pressure", "急时")):
        value = str(voice.get(key) or "").strip()
        if value:
            bits.append(f"{label}：{value}")
    taboo = _as_text_list(voice.get("taboo"))[:3]
    if taboo:
        bits.append("禁说：" + "、".join(taboo))
    return bits


def _card_gender(card: dict) -> str:
    """角色卡性别（交给 kg.bible 的读侧口径，避免两套归一表漂移）。"""
    from app.kg.bible import character_gender

    return character_gender(card)


def _card_pronoun(card: dict) -> str:
    from app.kg.bible import character_pronoun

    return character_pronoun(card)


def _card_first_chapter(card: dict) -> int | None:
    from app.kg.bible import character_first_chapter

    return character_first_chapter(card)


def _card_aliases(card: dict) -> list[str]:
    """角色别名列表；只接受字符串或字符串列表。"""
    raw = card.get("aliases") or card.get("alias") or []
    if isinstance(raw, str):
        return [raw.strip()] if raw.strip() else []
    if isinstance(raw, (list, tuple, set)):
        return [str(item).strip() for item in raw if str(item).strip()]
    return []


def _card_alias_first_chapter(card: dict) -> int | None:
    """别名从哪一章开始可用；没有这个字段就只在 `first_chapter` 启用。"""
    try:
        return int(card.get("alias_first_chapter"))
    except (TypeError, ValueError):
        return None


def character_display_name(card: dict, chapter: int | None = None) -> str:
    """角色在本章提示词里的显示名。

    别名窗口内（`alias_first_chapter <= chapter < first_chapter`）返回别名，
    避免正文在名字揭晓前就使用本名；其余情况返回本名。
    """
    name = str(card.get("name") or "").strip()
    if chapter is None or not name:
        return name
    first = _card_first_chapter(card)
    alias_first = _card_alias_first_chapter(card)
    if first is not None and alias_first is not None and alias_first <= chapter < first:
        aliases = _card_aliases(card)
        if aliases:
            return aliases[0]
    return name


def _character_available(
    card: dict,
    *,
    chapter: int | None,
    chapter_context: str | None,
    appeared_names: set[str] | None,
) -> bool:
    """判定「本章是否允许该角色出场」（修复项 4 的可执行口径）。

    优先级（前者覆盖后者）：
    1. 角色卡写了 first_chapter / 首次出场章节 → 章号 <= 当前章才可用；
       若写了 `alias_first_chapter`，别名窗口内且上下文提到别名，也允许；
    2. 第一章开篇 → 允许（没有前文可依据，不能把开篇角色全滤掉）；
    3. 当前章大纲 / 当前剧情点明确提到名字 → 允许（本章就要写他）；
    4. 名字已在前序已定稿章节出现 → 允许（连续性）；
    5. 其余 → 本章不启用。

    这样 system 层的「在册角色」与节点层的「不要引入未提及角色」不再打架：
    system 只列**本章可用**角色，未列出的角色本章本来就不该出场。
    """
    first = _card_first_chapter(card)
    if first is not None:
        if chapter is None or first <= chapter:
            return True
        alias_first = _card_alias_first_chapter(card)
        if alias_first is not None and alias_first <= chapter:
            aliases = _card_aliases(card)
            if chapter_context and any(alias in chapter_context for alias in aliases):
                return True
            if appeared_names and any(alias in appeared_names for alias in aliases):
                return True
        return False
    if chapter is None:
        return True
    if chapter <= 1:
        return True
    name = str(card.get("name") or "").strip()
    if not name:
        return False
    if chapter_context and name in chapter_context:
        return True
    if appeared_names and name in appeared_names:
        return True
    return False


def filter_available_characters(
    chars: list,
    *,
    chapter: int | None,
    chapter_context: str | None,
    appeared_names: set[str] | None,
) -> tuple[list[dict], int]:
    """按 `_character_available` 过滤角色卡，返回 `(本章可用角色, 被挡下的人数)`。

    system 角色表与 user 尾部 constraints 名单都必须调用本函数——否则会出现
    「system 说未列出的不要出场，尾部锁定名单又把全量名字列了一遍」的自相矛盾。
    """
    if chapter is None:
        return [c for c in chars if isinstance(c, dict) and c.get("name")], 0
    eligible: list[dict] = []
    withheld = 0
    for card in chars:
        if not isinstance(card, dict) or not card.get("name"):
            continue
        if _character_available(
            card,
            chapter=chapter,
            chapter_context=chapter_context,
            appeared_names=appeared_names,
        ):
            eligible.append(card)
        else:
            withheld += 1
    return eligible, withheld


def chapter_outline_entry(outline, chapter: int | None) -> str | None:
    """取「本章」在大纲里的那一条（1-based）；取不到返回 None。

    与章节规划共用归一规则，兼容列表、JSON 字符串及换行分隔字符串。
    时间线模式下用它把本章大纲补回 prompt——节点块不能替代本章大纲。
    """
    if not outline or not chapter:
        return None
    from app.generation.chapter_outline import normalize_outline

    entries = normalize_outline(outline)
    if not (1 <= chapter <= len(entries)):
        return None
    entry = entries[chapter - 1]
    return entry or None


def _char_line(card: dict, *, opening: bool = False, chapter: int | None = None) -> str:
    """一个角色一行。只渲染 bible 键契约里**登记为支持**的字段（B2）。

    字段顺序固定：role → gender → motivation → background → voice → sample_lines。
    性别渲染成「性别：女（用「她」指代）」——只写「性别：女」模型仍可能用「他」，
    代词是正文层可直接执行的信号。没写性别时输出与旧版逐字节相同。

    `opening=True` 时遮蔽会提前揭底的角色卡：`role` 写成「幕后人物」、
    `motivation` 写「推动 X 计划」的，首段降级为「相关人物 / 不展开」，
    只保留姓名——否则开篇第一句就把全书底牌交给模型。
    """
    role = str(card.get("role") or "角色")
    motivation = card.get("motivation")
    background = (
        card.get("background") or card.get("身世")
        or card.get("来历") or card.get("背景")
    )
    if opening:
        if _is_opening_spoiler(role):
            role = "相关人物"
        if motivation and _is_opening_spoiler(motivation):
            motivation = _OPENING_SPOILER_MASK
        if background and _is_opening_spoiler(background):
            background = _OPENING_SPOILER_MASK
    bits = [role]
    gender = _card_gender(card)
    if gender:
        pronoun = _card_pronoun(card)
        bits.append(f"性别：{gender}" + (f"（用「{pronoun}」指代）" if pronoun else ""))
    # 视角人物标记：多视角项目里，模型需要知道「谁可以当本章的眼睛」。
    # 没有这个键时输出与旧版逐字节相同。
    try:
        from app.generation.pov import character_is_pov

        if character_is_pov(card):
            bits.append("视角人物（可作为本章叙述视角）")
    except Exception:  # noqa: BLE001 —— 标记失败不影响角色行
        pass
    if motivation:
        bits.append("动机：" + str(motivation))
    if background:
        bits.append("背景：" + str(background))
    bits.extend(_voice_clauses(card.get("voice")))
    samples = _as_text_list(card.get("sample_lines"))[:3]
    if samples:
        bits.append("台词参考：" + " / ".join(f"“{x}”" for x in samples))
    display = character_display_name(card, chapter)
    canonical = str(card.get("name") or "").strip()
    if display and canonical and display != canonical:
        bits.append(f"本章只用「{display}」称呼，不要另起名字或提前改名")
    # 角色卡（身份/能力/声纹/关系 分组结构）是 persona 之外的结构化补充。
    # 老数据没有 card 或 card 是 persona 形状时 render_card 返回空串，
    # 输出与旧版逐字节相同；有卡时才追加一条压缩的人话。
    grouped = card.get("card") if isinstance(card.get("card"), dict) else card
    if isinstance(grouped, dict):
        from app.generation.character_card import render_card

        # 性别已在上面的「性别：女（用她指代）」里写过，卡里不再重复一遍。
        detail = render_card(grouped, skip_fields=("性别",) if gender else ())
        if detail:
            bits.append(detail)
    return f"  · {display or canonical}（{'；'.join(bits)}）"


#: 作品形态。serial=连载（默认，逐节续写、留钩子、不收束）；
#: short=短篇（跳过大纲/章节/时间线，按总字数直接写完一篇）。
WORK_TYPE_SERIAL = "serial"
WORK_TYPE_SHORT = "short"


def _ai_flavor_self_check_block() -> str:
    """AI 腔三类硬信号（腔调 / 写法 / 排序）的自查块。

    文案与 `app.generation.ai_flavor_catalog` **同源**：规则库增删一条，
    提示词与重写判据同时变化，不会出现「提示词在禁、检测却不认」的漂移。
    任何异常都退回空串——提示词增强不能挡住生成主链。
    """
    try:
        from app.generation.ai_flavor_catalog import prompt_block

        return prompt_block()
    except Exception:  # noqa: BLE001 —— 增强失败退回原行为
        return ""


def _legacy_style_rules_block(ellipsis_rule: str, exclaim_rule: str) -> str:
    """无参考书时的通用“真人小说感”规则块（保持旧行为逐字不变）。"""
    return (
        "【文风要求：真人小说感，忌 AI 腔】\n"
        "- 禁止金句化台词：人物不许说出格言式总结或口号（如「不被遗忘本身就是最贵的代价」）；"
        "台词要像真人说话，可有停顿、改口、答非所问、言外之意。\n"
        "- 对白是「说出来的话」，不是写出来的句子：允许并需要语气词（啊/嘛/呢/吧/呗/呀）、"
        "半截句、重复、改口、停顿、抢话；不要求主谓宾完整，一人一次也别写成整段长句。"
        "但该说清的事要说清——一场对话里总得有一两句完整的话，不能全篇都是三五个字。\n"
        "- 台词禁止书面腔：人物嘴里不出现「然而/因此/从而/此外/综上所述/毋庸置疑/"
        "显而易见/如你所知/我不得不说」这类书面连接词；要交代的信息拆成两三个来回。\n"
        "- 现代题材里的「非现实机构」按现代职场写：天界/冥府/异界里的岗位用科员、工牌、"
        "考勤、请假、审批这类词，不要写成衙门腔（本官、下官、科正、核讫、禀报、大人）；"
        "叙述与台词都不许掉进古装官场语感。\n"
        "- 句式不要流水账：不要反复用「某人把某物怎么样」开路（同一个名字一段里出现两三次"
        "尤其像 AI）；一段之内换着用动作、物件、对白开头，主角名字不要几乎每段都打头。\n"
        "- 旧物磨损细节（磨得发亮／起了毛边／掉漆／发白）全文最多三处：不必每个道具都配"
        "一次「用旧了」的说明；不是每样东西都要承载意义，允许无关紧要的细节只出现一次。\n"
        "- 道具不要件件带来历：一篇最多两处「这东西是谁给的／哪年刻的／出事前留下的」"
        "式插叙；其余物件只出现、不解释往事，也不要在结尾把前面的道具一一回收呼应。"
        "读者不需要知道每样东西的来历。\n"
        "- 禁止段尾升华：不要在段落结尾**下判断、做总结**（「这才是真正的代价」「说到底」）。段落收在**具体的物件、动作或感官**上是可以的，那是抒情，不是升华。\n"
        "- 禁止情绪直陈：不用「眼神里露出悲凉」「瞳孔骤缩」这类贴标签式的情绪描写，"
        "改用动作、姿态、语气、沉默来承载情绪。\n"
        "- 对话不承担设定讲解：人物不互相解释世界观或概念，读者靠情节自行理解。\n"
        "- 具体优于形容：少堆形容词，多写可感知的具体物件、动作、气味声响。\n"
        "- 允许留白：信息不必解释完，场景不必交代清，段落可以以一个动作或物件收住。\n"
        f"{ellipsis_rule}{exclaim_rule}"
        "- 避免堆叠四字格：连续使用四字成语/对仗句会显得机械、像 AI 生成的「金句段」；\n"
        "人物对话和叙事以自然口语/长短句为主，四字格用一处即止。\n"
        "- 贴近真实节奏：长短句交错，不要每段都同样长度、不要句句工整。\n\n"
        # 2026-12：把「腔调/写法/排序」三类 AI 腔硬信号做成与规则库同源的
        # 自查块（来源见 app/generation/ai_flavor_catalog.py）。提示词是预防，
        # 重写轮用同一份规则库做补救，两处不会漂移。
        f"{_ai_flavor_self_check_block()}\n"
        # 与蒸馏语料的冲突裁决：参考书自己也可能有书面腔、官腔、金句段。
        # 不写这一块时，模型会拿「贴近参考档案」当依据复制它的句式毛病，
        # 而档案里的数字又确实要求贴近——两句话互相拉扯，模型随机选一边。
        "【与参考语料规则冲突时（优先级）】\n"
        "- 上面的「去 AI 腔 / 口语化 / 反流水账 / 道具不件件带来历」是**硬约束**；"
        "【文风档案】【叙事档案】【风格】是从参考语料提炼的**倾向参考**。\n"
        "- 省略号/感叹号是例外：参考书自己常用的标点按【文风档案】的密度数字使用，"
        "不按「节制」压掉。\n"
        "- 借参考语料的：语汇与称呼、叙述视角、场景推进节奏、人物说话长短的大致分布。\n"
        "- 不借的：书面连接词、公文/官场腔、四字堆叠、每段收束拔高、句句成章的句式。\n"
        "- 数字区间（句长、对白占比、段长）照常贴近，但**不能靠堆砌长句或书面句式去凑**；"
        "先像人说话，再谈分布，冲突时以「像人说话」为准。\n\n"
    )


def _reference_first_style_rules(ellipsis_rule: str, exclaim_rule: str) -> str:
    """有参考书档案时：参考书是风格主约束，通用去 AI 腔规则降为兜底。"""
    return (
        "【参考书优先（文风裁决）】\n"
        "- 本次有参考书文风档案：句长、对白占比、标点密度（感叹号/问号/省略号）、"
        "用词粒度、叙述节奏、人物说话方式，以【文风档案】【叙事档案】【风格】和参考片段为主。\n"
        "- 通用“去 AI 腔 / 口语化 / 反流水账 / 短应答≤4 字≤1/3 / 无意义语气词不成段 / "
        "少感叹号 / 少四字格 / 禁段尾升华 / 禁情绪直陈 / 少道具来历”等规则，"
        "只在参考书没有相应习惯时作兜底；与参考书档案冲突时，**以参考书为准**。\n"
        "- 不要用固定“克制 / 留白 / 不点题 / 少感叹号”偏好把参考书的特征磨平；"
        "参考书爱用长句/短句、感叹号/省略号、四字格、议论或留白，就按它的习惯写。\n"
        "- 不要照抄参考书的情节、句子或专有名词；事实、人物、时间线保持一致。\n"
        "- 只输出正文，不要标题、不要“本章完”、不要解释。\n"
        f"{ellipsis_rule}{exclaim_rule}"
    )


def _style_rules_block(style_profile: dict | None, ellipsis_rule: str, exclaim_rule: str) -> str:
    if style_profile:
        return _reference_first_style_rules(ellipsis_rule, exclaim_rule)
    return _legacy_style_rules_block(ellipsis_rule, exclaim_rule)


def build_system_prompt(
    project_title: str,
    reminders: dict,
    style_dims: dict | None = None,
    plot_bible: dict | None = None,
    style_profile: dict | None = None,
    style_narrative: dict | None = None,
    *,
    style_suffix: str | None = None,
    constraint_note: str | None = None,
    era_constraint: str | None = None,
    power_constraint: str | None = None,
    tone_block: str | None = None,
    world_items_block: str = "",
    style_source_ids: set[int] | list[int] | None = None,
    is_opening: bool = False,
    narrative_mode: str = "original",
    narrative_timeline: dict | None = None,
    catalog_skeleton: str | None = None,
    max_chars: int | None = None,
    chapter: int | None = None,
    chapter_context: str | None = None,
    appeared_names: set[str] | None = None,
    character_template_block: str = "",
    narrative_entity_names: set[str] | None = None,
    author_habit_block: str = "",
    method_pack_block: str = "",
    lens_block: str = "",
    prose_contract_block: str = "",
    guardrails_block: str = "",
    work_type: str = WORK_TYPE_SERIAL,
    short_part: tuple[int, int] | None = None,
    is_final: bool = False,
    narrative_used_rules: list[dict] | None = None,
    has_chapter_plan: bool = False,
) -> str:
    """静态系统提示——整轮生成保持不变，置于最前，保证提示词缓存命中率。

    角色与伏笔 = plot_bible（用户构思）+ reminders（生成后图谱抽取）**合并**，
    不再二选一——见下方「合并而非遮蔽」注释。合并口径见 merged_constraint_items。

    `style_profile` 由 `app.style.pipeline.project_profile` 产出（按指纹缓存），
    渲染成静态块；自由生成（未选参考语料）时为 None，该块整段不出现。
    `style_narrative` 由 `app.style.narrative.project_narrative` 产出（按指纹缓存），
    是 LLM 提炼的 L2/L3 叙事规则，同样为 None 时不出现。

    `style_suffix` / `constraint_note` 是提示词运行时覆写（见
    `app.agents.prompt_overrides.resolve_prompt_block`），由 engine 侧读库后
    传入——本函数保持纯函数、不接 db。为空（未设置覆写）时输出与旧版**逐字节
    相同**；非空时分别拼在【风格】区之后与【续写纪律】之后，块标题标明来源
    是「作者助理微调」，防止模型误以为是参考作者的规则。

    `era_constraint` / `power_constraint` 由 engine 从项目设定算好后传入
    （时代越界约束 / 量级与体系约束）。两者都为空时输出与旧版**逐字节相同**。

    `tone_block`（2026-12-07）：情感基调硬约束（搞怪 / 温情），由 engine 用
    `tone_directive(project.premise)` 算好后传入。**必须走 system 而不是 user**：
    时间线模式（传了 node_prompt）会整块剔除 premise，基调若挂在 user 的
    premise 分支上就永远不生效——项目 50 正是这样丢掉了「搞怪」底色。
    为空时输出与旧版**逐字节相同**。

    `is_opening`（首段）：角色卡遮蔽提前揭底的底牌，「叙事档案」降权压缩趋势。
    非首段时逐字节回到旧行为。

    `chapter` / `chapter_context` / `appeared_names`（修复项 4）：按章过滤角色表。
    传了 `chapter` 时，system 只列**本章可用角色**（first_chapter <= 当前章、
    本章大纲/剧情点提到、或前序正文已出现），未列出的在册角色本章不启用；
    这三个参数都为 None 时输出与旧版逐字节相同。
    """
    # —— 合并而非遮蔽 ——
    # 旧实现「有 plot_bible 就只取 bible」会让生成后抽取的事实（KG reminders）被静默丢弃：
    # 用户构思完圣经后，后续段落里新出现的角色 / 新埋的伏笔永远进不了约束，等于构思完就失忆。
    # 现改为：bible（用户构思，权威在前）+ reminders（生成后抽取，补充新增）合并去重。
    chars, fores = merged_constraint_items(reminders, plot_bible)
    is_short = work_type == WORK_TYPE_SHORT
    verb = "写作" if is_short else "续写"

    roster_header = (
        f"【角色人设约束】{verb}时必须保持以下角色一致，不得凭空新增主要人物，"
        "不得扭曲已确立的关系：\n"
    )
    withheld_note = ""
    if chapter is None:
        char_lines = (
            "\n".join(
                _char_line(c, opening=is_opening)
                for c in chars
                if isinstance(c, dict) and c.get("name")
            )
            or "  · 暂无锁定角色（自由发挥，但保持已写人物一致）"
        )
    else:
        # 本章可用角色：把「不要引入未提及角色」的上游判据前移到 system，
        # 这样 system 不再要求模型对全量在册角色负责，节点层也就没有冲突。
        eligible, withheld = filter_available_characters(
            chars,
            chapter=chapter,
            chapter_context=chapter_context,
            appeared_names=appeared_names,
        )
        char_lines = (
            "\n".join(_char_line(c, opening=is_opening, chapter=chapter) for c in eligible)
            or "  · 本章暂无确定出场角色（按本章大纲推进，不要从在册名单外抓人）"
        )
        roster_header = (
            "【角色人设约束（本章可用角色）】续写时必须保持以下角色一致，"
            "不得凭空新增主要人物，不得扭曲已确立的关系；"
            "**未列出的在册角色本章不要出场**——本章需要的新角色必须由本章大纲或"
            "当前剧情点明确写出，不能以「他也在册」为理由提前带入：\n"
        )
        if withheld:
            withheld_note = (
                f"\n  · 另有 {withheld} 名在册角色尚未到可出场章节，本章不要启用；"
                "他们会在后续章节按大纲出场。"
            )
    if withheld_note:
        char_lines = char_lines + withheld_note

    if is_short:
        # 短篇：不设主线暗线，只保留能在本篇内自然带出 / 回收的小节级暗示。
        short_fores = [f for f in fores if "全书主线暗线" not in str(f)][:2]
        hole_lines = "\n".join(f"  · {f}" for f in short_fores) or "  · 暂无伏笔"
        foreshadow_section = (
            "【伏笔（短篇只保留小节级暗示）】\n"
            "  · 短篇不设贯穿全书的主线暗线，也不要为续作留悬念；\n"
            "  · 如需埋设，只允许小节级暗示，并且要在本篇内自然带出或回收；\n"
            "  · 不要为了让故事「有钩子」而给普通对话、反问或情绪停顿套上悬念；"
            "没有合适的落点就不埋：\n"
            f"{hole_lines}\n\n"
        )
    elif has_chapter_plan:
        foreshadow_section = (
            "【伏笔纪律】用户提示有章节计划时按该计划执行。计划之外只承接已写正文，"
            "勿擅自揭底。计划要求兑现时，用人物行动和可见后果落地。\n\n"
        )
    else:
        if is_opening:
            # 首段不列伏笔清单：三条伏笔就是全书后手，首段给全等于把底牌摊开。
            hole_lines = "  · （首段不列伏笔清单；伏笔从第 2 节起注入，本节不要自行揭底）"
        else:
            hole_lines = (
                "\n".join(f"  · {f}" for f in fores if f)
                or "  · 暂无伏笔"
            )
        foreshadow_section = (
            "【未填伏笔（按级别执行）】以下是作者登记的伏笔，不是每一轮都要用：\n"
            "  · 全书主线暗线只许侧面暗示，禁止解释、推进或提前揭晓；\n"
            "  · 卷级伏笔近期只呼应，不得回收；\n"
            "  · 小节级伏笔本轮最多推进或回收一条；\n"
            "  · 不要为了让章节「有钩子」而给普通对话、反问或情绪停顿套上悬念；"
            "本轮没有合适的落点就不埋新钩子：\n"
            f"{hole_lines}\n\n"
        )

    gate_block = (
        _gate_block()
        if style_narrative and narrative_mode == "original"
        else ""
    )

    if is_short:
        short_language_rule = (
            "全文用**简体中文**，不得出现繁体字（如「請/說/這/時」一律写成「请/说/这/时」）；"
            "不得出现英文单词、拼音或外语台词（人物名/专有名词除外）；"
            "同一句台词不要原样重复——**同一段录音或关键台词最多完整呈现两次**，"
            "之后用转述、省略或人物反应代替；人物口头禅/习惯用语全文不超过 2 次；"
            "保留有意义的短应答，换人换段，不要把一句台词拆成多行；"
            "对白要像真人口语，不要书面腔。"
        )
        if is_final:
            discipline = (
                "【写作纪律】只输出正文；这一篇要写完：起承转合完整，"
                "写到哪里就在哪里自然收束，**允许并鼓励给出结局**；"
                "不要留钩子，不要写「未完待续」「欲知后事」之类的续作暗示；"
                "也不要写【本节完】或任何节末标记。"
                f"{short_language_rule}"
            )
        else:
            part_label = ""
            if short_part:
                idx, total = short_part
                part_label = f"（第 {idx}/{total} 部分）"
            discipline = (
                f"【写作纪律】只输出正文；这是一篇完整短篇的其中一部分{part_label}，"
                "按顺序承接前文推进，不要重复已写过的内容，"
                "也不要提前收束整篇或给出结局；不要写【本节完】或任何节末标记。"
                f"{short_language_rule}"
            )
        opening = "你是一位短篇小说写作助手"
        skeleton_block = ""
    else:
        discipline = (
            "【续写纪律】只输出正文；保持与上一段的连贯；不要重复已写过的内容；"
            "每一轮都是「连载的一节」，不是一篇独立完整的短篇小说——"
            "**钩子要克制**：不是每节都要留钩子，只有写到本章收尾、或距上一次钩子已隔"
            "三四节时，才留一个**具体**的钩子（新出现且未解释的物件 / 人 / 信息 / 威胁）；"
            "普通对话、反问、情绪停顿都不算钩子，不要为了悬念硬造；"
            "不得在本次续写里收束主线、给出结局，也不要写「从此……／自此……」式的收尾；"
            "每轮**不少于**本节要求的字数：未写够不要写【本节完】，"
            "也不要用总结句、判断句或「从此……」式句子提前结束（写意象、动作、物件收尾不受此限）。"
        )
        opening = "你是一位长篇小说续写助手"
        skeleton_block = (
            _catalog_skeleton_block(catalog_skeleton)
            if narrative_mode == "original" else ""
        )

    # 省略号/感叹号：默认「节制」，但参考书自己用得多时必须以档案数字为准，
    # 否则提示词会把「贴近参考文风」和「去 AI 腔」写成互相打架的两条。
    _ell = _archive_feature(style_profile, "省略号密度")
    _exc = _archive_feature(style_profile, "感叹号密度")
    _ell_v = float(_ell.get("mean") or _ell.get("p50") or 0) if _ell else 0.0
    _exc_v = float(_exc.get("mean") or _exc.get("p50") or 0) if _exc else 0.0
    # 语感合同优先：通用分支在参考书省略号密度 <2 时会要求「用破折号承担停顿」，
    # 与合同里的省略号目标直接打架（云边 1.87/千被卡在门外，生成反而用了更多
    # 破折号）。有合同时按合同数字走，没有再退回旧的档案阈值。
    _contract_ell = None
    if prose_contract_block:
        try:
            from app.style.prose_contract import extract_targets

            _contract_ell = extract_targets(style_narrative).get("ellipsis_per_k")
        except Exception:  # noqa: BLE001 —— 合同解析失败退回旧行为
            _contract_ell = None
    if _contract_ell:
        ellipsis_rule = (
            f"- 省略号按参考书节奏：人物迟疑、话没说完、语气拖长时用「……」，"
            f"全篇目标约 {_contract_ell:.1f} 个/千字（参考书实测）；"
            "不要为了「干净」一句不用，也不要连续堆叠。\n"
        )
    elif _ell_v >= 2:
        ellipsis_rule = (
            "- 省略号按参考书节奏：人物迟疑、话没说完、语气拖长时**可以**用「……」，"
            f"全篇目标约 {_ell_v:.1f} 个/千字（参考书均值）。"
            "不要为了「干净」一句不用，也不要连续堆叠。\n"
        )
    else:
        ellipsis_rule = (
            "- 省略号节制：避免在叙事中习惯性地用「……」「...」拖腔；\n"
            "用「，」「。」「——」承担语气停顿，不要让省略号成为情感拐杖。\n"
        )
    if _exc_v >= 1:
        exclaim_rule = (
            f"- 感叹号按参考书密度：约 {_exc_v:.1f} 个/千字；"
            "人物情绪爆发、喊话、急切的台词该用感叹号就用，不要一律改成句号。\n"
        )
    else:
        exclaim_rule = ""

    return (
        f"{opening}。当前创作项目：《{project_title}》。\n\n"
        f"{roster_header}"
        f"{char_lines}\n\n"
        f"{character_template_block}"
        f"{foreshadow_section}"
        f"{_inline_block(era_constraint)}"
        f"{_inline_block(power_constraint)}"
        # 参考书优先时，题材预设的基调/笑点法（如“笑点长在叙述里，不靠对白”）
        # 不再作为硬约束压过参考书；无参考书时保持旧行为。
        f"{_inline_block(None if style_profile else tone_block)}"
        f"{_inline_block(world_items_block)}"
        f"【风格】{_style_block(style_dims)}\n"
        "（以上维度是倾向参考，不要直接翻译成类型套路或标签化文风。）\n"
        f"{_profile_block(style_profile, compact=bool(prose_contract_block))}\n"
        f"{_inline_block(guardrails_block)}"
        f"{_narrative_block(style_narrative, style_source_ids, opening=is_opening, mode=narrative_mode, timeline=narrative_timeline, entity_names=narrative_entity_names, used_rules=narrative_used_rules)}"
        f"{_inline_block(prose_contract_block)}"
        f"{_inline_block(lens_block)}"
        f"{_author_habit_section(author_habit_block)}"
        f"{_dungeon_block(plot_bible, chapter)}"
        f"{_method_pack_block('' if style_profile else method_pack_block)}"
        f"{_character_profile_block(style_narrative, profile=narrative_mode, character_names=sorted(appeared_names) if appeared_names else None)}"
        f"{_override_section(_OVERRIDE_STYLE_HEADER, style_suffix)}"
        f"{_style_rules_block(style_profile, ellipsis_rule, exclaim_rule)}"
        f"{_short_length_block(max_chars) if is_short else _length_block(max_chars)}"
        f"{gate_block}"
        f"{skeleton_block}"
        f"{discipline}"
        f"{_override_section(_OVERRIDE_CONSTRAINT_HEADER, constraint_note)}"
    )


def _required_cast_block(chapter_outline: str | None, plot_bible: dict | None) -> str:
    """本章大纲点名、必须真正出场并开口的角色（v21）。

    真机回归（2026-11-22）：第 1 章大纲里有苏见月，正文却 0 次提及——
    模型把「可用角色」当成「可选角色」。这里只按**本章大纲**点名，不把整本
    角色表都塞进来（那会让所有人都来抢戏）。
    """
    if not chapter_outline or not isinstance(plot_bible, dict):
        return ""
    names = [
        str(c.get("name") or "").strip()
        for c in (plot_bible.get("characters") or [])
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    ]
    hits = [n for n in names if n in str(chapter_outline)]
    if not hits:
        return ""
    return (
        "【本章必须出场并开口的角色】\n"
        f"- {'、'.join(hits)}：本章大纲点名了他们，必须真正出场，每人至少 2 条台词，"
        "并体现各自的声纹（自称/句长/句末/口头禅/说话目的）；不能只在叙述里被提到。\n"
        "- 未被点名的在册角色本章不要抢戏；需要新角色时先由大纲/剧情点明确写出。"
    )


def _dialogue_craft_block(style_profile: dict | None, dialogue_scope: str) -> list[str]:
    """对白工艺块：无参考书时保持旧硬要求；有参考书时按书声纹/句长/语气词走。"""
    if not style_profile:
        return [
            "【对白工艺（硬要求，写完按条自查）】",
            "- 引导方式：说话人明确时直接说，动作只写真正改变谈话局势的部分。",
            f"- 声纹落地：{dialogue_scope}的人物有想从对方那里得到的东西，也有不肯说的事。"
            "先想清谁知道什么、谁在试探谁，再落笔。两人都知道的往事别复述给对方听。"
            "把选择和代价写给读者看，别让人物朗读动机或替作者总结。",
            "- 去人机感/去规矩体：不写格言、口号、对仗道理或主题代言式台词"
            "（如“规矩不能坏”“先把规矩立住，路才能越走越宽”“吃了不烧心”式金句）；"
            "不要用网络热梗/流行语制造生活感。人物表态、劝人、辩解时改成具体动作、推诿、"
            "反问、答非所问、改口或半截话，把判断留给读者；每个角色保留自己的句长、称呼与回避方式。",
            "- 真人的毛边：在人物犹豫、回避或争抢时自然停顿、抢话或改口，不刻意填口头禅。",
            "- 长短：短应答（≤4 字）不得超过全部对白的三分之一。需要交代信息时，"
            "每场对话至少有一到两处把话说完整。无意义的语气词不要单独成段，换人换段。",
            "",
        ]
    return [
        "【对白与声纹（按参考书）】",
        "- 引导方式：说话人明确时直接说，动作只写真正改变谈话局势的部分。",
        f"- 声纹落地：{dialogue_scope}的人物有想从对方那里得到的东西，也有不肯说的事。"
        "先想清谁知道什么、谁在试探谁，再落笔。两人都知道的往事别复述给对方听。"
        "把选择和代价写给读者看，别让人物朗读动机或替作者总结。",
        "- 长短/语气词：对白句长、短应答占比、语气词密度、感叹/问句比例，"
        "按【文风档案】的区间和参考片段走；不要用固定“短应答≤4 字≤1/3”"
        "“无意义语气词不成段”去压掉参考书习惯。",
        "- 参考书如果爱用格言、议论、四字格、长句、短句、感叹号，按它的习惯；"
        "不要用通用“去人机感/去规矩体/禁金句”把它磨平。",
        "- 每个角色保留自己的句长、称呼、语气词和回避方式；不要把对白写成轮流问答或设定讲解。",
        "",
    ]


def build_user_prompt(
    prior_summaries: list[str],
    rag_context: list[str],
    outline: Any,
    max_chars: int,
    plot_bible: dict | None = None,
    premise: str | None = None,
    prior_blocks: list[str] | None = None,
    style_exemplars: list[dict] | None = None,
    rag_has_forbidden: bool = False,
    *,
    directive_suffix: str | None = None,
    instruction_suffix: str | None = None,
    continuation_instruction: str | None = None,
    node_prompt: str | None = None,
    kg_slice: str | None = None,
    dynamic_rule_block: str | None = None,
    item_holding_block: str | None = None,
    continuity_block: str | None = None,
    book_digest_block: str | None = None,
    rewrite_before_chars: int | None = None,
    chapter_outline: str | None = None,
    min_chars: int | None = None,
    advance_block: str | None = None,
    texture_block: str = "",
    authorial_contract_block: str = "",
    story_cards_block: str | None = None,
    author_preferences: str = "",
    chapter_plan: str = "",
    foreshadow_block: str | None = None,
    replay_guard_block: str | None = None,
    chapter_opening_block: str | None = None,
    work_type: str = WORK_TYPE_SERIAL,
    short_part: tuple[int, int] | None = None,
    is_final: bool = False,
    style_profile: dict | None = None,
) -> str:
    """动态用户提示——置于系统提示之后，随前情/走向/冲突变化；频繁变更不影响系统层缓存。

    前情有两种口径，**必须分清**（步骤 2 的核心改动）：

    - `prior_blocks`（**新，生产走这条**）：`summary_tree.compose_prior` 产出的分层块
      （[主线] / [卷 k｜段 a-b] / [近情·段 n]），已按预算裁剪过、且有覆盖证明。
      它是自解释的文本，**不能再套「1. 2. 3.」编号**——编号会把卷摘要读成「第 N 段」，
      层级信息全丢。
    - `prior_summaries`（旧，兼容路径）：扁平段级链，仍按 1..N 编号渲染。

    两者都给时以 `prior_blocks` 为准；都不给即首段。

    注意：续写文风由 system 提示的【风格】（类型 + 文风）统一控制，
    这里不再携带 mode——mode 只表示「构思方式」（是否走 wayfinder 追问），属构思阶段语义，
    若在续写指令里再表达一次文风，会与文风设定冲突（如「明快爽利」vs「expert 细节丰盈」）。

    `directive_suffix` 是【续写指令】之后的运行时覆写（见
    `app.agents.prompt_overrides`）；为空（未设置覆写）时输出与旧版逐字节相同。

    `node_prompt`（时间线，见 timeline.py）：传了它就走「按剧情点分段投喂」——
    **不注入整条【大纲】，也不注入 plot_bible 的 synopsis/direction**（那会把结局走向
    一次给全，导致第一章就讲完）。改注入当前剧情点的写作目标。
    没传则走原逻辑（向后兼容，旧项目/无时间线项目不受影响）。

    `rewrite_before_chars`（2026-11-12）：重写已有段落时传**原文长度**。此时
    【续写指令】整段替换为重写专用篇幅要求，不再输出「请续写不少于 N 字」——
    后者是续写预算，语义是「写够一整段」，与重写「在原文篇幅内改」冲突。

    篇幅要求写成**祈使句**而非区间（2026-11-12 二次修正）：实测区间版
    「80%–120%，即 A–B 字」把续写下限从 2400 拉低到 1818，模型两次都取
    区间外的低值（34.4% / 26.8%）——给出区间等于给了「选低的」余地。
    现在只给一条单向硬要求「不得短于原文 N 字」，上限用一句话兜住，
    不再出现任何数字区间。None 时逐字节回到原行为。

    `min_chars`（2026-11-15）：初稿字数**下限**，由 engine 按
    `_archive_rhythm()["completion_min_ratio"]`（与补完触发线同源）算出后传入。
    不传（None）时退回旧的 `max_chars × 0.8`。只用于初稿/开篇的续写指令；
    传了 `rewrite_before_chars` 的重写路径不使用它。

    `texture_block`（upgrade3）：本场质感卡（来自总纲到期弧光/伏笔与公开世界
    物件，由 engine `_texture_block` 渲染）。放在【推进要求】之后、【写作/续写
    指令】之前；空串时输出与旧版**逐字节相同**。

    `authorial_contract_block`（Round 9 Phase B）：经作者确认的作者性合约软焦点层
    （由 `app.authoriality.context` 渲染）。放在质感卡之后、【写作/续写指令】之前；
    空串时输出与旧版**逐字节相同**。
    """
    if prior_blocks:
        prior = "\n".join(prior_blocks)
    elif prior_summaries:
        prior = "\n".join(f"{i+1}. {s}" for i, s in enumerate(prior_summaries))
    else:
        prior = "（首段，无前情）"

    # v2.7：智谱弱模型「写约 N 字」是软性，常 1300-1500 字就停
    # （v2.7 smoke 实测段 1 wc=1359 / 目标 3000 = 45%）。
    # directive 模板里写「写不少于 min_chars」是硬性下限，让模型倾向写够才出 stop marker。
    #
    # 2026-11-15：下限改由 engine 传（与补完触发线同源），不再在本文件写死 0.8。
    # 旧口径 0.8×4000=3200 低于触发线 3304，模型按提示写到 3200 仍被判偏短——
    # 提示允许的字数必须落在「补完触发线 ~ 硬上限」这条合格带内。
    floor_chars = (
        int(min_chars)
        if isinstance(min_chars, int) and min_chars > 0
        else int(max_chars * 0.8)
    )
    from app.style.consistency import length_limits as _length_limits
    hard_max = int(_length_limits(max_chars)["max"])

    rag = "\n---\n".join(rag_context) if rag_context else "（无检索上下文，凭风格自由发挥）"

    outline_text = ""
    if outline:
        if isinstance(outline, (list, tuple)):
            outline_text = "\n".join(f"- {o}" for o in outline)
        else:
            outline_text = str(outline)

    # —— 动态剧情指引（来自剧情圣经，随构思更新；不污染静态系统层）——
    # 时间线模式（传了 node_prompt）下，**剔除整个 plot_bible**——它里边的
    # synopsis/direction/relationships/foreshadowing/conflicts 任意一项都可能
    # 携带整条故事走向（"与顾辰逸相知相守""父亲是董事长""感情升温"等），模型
    # 拿到就会把后续剧情提前写进第一段，正是节点粒度问题的根因。
    # 当前剧情点的具体指引已经在 node_prompt 里（entry/exit/emotion/beats），
    # plot_bible 在时间线模式下的价值由 §7.3 节点规划阶段吸收——不需要再
    # 在生成 prompt 里二次注入。
    # 保留理由（向后兼容）：非时间线模式仍注入 plot_bible，但**首段只给
    # conflicts**，synopsis/direction/relationships/foreshadowing 从第 2 节起
    # 才注入（见下方 is_opening 分支）。
    # —— 首段 vs 续写，指令不同 ——
    # 首段：模型没有被「前情」约束，极易把整篇弧光一次性写完（用户实测第一段就完结）。
    # 必须正向要求「只铺陈设悬、不许收尾」，而不是只说「不要完结」。
    # 续写段：明确要求结尾停在未解决处，为下节留钩子，避免每段都自洽收束。
    is_opening = not prior_blocks and not prior_summaries
    is_short = work_type == WORK_TYPE_SHORT
    has_chapter_plan = not is_short and bool(chapter_plan)
    bible_lines: list[str] = []
    if plot_bible and not node_prompt and not has_chapter_plan:
        if is_opening and not is_short:
            # 首段裁剪（2026-11-12）：synopsis / direction / relationships 全表 /
            # foreshadowing 三条都在描述「整条弧光」，一次给全，模型会在第一节
            # 把故事演完再收口（p5 实测段 1 只有 750 字）。首段只给本节能切入的
            # 冲突——它们是并列张力，不含结局；其余一律延后到第 2 节。
            conflicts = plot_bible.get("conflicts") or []
            if conflicts:
                bible_lines.append(
                    "本节可切入的冲突（只展开其一，不要在本节解决）："
                    + "；".join(str(c) for c in conflicts)
                )
            bible_lines.append(
                "（整篇梗概、后续走向、人物关系全表与伏笔清单从第 2 节起再给；"
                "本节不要自行推进到结局。）"
            )
        else:
            synopsis = plot_bible.get("synopsis")
            direction = plot_bible.get("direction")
            conflicts = plot_bible.get("conflicts") or []
            relationships = plot_bible.get("relationships") or []
            fores = (
                [] if foreshadow_block
                else foreshadow_titles(plot_bible.get("foreshadowing") or [])
            )
            if synopsis:
                bible_lines.append(f"整体梗概：{synopsis}")
            if direction:
                bible_lines.append(f"后续走向：{direction}")
            if conflicts:
                bible_lines.append("剧情冲突：" + "；".join(str(c) for c in conflicts))
            if relationships:
                bible_lines.append(
                    "人物关系："
                    + "；".join(
                        f"{r.get('a')}与{r.get('b')}——{r.get('relation')}"
                        for r in relationships
                        if isinstance(r, dict) and r.get("a")
                    )
                )
            if fores:
                bible_lines.append(
                    "持续伏笔（本轮最多推进或回收一条，其余留待后续）："
                    + "；".join(fores)
                )
    # 作者侧台账（只含未回收项）：与旧 plot_bible.foreshadowing 二选一。
    # 首段与时间线节点模式同样不给，避免模型把整条线一次演完。
    if foreshadow_block and (is_short or (not is_opening and not node_prompt and not has_chapter_plan)):
        bible_lines.append(foreshadow_block)
    if bible_lines:
        bible_block = "\n".join(bible_lines)
    elif has_chapter_plan:
        bible_block = "（本章按已确认的总纲投影与章纲推进。）"
    elif is_opening and plot_bible and not node_prompt and not is_short:
        bible_block = "（首段：只写本节目标，整篇走向留待后续）"
    elif is_short:
        bible_block = "（暂无剧情圣经：按用户给定的内容与风格，写成一个完整短篇）"
    else:
        bible_block = "（暂无剧情圣经，凭前情与风格续写）"

    # —— 首段 vs 续写，指令不同 ——
    # 首段：模型没有被「前情」约束，极易把整篇弧光一次性写完（用户实测第一段就完结）。
    # 必须正向要求「只铺陈设悬、不许收尾」，而不是只说「不要完结」。
    # 续写段：明确要求结尾停在未解决处，为下节留钩子，避免每段都自洽收束。
    if rewrite_before_chars:
        # 重写（替换已有段落）≠ 续写新段落。这里**替换**而不是追加字数要求：
        # 提示词原本只有续写预算「不少于 max_chars*0.8（建议 max_chars）」，
        # 对重写是错的——续写语义是「写够一整段」，且默认 max_chars=3000 的
        # 建议值 3000 已超过原文 2273 的 120%（2727）。两条预算同时存在必然
        # 互相打架，故只保留这一条。
        #
        # 放在【续写指令】——现有字数预算本来就在这里，同区替换才只有一个
        # 权威来源；硬约束（物品归属/已发生事实）在 system 提示的纪律区，
        # 篇幅约束属于「这一节写多长」，与它们不冲突，也不该挤进事实区。
        #
        # 用单向祈使句、**不写区间**：区间版实测被模型取下界外侧（34.4%/26.8%），
        # 「A–B 字」这种可选空间反而成了压缩的许可。上限只留一句话，不给数字。
        ending_hint = (
            "**短线收口**：这是短篇，重写后直接停在这一段的自然收束处，"
            "不要在文末写【本节完】或任何节末标记。"
            if is_short
            else
            "**节末信号**：写完本节主要内容后，请在文末单独一行写【本节完】三个字，"
            "表示本节已完整收口。"
        )
        directive = (
            f"这是**重写已有段落**，不是续写新段落：原文共 {rewrite_before_chars} 字。"
            f"重写后的正文**不得短于原文 {rewrite_before_chars} 字**；如需增删，"
            "只允许在这一段内小幅调整，不得把整段压缩成梗概或摘要，"
            "也不得明显超出原文篇幅。"
            "除非【本次重写要求】明确要求精简 / 压缩 / 扩写，否则不得大幅增删内容。"
            "只重写这一段并保持与前后文衔接；不要输出解释、标题或分点。"
            "风格与节奏以系统提示中的【风格】与【文风要求】为准。"
            f"{ending_hint}"
        )
    elif is_short:
        # 短篇口径：不为「下一节」留悬念，也不写节末标记。
        # 多部分时只有最后一部分允许收束给结局。
        if is_final:
            directive = (
                f"这是整篇的**最后部分**：请把这一篇写完，"
                f"写完不少于 {floor_chars} 字（目标 {max_chars} 字）；"
                f"正文汉字数超过 {hard_max} 字会按不合格处理。"
                "起承转合要完整，可以并且应该写出结局或有余味的收束；"
                "**不要留钩子**，不要写「未完待续」「欲知后事」之类的话，"
                "也不要在文末写【本节完】或任何节末标记。"
                "风格与节奏以系统提示中的【风格】与【文风要求】为准。"
            )
        else:
            part_note = ""
            if short_part:
                idx, total = short_part
                part_note = f"（第 {idx}/{total} 部分）"
            lead = (
                "这是整篇的**开头**：请从建立人物与情境写起，抛出一个推动故事的冲突或事件。"
                if is_opening else "这是本篇的后续部分：承接前文继续写。"
            )
            directive = (
                f"{lead}{part_note}请写不少于 {floor_chars} 字（目标 {max_chars} 字）；"
                f"正文汉字数超过 {hard_max} 字会按不合格处理。"
                "这一段只推进，不要提前收束整篇、不要给出结局、不要留新钩子；"
                "也不要在文末写【本节完】或任何节末标记。"
                "风格与节奏以系统提示中的【风格】与【文风要求】为准。"
            )
    elif is_opening:
        directive = (
            f"这是整篇的**开头**。请从建立人物与情境写起，抛出一个推动故事的冲突或事件，"
            f"节奏舒展地写不少于 {floor_chars} 字（目标 {max_chars} 字）；正文汉字数超过 {hard_max} 字会按不合格处理；"
            f"**本节只负责铺陈与设悬，不要收尾、不要给出结局、"
            f"不要写『从此……』式的收束**，把更大的冲突留到后面展开。"
            f"风格与节奏以系统提示中的【风格】与【文风要求】为准。"
            # v2.6：节点粒度根治——告诉模型在节末写 stop marker，
            # provider 会传 stop=["【本节完】", ...] 给 LLM，模型写到此 marker 时停
            "**节末信号**：写完本节主要内容后，请在文末单独一行写【本节完】三个字，"
            "表示本节已完整收口（后端会切分正文与这个 marker）。"
        )
    else:
        directive = (
            f"请续写不少于 {floor_chars} 字（目标 {max_chars} 字）；正文汉字数超过 {hard_max} 字会按不合格处理。"
            f"**结尾按自然场景收束即可，不要每节都留钩子**：只有本节正好写到本章收尾、"
            f"或距上一次钩子已隔三四节时，才留一个具体钩子（新出现且未解释的物件 / 人 / "
            f"信息 / 威胁）；普通对话、反问、情绪停顿都不算钩子。"
            f"不要在此收束主线或给出结局。"
            f"风格与节奏以系统提示中的【风格】与【文风要求】为准。"
            # v2.6：节点粒度根治——同上
            "**节末信号**：写完本节主要内容后，请在文末单独一行写【本节完】三个字，"
            "表示本节已完整收口。"
        )

    # —— 世界背景（作者手写：这个世界是什么样）——
    # **时间线模式也注入**（与 plot_bible 的处理相反）：背景组不含走向，
    # 剔掉只会让模型每段自己现编一套（城名、规则、势力各写各的）。
    # 没写背景 ⇒ **整块不输出**（空块是负面暗示）。
    from app.generation.background import render_background

    background_text = render_background(
        plot_bible.get("background") if isinstance(plot_bible, dict) else None
    )

    blocks = [
        "【前情提要】",
        prior,
        "",
    ]
    # —— 世界背景放在「剧情圣经·动态指引」**之前** ——
    # 背景是恒定设定（每段都一样），动态指引是会变的；先恒定后变化，
    # 模型读到最后时记忆里最靠前的是背景 ⇒ 不容易随剧情漂移。
    if background_text:
        blocks += [
            "【世界背景（作者设定，全书一致，不得与之矛盾）】",
            background_text,
            "",
        ]
    # 设定卡（人物 / 场景 / 道具）：作者亲手写下的意图，与【世界背景】同区——
    # 先恒定设定、后剧情走向。空块（项目没建卡）不追加任何字符，
    # 保证与旧版提示逐字节一致。
    if author_preferences:
        blocks += [author_preferences, ""]
    if has_chapter_plan:
        blocks += [chapter_plan.strip(), ""]
    if story_cards_block:
        blocks += [
            "【设定卡（作者亲手维护；本段出现的人物 / 势力 / 场景 / 道具 / 规则须与之一致）】",
            story_cards_block,
            "（人物卡里的「性格」「动机」「禁忌」「说话方式」是**行为硬约束**："
            "本段人物的关键选择、动作与对白都要能追溯到这些设定，"
            "不要只推进情节、把人物写成没有性格的功能性角色。"
            "与【世界观事实】【物品持有事实】冲突时，以本块与【剧情圣经】为准；"
            "不得静默改动卡片里的设定。）",
            "",
        ]
    # 本章大纲点名的角色必须真正出场并开口（v21）：只点名，不扩成整张角色表。
    required_cast = _required_cast_block(chapter_outline, plot_bible)
    if required_cast:
        blocks += ["", required_cast]
    # 章节复述闸门（v25）：把最近已落库章节列成「禁止重写」清单。
    # 五章真机回归：第 3 章开头把第 2 章的整场戏又演了一遍——摘要里明明写了，
    # 模型仍把「上一章结尾」当成本章起点。这里把「已发生」显式钉死。
    if replay_guard_block:
        blocks += ["", replay_guard_block]
    # 对白工艺（v23 声纹实验）：角色卡给了「说话方式」，但实测模型只把它当属性表抄，
    # 五章 16.5k 汉字里「道：」110 次、29.5% 的对白 ≤6 字，所有人一种短句直陈。
    # 这里把「怎么写对白」写成可核对的要求，并配合角色行里的「台词参考」样本。
    dialogue_scope = "本篇" if is_short else "本章"
    blocks += _dialogue_craft_block(style_profile, dialogue_scope)
    blocks += [
        "【剧情圣经·动态指引】",
        bible_block,
    ]
    # premise：用户给的故事大概，**时间线模式下剔除**（同 plot_bible 一样
    # 携带整条故事走向，与 node_prompt 职责重复）。非时间线模式保留作
    # "基调锚点"；首段只留高概念，讲到「真相 / 阴谋 / 结局」的句子截掉。
    if premise and not node_prompt and not has_chapter_plan:
        premise_text = (
            _opening_premise(premise)
            if is_opening and not is_short else premise
        )
        blocks += ["", "【小说大概内容（用户给定，作为基调锚点）】", premise_text]
        # 情感基调硬约束已上移到 system（`build_system_prompt` 的 `tone_block`）：
        # 挂在这里时，时间线模式（node_prompt 非空）整块剔除 premise，基调随之
        # 消失——项目 50 的「搞怪」底色就是这样丢的。这里不再重复注入。
    # 人称与命名是**全篇硬约束**，serial 有时间线 node_prompt 时也要给：
    # 它们约束的是叙述方式，不与章节走向重复。
    # ⚠️ 循环变量不能叫 `directive`：下面是【写作指令】正文，同名会把它覆盖成空串。
    # 本章视角（章纲标注）优先于全文人称：多视角项目里它决定这一章用谁的眼睛。
    _chapter_pov = ""
    if chapter_outline:
        try:
            from app.generation.pov import parse_outline_pov

            _chapter_pov, _ = parse_outline_pov(chapter_outline)
        except Exception:  # noqa: BLE001 —— 视角解析失败不影响提示
            _chapter_pov = ""
    for setup_block in (
        pov_directive(premise, _chapter_pov), protagonist_directive(premise)
    ):
        if setup_block:
            blocks += ["", setup_block]
    rag_header = "【检索上下文（参考风格素材，可化用不可照抄）】"
    if rag_has_forbidden:
        rag_header += "（注意：以下原文中可能含有系统提示【反向禁忌】列出的表达，仅供了解剧情，续写时严禁使用这些表达）"
    blocks += [
        "",
        rag_header,
        rag,
    ]
    if style_exemplars:
        # 风格样例：few-shot 原文，教模型「怎么写」而非「写什么」。
        # 明确标注「不要复用其内容」——样例是风格参照，不是剧情素材。
        #
        # 标题只在**续写**路径给（那时写的就是这本书）；原创路径由
        # `engine._style_exemplars_for_profile` 先把 `novel_title` 摘掉，
        # 这里就不能再兜底成「语料N」——那样等于把参考书名告诉模型。
        exemplar_lines = []
        for i, ex in enumerate(style_exemplars, 1):
            title = str(ex.get("novel_title") or "").strip()
            label = f"（来自《{title}》）" if title else ""
            if ex.get("source") == "curated_voice":
                label = "（已脱敏，只学句法/节奏）"
            # 段落类型：让模型知道这条样例该学「对话怎么接」还是「叙述怎么铺」。
            # 不标的话，模型会把对白样例当叙述模仿，学成「整段都是引号」。
            kind = str(ex.get("para_kind") or "").strip()
            kind_label = {
                "dialogue": "（对白为主）",
                "narrative": "（叙述为主）",
                "mixed": "（对白与叙述交织）",
            }.get(kind, "")
            exemplar_lines.append(f"—— 样例 {i}{label}{kind_label}——\n{ex.get('text', '')}")
        blocks += [
            "",
            "【风格样例（参考语料原文或脱敏样例，学习其语气/节奏/段落编排/人物口吻，不要复用其内容）】",
            "\n\n".join(exemplar_lines),
        ]
        # 批 6：说话人归属的口径（样例 + 一句显式口径要一起给）。
        # 实测光给样例教不会：3 条样例里已有 29 次「X 道：“…”」，模型照样
        # 写成「说」字派 ⇒ 口径必须按**这本书自己的样例**量出来，不能写死。
        from app.style.attribution import attribution_directive

        attr_directive = attribution_directive(
            [str(ex.get("text") or "") for ex in style_exemplars])
        if attr_directive:
            blocks += [
                "",
                "【句法样板（照着写）】",
                "下面是参考书原文的几个片段。它们示范了这个作者的**句子长度、"
                "断句位置、标点习惯**。",
                attr_directive,
                "样板只用来学写法，**不要复用其中的情节与人物**。",
            ]
    if node_prompt:
        # 时间线模式：节点块约束「写到哪」，但**不能替代本章大纲**——
        # 节点是章节的压缩包（一个点可能覆盖多章），本章的具体事件只在
        # project.outline 的那一条里。这里把本章条目单独补回来，两者同时生效：
        # 先写本章大纲列的事件，再用节点块约束推进节奏与停笔位置。
        if chapter_outline:
            blocks += [
                "",
                "【本章大纲（本章必须写到的事件；与下方当前剧情进度同时生效，"
                "本章大纲的具体事件优先，剧情进度只约束推进节奏与停笔点）】",
                chapter_outline,
            ]
        blocks += ["", "【当前剧情进度（按点推进，不要越过本点）】", node_prompt]
    elif chapter_outline:
        # v15：非时间线模式此前把**整条大纲**（全部章条目）塞进提示，等于把后续
        # 章节的标题与事件一并交给模型，越章材料正是这样来的；同时「本章」没有
        # 独立锚点，五拍写了没有无法判断。这里改为只注入本章条目。
        blocks += [
            "",
            "【本章大纲（本章要写到的事件；后续章节的条目不在本次上下文里）】",
            chapter_outline,
        ]
    elif outline_text and not has_chapter_plan:
        blocks += ["", "【大纲】", outline_text]
    if chapter_outline and "【回收第" in chapter_outline:
        blocks.append("将标注的旧悬念在本章兑现，通过角色的行动与代价展示因果，不照抄大纲标记。")
    if chapter_outline and "【章末钩子】" in chapter_outline:
        blocks.append("章末钩子只在本章收尾处落地。用人物当场能感知的细节引出悬念，不提前揭晓答案，不照抄标记。")
    if chapter_opening_block:
        # 章前作者选择/确认的开场方式：只约束「怎么进入本章」，不改本章大纲
        # 要写的事件；缺省时提示词与旧版逐字节一致。
        blocks += [
            "",
            "【本章开场要求（作者选择/确认，开场必须先落地）】",
            chapter_opening_block,
        ]
    if kg_slice:
        # v3.0 KG 切片：按当前剧情点动态取的近期实体/状态/伏笔/情报/事件。
        # 只标红不强制——是给模型的「世界观锚点」，让它别写飞。与 plot_bible 区别：
        # plot_bible 是用户构思（含走向，时间线模式剔除），kg_slice 是已生成事实。
        blocks += ["", "【世界观事实（已发生，续写须保持一致，不得矛盾）】", kg_slice]
    if dynamic_rule_block:
        # 动态写法卡：按本章大纲/场景从规则卡索引检索 top-k，进 user 不进 system。
        # 卡是写法约束，不是剧情素材；空块时提示词逐字节不变。
        blocks += ["", dynamic_rule_block]
    if item_holding_block:
        # 物品持有事实：从 kg_item_holding 读出的「现在在谁手上」。
        # 与 kg_slice 同为已发生事实，但**优先级更低**：只补物品归属，
        # 不许反过来覆盖剧情圣经 / 世界观事实里的既有 canon 约束。
        # 标题/说明/明细统一走 render_item_holding_section——重写路径复用同一份。
        blocks += ["", render_item_holding_section(item_holding_block)]
    if continuity_block:
        # 跨章连续性台账（人物关系 / 金额 / 物件 / 规则 / 时间锚点）。
        # 与 kg_slice、item_holding 同为「已发生事实」，但更硬：它明确列出
        # 冲突裁决（以…为准，不要写…），防止模型沿用旧稿的错误值。
        blocks += ["", continuity_block]
    if book_digest_block:
        blocks += ["", book_digest_block]
    # 逐章推进要求（v1）：属性 / 阵容 / 时间锚点，每条都对应台账里的一个
    # 可核字段（见 `progress_ledger.advance_requirements`）。放在【续写指令】
    # 之前：先约束「这一章要推进什么」，再给字数与停笔位置。空串时逐字节不变。
    if advance_block:
        blocks += ["", advance_block]
    if texture_block and str(texture_block).strip():
        # 本场质感卡：只约束写法（可停留的实物/潜台词方向/允许一处不解释的
        # 意象收束），不增删事件、不越过知情边界；空块时提示词逐字节不变。
        blocks += ["", str(texture_block).strip()]
    if authorial_contract_block and str(authorial_contract_block).strip():
        # 作者确认的软焦点层（Phase B）：只约束本场取舍/注意力/留白，硬事实与
        # 安全约束优先已在块内声明；空块时提示词逐字节不变。
        blocks += ["", str(authorial_contract_block).strip()]
    blocks += ["", "【写作指令】" if is_short else "【续写指令】", directive]
    # 可执行配额：目标字数 / 极短纯对白段上限 / 消息段中位 / 句子分布。
    # 放在 user 尾部（模型最后读到的位置），数字全部从档案分位与闸门阈值取，
    # 与 system 的硬指标块同源——system 那份是「区间」，这份是「可数的绝对量」。
    quota_block = _chapter_quota_block(
        max_chars, None if rewrite_before_chars else min_chars, short=is_short
    )
    if quota_block:
        blocks += ["", quota_block]
    # 对白配比参考线（v12，非判罚）：参考书章级 p25/p50/p75 + 本书最近一卷实测。
    # 单独成块，与上面的可执行配额分开——配额是判罚项，这里只给收敛方向。
    dialogue_ref = _dialogue_reference_block(short=is_short)
    if dialogue_ref:
        blocks += ["", dialogue_ref]
    # 句长参考线（v13，非判罚）：段长缺口拆成 `段均句数 × 句长均值` 后的主因指标，
    # 卷口径 p10/p50/p90 + 本书最近 14 章实测。段长均值本身只记录、不设目标。
    sentence_ref = _sentence_reference_block()
    if sentence_ref:
        blocks += ["", sentence_ref]
    # 用户在对话里明确给出的重写要求。放在【续写指令】之后的指令区，
    # 不追加到待改正文/物品块/constraints 里；空文本时逐字节不变。
    instruction_block = _override_section(
        "本次重写要求（用户指定；与已发生事实、物品归属冲突时以事实为准）",
        instruction_suffix,
    )
    if instruction_block:
        blocks += ["", instruction_block.rstrip("\n")]
    continuation_block = _override_section(
        "本次续写要求（作者确认的方向与限制，遵守已有事实）",
        continuation_instruction,
    )
    if continuation_block:
        blocks += ["", continuation_block.rstrip("\n")]
    directive_extra = _override_section(_OVERRIDE_DIRECTIVE_HEADER, directive_suffix)
    if directive_extra:
        blocks += ["", directive_extra.rstrip("\n")]
    # 终止指令必须是**最后一行**：模型最后读到的应是「开始写」，而不是继续分析
    # 上面的配额/参考线。实测（GLM-4.6，项目 11 同一份上下文）提示词以分析块
    # 收尾时，模型会复述要求、或直接回一句「【本节完】」；补这一行后同一份上下文
    # 能正常产出正文（1,658 字，参考书专名 0 命中）。
    blocks += [
        "",
        "—— 现在直接输出正文：不要复述以上要求，不要输出清单、标题或分析，"
        "从第一个场景的第一句写起 ——",
    ]
    return "\n".join(blocks)


def _character_profile_block(
    style_narrative: dict | None,
    *,
    profile: str | None,
    character_names: list[str] | None,
) -> str:
    """按生成模式和当前角色清单注入 L2 角色档案。

    批 5 前置：`render_character_profile` 此前零调用（只有定义），这一层把它
    接到 writer 提示词上。original（原创）模式恒空——档案抽取自参考书角色，
    塞进原创提示词等于让模型照抄参考书人设。
    """
    from app.generation.profiles import normalize_profile
    mode = normalize_profile(profile)
    if mode == "original" or not style_narrative:
        return ""
    wanted = {str(n).strip() for n in (character_names or []) if str(n).strip()}
    if not wanted:
        return ""
    entries = style_narrative.get("characters") or []
    if not isinstance(entries, list):
        return ""
    from app.style.character_profile import render_character_profile
    depth = "brief" if mode == "roleplay" else "full"
    blocks = []
    for entry in entries:
        if not isinstance(entry, dict) or str(entry.get("name") or "").strip() not in wanted:
            continue
        import os
        item = dict(entry)
        relations = item.get("关系网") or {}
        experimental = os.environ.get("SCENE_CONTRACT_ENABLED") == "1"
        if experimental:
            item["关系网"] = {k: v for k, v in relations.items() if k in wanted}
        blocks.append(render_character_profile(item, relation_depth=depth))
        if experimental and len(blocks) >= (1 if mode == "roleplay" else 3):
            break
    blocks = [block for block in blocks if block]
    if not blocks:
        return ""
    return "【L2角色档案】\n" + "\n".join(f"- {block}" for block in blocks) + "\n"
