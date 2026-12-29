"""章纲写端点的路由级测试：内存 SQLite + 假 provider，不跑生成、不写生产库。

跑法：项目根 `python -m pytest backend/tests/test_chapter_outline_api.py -q`。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.generation.planning import source_fingerprint
from app.models import Generation, Project
from app.routers.chapter_outline import (
    ChapterOutlineApply,
    ChapterOutlineDraft,
    ChapterOutlineEntryIn,
    ChapterOutlinePut,
    apply_chapter_outline,
    delete_chapter_outline,
    draft_chapter_outline,
    list_chapter_outline,
    put_chapter_outline,
)

PREMISE = "医院值班室的金属托盘里放着一把镊子和几卷纱布。"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _seed(db, *, outline_len: int = 40, written: int = 43) -> Project:
    project = Project(
        title="测试项目",
        outline=[f"第{i}章：内容{i}" for i in range(1, outline_len + 1)],
        premise=PREMISE,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    for chapter in range(1, written + 1):
        db.add(Generation(
            project_id=project.id,
            segment_no=chapter,
            chapter_range=f"第{chapter}章",
            text="正文",
        ))
    db.commit()
    db.refresh(project)
    return project


def _put(entry="第44章《夜审》：晚上10点，林川在值班室拿起镊子。", **overrides):
    data = {
        "entry": entry,
        "expected_fingerprint": overrides.pop("expected_fingerprint"),
        "confirm": overrides.pop("confirm", True),
    }
    return ChapterOutlinePut(**data)


# ── GET 区间查看 ────────────────────────────────────────────────────────


def test_list_marks_missing_and_beyond_end_explicitly(db):
    project = _seed(db)
    result = list_chapter_outline(project.id, from_chapter=1, to_chapter=44, db=db)

    assert result["outline_len"] == 40
    assert result["written_chapters"] == 43
    assert result["missing_chapters"] == [41, 42, 43, 44]
    first_missing = next(e for e in result["entries"] if e["chapter"] == 41)
    assert first_missing == {
        "chapter": 41, "entry": None, "status": "missing",
        "written": True, "node_id": None, "node_range": None,
    }
    assert result["source_fingerprint"]
    assert "node_mapping:no_timeline" in result["skipped_checks"]
    assert any(c["rule"] == "outline_coverage" and c["status"] == "failed"
               for c in result["checks"])


def test_short_project_has_no_chapters(db):
    """短篇按整篇一段写：读接口返回空区间，写接口 409，不凭空造第 1 章。"""
    project = Project(title="短篇", outline=[], premise=PREMISE, work_type="short")
    db.add(project)
    db.commit()
    db.refresh(project)
    db.add(Generation(project_id=project.id, segment_no=1,
                      chapter_range="段1", text="正文"))
    db.commit()

    result = list_chapter_outline(project.id, from_chapter=1, to_chapter=1, db=db)
    assert result["entries"] == []
    assert result["outline_len"] == 0
    assert result["written_chapters"] == 0
    assert result["missing_chapters"] == []
    assert result["checks"] == [{"rule": "outline_coverage",
                                 "status": "skipped", "reason": "short_work"}]

    with pytest.raises(HTTPException) as exc:
        put_chapter_outline(
            project.id, 1,
            _put(expected_fingerprint=source_fingerprint(project)), db=db,
        )
    assert exc.value.status_code == 409


def test_list_maps_saved_node_windows(db):
    project = _seed(db)
    project.plot_timeline = {"nodes": {
        "n1": {"id": "n1", "chapter_start": 1, "chapter_end": 20,
               "title": "开局", "entry_condition": "", "exit_condition": ""},
        "n2": {"id": "n2", "chapter_start": 21, "chapter_end": 44,
               "title": "后段", "entry_condition": "", "exit_condition": ""},
    }}
    db.commit()

    result = list_chapter_outline(project.id, from_chapter=41, to_chapter=41, db=db)
    assert result["entries"][0]["node_id"] == "n2"
    assert result["entries"][0]["node_range"] == [21, 44]
    assert "node_mapping:no_timeline" not in result["skipped_checks"]


# ── 单章保存 ────────────────────────────────────────────────────────────


def test_put_extends_outline_and_reports_auto_filled(db):
    project = _seed(db)
    fingerprint = source_fingerprint(project)

    result = put_chapter_outline(
        project.id, 44, _put(expected_fingerprint=fingerprint), db=db,
    )
    assert result["entry"]["status"] == "confirmed"
    assert result["auto_filled_missing"] == [41, 42, 43]
    assert result["changed"] == [44]
    assert result["source_fingerprint"] != fingerprint

    db.refresh(project)
    assert len(project.outline) == 44
    assert project.outline[40:43] == ["", "", ""]
    assert "第44章" in project.outline[43]


def test_put_rejects_stale_fingerprint(db):
    project = _seed(db)
    with pytest.raises(HTTPException) as exc:
        put_chapter_outline(
            project.id, 44, _put(expected_fingerprint="stale"), db=db,
        )
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "stale"


def test_put_requires_explicit_confirm(db):
    project = _seed(db)
    with pytest.raises(HTTPException) as exc:
        put_chapter_outline(
            project.id, 44,
            _put(expected_fingerprint=source_fingerprint(project), confirm=False),
            db=db,
        )
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "confirm_required"


def test_put_empty_entry_is_422_with_report(db):
    project = _seed(db)
    with pytest.raises(HTTPException) as exc:
        put_chapter_outline(
            project.id, 44,
            _put(entry="   ", expected_fingerprint=source_fingerprint(project)),
            db=db,
        )
    assert exc.value.status_code == 422
    report = exc.value.detail["report"]
    assert any(e["code"] == "empty_entry" for e in report["errors"])


def test_put_quoted_unknown_term_is_422_with_position(db):
    project = _seed(db)
    with pytest.raises(HTTPException) as exc:
        put_chapter_outline(
            project.id, 44,
            _put(entry="第44章：他拿起「录音笔」，走进值班室。",
                 expected_fingerprint=source_fingerprint(project)),
            db=db,
        )
    assert exc.value.status_code == 422
    error = next(e for e in exc.value.detail["report"]["errors"]
                 if e["code"] == "authority_quoted_term_unknown")
    assert error["term"] == "录音笔"
    assert "录音笔" in error["position"]["snippet"]


def test_put_written_chapter_returns_warning(db):
    project = _seed(db)
    result = put_chapter_outline(
        project.id, 30,
        _put(entry="第30章：晚上9点，林川在值班室拿起镊子。",
             expected_fingerprint=source_fingerprint(project)),
        db=db,
    )
    assert any(w["code"] == "written_chapter_edit"
               for w in result["validation"]["warnings"])


# ── 区间保存 ────────────────────────────────────────────────────────────


def _apply_body(project, *, entries, reset=False):
    return ChapterOutlineApply(
        from_chapter=44, to_chapter=45,
        entries=[ChapterOutlineEntryIn(**item) for item in entries],
        expected_fingerprint=source_fingerprint(project),
        confirm=True, reset_timeline=reset,
    )


def test_apply_writes_two_chapters(db):
    project = _seed(db)
    body = _apply_body(project, entries=[
        {"chapter": 44, "entry": "第44章：晚上10点，林川在值班室拿起镊子。"},
        {"chapter": 45, "entry": "第45章：第二天早上7点，林川离开值班室。"},
    ])
    result = apply_chapter_outline(project.id, body, db=db)
    assert result["changed"] == [44, 45]
    assert result["auto_filled_missing"] == [41, 42, 43]
    assert result["validation"]["ok"] is True

    db.refresh(project)
    assert len(project.outline) == 45


def test_apply_gap_is_422(db):
    project = _seed(db)
    body = _apply_body(project, entries=[
        {"chapter": 44, "entry": "第44章：晚上10点，林川在值班室拿起镊子。"},
    ])
    with pytest.raises(HTTPException) as exc:
        apply_chapter_outline(project.id, body, db=db)
    assert exc.value.status_code == 422
    gap = next(e for e in exc.value.detail["report"]["errors"]
               if e["code"] == "chapter_gap")
    assert gap["chapters"] == [45]


def test_apply_reset_timeline_is_explicit(db):
    project = _seed(db)
    project.plot_timeline = {"nodes": {"n1": {"chapter_start": 1, "chapter_end": 44}}}
    db.commit()

    body = _apply_body(project, reset=True, entries=[
        {"chapter": 44, "entry": "第44章：晚上10点，林川在值班室拿起镊子。"},
        {"chapter": 45, "entry": "第45章：第二天早上7点，林川离开值班室。"},
    ])
    result = apply_chapter_outline(project.id, body, db=db)
    assert result["timeline_impact"]["reset_timeline"] is True
    db.refresh(project)
    assert project.plot_timeline is None


def test_apply_without_reset_keeps_timeline(db):
    project = _seed(db)
    project.plot_timeline = {"nodes": {"n1": {"chapter_start": 1, "chapter_end": 44}}}
    db.commit()

    body = _apply_body(project, entries=[
        {"chapter": 44, "entry": "第44章：晚上10点，林川在值班室拿起镊子。"},
        {"chapter": 45, "entry": "第45章：第二天早上7点，林川离开值班室。"},
    ])
    result = apply_chapter_outline(project.id, body, db=db)
    assert result["timeline_impact"]["reset_timeline"] is False
    assert result["timeline_impact"]["node_content_stale"] is True
    db.refresh(project)
    assert project.plot_timeline is not None


# ── 显式缺失 ────────────────────────────────────────────────────────────


def test_delete_marks_chapter_missing(db):
    project = _seed(db)
    result = delete_chapter_outline(
        project.id, 30, expected_fingerprint=source_fingerprint(project), db=db,
    )
    assert result["entry"]["status"] == "missing"
    assert result["changed"] == [30]
    # 删除是「显式允许缺省」，不该回执一条校验失败；跳过的检查要看得见。
    assert result["validation"]["ok"] is True
    assert "time_window:no_entry" in result["validation"]["skipped_checks"]
    db.refresh(project)
    assert project.outline[29] == ""


def test_delete_out_of_range_is_422(db):
    project = _seed(db)
    with pytest.raises(HTTPException) as exc:
        delete_chapter_outline(
            project.id, 99, expected_fingerprint=source_fingerprint(project), db=db,
        )
    assert exc.value.status_code == 422


# ── AI 起草（不落库） ───────────────────────────────────────────────────


class _FakeProvider:
    def __init__(self, reply: str):
        self.reply = reply

    def chat(self, system: str, user: str) -> str:
        return self.reply


_DRAFT_REPLY = (
    '{"entries":["第44章《夜审》：晚上10点，林川在值班室拿起镊子。",'
    '"第45章《清晨》：第二天早上7点，林川离开值班室。"]}'
)


def test_draft_does_not_write_and_can_be_applied(db, monkeypatch):
    project = _seed(db)
    before = source_fingerprint(project)
    monkeypatch.setattr(
        "app.routers.chapter_outline._provider_or_none",
        lambda: _FakeProvider(_DRAFT_REPLY),
    )

    draft = draft_chapter_outline(
        project.id, ChapterOutlineDraft(from_chapter=44, to_chapter=45), db=db,
    )
    assert draft["status"] == "draft"
    assert draft["apply_requires_confirm"] is True
    assert draft["source_fingerprint"] == before
    assert [e["chapter"] for e in draft["entries"]] == [44, 45]
    db.refresh(project)
    assert len(project.outline) == 40

    apply_body = ChapterOutlineApply(
        from_chapter=44, to_chapter=45,
        entries=[ChapterOutlineEntryIn(**item) for item in draft["entries"]],
        expected_fingerprint=draft["source_fingerprint"],
        confirm=True,
    )
    applied = apply_chapter_outline(project.id, apply_body, db=db)
    assert applied["validation"]["ok"] is True
    db.refresh(project)
    assert len(project.outline) == 45


def test_draft_without_channel_is_503(db, monkeypatch):
    """真实构造路径：没有可用渠道时 503，不允许模板兜底产出章纲。

    不 fake `_provider_or_none`：把 settings 置成「local + 全部 key 为空」后调
    `get_llm_provider()`，走的就是线上同一条 `_build_channel_provider` 分支，
    拿到的必须是 `LocalFallbackLLMProvider`。
    """
    from app.config import settings
    from app.llm import provider as llm_provider_mod

    project = _seed(db)
    monkeypatch.setattr(settings, "llm_provider", "local")
    for key in (
        "zhipu_api_key",
        "openrouter_api_key",
        "siliconflow_api_key",
        "minimax_api_key",
        "openai_api_key",
        "dashscope_api_key",
    ):
        monkeypatch.setattr(settings, key, "")
    monkeypatch.setattr(llm_provider_mod, "_PROVIDER", None)

    provider = llm_provider_mod.get_llm_provider()
    assert isinstance(provider, llm_provider_mod.LocalFallbackLLMProvider)

    with pytest.raises(HTTPException) as exc:
        draft_chapter_outline(
            project.id, ChapterOutlineDraft(from_chapter=44, to_chapter=45), db=db,
        )
    assert exc.value.status_code == 503
    assert "模型设置" in exc.value.detail
    assert "不会用来起草章纲" in exc.value.detail


def test_draft_range_too_large_is_422(db, monkeypatch):
    project = _seed(db)
    monkeypatch.setattr(
        "app.routers.chapter_outline._provider_or_none",
        lambda: _FakeProvider(_DRAFT_REPLY),
    )
    with pytest.raises(HTTPException) as exc:
        draft_chapter_outline(
            project.id, ChapterOutlineDraft(from_chapter=44, to_chapter=70), db=db,
        )
    assert exc.value.status_code == 422


def test_draft_parse_failure_is_502(db, monkeypatch):
    project = _seed(db)
    monkeypatch.setattr(
        "app.routers.chapter_outline._provider_or_none",
        lambda: _FakeProvider("不是 JSON"),
    )
    # 三次重试之间会 sleep；测试里去掉等待（planning 在函数内 import time，
    # 只能打在标准库模块属性上）。
    monkeypatch.setattr("time.sleep", lambda *_: None)
    with pytest.raises(HTTPException) as exc:
        draft_chapter_outline(
            project.id, ChapterOutlineDraft(from_chapter=44, to_chapter=45), db=db,
        )
    assert exc.value.status_code == 502
    assert exc.value.detail["error"] == "draft_failed"


# ── 副本注入与圣经压缩 ──────────────────────────────────────────────────


class _CapturingProvider:
    """记录收到的 user 提示，便于断言注入了什么。"""

    def __init__(self, reply: str):
        self.reply = reply
        self.user = ""

    def chat(self, system: str, user: str) -> str:
        self.user = user
        return self.reply


def _seed_with_dungeons(db) -> Project:
    project = _seed(db)
    project.plot_bible = {
        "synopsis": "记者进入回魂旅馆调查旧案。",
        "characters": [{"name": "陈砚", "role": "记者"}],
        "dungeons": [
            {"seq": 1, "title": "一楼·红伞案", "background": "旧旅馆一层",
             "rules": ["零点后只留在有光区域"], "chapter_from": 1, "chapter_to": 6},
            {"seq": 2, "title": "二楼·缺席的新郎", "background": "婚礼现场",
             "rules": ["不要回应敲门"], "chapter_from": 8, "chapter_to": 14},
        ],
    }
    db.commit()
    db.refresh(project)
    return project


def test_draft_injects_covering_dungeon(db, monkeypatch):
    """排纲必须知道本次区间落在哪个副本里，否则副本内容会排串。"""
    project = _seed_with_dungeons(db)
    provider = _CapturingProvider(_DRAFT_REPLY)
    monkeypatch.setattr(
        "app.routers.chapter_outline._provider_or_none", lambda: provider,
    )
    draft_chapter_outline(
        project.id, ChapterOutlineDraft(from_chapter=44, to_chapter=45), db=db,
    )
    # 44–45 章不在任何副本区间内（副本只到 14 章）：不硬塞副本。
    assert "副本结构" not in provider.user


def test_draft_injects_dungeon_when_range_covers(db, monkeypatch):
    project = _seed_with_dungeons(db)
    provider = _CapturingProvider(
        '{"entries":["第3章《夜审》：陈砚在一楼查登记簿。",'
        '"第4章《红伞》：他找到那把伞。"]}'
    )
    monkeypatch.setattr(
        "app.routers.chapter_outline._provider_or_none", lambda: provider,
    )
    draft_chapter_outline(
        project.id, ChapterOutlineDraft(from_chapter=3, to_chapter=4), db=db,
    )
    assert "副本结构" in provider.user
    assert "一楼·红伞案" in provider.user
    assert "第1–6章" in provider.user
    # 区间外的副本不该出现
    assert "二楼·缺席的新郎" not in provider.user


def test_draft_bible_is_valid_json_when_oversize(db, monkeypatch):
    """圣经超长时提示里的圣经段必须是合法 JSON，不能断在字符串中间。

    副本不在圣经段里（由副本块按区间单独注入），所以这里只断言 JSON 可解析
    且角色等字段还在。
    """
    import json as _json

    project = _seed(db)
    project.plot_bible = {
        "synopsis": "梗概" * 800,
        "characters": [{"name": f"角色{i}", "role": "配角"} for i in range(30)],
        "dungeons": [
            {"seq": i, "title": f"副本{i}", "background": "背景" * 80,
             "chapter_from": i * 8 - 7, "chapter_to": i * 8}
            for i in range(1, 6)
        ],
    }
    db.commit()
    db.refresh(project)
    provider = _CapturingProvider(_DRAFT_REPLY)
    monkeypatch.setattr(
        "app.routers.chapter_outline._provider_or_none", lambda: provider,
    )
    draft_chapter_outline(
        project.id, ChapterOutlineDraft(from_chapter=44, to_chapter=45), db=db,
    )
    line = next(
        ln for ln in provider.user.splitlines() if ln.startswith("剧情圣经：")
    )
    payload = line[len("剧情圣经："):]
    data = _json.loads(payload)  # 不抛异常即通过
    assert data.get("characters"), "角色必须保留"
    assert "dungeons" not in data, "副本由副本块单独注入，不在圣经段里重复"


def test_draft_bible_excludes_dungeons(db, monkeypatch):
    """副本只由副本块注入一次，圣经段里不重复——否则后续副本规则会提前泄露。"""
    import json as _json

    project = _seed_with_dungeons(db)
    provider = _CapturingProvider(
        '{"entries":["第3章《夜审》：陈砚在一楼查登记簿。",'
        '"第4章《红伞》：他找到那把伞。"]}'
    )
    monkeypatch.setattr(
        "app.routers.chapter_outline._provider_or_none", lambda: provider,
    )
    draft_chapter_outline(
        project.id, ChapterOutlineDraft(from_chapter=3, to_chapter=4), db=db,
    )
    line = next(
        ln for ln in provider.user.splitlines() if ln.startswith("剧情圣经：")
    )
    data = _json.loads(line[len("剧情圣经："):])
    assert "dungeons" not in data
    # 副本块里只有区间内的那个
    assert provider.user.count("一楼·红伞案") == 1
    assert "二楼·缺席的新郎" not in provider.user


def test_draft_injects_written_facts_and_time_progression(db, monkeypatch):
    """章纲起草必须看到已写正文最后一章的事实/时间，不能重开已交的钱或倒时间。"""
    project = _seed(db)
    last = (
        db.query(Generation)
        .filter_by(project_id=project.id, segment_no=43)
        .one()
    )
    last.text = "晚上九点，陈默把八万押金交齐，余额只剩三百二。"
    db.commit()
    provider = _CapturingProvider(_DRAFT_REPLY)
    monkeypatch.setattr(
        "app.routers.chapter_outline._provider_or_none", lambda: provider,
    )
    draft_chapter_outline(
        project.id, ChapterOutlineDraft(from_chapter=44, to_chapter=45), db=db,
    )
    assert "已写正文的连续性硬事实与时间推进" in provider.user
    assert "已写正文最后一章结尾（第43章" in provider.user
    assert "八万押金交齐" in provider.user
    assert "时间必须顺承最后一章结尾" in provider.user
