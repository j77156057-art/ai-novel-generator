# -*- coding: utf-8 -*-
"""人物声纹卡：抽台词、映射项目人物、渲染防泄漏。

跑法（backend 目录）：`python -m pytest tests/test_voice_cards.py -q`
只用内存 SQLite，不写生产库；LLM 用假 provider，不调模型。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import NovelChunk, Project, StyleVoiceCard
from app.style.voice_cards import (
    build_voice_cards_for_novel,
    list_voice_cards,
    render_voice_block_for_project,
)

TEXT = """第一章
林川说：“我不去。”
林川说：“你管我？”
林川说：“我太忙了！”
林川说：“我这么差劲？”
林川说：“松开，我不卖了。”
林川说：“我无所谓。”
林川说：“你走你的。”
林川说：“别问了。”
苏晚说：“你为什么不去？”
苏晚说：“那我等你。”
苏晚说：“什么颜色？”
苏晚说：“我打死你！”
苏晚说：“你怕不怕？”
苏晚说：“我陪你去。”
苏晚说：“真的吗？”
苏晚说：“你别走。”
外婆说：“饭要凉了。”
外婆说：“站住。”
外婆说：“你给我站住！”
外婆说：“你偷了多少？”
外婆说：“谁说的。”
外婆说：“我有的，但我不给你。”
外婆说：“快点吃。”
外婆说：“下雪了。”
"""

LABELS = {
    "characters": [
        {
            "name": "林川", "gender": "男", "age_band": "少年", "role": "主角",
            "habits": "句子短，爱用反问，语气直白",
            "samples": ["我太忙了！", "我这么差劲？"],
        },
        {
            "name": "苏晚", "gender": "女", "age_band": "少年", "role": "女主",
            "habits": "语气软，常追问，句子短",
            "samples": ["你为什么不去？", "什么颜色？"],
        },
        {
            "name": "外婆", "gender": "女", "age_band": "老年", "role": "长辈",
            "habits": "命令句多，句子短促",
            "samples": ["你给我站住！", "你偷了多少？"],
        },
    ]
}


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


def _seed_novel(db) -> int:
    novel_id = 1
    # 单个 chunk：`_merge_group` 按 1200 字窗口 + 200 字 overlap 设计，
    # 拆成一行一个 chunk 会把第二行之后全当 overlap 丢掉。
    db.add(NovelChunk(
        novel_id=novel_id, chapter_no=1, idx=0, text=TEXT,
    ))
    db.commit()
    return novel_id


def _project(db, novel_id: int) -> Project:
    project = Project(
        title="声纹测试",
        reference_novel_ids=[novel_id],
        plot_bible={
            "characters": [
                {"name": "程野", "role": "十九岁，主角，高考落榜", "性别": "男"},
                {"name": "许南", "role": "十九岁，女主角，邻居", "性别": "女"},
                {"name": "外婆", "role": "七十岁，外婆，小卖部老板", "性别": "女"},
            ]
        },
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def test_build_and_map(db):
    novel_id = _seed_novel(db)
    project = _project(db, novel_id)

    result = build_voice_cards_for_novel(
        db, novel_id, force=True, provider=_FakeProvider(LABELS),
    )
    assert result["cards"] == 3
    cards = db.query(StyleVoiceCard).all()
    assert {card.name for card in cards} == {"林川", "苏晚", "外婆"}
    lin = next(card for card in cards if card.name == "林川")
    assert lin.gender == "男"
    assert lin.age_band == "少年"
    assert lin.role == "主角"
    assert lin.habits.startswith("句子短")
    assert len(lin.lines) >= 5
    # LLM 挑的样本排在最前。
    assert lin.lines[0]["text"] == "我太忙了！"

    block = render_voice_block_for_project(db, project)
    assert "程野" in block
    assert "许南" in block
    assert "外婆" in block
    # 参考书的人名不能进提示词。
    assert "林川" not in block
    assert "苏晚" not in block
    # 参考书台词里的样本可以进，但只借语气。
    assert "我太忙了！" in block


def test_character_map_forces_pairing(db):
    """手动映射优先于自动打分：项目角色可绑到性别/年龄都不同的参考角色。"""
    novel_id = _seed_novel(db)
    project = _project(db, novel_id)
    build_voice_cards_for_novel(
        db, novel_id, force=True, provider=_FakeProvider(LABELS),
    )
    project.character_map = {"程野": "苏晚", "许南": "林川"}
    db.commit()
    block = render_voice_block_for_project(db, project)
    # 强制配对要在块里标出来，且用参考角色的写法（不是自动配对的那一对）。
    assert "对应参考角色：苏晚" in block
    assert "对应参考角色：林川" in block
    cheng_line = next(line for line in block.splitlines()
                      if line.startswith("- 程野"))
    assert "语气软，常追问" in cheng_line      # 苏晚的习惯
    # 参考书人名仍然不能进提示词（去掉「对应参考角色」标注后再查）。
    import re
    stripped = re.sub(r"对应参考角色：[^，）]*", "", block)
    assert "林川" not in stripped and "苏晚" not in stripped


def test_idempotent_build(db):
    novel_id = _seed_novel(db)
    first = build_voice_cards_for_novel(
        db, novel_id, force=True, provider=_FakeProvider(LABELS),
    )
    second = build_voice_cards_for_novel(db, novel_id)
    assert first["cards"] == 3
    assert second["built"] is False
    assert second["cards"] == 3


def test_disable_switch(db, monkeypatch):
    novel_id = _seed_novel(db)
    project = _project(db, novel_id)
    build_voice_cards_for_novel(
        db, novel_id, force=True, provider=_FakeProvider(LABELS),
    )
    monkeypatch.setenv("DISABLE_VOICE_CARDS", "1")
    assert render_voice_block_for_project(db, project) == ""


def test_list_cards(db):
    novel_id = _seed_novel(db)
    project = _project(db, novel_id)
    build_voice_cards_for_novel(
        db, novel_id, force=True, provider=_FakeProvider(LABELS),
    )
    rows = list_voice_cards(db, project)
    assert len(rows) == 3
    assert rows[0]["line_count"] >= 5


def test_engine_injection_switch(db, monkeypatch):
    """引擎注入点：有卡时进块，开关打开时整块消失。"""
    from app.generation.engine import _voice_card_block

    novel_id = _seed_novel(db)
    project = _project(db, novel_id)
    build_voice_cards_for_novel(
        db, novel_id, force=True, provider=_FakeProvider(LABELS),
    )
    monkeypatch.delenv("DISABLE_VOICE_CARDS", raising=False)
    assert "【人物声纹" in _voice_card_block(db, project, "第1章")
    monkeypatch.setenv("DISABLE_VOICE_CARDS", "1")
    assert _voice_card_block(db, project, "第1章") == ""


def _seed_reference_card(db, novel_id: int, name: str = "刘十三") -> None:
    db.add(StyleVoiceCard(
        novel_id=novel_id,
        card_id="voice_test_lin",
        name=name,
        role="主角",
        gender="男",
        age_band="少年",
        habits="句子偏短，爱用反问",
        voice={
            "avg_len": 10.0,
            "short_ratio": 0.7,
            "question_ratio": 0.3,
            "exclaim_ratio": 0.0,
        },
        lines=[
            {"text": "我太忙了！", "nouns": []},
            {"text": "我这么差劲？", "nouns": []},
            {"text": "你走你的。", "nouns": []},
            {"text": "我不去。", "nouns": []},
            {"text": "别问了。", "nouns": []},
            {"text": "我无所谓。", "nouns": []},
            {"text": "你管我？", "nouns": []},
            {"text": "松开。", "nouns": []},
        ],
        scope={"aliases": ["刘十三"], "characters": ["刘十三"]},
        status="active",
    ))
    db.commit()


def test_voice_consistency_gate_flags_long_lines(db, monkeypatch):
    """声纹一致性闸门：实际台词明显比参考声纹长/不够短时进弱项。"""
    from app.generation.engine import _dialogue_voice_check

    novel_id = _seed_novel(db)
    project = _project(db, novel_id)
    _seed_reference_card(db, novel_id)
    text = (
        "程野说：“我今天在镇上走了很久，看到很多以前没有见过的东西，"
        "心里有点说不上来的感觉。”\n"
        "程野说：“你先把东西放下，我们慢慢说，不着急这一时半会儿。”\n"
        "程野说：“我不是不想去，只是觉得现在还不是时候，等过几天再说吧。”\n"
    )
    monkeypatch.delenv("DISABLE_VOICE_CARD_CONSISTENCY", raising=False)
    check = _dialogue_voice_check(db, project, text)
    assert "程野" in check["weak"]
    row = check["characters"]["程野"]
    assert "length_long" in row["voice_flags"]
    assert row["deviation"] > 0
    assert any("参考声纹" in reason for reason in check["reasons"])

    monkeypatch.setenv("DISABLE_VOICE_CARD_CONSISTENCY", "1")
    off = _dialogue_voice_check(db, project, text)
    assert off["characters"]["程野"]["voice_flags"] == []
    assert off["deviation"] == 0.0


def test_voice_score_rejects_flag_increase():
    """验收顺序：弱项 → 原因 → flag 数 → 偏差分；flag 变多不能靠偏差分扳回。"""
    from app.generation.engine import _voice_score

    before = {"weak": ["程野"], "reasons": ["a"], "flag_count": 1, "deviation": 0.5}
    after = {"weak": ["程野"], "reasons": ["a"], "flag_count": 2, "deviation": 0.4}
    assert _voice_score(after) > _voice_score(before)
    better = {"weak": ["程野"], "reasons": [], "flag_count": 2, "deviation": 0.4}
    assert _voice_score(better) < _voice_score(before)


def test_build_stores_book_profile(db):
    """建卡时存书级基线 + 整角色全量统计（不是挑出来的样本）。"""
    novel_id = _seed_novel(db)
    result = build_voice_cards_for_novel(
        db, novel_id, force=True, provider=_FakeProvider(LABELS),
    )
    assert result["book"]["source"] == "corpus"
    assert result["book"]["line_count"] >= 20
    card = db.query(StyleVoiceCard).filter_by(name="林川").one()
    assert card.voice["book"]["source"] == "corpus"
    assert card.voice["line_count"] >= len(card.lines)
    assert card.voice["avg_len"] > 0


def test_voice_gate_thresholds_follow_book_profile():
    """书级阈值：短句多的书短句门槛高，问句多的书问句门槛高。"""
    from app.style.voice_cards import DEFAULT_VOICE_GATE, voice_gate_thresholds

    yunbian = voice_gate_thresholds({
        "avg_len": 15.0, "short_ratio": 0.36, "question_ratio": 0.25,
        "exclaim_ratio": 0.12, "avg_len_p25": 13.9, "avg_len_p75": 16.1,
        "line_count": 562,
    })
    qingmei = voice_gate_thresholds({
        "avg_len": 11.4, "short_ratio": 0.48, "question_ratio": 0.32,
        "exclaim_ratio": 0.05, "avg_len_p25": 11.4, "avg_len_p75": 14.1,
        "line_count": 4289,
    })
    niping = voice_gate_thresholds({
        "avg_len": 15.9, "short_ratio": 0.29, "question_ratio": 0.36,
        "exclaim_ratio": 0.07, "avg_len_p25": 16.2, "avg_len_p75": 19.0,
        "line_count": 1434,
    })
    assert qingmei["short_target"] > niping["short_target"]
    assert niping["question_target"] > yunbian["question_target"]
    assert qingmei["long_ratio"] > yunbian["long_ratio"]
    # 云边感叹句基线 12%，门槛不该还是固定的 30%。
    assert yunbian["exclaim_target"] < DEFAULT_VOICE_GATE["exclaim_target"]
    # 没有书级基线时退回云边标定值，老卡行为不变。
    assert voice_gate_thresholds({}) == DEFAULT_VOICE_GATE


def test_voice_gate_uses_book_profile(db, monkeypatch):
    """同一句问句率 30% 的卡：问句基线低的书判偏，基线高的书不判。"""
    from app.generation.engine import _dialogue_voice_check, _voice_deviation
    from app.style.voice_cards import voice_gate_thresholds

    novel_id = _seed_novel(db)
    project = _project(db, novel_id)
    _seed_reference_card(db, novel_id)
    monkeypatch.delenv("DISABLE_VOICE_CARD_CONSISTENCY", raising=False)
    said = ["我今天去镇上。"] * 5
    target = {
        "avg_len": 10.0, "short_ratio": 0.7,
        "question_ratio": 0.3, "exclaim_ratio": 0.0,
    }

    # 默认（云边标定）：问句率 30% 就算特征，实际一句没有 → 判偏
    flags, _, _ = _voice_deviation("程野", said, target)
    assert "no_question" in flags

    # 《你凭什么》式基线：书本身问句 36%，30% 还不算这个角色的特征 → 不判
    book = {
        "avg_len": 15.9, "short_ratio": 0.29, "question_ratio": 0.36,
        "exclaim_ratio": 0.07, "avg_len_p25": 16.2, "avg_len_p75": 19.0,
        "line_count": 1434, "source": "corpus",
    }
    flags, _, _ = _voice_deviation(
        "程野", said, target, voice_gate_thresholds(book)
    )
    assert "no_question" not in flags

    # 引擎按卡上的书级基线取阈值
    card = db.query(StyleVoiceCard).one()
    voice = dict(card.voice)
    voice["book"] = book
    card.voice = voice
    db.commit()

    check = _dialogue_voice_check(db, project, "程野说：“我今天去镇上。”\n" * 5)
    assert check["targets"]["程野"]["gate"]["question_target"] == 0.414
    assert "no_question" not in check["characters"]["程野"]["voice_flags"]


def test_refresh_voice_stats_keeps_card_content(db):
    """老卡补统计：只改 voice 里的统计字段，台词/习惯不动，也不调模型。"""
    from app.style.voice_cards import refresh_voice_card_stats

    novel_id = _seed_novel(db)
    _seed_reference_card(db, novel_id, name="林川")
    card = db.query(StyleVoiceCard).one()
    old_lines = list(card.lines)
    old_habits = card.habits

    result = refresh_voice_card_stats(db, novel_id)
    assert result["updated"] == 1
    assert result["book"]["source"] == "corpus"

    db.refresh(card)
    assert card.lines == old_lines
    assert card.habits == old_habits
    assert card.voice["book"]["source"] == "corpus"
    assert card.voice["line_count"] == 8
    assert card.voice["avg_len"] > 0
