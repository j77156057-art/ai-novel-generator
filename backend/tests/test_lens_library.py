"""书级镜头档案（`StyleNarrativeLens`）：自动生成 / 脱敏 / 动态渲染 / 在线进化。"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import (
    NovelChunk,
    Project,
    RawNovel,
    StyleNarrativeLens,
    StyleVoiceCard,
)
from app.style.lens_library import (
    apply_lens_usage,
    build_lenses_for_novel,
    render_lens_block_for_project,
)

QUOTE = "他把碗往桌上一搁，说了句得嘞。"


class FakeProvider:
    """按 prompt 类型返回模式 / 镜头 JSON（模拟真实模型输出）。"""

    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[str] = []
        self.fail = fail

    def chat(self, system: str, user: str) -> str:
        self.calls.append(system[:20])
        if self.fail:
            raise RuntimeError("model boom")
        # `build_lens_prompt` 的 system 里也出现「写作模式」字样，先判镜头 prompt。
        if "观察角度" in system:
            return json.dumps({"lenses": [{
                "name": "信息差窗口",
                "meta_level": "information",
                "question": "这一章谁先知道、谁后知道？",
                "signals": ["主角收到消息时状态模糊", "读者比主角先看到真相"],
                "patterns": ["错位认知"],
            }]}, ensure_ascii=False)
        if "写作模式" in system:
            return json.dumps({"patterns": [{
                "name": "错位认知",
                "function": "用信息差制造悬念（阿明常这么写）",
                "setup_signals": ["主角半睡半醒时接到消息"],
                "escalation_signals": ["旁人先知道真相"],
                "payoff_signals": ["主角醒来后误解"],
                "examples": ["参考书原句"],
                "evidence": [QUOTE],
            }]}, ensure_ascii=False)
        return "{}"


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


def _seed(db, *, chapters=3) -> RawNovel:
    novel = RawNovel(title="参考书甲", status="ready", content_hash="hash-lens")
    db.add(novel)
    db.flush()
    for i in range(chapters):
        db.add(NovelChunk(
            novel_id=novel.id, chapter_no=i + 1, idx=0,
            text=f"第{i + 1}章：阿明{QUOTE}窗外的风很冷，他揉了揉眼睛。",
        ))
    db.add(StyleVoiceCard(
        novel_id=novel.id, card_id="vc_lens", name="阿明", status="active",
        lines=[{"text": QUOTE}], habits="",
    ))
    db.commit()
    db.refresh(novel)
    return novel


def _payload(db, novel_id: int) -> dict:
    row = db.query(StyleNarrativeLens).filter_by(novel_id=novel_id).one()
    return dict(row.payload or {})


def test_build_lenses_stores_book_payload_and_scrubs_names(db):
    novel = _seed(db)
    provider = FakeProvider()
    out = build_lenses_for_novel(db, novel.id, provider=provider)
    assert out["built"] is True
    assert out["lenses"] == 1 and out["patterns"] == 1
    assert out["calls"] == 4  # 3 章挖模式 + 1 次发现镜头
    payload = _payload(db, novel.id)
    assert payload["strategy"] == "online_evolution_no_offline_verify"
    # 参考书角色名被替换，原文例子不进产物。
    text = json.dumps(payload, ensure_ascii=False)
    assert "阿明" not in text
    assert "某角色" in text
    assert "参考书原句" not in text
    lens = payload["lenses"][0]
    assert lens["status"] == "active" and lens["win_rate"] == 0.5


def test_build_lenses_is_idempotent(db):
    novel = _seed(db)
    provider = FakeProvider()
    build_lenses_for_novel(db, novel.id, provider=provider)
    seen = len(provider.calls)
    again = build_lenses_for_novel(db, novel.id, provider=provider)
    assert again["built"] is False
    assert len(provider.calls) == seen


def test_build_lenses_without_chapters_returns_reason(db):
    novel = RawNovel(title="空书", status="ready")
    db.add(novel)
    db.commit()
    out = build_lenses_for_novel(db, novel.id, provider=FakeProvider())
    assert out["built"] is False
    assert out["reason"] == "no_chapters"


def test_build_lenses_model_failure_is_recorded_not_raised(db):
    novel = _seed(db)
    out = build_lenses_for_novel(db, novel.id, provider=FakeProvider(fail=True))
    assert out["built"] is False
    # 单章模型失败被 `mine_patterns` 吞掉，最终以「没有产出模式卡」暴露。
    assert "没有产出模式卡" in out["error"]


def test_render_block_uses_book_payload_and_dynamic_selection(db):
    novel = _seed(db)
    build_lenses_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(
        title="项目", reference_novel_ids=[novel.id],
        plot_bible={"characters": [{"name": "张三"}]},
    )
    db.add(project)
    db.commit()
    used: list[dict] = []
    block = render_lens_block_for_project(
        db, project, outline="这一章要制造信息差悬念", used_lenses=used)
    assert "【镜头档案" in block
    assert "信息差窗口" in block
    assert "错位认知" in block
    assert used and used[0]["name"] == "信息差窗口"


def test_render_block_empty_without_book_payload(db):
    novel = _seed(db)
    project = Project(title="项目", reference_novel_ids=[novel.id])
    db.add(project)
    db.commit()
    assert render_lens_block_for_project(db, project) == ""


def test_apply_lens_usage_retires_low_win_rate_after_eight_uses(db):
    """Round62 阈值：满 8 次且胜率 <0.25 才退休（旧 5 次/0.35 太激进）。"""
    novel = _seed(db)
    build_lenses_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(title="项目", reference_novel_ids=[novel.id])
    db.add(project)
    db.commit()
    used = [{"id": "信息差窗口", "name": "信息差窗口"}]
    for _ in range(8):
        apply_lens_usage(db, project, used, failed=True)
    overlay = (project.narrative_lenses or {})["lenses"]
    row = next(item for item in overlay if item["name"] == "信息差窗口")
    assert row["usage"] == 8
    assert row["status"] == "retired"
    # retired 之后不再进渲染块。
    assert "信息差窗口" not in render_lens_block_for_project(db, project)


def test_apply_lens_usage_keeps_lens_before_eight_uses(db):
    """连续失败 7 次也不退休：样本太少时先留着跑满 8 次。"""
    novel = _seed(db)
    build_lenses_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(title="项目", reference_novel_ids=[novel.id])
    db.add(project)
    db.commit()
    used = [{"id": "信息差窗口", "name": "信息差窗口"}]
    for _ in range(7):
        apply_lens_usage(db, project, used, failed=True)
    row = next(item for item in (project.narrative_lenses or {})["lenses"]
               if item["name"] == "信息差窗口")
    assert row["usage"] == 7
    assert row["status"] == "active"
    assert "信息差窗口" in render_lens_block_for_project(db, project)


def test_apply_lens_usage_keeps_moderate_win_rate(db):
    """胜率 0.4（只有 1 次失败）即便用满 10 次也不退休。"""
    novel = _seed(db)
    build_lenses_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(title="项目", reference_novel_ids=[novel.id])
    db.add(project)
    db.commit()
    used = [{"id": "信息差窗口", "name": "信息差窗口"}]
    apply_lens_usage(db, project, used, failed=True)
    for _ in range(9):
        apply_lens_usage(db, project, used, failed=False)
    row = next(item for item in (project.narrative_lenses or {})["lenses"]
               if item["name"] == "信息差窗口")
    assert row["usage"] == 10
    assert row["win_rate"] == 0.4
    assert row["status"] == "active"


def test_render_block_applies_overlay_win_rate_ranking(db):
    novel = _seed(db)
    build_lenses_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(title="项目", reference_novel_ids=[novel.id])
    db.add(project)
    project.narrative_lenses = {"lenses": [{
        "name": "信息差窗口", "usage": 3, "win_rate": 0.9, "status": "active",
    }]}
    db.add(project)
    db.commit()
    block = render_lens_block_for_project(db, project)
    assert "信息差窗口" in block
    # overlay 只带战绩，渲染必须仍取书级档案的提问/信号，不能降级成只剩名字。
    assert "谁先知道" in block


def test_engine_lens_block_keeps_book_detail_after_overlay(db):
    """`_lens_prompt_block` 在项目已有 overlay 时仍读书级档案（真实 E2E 踩到的回归）。"""
    from app.generation import engine as engine_mod

    novel = _seed(db)
    build_lenses_for_novel(db, novel.id, provider=FakeProvider())
    project = Project(title="项目", reference_novel_ids=[novel.id])
    db.add(project)
    db.commit()
    apply_lens_usage(db, project, [{"id": "信息差窗口", "name": "信息差窗口"}],
                     failed=False)
    assert (project.narrative_lenses or {}).get("library") == "book_overlay"
    block = engine_mod._lens_prompt_block(db, project, outline="信息差")
    assert "谁先知道" in block
    assert "information" in block


def test_lens_ranking_keeps_used_lenses_before_retire_threshold(db):
    """已用但未满退休阈值的镜头不应被「未用=0.5」的新镜头挤出（Round47/62）。"""
    novel = _seed(db)
    db.add(StyleNarrativeLens(
        novel_id=novel.id, status="active",
        payload={
            "lenses": [
                {"name": "已用镜头甲", "meta_level": "emotion",
                 "question": "甲：这一章的情绪落差出现在哪？", "signals": ["甲信号"]},
                {"name": "已用镜头乙", "meta_level": "voice",
                 "question": "乙：这一章谁的说话方式变了？", "signals": ["乙信号"]},
                {"name": "未用镜头丙", "meta_level": "structure",
                 "question": "丙：这一章的结构钩子在哪？", "signals": ["丙信号"]},
            ],
            "patterns": [{"name": "模式一", "function": "功能"}],
        },
    ))
    project = Project(
        title="项目", reference_novel_ids=[novel.id],
        narrative_lenses={"library": "book_overlay", "lenses": [
            {"name": "已用镜头甲", "usage": 4, "win_rate": 0.4, "status": "active"},
            {"name": "已用镜头乙", "usage": 3, "win_rate": 0.4, "status": "active"},
        ]},
    )
    db.add(project)
    db.commit()
    block = render_lens_block_for_project(db, project, outline="这一章的情绪与说话方式")
    assert "已用镜头甲" in block and "已用镜头乙" in block
