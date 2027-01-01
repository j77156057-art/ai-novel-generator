# -*- coding: utf-8 -*-
"""角色名清洗：占位符/虚词黑名单、语料自证的碎片归一与姓名补全（Round83）。

书级摘要（`style/digest.py`）与旧蒸馏执行体都需要同一套「哪些候选是真名、
哪些是分词残片」的判定；把这块从 8 千行旧文件拆出，新引擎书级产物不再
依赖旧执行体。

不依赖 DB、不调模型：纯正则 + 语料词频自证。
"""
from __future__ import annotations

import re

_PLACEHOLDER_RE = re.compile(r"^(角色[A-Za-z0-9]|具体角色名)")

#: 高频中文虚词/动词——图谱会把它们误抽成「角色」节点，混进声音词典
_FAKE_CHARS = frozenset({
    # 言说/动作/情绪（常被当成角色名）
    "相信", "喜欢", "冷声", "冷笑", "冷嗤", "冷怒", "厉声", "沉默",
    "摇头", "点头", "惊讶", "愤怒", "高兴", "难过", "紧张", "放松",
    "微笑", "皱眉", "叹气", "哭泣", "大喊", "低声", "转身", "离开",
    "进入", "出现", "消失", "突然", "忽然", "立刻", "马上",
    "解释", "安慰", "怀孕", "越是", "成天", "强势", "全都", "管她",
    "胡乱", "胡说", "明知", "别瞎", "干嘛", "苍白", "满脸", "索性",
    "清楚", "明白", "明显", "上前", "松开", "后悔", "能有", "时光",
    "包括", "别忘", "月光", "连动", "健康", "知道儿",
    "简直", "听言", "充满", "双手", "上去", "幸福", "呼吸",
    "勾起", "越来", "公司", "成为", "薄唇", "尤其", "家里", "别人", "莫名",
    # 泛指 / 集合 / 家族
    "时间", "任何", "所有人", "大家", "众人", "某人", "无人", "许多人", "南家",
    # 家族/门派/地名（网文参考书甲类玄幻高频，靠「X家/X宗」出现在图谱但非具体角色）
    "家族", "萧家", "萧族", "云岚宗", "乌坦",
    # 言说/情态副词（网文参考书甲 30 章实测高频误判）
    "闻言", "闻言顿", "高级", "满是", "容易", "平淡", "强化", "成年",
    "苍老", "安静", "平静", "双眼", "周围", "后面", "人流", "强行", "平日",
    # 抽象名词 / 连词
    "关系", "安全", "能够", "毕竟",
})


def _is_fake_character(name: str) -> bool:
    """占位符 / 高频虚词 / 非人名判定。"""
    name = (name or "").strip()
    if not name or len(name) < 2:
        return True
    if _PLACEHOLDER_RE.match(name):
        return True
    return name in _FAKE_CHARS


#: 纯中文串（姓名扩展时用来排除含标点/字母的候选）
_CJK_RE = re.compile(r"[\u4e00-\u9fa5]+")


def _resolve_name_artifacts(
    pairs: list[tuple[str, int]], text: str, frac: float = 0.15
) -> dict[str, str | None]:
    """用语料词频的**包含关系**识别分词截断产生的伪角色名。

    不依赖词表，语料自证。对每对 A ⊂ B（A 更短）：
    - A 几乎只作为 B 的子串出现（独立出现 ≤ frac）→ A 是截断，归一到 B
      「宫爵」(9984) ⊂ 「南宫爵」(9982)：独立出现 2 次 → 宫爵 ≡ 南宫爵
      「小落」(12937) ⊂ 「安小落」(12145)：独立 792 次(6%) → 小落 → 安小落
    - B 频次远低于 A（≤ frac × A）→ B 是过度切分（名字+相邻字），丢弃
      「冷月清」(5) ⊃ 「冷月」(603) → 丢弃「冷月清」

    返回 {名字: 归一目标名 or None}；None 表示丢弃。未涉及的短名/长名不是 dict 的 key。
    """
    if not text:
        return {}
    counts = {n: text.count(n) for n, _ in pairs if n}
    names = sorted(counts, key=len, reverse=True)
    resolved: dict[str, str | None] = {}
    for long_name in names:
        n_long = counts[long_name]
        if n_long == 0:
            continue
        # 包含在长名里的短名，按频次降序（主导者优先）
        contained = sorted(
            ((counts[s], s) for s in names
             if len(s) < len(long_name) and s in long_name and counts[s] > 0),
            reverse=True,
        )
        for n_short, short_name in contained:
            # 短名独立出现比例过低 → 截断产物，归一到长名
            if n_short - n_long <= frac * n_short:
                resolved.setdefault(short_name, long_name)
            # 长名几乎只由短名支撑 → 过度切分产物（名字+相邻字），归回短名
            if n_long <= frac * n_short:
                resolved.setdefault(long_name, short_name)
    return resolved


#: 不能延续人名的字符：功能字 / 高频动词字 / 标点。
#: 用于「名字+1字」扩展判定——只有排除这些字之后剩下的高频后继字，
#: 才可能是真实姓名的后半截；否则「安小落」+「的」会被误判成名字。
#:
#: 2026-10-19 调整：从集合里移出「年」和「日」「月」。
#: 原集合把「年月日分秒」整组当时间字排除，但「年」常是真名末字
#: （网文参考书乙：徐凤年、徐龙象；实践里「徐凤」+「年」占 100%）——
#: 排除它会让最该扩展的名字永远扩不出来。「日月」同理（李淳罡的
#: 对手「邓太阿」不受影响，但「日月」在武侠/仙侠里是常见名字用字），
#: 保留「时分秒」作时间量词足够挡住「三点」「五分」这类误判。
_NAME_CONT_STOP = frozenset(
    "的了是在和就都也不有我你他她它这那一上下里外说着过要会能得地吗呢吧啊呀哦嗯"
    "把被让给对从向与及或者而但因所以然后于其为之又再还只很更最没无到起来去"
    "们个件事点心天时月分秒多少大小老新好，。！？、；：“”‘’（）《》…—~ "
    "0123456789abcdefghijklmnopqrstuvwxyz"
    + chr(32) + chr(9) + chr(10) + chr(13)
)


def _extend_name_candidates(
    names: list[str], text: str, frac: float = 0.15
) -> dict[str, str]:
    """找回被截断的真实姓名：N 的高频后继构成全名 N+c。

    语料自证，不需要词表：
    - 「莫泽」共 1800 次，其中 1781 次其实是「莫泽修」，独立出现仅 1.1% → 截断
    - 「安小落」共 12145 次，后继多为标点/功能字（安小落，/安小落的），
      独立出现 94% → 不是截断，保持原样

    返回 {短名: 全名}。

    ## 与 `_expand_names_from_corpus` 的参数语义差异（重要）

    本函数的 `frac` 是**「允许独立出现的比例」**（越小越严格）：
    `(total - best_count) <= frac * total` 等价于「后继占比 ≥ 1 - frac」。
    默认 0.15 → 要求后继占比 ≥ 85%。

    `_expand_names_from_corpus` 的 `frac` 是**「扩展率下限」**（越大越严格）。
    默认 0.5 → 要求后继占比 ≥ 50%。

    这里做语义转换，保持两个函数各自的调用方契约不变。
    """
    if not text:
        return {}
    # 语义转换：旧 frac（容忍的独立率）→ 新 frac（要求的扩展率）
    min_rate = max(0.0, 1.0 - frac)
    result = _expand_names_from_corpus(
        names, text, frac=min_rate, max_extra=1
    )
    return {short: new for short, (new, _rate) in result.items()}


def _expand_names_from_corpus(
    names: list[str], text: str, *, frac: float = 0.5, max_extra: int = 2,
) -> dict[str, tuple[str, float]]:
    """用**语料词频自证**把图谱里的截断名扩展回完整名。

    v2.234。解决图谱抽取器的硬伤：它在分词粒度上抽名字，于是
    「徐凤年」被抽成「徐凤」，「王仙芝」被抽成「王仙」，而完整名
    **从来不存在于图谱里**——`_resolve_name_artifacts` 的包含关系
    合并因此匹配不上（它要求两个名字都在图谱里）。

    ## 为什么改用「图谱节点作锚点 + 语料里向后扩展」

    试过直接从语料挖高频 3-4 字串：top 40 全是「徐凤年笑」「世子殿下」
    「一秒记住」（盗版站广告），噪声压过信号，不可用。

    而**以图谱节点为前缀**在语料里看后继，信号极干净（网文参考书乙 512 万字实测）：
    - 徐凤 → 徐凤年 100%（19254/19256）
    - 王仙 → 王仙芝 100%（1258/1258）
    - 徐北 → 徐北枳 100%（930/930）
    - 陈芝 → 陈芝豹 99% / 邓太 → 邓太阿 100% / 李淳 → 李淳罡 100%
    - 顾剑 → 顾剑棠 99% / 徐偃 → 徐偃兵 100%

    同时它天然不误伤完整名：「安小落」的后继多是标点/功能字，扩展率上不去。

    ## 参数取舍

    `frac=0.5`：扩展出的名字必须占该节点语料出现次数的一半以上。
    定 0.5 而不是更松，是因为要为「名字恰好是另一个名字前缀」的情况留余量——
    「轩辕」→「轩辕青锋」实测 50%（另 25% 是「轩辕敬城」），
    正好卡在边界上；取 0.5 会选中更高频的那个，取 0.3 则会一次扩出两个不同的人。
    `max_extra=2`：中文姓名通常 2-4 字，节点已占 2 字，最多再补 2 字。

    ## 已知局限

    - 同一前缀指向多个真角色时（轩辕 → 青锋 / 敬城）只取最高频的那个，
      另一个仍是碎片。要彻底解决需要「前缀 + 后缀双向收敛」，成本高。
    - 地名/帮派也会被扩展（龙虎 → 龙虎山 87%、鱼龙 → 鱼龙帮 90%）。
      形态是对的（补齐了完整称谓），但语义上不是人。这类由 `_is_fake_character`
      黑名单 + LLM 抽取时返回空结果自然淘汰。

    Args:
        names: 图谱里的候选名（通常是 character 节点）。
        text: 语料全文。为空时返回 {}。
        frac: 扩展率下限。
        max_extra: 最多向后扩展几个字。

    Returns:
        {原名: (扩展后全名, 扩展率)}；未达阈值的名字不出现在结果里。
    """
    if not text or not names:
        return {}

    from collections import Counter

    result: dict[str, tuple[str, float]] = {}
    n_text = len(text)

    for name in names:
        n_name = len(name)
        if n_name < 2:
            continue

        total = 0
        # (扩展字数, 候选串) → 计数
        counters = {k: Counter() for k in range(1, max_extra + 1)}

        start = 0
        while True:
            i = text.find(name, start)
            if i < 0:
                break
            start = i + 1
            total += 1
            for k in range(1, max_extra + 1):
                j = i + n_name + k
                if j > n_text:
                    continue
                nxt_ch = text[i + n_name]
                if nxt_ch in _NAME_CONT_STOP:
                    continue
                cand = text[i:j]
                if not _CJK_RE.fullmatch(cand):
                    continue
                counters[k][cand] += 1

        if total < 20:   # 样本太少，扩展率不可信
            continue

        # 优先采纳更长（更完整）的扩展
        for k in range(max_extra, 0, -1):
            if not counters[k]:
                continue
            cand, cnt = counters[k].most_common(1)[0]
            rate = cnt / total
            if rate >= frac:
                result[name] = (cand, round(rate, 3))
                break

    return result


def _expand_names_backward(
    names: list[str], text: str, *, frac: float = 0.5, max_extra: int = 1,
) -> dict[str, tuple[str, float]]:
    """用**前驱字集中度**把尾部残片补回完整名。

    v2.239。`_expand_names_from_corpus` 只能向后补（徐凤 → 徐凤年），
    救不了**缺首字**的残片。网文参考书乙真链路（v2.238）实测，LLM 直接
    输出了「凤年」当角色名——主角徐凤年以碎片形态混进了角色声音词典。

    ## 判据为什么是「前驱集中度」而不是别的

    probe 实测（网文参考书乙 512 万字全本）：

    尾部残片的前驱高度集中：
        凤年 → 徐 99.5%（19353 次中 19254 次前面是「徐」）
        仙芝 → 王 100.0%   北枳 → 徐 99.6%   芝豹 → 陈 99.4%
        太阿 → 邓  93.5%   淳罡 → 李 100.0%  剑棠 → 顾 99.8%
        禄山 → 褚 99.4%    长卿 → 曹 99.5%

    完整名的前驱是全分散的（最高才 46.7%，且多是空格/标点）：
        徐凤年 46.7%（空格）  王仙芝 16.2%  李淳罡 12.2%
        陈芝豹 14.3%          徐骁 15.3%    姜泥 41.1%

    虚词也不会误扩：江湖 16.3% / 公子 11.7% / 师父 16.5%。

    50% 阈值把两组分得很开（残片最低 93.5%，完整名最高 46.7%）。

    ## 与向前扩展的配合

    两个方向互为补充，调用方先试向前（补尾字），失败再试向后（补首字）。
    像「陈芝 → 陈芝豹」这种中段残片两个方向都能补，向前优先（更常见）。

    Args:
        names: 候选名（通常来自 `_build_character_name_index` 的 pool）。
        text: 参考语料全文。
        frac: 扩展出的全名必须占该名出现次数的比例下限。
        max_extra: 最多向前补几个字。中文姓氏 1 字，复姓 2 字。

    Returns:
        {原名: (补全后的名字, 集中度)}；未达阈值的不出现在结果里。
    """
    if not text or not names:
        return {}

    from collections import Counter

    result: dict[str, tuple[str, float]] = {}
    n_text = len(text)

    for name in names:
        if len(name) < 2:
            continue

        total = 0
        counters = {k: Counter() for k in range(1, max_extra + 1)}

        start = 0
        while True:
            i = text.find(name, start)
            if i < 0:
                break
            start = i + 1
            total += 1
            for k in range(1, max_extra + 1):
                j = i - k
                if j < 0:
                    continue
                prev_ch = text[j]
                if prev_ch in _NAME_CONT_STOP:
                    continue
                cand = text[j:i + len(name)]
                if not _CJK_RE.fullmatch(cand):
                    continue
                counters[k][cand] += 1

        if total < 20:      # 样本太少，集中度不可信
            continue

        # 优先采纳更长（复姓）的扩展
        for k in range(max_extra, 0, -1):
            if not counters[k]:
                continue
            cand, cnt = counters[k].most_common(1)[0]
            rate = cnt / total
            if rate >= frac:
                result[name] = (cand, round(rate, 3))
                break

    return result


def _enhance_names_with_corpus(
    names: list[str], text: str, *, frac: float = 0.85, max_extra: int = 1,
) -> dict[str, str]:
    """把图谱候选名里所有能补全的残片统一补全（向前失败则向后）。

    v2.239。原有 `_extend_name_candidates` 只做向后补，缺首字的残片
    （「凤年」→「徐凤年」）永远救不回来。本函数是统一入口：

    1. 先跑 `_expand_names_from_corpus`（补尾字，「徐凤」→「徐凤年」）
    2. 对没补上的，跑 `_expand_names_backward`（补首字，「凤年」→「徐凤年」）

    两步都失败的名字不出现在结果里（保持原样）。

    ## 为什么默认 frac 是 0.85 而不是 0.5

    `_extend_name_candidates` 的老契约是 `frac=0.15` 表示「**允许**的独立
    出现率」，等价于要求扩展率 >= 85%。这个阈值不是随便定的：

    测试语料里「莫雨道」出现 30 次、「莫雨蝶」20 次，`莫雨` 共 50 次。
    若阈值取 0.5，「莫雨道莫」正好 60% 过线 → 把一个真简称错误扩展成
    「莫雨道莫」。0.85 则要求扩展词压倒性主导，才认它是残片。

    网文参考书乙实测残片扩展率 93.5%~100%，0.85 仍然够用。

    Args:
        names: 候选名列表。
        text: 语料全文。
        frac: 扩展率 / 集中度下限（默认 0.85，与老 `_extend_name_candidates` 对齐）。
        max_extra: 最多补几个字。1 字可覆盖绝大多数中文姓名。

    Returns:
        {残片: 完整名}。
    """
    if not text or not names:
        return {}
    forward = _expand_names_from_corpus(names, text, frac=frac, max_extra=max_extra)
    out: dict[str, str] = {n: full for n, (full, _r) in forward.items()}

    remaining = [n for n in names if n not in out]
    if remaining:
        backward = _expand_names_backward(remaining, text, frac=frac, max_extra=1)
        for n, (full, _r) in backward.items():
            out[n] = full
    return out
