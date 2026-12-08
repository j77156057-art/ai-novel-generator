"""角色卡 / 全书摘要 / 流派方法包提卡（2026-12-09 收敛剩余隐藏页）。

守四件事：

1. 角色卡：整张卡经 `normalize_card` 规整后才进 body，空卡直接说明原因；
2. 全书摘要：本项目只有一本参考语料时可自动选中，模式/压缩比不合法直接拒绝；
3. 方法包：保存前先跑写入侧同一份校验，不合规的包不提必然 400 的卡；
4. 方法包启停 / 删除：未知 id 直接拒绝，删除进破坏性集合。
"""

from __future__ import annotations

import pytest

from app.agents.registry import invoke_tool
from app.db import Base, SessionLocal, engine
from app.methods import custom
from app.models import Project, RawNovel


@pytest.fixture(autouse=True)
def _clean_state():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


def _project(db, **extra) -> Project:
    proj = Project(
        title="剩余资产测试",
        target_length=5000,
        mode="quick",
        status="created",
        generation_length=3000,
        premise="一个雨夜的悬疑故事。",
        **extra,
    )
    db.add(proj)
    db.commit()
    db.refresh(proj)
    return proj


def _novel(db) -> RawNovel:
    novel = RawNovel(title="参考样书", author="佚名", status="imported")
    db.add(novel)
    db.commit()
    db.refresh(novel)
    return novel


def _propose(db, project_id: int, key: str, params: dict | None = None) -> dict:
    return invoke_tool(
        "propose_operation", db=db, project_id=project_id,
        action_key=key, params=params or {},
    )


def _valid_pack() -> dict:
    return {
        "title": "种田流",
        "match": ["种田", "薄田"],
        "sections": {
            "核心循环": "主角靠一块薄田起家，每章都要有可量化的小收成，"
                        "再引出新的缺口与投入，禁止连续三章没有实际产出。",
            "爽点节奏": "每三章安排一次邻里冲突，每十章给一次乡镇级机会，"
                        "收获必须当场兑现，不能只许诺到后文。",
            "常见雷点": "不要一上来就家财万贯；不要用旁白代替劳作细节；"
                        "不要让配角只会惊叹主角厉害，必须给出具体反应。",
        },
        "moments": {"draft": ["核心循环", "爽点节奏"], "outline": ["常见雷点"]},
    }


def test_character_card_save_normalizes_card():
    db = SessionLocal()
    try:
        proj = _project(db, plot_bible={
            "characters": [{"name": "陈默", "role": "主角", "motivation": "活下去"}],
        })
        res = _propose(db, proj.id, "character_card_save", {
            "name": "陈默",
            "card": {
                "身份": {"性别": "男", "身份职业": "外卖员"},
                "能力": {"武器": ["断刀"], "功法": "换气"},
            },
        })
    finally:
        db.close()

    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "character_card_save"
    assert card["method"] == "POST"
    assert card["endpoint"] == f"/api/projects/{proj.id}/character-cards"
    assert card["body"]["name"] == "陈默"
    assert card["body"]["card"]["身份"]["身份职业"] == "外卖员"
    assert card["body"]["card"]["能力"]["武器"][0]["名称"] == "断刀"
    assert card["detail"]["exists"] is True


def test_character_card_save_rejects_empty_card():
    db = SessionLocal()
    try:
        proj = _project(db)
        res = _propose(db, proj.id, "character_card_save", {
            "name": "陈默", "card": {"未知分组": "x"},
        })
    finally:
        db.close()
    assert res["ok"] is False
    assert "没有可写入的字段" in res["note"]


def test_book_digest_start_uses_single_reference_novel():
    db = SessionLocal()
    try:
        novel = _novel(db)
        proj = _project(db, reference_novel_ids=[novel.id])
        res = _propose(db, proj.id, "book_digest_start", {})
    finally:
        db.close()

    assert res["ok"] is True, res
    card = res["pending_action"]
    assert card["kind"] == "book_digest_start"
    assert card["method"] == "POST"
    assert card["endpoint"] == f"/api/projects/{proj.id}/digests"
    assert card["body"]["novel_id"] == novel.id
    assert card["body"]["mode"] == "auto"
    assert card["body"]["target_ratio"] == 10.0


def test_book_digest_start_rejects_bad_input():
    db = SessionLocal()
    try:
        novel = _novel(db)
        proj = _project(db, reference_novel_ids=[novel.id])
        missing = _propose(db, proj.id, "book_digest_start", {"novel_id": 999999})
        bad_mode = _propose(db, proj.id, "book_digest_start", {
            "novel_id": novel.id, "mode": "turbo",
        })
        bad_ratio = _propose(db, proj.id, "book_digest_start", {
            "novel_id": novel.id, "target_ratio": 0,
        })
    finally:
        db.close()

    assert missing["ok"] is False
    assert "不存在" in missing["note"]
    assert bad_mode["ok"] is False
    assert "auto" in bad_mode["note"]
    assert bad_ratio["ok"] is False
    assert "1~100" in bad_ratio["note"]


def test_genre_pack_save_validates_before_card():
    db = SessionLocal()
    try:
        proj = _project(db)
        ok = _propose(db, proj.id, "genre_pack_save", {"pack": _valid_pack()})
        bad = _propose(db, proj.id, "genre_pack_save", {
            "pack": {"title": "空包", "sections": {}},
        })
    finally:
        db.close()

    assert ok["ok"] is True, ok
    card = ok["pending_action"]
    assert card["kind"] == "genre_pack_save"
    assert card["method"] == "POST"
    assert card["endpoint"] == "/api/genre-packs"
    assert card["body"]["status"] == "active"
    assert card["body"]["pack"]["title"] == "种田流"
    assert set(card["body"]["pack"]["sections"]) == {"核心循环", "爽点节奏", "常见雷点"}

    assert bad["ok"] is False
    assert "校验" in bad["note"]


def test_genre_pack_toggle_and_delete():
    db = SessionLocal()
    try:
        proj = _project(db)
        custom.save(db, {"id": "zhongtian", **_valid_pack()}, status="disabled")
        toggled = _propose(db, proj.id, "genre_pack_toggle", {
            "pack_id": "zhongtian", "status": "active",
        })
        removed = _propose(db, proj.id, "genre_pack_delete", {
            "pack_id": "zhongtian",
        })
        unknown = _propose(db, proj.id, "genre_pack_toggle", {
            "pack_id": "not-exist", "status": "active",
        })
    finally:
        db.close()

    assert toggled["ok"] is True, toggled
    toggle = toggled["pending_action"]
    assert toggle["kind"] == "genre_pack_toggle"
    assert toggle["method"] == "PATCH"
    assert toggle["endpoint"] == "/api/genre-packs/zhongtian"
    assert toggle["body"] == {"status": "active"}
    assert toggle["detail"]["old_status"] == "disabled"

    assert removed["ok"] is True, removed
    delete = removed["pending_action"]
    assert delete["method"] == "DELETE"
    assert delete["detail"]["destructive"] is True
    assert delete["detail"]["confirm_phrase"]

    assert unknown["ok"] is False
    assert "不存在" in unknown["note"]
