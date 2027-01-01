"""续写分支必须把续写书并入 `reference_novel_ids`（2026-11-11）。

## 被钉住的缺陷

文风档案的数据源是 `project.reference_novel_ids`（`style/pipeline.py`、
`style/narrative.py` 都只读它）。但向导续写分支只写 `generation_length` 与
`continuation_novel_id`，从不写参考书 → **续写项目永远拿不到档案**，而且
`novel_chunks` 没语料时蒸馏会静默产出 0 条规则。

## 本文件守护的

  C1  续写分支写入后 `reference_novel_ids` 含续写书，且不动用户已有的参考书。
  C2  重复提交幂等（不重复追加）。
  C3  续写书没有语料 → 409 + 可操作提示，且不写任何字段。
  C4  档案读取路径的**来源范围**（`_style_source_ids`）能按续写书收窄到本书。

## 2027-01-01 旧文风蒸馏引擎删除后收缩

`_narrative_block` 恒返回空串（旧档案渲染退役）、`project_narrative_safe` /
`reusable_narrative` / `corpus_content_hash` 预检分支随 `app.style.narrative`
消失，故「渲染侧过滤跨书规则」「超集档案放行」「预检与取档共用 reusable_narrative
判据」三组用例删除；预检现在只认新引擎判据（corpus_pipeline done + 书级规则卡）。
"""

from __future__ import annotations

import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest  # noqa: E402
from fastapi import BackgroundTasks, HTTPException  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.generation.engine import _style_source_ids  # noqa: E402
from app.models import (  # noqa: E402
    AssistantWizardSession, NovelChunk, Project, RawNovel, StyleRuleCard,
)
from app.routers.assistant_wizard import _commit  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


def _novel(db, title: str, chunks: int) -> RawNovel:
    novel = RawNovel(title=title, status="imported")
    db.add(novel)
    db.commit()
    db.refresh(novel)
    for i in range(chunks):
        db.add(NovelChunk(novel_id=novel.id, chapter_no=i + 1, idx=i, text="第一章正文。"))
    db.commit()
    return novel


def _project(db, refs: list[int] | None = None) -> Project:
    project = Project(
        title="续写项目", target_length=5000, mode="quick", status="created",
        reference_novel_ids=refs,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def _session(db, project: Project, scope: int | None) -> AssistantWizardSession:
    session = AssistantWizardSession(
        project_id=project.id,
        kind="continuation",
        step_key="confirm",
        answers={"branch": "continuation", "length": 3000, "book_scope": scope},
        overrides={},
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def test_continuation_merges_scope_into_existing_reference_books(db):
    """C1：续写书并入参考书，用户手工设的其他参考书保留。"""
    source = _novel(db, "续写书", chunks=3)
    other = _novel(db, "用户自己加的文风参考", chunks=2)
    project = _project(db, refs=[other.id])

    result = _commit(db, project, _session(db, project, source.id), BackgroundTasks())
    db.refresh(project)

    assert project.continuation_novel_id == source.id
    assert project.reference_novel_ids == [other.id, source.id], (
        f"续写书没并进参考书，档案读不到数据源：{project.reference_novel_ids}"
    )
    assert "reference_novel_ids" in result["result"]["applied"]


def test_continuation_commit_is_idempotent(db):
    """C2：同一选择重复提交不会把同一本书追加两遍。"""
    source = _novel(db, "续写书", chunks=2)
    project = _project(db)

    _commit(db, project, _session(db, project, source.id), BackgroundTasks())
    _commit(db, project, _session(db, project, source.id), BackgroundTasks())
    db.refresh(project)

    assert project.reference_novel_ids == [source.id]


def test_continuation_without_corpus_is_rejected_with_actionable_message(db):
    """C3：续写书没语料 → 409，提示先去导入，且不改字段。"""
    empty = _novel(db, "空书", chunks=0)
    project = _project(db, refs=[999])

    with pytest.raises(HTTPException) as exc:
        _commit(db, project, _session(db, project, empty.id), BackgroundTasks())

    assert exc.value.status_code == 409
    assert "导入" in exc.value.detail and "空书" in exc.value.detail
    db.refresh(project)
    assert project.continuation_novel_id is None
    assert project.reference_novel_ids == [999], "校验失败却改了参考书"


def test_read_path_scopes_narrative_to_continuation_book(db):
    """C4：来源范围（`_style_source_ids`）按续写书收窄。"""
    source = _novel(db, "续写书", chunks=2)
    other = _novel(db, "另一本参考书", chunks=2)
    project = _project(db)
    _commit(db, project, _session(db, project, source.id), BackgroundTasks())
    db.refresh(project)

    allowed = _style_source_ids(project)
    assert allowed == {source.id}, f"续写项目的档案来源没收窄到续写书：{allowed}"
    assert other.id not in (allowed or set())


def test_original_project_scopes_to_reference_books(db):
    """原创项目没有「本书」，来源范围就是当前参考书集合。"""
    project = _project(db, refs=[3, 7])
    assert _style_source_ids(project) == {3, 7}


def test_resolve_profile_treats_continuation_book_as_anchored(db):
    """续写书与 story_authority 必须同口径，否则来源与渲染会分叉。

    向导续写分支与工作台的「续写书」下拉都只写 `continuation_novel_id`，
    不写 `story_authority`。若 `resolve_profile` 只看后者，这类项目会被判成
    原创：`_style_source_ids` 按续写书收窄来源，渲染却按原创走（角色声音
    voice_count=0、KG 时间线整块不渲染），档案等于白读。
    """
    from app.generation.profiles import resolve_profile  # noqa: PLC0415

    project = _project(db, refs=[5])
    project.continuation_novel_id = 5
    db.commit()

    assert resolve_profile(project, None) == "continuation"
    # 显式传值仍然优先（调用方最清楚自己要什么）
    assert resolve_profile(project, "original") == "original"

    project.continuation_novel_id = None
    db.commit()
    assert resolve_profile(project, None) == "original"


# ====================================================================
# 预检与取档必须共用同一份判据（2026-11-12）
#
# 现状：预检只认新引擎判据（`corpus_pipeline` done + 书级规则卡）；
# 旧档案复用/指纹比较已随 `app.style.narrative` 删除。
# ====================================================================


def _archive(source_ids: list[int]) -> dict:
    return {
        "fingerprint": {"source_ids": source_ids, "tier": "balanced"},
        "rules": {
            "人物描写手法": [
                {"novel_id": source_ids[0], "rule": "先写环境再写人"},
            ],
        },
        "forbidden": {},
    }


def test_precheck_rejects_when_archive_does_not_cover_project(db, monkeypatch):
    """反向拒绝：没有新引擎产物（旧档案覆盖不足这件事已不再参与判定）→ 要求先分析。"""
    from app.generation.engine import _require_distill_ready  # noqa: PLC0415

    project = _project(db, refs=[5, 6])
    # R90：旧项目级档案列已删除，`_archive()` 这份形状已不再是判据输入；
    # 预检只认「新引擎 pipeline done + 书级规则卡」，这里两者都没有 → 必拒。

    with pytest.raises(ValueError, match="尚未提炼"):
        _require_distill_ready(db, project)


def test_precheck_accepts_corpus_engine_ready_without_old_narrative(
    db,
):
    """新蒸馏引擎产出书级规则卡 + pipeline done 时，同样可放行生成预检。"""
    from app.generation.engine import _require_distill_ready  # noqa: PLC0415

    novel = _novel(db, "蒸馏引擎参考书", 2)
    novel.pipeline_json = {"status": "done"}
    db.commit()
    project = _project(db, refs=[novel.id])
    db.add(StyleRuleCard(
        project_id=0, card_id="ind_precheck_ready", dim="对白风格",
        text="用短句打断对话", scope={},
        source={"novel_id": novel.id}, status="active",
    ))
    db.commit()
    db.refresh(project)

    _require_distill_ready(db, project)  # 不抛即通过
