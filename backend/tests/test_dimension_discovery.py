# -*- coding: utf-8 -*-
"""维度自发现：平台自己长维度，而不是人手一条条加。

背景（2026-12-07 用户口径）：
> 既然能发现幽默维度这种东西，那么就一定还有其他类似的维度没有挖掘出来，
> 不可能我这边一天天加维度进去，应该升级成平台能自己把控。

本文件锁住四件事：
1. 发现 prompt 不给候选清单，只给「现有维度已覆盖什么」；
2. 解析有三道硬门槛（名字/定义/为什么覆盖不到/证据）；
3. 相似度闸能挡住与现有维度重复的候选；
4. 双对比验证的判定口径（两对都指向 B 才通过）。
"""
from __future__ import annotations

import json

from app.style.dimension_discovery import (
    DUPLICATE_SIMILARITY,
    DiscoveredCandidate,
    build_discovery_prompt,
    build_verification_prompt,
    find_duplicate,
    parse_discovery_result,
    parse_verification_result,
    similarity,
)
from app.style.dimension_registry import active_dimensions, builtin_dimensions


# ── 发现 prompt ──────────────────────────────────────────────────────


def test_discovery_prompt_lists_existing_dims_not_candidates():
    """发现 prompt 必须列出「现有维度」让模型避开，而不是给候选清单。"""
    system, user = build_discovery_prompt(
        "正文片段", "语料7", ["人物描写手法", "对白风格"])
    assert "人物描写手法" in system
    assert "对白风格" in system
    # 关键：要求说明「为什么现有维度覆盖不到」
    assert "覆盖不到" in system
    assert "正文片段" in user


def test_discovery_prompt_allows_empty():
    system, _ = build_discovery_prompt("正文", "标签", ["对白风格"])
    assert "空数组" in system


# ── 解析门槛 ─────────────────────────────────────────────────────────


def _payload(items: list[dict]) -> str:
    return json.dumps({"候选维度": items}, ensure_ascii=False)


def test_parse_accepts_complete_candidate():
    raw = _payload([{
        "名称": "感官通感",
        "定义": "用跨感官的比喻把一种感觉写成另一种",
        "为什么现有维度覆盖不到": "情绪表达只管情绪，场景构建只管环境",
        "证据": "她的声音是暖黄色的，像刚出炉的面包。",
    }])
    got = parse_discovery_result(raw)
    assert len(got) == 1
    assert got[0].name == "感官通感"
    assert got[0].evidence


def test_parse_rejects_missing_rationale():
    """答不上「为什么现有维度覆盖不到」的候选直接丢——这是防垃圾维度的第一道闸。"""
    raw = _payload([{
        "名称": "感官通感",
        "定义": "跨感官比喻",
        "证据": "她的声音是暖黄色的。",
    }])
    assert parse_discovery_result(raw) == []


def test_parse_rejects_missing_evidence():
    raw = _payload([{
        "名称": "感官通感",
        "定义": "跨感官比喻",
        "为什么现有维度覆盖不到": "没人管这个",
    }])
    assert parse_discovery_result(raw) == []


def test_parse_rejects_overlong_name():
    raw = _payload([{
        "名称": "这是一个特别特别长的维度名字超过上限",
        "定义": "x",
        "为什么现有维度覆盖不到": "y",
        "证据": "z",
    }])
    assert parse_discovery_result(raw) == []


def test_parse_tolerates_fenced_json():
    raw = "```json\n" + _payload([{
        "名称": "留白节奏",
        "定义": "用停顿和省略制造呼吸感",
        "为什么现有维度覆盖不到": "节奏控制只管快慢，不管留白",
        "证据": "他没说话。窗外的雨下了一整夜。",
    }]) + "\n```"
    got = parse_discovery_result(raw)
    assert len(got) == 1 and got[0].name == "留白节奏"


def test_parse_garbage_returns_empty():
    assert parse_discovery_result("这不是 JSON") == []
    assert parse_discovery_result("") == []


# ── 相似度闸 ─────────────────────────────────────────────────────────


def test_similarity_detects_synonyms():
    """「幽默手法」vs「搞笑手法」应判为高度相似。"""
    assert similarity("幽默手法", "搞笑手法") >= DUPLICATE_SIMILARITY


def test_similarity_low_for_distinct_dims():
    assert similarity("感官通感", "对白风格") < DUPLICATE_SIMILARITY


def test_find_duplicate_returns_best_match():
    dims = ["人物描写手法", "对白风格", "幽默手法"]
    best, sim = find_duplicate("搞笑手法", dims)
    assert best == "幽默手法"
    assert sim >= DUPLICATE_SIMILARITY


def test_find_duplicate_none_when_all_distinct():
    best, sim = find_duplicate("感官通感", ["对白风格", "节奏控制"])
    assert best is None or sim < DUPLICATE_SIMILARITY


def test_name_contains_treats_renamed_technique_as_duplicate():
    """真机：已驳回的「括号旁白插入」换名成「括号旁白」又回来，Jaccard 只有 0.6。"""
    from app.style.dimension_discovery import _name_contains

    assert _name_contains("括号旁白", "括号旁白插入")
    assert _name_contains("括号旁白插入", "括号旁白")
    assert not _name_contains("括号旁白", "视角切换")


def test_evidence_fingerprint_matches_same_sentence():
    """同一句原文证据 = 同一次发现，最硬的重复指纹。"""
    from app.style.dimension_discovery import _evidence_keys

    a = _evidence_keys(["宋书航：“？？？”\n    宋书航已经从懵逼中恢复过来"])
    b = _evidence_keys(["宋书航：“？？？”\n宋书航已经从懵逼中恢复过来"])
    assert a == b  # 空白差异归一后相同
    assert _evidence_keys(["短句"]) == set()  # 太短不当指纹


# ── 双对比验证 ───────────────────────────────────────────────────────


def test_verification_prompt_has_two_pairs():
    cand = DiscoveredCandidate(
        name="感官通感", definition="跨感官比喻", evidence=["x"], rationale="y")
    system, user = build_verification_prompt(cand, "样本原文")
    assert "局部对比" in system
    assert "替代对比" in system
    assert "样本原文" in user


def test_verification_passes_only_when_both_pairs_favor_b():
    raw = json.dumps({
        "局部对比": {"更好的是": "B", "理由": "B 更有画面"},
        "替代对比": {"更好的是": "B", "理由": "C 不如 B"},
        "结论": "通过",
    }, ensure_ascii=False)
    res = parse_verification_result(raw)
    assert res["passed"] is True
    assert res["score"] == 1.0


def test_verification_fails_when_local_indistinguishable():
    """局部对比「差不多」= 该维度不可区分，不通过。"""
    raw = json.dumps({
        "局部对比": {"更好的是": "差不多"},
        "替代对比": {"更好的是": "B"},
    }, ensure_ascii=False)
    res = parse_verification_result(raw)
    assert res["passed"] is False
    assert res["score"] == 0.5


def test_verification_fails_when_replaceable():
    """替代对比指向 C = 该维度可被替代，不通过。"""
    raw = json.dumps({
        "局部对比": {"更好的是": "B"},
        "替代对比": {"更好的是": "C"},
    }, ensure_ascii=False)
    res = parse_verification_result(raw)
    assert res["passed"] is False


def test_verification_garbage_fails_closed():
    res = parse_verification_result("不是 JSON")
    assert res["passed"] is False
    assert res["score"] == 0.0


# ── 注册表 ───────────────────────────────────────────────────────────


def test_builtin_dimensions_include_humor():
    dims = builtin_dimensions()
    assert "幽默手法" in dims
    assert "人物描写手法" in dims


def test_active_dimensions_without_db_returns_builtin():
    """没有 db 时只返回内置维度——发现功能是增强，不是前提。"""
    assert active_dimensions(None) == builtin_dimensions()


# ── v9 缺口维度（对齐 StylePrism 28 维）──────────────────────────────


def test_v9_gap_dimensions_registered():
    """对照 StylePrism 28 维补的 4 个缺口维度必须在内置清单里。"""
    dims = builtin_dimensions()
    for name in ("比喻与修辞", "用词偏好", "段落过渡", "语气正式度"):
        assert name in dims, f"{name} 未注册"


def test_v9_gap_dimensions_have_definitions():
    """4 个缺口维度必须有定义——它们走通用 prompt，没定义模型不知道提炼什么。"""
    from app.style.narrative_dimensions import BUILTIN_DIM_DEFINITIONS

    for name in ("比喻与修辞", "用词偏好", "段落过渡", "语气正式度"):
        assert BUILTIN_DIM_DEFINITIONS.get(name), f"{name} 缺定义"


def test_v9_gap_dimensions_not_in_fast_tier():
    """快速档只验证管线，缺口维度不该进。"""
    from app.style.tier_config import _FAST_TIER_DROP_DIMENSIONS

    for name in ("比喻与修辞", "用词偏好", "段落过渡", "语气正式度"):
        assert name in _FAST_TIER_DROP_DIMENSIONS


# 2027-01-01 旧文风蒸馏引擎删除：`RENDER_PRESETS` / `RENDER_MODE_ORIGINAL`
# 随 `app.style.narrative` 消失（旧档案渲染层整体删除），原用例
# `test_v9_gap_dimensions_have_render_quota` 断言的「渲染配额」已不存在，
# 故删除该用例；维度白名单/定义/快档剔除仍在（见上面两条）。


# ── agent 接入（2026-12-07：从独立页面改为 agent 提供）────────────────


def test_dimension_tools_registered_and_allowlisted():
    """四个维度工具必须：注册成只读、进白名单、且对模型可见。"""
    from app.agents.action_catalog import model_tool_names
    from app.agents.registry import ALLOWED_READ_ONLY_TOOLS, get_tool_registry

    names = (
        "list_dimension_candidates",
        "discover_dimension_candidates",
        "verify_dimension_candidate",
        "decide_dimension_candidate",
    )
    registry = get_tool_registry()
    visible = {item["function"]["name"] for item in registry.describe_tools()}
    for name in names:
        assert name in ALLOWED_READ_ONLY_TOOLS, f"{name} 未进白名单"
        assert name in model_tool_names(), f"{name} 对模型不可见"
        assert name in visible, f"{name} 没注册成只读工具"
        assert registry.resolve(name).read_only is True


def test_dimension_actions_in_catalog():
    """动作目录要给助手「能做/在哪做」的声明（auto_read 绑只读工具）。"""
    from app.agents.action_catalog import match_actions

    keys = {spec.key for spec in match_actions("帮我发现维度", limit=8)}
    assert "dimension_discover" in keys
    keys2 = {spec.key for spec in match_actions("有哪些候选维度", limit=8)}
    assert "dimension_candidates" in keys2


def test_actions_block_says_not_full_tool_list():
    """真机踩过：问「再跑一次维度发现」没命中触发词 → 提示段为空 →
    模型按旧措辞「目录外一律不支持」拒绝了，而它其实有 discover 工具。

    提示段必须写明「这不是可用工具全集，能不能做以 tools 为准」。
    """
    from app.agents.action_catalog import actions_prompt_block

    block = actions_prompt_block("帮我发现维度")
    assert "不是" in block and "工具全集" in block
    assert "tools" in block
    # 未命中时返回空串（不硬塞一段空话）
    assert actions_prompt_block("今天天气怎么样") == ""


# ── 采纳/拒绝闸门（只翻候选账本）────────────────────────────────────


def _session_with_candidate(status: str):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.db import Base
    from app.models import StyleDimensionCandidate

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    row = StyleDimensionCandidate(
        name="符号化反应",
        definition="用符号/物件替代直白情绪反应",
        source_ids=[7],
        source_ids_hash="h",
        evidence=["她把杯子推远了一点。"],
        rationale="情绪表达只管情绪，不管用物件承载",
        status=status,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return session, row


def test_adopt_requires_verified_status():
    from app.style.dimension_discovery import DimensionDiscoveryError, decide_candidate

    session, row = _session_with_candidate("candidate")
    try:
        try:
            decide_candidate(session, row.id, "adopt")
        except DimensionDiscoveryError as exc:
            assert "已验证" in exc.message
        else:  # pragma: no cover - 未验证也能采纳就是闸门失效
            raise AssertionError("未验证候选不应被采纳")
    finally:
        session.close()


def test_adopt_verified_candidate_flips_ledger_only():
    from app.style.dimension_discovery import decide_candidate

    session, row = _session_with_candidate("verified")
    try:
        out = decide_candidate(session, row.id, "adopt")
        assert out["status"] == "adopted"
        assert out["candidate"]["id"] == row.id
        assert "下一次蒸馏" in out["note"]
    finally:
        session.close()


def test_reject_any_candidate_keeps_row():
    from app.style.dimension_discovery import decide_candidate

    session, row = _session_with_candidate("candidate")
    try:
        out = decide_candidate(session, row.id, "reject", note="与已有维度重复")
        assert out["status"] == "rejected"
        assert out["candidate"]["verification"]["manual_note"] == "与已有维度重复"
    finally:
        session.close()


def test_decide_rejects_unknown_decision():
    from app.style.dimension_discovery import DimensionDiscoveryError, decide_candidate

    session, row = _session_with_candidate("verified")
    try:
        try:
            decide_candidate(session, row.id, "delete")
        except DimensionDiscoveryError as exc:
            assert "adopt 或 reject" in exc.message
        else:  # pragma: no cover
            raise AssertionError("未知 decision 应被拒绝")
    finally:
        session.close()


# ── 蒸馏前调查（2026-12-07）────────────────────────────────────────


def test_investigation_prompt_uses_stats_and_existing_dims():
    from app.style.dimension_discovery import build_investigation_prompt

    stats = {
        "chapters": 30, "total_chars": 90000, "avg_chars_per_chapter": 3000,
        "dialogue_ratio": 0.12, "avg_sentence_chars": 18.5,
        "avg_paragraph_chars": 42.0, "symbol_density_per_kchars": 3.2,
    }
    system, user = build_investigation_prompt(stats, ["幽默手法", "对白风格"], "样本正文")
    assert "幽默手法" in system
    assert "建议跳过" in system
    assert "对白字占比：0.12" in user
    assert "样本正文" in user


def test_parse_investigation_result_shapes():
    from app.style.dimension_discovery import parse_investigation_result

    raw = json.dumps({
        "语料画像": "吐槽密集、对白少",
        "值得提炼": [{"维度": "幽默手法", "依据": "每段都有吐槽"}],
        "建议跳过": [{"维度": "对白风格", "原因": "对白占比仅 3%"}],
        "建议新增": [{"名称": "感官通感", "定义": "跨感官比喻", "依据": "多处"}],
    }, ensure_ascii=False)
    got = parse_investigation_result(raw)
    assert got["parsed"] is True
    assert got["portrait"] == "吐槽密集、对白少"
    assert got["worth"][0]["维度"] == "幽默手法"
    assert got["skip"][0]["维度"] == "对白风格"
    assert got["new"][0]["名称"] == "感官通感"


def test_parse_investigation_garbage_fails_closed():
    from app.style.dimension_discovery import parse_investigation_result

    got = parse_investigation_result("这不是 JSON")
    assert got["parsed"] is False
    assert got["worth"] == [] and got["skip"] == [] and got["new"] == []


def test_parse_investigation_drops_contradicting_stats():
    """真机踩过：统计对白占比 29.6%，模型写「仅 3%」并据此建议跳过。

    与统计直接矛盾的条目必须丢弃并留痕，否则「看起来有依据」的假结论会误导人。
    """
    from app.style.dimension_discovery import parse_investigation_result

    stats = {"dialogue_ratio": 0.296}
    raw = json.dumps({
        "语料画像": "对白密集",
        "值得提炼": [{"维度": "对白风格", "依据": "对白很多"}],
        "建议跳过": [{"维度": "对白风格", "原因": "对白占比仅 3%"}],
        "建议新增": [],
    }, ensure_ascii=False)
    got = parse_investigation_result(raw, stats)
    assert [i["维度"] for i in got["worth"]] == ["对白风格"]
    assert got["skip"] == []
    assert got["dropped"] and got["dropped"][0]["bucket"] == "建议跳过"


def test_parse_investigation_keeps_consistent_stats():
    """与统计一致的结论不能被误杀。"""
    from app.style.dimension_discovery import parse_investigation_result

    stats = {"dialogue_ratio": 0.296}
    raw = json.dumps({
        "语料画像": "对白密集",
        "值得提炼": [],
        "建议跳过": [{"维度": "对白风格", "原因": "对白占比 30% 但风格平淡"}],
        "建议新增": [],
    }, ensure_ascii=False)
    got = parse_investigation_result(raw, stats)
    assert len(got["skip"]) == 1
    assert got["dropped"] == []


def test_corpus_stats_are_deterministic():
    from app.style.dimension_discovery import _corpus_stats

    chapters = [(1, "“你来了。”他说。\n她没回答，只是把杯子推远了一点。")]
    a = _corpus_stats(chapters)
    b = _corpus_stats(chapters)
    assert a == b
    assert a["chapters"] == 1
    assert a["total_chars"] > 0
    assert 0 < a["dialogue_ratio"] <= 1


# ── 已采纳维度进指纹（否则采纳后永远蒸不出来）──────────────────────


def test_adopted_dimensions_fingerprint_changes_after_adopt():
    from app.style.dimension_discovery import (
        adopted_dimensions_fingerprint,
        decide_candidate,
    )

    session, row = _session_with_candidate("verified")
    try:
        before = adopted_dimensions_fingerprint(session)
        decide_candidate(session, row.id, "adopt")
        after = adopted_dimensions_fingerprint(session)
        assert before == ""
        assert after and after != before
    finally:
        session.close()


def test_narrative_fingerprint_includes_adopted_dims():
    from app.style.dimension_discovery import decide_candidate
    from app.style.content_hash import narrative_fingerprint

    session, row = _session_with_candidate("verified")
    try:
        fp_before = narrative_fingerprint([7], "full", session)
        decide_candidate(session, row.id, "adopt")
        fp_after = narrative_fingerprint([7], "full", session)
        assert fp_before["adopted_dims"] == ""
        assert fp_after["adopted_dims"] != ""
        # 不带 db 时与引入该参数之前完全一致（老缓存不集体失效）
        assert narrative_fingerprint([7], "full")["adopted_dims"] == ""
    finally:
        session.close()


# ── 能力盘点（只读、确定性）────────────────────────────────────────


def test_capability_inventory_reports_facts():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.db import Base
    from app.models import Project
    from app.style.dimension_discovery import capability_inventory

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        proj = Project(title="盘点测试", genre="都市", reference_novel_ids=[7])
        session.add(proj)
        session.commit()
        session.refresh(proj)
        inv = capability_inventory(session, proj.id)
        assert inv["project"]["id"] == proj.id
        assert inv["corpus"]["reference_novels"] == [7]
        assert inv["corpus"]["ready"] is False  # 没有分片
        # R90：旧项目级文风档案已删除；新引擎产物是项目规则卡（此处还没建卡）。
        assert inv["narrative"]["project_archive"] == "retired"
        assert inv["narrative"]["rule_cards"]["total"] == 0
        assert "library" not in inv
        assert inv["dimensions"] == {"candidate": 0, "verified": 0, "adopted": 0}

        # 2027-01-02 回归：书级归纳卡（project_id=0）必须算进项目盘点。
        from app.models import StyleNarrativeLens, StyleRuleCard

        session.add(StyleRuleCard(
            project_id=0, card_id="ind_book7", dim="对白风格",
            text="对白短促，动作夹在对白之间", status="active",
            source={"novel_id": 7},
        ))
        session.add(StyleNarrativeLens(
            novel_id=7, status="active",
            payload={"lenses": [{"name": "围观者剧本化"}], "patterns": [{"name": "p1"}]},
        ))
        session.commit()
        inv2 = capability_inventory(session, proj.id)
        assert inv2["narrative"]["rule_cards"]["total"] == 1
        assert inv2["narrative"]["rule_cards"]["book_total"] == 1
        assert inv2["narrative"]["rule_cards"]["project_total"] == 0
        assert inv2["lenses"]["has_archive"] is True
        assert inv2["lenses"]["active"] == 1
    finally:
        session.close()


def test_investigation_and_inventory_tools_registered():
    from app.agents.action_catalog import model_tool_names
    from app.agents.registry import ALLOWED_READ_ONLY_TOOLS, get_tool_registry

    registry = get_tool_registry()
    visible = {item["function"]["name"] for item in registry.describe_tools()}
    for name in ("investigate_corpus", "capability_inventory"):
        assert name in ALLOWED_READ_ONLY_TOOLS
        assert name in model_tool_names()
        assert name in visible
        assert registry.resolve(name).read_only is True
