"""文风告警的存储契约（R90 后：段级历史落新表 `style_warnings`）。

覆盖：`Base.metadata.create_all` 建表、append → 读倒序/9 字段齐全/同段号按 id
倒序、`limit`、每项目上限裁剪（`_MAX_HISTORY` 缩到 3）、`is_truncated`、
落库失败不抛 + rollback、`GET /kg-v3/style-warnings` 返回形状（真实数据，非恒空）、
`app.style` 导出不变、旧 `projects.style_narrative` 列未被恢复。

R90 背景：旧 `projects.style_narrative` 列已删（真实库全表 NULL、零写入方），
旧桩（append no-op / 读恒空）已退役；本文件按真实表断言。
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

PAYLOAD_KEYS = sorted([
    "segment_no", "generated_at", "percentile", "mean_abs_z",
    "worst_features", "warn_message", "bucket", "scale_ratio", "chars",
])

#: 一条完整的 `_style_warning` 返回（worst 给 7 项，落库只取前 5 个特征名）。
WARN = {
    "percentile": 99.0,
    "mean_abs_z": 2.5,
    "worst": [(f"f{i}", 0.1 * i) for i in range(1, 8)],
    "message": "m",
    "bucket": "long",
    "scale_ratio": 2.0,
    "chars": 1200,
}


def _fresh_project(title="t"):
    """每个用例一套干净的内存库 + 一个项目。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db import Base
    import app.models  # noqa: F401
    from app.models import Project

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, future=True)
    db = Session()
    p = Project(title=title, genre="x", style="y", generation_length=800)
    db.add(p)
    db.commit()
    return db, p


def test_table_is_created_by_metadata():
    """新表由 `Base.metadata.create_all` 自动建出（不手写 CREATE TABLE）。"""
    from sqlalchemy import create_engine, inspect
    from app.db import Base
    import app.models  # noqa: F401
    from app.models import StyleWarning

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    try:
        insp = inspect(engine)
        assert "style_warnings" in set(insp.get_table_names())
        assert StyleWarning.__tablename__ == "style_warnings"
        assert {c["name"] for c in insp.get_columns("style_warnings")} == {
            "id", "project_id", "segment_no", "generation_id",
            "payload", "created_at",
        }
        indexed = [c for idx in insp.get_indexes("style_warnings")
                   for c in (idx.get("column_names") or [])]
        assert "project_id" in indexed, "project_id 必须有索引"
    finally:
        engine.dispose()


def test_empty_state():
    from app.style.warning_store import (
        _MAX_HISTORY, get_style_warnings, is_truncated,
    )

    db, p = _fresh_project()
    assert get_style_warnings(db, p) == [], "没有历史 → 空列表"
    assert is_truncated(db, p) is False, "没有历史 → 未截断"
    assert _MAX_HISTORY == 500, "上限口径保持 500"
    assert getattr(p, "style_narrative", None) is None, \
        "R90：Project.style_narrative 列已删除，不得恢复"
    db.close()


def test_append_three_reads_desc_and_fields():
    from sqlalchemy import select
    from app.models import StyleWarning
    from app.style.warning_store import append_style_warning, get_style_warnings

    db, p = _fresh_project()
    append_style_warning(db, p, segment_no=5, warn=WARN, generation_id=77)
    append_style_warning(db, p, segment_no=2, warn={**WARN, "message": "m-2"})
    append_style_warning(db, p, segment_no=9, warn={**WARN, "message": "m-9"})

    history = get_style_warnings(db, p)
    assert len(history) == 3
    assert [e["segment_no"] for e in history] == [9, 5, 2], "按 segment_no 倒序"
    assert sorted(history[0]) == PAYLOAD_KEYS, "9 个字段齐全"

    seg5 = history[1]
    assert seg5["segment_no"] == 5
    assert seg5["worst_features"] == ["f1", "f2", "f3", "f4", "f5"], \
        "worst_features 只落前 5 个特征名"
    assert seg5["percentile"] == 99.0
    assert seg5["mean_abs_z"] == 2.5
    assert seg5["warn_message"] == "m"
    assert seg5["bucket"] == "long"
    assert seg5["scale_ratio"] == 2.0
    assert seg5["chars"] == 1200
    assert datetime.fromisoformat(seg5["generated_at"]).tzinfo is not None, \
        "generated_at 是带时区的 ISO 时间"

    row = db.execute(
        select(StyleWarning).where(
            StyleWarning.project_id == p.id, StyleWarning.segment_no == 5)
    ).scalars().one()
    assert row.generation_id == 77, "generation_id 落库"
    assert isinstance(row.payload, dict)
    assert row.created_at is not None
    db.close()


def test_same_segment_ordered_by_id_desc():
    from app.style.warning_store import append_style_warning, get_style_warnings

    db, p = _fresh_project()
    append_style_warning(db, p, 7, {**WARN, "message": "first"})
    append_style_warning(db, p, 7, {**WARN, "message": "second"})
    history = get_style_warnings(db, p)
    assert [e["warn_message"] for e in history] == ["second", "first"], \
        "同段号按 id 倒序（新在前）"
    db.close()


def test_limit_returns_latest():
    from app.style.warning_store import append_style_warning, get_style_warnings

    db, p = _fresh_project()
    for seg in (5, 2, 9):
        append_style_warning(db, p, seg, WARN)
    assert [e["segment_no"] for e in get_style_warnings(db, p, limit=2)] == [9, 5]
    assert [e["segment_no"] for e in get_style_warnings(db, p, limit=1)] == [9]
    db.close()


def test_cap_keeps_latest(monkeypatch):
    """每项目最多 `_MAX_HISTORY` 条：超出按 id 删最旧（缩到 3 便于断言）。"""
    from sqlalchemy import select
    from app.models import StyleWarning
    from app.style.warning_store import append_style_warning, get_style_warnings

    monkeypatch.setattr("app.style.warning_store._MAX_HISTORY", 3)
    db, p = _fresh_project()
    for seg in range(1, 6):
        append_style_warning(db, p, seg, {**WARN, "message": f"m-{seg}"})

    history = get_style_warnings(db, p)
    assert len(history) == 3, "超出上限只留最近 3 条"
    assert [e["segment_no"] for e in history] == [5, 4, 3]
    remaining = db.execute(
        select(StyleWarning.segment_no).where(StyleWarning.project_id == p.id)
    ).scalars().all()
    assert set(remaining) == {3, 4, 5}, "删的是最旧（id 最小）的两行"
    db.close()


def test_is_truncated_flips_at_cap(monkeypatch):
    """当前条数 >= 上限即视为「可能截断」（旧实现只在真裁剪时置标记）。"""
    from app.style.warning_store import (
        append_style_warning, get_style_warnings, is_truncated,
    )

    monkeypatch.setattr("app.style.warning_store._MAX_HISTORY", 3)
    db, p = _fresh_project()
    append_style_warning(db, p, 1, WARN)
    append_style_warning(db, p, 2, WARN)
    assert is_truncated(db, p) is False, "2 < 3 未到上限"
    append_style_warning(db, p, 3, WARN)
    assert len(get_style_warnings(db, p)) == 3
    assert is_truncated(db, p) is True, "恰好 3 条（=上限）即返回 True"
    append_style_warning(db, p, 4, WARN)
    assert is_truncated(db, p) is True, "超出后仍 True"
    assert len(get_style_warnings(db, p)) == 3
    db.close()


def test_append_failure_is_swallowed_and_rolls_back(monkeypatch):
    """告警落库失败绝不能阻断生成主流程：不抛、rollback、session 可继续用。"""
    from app.style.warning_store import append_style_warning, get_style_warnings

    db, p = _fresh_project()

    def _boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.style.warning_store._payload", _boom)
    append_style_warning(db, p, 1, WARN)  # 不应抛
    assert get_style_warnings(db, p) == [], "失败时没有落库"

    monkeypatch.undo()
    append_style_warning(db, p, 1, {**WARN, "message": "after"})
    assert len(get_style_warnings(db, p)) == 1, "rollback 后 session 仍可写"
    db.close()


def test_route_returns_shape_with_real_rows():
    """`GET /kg-v3/style-warnings` 返回 {warnings, total, truncated} 且非空。"""
    from app.routers.kg_v3 import get_style_warnings as route_read
    from app.style.warning_store import append_style_warning

    db, p = _fresh_project()
    append_style_warning(db, p, segment_no=5, warn=WARN)
    append_style_warning(db, p, segment_no=2, warn={**WARN, "message": "m-2"})

    payload = route_read(project_id=p.id, db=db)
    assert sorted(payload) == ["total", "truncated", "warnings"]
    assert len(payload["warnings"]) == 2, "不能再恒空"
    assert [e["segment_no"] for e in payload["warnings"]] == [5, 2]
    assert payload["total"] == 2
    assert payload["truncated"] is False
    db.close()


def test_route_truncated_flag(monkeypatch):
    from app.routers.kg_v3 import get_style_warnings as route_read
    from app.style.warning_store import append_style_warning

    monkeypatch.setattr("app.style.warning_store._MAX_HISTORY", 3)
    db, p = _fresh_project()
    for seg in (1, 2, 3):
        append_style_warning(db, p, seg, WARN)

    payload = route_read(project_id=p.id, db=db)
    assert payload["truncated"] is True, "已达上限 → 路由 truncated=True"
    assert payload["total"] == 3
    db.close()


def test_style_warnings_endpoint_is_registered():
    from app.main import app

    routes = [r.path for r in app.routes]
    assert any("/kg-v3/style-warnings" in p for p in routes), \
        "端点 /kg-v3/style-warnings 已注册"


def test_style_package_keeps_exports():
    from app.style import append_style_warning as aw
    from app.style import get_style_warnings as gw
    from app.style import is_truncated as it
    import app.style.warning_store as ws

    assert aw is ws.append_style_warning, "append_style_warning 导出"
    assert gw is ws.get_style_warnings, "get_style_warnings 导出"
    assert it is ws.is_truncated, "is_truncated 导出"
    assert not hasattr(ws, "_TRUNCATE_NOTICE_KEY"), "旧截断标记常量随旧列退役"
