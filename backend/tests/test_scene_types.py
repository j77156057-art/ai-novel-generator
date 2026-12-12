# -*- coding: utf-8 -*-
"""场景类型发现：解析、覆盖率验证、落库、分类、scope 归一。"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import NovelChunk, NovelStoryMap, StyleRuleCard, StyleRuleUsage, StyleSceneType
from app.style.rule_induction import verify_rules
from app.style.scene_types import (
    canonicalize_scope_scenes,
    classify_text,
    discover_scene_types,
    ensure_scene_types,
    load_scene_types,
    normalize_scope_scenes,
    parse_scene_types,
    prune_scene_types_by_usage,
    save_scene_types,
    verify_scene_types,
)

TYPES = [
    {"name": "小卖部日常", "definition": "柜台、冰柜、零钱、进货",
     "cues": ["柜台", "冰柜", "零钱", "进货"], "examples": ["外婆在柜台后数零钱"]},
    {"name": "重逢", "definition": "多年没见的人突然回来",
     "cues": ["回来", "多年", "站住", "认出"], "examples": ["许南从巷口走过来"]},
    {"name": "离别", "definition": "车站、行李、送行",
     "cues": ["车站", "行李", "送", "走"], "examples": ["程野拖着行李去车站"]},
    {"name": "医院", "definition": "病房、手术、检查",
     "cues": ["医院", "病房", "手术", "检查"], "examples": ["外婆在医院走廊坐着"]},
    {"name": "夜里谈心", "definition": "房顶、星星、停电后的夜谈",
     "cues": ["房顶", "星星", "停电", "夜"], "examples": ["两人在房顶乘凉"]},
]

SCENES = [
    {"chapter_no": i + 1, "preview": TYPES[i % len(TYPES)]["examples"][0],
     "chars": 400, "dialogue": 30, "boundary_reason": "时间变化"}
    for i in range(10)
]


class _FakeProvider:
    def __init__(self, payload: dict):
        self.payload = payload

    def chat(self, system: str, user: str) -> str:  # noqa: ARG002
        return json.dumps(self.payload, ensure_ascii=False)


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def test_parse_scene_types():
    raw = json.dumps({"场景类型": TYPES}, ensure_ascii=False)
    parsed = parse_scene_types(raw)
    assert len(parsed) == 5
    assert parsed[0]["name"] == "小卖部日常"
    assert parsed[0]["cues"]


def test_verify_scene_types_coverage():
    result = verify_scene_types(TYPES, SCENES)
    assert result["passed"] is True
    assert result["coverage"] >= 0.6


def test_save_load_and_classify(db):
    save_scene_types(db, 10, TYPES, {"passed": True, "coverage": 0.9})
    types = load_scene_types(db, 10)
    assert len(types) == 5
    hits = classify_text("外婆在柜台后面数零钱，冰柜嗡嗡响", types, top_k=2)
    assert hits
    assert hits[0][0].name == "小卖部日常"

    normalized = normalize_scope_scenes(
        "王莺莺与程霜绑人", types, fallback=["章节专属场景"],
    )
    assert normalized
    assert all(name in {item.name for item in types} for name in normalized)


def test_canonicalize_scope_scenes_keeps_model_choice(db):
    save_scene_types(db, 10, TYPES, {"passed": True, "coverage": 0.9})
    types = load_scene_types(db, 10)
    # 模型写简称：归一到类型全名
    assert canonicalize_scope_scenes(["小卖部"], types) == ["小卖部日常"]
    # 模型不选场景：规则适用全书，不强行分配
    assert canonicalize_scope_scenes([], types) == []
    # 模型写的词对不上：用场景词 + 规则原文做 BM25 兜底
    fallback = canonicalize_scope_scenes(["柜台零钱"], types)
    assert fallback and fallback[0] == "小卖部日常"


def test_merge_scene_type_remaps_cards_and_cues(db):
    from app.models import StyleRuleCard
    from app.style.scene_types import merge_scene_type

    save_scene_types(db, 10, TYPES, {"passed": True, "coverage": 0.9})
    db.add(StyleRuleCard(
        project_id=0, card_id="ind_merge_test", dim="对白风格",
        text="柜台后的对白要短。",
        scope={"scenes": ["小卖部日常"]},
        source={"kind": "induced", "novel_id": 10}, status="active",
    ))
    db.commit()
    assert merge_scene_type(db, 10, "小卖部日常", "重逢") is True
    types = {item.name: item for item in load_scene_types(db, 10)}
    assert "小卖部日常" not in types
    assert any("柜台" in cue for cue in types["重逢"].cues)
    card = db.query(StyleRuleCard).filter_by(card_id="ind_merge_test").one()
    assert card.scope["scenes"] == ["重逢"]


def test_merge_scene_type_delete_removes_only_owned_cards(db):
    from app.models import StyleRuleCard
    from app.style.scene_types import merge_scene_type

    save_scene_types(db, 10, TYPES, {"passed": True, "coverage": 0.9})
    db.add_all([
        StyleRuleCard(
            project_id=0, card_id="ind_only_src", dim="对白风格",
            text="只属于小卖部。", scope={"scenes": ["小卖部日常"]},
            source={"kind": "induced", "novel_id": 10}, status="active",
        ),
        StyleRuleCard(
            project_id=0, card_id="ind_shared", dim="对白风格",
            text="两个场景都用。", scope={"scenes": ["小卖部日常", "重逢"]},
            source={"kind": "induced", "novel_id": 10}, status="active",
        ),
    ])
    db.commit()
    assert merge_scene_type(db, 10, "小卖部日常", None) is True
    assert db.query(StyleRuleCard).filter_by(card_id="ind_only_src").first() is None
    shared = db.query(StyleRuleCard).filter_by(card_id="ind_shared").one()
    assert shared.scope["scenes"] == ["重逢"]


def test_split_scene_type_moves_cards_to_children(db):
    from app.models import StyleRuleCard
    from app.style.scene_types import split_scene_type

    save_scene_types(db, 10, [
        {"name": "电话误会沟通", "definition": "电话里解释误会",
         "cues": ["电话", "误会", "解释"]},
        {"name": "日常", "definition": "吃饭走路", "cues": ["吃饭", "走路"]},
    ], {"passed": True, "coverage": 1.0})
    scenes = [
        {"chapter_no": 1, "preview": "电话里两人争吵，误会越来越深",
         "chars": 300, "dialogue": 30, "boundary_reason": "时间变化"},
        {"chapter_no": 2, "preview": "电话里争吵，谁也不肯解释",
         "chars": 300, "dialogue": 30, "boundary_reason": "时间变化"},
        {"chapter_no": 3, "preview": "电话争吵到一半，她挂了",
         "chars": 300, "dialogue": 30, "boundary_reason": "时间变化"},
        {"chapter_no": 4, "preview": "短信里误会越说越乱",
         "chars": 300, "dialogue": 30, "boundary_reason": "时间变化"},
        {"chapter_no": 5, "preview": "短信误会，她解释不清",
         "chars": 300, "dialogue": 30, "boundary_reason": "时间变化"},
        {"chapter_no": 6, "preview": "短信里误会加深，两人沉默",
         "chars": 300, "dialogue": 30, "boundary_reason": "时间变化"},
        {"chapter_no": 7, "preview": "两人吃饭，走路回家",
         "chars": 300, "dialogue": 30, "boundary_reason": "时间变化"},
    ]
    db.add(NovelStoryMap(
        novel_id=10, version=1,
        payload={"scenes": scenes, "chapters": [], "beats": []},
    ))
    db.add(StyleRuleCard(
        project_id=0, card_id="ind_split", dim="对白风格",
        text="电话争吵时用短句，别解释",
        scope={"scenes": ["电话误会沟通"]},
        source={"kind": "induced", "novel_id": 10,
                "evidence": {"high": "电话里两人争吵"}},
        status="active",
    ))
    db.commit()
    provider = _FakeProvider({"场景类型": [
        {"名称": "电话争吵", "定义": "电话里争吵", "线索": ["电话", "争吵"]},
        {"名称": "短信误会", "定义": "短信里误会", "线索": ["短信", "误会"]},
    ]})
    result = split_scene_type(db, 10, "电话误会沟通", provider)
    assert result["status"] == "split", result
    types = {item.name for item in load_scene_types(db, 10)}
    assert "电话误会沟通" not in types
    assert {"电话争吵", "短信误会"} <= types
    card = db.query(StyleRuleCard).filter_by(card_id="ind_split").one()
    assert card.scope["scenes"] == ["电话争吵"]


def test_ensure_scene_types_with_fake_provider(db):
    db.add(NovelStoryMap(
        novel_id=10, version=1,
        payload={"scenes": SCENES, "chapters": [], "beats": []},
    ))
    db.commit()
    provider = _FakeProvider({"场景类型": TYPES})
    types = ensure_scene_types(db, 10, provider, force=True)
    assert len(types) == 5
    assert all(isinstance(item, StyleSceneType) for item in types)


def test_discover_scene_types_returns_empty_without_provider(db):
    db.add(NovelStoryMap(
        novel_id=10, version=1,
        payload={"scenes": SCENES, "chapters": [], "beats": []},
    ))
    db.commit()
    assert discover_scene_types(None, 10, {"scenes": SCENES}) == []


def test_verify_rules_accepts_both():
    rules = [{"rule": "对白要短，带动作", "dim": "对白风格"}]
    provider = _FakeProvider({
        "verdicts": [{"index": 1, "a": True, "b": True, "reason": "两边都符合"}],
    })
    verified = verify_rules(provider, rules, "高共鸣段", "平淡段")
    assert verified[0]["passed"] is True
    assert verified[0]["winner"] == "BOTH"


class _SecondSlotProvider:
    """固定说「只有第二段成立」：A/B 互换后应被多数票淘汰。"""

    def chat(self, system: str, user: str) -> str:  # noqa: ARG002
        return '{"verdicts":[{"index":1,"a":false,"b":true,"reason":"只在后一段"}]}'


def test_verify_rules_majority_vote_filters_position_bias():
    rules = [{"rule": "只在某一段出现的写法", "dim": "对白风格"}]
    verified = verify_rules(
        _SecondSlotProvider(), rules, "高共鸣段", "平淡段",
    )
    assert verified[0]["passed"] is False
    assert verified[0]["winner"] == "LOW"


def _broad_fixture():
    types = [
        {"name": "柜台日常", "definition": "在柜台后数零钱",
         "cues": ["柜台", "零钱"]},
        {"name": "车站等候", "definition": "车站等车", "cues": ["车站"]},
        {"name": "医院走廊", "definition": "医院走廊", "cues": ["医院"]},
        {"name": "屋顶夜谈", "definition": "屋顶看星星", "cues": ["屋顶"]},
        {"name": "饭桌日常", "definition": "饭桌吃饭", "cues": ["饭桌"]},
    ]
    scenes = []
    for index in range(1, 5):
        scenes.append({
            "chapter_no": index, "preview": "柜台后面很安静",
            "chars": 300, "dialogue": 20, "boundary_reason": "时间变化",
        })
    for index in range(5, 9):
        scenes.append({
            "chapter_no": index, "preview": "零钱散了一桌",
            "chars": 300, "dialogue": 20, "boundary_reason": "时间变化",
        })
    for index, word in enumerate(("车站", "医院", "屋顶", "饭桌"), start=9):
        scenes.append({
            "chapter_no": index, "preview": f"{word}里很安静",
            "chars": 300, "dialogue": 20, "boundary_reason": "时间变化",
        })
    return types, scenes


def test_verify_scene_types_reports_broad_types():
    types, scenes = _broad_fixture()
    result = verify_scene_types(types, scenes)
    assert result["top_share"] > 0.25
    assert "柜台日常" in result["broad_types"]


def test_auto_split_broad_types(db):
    from app.style.scene_types import auto_split_broad_types

    types, scenes = _broad_fixture()
    save_scene_types(db, 10, types, {"passed": True, "coverage": 1.0})
    db.add(NovelStoryMap(
        novel_id=10, version=1,
        payload={"scenes": scenes, "chapters": [], "beats": []},
    ))
    db.commit()
    provider = _FakeProvider({"场景类型": [
        {"名称": "柜台场景", "定义": "柜台后的动作", "线索": ["柜台"]},
        {"名称": "零钱场景", "定义": "数零钱", "线索": ["零钱"]},
    ]})
    results = auto_split_broad_types(db, 10, provider, max_splits=1)
    assert results and results[0]["status"] == "split"
    names = {item.name for item in load_scene_types(db, 10)}
    assert "柜台日常" not in names
    assert {"柜台场景", "零钱场景"} <= names


def test_load_scene_bodies_returns_full_scene_text(db):
    from app.style.story_map import load_scene_bodies

    db.add(NovelChunk(
        novel_id=10, chapter_no=1, idx=0,
        text="小卖部里很安静。\n外婆把零钱一张张码好。",
    ))
    db.commit()
    bodies = load_scene_bodies(db, 10)
    assert bodies[(1, 0)] == "小卖部里很安静。\n外婆把零钱一张张码好。"


def _prune_fixture(db):
    types = [
        {"name": "赌场纠纷", "definition": "赌场筹码争执",
         "cues": ["赌场", "筹码", "赌桌"]},
        {"name": "小卖部日常", "definition": "柜台冰柜零钱",
         "cues": ["柜台", "冰柜", "零钱"]},
        {"name": "重逢", "definition": "多年没见的人回来",
         "cues": ["回来", "多年", "认出"]},
        {"name": "医院", "definition": "病房手术检查",
         "cues": ["医院", "病房", "手术"]},
        {"name": "夜里谈心", "definition": "房顶星星夜谈",
         "cues": ["房顶", "星星", "停电"]},
    ]
    scenes = []
    chapter = 1
    # 赌场只有 3 个场景：低频类型。
    for _ in range(3):
        scenes.append({
            "chapter_no": chapter, "preview": "赌场筹码，场面很安静",
            "chars": 300, "dialogue": 20, "boundary_reason": "时间变化",
        })
        chapter += 1
    for word in ("柜台冰柜零钱", "多年回来认出", "医院病房手术", "房顶星星停电"):
        for _ in range(8):
            scenes.append({
                "chapter_no": chapter, "preview": f"{word}，场面很安静",
                "chars": 300, "dialogue": 20, "boundary_reason": "时间变化",
            })
            chapter += 1
    save_scene_types(db, 10, types, {"passed": True, "coverage": 1.0})
    db.add(NovelStoryMap(
        novel_id=10, version=1,
        payload={"scenes": scenes, "chapters": [], "beats": []},
    ))
    db.add_all([
        StyleRuleCard(
            project_id=0, card_id="ind_gamble", dim="对白风格",
            text="赌场争执用短句，一句一个动作。",
            scope={"scenes": ["赌场纠纷"]},
            source={"kind": "induced", "novel_id": 10}, status="active",
        ),
        StyleRuleCard(
            project_id=0, card_id="ind_shop", dim="对白风格",
            text="柜台后的对白要短。",
            scope={"scenes": ["小卖部日常"]},
            source={"kind": "induced", "novel_id": 10}, status="active",
        ),
        StyleRuleCard(
            project_id=0, card_id="ind_split_child", dim="节奏控制",
            text="电话误会里把话说到一半停住。",
            scope={"scenes": ["夜里谈心"]},
            source={"kind": "induced", "novel_id": 10}, status="active",
        ),
    ])
    db.add_all([
        StyleRuleUsage(card_id="ind_gamble", novel_id=10, hits=0, misses=12, weight=0.6),
        StyleRuleUsage(card_id="ind_shop", novel_id=10, hits=12, misses=0, weight=1.4),
        StyleRuleUsage(card_id="ind_split_child", novel_id=10, hits=0, misses=12, weight=0.6),
    ])
    # 拆分子类型不参与低频淘汰。
    split_type = db.query(StyleSceneType).filter_by(
        novel_id=10, name="夜里谈心",
    ).one()
    split_type.source = {"kind": "split", "parent": "电话误会沟通"}
    db.commit()
    return types


def test_prune_scene_types_by_usage_retires_low_frequency(db):
    _prune_fixture(db)
    retired = prune_scene_types_by_usage(db, 10)
    names = {item["name"] for item in retired}
    assert "赌场纠纷" in names
    # 有执行反馈的正常类型不淘汰。
    assert "小卖部日常" not in names
    # 拆分子类型不淘汰。
    assert "夜里谈心" not in names
    assert retired[0]["hits"] == 0 and retired[0]["misses"] == 12

    types = {item.name: item for item in db.query(StyleSceneType).all()}
    assert types["赌场纠纷"].status == "weak"
    assert types["小卖部日常"].status == "active"
    assert types["夜里谈心"].status == "active"
    card = db.query(StyleRuleCard).filter_by(card_id="ind_gamble").one()
    assert card.status == "weak"
    assert db.query(StyleRuleCard).filter_by(card_id="ind_shop").one().status == "active"


def test_prune_scene_types_skips_without_feedback(db):
    _prune_fixture(db)
    db.query(StyleRuleUsage).delete()
    db.commit()
    assert prune_scene_types_by_usage(db, 10) == []
    types = {item.name: item for item in db.query(StyleSceneType).all()}
    assert types["赌场纠纷"].status == "active"


class _InductionProvider:
    """归纳调用返回固定规则；验证调用全部判「两段都成立」。"""

    def __init__(self, rules: list[dict]):
        self.rules = rules
        self.prompts: list[str] = []

    def chat(self, system: str, user: str) -> str:  # noqa: ARG002
        self.prompts.append(user)
        if "【A 高共鸣片段】" in user:
            return json.dumps({"rules": self.rules}, ensure_ascii=False)
        return json.dumps({
            "verdicts": [{"index": i, "a": True, "b": True} for i in range(1, 9)],
        })


def test_induce_scene_rules_uses_full_text_and_skips_duplicates(db):
    from types import SimpleNamespace

    from app.style.rule_induction import induce_rules_for_scene_type

    save_scene_types(db, 10, TYPES, {"passed": True, "coverage": 0.9})
    scenes = []
    for chapter in (1, 2, 3):
        scenes.append({
            "chapter_no": chapter, "start_para": 0, "end_para": 1,
            "preview": "小卖部里很安静，柜台后外婆在数零钱",
            "chars": 80, "dialogue": 10, "emotion": chapter,
            "boundary_reason": "章尾",
        })
        db.add(NovelChunk(
            novel_id=10, chapter_no=chapter, idx=0,
            text=(
                "小卖部里很安静。\n"
                "外婆把零钱一张张码好，冰柜嗡嗡响，她抬头看了看门口。"
            ),
        ))
    db.add(NovelStoryMap(
        novel_id=10, version=1,
        payload={"scenes": scenes, "chapters": [], "beats": []},
    ))
    # 已有一张同类型卡：规则文本与模型输出完全相同，应被判为重复。
    db.add(StyleRuleCard(
        project_id=0, card_id="scene_old", dim="对白风格",
        text="柜台后的对白要短，带动作。",
        scope={"scenes": ["小卖部日常"]},
        source={"kind": "induced_scene", "novel_id": 10,
                "scene_type": "小卖部日常"},
        status="active",
    ))
    db.commit()
    provider = _InductionProvider([{
        "rule": "柜台后的对白要短，带动作。",
        "dim": "对白风格",
        "scope": {"scenes": ["小卖部日常"]},
    }])
    result = induce_rules_for_scene_type(
        db, SimpleNamespace(id=0, genre=""), 10, provider, "小卖部日常",
    )
    assert result["status"] == "all_duplicates", result
    assert result["duplicates"] == 1
    # 正例用的是完整场景正文，不是 80 字 preview。
    assert "冰柜嗡嗡响" in provider.prompts[0]
    assert db.query(StyleRuleCard).filter_by(card_id="scene_old").count() == 1


def test_induction_scale_and_state_roundtrip(db):
    from app.models import RawNovel
    from app.style.rule_induction import (
        induction_scale,
        induction_status,
        save_induction_state,
    )

    assert induction_scale(16) == (6, 5)
    assert induction_scale(486) == (12, 11)
    assert induction_scale(1000) == (21, 20)

    db.add(RawNovel(id=10, title="规则归纳状态测试"))
    db.commit()
    assert induction_status(db, 10) == {"status": "not_started"}

    save_induction_state(
        db, 10, status="running", project_id=1, max_pairs=11, n_high=12,
    )
    state = induction_status(db, 10)
    assert state["status"] == "running"
    assert state["max_pairs"] == 11

    save_induction_state(
        db, 10, status="done", result={"rules": 12, "passed": 7},
    )
    state = induction_status(db, 10)
    assert state["status"] == "done"
    assert state["result"]["passed"] == 7


def _seed_dim_cards(db, novel_id: int = 10) -> None:
    db.add_all([
        StyleRuleCard(
            project_id=0, card_id=f"ind_dim_a{i}", dim="人物描写手法",
            text=f"人物描写规则 {i}", scope={},
            source={"kind": "induced", "novel_id": novel_id}, status="active",
        )
        for i in range(2)
    ] + [
        StyleRuleCard(
            project_id=0, card_id=f"ind_dim_b{i}", dim="对白风格",
            text=f"对白规则 {i}", scope={},
            source={"kind": "induced", "novel_id": novel_id}, status="active",
        )
        for i in range(2)
    ])
    db.commit()


def test_dimension_gaps_detects_missing(db):
    from app.style.rule_induction import dimension_gaps

    _seed_dim_cards(db)
    gaps = {item["dimension"]: item for item in dimension_gaps(db, 10)}
    assert gaps["场景构建"]["cards"] == 0
    assert "人物描写手法" not in gaps
    assert "对白风格" not in gaps
    # 不抽卡的维度不参与缺口统计。
    assert "角色声音词典" not in gaps
    assert "文笔量化审计" not in gaps


def test_fill_empty_dimensions_insufficient_evidence(db, monkeypatch):
    import app.style.rule_induction as ri
    from types import SimpleNamespace

    monkeypatch.setattr(ri, "_dimension_passages", lambda *a, **k: ([], []))
    results = ri.fill_empty_dimensions(
        db, SimpleNamespace(id=0, genre=""), 10, object(), max_dims=1,
    )
    assert results[0]["status"] == "insufficient_evidence"
    assert db.query(StyleRuleCard).filter(
        StyleRuleCard.card_id.like("dim_%")
    ).count() == 0


class _DimProvider:
    """维度补卡：归纳返回一条规则，验证三轮都判「两段都成立」。"""

    def __init__(self):
        self.systems: list[str] = []

    def chat(self, system: str, user: str) -> str:  # noqa: ARG002
        self.systems.append(system)
        if "【A 高共鸣片段】" in user:
            return json.dumps({"rules": [{
                "rule": "人物情绪用身体细节写，每段只留一个身体信号",
                "dim": "人物描写手法",
                "scope": {"scenes": ["小卖部日常"], "beat": ""},
                "evidence": {"high": "高正例", "low": "低负例"},
            }]}, ensure_ascii=False)
        return json.dumps({
            "verdicts": [{"index": 1, "a": True, "b": True, "reason": "成立"}],
        })


def test_fill_empty_dimensions_writes_verified_card(db, monkeypatch):
    import app.style.rule_induction as ri
    from types import SimpleNamespace

    monkeypatch.setattr(
        ri, "_dimension_passages",
        lambda *a, **k: (["高正例段落"], ["低负例段落"]),
    )
    monkeypatch.setattr(
        ri, "_scene_names_for_texts",
        lambda *a, **k: ["小卖部日常"],
    )
    provider = _DimProvider()
    results = ri.fill_empty_dimensions(
        db, SimpleNamespace(id=0, genre=""), 10, provider,
        max_dims=1, max_rules=1,
    )
    assert results[0]["status"] == "written", results
    assert results[0]["passed"] == 1

    card = db.query(StyleRuleCard).filter(
        StyleRuleCard.card_id.like("dim_%")
    ).one()
    assert card.dim == "人物描写手法"
    assert card.status == "active"
    assert card.scope["scenes"] == ["小卖部日常"]
    assert card.source["kind"] == "induced_dimension"
    assert card.source["verification"]["passed"] is True
    # 验证 prompt 按维度聚焦，不是通用「哪段更好」。
    assert any("这些规则都属于「人物描写手法」" in s for s in provider.systems)


class _BeatProvider:
    """节拍提取返回 5 步；验证三轮都判「两段都成立」。"""

    def __init__(self):
        self.systems: list[str] = []

    def chat(self, system: str, user: str) -> str:  # noqa: ARG002
        self.systems.append(system)
        if "不是总结剧情" in system:
            return json.dumps({"节拍序列": [
                {"步骤": "铺垫", "章": 1, "写法": "先用环境细节压一层不安",
                 "证据": "第1章场景：冲突与沉默"},
                {"步骤": "升温", "章": 2, "写法": "对话变短，只留问句",
                 "证据": "第2章场景：冲突与沉默"},
                {"步骤": "爆发", "章": 3, "写法": "用一个动作打断对话",
                 "证据": "第3章场景：冲突与沉默"},
                {"步骤": "余波", "章": 4, "写法": "不写结果，写旁观者的沉默",
                 "证据": "第1章场景：冲突与沉默"},
                {"步骤": "新钩子", "章": 5, "写法": "用一句反常台词收尾",
                 "证据": "第2章场景：冲突与沉默"},
            ]}, ensure_ascii=False)
        return json.dumps({"winner": "A", "reason": "结构更接近"})


def _seed_beat_scenes(db) -> None:
    scenes = []
    for chapter, emotion in enumerate((10, 9, 8, 1, 1, 0), start=1):
        scenes.append({
            "chapter_no": chapter, "start_para": 0, "end_para": 0,
            "preview": f"第{chapter}章场景：冲突与沉默" * 3,
            "chars": 300, "dialogue": 30, "emotion": emotion,
            "boundary_reason": "章尾",
        })
    db.add(NovelStoryMap(
        novel_id=10, version=1,
        payload={"scenes": scenes, "chapters": [], "beats": []},
    ))
    db.commit()


def test_fill_beat_cards_writes_steps(db):
    from types import SimpleNamespace

    from app.style.rule_induction import fill_beat_cards

    _seed_beat_scenes(db)
    provider = _BeatProvider()
    result = fill_beat_cards(
        db, SimpleNamespace(id=0, genre=""), 10, provider, force=True,
    )
    assert result["status"] == "written", result
    assert result["written"] == 5
    assert result["passed"] == 5

    cards = db.query(StyleRuleCard).filter(
        StyleRuleCard.card_id.like("beat_%")
    ).all()
    assert len(cards) == 5
    assert {card.dim for card in cards} == {"节拍序列"}
    assert {card.scope["beat"] for card in cards} == {
        "铺垫", "升温", "爆发", "余波", "新钩子",
    }
    assert all(card.status == "active" for card in cards)
    assert all(card.source["kind"] == "induced_beat" for card in cards)
    # 节拍按整组序列验证，不是逐条字面验证。
    assert any("哪一段更符合这个节拍结构" in s for s in provider.systems)


class _BeatRewriteProvider(_BeatProvider):
    """第一次给概括写法，重写时才给具体写法。"""

    def chat(self, system: str, user: str) -> str:  # noqa: ARG002
        self.systems.append(system)
        if "不是总结剧情" in system:
            return json.dumps({"节拍序列": [
                {"步骤": "铺垫", "章": 1, "写法": "通过对话暗示情绪波动",
                 "证据": "第1章场景：冲突与沉默"},
                {"步骤": "爆发", "章": 2, "写法": "用心理描写表达情感影响",
                 "证据": "第2章场景：冲突与沉默"},
            ]}, ensure_ascii=False)
        if "硬性要求" in system:
            return json.dumps({"节拍序列": [
                {"步骤": "铺垫", "写法": "先写环境声（灯响、门缝），再写人物停顿，不直接说危险"},
                {"步骤": "爆发", "写法": "用一个动作打断对话，短句收束，不写眼泪"},
            ]}, ensure_ascii=False)
        return json.dumps({"winner": "A", "reason": "结构更接近"})


def test_fill_beat_cards_rewrites_vague_methods(db):
    from types import SimpleNamespace

    from app.style.rule_induction import fill_beat_cards

    _seed_beat_scenes(db)
    provider = _BeatRewriteProvider()
    result = fill_beat_cards(
        db, SimpleNamespace(id=0, genre=""), 10, provider,
        force=True, rewrite_provider=provider,
    )
    assert result["status"] == "written", result
    assert result["rewritten"] is True
    texts = [
        card.text for card in db.query(StyleRuleCard).filter(
            StyleRuleCard.card_id.like("beat_%")
        ).all()
    ]
    assert any("环境声" in text for text in texts)
    assert any("动作打断" in text for text in texts)
    assert not any("通过" in text or "表达" in text for text in texts)


def test_fill_beat_cards_skips_when_not_gap(db):
    from types import SimpleNamespace

    from app.style.rule_induction import fill_beat_cards

    _seed_beat_scenes(db)
    db.add_all([
        StyleRuleCard(
            project_id=0, card_id=f"beat_existing_{i}", dim="节拍序列",
            text=f"铺垫：已有节拍规则 {i}", scope={"scenes": [], "beat": "铺垫"},
            source={"kind": "induced_beat", "novel_id": 10}, status="active",
        )
        for i in range(2)
    ])
    db.commit()
    result = fill_beat_cards(
        db, SimpleNamespace(id=0, genre=""), 10, _BeatProvider(),
    )
    assert result["status"] == "not_needed"


def test_retrieve_cards_prefers_matching_beat(db):
    from app.models import Project
    from app.style.rule_cards import retrieve_cards

    project = Project(title="节拍检索", reference_novel_ids=[10])
    db.add(project)
    db.flush()
    db.add_all([
        StyleRuleCard(
            project_id=0, card_id="beat_hit", dim="节拍序列",
            text="测试节拍规则", scope={"scenes": [], "beat": "爆发"},
            source={"kind": "induced_beat", "novel_id": 10}, status="active",
        ),
        StyleRuleCard(
            project_id=0, card_id="beat_miss", dim="节拍序列",
            text="测试节拍规则", scope={"scenes": [], "beat": "铺垫"},
            source={"kind": "induced_beat", "novel_id": 10}, status="active",
        ),
    ])
    db.flush()
    cards = retrieve_cards(db, project.id, "爆发 冲突升级", k=2)
    assert cards and cards[0].card_id == "beat_hit"
